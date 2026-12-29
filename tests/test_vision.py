"""Grid/FEN conversion, orientation resolution and end-to-end synthetic recognition."""
from __future__ import annotations

import chess
import pytest

from tests.helpers import grid_matches_placement, render_board_image
from vision.board_analyzer import AnalyzeOptions, BoardAnalyzer
from vision.board_calibration import CalibrationStore
from vision.fen_generator import (
    grid_to_placement,
    placement_to_grid,
    resolve_orientation,
    square_to_visual,
    standard_visual_grid,
    visual_square_index,
)
from vision.piece_recognition import RecognitionUnavailable, recognize_grid, trimmed_confidence
from vision.board_detector import split_squares, crop_board


# --------------------------------------------------------------- grid / FEN
def test_grid_roundtrip_startpos_both_orientations():
    start = chess.STARTING_BOARD_FEN
    for orientation in ("white", "black"):
        grid = placement_to_grid(start, orientation)
        assert grid == standard_visual_grid(orientation)
        assert grid_to_placement(grid, orientation) == start
        # White's pieces are at the bottom for white orientation, top for black.
        if orientation == "white":
            assert grid[7][4] == "wK" and grid[0][4] == "bK"
        else:
            # Flipped: files run right-to-left, so the e-file king sits in column 3.
            assert grid[0][3] == "wK" and grid[7][3] == "bK"
            assert grid[0][0] == "wR" and grid[7][0] == "bR"


def test_grid_roundtrip_midgame_and_empty_squares():
    b = chess.Board()
    for u in ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6", "e1g1"):
        b.push_uci(u)
    for orientation in ("white", "black"):
        grid = placement_to_grid(b.board_fen(), orientation)
        assert grid_to_placement(grid, orientation) == b.board_fen()
        # A visual grid row 0 must have exactly 8 cells.
        assert all(len(row) == 8 for row in grid)


def test_grid_to_placement_rejects_wrong_shape():
    with pytest.raises(ValueError):
        grid_to_placement([["."] * 8 for _ in range(7)])
    with pytest.raises(ValueError):
        grid_to_placement([["."] * 7 for _ in range(8)])


def test_square_mapping_is_consistent():
    for orientation in ("white", "black"):
        for sq in (chess.A1, chess.H1, chess.A8, chess.H8, chess.E2, chess.D5):
            r, c = square_to_visual(sq, orientation)
            assert visual_square_index(r, c, orientation) == sq
    assert square_to_visual(chess.E2, "white") == (6, 4)
    assert square_to_visual(chess.E2, "black") == (1, 3)


def test_explicit_orientation_setting_wins():
    labels = standard_visual_grid("white")
    assert resolve_orientation(labels, "black", "white") == "black"
    assert resolve_orientation(labels, "white", "black") == "white"


def test_auto_orientation_on_starting_position():
    assert resolve_orientation(standard_visual_grid("white"), "auto", "black") == "white"
    assert resolve_orientation(standard_visual_grid("black"), "auto", "white") == "black"


def test_auto_orientation_midgame_votes_and_fallback():
    b = chess.Board()
    for u in ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6", "e1g1"):
        b.push_uci(u)
    assert resolve_orientation(placement_to_grid(b.board_fen(), "white"), "auto", "black") == "white"
    assert resolve_orientation(placement_to_grid(b.board_fen(), "black"), "auto", "white") == "black"
    # An empty / ambiguous grid keeps the previous orientation.
    empty = [["."] * 8 for _ in range(8)]
    assert resolve_orientation(empty, "auto", "black") == "black"
    assert resolve_orientation(empty, "auto", "white") == "white"
    assert resolve_orientation(empty, "weird", "black") == "black"


# ------------------------------------------------------ synthetic recognition
@pytest.fixture(scope="module")
def store():
    return CalibrationStore()


def _midgame_board() -> chess.Board:
    b = chess.Board()
    for u in ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6", "e1g1"):
        b.push_uci(u)
    return b


def _run_analysis(frame, store, **opt_kwargs):
    options = AnalyzeOptions(**opt_kwargs)
    analyzer = BoardAnalyzer(store)
    return analyzer.analyze(frame, options)


