"""Frameless Liquid Glass modal dialogs."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.game_state import EngineStatus, PlannedMove
from core.move_validator import validate_full_fen
from ui.frameless import FramelessWindow
from ui.icons import icon_pixmap
from ui.styles.theme import make_transparent, qc, theme_manager, tokens
from ui.widgets.controls import ElidedLabel, IconButton, hline


class GlassDialog(FramelessWindow):
    """Base modal glass dialog with a custom draggable header."""

    finished = Signal(int)

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        icon_name: str | None = None,
        width: int = 520,
        modal: bool = True,
    ) -> None:
        super().__init__(parent, dialog=True, resizable=False, radius=24.0, outer_shadow=18, titlebar_height=56)
        self.setWindowModality(Qt.WindowModality.ApplicationModal if modal else Qt.WindowModality.NonModal)
        self.setFixedWidth(width)
        self._icon_name = icon_name
        wrap = make_transparent(QWidget())
        self._wrap_layout = QVBoxLayout(wrap)
        self._wrap_layout.setContentsMargins(26, 18, 26, 22)
        self._wrap_layout.setSpacing(14)
        self.root_layout.addWidget(wrap)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(10)
        self.header_icon = QLabel()
        self.header_icon.setFixedSize(30, 30)
        self.header_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.header_icon.setVisible(False)
        header.addWidget(self.header_icon)
        self.title_label = QLabel(title)
        f = self.title_label.font()
        f.setPointSizeF(f.pointSizeF() + 4.0)
        f.setWeight(QFont.Weight.Bold)
        self.title_label.setFont(f)
        header.addWidget(self.title_label)
        header.addStretch(1)
        self.close_btn = IconButton("close", "Close", size=30, icon_size=14, variant="window-close")
        self.close_btn.clicked.connect(self.reject)
        header.addWidget(self.close_btn)
        self._wrap_layout.addLayout(header)

        self.body_layout = QVBoxLayout()
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(12)
        self._wrap_layout.addLayout(self.body_layout)

        self.footer = QHBoxLayout()
        self.footer.setContentsMargins(0, 4, 0, 0)
        self.footer.setSpacing(10)
        self._wrap_layout.addLayout(self.footer)
        self._loop = None
        self._exec_result = 0
        self._closing_via_code = False
        theme_manager.changed.connect(self._refresh_dialog_icon)
        self._refresh_dialog_icon()

    # Modal execution compatible with the QWidget-based FramelessWindow. ----
    def exec(self) -> int:
        from PySide6.QtCore import QEventLoop

        self._exec_result = 0
        self._closing_via_code = False
        self._loop = QEventLoop(self)
        self.adjustSize()
        self._center_on_parent()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        self._loop.exec()
        self._loop = None
        return self._exec_result

    def _center_on_parent(self) -> None:
        parent = self.parentWidget()
        screen = None
        try:
            from PySide6.QtGui import QGuiApplication

            screen = QGuiApplication.screenAt(parent.mapToGlobal(parent.rect().center())) if parent is not None else None
            screen = screen or QGuiApplication.primaryScreen()
        except Exception:
            screen = None
        self.adjustSize()
        if parent is not None and parent.isVisible():
            geo = self.frameGeometry()
            geo.moveCenter(parent.window().frameGeometry().center())
            self.move(geo.topLeft())
        elif screen is not None:
            geo = self.frameGeometry()
            geo.moveCenter(screen.availableGeometry().center())
            self.move(geo.topLeft())

    def done(self, result: int) -> None:
        self._exec_result = int(result)
        self._closing_via_code = True
        self.close()
        self._closing_via_code = False
        self.finished.emit(self._exec_result)

    def accept(self) -> None:
        self.done(1)

    def reject(self) -> None:
        self.done(0)

    def closeEvent(self, event) -> None:  # noqa: N802
        was_loop = self._loop is not None
        if was_loop:
            if not self._closing_via_code:
                self._exec_result = 0
            self._loop.quit()
        super().closeEvent(event)
        if not self._closing_via_code and not getattr(self, "_close_emitted", False):
            # External close (e.g. Alt+F4) still notifies listeners.
            self.finished.emit(self._exec_result)

    def _refresh_dialog_icon(self) -> None:
        if self._icon_name:
            t = tokens()
            pm = icon_pixmap(self._icon_name, t.accent, 24)
            self.header_icon.setPixmap(pm)
            self.header_icon.setVisible(True)

    def add_message(self, text: str, role: str = "secondary") -> QLabel:
        lbl = QLabel(text)
        lbl.setProperty("role", role)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse if role == "mono" else Qt.TextInteractionFlag.NoTextInteraction)
        self.body_layout.addWidget(lbl)
        return lbl

    def add_button(self, text: str, variant: str = "secondary", callback: Callable | None = None, default: bool = False, icon_name: str | None = None) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("variant", variant)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if icon_name:
            btn.setIconSize(QSize(15, 15))
            color = tokens().accent_fg if variant == "primary" else tokens().palette.text
            btn.setIcon(QIcon(icon_pixmap(icon_name, color, 15)))
        if callback is not None:
            btn.clicked.connect(callback)
        if default:
            btn.setDefault(True)
            btn.setAutoDefault(True)
        self.footer.addWidget(btn)
        return btn

    def start_footer(self) -> None:
        self.footer.addStretch(1)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= self.ambient_rect().top() + 58:
            handle = self.windowHandle()
            if handle is not None:
                try:
                    if handle.startSystemMove():
                        event.accept()
                        return
                except Exception:
                    pass
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)


class MessageDialog(GlassDialog):
    """Compact informational / confirmation dialog. Returns chosen action key."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        message: str,
        icon_name: str = "info",
        buttons: list[tuple[str, str, str]] | None = None,
        width: int = 480,
        extra_note: str = "",
    ) -> None:
        super().__init__(parent, title, icon_name=icon_name, width=width)
        self.action: str | None = None
        self.add_message(message, "secondary")
        if extra_note:
            note = QLabel(extra_note)
            note.setProperty("role", "tertiary")
            note.setWordWrap(True)
            self.body_layout.addWidget(note)
        self.start_footer()
        specs = buttons or [("ok", "OK", "primary")]
        # Added left-to-right after the stretch; the primary action ends up on the right.
        for key, text, variant in specs:
            self.add_button(text, variant, lambda _=False, k=key: self._choose(k), default=(variant == "primary"))

    def _choose(self, key: str) -> None:
        self.action = key
        self.accept()

    @classmethod
    def show_message(
        cls, parent, title: str, message: str, icon_name: str = "info", buttons: list[tuple[str, str, str]] | None = None,
        extra_note: str = "", width: int = 480,
    ) -> str | None:
        dlg = cls(parent, title, message, icon_name, buttons, width=width, extra_note=extra_note)
        dlg.exec()
        return dlg.action


