"""Live Stockfish integration tests (skipped when no engine binary is available).

Point ``CHESSAI_TEST_STOCKFISH`` at a Stockfish executable to run these tests.
"""
from __future__ import annotations

import glob
import os
import tempfile
import time

import chess
import pytest

from app.settings import AppSettings, EngineSettings, MoveBehaviorSettings, SettingsManager, apply_preset
from core.game_state import BoardSnapshot, PlannedMove
from engine.analysis import AnalysisRequest, AnalysisService
from engine.engine_settings import analysis_limit, build_uci_options
from engine.stockfish_manager import find_engine, probe_engine


def _locate_engine() -> str | None:
    env = os.environ.get("CHESSAI_TEST_STOCKFISH", "").strip()
    if env and os.path.isfile(env):
        return env
    # Cached test engine from the development environment, if still present.
    for pattern in (
        os.path.join(tempfile.gettempdir(), "opencode", "stockfish_test", "**", "stockfish*.exe"),
        os.path.join(tempfile.gettempdir(), "chessai_sf_test", "**", "stockfish*.exe"),
    ):
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return hits[0]
    found = find_engine("")
    return str(found) if found else None


ENGINE = _locate_engine()
pytestmark = pytest.mark.skipif(ENGINE is None, reason="No Stockfish executable available for integration tests")


def test_probe_engine_reports_stockfish():
    probe = probe_engine(ENGINE)
    assert probe.ok, probe.error
    assert "stockfish" in probe.name.lower()
    assert probe.version


def test_probe_engine_rejects_missing_file(tmp_path):
    probe = probe_engine(tmp_path / "does-not-exist.exe")
    assert not probe.ok


def test_find_engine_uses_configured_path():
    found = find_engine(ENGINE)
    assert found is not None and str(found) == ENGINE


def _engine_settings() -> EngineSettings:
    s = AppSettings()
    apply_preset(s, "hard")
    s.engine.depth = 8
    s.engine.move_time = 1.5
    s.engine.threads = 1
    s.engine.hash_mb = 32
    return s.engine


def test_analysis_service_end_to_end(qapp):
    """Engine ready -> analysis (MultiPV) -> complete snapshot with a legal best move."""
    states: list[dict] = []
    snapshots: list = []
    errors: list = []

    svc = AnalysisService()
    svc.engineStateChanged.connect(lambda st: states.append(dict(st)))
    svc.analysisUpdate.connect(snapshots.append)
    svc.analysisComplete.connect(snapshots.append)
    svc.analysisError.connect(lambda rid, msg: errors.append((rid, msg)))

    eng = _engine_settings()
    svc.configure(ENGINE, build_uci_options(eng), new_game=True)
    svc.start()

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not any(st.get("state") == "ready" for st in states):
        qapp.processEvents()
        time.sleep(0.02)
    assert any(st.get("state") == "ready" for st in states), states
    ready = [st for st in states if st.get("state") == "ready"][-1]
    assert "stockfish" in ready.get("name", "").lower()

    board = chess.Board()
    req = AnalysisRequest(
        request_id=7, fen=board.fen(), depth=eng.depth, time_s=eng.move_time, multipv=3,
        move_behavior=MoveBehaviorSettings(variability=0), meta={},
    )
    svc.request_analysis(req)

    deadline = time.monotonic() + 20
    complete = None
    while time.monotonic() < deadline:
        qapp.processEvents()
        done = [s for s in snapshots if getattr(s, "complete", False) and s.request_id == 7]
        if done:
            complete = done[-1]
            break
        time.sleep(0.02)
    svc.shutdown()
    qapp.processEvents()

    assert not errors, errors
    assert complete is not None, "analysis did not complete in time"
    assert complete.fen == board.fen()
    assert 1 <= len(complete.lines) <= 3
    assert complete.best_move_uci and complete.play_move_uci
    move = chess.Move.from_uci(complete.best_move_uci)
    assert move in board.legal_moves
    assert complete.lines[0].move_uci == complete.best_move_uci
    assert complete.eval_text not in ("", "--")
    assert complete.depth >= 1
    # MultiPV lines are distinct moves.
    assert len({line.move_uci for line in complete.lines}) == len(complete.lines)


def test_analysis_service_cancels_and_replaces_requests(qapp):
    snapshots: list = []
    svc = AnalysisService()
    svc.analysisUpdate.connect(snapshots.append)
    svc.analysisComplete.connect(snapshots.append)

    eng = _engine_settings()
    eng.depth = 20
    eng.move_time = 8.0
    svc.configure(ENGINE, build_uci_options(eng))
    svc.start()

    board = chess.Board()
    svc.request_analysis(AnalysisRequest(1, board.fen(), 20, 8.0, 1))
    time.sleep(0.3)
    # Replace with a different position and short limit.
    board.push_uci("e2e4")
    svc.request_analysis(AnalysisRequest(2, board.fen(), 6, 0.4, 1))

    deadline = time.monotonic() + 15
    done2 = None
    while time.monotonic() < deadline:
        qapp.processEvents()
        hits = [s for s in snapshots if s.complete and s.request_id == 2]
        if hits:
            done2 = hits[-1]
            break
        time.sleep(0.02)
    svc.shutdown()
    qapp.processEvents()

    assert done2 is not None
    assert done2.fen == board.fen()
    # The stale request #1 must never complete after being replaced.
    assert not [s for s in snapshots if s.complete and s.request_id == 1]


def test_analysis_service_reports_missing_engine(qapp):
    states: list[dict] = []
    svc = AnalysisService()
    svc.engineStateChanged.connect(lambda st: states.append(dict(st)))
    svc.configure(os.path.join(tempfile.gettempdir(), "no-such-stockfish.exe"), {})
    svc.start()
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and not any(st.get("state") in ("missing", "error") for st in states):
        qapp.processEvents()
        time.sleep(0.02)
    svc.shutdown()
    qapp.processEvents()
    assert any(st.get("state") in ("missing", "error") for st in states), states


def test_expected_placement_fen_for_planned_move(qapp):
    """The verification target used after mouse execution matches python-chess."""
    board = chess.Board()
    expected = board.copy()
    expected.push_uci("e2e4")
    planned = PlannedMove(
        move_uci="e2e4", move_san="e4", fen=board.fen(),
        expected_placement_fen=expected.board_fen(), origin="assist",
    )
    assert planned.expected_placement_fen == "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR"
    snap = BoardSnapshot(fen=board.fen(), placement_fen=board.board_fen())
    assert snap.is_trusted is False  # default status idle + accepted False
