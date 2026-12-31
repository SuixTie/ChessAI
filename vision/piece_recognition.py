"""Classical computer-vision piece recognition.

Each 64×64 square is compared to foreground shape templates.  The foreground
mask is obtained by measuring the colour distance from the square's corners, so
the same template works on light and dark squares.  Piece colour is taken from
the eroded interior ("core") of the piece, which is robust across board themes.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

import cv2
import numpy as np

from vision.board_calibration import PIECE_CLASSES, CalibrationStore

log = logging.getLogger(__name__)

SQUARE_SIZE = 64
INNER_START = 8
INNER_END = 56
FEAT_SIZE = 24
# Robust occupancy coverage thresholds.  "Strong" pixels differ clearly from
# the square corners and are wide enough to survive a 3×3 morphological opening,
# which removes paper creases, board texture, bevels and anti-aliased noise.
STRONG_DISTANCE = 22.0
OCCUPANCY_THRESHOLD = 0.050
OCCUPANCY_SOFT_LOW = 0.035
OCCUPANCY_SOFT_HIGH = 0.085

# UI overlays: legal-move destination dots are small filled disks at the exact
# centre of an otherwise empty square.  They must not be mistaken for a piece.
_DOT_MAX_SIDE = 30
_DOT_MAX_AREA = 520
_DOT_CENTER_TOL = 7.5
_DOT_MIN_FILL = 0.35
# Maximum enclosed region (in 64x64 pixels) that is considered a piece interior
# rather than a square-sized selection border.
_HOLE_MAX_AREA = int(SQUARE_SIZE * SQUARE_SIZE * 0.55)


class RecognitionUnavailable(RuntimeError):
    """Raised when neither templates nor the heuristic fallback are available."""


@dataclass
class SquareFeature:
    vec: np.ndarray
    core_l: float
    core_frac: float
    mass: float
    edge: float = 0.0


@dataclass
class TemplateEntry:
    cls: str
    vec: np.ndarray
    core_l: float
    core_frac: float
    source: str = "builtin"


@dataclass
class TemplateModel:
    entries: dict[str, list[TemplateEntry]]
    mode: str  # user | builtin | heuristic
    heuristic: bool = False


@dataclass
class PiecePrediction:
    label: str  # "." for empty, otherwise e.g. "wN"
    confidence: float
    uncertain: bool = False
    mass: float = 0.0
    runner_up: str = ""
    margin: float = 0.0

    @property
    def occupied(self) -> bool:
        return self.label != "."


@dataclass
class GridRecognition:
    labels: list[list[str]]
    confidences: list[list[float]]
    uncertain: list[tuple[int, int]] = field(default_factory=list)
    source: str = "none"  # user | builtin | heuristic | none
    average_confidence: float = 0.0
    minimum_confidence: float = 0.0
    mass_map: list[list[float]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

def _prepare_rgb(rgb: np.ndarray) -> np.ndarray:
    arr = np.asarray(rgb)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("Square image must have 3 colour channels")
    if arr.shape[2] > 3:
        arr = arr[:, :, :3]
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.shape[0] != SQUARE_SIZE or arr.shape[1] != SQUARE_SIZE:
        # Smooth interpolation when upscaling small squares (32–48 px cells are
        # common on compact windows); area averaging when downscaling.
        upscaling = arr.shape[0] < SQUARE_SIZE or arr.shape[1] < SQUARE_SIZE
        interp = cv2.INTER_CUBIC if upscaling else cv2.INTER_AREA
        arr = cv2.resize(arr, (SQUARE_SIZE, SQUARE_SIZE), interpolation=interp)
    return np.ascontiguousarray(arr)


def _simulate_small_capture(sample: np.ndarray, size: int) -> np.ndarray:
    """Approximate how a 64×64 template looks when captured from a ``size`` px square.

    Small on-screen boards are rendered at low resolution and then upscaled to
    64×64, which blurs fine glyph details (a king's cross starts to resemble a
    queen's crown).  Matching against equally degraded template variants keeps
    small boards recognisable without hurting large ones.
    """
    small = cv2.resize(sample, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (SQUARE_SIZE, SQUARE_SIZE), interpolation=cv2.INTER_CUBIC)


# On-screen square sizes (in pixels) that get dedicated degraded template variants.
TEMPLATE_SIM_SCALES: tuple[int, ...] = (36, 44)


def _bg_distance(lab: np.ndarray, bg: np.ndarray) -> np.ndarray:
    diff = lab - bg[None, None, :]
    # Weight chroma slightly more than raw lightness so a piece that is dark on
    # a dark square is still detected by hue/outline.
    return np.sqrt(diff[:, :, 0] ** 2 + 1.25 * diff[:, :, 1] ** 2 + 1.25 * diff[:, :, 2] ** 2) * 2.55


# Ring (in 64 px square coordinates) used to estimate an inner tile colour.
_RING_OUTER = 6
_RING_INNER = 12
_RING_MASK = np.zeros((SQUARE_SIZE, SQUARE_SIZE), dtype=bool)
_RING_MASK[_RING_OUTER:SQUARE_SIZE - _RING_OUTER, _RING_OUTER:SQUARE_SIZE - _RING_OUTER] = True
_RING_MASK[_RING_INNER:SQUARE_SIZE - _RING_INNER, _RING_INNER:SQUARE_SIZE - _RING_INNER] = False


def _panel_background(lab: np.ndarray, frame_dist: np.ndarray) -> np.ndarray | None:
    """Colour of an inner tile panel that differs slightly from the frame, if any.

    Bevels are subtle tone shifts of the square colour, so only ring pixels that
    are close to (but not equal to) the frame colour are considered.  This keeps
    the estimate stable even when a large piece covers most of the ring: piece
    pixels are far from the frame colour and are ignored.
    """
    ring = lab[_RING_MASK]
    ring_dist = frame_dist[_RING_MASK]
    near = ring[(ring_dist > 6.0) & (ring_dist < 40.0)]
    if near.shape[0] < 0.12 * ring.shape[0]:
        return None
    panel = np.median(near, axis=0)
    d = _bg_distance(ring[None, :, :], panel)[0]
    # The panel must be a uniform patch: enough ring pixels sit right on it.
    if float(np.mean(d < 10.0)) < 0.12:
        return None
    return panel

# Pre-computed polar coordinates for detecting circular capture-target rings.
_RING_RADII = np.arange(14, 34, dtype=np.float32)
_RING_ANGLES = np.linspace(-np.pi, np.pi, 48, endpoint=False, dtype=np.float32)
_RING_COORDS: list[np.ndarray] = []
for _rr in _RING_RADII:
    _xs = np.clip(np.rint(31.5 + _rr * np.cos(_RING_ANGLES)).astype(int), 0, SQUARE_SIZE - 1)
    _ys = np.clip(np.rint(31.5 + _rr * np.sin(_RING_ANGLES)).astype(int), 0, SQUARE_SIZE - 1)
    _RING_COORDS.append(np.stack([_ys, _xs], axis=0))
_YY, _XX = np.mgrid[0:SQUARE_SIZE, 0:SQUARE_SIZE]
_RADIUS_GRID = np.sqrt((_XX - 31.5) ** 2 + (_YY - 31.5) ** 2)
# Angular coverage threshold for a capture ring.  Thin/anti-aliased rings
# (2–3 px at 64 px scale) do not reach full coverage at the distance cutoff, so
# 0.78 keeps them detectable while ordinary piece silhouettes stay well below
# this level beyond radius 20 (their angular coverage there peaks around 0.73).
_RING_PEAK_MIN = 0.78
# A ring has to stand out from the piece body inside it: either the coverage a
# few radii inwards is clearly lower, or there is a radial valley separating the
# piece silhouette from the outer ring bump (wide knights/queens plus thick
# rings can otherwise keep the coverage high all the way to the ring).
_RING_INNER_MEAN_GAP = 0.05
_RING_VALLEY_GAP = 0.09
# Silhouette cap relative to the ring's coverage peak.  The ring sits around the
# piece; keeping the radial extent up to the peak radius retains the outer piece
# silhouette while trimming the ring bump away.
_RING_CAP_OFFSET = 2.0

# Polar sampling used to rebuild the piece silhouette after ring removal.
_RING_CLEAN_ANGLES = 180
_RING_CLEAN_STEP = 0.5
_RING_CLEAN_RADII = np.arange(0.0, 46.0 + 1e-6, _RING_CLEAN_STEP, dtype=np.float32)
_RING_CLEAN_CENTER = 31.5
_CLEAN_ANGLES = np.linspace(-np.pi, np.pi, _RING_CLEAN_ANGLES, endpoint=False, dtype=np.float32)
_CLEAN_SX = np.clip(
    np.rint(_RING_CLEAN_CENTER + _RING_CLEAN_RADII[None, :] * np.cos(_CLEAN_ANGLES[:, None])).astype(int),
    0,
    SQUARE_SIZE - 1,
)
_CLEAN_SY = np.clip(
    np.rint(_RING_CLEAN_CENTER + _RING_CLEAN_RADII[None, :] * np.sin(_CLEAN_ANGLES[:, None])).astype(int),
    0,
    SQUARE_SIZE - 1,
)
_PIXEL_ANGLE = np.arctan2(_YY - _RING_CLEAN_CENTER, _XX - _RING_CLEAN_CENTER)
_PIXEL_BIN = ((_PIXEL_ANGLE + np.pi) / (2.0 * np.pi) * _RING_CLEAN_ANGLES).astype(int) % _RING_CLEAN_ANGLES


def _detect_ring_profile(raw: np.ndarray) -> tuple[float, float] | None:
    """Return ``(peak_radius, silhouette_cap)`` when the coverage profile is ring-like."""
    outer = np.where(_RING_RADII >= 20.0)[0]
    if outer.size == 0:
        return None
    rel = int(outer[int(np.argmax(raw[outer]))])
    peak = float(raw[rel])
    if peak < _RING_PEAK_MIN:
        return None

    inner_idx = np.where(_RING_RADII <= 17.0)[0]
    inner_mean = float(np.mean(raw[inner_idx]))
    ring_like = (peak - inner_mean) >= _RING_INNER_MEAN_GAP
    if not ring_like and rel >= 2:
        # Look for a valley (e.g. knight silhouette) between body and ring bump.
        for d in range(1, min(7, rel) + 1):
            vi = rel - d
            valley = float(raw[vi])
            if peak - valley < _RING_VALLEY_GAP:
                continue
            left = raw[max(0, vi - 3):vi]
            right = raw[vi + 1:rel + 1]
            if (
                left.size
                and right.size
                and float(left.max()) >= valley + 0.05
                and float(right.max()) >= valley + 0.06
            ):
                ring_like = True
                break
    if not ring_like:
        return None
    peak_radius = float(_RING_RADII[rel])
    return peak_radius, max(14.0, peak_radius + _RING_CAP_OFFSET)


def _center_hole_is_ring_interior(hole: np.ndarray, closed: np.ndarray, peak_radius: float) -> bool:
    """True when the centre hole is just the empty middle of a ring overlay.

    A capture ring drawn on an empty square encloses the square centre; filling
    that hole would turn the ring into a phantom solid piece.  Its boundary hugs
    the ring radius all the way around, unlike a piece interior whose outline
    reaches much closer to the centre.
    """
    boundary = (cv2.dilate(hole, np.ones((3, 3), np.uint8)) > 0) & (closed > 0)
    radii = _RADIUS_GRID[boundary]
    if radii.size == 0:
        return False
    near_ring = float(np.mean(radii >= peak_radius - 5.0))
    return near_ring >= 0.65


def _strip_center_ring(dist: np.ndarray, binary: np.ndarray) -> np.ndarray:
    """Remove a circular capture-target ring drawn around a piece.

    Capture targets are marked with a thin centred ring that surrounds the
    piece.  Left in place it merges with the silhouette and turns e.g. a pawn
    into a solid disc.  Instead of zeroing a fixed annulus (which also cuts
    through wide piece bases and outline-only white pieces on near-white
    squares), the piece silhouette is rebuilt from the centre outwards: the
    innermost filled body is kept up to the ring radius, and the ring arcs
    floating outside it are discarded.
    """
    raw = np.array(
        [float(np.mean(dist[ys, xs] > 15.0)) for ys, xs in _RING_COORDS],
        dtype=np.float32,
    )
    ring = _detect_ring_profile(raw)
    if ring is None:
        return binary
    peak_radius, cap = ring

    closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    # Fill only the piece body hole that contains the square centre.  This
    # recovers outline-only white pieces (white fill matches a near-white
    # square) without filling the ring's own empty interior.
    padded = cv2.copyMakeBorder(closed, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    flood = padded.copy()
    ffmask = np.zeros((padded.shape[0] + 2, padded.shape[1] + 2), np.uint8)
    cv2.floodFill(flood, ffmask, (0, 0), 2)
    holes = ((flood == 0).astype(np.uint8))[1:-1, 1:-1]
    filled = closed.copy()
    if holes[32, 32]:
        num, labels, stats, _ = cv2.connectedComponentsWithStats(holes, connectivity=8)
        label = int(labels[32, 32])
        if 1 <= label < num and int(stats[label, cv2.CC_STAT_AREA]) >= 6:
            hole = (labels == label).astype(np.uint8)
            if not _center_hole_is_ring_interior(hole, closed, peak_radius):
                filled[hole > 0] = 1

    # Follow each ray from the centre while foreground is contiguous; the ring
    # is separated from the piece by background at most angles, so the first
    # gap marks the piece boundary.  Cap at the ring peak to trim tangencies
    # where the ring touches the piece.
    vals = filled[_CLEAN_SY, _CLEAN_SX] > 0
    nrad = _RING_CLEAN_RADII.size
    rpiece = np.zeros(_RING_CLEAN_ANGLES, dtype=np.float32)
    for a in range(_RING_CLEAN_ANGLES):
        row = vals[a]
        start = 0
        if not row[0]:
            # Tolerance for a slightly off-centre piece: find the body within
            # the first few pixels of the centre.
            limit = min(nrad, int(6.0 / _RING_CLEAN_STEP))
            nz = np.flatnonzero(row[:limit])
            if nz.size == 0:
                continue
            start = int(nz[0])
        k = start
        last = float(_RING_CLEAN_RADII[start])
        while k < nrad and row[k]:
            last = float(_RING_CLEAN_RADII[k])
            k += 1
        rpiece[a] = min(last, cap)
    cleaned = (_RADIUS_GRID <= rpiece[_PIXEL_BIN]).astype(np.uint8)
    return cv2.morphologyEx(cleaned, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))


def _is_center_dot(stats_row: np.ndarray, centroid: tuple[float, float]) -> bool:
    """Return True for a small filled blob sitting at the square's centre.

    Legal-move dots in common chess clients are exactly this shape: a compact
    disk at the cell centre that is the only foreground component on an empty
    square.  Real piece silhouettes are much taller/wider and are never this
    small and centred.
    """
    x, y, w, h, area = (int(v) for v in stats_row[:5])
    if area < 18 or area > _DOT_MAX_AREA:
        return False
    if w < 5 or h < 5 or w > _DOT_MAX_SIDE or h > _DOT_MAX_SIDE:
        return False
    if x < 6 or y < 6 or x + w > SQUARE_SIZE - 6 or y + h > SQUARE_SIZE - 6:
        return False
    aspect = w / float(max(1, h))
    if aspect < 0.55 or aspect > 1.8:
        return False
    cx, cy = centroid
    if abs(cx - (SQUARE_SIZE - 1) / 2.0) > _DOT_CENTER_TOL:
        return False
    if abs(cy - (SQUARE_SIZE - 1) / 2.0) > _DOT_CENTER_TOL:
        return False
    fill = area / float(max(1, w * h))
    return _DOT_MIN_FILL <= fill <= 0.96


def _is_frame_like_component(component: np.ndarray, x: int, y: int, w: int, h: int) -> bool:
    """Detect a nearly square outline drawn around the whole cell (selection ring)."""
    if w < int(SQUARE_SIZE * 0.82) or h < int(SQUARE_SIZE * 0.82):
        return False
    total = int(component.sum())
    if total <= 0:
        return False
    inner = component[6 : SQUARE_SIZE - 6, 6 : SQUARE_SIZE - 6]
    return int(inner.sum()) <= 0.35 * total


def _fill_enclosed_holes(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray] | tuple[None, None]:
    """Fill small enclosed holes in a binary mask (piece interiors).

    Many themes draw white pieces as a white fill with a dark outline.  On a
    near-white square the fill matches the background exactly, so colour
    distance alone yields a hollow outline.  Filling enclosed holes recovers the
    solid silhouette while rejecting square-sized frames.
    """
    padded = cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    flood = padded.copy()
    ffmask = np.zeros((padded.shape[0] + 2, padded.shape[1] + 2), np.uint8)
    cv2.floodFill(flood, ffmask, (0, 0), 2)
    holes = (flood == 0).astype(np.uint8)[1:-1, 1:-1]
    if not holes.any():
        return None, None
    num, labels, stats, _ = cv2.connectedComponentsWithStats(holes, connectivity=8)
    filled = np.zeros_like(holes)
    for i in range(1, num):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < 6 or area > _HOLE_MAX_AREA:
            continue
        x, y, w, h = (int(v) for v in stats[i, :4])
        if x <= 0 or y <= 0 or x + w >= SQUARE_SIZE or y + h >= SQUARE_SIZE:
            continue
        filled[labels == i] = 1
    if not filled.any():
        return None, None
    return np.maximum(mask, filled), filled


def extract_square_feature(rgb: np.ndarray, shift: tuple[int, int] = (0, 0)) -> SquareFeature:
    """Extract the background-independent shape + colour feature of a square."""
    sq = _prepare_rgb(rgb)
    lab = cv2.cvtColor(sq.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)  # L 0..100, a/b ~ -127..127
    p = 9
    corners = np.concatenate(
        [
            lab[:p, :p].reshape(-1, 3),
            lab[:p, -p:].reshape(-1, 3),
            lab[-p:, :p].reshape(-1, 3),
            lab[-p:, -p:].reshape(-1, 3),
        ],
        axis=0,
    )
    bg = np.median(corners, axis=0)
    dist = _bg_distance(lab, bg)
    # Many themes draw squares as a bevelled tile: a thin frame plus an inner
    # panel of a slightly different tone.  The corners only see the frame, so
    # the whole panel would otherwise be treated as "piece" — the silhouette
    # turns into a filled square and the colour is read from the panel instead
    # of the piece.  Estimate the panel colour from a ring just inside the
    # frame and treat both colours as background.
    panel = _panel_background(lab, dist)
    if panel is not None:
        dist = np.minimum(dist, _bg_distance(lab, panel))
    soft = np.clip((dist - 9.0) / 24.0, 0.0, 1.0).astype(np.float32)
    binary = (dist > 15.0).astype(np.uint8)
    binary = _strip_center_ring(dist, binary)

    # Keep only plausible piece components; tiny components are coordinates,
    # compression noise or UI artefacts.
    num, labels_img, stats, centroids = cv2.connectedComponentsWithStats(binary, connectivity=8)
    keep = np.zeros_like(binary)
    keep_area = 0
    candidate_ids: list[int] = []
    excluded_ids: set[int] = set()
    for i in range(1, num):
        area = int(stats[i, cv2.CC_STAT_AREA])
        cx, cy = centroids[i]
        if area < 22:
            continue
        if cx < 5 or cx > SQUARE_SIZE - 5 or cy < 5 or cy > SQUARE_SIZE - 5:
            continue
        x, y, w, h = (int(v) for v in stats[i, :4])
        comp = labels_img == i
        if _is_frame_like_component(comp, x, y, w, h):
            excluded_ids.add(i)
            continue
        candidate_ids.append(i)
        keep[comp] = 1
        keep_area += area

    # A legal-move dot is the *only* foreground component on an empty square.
    # Ignore it entirely so it cannot turn into a phantom piece or uncertainty.
    overlay_dot_only = bool(candidate_ids) and all(
        _is_center_dot(stats[i], (float(centroids[i][0]), float(centroids[i][1]))) for i in candidate_ids
    )
    if overlay_dot_only:
        keep[:] = 0
        keep_area = 0
        candidate_ids = []

    # Include smaller satellites (crown dots, etc.) near the kept mask.
    if num > 1 and keep_area > 0:
        large_mask = cv2.dilate(keep, np.ones((11, 11), np.uint8))
        for i in range(1, num):
            if i in excluded_ids:
                continue
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 6:
                continue
            comp = labels_img == i
            if np.any(large_mask[comp]):
                cx, cy = centroids[i]
                if 5 <= cx <= SQUARE_SIZE - 5 and 5 <= cy <= SQUARE_SIZE - 5:
                    keep[comp] = 1
                    keep_area += area

    hole_mask: np.ndarray | None = None
    if keep_area > 0:
        # Seal 1-pixel antialiasing gaps so outline-only pieces enclose a hole.
        closed = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        filled, holes = _fill_enclosed_holes(closed)
        if filled is not None:
            keep = filled
            hole_mask = holes
            keep_area = int(keep.sum())
        else:
            keep = closed
            keep_area = int(keep.sum())

    if keep_area == 0:
        alpha = np.zeros((SQUARE_SIZE, SQUARE_SIZE), dtype=np.float32)
    else:
        vicinity = cv2.dilate(keep, np.ones((5, 5), np.uint8)).astype(np.float32)
        alpha = soft * vicinity
        if hole_mask is not None:
            alpha = np.maximum(alpha, hole_mask.astype(np.float32))

    # Core interior for colour classification (erodes away the dark outline).
    core_l = 0.5
    core_frac = 0.0
    core_area = 0
    if keep_area > 0:
        core = cv2.erode(keep, np.ones((5, 5), np.uint8))
        if int(core.sum()) < 10:
            core = cv2.erode(keep, np.ones((3, 3), np.uint8))
        core_area = int(core.sum())
        if core_area >= 6:
            light = lab[:, :, 0][core > 0]
            core_l = float(np.median(light)) / 100.0
            core_frac = float(core_area) / float(max(1, keep_area))
        else:
            # Very thin piece (outline-only theme): fall back to weighted mean.
            weights = alpha
            total = float(weights.sum())
            if total > 1e-3:
                core_l = float((lab[:, :, 0] * weights).sum() / total) / 100.0
            core_frac = 0.05

    # Occupancy mask: use the filtered, hole-filled silhouette.  Decorative
    # backgrounds (paper creases, tile bevels, noise gradients) were already
    # rejected by the component filters above; overlays such as dots and frame
    # rings leave keep_area at zero and are therefore empty.
    strong = keep.astype(np.uint8) if keep_area > 0 else np.zeros_like(binary)

    # Shift augmentation (applied after extraction; inner crop is unaffected).
    if shift != (0, 0):
        dx, dy = shift
        alpha = np.roll(alpha, (dy, dx), axis=(0, 1))
        strong = np.roll(strong, (dy, dx), axis=(0, 1))
        if core_area >= 6:
            core_l_image = np.roll(lab[:, :, 0], (dy, dx), axis=(0, 1))
            core_shifted = np.roll(core, (dy, dx), axis=(0, 1))
            if int(core_shifted.sum()) >= 6:
                core_l = float(np.median(core_l_image[core_shifted > 0])) / 100.0

    inner = alpha[INNER_START:INNER_END, INNER_START:INNER_END]
    mass = float(strong[INNER_START:INNER_END, INNER_START:INNER_END].mean())
    small = cv2.resize(inner, (FEAT_SIZE, FEAT_SIZE), interpolation=cv2.INTER_AREA)
    gx = cv2.Sobel(small, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(small, cv2.CV_32F, 0, 1, ksize=3)
    edge = np.sqrt(gx * gx + gy * gy)
    edge_max = float(edge.max())
    if edge_max > 1e-6:
        edge = edge / edge_max
    vec = np.concatenate([small.ravel() * 1.0, edge.ravel() * 0.55]).astype(np.float32)
    norm = float(np.linalg.norm(vec))
    if norm > 1e-6:
        vec /= norm
    edge_density = float(np.mean(edge)) if edge_max > 0 else 0.0
    return SquareFeature(vec=vec, core_l=float(np.clip(core_l, 0.0, 1.0)), core_frac=core_frac, mass=mass, edge=edge_density)


# ---------------------------------------------------------------------------
# Template model
# ---------------------------------------------------------------------------

_AUGMENT_SHIFTS = ((0, 0), (2, 0), (-2, 0), (0, 2), (0, -2))
_MODEL_CACHE: dict[tuple, TemplateModel] = {}
_CACHE_LOCK = threading.Lock()


def _build_model(samples: dict[str, list[tuple[np.ndarray, str]]], mode: str, heuristic: bool = False) -> TemplateModel:
    entries: dict[str, list[TemplateEntry]] = {c: [] for c in PIECE_CLASSES}
    for cls, sample_list in samples.items():
        if cls not in entries:
            continue
        for arr, source in sample_list:
            base = np.asarray(arr)
            if base.ndim == 3 and base.shape[2] > 3:
                base = base[:, :, :3]
            variants = [base]
            if base.shape[0] == SQUARE_SIZE and base.shape[1] == SQUARE_SIZE:
                variants.extend(_simulate_small_capture(base, size) for size in TEMPLATE_SIM_SCALES)
            for variant in variants:
                for shift in _AUGMENT_SHIFTS:
                    try:
                        feat = extract_square_feature(variant, shift=shift)
                    except Exception as exc:  # pragma: no cover - defensive
                        log.debug("Bad template %s: %s", cls, exc)
                        continue
                    if feat.mass < 0.012:
                        # Empty / failed calibration crop: ignore this template.
                        continue
                    entries[cls].append(
                        TemplateEntry(cls=cls, vec=feat.vec, core_l=feat.core_l, core_frac=feat.core_frac, source=source)
                    )
    if heuristic:
        mode = "heuristic"
    return TemplateModel(entries=entries, mode=mode, heuristic=heuristic)


def _get_model(store: CalibrationStore, use_templates: bool, fallback_heuristic: bool) -> TemplateModel | None:
    version = store.version
    key = ("model", id(store), version, bool(use_templates), bool(fallback_heuristic))
    with _CACHE_LOCK:
        cached = _MODEL_CACHE.get(key)
    if cached is not None:
        return cached
    model: TemplateModel | None = None
    if use_templates:
        samples, mode = store.effective_samples(use_builtin=True)
        if mode != "none":
            model = _build_model(samples, mode, heuristic=False)
    if model is None and fallback_heuristic:
        samples, _mode = store.effective_samples(use_builtin=True)
        builtin = {c: [(arr, "builtin") for arr, src in entries if src == "builtin"] for c, entries in samples.items()}
        # If only user templates exist above, builtin_samples is available separately.
        builtin = store.builtin_samples()
        builtin_map = {c: [(arr, "builtin") for arr in lst] for c, lst in builtin.items()}
        model = _build_model(builtin_map, "heuristic", heuristic=True)
        if not any(model.entries.values()):
            model = None
    if model is not None:
        with _CACHE_LOCK:
            # Keep the cache bounded (one entry per store/version/config).
            if len(_MODEL_CACHE) > 24:
                _MODEL_CACHE.clear()
            _MODEL_CACHE[key] = model
    return model


def invalidate_model_cache() -> None:
    with _CACHE_LOCK:
        _MODEL_CACHE.clear()


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _color_similarity(q: SquareFeature, t: TemplateEntry) -> float:
    if q.core_frac < 0.12 or t.core_frac < 0.12:
        return 0.6
    sigma = 0.19
    return float(np.exp(-((q.core_l - t.core_l) / sigma) ** 2))


def classify_square(rgb: np.ndarray, model: TemplateModel) -> PiecePrediction:
    feat = extract_square_feature(rgb)
    mass = feat.mass

    # 1) Empty square decision.
    if mass < OCCUPANCY_THRESHOLD:
        conf = float(np.clip(1.0 - mass / max(OCCUPANCY_THRESHOLD, 1e-6), 0.3, 0.985))
        # Give very clean empty squares a high confidence, borderline ones lower.
        conf = float(np.clip(0.55 + 0.45 * (1.0 - mass / OCCUPANCY_THRESHOLD), 0.45, 0.985))
        uncertain = mass > OCCUPANCY_SOFT_LOW
        return PiecePrediction(".", conf, uncertain=uncertain, mass=mass)

    # 2) Score every piece class against its best template variant.
    class_scores: dict[str, float] = {}
    best_shape: dict[str, float] = {}
    for cls in PIECE_CLASSES:
        best = -1e9
        best_cos = 0.0
        for entry in model.entries.get(cls, ()):
            cos = float(np.dot(feat.vec, entry.vec))
            color = _color_similarity(feat, entry)
            combined = 0.80 * cos + 0.20 * color
            if combined > best:
                best = combined
                best_cos = cos
        if best > -1e8:
            class_scores[cls] = best
            best_shape[cls] = best_cos
    if not class_scores:
        # Degenerate model: mark square uncertain instead of guessing.
        return PiecePrediction(".", 0.1, uncertain=True, mass=mass)

    ranked = sorted(class_scores.items(), key=lambda kv: kv[1], reverse=True)
    top_cls, top_score = ranked[0]
    second_cls, second_score = ranked[1] if len(ranked) > 1 else (".", 0.0)
    margin = top_score - second_score
    # Softmax across classes.
    temp = 0.055 if not model.heuristic else 0.085
    exps = {c: float(np.exp((s - top_score) / temp)) for c, s in class_scores.items()}
    top_prob = 1.0 / sum(exps.values())
    # Occupancy certainty: squares barely above threshold are suspicious.
    occ_cert = float(np.clip(0.55 + (mass - OCCUPANCY_THRESHOLD) / (OCCUPANCY_THRESHOLD * 1.8), 0.4, 1.0))
    confidence = top_prob * occ_cert
    if model.heuristic:
        confidence = float(np.clip(confidence * 0.82, 0.05, 0.82))
    # Flag a square when two classes are practically tied, the softmax is nearly
    # flat, or the square is only marginally occupied.  (Thresholds calibrated on
    # the bundled templates across 320–800 px synthetic boards: ~0.3% of clear
    # squares are flagged, while genuine white/black or bishop/rook ties are.)
    uncertain = (
        mass < OCCUPANCY_SOFT_HIGH and mass < OCCUPANCY_THRESHOLD * 1.35
    ) or margin < 0.010 or confidence < 0.34
    return PiecePrediction(top_cls, float(confidence), uncertain=bool(uncertain), mass=mass, runner_up=second_cls, margin=float(margin))


def recognize_grid(
    squares_rgb: list[list[np.ndarray]],
    store: CalibrationStore,
    use_templates: bool = True,
    fallback_heuristic: bool = True,
) -> GridRecognition:
    """Recognise a visual 8×8 grid of square images (row 0 = top row)."""
    if len(squares_rgb) != 8 or any(len(row) != 8 for row in squares_rgb):
        raise ValueError("Expected an 8×8 grid of squares")
    model = _get_model(store, use_templates, fallback_heuristic)
    if model is None:
        raise RecognitionUnavailable(
            "Recognition templates are disabled and heuristic fallback is unavailable. "
            "Enable templates or calibrate the board."
        )
    labels: list[list[str]] = [["." for _ in range(8)] for _ in range(8)]
    confidences: list[list[float]] = [[0.0 for _ in range(8)] for _ in range(8)]
    masses: list[list[float]] = [[0.0 for _ in range(8)] for _ in range(8)]
    uncertain: list[tuple[int, int]] = []
    conf_flat: list[float] = []
    for r in range(8):
        for c in range(8):
            pred = classify_square(squares_rgb[r][c], model)
            labels[r][c] = pred.label
            confidences[r][c] = pred.confidence
            masses[r][c] = pred.mass
            conf_flat.append(pred.confidence)
            if pred.uncertain:
                uncertain.append((r, c))
    avg = float(np.mean(conf_flat)) if conf_flat else 0.0
    min_conf = float(np.min(conf_flat)) if conf_flat else 0.0
    return GridRecognition(
        labels=labels,
        confidences=confidences,
        uncertain=uncertain,
        source=model.mode,
        average_confidence=avg,
        minimum_confidence=min_conf,
        mass_map=masses,
    )


def trimmed_confidence(grid: GridRecognition, total_conf: float | None = None) -> float:
    """Overall confidence balancing average accuracy and uncertain squares."""
    uncertain_frac = len(grid.uncertain) / 64.0
    base = grid.average_confidence if total_conf is None else total_conf
    return float(np.clip(base * (1.0 - 0.55 * uncertain_frac), 0.0, 1.0))
