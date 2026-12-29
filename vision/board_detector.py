"""Locate the 8×8 playing grid inside a selected screen region.

Desktop chess boards are axis-aligned squares.  The detector builds gradient
projection profiles and searches for nine equally spaced grid lines on each
axis.  A centred-square fallback is used when the ROI is already a good crop or
the board has an unusual, line-less theme.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import cv2
import numpy as np

log = logging.getLogger(__name__)


@dataclass
class BoardDetection:
    rect: tuple[int, int, int, int]  # x, y, width, height relative to the ROI image
    confidence: float
    method: str  # grid | fallback | roi
    lines_x: tuple[float, ...] = ()
    lines_y: tuple[float, ...] = ()

    @property
    def x(self) -> int:
        return self.rect[0]

    @property
    def y(self) -> int:
        return self.rect[1]

    @property
    def width(self) -> int:
        return self.rect[2]

    @property
    def height(self) -> int:
        return self.rect[3]


def _axis_profile(gray: np.ndarray, axis: str) -> np.ndarray:
    """Gradient projection along one axis, robust to pieces and texture."""
    if axis == "x":
        grad = cv2.Scharr(gray, cv2.CV_32F, 1, 0)
    else:
        grad = cv2.Scharr(gray, cv2.CV_32F, 0, 1)
    mag = np.abs(grad)
    # Grid lines create a consistent transition across most of the board.
    # Clipping suppresses extreme single-pixel edges, averaging the rest.
    mag = np.minimum(mag, 160.0)
    profile = mag.mean(axis=0 if axis == "x" else 1).astype(np.float32)
    if profile.size == 0:
        return profile
    # Remove slow illumination trends and suppress noise below the local median.
    window = max(9, int(profile.size * 0.22) | 1)
    baseline = cv2.blur(profile.reshape(1, -1), (window, 1)).ravel()
    detrended = np.maximum(profile - baseline, 0.0)
    # Smooth slightly so 1-pixel alignment errors do not destroy a peak.
    detrended = cv2.GaussianBlur(detrended.reshape(1, -1), (0, 0), sigmaX=0.8).ravel()
    scale = float(np.percentile(detrended, 95)) or float(detrended.max()) or 1.0
    return detrended / scale


def _score_grid(profile: np.ndarray, period: float, start: float) -> float:
    n = profile.size
    end = start + 8.0 * period
    if start < -0.25 or end > n - 0.75:
        return -1e9
    k = np.arange(9, dtype=np.float32)
    line_pos = start + k * period
    idx = np.clip(np.rint(line_pos).astype(int), 0, n - 1)
    # Sample center and immediate neighbours: tolerance for ±0.5 px.
    lo = np.clip(idx - 1, 0, n - 1)
    hi = np.clip(idx + 1, 0, n - 1)
    line_score = float(np.mean(0.25 * profile[lo] + 0.5 * profile[idx] + 0.25 * profile[hi]))
    mid_pos = start + (np.arange(8, dtype=np.float32) + 0.5) * period
    mid_idx = np.clip(np.rint(mid_pos).astype(int), 0, n - 1)
    off_score = float(np.mean(profile[mid_idx]))
    # Also sample points slightly off each line (± period*0.18) to reward sharp peaks.
    side_pos = np.concatenate([line_pos[1:-1] - 0.18 * period, line_pos[1:-1] + 0.18 * period])
    side_idx = np.clip(np.rint(side_pos).astype(int), 0, n - 1)
    side_score = float(np.mean(profile[side_idx]))
    return line_score - 0.55 * off_score - 0.35 * side_score


def _search_axis(
    profile: np.ndarray, min_dim: int, period_guess: float | None = None, period_radius: float | None = None
) -> tuple[float, float, float]:
    """Return (period, start, score) for the best 9-line arithmetic progression."""
    n = profile.size
    if n < 40 or float(profile.max()) <= 0:
        return 0.0, 0.0, -1e9
    if period_guess is not None and period_radius is not None:
        periods = np.arange(
            max(4.0, period_guess - period_radius),
            min((n - 1) / 8.0, period_guess + period_radius) + 1e-6,
            0.25,
        )
    else:
        # Board occupies 42%..100% of the smaller ROI dimension.
        p_lo = max(4.0, 0.42 * min_dim / 8.0)
        p_hi = min((n - 1) / 8.0, 1.0 * min_dim / 8.0)
        if p_hi <= p_lo:
            p_lo = max(4.0, (n - 1) / 8.0 * 0.75)
            p_hi = (n - 1) / 8.0
        periods = np.arange(p_lo, p_hi + 1e-6, max(0.2, (p_hi - p_lo) / 70.0))

    best = (0.0, 0.0, -1e9)
    n_idx = float(n - 1)
    k_line = np.arange(9, dtype=np.float32)
    k_mid = np.arange(8, dtype=np.float32) + 0.5
    k_side = np.concatenate([k_line[1:-1] - 0.18, k_line[1:-1] + 0.18])
    for p in periods:
        side = 8.0 * p
        if side > n_idx + 0.5:
            continue
        max_start = n_idx - side
        step = max(0.75, p / 24.0)
        starts = np.arange(0.0, max_start + 1e-6, step)
        if starts.size == 0:
            continue
        # Vectorised alignment score for all phases at once.
        idx = np.clip(np.rint(starts[:, None] + k_line[None, :] * p).astype(np.int32), 0, n - 1)
        lines = 0.25 * profile[np.clip(idx - 1, 0, n - 1)] + 0.5 * profile[idx] + 0.25 * profile[np.clip(idx + 1, 0, n - 1)]
        mid_idx = np.clip(np.rint(starts[:, None] + k_mid[None, :] * p).astype(np.int32), 0, n - 1)
        sidx = np.clip(np.rint(starts[:, None] + k_side[None, :] * p).astype(np.int32), 0, n - 1)
        scores = lines.mean(axis=1) - 0.55 * profile[mid_idx].mean(axis=1) - 0.35 * profile[sidx].mean(axis=1)
        j = int(np.argmax(scores))
        best_local = float(scores[j])
        best_start = float(starts[j])
        for delta in np.linspace(-step, step, 7):
            start = min(max(0.0, best_start + float(delta)), max(0.0, max_start))
            sc = _score_grid(profile, float(p), start)
            if sc > best_local:
                best_local = sc
                best_start = start
        if best_local > best[2]:
            best = (float(p), float(best_start), float(best_local))
    return best


def _centered_fallback(width: int, height: int) -> tuple[int, int, int, int]:
    side = int(min(width, height))
    # Trim 1% when the crop is nearly square: users usually include the border.
    x = (width - side) // 2
    y = (height - side) // 2
    return x, y, side, side


class BoardDetector:
    """Detects the square 8×8 board inside an ROI image (BGR or grayscale)."""

    def __init__(self, sensitivity: float = 0.5) -> None:
        self.sensitivity = float(min(1.0, max(0.0, sensitivity)))

    def detect(self, frame_bgr: np.ndarray, auto_detect: bool = True) -> BoardDetection:
        if frame_bgr is None or frame_bgr.size == 0:
            raise ValueError("Empty frame")
        h, w = frame_bgr.shape[:2]
        if w < 64 or h < 64:
            raise ValueError("Selected region is too small (minimum 64×64 pixels)")

        fallback = _centered_fallback(w, h)
        if not auto_detect:
            return BoardDetection(fallback, 0.75, "roi", self._even_lines(fallback[0], fallback[2]), self._even_lines(fallback[1], fallback[3]))

        # Work at a bounded resolution for speed and noise robustness.
        scale = min(1.0, 640.0 / max(w, h))
        if scale < 1.0:
            small = cv2.resize(frame_bgr, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
        else:
            small = frame_bgr
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
        gray = cv2.GaussianBlur(gray, (3, 3), 0)
        sh, sw = gray.shape[:2]
        min_dim = min(sw, sh)

        prof_x = _axis_profile(gray, "x")
        prof_y = _axis_profile(gray, "y")

        px, sx, score_x = _search_axis(prof_x, min_dim)
        py, sy, score_y = _search_axis(prof_y, min_dim)

        # Use the average square size when both axes agree; if one axis failed,
        # fall back to a shared period across both axes.
        if px > 0 and py > 0 and abs(px - py) / max(px, py) <= 0.08:
            period = 0.5 * (px + py)
            px, sx, score_x = _search_axis(prof_x, min_dim, period, 2.0)
            py, sy, score_y = _search_axis(prof_y, min_dim, period, 2.0)
            period = 0.5 * (px + py)
            px, sx, score_x = _search_axis(prof_x, min_dim, period, 1.25)
            py, sy, score_y = _search_axis(prof_y, min_dim, period, 1.25)
        elif px > 0 or py > 0:
            period = px if px > 0 else py
            px, sx, score_x = _search_axis(prof_x, min_dim, period, 2.0)
            py, sy, score_y = _search_axis(prof_y, min_dim, period, 2.0)

        period = 0.5 * (px + py) if (px > 0 and py > 0) else max(px, py)
        if period <= 0:
            return BoardDetection(fallback, 0.3, "fallback", self._even_lines(fallback[0], fallback[2]), self._even_lines(fallback[1], fallback[3]))

        side_small = 8.0 * period
        # Alignment quality: robust score relative to profile scale (profiles are 0..~1).
        raw_score = 0.5 * (score_x + score_y)
        agreement = 1.0 - min(1.0, abs(px - py) / max(px, py, 1e-6))
        # Recompute an interpretable line-contrast ratio for the final grid.
        def contrast(prof: np.ndarray, start: float, p: float) -> float:
            n = prof.size
            idx = np.clip(np.rint(start + np.arange(9) * p).astype(int), 0, n - 1)
            mids = np.clip(np.rint(start + (np.arange(8) + 0.5) * p).astype(int), 0, n - 1)
            base = float(np.mean(prof)) + 1e-6
            return float(np.mean(prof[idx]) / base)

        cx = contrast(prof_x, sx, px)
        cy = contrast(prof_y, sy, py)
        line_contrast = 0.5 * (cx + cy)
        # A true grid has peaks clearly above the average (ratio > ~1.3).
        quality = float(np.clip((line_contrast - 0.95) / 1.15, 0.0, 1.0))
        quality *= agreement
        quality = 0.65 * quality + 0.35 * float(np.clip(raw_score / 0.45, 0.0, 1.0))

        # Convert to ROI pixels.
        side = side_small / scale
        x = sx / scale
        y = sy / scale
        # If detection is unconvincing, use the inscribed square when ROI is
        # roughly square, or keep the detected grid if a border was included.
        threshold = 0.22 + 0.28 * self.sensitivity
        if quality < threshold:
            if 0.82 <= w / h <= 1.22:
                # Re-centre the detected period on the ROI for clean crops; if ROI
                # is almost exactly square, it is most likely already the board.
                if abs((w / h) - 1.0) < 0.08:
                    rect = fallback
                    return BoardDetection(
                        rect, max(0.55, quality), "roi",
                        self._even_lines(rect[0], rect[2]), self._even_lines(rect[1], rect[3]),
                    )
            return BoardDetection(
                fallback, max(0.3, quality), "fallback",
                self._even_lines(fallback[0], fallback[2]), self._even_lines(fallback[1], fallback[3]),
            )

        # Snap to integer pixel bounds and enforce a square inside the image.
        side_i = int(round(side))
        side_i = min(side_i, w - 1, h - 1)
        x_i = int(round(x))
        y_i = int(round(y))
        x_i = max(0, min(x_i, w - side_i))
        y_i = max(0, min(y_i, h - side_i))
        rect = (x_i, y_i, side_i, side_i)
        lines_x = tuple(float(x_i + k * side_i / 8.0) for k in range(9))
        lines_y = tuple(float(y_i + k * side_i / 8.0) for k in range(9))
        confidence = float(np.clip(0.35 + 0.65 * quality, 0.0, 1.0))
        return BoardDetection(rect, confidence, "grid", lines_x, lines_y)

    @staticmethod
    def _even_lines(origin: int, side: int) -> tuple[float, ...]:
        return tuple(float(origin + k * side / 8.0) for k in range(9))


def crop_board(frame_bgr: np.ndarray, rect: tuple[int, int, int, int]) -> np.ndarray:
    x, y, w, h = rect
    return frame_bgr[y : y + h, x : x + w]


def split_squares(board_bgr: np.ndarray, size: int = 64) -> list[list[np.ndarray]]:
    """Split a board crop into an 8×8 visual grid of RGB square images.

    Row 0 is the visually top row.  Each square is resized to ``size×size``.
    """
    h, w = board_bgr.shape[:2]
    rgb = cv2.cvtColor(board_bgr, cv2.COLOR_BGR2RGB) if board_bgr.ndim == 3 and board_bgr.shape[2] == 3 else board_bgr
    grid: list[list[np.ndarray]] = []
    for row in range(8):
        y0 = int(round(row * h / 8.0))
        y1 = int(round((row + 1) * h / 8.0))
        line: list[np.ndarray] = []
        for col in range(8):
            x0 = int(round(col * w / 8.0))
            x1 = int(round((col + 1) * w / 8.0))
            patch = rgb[y0:y1, x0:x1]
            if patch.size == 0:
                patch = np.zeros((size, size, 3), dtype=np.uint8)
            else:
                patch = cv2.resize(patch, (size, size), interpolation=cv2.INTER_AREA)
            line.append(patch)
        grid.append(line)
    return grid