@pytest.mark.parametrize(
    "name,board_factory,orientation,board_px,roi,origin,light,dark,bg,pad",
    [
        ("start-white", chess.Board, "white", 560, (760, 700), (100, 70), "#F0EADF", "#6E8C8C", "#1B2230", 0.02),
        ("start-green-400", chess.Board, "white", 400, (640, 480), (30, 40), "#EBECD0", "#779556", "#302E2B", 0.02),
        ("start-brown-320", chess.Board, "white", 320, (480, 400), (80, 40), "#EED8C0", "#B58863", "#FFFFFF", 0.0),
        ("midgame", _midgame_board, "white", 560, (700, 760), (70, 100), "#EAE3D2", "#5D7A78", "#10151C", 0.03),
        ("midgame-flipped", _midgame_board, "black", 560, (700, 760), (70, 100), "#EAE3D2", "#5D7A78", "#10151C", 0.03),
    ],
)
def test_end_to_end_recognition(store, name, board_factory, orientation, board_px, roi, origin, light, dark, bg, pad):
    board = board_factory()
    frame = render_board_image(
        board, orientation=orientation, board_px=board_px, roi_size=roi, board_origin=origin,
        light=light, dark=dark, bg=bg, pad_frac=pad,
    )
    result, detection = _run_analysis(frame, store)
    assert result is not None and not result.error, result.error if result else "no result"
    assert detection is not None
    assert result.placement_fen == board.board_fen(), f"{name}: got {result.placement_fen}"
    assert result.orientation == orientation, name
    assert result.source in ("builtin", "user")
    assert result.uncertain_cells == []
    assert result.confidence >= 0.6, (name, result.confidence)
    # Detected rectangle is within a few pixels of the rendered board.
    dx, dy, dw, dh = detection.rect
    assert abs(dx - origin[0]) <= 8 and abs(dy - origin[1]) <= 8
    assert abs(dw - board_px) <= 12 and abs(dh - board_px) <= 12


def test_auto_orientation_detects_flipped_board(store):
    board = _midgame_board()
    frame = render_board_image(board, orientation="black", board_px=560, roi_size=(700, 760), board_origin=(70, 100), pad_frac=0.03)
    result, _ = _run_analysis(frame, store, orientation_setting="auto", previous_orientation="white")
    assert result is not None and not result.error
    assert result.orientation == "black"
    assert result.placement_fen == board.board_fen()


def test_cached_rectangle_skips_detection(store):
    board = chess.Board()
    frame = render_board_image(board, board_px=560, roi_size=(760, 700), board_origin=(100, 70), pad_frac=0.02)
    analyzer = BoardAnalyzer(store)
    opts = AnalyzeOptions()
    first, det1 = analyzer.analyze(frame, opts)
    assert det1 is not None and first is not None
    second, det2 = analyzer.analyze(frame, opts, cached_rect=det1.rect)
    assert det2 is None
    assert second is not None and second.placement_fen == first.placement_fen
    assert second.detection_method == "cached"


def test_heuristic_fallback_source_and_confidence(store):
    frame = render_board_image(chess.Board(), board_px=560, roi_size=(760, 700), board_origin=(100, 70), pad_frac=0.02)
    result, _ = _run_analysis(frame, store, use_templates=False, fallback_heuristic=True)
    assert result is not None and not result.error
    assert result.source == "heuristic"
    # Heuristic confidences are capped and never as trusted as template matches.
    assert result.confidence <= 0.82


def test_recognition_unavailable_without_templates_and_heuristic(store):
    frame = render_board_image(chess.Board(), board_px=400, roi_size=(640, 480), board_origin=(30, 40), pad_frac=0.02)
    result, _ = _run_analysis(frame, store, use_templates=False, fallback_heuristic=False)
    assert result is not None
    assert result.source == "none" and "templates are disabled" in result.error.lower()
    assert result.placement_fen == ""


def test_heuristic_only_function_raises_when_disabled(store):
    squares = [[__import__("numpy").zeros((64, 64, 3), dtype="uint8") for _ in range(8)] for _ in range(8)]
    with pytest.raises(RecognitionUnavailable):
        recognize_grid(squares, store, use_templates=False, fallback_heuristic=False)


def test_trimmed_confidence_penalises_uncertain_squares(store):
    frame = render_board_image(chess.Board(), board_px=400, roi_size=(640, 480), board_origin=(30, 40), pad_frac=0.02)
    from vision.board_detector import BoardDetector

    det = BoardDetector(0.5).detect(frame)
    x, y, w, h = det.rect
    squares = split_squares(crop_board(frame, (x, y, w, h)), size=64)
    grid = recognize_grid(squares, store)
    base = trimmed_confidence(type(grid)(**{**grid.__dict__, "uncertain": []}))
    assert trimmed_confidence(grid) <= base + 1e-9
    assert 0.0 <= trimmed_confidence(grid) <= 1.0
