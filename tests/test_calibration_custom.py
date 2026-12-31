"""Regression tests for custom piece sets and the calibration workflow.

``tests/fixtures/fantasy_board.jpg`` is a real captured mid-game board with a
stylised green/cream fantasy piece set and creased square textures.  It crashed
the old occupancy heuristic (empty squares appeared occupied) and is the
reference case for teaching templates from a known mid-game position.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import chess
import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtTest import QTest

from app.controller import AppController
from app.settings import SettingsManager
from ui.calibration_dialog import DEFAULT_HINT, PIECE_NAMES, CalibrationCanvas, CalibrationDialog
from ui.dialogs import FenDialog
from ui.styles.theme import apply_theme
from vision.board_analyzer import AnalyzeOptions, BoardAnalyzer
from vision.board_calibration import CalibrationStore
from vision.board_detector import crop_board, split_squares
from vision.fen_generator import grid_to_placement, placement_to_grid

ROOT = Path(__file__).resolve().parent.parent
FANTASY_BOARD = ROOT / "tests" / "fixtures" / "fantasy_board.jpg"
FANTASY_FEN = "rnbqkbnr/1p2pppp/p1p5/3p4/4P3/2N2N2/PPPP1PPP/R1BQKB1R b KQkq - 0 3"
FANTASY_PLACEMENT = FANTASY_FEN.split()[0]
FANTASY_GRID = [
    ["bR", "bN", "bB", "bQ", "bK", "bB", "bN", "bR"],
    [".", "bP", ".", ".", "bP", "bP", "bP", "bP"],
    ["bP", ".", "bP", ".", ".", ".", ".", "."],
    [".", ".", ".", "bP", ".", ".", ".", "."],
    [".", ".", ".", ".", "wP", ".", ".", "."],
    [".", ".", "wN", ".", ".", "wN", ".", "."],
    ["wP", "wP", "wP", "wP", ".", "wP", "wP", "wP"],
    ["wR", ".", "wB", "wQ", "wK", "wB", ".", "wR"],
]


def _imread(path: Path) -> np.ndarray:
    """Read an image regardless of non-ASCII characters in the project path."""
    data = np.fromfile(str(path), dtype=np.uint8)
    frame = cv2.imdecode(data, cv2.IMREAD_COLOR)
    assert frame is not None, f"Missing fixture {path}"
    return frame


@pytest.fixture(scope="module")
def fantasy_frame() -> np.ndarray:
    return _imread(FANTASY_BOARD)


def _analyzer(tmp_path) -> BoardAnalyzer:
    return BoardAnalyzer(CalibrationStore(user_path=tmp_path / "user_templates.npz"))


def _fantasy_context(tmp_path, frame: np.ndarray):
    analyzer = _analyzer(tmp_path)
    h, w = frame.shape[:2]
    return analyzer.calibration_context(
        frame, AnalyzeOptions(), 0, (0, 0, w, h), (0, 0, w, h)
    )


def _fantasy_squares_and_rect(tmp_path, frame: np.ndarray):
    analyzer = _analyzer(tmp_path)
    result, detection = analyzer.analyze(frame, AnalyzeOptions())
    assert result is not None and not result.error and detection is not None
    squares = split_squares(crop_board(frame, detection.rect), size=64)
    return squares, detection.rect


class _StubController:
    """Records calibration calls; enough for dialog-only tests."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reset_count = 0
        self.summary = {"has_user": False, "samples": 0, "classes": []}
        self.state = SimpleNamespace(board=SimpleNamespace(fen=chess.STARTING_FEN))
        self.chess = SimpleNamespace(fen=chess.STARTING_FEN)

    def calibration_summary(self) -> dict:
        return dict(self.summary)

    def reset_calibration(self) -> None:
        self.reset_count += 1
        self.summary = {"has_user": False, "samples": 0, "classes": []}

    def apply_calibration(self, labels, orientation, **kwargs) -> None:
        self.calls.append(
            {"labels": [row[:] for row in labels], "orientation": orientation, **kwargs}
        )


@pytest.fixture()
def dark_theme(qapp):
    apply_theme("dark", "blue")
    yield


# ---------------------------------------------------------------------------
# Recognition on the supplied fantasy board
# ---------------------------------------------------------------------------


def test_fantasy_fixture_matches_documented_position():
    assert grid_to_placement(FANTASY_GRID, "white") == FANTASY_PLACEMENT
    assert sum(cell != "." for row in FANTASY_GRID for cell in row) == 32