class FenDialog(GlassDialog):
    """Full FEN input with inline validation."""

    def __init__(self, parent: QWidget | None, current_fen: str) -> None:
        super().__init__(parent, "Load FEN Position", icon_name="upload", width=620)
        self.fen_value = ""
        desc = QLabel("Paste a complete FEN (piece placement, side to move, castling rights, en passant, clocks). The position is validated before it is loaded.")
        desc.setProperty("role", "secondary")
        desc.setWordWrap(True)
        self.body_layout.addWidget(desc)
        self.editor = QPlainTextEdit()
        self.editor.setProperty("role", "mono")
        self.editor.setPlainText(current_fen)
        self.editor.setMinimumHeight(104)
        self.editor.setMaximumHeight(130)
        self.body_layout.addWidget(self.editor)
        self.error_label = QLabel("")
        self.error_label.setProperty("role", "danger")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        self.body_layout.addWidget(self.error_label)
        self.start_footer()
        self.add_button("Cancel", "ghost", self.reject)
        self.add_button("Load Position", "primary", self._submit, default=True, icon_name="check")
        self.editor.setFocus()
        self.editor.selectAll()

    def _submit(self) -> None:
        text = self.editor.toPlainText().strip()
        try:
            board = validate_full_fen(text)
        except ValueError as exc:
            self.error_label.setText(str(exc))
            self.error_label.setVisible(True)
            self.adjustSize()
            return
        self.fen_value = board.fen()
        self.accept()


