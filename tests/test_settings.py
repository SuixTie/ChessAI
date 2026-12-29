"""Settings schema: sanitising, presets and persistence."""
from __future__ import annotations

import json

from app.settings import (
    DIFFICULTY_PRESETS,
    MAX_CPU_THREADS,
    AppSettings,
    EngineSettings,
    SettingsManager,
    apply_preset,
    detect_preset_for_engine,
    sanitize_settings,
)


def test_defaults_are_internally_consistent():
    s = AppSettings()
    assert s.difficulty.preset == "medium"
    # Default engine values correspond to the Medium preset.
    assert detect_preset_for_engine(s.engine) == "medium"
    assert s.move_behavior.variability == DIFFICULTY_PRESETS["medium"].variability
    assert s.move_behavior.mode == "analysis"
    assert s.appearance.theme == "dark"


def test_sanitize_clamps_and_coerces_bad_values():
    s = AppSettings()
    s.engine.threads = 9999
    s.engine.hash_mb = -50
    s.engine.multi_pv = 99
    s.engine.depth = 0
    s.engine.move_time = 1000
    s.engine.skill_level = 42
    s.engine.use_elo_limit = "yes"
    s.engine.elo_limit = 50
    s.move_behavior.mode = "hack"
    s.move_behavior.auto_side = "green"
    s.move_behavior.move_delay_min = 5.0
    s.move_behavior.move_delay_max = 0.1
    s.move_behavior.variability = -5
    s.move_behavior.click_method = "teleport"
    s.move_behavior.promotion_piece = "k"
    s.move_behavior.drag_duration = 0.0
    s.capture.region_norm = [0.9, 0.9, 0.5, 0.5]  # overflows the monitor
    s.capture.fps = 500
    s.recognition.orientation = "sideways"
    s.recognition.min_confidence = 5
    s.recognition.stable_frames = 100
    s.appearance.theme = "neon"
    s.appearance.accent = "pink"
    s.appearance.board_style = "checker"
    s.advanced.log_level = "verbose"
    s.difficulty.preset = "grandmaster"
    sanitize_settings(s)

    assert s.engine.threads == MAX_CPU_THREADS
    assert s.engine.hash_mb == 16
    assert s.engine.multi_pv == 8
    assert s.engine.depth == 1
    assert s.engine.move_time == 60.0
    assert s.engine.skill_level == 20
    assert s.engine.use_elo_limit is True
    assert s.engine.elo_limit == 1320
    assert s.move_behavior.mode == "analysis"
    assert s.move_behavior.auto_side == "turn"
    assert (s.move_behavior.move_delay_min, s.move_behavior.move_delay_max) == (0.1, 5.0)
    assert s.move_behavior.variability == 0
    assert s.move_behavior.click_method == "click"
    assert s.move_behavior.promotion_piece == "q"
    assert s.move_behavior.drag_duration == 0.05
    # Region was clamped to the monitor; width 0.1 and height 0.1 remain valid.
    assert s.capture.region_norm == [0.9, 0.9, 0.1, 0.1]
    assert s.capture.fps == 10.0
    assert s.recognition.orientation == "auto"
    assert s.recognition.min_confidence == 0.98
    assert s.recognition.stable_frames == 6
    assert s.appearance.theme == "dark"
    assert s.appearance.accent == "blue"
    assert s.appearance.board_style == "sage"
    assert s.advanced.log_level == "INFO"
    assert s.difficulty.preset == "custom"


def test_sanitize_drops_degenerate_region_and_bad_types():
    s = AppSettings.from_dict(
        {
            "capture": {"region_norm": [0.1, 0.1, 0.01, 0.01], "monitor": "x"},
            "engine": {"depth": "not-a-number", "threads": None, "hash_mb": float("nan")},
            "unknown_section": {"a": 1},
            "engine2": 5,
        }
    )
    assert s.capture.region_norm is None
    assert s.capture.monitor == 0
    assert s.engine.depth == 6  # default kept when value is unparseable
    assert s.engine.threads == 2
    assert s.engine.hash_mb == 256