def test_textured_fantasy_board_occupancy_is_exact_with_bundled_templates(tmp_path, fantasy_frame):
    analyzer = _analyzer(tmp_path)
    result, detection = analyzer.analyze(fantasy_frame, AnalyzeOptions())
    assert result is not None and not result.error
    assert detection is not None

    # Creased light square textures used to trigger false foreground mass on
    # empty squares.  Occupancy must now match the real board exactly.
    predicted_occupied = [[cell != "." for cell in row] for row in result.visual_grid]
    true_occupied = [[cell != "." for cell in row] for row in FANTASY_GRID]
    assert predicted_occupied == true_occupied
    assert result.source == "builtin"

    # Bundled Cburnett shapes do not match this fantasy art: the result must be
    # low-confidence (so the app routes it to Review) instead of silently trusted.
    assert result.confidence < 0.60
    assert len(result.uncertain_cells) > 0


def test_learning_from_known_fantasy_position_recognises_all_squares(tmp_path, fantasy_frame):
    squares, rect = _fantasy_squares_and_rect(tmp_path, fantasy_frame)
    store = CalibrationStore(user_path=tmp_path / "learned.npz")
    samples: dict[str, list[np.ndarray]] = {}
    for r in range(8):
        for c in range(8):
            label = FANTASY_GRID[r][c]
            if label == ".":
                continue
            bucket = samples.setdefault(label, [])
            if len(bucket) < 4:  # same cap the controller uses when applying
                bucket.append(squares[r][c])
    assert store.replace_all(samples) == 24

    analyzer = BoardAnalyzer(store)
    result, detection = analyzer.analyze(fantasy_frame, AnalyzeOptions(), cached_rect=rect)
    assert detection is None
    assert result is not None and not result.error
    assert result.visual_grid == FANTASY_GRID
    assert result.placement_fen == FANTASY_PLACEMENT
    assert result.source == "user"
    assert result.confidence >= 0.70
    assert result.uncertain_cells == []


# ---------------------------------------------------------------------------
# Controller: what gets learned
# ---------------------------------------------------------------------------


def test_controller_calibration_learns_only_edited_cells_or_a_whole_preset(
    qapp, isolated_data_dir, tmp_path, fantasy_frame
):
    squares, rect = _fantasy_squares_and_rect(tmp_path, fantasy_frame)
    manager = SettingsManager()
    controller = AppController(manager)
    try:
        # Manual mode: only the corrected square is sampled, never the other
        # still-misrecognised squares on the board.
        controller.apply_calibration(
            FANTASY_GRID,
            "white",
            squares_rgb=squares,
            learn=True,
            replace_all=False,
            confidence=0.5,
            learn_cells={(6, 0)},
        )
        assert controller.store.user_sample_count() == 1
        assert controller.store.user_classes() == ["wP"]

        # Manual Apply with no edits learns nothing (no template poisoning).
        controller.store.clear_user()
        controller.apply_calibration(
            FANTASY_GRID,
            "white",
            squares_rgb=squares,
            learn=True,
            replace_all=False,
            confidence=0.5,
            learn_cells=set(),
        )
        assert controller.store.user_sample_count() == 0

        # Preset/FEN mode: every labelled piece is learned and old samples replaced.
        controller.apply_calibration(
            FANTASY_GRID,
            "white",
            squares_rgb=squares,
            learn=True,
            replace_all=True,
            confidence=1.0,
            learn_cells=None,
        )
        summary = controller.calibration_summary()
        assert summary["has_user"] is True
        assert len(summary["classes"]) == 12
        # Up to 8 samples per class (alternating light/dark squares): no class
        # on this board has more than 8 pieces, so all 32 pieces are learned.
        assert summary["samples"] == 32
        assert controller.state.board.placement_fen == FANTASY_PLACEMENT
        assert controller.state.board.confidence == 1.0
        assert controller.state.board.recognition_source == "user"

        # The persisted templates immediately recognise the real board exactly.
        result, _ = BoardAnalyzer(controller.store).analyze(
            fantasy_frame, AnalyzeOptions(), cached_rect=rect
        )
        assert result is not None and not result.error
        assert result.visual_grid == FANTASY_GRID
        assert result.confidence >= 0.70
        assert result.uncertain_cells == []
    finally:
        controller.shutdown()


