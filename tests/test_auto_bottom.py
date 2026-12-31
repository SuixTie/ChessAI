from types import SimpleNamespace

import chess
import pytest
from app.controller import AppController, AwaitingVerification
from app.settings import SettingsManager
from core.game_state import AnalysisSnapshot, BoardSnapshot
from vision.board_analyzer import RecognitionFrameResult
from vision.board_calibration import CalibrationStore
from vision.capture_worker import CaptureWorker, CaptureWorkerConfig
from vision.fen_generator import (
    detect_bottom,
    placement_to_grid,
    standard_visual_grid,
)


def _frame_result(
    placement: str,
    orientation: str,
    *,
    grid=None,
    resolved: bool = True,
    stable: bool = True,
    source: str = "builtin",
    confidence: float = 0.9,
    uncertain=(),
) -> RecognitionFrameResult:
    grid = grid if grid is not None else placement_to_grid(placement, orientation)
    return RecognitionFrameResult(
        visual_grid=grid,
        confidences=[[confidence] * 8 for _ in range(8)],
        uncertain_cells=list(uncertain),
        uncertain_squares=[],
        placement_fen=placement,
        orientation=orientation,
        confidence=confidence,
        source=source,
        board_rect=(0, 0, 640, 640),
        board_rect_abs=(0, 0, 640, 640),
        monitor_rect=(0, 0, 640, 640),
        roi_rect=(0, 0, 640, 640),
        frame_size=(640, 640),
        stable=stable,
        orientation_resolved=resolved,
    )


def _board_snapshot(
    placement: str, orientation: str, turn: str = "white", fen: str | None = None
) -> BoardSnapshot:
    board = chess.Board(None)
    board.set_board_fen(placement)
    board.turn = chess.WHITE if turn == "white" else chess.BLACK
    return BoardSnapshot(
        fen=fen or board.fen(),
        placement_fen=placement,
        turn=turn,
        orientation=orientation,
        accepted=True,
        status="ok",
        board_rect_abs=(0, 0, 640, 640),
    )


def test_auto_saved(tmp_path):
    p = tmp_path / 'settings.json'
    mgr = SettingsManager(p)
    mgr.settings.move_behavior.auto_side = 'auto'
    mgr.save()
    assert SettingsManager(p).settings.move_behavior.auto_side == 'auto'


@pytest.mark.parametrize('side,turn', [('white','white'),('white','black'),('black','white'),('black','black')])
def test_bottom_only(qapp, isolated_data_dir, side, turn):
    mgr = SettingsManager()
    mb = mgr.settings.move_behavior
    mb.mode, mb.auto_side = 'automatic', 'auto'
    mb.require_confirmation = mb.mouse_control_enabled = True
    mgr.settings.recognition.orientation = 'black' if side == 'white' else 'white'
    c = AppController(mgr)
    try:
        assert c._build_capture_config().orientation_setting == 'auto'
        board = chess.Board()
        if turn == 'black':
            board.push_uci('e2e4')
        c.chess.load_fen(board.fen())
        c.runtime.running = True
        c.state.set_board(BoardSnapshot(c.chess.fen, board.board_fen(), turn=turn,
            orientation=side, accepted=True, status='ok', board_rect_abs=(0,0,640,640)))
        live = SimpleNamespace(orientation=side, stable=True, error='', orientation_resolved=True,
            uncertain_squares=[], visual_grid=placement_to_grid(board.board_fen(),side), placement_fen=board.board_fen())
        c.runtime.live_result = live
        assert detect_bottom(live.visual_grid) == side
        analysis = AnalysisSnapshot(0,c.chess.fen, complete=True,
            play_move_uci='e2e4' if turn == 'white' else 'e7e5', play_move_san='e4' if turn=='white' else 'e5')
        c._schedule_after_analysis(analysis)
        plan = c.runtime.planned_move
        if turn != side:
            assert plan is None
            return
        assert plan is not None and c._validate_plan_ready(plan)[0]
        live.orientation = 'white' if side == 'black' else 'black'
        assert not c._validate_plan_ready(plan)[0]
        live.orientation = side
        live.visual_grid = [['.'] * 8 for _ in range(8)]
        assert not c._validate_plan_ready(plan)[0]
        live.visual_grid = placement_to_grid(board.board_fen(),side)
        live.stable = False
        assert not c._validate_plan_ready(plan)[0]
    finally:
        c.shutdown()


def test_auto_side_requires_resolved_orientation(qapp, isolated_data_dir):
    mgr = SettingsManager()
    mb = mgr.settings.move_behavior
    mb.mode, mb.auto_side = "automatic", "auto"
    mb.require_confirmation = mb.mouse_control_enabled = True
    mgr.settings.recognition.orientation = "auto"
    c = AppController(mgr)
    try:
        # Auto orientation starts unresolved: the worker must not claim one.
        assert c.runtime.orientation_known is False
        cfg = c._build_capture_config()
        assert cfg.orientation_setting == "auto"
        assert cfg.previous_orientation_resolved is False

        board = chess.Board()
        c.chess.load_fen(board.fen())
        c.runtime.running = True
        placement = board.board_fen()
        c.state.set_board(_board_snapshot(placement, "white", "white", c.chess.fen))
        grid = placement_to_grid(placement, "white")
        live = _frame_result(placement, "white", grid=grid)
        c.runtime.live_result = live
        assert c._side_block_reason(live) == ""

        analysis = AnalysisSnapshot(
            0, c.chess.fen, complete=True, play_move_uci="e2e4", play_move_san="e4"
        )
        c._schedule_after_analysis(analysis)
        plan = c.runtime.planned_move
        assert plan is not None

        # An orientation that could not be proven blocks automatic play.
        live.orientation_resolved = False
        assert "unclear" in c._side_block_reason(live).lower()
        assert not c._validate_plan_ready(plan)[0]
        live.orientation_resolved = True

        # A confident grid contradicting the claimed bottom also blocks.
        live.visual_grid = standard_visual_grid("black")
        assert "unclear" in c._side_block_reason(live).lower()
        assert not c._validate_plan_ready(plan)[0]
        live.visual_grid = grid

        # An empty grid is never treated as a resolved board.
        live.visual_grid = [["."] * 8 for _ in range(8)]
        blocked = c._side_block_reason(live)
        assert blocked and not c._validate_plan_ready(plan)[0]
        live.visual_grid = grid
        assert c._validate_plan_ready(plan)[0]
    finally:
        c.shutdown()