def test_from_dict_ignores_unknown_keys_and_roundtrips():
    original = AppSettings()
    original.engine.depth = 14
    original.appearance.theme = "light"
    original.move_behavior.mode = "assist"
    original.capture.region_norm = [0.1, 0.2, 0.5, 0.6]
    data = original.to_dict()
    data["engine"]["bogus"] = 1
    data["move_behavior"]["mode"] = "automatic"
    restored = AppSettings.from_dict(json.loads(json.dumps(data)))
    assert restored.engine.depth == 14
    assert restored.appearance.theme == "light"
    assert restored.move_behavior.mode == "automatic"
    assert restored.capture.region_norm == [0.1, 0.2, 0.5, 0.6]


def test_presets_apply_and_detect_roundtrip():
    for key, preset in DIFFICULTY_PRESETS.items():
        s = AppSettings()
        apply_preset(s, key)
        assert s.difficulty.preset == key
        assert s.engine.skill_level == preset.skill_level
        assert s.engine.depth == preset.depth
        assert s.engine.move_time == preset.move_time
        assert s.move_behavior.variability == preset.variability
        assert detect_preset_for_engine(s.engine) == key
        # Preset values must survive sanitising unchanged.
        assert s.engine.skill_level == preset.skill_level
        assert s.engine.depth == preset.depth
        assert s.engine.move_time == preset.move_time


def test_unknown_preset_marks_custom():
    s = AppSettings()
    apply_preset(s, "does-not-exist")
    assert s.difficulty.preset == "custom"


def test_detect_preset_returns_custom_for_tweaked_engine():
    e = EngineSettings()
    e.depth = 9
    assert detect_preset_for_engine(e) == "custom"


def test_settings_manager_roundtrip(isolated_data_dir):
    mgr = SettingsManager()
    assert mgr.path == isolated_data_dir / "settings.json"
    assert mgr.path.exists()  # defaults written on first run
    s = mgr.settings.copy()
    s.engine.path = "C:/stockfish/stockfish.exe"
    s.engine.depth = 18
    s.appearance.accent = "mint"
    s.move_behavior.mode = "assist"
    assert mgr.save(s) is True

    loaded = SettingsManager().settings
    assert loaded.engine.path == "C:/stockfish/stockfish.exe"
    assert loaded.engine.depth == 18
    assert loaded.appearance.accent == "mint"
    assert loaded.move_behavior.mode == "assist"


def test_settings_manager_update_emits_changed(isolated_data_dir):
    mgr = SettingsManager()
    qapp = None
    try:
        from PySide6.QtCore import QCoreApplication

        qapp = QCoreApplication.instance() or QCoreApplication([])
    except Exception:
        pass
    seen = []
    mgr.changed.connect(seen.append)
    s = mgr.settings.copy()
    s.appearance.theme = "light"
    mgr.update(s)
    if qapp is not None:
        assert len(seen) == 1 and seen[0].appearance.theme == "light"
    assert SettingsManager().settings.appearance.theme == "light"


def test_settings_manager_accepts_utf8_bom_and_ignores_non_object(isolated_data_dir):
    isolated_data_dir.mkdir(parents=True, exist_ok=True)
    payload = {"engine": {"depth": 9}, "appearance": {"theme": "light"}}
    # ``utf-8-sig`` writes a leading BOM, like Windows PowerShell 5.1 / Notepad "UTF-8".
    (isolated_data_dir / "settings.json").write_text(json.dumps(payload), encoding="utf-8-sig")
    mgr = SettingsManager()
    assert mgr.settings.engine.depth == 9
    assert mgr.settings.appearance.theme == "light"
    assert not (isolated_data_dir / "settings.broken.json").exists()

    # A JSON array/string at the top level is not a settings object: fall back to defaults.
    (isolated_data_dir / "settings.json").write_text("[1, 2, 3]", encoding="utf-8")
    mgr2 = SettingsManager()
    assert mgr2.settings.appearance.theme == "dark"
    assert mgr2.settings.engine.depth == 6


def test_settings_manager_recovers_from_corrupt_json(isolated_data_dir):
    isolated_data_dir.mkdir(parents=True, exist_ok=True)
    (isolated_data_dir / "settings.json").write_text("{not valid json", encoding="utf-8")
    mgr = SettingsManager()
    assert mgr.settings.appearance.theme == "dark"
    assert (isolated_data_dir / "settings.broken.json").exists()
    # A fresh valid file replaced the broken one.
    assert json.loads(mgr.path.read_text(encoding="utf-8"))["version"] == 1