# ---------------------------------------------------------------------------
# Calibration canvas & dialog
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("size", [(560, 380), (731, 523), (900, 600)])
def test_calibration_badges_stay_inside_squares_and_clear_of_uncertainty_dots(
    dark_theme, tmp_path, fantasy_frame, size
):
    ctx = _fantasy_context(tmp_path, fantasy_frame)
    canvas = CalibrationCanvas(ctx)
    try:
        canvas.resize(*size)
        canvas.set_preset_placement(FANTASY_PLACEMENT)
        canvas._uncertain = {(r, c) for r in range(8) for c in range(8)}
        _target, board, cw, ch = canvas._layout()
        fm = QFontMetrics(canvas._label_font())
        shown = 0
        for r in range(8):
            for c in range(8):
                badge = canvas.label_badge_rect(r, c, board, cw, ch, fm)
                if FANTASY_GRID[r][c] == ".":
                    assert badge is None
                    continue
                if badge is None:
                    continue
                shown += 1
                cell = QRectF(board.left() + c * cw, board.top() + r * ch, cw, ch)
                assert cell.contains(badge), (r, c, badge, cell)
                center = canvas._dot_center(board, r, c, cw, ch)
                dot_box = QRectF(
                    center.x() - canvas.DOT_RADIUS,
                    center.y() - canvas.DOT_RADIUS,
                    2 * canvas.DOT_RADIUS,
                    2 * canvas.DOT_RADIUS,
                )
                assert not badge.intersects(dot_box), (r, c, badge, dot_box)
        if size in ((731, 523), (900, 600)):
            assert shown == 32
    finally:
        canvas.deleteLater()


def test_calibration_canvas_preset_rotates_with_orientation_and_resets(
    dark_theme, tmp_path, fantasy_frame
):
    ctx = _fantasy_context(tmp_path, fantasy_frame)
    canvas = CalibrationCanvas(ctx)
    try:
        canvas.resize(900, 600)
        original = [row[:] for row in ctx.grid.labels]
        canvas.set_preset_placement(FANTASY_PLACEMENT)
        assert canvas.labels() == FANTASY_GRID
        assert canvas.edited_cells() == set()
        assert canvas.preset_placement() == FANTASY_PLACEMENT

        canvas.set_orientation("black")
        assert canvas.labels() == placement_to_grid(FANTASY_PLACEMENT, "black")
        assert grid_to_placement(canvas.labels(), "black") == FANTASY_PLACEMENT
        canvas.set_orientation("white")
        assert canvas.labels() == FANTASY_GRID

        canvas.reset()
        assert canvas.preset_placement() is None
        assert canvas.labels() == original
        assert canvas.edited_cells() == set()
    finally:
        canvas.deleteLater()


def test_calibration_dialog_fen_load_orientation_invalid_and_apply(
    dark_theme, tmp_path, fantasy_frame
):
    ctx = _fantasy_context(tmp_path, fantasy_frame)
    original = [row[:] for row in ctx.grid.labels]
    stub = _StubController()
    dlg = CalibrationDialog(None, stub, ctx)
    try:
        assert dlg.fen_btn.text().startswith("Load FEN")
        assert dlg._apply_loaded_fen(FANTASY_FEN) is True
        assert dlg._preset_kind == "fen"
        assert dlg.canvas.labels() == FANTASY_GRID
        assert dlg.canvas.edited_cells() == set()
        assert "FEN" in dlg.canvas._status_text
        assert dlg.error_label.isHidden()

        # Invalid FEN keeps the dialog usable and reports the problem inline.
        assert dlg._apply_loaded_fen("not a fen") is False
        assert "Invalid FEN" in dlg.error_label.text()
        assert not dlg.error_label.isHidden()
        assert dlg.canvas.labels() == FANTASY_GRID

        # Orientation flips the loaded position, not the labels in place.
        dlg._set_orientation("black")
        assert dlg.canvas.labels() == placement_to_grid(FANTASY_PLACEMENT, "black")
        dlg._set_orientation("white")
        assert dlg.canvas.labels() == FANTASY_GRID

        # Reset edits drops the preset and restores the recognised grid.
        dlg._reset_edits()
        assert dlg._preset_kind is None
        assert dlg.canvas.preset_placement() is None
        assert dlg.canvas.labels() == original
        assert dlg.hint_label.text() == DEFAULT_HINT

        # Loading again and applying learns all pieces from this position.
        assert dlg._apply_loaded_fen(FANTASY_FEN) is True
        dlg._apply()
        assert len(stub.calls) == 1
        call = stub.calls[0]
        assert call["labels"] == FANTASY_GRID
        assert call["orientation"] == "white"
        assert call["learn"] is True
        assert call["replace_all"] is True
        assert call["learn_cells"] is None
        assert call["confidence"] == 1.0
        assert call["squares_rgb"] is ctx.squares_rgb
    finally:
        dlg.deleteLater()


