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
    diff = lab - bg[None, None, :]
    # Weight chroma slightly more than raw lightness so a piece that is dark on
    # a dark square is still detected by hue/outline.
    dist = np.sqrt(diff[:, :, 0] ** 2 + 1.25 * diff[:, :, 1] ** 2 + 1.25 * diff[:, :, 2] ** 2) * 2.55
    soft = np.clip((dist - 9.0) / 24.0, 0.0, 1.0).astype(np.float32)
    binary = (dist > 15.0).astype(np.uint8)

    # Keep only plausible piece components; tiny components are coordinates,
    # compression noise or UI artefacts.
    num, labels_img, stats, centroids = cv2.connectedComponentsWithStats(binary, connectivity=8)
    keep = np.zeros_like(binary)
    keep_area = 0
    for i in range(1, num):
        area = int(stats[i, cv2.CC_STAT_AREA])
        cx, cy = centroids[i]
        if area < 22 and area < 0.15 * binary.size * 0.01:
            # allow small details only if close to a larger component later
            continue
        if cx < 5 or cx > SQUARE_SIZE - 5 or cy < 5 or cy > SQUARE_SIZE - 5:
            continue
        keep[labels_img == i] = 1
        keep_area += area
    # Include smaller satellites (crown dots, etc.) near the kept mask.
    if num > 1 and keep_area > 0:
        large_mask = cv2.dilate(keep, np.ones((11, 11), np.uint8))
        for i in range(1, num):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 6:
                continue
            comp = labels_img == i
            if np.any(large_mask[comp]):
                cx, cy = centroids[i]
                if 5 <= cx <= SQUARE_SIZE - 5 and 5 <= cy <= SQUARE_SIZE - 5:
                    keep[comp] = 1
                    keep_area += area

    if keep_area == 0:
        alpha = np.zeros((SQUARE_SIZE, SQUARE_SIZE), dtype=np.float32)
    else:
        vicinity = cv2.dilate(keep, np.ones((5, 5), np.uint8)).astype(np.float32)
        alpha = soft * vicinity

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

    # Robust occupancy mask: only clear foreground pixels that are thick enough
    # to survive a 3×3 opening.  Decorative backgrounds (paper creases, tile
    # bevels, noise gradients) stay below the threshold while piece bodies and
    # outlines are compact blobs and survive.
    strong = (dist > STRONG_DISTANCE).astype(np.uint8)
    strong = cv2.morphologyEx(strong, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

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
