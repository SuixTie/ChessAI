"""Grid/FEN conversion, orientation resolution and end-to-end synthetic recognition."""
from __future__ import annotations

import chess
import cv2
import pytest

from tests.helpers import grid_matches_placement, render_board_image
from vision.board_analyzer import AnalyzeOptions, BoardAnalyzer
from vision.board_calibration import CalibrationStore
from vision.fen_generator import (
    ORIENTATION_THRESHOLD,
    detect_bottom,
    grid_to_placement,
    orientation_score,
    placement_to_grid,
    resolve_orientation,
    resolve_orientation_info,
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


def test_detect_bottom_only_with_confident_evidence():
    assert detect_bottom(standard_visual_grid("white")) == "white"
    assert detect_bottom(standard_visual_grid("black")) == "black"
    assert orientation_score(standard_visual_grid("white")) >= ORIENTATION_THRESHOLD
    assert orientation_score(standard_visual_grid("black")) <= -ORIENTATION_THRESHOLD
    # Kings alone move around too much to prove which colour sits at the bottom.
    kings = placement_to_grid("8/5k2/8/8/3K4/8/8/8", "white")
    assert abs(orientation_score(kings)) < ORIENTATION_THRESHOLD
    assert detect_bottom(kings) is None
    assert detect_bottom([["."] * 8 for _ in range(8)]) is None


def test_resolve_orientation_reports_resolution_in_fallbacks():
    empty = [["."] * 8 for _ in range(8)]
    unresolved = resolve_orientation_info(empty, "auto", "black", previous_resolved=False)
    assert unresolved.orientation == "black"
    assert unresolved.resolved is False and unresolved.source == "fallback" and unresolved.detected is None
    kept = resolve_orientation_info(empty, "auto", "black", previous_resolved=True)
    assert kept.orientation == "black"
    assert kept.resolved is True and kept.source == "fallback" and kept.detected is None
    explicit = resolve_orientation_info(empty, "white", "black", previous_resolved=False)
    assert explicit.orientation == "white" and explicit.resolved is True and explicit.source == "setting"
    weird = resolve_orientation_info(standard_visual_grid("white"), "weird", "black", previous_resolved=False)
    assert weird.orientation == "black" and weird.resolved is False
    evidence = resolve_orientation_info(standard_visual_grid("white"), "auto", "black", previous_resolved=False)
    assert evidence.orientation == "white"
    assert evidence.resolved is True and evidence.source == "evidence" and evidence.detected == "white"


def test_resolve_orientation_continuity_for_sparse_endgame():
    # K+P vs K: too few pawns/kings for standalone orientation evidence.
    fen = "8/5k2/8/4P3/3K4/8/8/8"
    labels = placement_to_grid(fen, "white")
    assert detect_bottom(labels) is None
    info = resolve_orientation_info(
        labels, "auto", "white", previous_placement=fen, previous_resolved=True
    )
    assert info.orientation == "white"
    assert info.resolved is True and info.source == "continuity" and info.detected is None
    # The same board shown flipped matches the previous position only when
    # read as black-at-bottom, so continuity corrects a wrong previous guess.
    flipped = placement_to_grid(fen, "black")
    stuck = resolve_orientation_info(
        flipped, "auto", "white", previous_placement=fen, previous_resolved=True
    )
    assert stuck.orientation == "black"
    assert stuck.resolved is True and stuck.source == "continuity"
    # Without a reference the ambiguous grid cannot claim a new resolution.
    bare = resolve_orientation_info(labels, "auto", "black", previous_resolved=False)
    assert bare.orientation == "black" and bare.resolved is False and bare.source == "fallback"


def test_resolve_orientation_ignores_unrelated_reference_and_uses_evidence():
    start = standard_visual_grid("white")
    info = resolve_orientation_info(
        start, "auto", "black", previous_placement="8/8/8/8/8/8/8/8", previous_resolved=True
    )
    assert info.orientation == "white"
    assert info.resolved is True and info.source == "evidence"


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


def _frame_with_overlays(
    board: chess.Board,
    *,
    orientation: str = "white",
    board_px: int = 560,
    origin: tuple[int, int] = (40, 40),
    light: str = "#F0EADF",
    dark: str = "#6E8C8C",
    dots: tuple[tuple[int, int], ...] = (),
    rings: tuple[tuple[int, int], ...] = (),
    ring_radius: float = 0.40,
    ring_thick: float = 0.06,
    ring_color: tuple[int, int, int] = (64, 64, 64),
    dot_radius: float = 0.14,
    dot_color: tuple[int, int, int] = (70, 70, 70),
) -> "np.ndarray":
    frame = render_board_image(
        board, orientation=orientation, board_px=board_px,
        roi_size=(board_px + 80, board_px + 80), board_origin=origin,
        light=light, dark=dark,
    )
    cell = board_px / 8.0
    ox, oy = origin
    for r, c in dots:
        cx = int(round(ox + (c + 0.5) * cell))
        cy = int(round(oy + (r + 0.5) * cell))
        cv2.circle(frame, (cx, cy), int(round(cell * dot_radius)), dot_color, -1, cv2.LINE_AA)
    for r, c in rings:
        cx = int(round(ox + (c + 0.5) * cell))
        cy = int(round(oy + (r + 0.5) * cell))
        cv2.circle(
            frame, (cx, cy), int(round(cell * ring_radius)), ring_color,
            max(2, int(round(cell * ring_thick))), cv2.LINE_AA,
        )
    return frame


def _visual_cells(board: chess.Board, orientation: str = "white", wanted=None):
    grid = placement_to_grid(board.board_fen(), orientation)
    cells = []
    for r in range(8):
        for c in range(8):
            label = grid[r][c]
            if wanted is None:
                if label == ".":
                    cells.append((r, c))
            elif label in wanted:
                cells.append((r, c))
    return cells


@pytest.mark.parametrize(
    "light,dark,board_px",
    [
        ("#F0EADF", "#6E8C8C", 560),
        ("#EBECD0", "#779556", 400),
        ("#F7F7F4", "#ECECE8", 560),  # near-white: outline-only white pieces
    ],
)
def test_legal_move_dots_on_empty_squares_are_ignored(store, light, dark, board_px):
    board = _midgame_board()
    dots = tuple(_visual_cells(board)[:10])
    assert len(dots) >= 6
    frame = _frame_with_overlays(board, board_px=board_px, light=light, dark=dark, dots=dots)
    result, _ = _run_analysis(frame, store)
    assert result is not None and not result.error, result.error if result else "no result"
    assert result.placement_fen == board.board_fen()
    assert result.orientation == "white"
    assert result.uncertain_cells == []
    assert result.confidence >= 0.6


@pytest.mark.parametrize(
    "light,dark,orientation,board_px,ring_radius,ring_thick",
    [
        ("#F0EADF", "#6E8C8C", "white", 560, 0.40, 0.06),
        ("#EBECD0", "#779556", "black", 400, 0.36, 0.04),
        ("#F7F7F4", "#ECECE8", "white", 560, 0.44, 0.045),
    ],
)
def test_capture_rings_around_pieces_do_not_confuse_recognition(
    store, light, dark, orientation, board_px, ring_radius, ring_thick
):
    board = _midgame_board()
    # Rings around capturable targets of every piece class (including wide
    # kings/queens and narrow bishops) on both light and dark squares.
    wanted = {"bK", "bQ", "bR", "bB", "bN", "bP", "wK", "wP"}
    rings = tuple(_visual_cells(board, orientation, wanted))
    assert len(rings) >= 8
    frame = _frame_with_overlays(
        board, orientation=orientation, board_px=board_px, light=light, dark=dark,
        rings=rings, ring_radius=ring_radius, ring_thick=ring_thick,
    )
    result, _ = _run_analysis(frame, store)
    assert result is not None and not result.error, result.error if result else "no result"
    assert result.placement_fen == board.board_fen()
    assert result.orientation == orientation
    assert result.uncertain_cells == []
    assert result.confidence >= 0.6


def test_dots_and_capture_rings_together_are_ignored(store):
    board = _midgame_board()
    dots = tuple(_visual_cells(board)[:8])
    rings = tuple(_visual_cells(board, "white", {"bQ", "bR", "bN", "bP"}))
    frame = _frame_with_overlays(board, board_px=560, dots=dots, rings=rings)
    result, _ = _run_analysis(frame, store)
    assert result is not None and not result.error, result.error if result else "no result"
    assert result.placement_fen == board.board_fen()
    assert result.uncertain_cells == []
    assert result.confidence >= 0.6


def test_auto_orientation_detects_flipped_board(store):
    board = _midgame_board()
    frame = render_board_image(board, orientation="black", board_px=560, roi_size=(700, 760), board_origin=(70, 100), pad_frac=0.03)
    result, _ = _run_analysis(frame, store, orientation_setting="auto", previous_orientation="white")
    assert result is not None and not result.error
    assert result.orientation == "black"
    assert result.placement_fen == board.board_fen()


def test_orientation_resolved_flag_for_sparse_endgame(store):
    fen = "8/5k2/8/8/3K4/8/8/8"
    board = chess.Board(None)
    board.set_board_fen(fen)
    frame = render_board_image(board, orientation="white", board_px=560, roi_size=(720, 720), board_origin=(80, 80))
    unresolved, _ = _run_analysis(
        frame, store, orientation_setting="auto", previous_orientation="white",
        previous_orientation_resolved=False,
    )
    assert unresolved is not None and not unresolved.error
    assert unresolved.placement_fen == fen
    assert unresolved.orientation == "white"
    assert unresolved.orientation_resolved is False

    carried, _ = _run_analysis(
        frame, store, orientation_setting="auto", previous_orientation="black",
        previous_orientation_resolved=True,
    )
    assert carried is not None and not carried.error
    assert carried.orientation == "black"
    assert carried.orientation_resolved is True

    # The same sparse position rendered flipped is resolved by continuity with
    # the last stable board even though the grid itself carries no evidence.
    frame_flipped = render_board_image(
        board, orientation="black", board_px=560, roi_size=(720, 720), board_origin=(80, 80)
    )
    continued, _ = _run_analysis(
        frame_flipped, store, orientation_setting="auto", previous_orientation="white",
        previous_placement=fen, previous_orientation_resolved=True,
    )
    assert continued is not None and not continued.error
    assert continued.orientation == "black"
    assert continued.orientation_resolved is True
    assert continued.placement_fen == fen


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
