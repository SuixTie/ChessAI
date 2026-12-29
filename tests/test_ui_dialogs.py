"""Regression tests for the custom glass dialogs.

``GlassDialog`` is built on a frameless ``QWidget`` (not ``QDialog``); these
tests make sure every dialog constructs, lays out and completes its modal
``exec()`` loop with the expected result.  (A previous version called a
QDialog-only method in the constructor, which broke every dialog at runtime.)
"""
from __future__ import annotations

import chess
import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from core.game_state import EngineStatus, PlannedMove
from ui.dialogs import ConfirmMoveDialog, DownloadDialog, FenDialog, MessageDialog
from ui.styles.theme import apply_theme


@pytest.fixture(autouse=True)
def _theme(qapp):
    apply_theme("dark", "blue")
    yield


def _button(dlg, text: str) -> QPushButton:
    for btn in dlg.findChildren(QPushButton):
        if btn.text().replace("&", "").strip() == text:
            return btn
    raise AssertionError(f"Button {text!r} not found in {type(dlg).__name__}")


def test_every_dialog_constructs(qapp):
    planned = PlannedMove(
        move_uci="e2e4", move_san="e4", fen=chess.STARTING_FEN,
        expected_placement_fen="rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR",
    )
    dialogs = [
        MessageDialog(None, "Title", "Message", "info", [("ok", "OK", "primary")]),
        MessageDialog(None, "Install Stockfish", "No engine found", "download",
                      [("later", "Later", "ghost"), ("browse", "Choose File…", "secondary"),
                       ("download", "Download Stockfish", "primary")], extra_note="Extra note"),
        FenDialog(None, chess.STARTING_FEN),
        ConfirmMoveDialog(None, planned),
        DownloadDialog(None),
    ]
    for dlg in dialogs:
        assert dlg.title_label.text()
        assert dlg.isWindow()
        dlg.deleteLater()


def test_message_dialog_returns_chosen_action_key(qapp):
    dlg = MessageDialog(
        None, "Install Stockfish", "No working engine was found.", "download",
        buttons=[("later", "Later", "ghost"), ("browse", "Choose File…", "secondary"),
                 ("download", "Download Stockfish", "primary")],
        extra_note="Uses the official release.",
    )
    QTimer.singleShot(40, lambda: _button(dlg, "Download Stockfish").click())
    assert dlg.exec() == 1
    assert dlg.action == "download"
    assert dlg._exec_result == 1


def test_message_dialog_escape_rejects(qapp):
    dlg = MessageDialog(None, "Title", "Message", "warning")
    QTimer.singleShot(40, lambda: QTest.keyClick(dlg, Qt.Key.Key_Escape))
    assert dlg.exec() == 0
    assert dlg.action is None


def test_fen_dialog_inline_validation_then_accept(qapp):
    dlg = FenDialog(None, chess.STARTING_FEN)
    state: dict = {}

    def drive():
        dlg.editor.setPlainText("not a fen")
        _button(dlg, "Load Position").click()
        state["still_open_on_invalid"] = dlg.isVisible()
        state["error_visible"] = dlg.error_label.isVisible()
        state["error_text"] = dlg.error_label.text()
        target = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"
        dlg.editor.setPlainText(target)
        _button(dlg, "Load Position").click()

    QTimer.singleShot(40, drive)
    assert dlg.exec() == 1
    assert state["still_open_on_invalid"] is True
    assert state["error_visible"] is True
    assert "Invalid FEN" in state["error_text"]
    assert dlg.fen_value == "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"


def test_confirm_move_dialog_actions(qapp):
    planned = PlannedMove(
        move_uci="e7e8q", move_san="e8=Q+", fen=chess.STARTING_FEN,
        expected_placement_fen="rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR",
    )
    dlg = ConfirmMoveDialog(None, planned)
    QTimer.singleShot(40, lambda: _button(dlg, "Execute e8=Q+").click())
    assert dlg.exec() == 1 and dlg.action == "execute"

    skip = ConfirmMoveDialog(None, planned)
    QTimer.singleShot(40, lambda: _button(skip, "Skip").click())
    assert skip.exec() == 1 and skip.action == "skip"

    stop = ConfirmMoveDialog(None, planned)
    QTimer.singleShot(40, lambda: _button(stop, "Stop").click())
    assert stop.exec() == 0 and stop.action == "stop"


def test_download_dialog_progress_finish_and_cancel(qapp):
    dlg = DownloadDialog(None)
    cancelled: list[int] = []
    dlg.cancelRequested.connect(lambda: cancelled.append(1))

    def drive():
        dlg.update_progress(EngineStatus("downloading", "Downloading Stockfish… 1.0 / 2.0 MB", progress=42))
        assert dlg.progress.value() == 42
        assert "Downloading" in dlg.status_label.text()
        dlg.update_progress(EngineStatus("downloading", "Checking…", progress=-1))
        assert dlg.progress.maximum() == 0  # busy indicator
        dlg.finish(True, "Stockfish installed successfully.")
        assert dlg.progress.value() == 100
        assert dlg.close_btn2.isVisible() and not dlg.cancel_btn.isVisible()
        assert dlg.close_btn2.text() == "Done"
        dlg.close_btn2.click()

    QTimer.singleShot(40, drive)
    assert dlg.exec() == 1
    assert cancelled == []

    # Closing while a download is still active must request cancellation.
    dlg2 = DownloadDialog(None)
    got: list[int] = []
    dlg2.cancelRequested.connect(lambda: got.append(1))
    QTimer.singleShot(40, lambda: dlg2.close())
    dlg2.exec()
    assert got == [1]