def test_calibration_dialog_manual_edit_learns_only_the_changed_cell(
    dark_theme, qapp, tmp_path, fantasy_frame
):
    ctx = _fantasy_context(tmp_path, fantasy_frame)
    stub = _StubController()
    dlg = CalibrationDialog(None, stub, ctx)
    try:
        dlg.show()
        qapp.processEvents()
        initial = dlg.canvas.labels()
        # Pick a real piece the bundled templates recognised wrongly (on this
        # fantasy board most occupied labels differ from the truth).
        row, col = next(
            (r, c)
            for r in range(8)
            for c in range(8)
            if FANTASY_GRID[r][c] != "." and initial[r][c] != FANTASY_GRID[r][c]
        )
        true_label = FANTASY_GRID[row][col]
        assert true_label in PIECE_NAMES

        dlg._select_tool(true_label)
        assert dlg.tool_label.text() == PIECE_NAMES[true_label][1]
        _target, board, cw, ch = dlg.canvas._layout()
        point = QPoint(
            int(round(board.left() + (col + 0.5) * cw)),
            int(round(board.top() + (row + 0.5) * ch)),
        )
        QTest.mouseClick(
            dlg.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point
        )
        assert dlg.canvas.labels()[row][col] == true_label
        assert dlg.canvas.edited_cells() == {(row, col)}
        assert "1 square edited" in dlg.canvas._status_text

        # Applying a manual correction must not replace custom templates and
        # must only sample the edited cell.
        dlg._apply()
        assert len(stub.calls) == 1
        call = stub.calls[0]
        assert call["labels"][row][col] == true_label
        assert call["replace_all"] is False
        assert call["learn_cells"] == {(row, col)}
        assert call["confidence"] == ctx.confidence
    finally:
        dlg.close()
        dlg.deleteLater()


def test_calibration_dialog_with_fen_button_fits_fixed_height(
    dark_theme, qapp, tmp_path, fantasy_frame
):
    ctx = _fantasy_context(tmp_path, fantasy_frame)
    dlg = CalibrationDialog(None, _StubController(), ctx)
    try:
        dlg.show()
        qapp.processEvents()
        assert dlg.fen_btn.isVisible()

        def assert_fits(tag: str) -> None:
            qapp.processEvents()
            footer_top = dlg.apply_btn.mapTo(dlg, dlg.apply_btn.rect().topLeft()).y()
            for widget in (dlg.canvas, dlg.auto_btn, dlg.hint_label, dlg.fen_btn, dlg.clear_btn):
                if not widget.isVisible():
                    continue
                bottom = widget.mapTo(dlg, widget.rect().bottomLeft()).y()
                assert bottom < footer_top - 6, (tag, widget, bottom, footer_top)
            # Canvas and side panel never overlap.
            canvas_right = dlg.canvas.mapTo(dlg, dlg.canvas.rect().topRight()).x()
            side_left = dlg.fen_btn.mapTo(dlg, dlg.fen_btn.rect().topLeft()).x()
            assert canvas_right < side_left, tag

        assert_fits("manual")
        assert dlg._apply_loaded_fen(FANTASY_FEN) is True
        assert_fits("fen")
        dlg._auto_learn_start()
        assert_fits("start")
        dlg._tool_buttons["wQ"].click()
        assert_fits("fen-button-palette")
        dlg._reset_edits()
        assert_fits("reset")
    finally:
        dlg.close()
        dlg.deleteLater()


