"""Persistent calibration templates for piece recognition.

Built-in templates are generated from the bundled open-source Cburnett SVG
pieces (see ``scripts/generate_assets.py``).  User calibration samples are
stored as 64×64 RGB square crops in the per-user calibration directory.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

from app.paths import builtin_templates_path, calibration_dir

log = logging.getLogger(__name__)

PIECE_CLASSES: tuple[str, ...] = (
    "wK", "wQ", "wR", "wB", "wN", "wP",
    "bK", "bQ", "bR", "bB", "bN", "bP",
)
PIECE_CLASS_SET = set(PIECE_CLASSES)
MAX_USER_SAMPLES_PER_CLASS = 8


def _normalise_sample(rgb: np.ndarray) -> np.ndarray | None:
    if rgb is None:
        return None
    arr = np.asarray(rgb)
    if arr.ndim != 3 or arr.shape[2] < 3 or arr.shape[0] < 16 or arr.shape[1] < 16:
        return None
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    arr = arr[:, :, :3]
    if arr.shape[0] != 64 or arr.shape[1] != 64:
        import cv2

        arr = cv2.resize(arr, (64, 64), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(arr)


class CalibrationStore:
    """Thread-safe repository of built-in and user supplied piece templates."""

    def __init__(self, user_path: Path | None = None, builtin_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._user_path = Path(user_path) if user_path else calibration_dir() / "user_templates.npz"
        self._builtin_path = Path(builtin_path) if builtin_path else builtin_templates_path()
        self._builtin: dict[str, list[np.ndarray]] = {c: [] for c in PIECE_CLASSES}
        self._user: dict[str, list[np.ndarray]] = {c: [] for c in PIECE_CLASSES}
        self._version = 0
        self._load_builtin()
        self._load_user()

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def _bump(self) -> None:
        self._version += 1

    # ------------------------------------------------------------- built-in
    def _load_builtin(self) -> None:
        if not self._builtin_path.exists():
            log.warning("Built-in templates not found: %s", self._builtin_path)
            return
        try:
            with np.load(self._builtin_path, allow_pickle=False) as data:
                for key in data.files:
                    cls = key[:2]
                    if cls not in PIECE_CLASS_SET:
                        continue
                    arr = _normalise_sample(data[key])
                    if arr is not None:
                        self._builtin[cls].append(arr)
        except Exception as exc:  # pragma: no cover - corrupt resource
            log.error("Could not load built-in templates: %s", exc)
        log.info("Loaded built-in templates: %d samples", sum(len(v) for v in self._builtin.values()))

    # ------------------------------------------------------------------ user
    def _load_user(self) -> None:
        if not self._user_path.exists():
            return
        try:
            with np.load(self._user_path, allow_pickle=False) as data:
                for key in data.files:
                    cls = key[:2]
                    if cls not in PIECE_CLASS_SET:
                        continue
                    arr = _normalise_sample(data[key])
                    if arr is not None and len(self._user[cls]) < MAX_USER_SAMPLES_PER_CLASS:
                        self._user[cls].append(arr)
            log.info("Loaded user calibration templates: %d samples", self.user_sample_count())
        except Exception as exc:
            log.warning("Could not load user calibration %s: %s", self._user_path, exc)
            self._user = {c: [] for c in PIECE_CLASSES}

    def save(self) -> bool:
        with self._lock:
            arrays: dict[str, np.ndarray] = {}
            for cls, samples in self._user.items():
                for i, sample in enumerate(samples):
                    arrays[f"{cls}__{i}"] = sample
            tmp = self._user_path.with_suffix(".tmp.npz")
            try:
                self._user_path.parent.mkdir(parents=True, exist_ok=True)
                if arrays:
                    np.savez_compressed(tmp, **arrays)
                else:
                    # An empty archive still marks "no custom calibration".
                    np.savez_compressed(tmp, __empty__=np.zeros((1,), dtype=np.uint8))
                import os

                os.replace(tmp, self._user_path)
                return True
            except OSError as exc:
                log.error("Could not save calibration %s: %s", self._user_path, exc)
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass
                return False

    def has_user_templates(self) -> bool:
        with self._lock:
            return any(self._user[c] for c in PIECE_CLASSES)

    def user_sample_count(self) -> int:
        with self._lock:
            return sum(len(self._user[c]) for c in PIECE_CLASSES)

    def user_classes(self) -> list[str]:
        with self._lock:
            return [c for c in PIECE_CLASSES if self._user[c]]

    def clear_user(self) -> None:
        """Delete all custom samples and remove the calibration file from disk."""
        with self._lock:
            self._user = {c: [] for c in PIECE_CLASSES}
            self._bump()
        self._remove_user_file()

    def _remove_user_file(self) -> None:
        try:
            if self._user_path.exists():
                self._user_path.unlink()
        except OSError as exc:  # pragma: no cover - filesystem errors are logged
            log.warning("Could not delete %s: %s", self._user_path, exc)

    def add_samples(self, samples: dict[str, list[np.ndarray]], replace: bool = False) -> int:
        """Add calibration square crops. Returns number of accepted samples."""
        accepted = 0
        changed = False
        with self._lock:
            for cls, lst in samples.items():
                if cls not in PIECE_CLASS_SET:
                    continue
                if replace and self._user[cls]:
                    self._user[cls] = []
                    changed = True
                for raw in lst:
                    arr = _normalise_sample(raw)
                    if arr is None:
                        continue
                    # Avoid nearly identical duplicates (keeps prediction fast).
                    duplicate = any(
                        float(np.mean(np.abs(arr.astype(np.float32) - ex.astype(np.float32)))) < 2.0
                        for ex in self._user[cls]
                    )
                    if duplicate:
                        continue
                    self._user[cls].append(arr)
                    accepted += 1
                    if len(self._user[cls]) > MAX_USER_SAMPLES_PER_CLASS:
                        self._user[cls].pop(0)
            if accepted or changed:
                self._bump()
        if accepted or changed:
            self.save()
        return accepted

    def replace_all(self, samples: dict[str, list[np.ndarray]]) -> int:
        with self._lock:
            self._user = {c: [] for c in PIECE_CLASSES}
            self._bump()
        return self.add_samples(samples, replace=False)

    # -------------------------------------------------------------- effective
    def effective_samples(self, use_builtin: bool = True) -> tuple[dict[str, list[tuple[np.ndarray, str]]], str]:
        """Return ({class: [(sample, source), ...]}, mode).

        User templates override built-in templates class by class, so a partial
        custom calibration still benefits from bundled templates for missing
        classes.  ``mode`` is 'user', 'builtin' or 'none'.
        """
        with self._lock:
            result: dict[str, list[tuple[np.ndarray, str]]] = {}
            has_user = self.has_user_templates()
            has_builtin = any(self._builtin[c] for c in PIECE_CLASSES)
            for cls in PIECE_CLASSES:
                entries: list[tuple[np.ndarray, str]] = []
                if self._user[cls]:
                    entries.extend((s, "user") for s in self._user[cls])
                elif use_builtin and self._builtin[cls]:
                    entries.extend((s, "builtin") for s in self._builtin[cls])
                result[cls] = entries
            if has_user:
                mode = "user"
            elif use_builtin and has_builtin:
                mode = "builtin"
            else:
                mode = "none"
            return result, mode

    def builtin_samples(self) -> dict[str, list[np.ndarray]]:
        with self._lock:
            return {c: list(self._builtin[c]) for c in PIECE_CLASSES}

    def clear_all(self) -> None:
        with self._lock:
            self._user = {c: [] for c in PIECE_CLASSES}
            self._bump()
        self._remove_user_file()
