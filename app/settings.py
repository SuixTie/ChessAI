"""Persistent application settings, validation and difficulty presets.

Settings are stored as JSON in the per-user data directory.  The dataclasses in
this module are the single source of truth for the schema; UI code never writes
raw JSON directly.
"""
from __future__ import annotations

import copy
import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from app.paths import settings_path

log = logging.getLogger(__name__)

MAX_CPU_THREADS = max(1, min(64, os.cpu_count() or 1))

VALID_MODES = ("analysis", "assist", "automatic")
VALID_AUTO_SIDES = ("auto", "turn", "white", "black")
VALID_ORIENTATIONS = ("auto", "white", "black")
VALID_THEMES = ("dark", "light")
VALID_ACCENTS = ("blue", "violet", "mint", "amber")
VALID_BOARD_STYLES = ("sage", "slate", "walnut")
VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
VALID_CLICK_METHODS = ("click", "drag")
VALID_PROMOTIONS = ("q", "r", "b", "n")


@dataclass
class DifficultyPreset:
    key: str
    label: str
    level: int
    tagline: str
    description: str
    skill_level: int
    use_elo_limit: bool
    elo_limit: int
    depth: int
    move_time: float
    variability: int


DIFFICULTY_PRESETS: dict[str, DifficultyPreset] = {
    "beginner": DifficultyPreset(
        "beginner", "Beginner", 1, "Learns with you",
        "Makes simple moves and blunders occasionally. Great for learning the rules.",
        0, False, 1320, 1, 0.25, 40,
    ),
    "easy": DifficultyPreset(
        "easy", "Easy", 2, "Casual play",
        "Sees basic tactics, but still plays naturally and forgivingly.",
        2, True, 1400, 3, 0.40, 28,
    ),
    "medium": DifficultyPreset(
        "medium", "Medium", 3, "Balanced club level",
        "A solid club-level opponent. The default for everyday practice.",
        6, True, 1800, 6, 0.80, 15,
    ),
    "hard": DifficultyPreset(
        "hard", "Hard", 4, "Strong tactical play",
        "Finds most tactics and punishes mistakes quickly.",
        11, False, 2000, 10, 1.20, 8,
    ),
    "expert": DifficultyPreset(
        "expert", "Expert", 5, "Deep positional understanding",
        "Very strong analysis with a deeper search and little randomness.",
        16, False, 2400, 16, 2.00, 3,
    ),
    "maximum": DifficultyPreset(
        "maximum", "Maximum Strength", 6, "Full Stockfish power",
        "No handicap and no added variability. Uses your full depth and time limits.",
        20, False, 3190, 22, 3.00, 0,
    ),
}


@dataclass
class GeneralSettings:
    start_minimized: bool = False
    minimize_to_tray: bool = True
    close_to_tray: bool = False
    auto_scan_on_start: bool = False


@dataclass
class EngineSettings:
    path: str = ""
    threads: int = min(2, MAX_CPU_THREADS)
    hash_mb: int = 256
    multi_pv: int = 3
    depth: int = 6
    move_time: float = 0.8
    skill_level: int = 6
    use_elo_limit: bool = True
    elo_limit: int = 1800
    move_overhead_ms: int = 20


@dataclass
class DifficultySettings:
    preset: str = "medium"


@dataclass
class MoveBehaviorSettings:
    mode: str = "analysis"
    require_confirmation: bool = True
    mouse_control_enabled: bool = True
    auto_side: str = "turn"
    move_delay_min: float = 0.25
    move_delay_max: float = 0.90
    variability: int = 15
    click_method: str = "click"
    drag_duration: float = 0.18
    promotion_piece: str = "q"
    verify_moves: bool = True
    move_timeout: float = 3.0
    auto_stop_on_error: bool = True


@dataclass
class CaptureSettings:
    monitor: int = 0
    region_norm: list[float] | None = None
    fps: float = 2.0
    auto_update: bool = True
    auto_detect_board: bool = True


@dataclass
class RecognitionSettings:
    orientation: str = "auto"
    detection_sensitivity: float = 0.5
    min_confidence: float = 0.60
    stable_frames: int = 2
    use_templates: bool = True
    fallback_heuristic: bool = True


@dataclass
class AppearanceSettings:
    theme: str = "dark"
    accent: str = "mint"
    surface_opacity: int = 88
    animations: bool = True
    show_coordinates: bool = True
    show_best_move_arrow: bool = True
    board_style: str = "sage"


@dataclass
class AdvancedSettings:
    log_level: str = "INFO"
    auto_restart_engine: bool = True
    resource_poll_interval: float = 2.0
    save_debug_frames: bool = False


