"""Engine option building and line selection."""
from __future__ import annotations

import random

import pytest

from app.settings import EngineSettings, MoveBehaviorSettings, apply_preset, AppSettings
from core.game_state import CandidateLine
from engine.engine_settings import (
    analysis_limit,
    build_uci_options,
    describe_difficulty,
    select_play_line,
)


class _FakeOption:
    def __init__(self, lo, hi):
        self.min = lo
        self.max = hi


# Mirrors the option ranges reported by Stockfish 19.
SF19_OPTIONS = {
    "Threads": _FakeOption(1, 1024),
    "Hash": _FakeOption(1, 33554432),
    "Skill Level": _FakeOption(0, 20),
    "Move Overhead": _FakeOption(0, 5000),
    "UCI_LimitStrength": object(),
    "UCI_Elo": _FakeOption(1320, 3190),
}


def test_build_uci_options_maps_all_strength_fields():
    e = EngineSettings(threads=4, hash_mb=512, skill_level=13, move_overhead_ms=50, use_elo_limit=True, elo_limit=2100)
    opts = build_uci_options(e, SF19_OPTIONS)
    assert opts["Threads"] == 4
    assert opts["Hash"] == 512
    assert opts["Skill Level"] == 13
    assert opts["Move Overhead"] == 50
    assert opts["UCI_LimitStrength"] is True
    assert opts["UCI_Elo"] == 2100
    # MultiPV is managed by python-chess via engine.analysis(..., multipv=N).
    assert "MultiPV" not in opts


def test_build_uci_options_omits_elo_when_limit_disabled():
    e = EngineSettings(use_elo_limit=False, elo_limit=1500, skill_level=20)
    opts = build_uci_options(e, SF19_OPTIONS)
    assert opts["UCI_LimitStrength"] is False
    assert "UCI_Elo" not in opts
    assert opts["Skill Level"] == 20


def test_build_uci_options_clamps_to_supported_ranges():
    e = EngineSettings(threads=0, hash_mb=1, skill_level=99, use_elo_limit=True, elo_limit=300, move_overhead_ms=99999)
    opts = build_uci_options(e, SF19_OPTIONS)
    assert opts["Threads"] == 1
    assert opts["Hash"] == 1
    assert opts["Skill Level"] == 20
    assert opts["UCI_Elo"] == 1320
    assert opts["Move Overhead"] == 5000

    e2 = EngineSettings(use_elo_limit=True, elo_limit=5000)
    assert build_uci_options(e2, SF19_OPTIONS)["UCI_Elo"] == 3190


def test_build_uci_options_skips_unsupported_options():
    supported = {"Threads": _FakeOption(1, 8), "Hash": _FakeOption(1, 64)}
    opts = build_uci_options(EngineSettings(threads=2, hash_mb=32), supported)
    assert set(opts) == {"Threads", "Hash"}


def test_build_uci_options_without_supported_metadata():
    opts = build_uci_options(EngineSettings(depth=7), None)
    assert opts["Threads"] == 2 and "MultiPV" not in opts


def test_analysis_limit_uses_depth_and_time():
    lim = analysis_limit(EngineSettings(depth=9, move_time=1.25))
    assert lim.depth == 9
    assert lim.time == pytest.approx(1.25)


def test_describe_difficulty():
    s = AppSettings()
    apply_preset(s, "hard")
    text = describe_difficulty(s.engine, "hard")
    assert "Hard" in text and "Skill 11" in text and "depth 10" in text
    custom = describe_difficulty(EngineSettings(skill_level=3, depth=2, move_time=0.3, use_elo_limit=True, elo_limit=1500), "custom")
    assert custom.startswith("Custom") and "Elo" in custom


def _line(rank, cp, mate=None, uci="e2e4"):
    return CandidateLine(
        rank=rank, move_uci=uci, move_san=uci.upper(), score_cp=cp, mate_in=mate,
        score_text="", pv_uci=[uci], pv_san=[uci.upper()],
    )


def test_select_play_line_without_variability_returns_top_line():
    lines = [_line(1, 30, uci="e2e4"), _line(2, 20, uci="d2d4"), _line(3, 10, uci="g1f3")]
    mb = MoveBehaviorSettings(variability=0)
    for seed in range(20):
        assert select_play_line(lines, mb, random.Random(seed)).move_uci == "e2e4"


def test_select_play_line_edge_cases():
    mb = MoveBehaviorSettings(variability=50)
    assert select_play_line([], mb) is None
    only = [_line(1, 10)]
    assert select_play_line(only, mb).move_uci == "e2e4"


def test_select_play_line_variability_picks_among_reasonable_lines():
    lines = [
        _line(1, 30, uci="e2e4"),
        _line(2, 25, uci="d2d4"),
        _line(3, 20, uci="g1f3"),
        _line(4, -900, uci="a2a3"),  # far outside the window, must never be chosen
    ]
    mb = MoveBehaviorSettings(variability=60)
    picks = {select_play_line(lines, mb, random.Random(seed)).move_uci for seed in range(80)}
    assert picks <= {"e2e4", "d2d4", "g1f3"}
    assert "e2e4" in picks


def test_select_play_line_huge_variability_reaches_second_line_only_if_close():
    lines = [_line(1, 0, uci="e2e4"), _line(2, -2000, uci="a2a3")]
    mb = MoveBehaviorSettings(variability=100)  # window is 420 cp
    picks = {select_play_line(lines, mb, random.Random(seed)).move_uci for seed in range(30)}
    assert picks == {"e2e4"}


def test_select_play_line_mate_scores_are_preferred():
    lines = [_line(1, None, mate=3, uci="d1h5"), _line(2, 800, uci="e2e4")]
    mb = MoveBehaviorSettings(variability=100)
    picks = {select_play_line(lines, mb, random.Random(seed)).move_uci for seed in range(30)}
    assert "d1h5" in picks
