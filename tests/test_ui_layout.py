"""Layout regression tests: no glass frame / overlay may cover another one.

Covers the scan overlay (instruction pill, selection frame, size chip and confirm
bar), the calibration canvas status pill, and the inline notification label.
"""
from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRect, QRectF
from PySide6.QtWidgets import QLabel

from ui.calibration_dialog import CalibrationCanvas
from ui.capture_overlay import RegionSelector
from ui.styles.theme import apply_theme
from ui.widgets.controls import ElidedLabel
from vision.board_analyzer import CalibrationContext
from vision.board_detector import BoardDetection
from vision.piece_recognition import GridRecognition
from vision.screen_capture import MonitorInfo


@pytest.fixture(autouse=True)
def _theme(qapp):
    apply_theme("dark", "blue")
    yield


# ---------------------------------------------------------------------------
# Region selector (Scan Board overlay)
# ---------------------------------------------------------------------------

def _selector(width: int = 1600, height: int = 900) -> RegionSelector:
    monitor = MonitorInfo(0, r"\\.\DISPLAY1", "Display 1", 0, 0, width, height)
    sel = RegionSelector(monitor)
    sel.resize(width, height)
    sel.show()
    return sel


def _close(sel: RegionSelector) -> None:
    sel.close()
    sel.deleteLater()


@pytest.mark.parametrize(
    "rect",
    [
        (100, 100, 400, 300),   # top-left, away from everything
        (650, 10, 320, 110),    # top centre, right under the instruction pill
        (0, 600, 700, 250),     # bottom-left corner
        (450, 600, 700, 290),   # bottom centre -> bar has to move above it
        (1300, 300, 290, 400),  # right edge
        (0, 0, 800, 900),       # left half of the screen
        (1250, 0, 350, 900),    # right strip
        (0, 0, 1600, 200),      # full-width top strip
        (0, 700, 1600, 200),    # full-width bottom strip
    ],
)
def test_region_selector_confirm_frames_never_overlap(qapp, rect):
    sel = _selector()
    try:
        sel._selection = QRect(*rect)
        sel._state = "confirm"
        sel.bar.show()
        sel._place_bar()
        screen = QRectF(sel.rect())
        selection = QRectF(sel._selection)
        bar = QRectF(sel.bar.geometry())
        chip = sel._size_chip_rect()

        # The instruction pill is not painted while a selection is confirmed.
        assert sel._pill_visible() is False
        # The confirm bar fits on screen and never touches the selection frame.
        assert screen.contains(bar), f"bar {bar} leaves screen {screen}"
        assert not bar.intersects(selection), f"bar {bar} overlaps selection {selection}"
        # The size chip fits on screen and touches neither the frame nor the bar.
        assert screen.contains(chip), f"chip {chip} leaves screen {screen}"
        assert not chip.intersects(selection), f"chip {chip} overlaps selection {selection}"
        assert not chip.intersects(bar), f"chip {chip} overlaps bar {bar}"
    finally:
        _close(sel)


def test_region_selector_pill_hides_only_when_selection_reaches_it(qapp):
    sel = _selector()
    try:
        pill = sel._pill_rect()
        assert sel._pill_visible() is True  # idle: instructions visible

        sel._state = "dragging"
        sel._selection = QRect(100, 300, 400, 300)
        assert sel._pill_visible() is True
        chip = sel._size_chip_rect()
        assert not chip.intersects(QRectF(sel._selection))
        assert not chip.intersects(pill)

        # Dragging across the pill area hides the pill instead of overlapping it.
        sel._selection = QRect(int(pill.left()) - 20, int(pill.top()) - 10, 420, 160)
        assert sel._pill_visible() is False
        chip = sel._size_chip_rect()
        assert not chip.intersects(QRectF(sel._selection))

        # Releasing (confirm) keeps the pill hidden and shows the bar.
        sel._state = "confirm"
        sel.bar.show()
        sel._place_bar()
        assert sel._pill_visible() is False

        # Retrying clears the selection and brings the instructions back.
        sel._reset_selection()
        assert sel._pill_visible() is True
        assert sel.bar.isVisible() is False
    finally:
        _close(sel)


def test_region_selector_full_screen_selection_stays_on_screen(qapp):
    sel = _selector()
    try:
        sel._selection = QRect(0, 0, 1600, 900)
        sel._state = "confirm"
        sel.bar.show()
        sel._place_bar()
        bar = QRectF(sel.bar.geometry())
        chip = sel._size_chip_rect()
        assert QRectF(sel.rect()).contains(bar)
        assert QRectF(sel.rect()).contains(chip)
    finally:
        _close(sel)


# ---------------------------------------------------------------------------
# Calibration canvas
# ---------------------------------------------------------------------------

def _canvas(width: int = 731, height: int = 523) -> CalibrationCanvas:
    roi = np.zeros((640, 480, 3), dtype=np.uint8)
    board = (40, 30, 400, 400)
    grid = GridRecognition(
        labels=[["." for _ in range(8)] for _ in range(8)],
        confidences=[[1.0 for _ in range(8)] for _ in range(8)],
        source="builtin",
    )
    ctx = CalibrationContext(
        roi_bgr=roi,
        board_rect=board,
        detection=BoardDetection(board, 0.9, "grid"),
        grid=grid,
        squares_rgb=[[np.zeros((8, 8, 3), dtype=np.uint8) for _ in range(8)] for _ in range(8)],
        orientation="white",
        placement_fen="8/8/8/8/8/8/8/8",
        confidence=0.9,
        monitor_index=0,
        monitor_rect=(0, 0, 1920, 1080),
        roi_rect=(0, 0, 480, 640),
        board_rect_abs=(0, 0, 400, 400),
    )
    canvas = CalibrationCanvas(ctx)
    canvas.resize(width, height)
    return canvas


@pytest.mark.parametrize("size", [(560, 380), (731, 523), (900, 600)])
def test_calibration_status_pill_never_covers_the_board(qapp, size):
    canvas = _canvas(*size)
    try:
        canvas.set_status("Starting layout loaded — press Apply to learn all 12 pieces")
        chip = canvas._status_chip_rect()
        target, board, _cw, _ch = canvas._layout()
        # The status pill lives in its own header strip...
        assert chip.top() >= 0
        assert chip.bottom() <= canvas.HEADER_HEIGHT - 3
        # ...while the screenshot (and therefore the board and its coordinates)
        # starts below the strip, leaving room for labels drawn above the board.
        assert target.top() >= canvas.HEADER_HEIGHT + 20
        assert not chip.intersects(target)
        assert not chip.intersects(board)
        assert target.bottom() <= canvas.height() + 0.5
        assert board.top() >= target.top() - 0.5
    finally:
        canvas.deleteLater()


def test_calibration_status_pill_elides_long_text(qapp):
    canvas = _canvas(560, 380)
    try:
        canvas.set_status("X" * 400)
        chip = canvas._status_chip_rect()
        assert chip.left() >= 0
        assert chip.right() <= canvas.width() - 13
        assert canvas.toolTip() == "X" * 400
    finally:
        canvas.deleteLater()


# ---------------------------------------------------------------------------
# Inline notification text
# ---------------------------------------------------------------------------

def test_elided_label_role_switch_keeps_text(qapp):
    label = ElidedLabel("Ready", "secondary")
    label.resize(200, 20)
    assert label._role == "secondary"
    label.set_role("primary")
    assert label._role == "primary"
    assert label.property("role") == "primary"
    assert label.text() == "Ready"