@dataclass
class AppSettings:
    version: int = 1
    general: GeneralSettings = field(default_factory=GeneralSettings)
    engine: EngineSettings = field(default_factory=EngineSettings)
    difficulty: DifficultySettings = field(default_factory=DifficultySettings)
    move_behavior: MoveBehaviorSettings = field(default_factory=MoveBehaviorSettings)
    capture: CaptureSettings = field(default_factory=CaptureSettings)
    recognition: RecognitionSettings = field(default_factory=RecognitionSettings)
    appearance: AppearanceSettings = field(default_factory=AppearanceSettings)
    advanced: AdvancedSettings = field(default_factory=AdvancedSettings)

    def copy(self) -> "AppSettings":
        return copy.deepcopy(self)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AppSettings":
        result = cls()
        if not isinstance(data, dict):
            return result
        for section_field in fields(cls):
            if section_field.name == "version":
                continue
            section_type = section_field.type
            raw = data.get(section_field.name)
            if not isinstance(raw, dict):
                continue
            current = getattr(result, section_field.name)
            valid_names = {f.name for f in fields(current)}
            for key, value in raw.items():
                if key not in valid_names:
                    continue
                try:
                    setattr(current, key, value)
                except Exception:  # pragma: no cover - defensive
                    log.debug("Ignoring invalid setting %s.%s", section_field.name, key)
        sanitize_settings(result)
        return result


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _to_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return default


def _to_float(value: Any, default: float) -> float:
    try:
        number = float(value)
        if number != number:  # NaN
            return default
        return number
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def sanitize_settings(s: AppSettings) -> AppSettings:
    """Clamp and coerce every value so malformed JSON can never crash the app."""
    g = s.general
    g.start_minimized = _to_bool(g.start_minimized, False)
    g.minimize_to_tray = _to_bool(g.minimize_to_tray, True)
    g.close_to_tray = _to_bool(g.close_to_tray, False)
    g.auto_scan_on_start = False  # Ignore legacy startup capture requests.

    e = s.engine
    e.path = str(e.path or "").strip()
    e.threads = int(_clamp(_to_int(e.threads, 2), 1, MAX_CPU_THREADS))
    e.hash_mb = int(_clamp(_to_int(e.hash_mb, 256), 16, 32768))
    e.multi_pv = int(_clamp(_to_int(e.multi_pv, 3), 1, 8))
    # Fallback values mirror the EngineSettings dataclass defaults (Medium preset).
    e.depth = int(_clamp(_to_int(e.depth, 6), 1, 40))
    e.move_time = round(_clamp(_to_float(e.move_time, 0.8), 0.05, 60.0), 2)
    e.skill_level = int(_clamp(_to_int(e.skill_level, 6), 0, 20))
    e.use_elo_limit = _to_bool(e.use_elo_limit, True)
    e.elo_limit = int(_clamp(_to_int(e.elo_limit, 1800), 1320, 3190))
    e.move_overhead_ms = int(_clamp(_to_int(e.move_overhead_ms, 20), 0, 1000))

    d = s.difficulty
    d.preset = str(d.preset or "custom").lower()
    if d.preset not in DIFFICULTY_PRESETS and d.preset != "custom":
        d.preset = "custom"

    m = s.move_behavior
    m.mode = m.mode if m.mode in VALID_MODES else "analysis"
    m.require_confirmation = _to_bool(m.require_confirmation, True)
    m.mouse_control_enabled = _to_bool(m.mouse_control_enabled, True)
    m.auto_side = m.auto_side if m.auto_side in VALID_AUTO_SIDES else "turn"
    m.move_delay_min = round(_clamp(_to_float(m.move_delay_min, 0.25), 0.0, 15.0), 2)
    m.move_delay_max = round(_clamp(_to_float(m.move_delay_max, 0.9), 0.0, 20.0), 2)
    if m.move_delay_min > m.move_delay_max:
        m.move_delay_min, m.move_delay_max = m.move_delay_max, m.move_delay_min
    m.variability = int(_clamp(_to_int(m.variability, 0), 0, 100))
    m.click_method = m.click_method if m.click_method in VALID_CLICK_METHODS else "click"
    m.drag_duration = round(_clamp(_to_float(m.drag_duration, 0.18), 0.05, 1.5), 2)
    m.promotion_piece = m.promotion_piece if m.promotion_piece in VALID_PROMOTIONS else "q"
    m.verify_moves = _to_bool(m.verify_moves, True)
    m.move_timeout = round(_clamp(_to_float(m.move_timeout, 3.0), 1.0, 20.0), 2)
    m.auto_stop_on_error = _to_bool(m.auto_stop_on_error, True)

    c = s.capture
    c.monitor = max(0, _to_int(c.monitor, 0))
    region = c.region_norm
    if isinstance(region, (list, tuple)) and len(region) == 4:
        try:
            x, y, w, h = (float(v) for v in region)
            x = _clamp(x, 0.0, 1.0)
            y = _clamp(y, 0.0, 1.0)
            w = _clamp(w, 0.0, 1.0 - x)
            h = _clamp(h, 0.0, 1.0 - y)
            c.region_norm = [round(x, 6), round(y, 6), round(w, 6), round(h, 6)] if w >= 0.04 and h >= 0.04 else None
        except (TypeError, ValueError):
            c.region_norm = None
    else:
        c.region_norm = None
    c.fps = round(_clamp(_to_float(c.fps, 2.0), 0.5, 10.0), 2)
    c.auto_update = _to_bool(c.auto_update, True)
    c.auto_detect_board = _to_bool(c.auto_detect_board, True)

    r = s.recognition
    r.orientation = r.orientation if r.orientation in VALID_ORIENTATIONS else "auto"
    r.detection_sensitivity = round(_clamp(_to_float(r.detection_sensitivity, 0.5), 0.0, 1.0), 2)
    r.min_confidence = round(_clamp(_to_float(r.min_confidence, 0.6), 0.2, 0.98), 2)
    r.stable_frames = int(_clamp(_to_int(r.stable_frames, 2), 1, 6))
    r.use_templates = _to_bool(r.use_templates, True)
    r.fallback_heuristic = _to_bool(r.fallback_heuristic, True)

    a = s.appearance
    a.surface_opacity = int(_clamp(_to_int(a.surface_opacity, 88), 60, 100))
    a.theme = a.theme if a.theme in VALID_THEMES else "dark"
    a.accent = a.accent if a.accent in VALID_ACCENTS else "blue"
    a.animations = _to_bool(a.animations, True)
    a.show_coordinates = _to_bool(a.show_coordinates, True)
    a.show_best_move_arrow = _to_bool(a.show_best_move_arrow, True)
    a.board_style = a.board_style if a.board_style in VALID_BOARD_STYLES else "sage"

    ad = s.advanced
    ad.log_level = str(ad.log_level or "INFO").upper()
    if ad.log_level not in VALID_LOG_LEVELS:
        ad.log_level = "INFO"
    ad.auto_restart_engine = _to_bool(ad.auto_restart_engine, True)
    ad.resource_poll_interval = round(_clamp(_to_float(ad.resource_poll_interval, 2.0), 1.0, 10.0), 1)
    ad.save_debug_frames = _to_bool(ad.save_debug_frames, False)
    return s