def test_fen_dialog_prefill_can_be_opened_from_calibration(dark_theme, tmp_path, fantasy_frame):
    """The reused FenDialog validates inline and returns the normalised FEN."""
    from PySide6.QtCore import QTimer

    ctx = _fantasy_context(tmp_path, fantasy_frame)
    dlg = CalibrationDialog(None, _StubController(), ctx)
    fen_dlg = FenDialog(None, FANTASY_FEN)
    try:
        # The calibration prefill comes from the controller's current position.
        assert dlg._current_fen_prefill() == chess.STARTING_FEN
        assert fen_dlg.editor.toPlainText() == FANTASY_FEN

        state: dict = {}

        def drive():
            fen_dlg.editor.setPlainText("bad")
            fen_dlg._submit()
            state["error_shown"] = not fen_dlg.error_label.isHidden()
            state["still_open"] = fen_dlg.isVisible()
            fen_dlg.editor.setPlainText(FANTASY_FEN)
            fen_dlg._submit()

        QTimer.singleShot(30, drive)
        assert fen_dlg.exec() == 1
        assert state["error_shown"] is True
        assert state["still_open"] is True
        assert fen_dlg.fen_value == FANTASY_FEN

        # Feeding the returned FEN into the calibration dialog labels the board.
        assert dlg._apply_loaded_fen(fen_dlg.fen_value) is True
        assert dlg.canvas.labels() == FANTASY_GRID
    finally:
        fen_dlg.deleteLater()
        dlg.deleteLater()


# ---------------------------------------------------------------------------
# Bevelled squares: calibration must generalise to another capture
# ---------------------------------------------------------------------------

# Same position as the fantasy fixture, captured separately: different crop and
# scale, plus a last-move highlight on a7/a6.  Light squares on this theme are
# bevelled tiles (a whiter frame around a slightly darker panel); the old
# corner-only background model treated the whole panel as "piece", so black
# pieces on light squares were read as white.
BEVEL_BOARD = ROOT / "tests" / "fixtures" / "bevel_board.jpg"


@pytest.fixture(scope="module")
def bevel_frame() -> np.ndarray:
    return _imread(BEVEL_BOARD)


def test_piece_colour_is_independent_of_square_colour_on_bevelled_tiles(tmp_path, bevel_frame):
    from vision.piece_recognition import extract_square_feature

    squares, _rect = _fantasy_squares_and_rect(tmp_path, bevel_frame)
    for r in range(8):
        for c in range(8):
            label = FANTASY_GRID[r][c]
            if label == ".":
                continue
            feat = extract_square_feature(squares[r][c])
            if label[0] == "b":
                assert feat.core_l < 0.5, (r, c, label, feat.core_l)
            else:
                assert feat.core_l > 0.65, (r, c, label, feat.core_l)
            # A piece silhouette never fills the whole square.
            assert feat.mass < 0.9, (r, c, label, feat.mass)


@pytest.mark.parametrize("scale", [1.0, 0.6, 0.45])
def test_templates_learned_on_one_capture_recognise_another(tmp_path, fantasy_frame, bevel_frame, scale):
    squares, _rect = _fantasy_squares_and_rect(tmp_path, fantasy_frame)
    store = CalibrationStore(user_path=tmp_path / "learned.npz")
    samples: dict[str, list[np.ndarray]] = {}
    for r in range(8):
        for c in range(8):
            label = FANTASY_GRID[r][c]
            if label != ".":
                samples.setdefault(label, []).append(squares[r][c])
    assert store.replace_all(samples) > 0

    frame = bevel_frame
    if scale != 1.0:
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    result, _ = BoardAnalyzer(store).analyze(frame, AnalyzeOptions())
    assert result is not None and not result.error
    assert result.visual_grid == FANTASY_GRID
    assert result.uncertain_cells == []
    assert result.confidence >= 0.75


def test_preset_calibration_keeps_templates_of_pieces_absent_from_the_position(
    qapp, isolated_data_dir, tmp_path, fantasy_frame
):
    squares, _rect = _fantasy_squares_and_rect(tmp_path, fantasy_frame)
    controller = AppController(SettingsManager())
    try:
        controller.apply_calibration(
            FANTASY_GRID, "white", squares_rgb=squares, learn=True, replace_all=True, learn_cells=None
        )
        assert len(controller.store.user_classes()) == 12
        # A later FEN calibration without queens must not drop the learned queens.
        no_queens = [["." if cell in ("wQ", "bQ") else cell for cell in row] for row in FANTASY_GRID]
        controller.apply_calibration(
            no_queens, "white", squares_rgb=squares, learn=True, replace_all=True, learn_cells=None
        )
        assert "wQ" in controller.store.user_classes()
        assert "bQ" in controller.store.user_classes()
    finally:
        controller.shutdown()