class ConfirmMoveDialog(GlassDialog):
    """Explicit confirmation for Automatic Mode before a mouse move."""

    def __init__(self, parent: QWidget | None, planned: PlannedMove, timeout_s: float = 0.0) -> None:
        super().__init__(parent, "Confirm Automatic Move", icon_name="move", width=520)
        self.action: str | None = None
        from_sq, to_sq = planned.move_uci[:2], planned.move_uci[2:4]
        promo = f" = {planned.move_uci[4].upper()}" if len(planned.move_uci) > 4 else ""
        self.add_message(
            f"ChessAI wants to play {planned.move_san} ({from_sq} → {to_sq}{promo}) on the captured board.",
            "text",
        )
        self.add_message(
            "Automatic Mode clicks the board with the mouse. Use it only in local or offline games where automation is allowed by the rules of the software you are using.",
            "secondary",
        )
        self.start_footer()
        self.add_button("Stop", "danger-soft", lambda: self._choose("stop"))
        self.add_button("Skip", "secondary", lambda: self._choose("skip"))
        self.add_button(f"Execute {planned.move_san}", "primary", lambda: self._choose("execute"), default=True, icon_name="play")

    def _choose(self, key: str) -> None:
        self.action = key
        if key == "skip":
            self.accept()
        elif key == "execute":
            self.accept()
        else:
            self.reject()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._choose("skip")
            return
        super().keyPressEvent(event)


class DownloadDialog(GlassDialog):
    """Progress dialog for the official Stockfish download."""

    cancelRequested = Signal()

    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(parent, "Installing Stockfish", icon_name="download", width=500)
        self._active = True
        desc = QLabel(
            "Downloading the official Stockfish Windows build from the Stockfish GitHub release. "
            "It will be verified and stored in your user data folder."
        )
        desc.setProperty("role", "secondary")
        desc.setWordWrap(True)
        self.body_layout.addWidget(desc)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.body_layout.addWidget(self.progress)
        self.status_label = QLabel("Preparing download…")
        self.status_label.setProperty("role", "secondary")
        self.status_label.setWordWrap(True)
        self.body_layout.addWidget(self.status_label)
        self.start_footer()
        self.cancel_btn = self.add_button("Cancel Download", "secondary", self._cancel)
        self.close_btn2 = self.add_button("Close", "primary", self.accept)
        self.close_btn2.setVisible(False)

    def update_progress(self, status: EngineStatus) -> None:
        if not self._active:
            return
        percent = status.progress
        if percent is None or percent < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(max(0, min(100, int(percent))))
        self.status_label.setText(status.message or "Downloading…")

    def finish(self, success: bool, message: str) -> None:
        self._active = False
        self.progress.setRange(0, 100)
        self.progress.setValue(100 if success else 0)
        self.status_label.setText(message)
        self.cancel_btn.setVisible(False)
        self.close_btn2.setVisible(True)
        self.close_btn2.setText("Done" if success else "Close")
        self.close_btn2.setDefault(True)

    def _cancel(self) -> None:
        self.status_label.setText("Cancelling download…")
        self.cancelRequested.emit()

    def reject(self) -> None:
        # Closing while active cancels; after finish it simply closes.
        if self._active:
            self.cancelRequested.emit()
        else:
            super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        # Alt+F4 / close() while active must cancel too, not leave the worker running.
        if self._active:
            self.cancelRequested.emit()
        super().closeEvent(event)
