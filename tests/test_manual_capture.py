import chess
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtTest import QTest
from app.controller import AppController
from app.settings import SettingsManager, AppSettings, sanitize_settings
from ui.main_window import MainWindow
from vision.screen_capture import MonitorInfo, ScreenCapture
from tests.helpers import render_board_image


def test_ignore_old_autostart():
    s = AppSettings()
    s.general.auto_scan_on_start = True
    assert not sanitize_settings(s).general.auto_scan_on_start


@pytest.fixture
def window(qapp, isolated_data_dir, monkeypatch):
    m = MonitorInfo(0, 'mock', 'mock', 0, 0, 800, 800, 0, 0, 800, 800)
    monkeypatch.setattr('ui.main_window.get_monitor', lambda _: m)
    monkeypatch.setattr('app.controller.get_monitor', lambda _: m)
    c = AppController(SettingsManager())
    try:
        c.set_region(0, [.01,.01,.6,.6])
        w = MainWindow(c)
        w._engine_prompted = True
        w.show()
        yield w
        w.hide()
        w.deleteLater()
    finally:
        c.shutdown()
        qapp.processEvents()


def test_cancel_does_not_scan(window, monkeypatch):
    c = window.controller
    monkeypatch.setattr(c, 'manual_snapshot', lambda: pytest.fail('unexpected snapshot'))
    window.scan_btn.click()
    QTest.qWait(350)
    assert window._overlay.isVisible() and not window.isVisible()
    window._overlay._cancel()
    assert window.isVisible() and not c.runtime.running and not c.runtime.scan_once
    assert c.settings.capture.region_norm == [.01,.01,.6,.6]


@pytest.mark.parametrize('bad', [False, True])
def test_manual_snapshot(window, monkeypatch, bad):
    c = window.controller
    calls = []
    board = chess.Board() if not bad else chess.Board.empty()
    image = render_board_image(board, board_px=512, with_frame=False)
    def grab(self, monitor, region):
        calls.append((window.isVisible(),window._overlay is None))
        return image, (0,0,512,512)
    monkeypatch.setattr(ScreenCapture,'grab_region',grab)
    window.scan_btn.click()
    QTest.qWait(350)
    selector = window._overlay
    assert selector.isVisible() and not calls
    selector._selection = QRectF(0,0,512,512)
    selector._accept()
    assert not window.isVisible() and not calls
    QTest.qWait(470)
    assert window.isVisible() and calls == [(False,True)]
    assert not c.runtime.running and not c.runtime.scan_once
    if bad:
        assert c.state.board.status == 'invalid' and not c.state.board.accepted
        shown = []
        monkeypatch.setattr(window,'_show_calibration',shown.append)
        window._open_calibration_dialog()
        assert shown[0] is c.failed_frame and len(calls) == 1
    else:
        assert c.state.board.status in ('ok','review'), c.state.board.message
        assert c.state.board.placement_fen == chess.STARTING_BOARD_FEN


def test_overlap_blocks_live(window):
    window.move(0,0)
    window._on_start_clicked()
    assert not window.controller.runtime.running


def test_capture_error_restores_window(window):
    def fail():
        raise RuntimeError('no image')
    window._hidden_capture(fail)
    QTest.qWait(400)
    assert window.isVisible() and window.state.capture_status.state == 'error'