def test_auto_side_allows_continuity_resolved_sparse_endgame(qapp, isolated_data_dir):
    mgr = SettingsManager()
    mb = mgr.settings.move_behavior
    mb.mode, mb.auto_side = "automatic", "auto"
    mb.require_confirmation = mb.mouse_control_enabled = True
    mgr.settings.recognition.orientation = "auto"
    c = AppController(mgr)
    try:
        fen = "8/5k2/8/4P3/3K4/8/8/8"
        board = chess.Board(fen + " w - - 0 1")
        c.chess.load_fen(board.fen())
        c.runtime.running = True
        c.runtime.orientation_known = True
        placement = board.board_fen()
        c.state.set_board(_board_snapshot(placement, "white", "white", c.chess.fen))
        grid = placement_to_grid(placement, "white")
        # Sparse K+P vs K grid has no standalone orientation evidence.
        assert detect_bottom(grid) is None
        live = _frame_result(placement, "white", grid=grid, resolved=True)
        c.runtime.live_result = live
        assert c._side_block_reason(live) == ""
        analysis = AnalysisSnapshot(
            0, c.chess.fen, complete=True, play_move_uci="e5e6", play_move_san="e6"
        )
        c._schedule_after_analysis(analysis)
        plan = c.runtime.planned_move
        assert plan is not None and c._validate_plan_ready(plan)[0]
    finally:
        c.shutdown()


def test_controller_tracks_orientation_only_from_resolved_results(qapp, isolated_data_dir):
    mgr = SettingsManager()
    mb = mgr.settings.move_behavior
    mb.mode, mb.auto_side = "automatic", "auto"
    mb.require_confirmation = mb.mouse_control_enabled = True
    mgr.settings.recognition.orientation = "auto"
    c = AppController(mgr)
    try:
        c.runtime.running = True
        placement = chess.STARTING_BOARD_FEN
        # Unresolved frame never marks orientation as known.
        c._process_valid_recognition(_frame_result(placement, "black", resolved=False))
        assert c.runtime.orientation_known is False
        # A resolved frame locks the known orientation.
        c._process_valid_recognition(
            _frame_result(placement, "black", grid=standard_visual_grid("black"), resolved=True)
        )
        assert c.runtime.orientation_known is True
        assert c.runtime.previous_orientation == "black"
        assert c.state.board.orientation == "black"
        # Later unresolved frames do not revoke the known orientation.
        moved = chess.Board()
        moved.push_uci("e2e4")
        c._process_valid_recognition(_frame_result(moved.board_fen(), "black", resolved=False))
        assert c.runtime.orientation_known is True
    finally:
        c.shutdown()


def test_unstable_frame_matching_expected_move_completes_verification(qapp, isolated_data_dir):
    mgr = SettingsManager()
    mb = mgr.settings.move_behavior
    mb.mode, mb.auto_side = "automatic", "white"
    mgr.settings.recognition.orientation = "white"
    c = AppController(mgr)
    try:
        c.runtime.running = True
        before = chess.Board()
        after = before.copy()
        after.push_uci("e2e4")
        c.runtime.verification = AwaitingVerification(
            plan_id="plan-1",
            expected_placement=after.board_fen(),
            san="e4",
            fen_before=before.fen(),
            move_uci="e2e4",
        )
        c.runtime.verify_token = 7
        res = _frame_result(after.board_fen(), "white", stable=False, resolved=True)
        c._on_recognition_result(res)
        assert c.runtime.verification is None
        assert c.state.automation.state == "idle"
        assert "confirmed" in c.state.automation.message.lower()
    finally:
        c.shutdown()


def test_worker_configure_does_not_reset_stability_for_orientation_seed(qapp, isolated_data_dir):
    worker = CaptureWorker(CalibrationStore())
    try:
        base = CaptureWorkerConfig(
            active=True, monitor_index=0, region_norm=[0.1, 0.1, 0.5, 0.5],
            orientation_setting="auto", previous_orientation="white",
            previous_orientation_resolved=False,
        )
        worker.configure(base)
        _reset_det, _rescan, reset_stab = worker._consume_flags()
        assert reset_stab is True  # activating the worker legitimately resets
        worker.configure(base)
        assert worker._consume_flags()[2] is False
        # Controller updates its orientation seed without restarting stability.
        seeded = CaptureWorkerConfig(
            **{**base.__dict__, "previous_orientation": "black", "previous_orientation_resolved": True}
        )
        worker.configure(seeded)
        assert worker._consume_flags()[2] is False
        assert worker._previous_orientation == "white"  # seed only applied before first config
        # A real orientation mode change does reset the stability buffer.
        explicit = CaptureWorkerConfig(**{**base.__dict__, "orientation_setting": "black"})
        worker.configure(explicit)
        assert worker._consume_flags()[2] is True
        assert worker._previous_orientation == "black"
        assert worker._previous_orientation_resolved is True
    finally:
        worker.stop()