def apply_preset(settings: AppSettings, preset_key: str) -> AppSettings:
    """Apply a difficulty preset to the engine (and recommended variability)."""
    key = str(preset_key).lower()
    if key not in DIFFICULTY_PRESETS:
        settings.difficulty.preset = "custom"
        return settings
    preset = DIFFICULTY_PRESETS[key]
    e = settings.engine
    e.skill_level = preset.skill_level
    e.use_elo_limit = preset.use_elo_limit
    e.elo_limit = preset.elo_limit
    e.depth = preset.depth
    e.move_time = preset.move_time
    settings.move_behavior.variability = preset.variability
    settings.difficulty.preset = key
    sanitize_settings(settings)
    return settings


def detect_preset_for_engine(engine: EngineSettings) -> str:
    """Return a preset key matching engine strength fields, or 'custom'."""
    for key, p in DIFFICULTY_PRESETS.items():
        if (
            engine.skill_level == p.skill_level
            and engine.use_elo_limit == p.use_elo_limit
            and engine.elo_limit == p.elo_limit
            and engine.depth == p.depth
            and abs(engine.move_time - p.move_time) < 1e-6
        ):
            return key
    return "custom"


class SettingsManager(QObject):
    """Loads, validates and atomically saves :class:`AppSettings`."""

    changed = Signal(object)
    saved = Signal(object)

    def __init__(self, path: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = Path(path) if path else settings_path()
        self.settings: AppSettings = AppSettings()
        self.load()

    def load(self) -> AppSettings:
        data: dict[str, Any] | None = None
        if self.path.exists():
            try:
                # utf-8-sig transparently accepts a UTF-8 BOM (Notepad and other
                # editors may add one); ValueError covers JSON and decode errors.
                data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                log.warning("Could not read settings %s: %s — using defaults", self.path, exc)
                self._backup_broken_file()
        if data is not None and not isinstance(data, dict):
            log.warning("Ignoring settings file %s: top-level JSON value is not an object", self.path)
            data = None
        self.settings = AppSettings.from_dict(data)
        if data is None:
            self.save(self.settings, emit=False)
        return self.settings

    def _backup_broken_file(self) -> None:
        try:
            broken = self.path.with_suffix(".broken.json")
            self.path.replace(broken)
        except OSError:
            pass

    def save(self, settings: AppSettings | None = None, emit: bool = True) -> bool:
        if settings is not None:
            self.settings = settings
        sanitize_settings(self.settings)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps(self.settings.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
        except OSError as exc:
            log.error("Failed to save settings to %s: %s", self.path, exc)
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            return False
        return True

    def update(self, new_settings: AppSettings) -> AppSettings:
        self.settings = sanitize_settings(new_settings)
        self.save(self.settings)
        self.changed.emit(self.settings)
        return self.settings

    def reset_defaults(self) -> AppSettings:
        defaults = AppSettings()
        sanitize_settings(defaults)
        return defaults
