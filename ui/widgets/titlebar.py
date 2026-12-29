"""Custom Liquid Glass title bar."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui.icons import logo_pixmap
from ui.styles.theme import qc, theme_manager, tokens
from ui.widgets.controls import ElidedLabel, IconButton, StatusPill


class TitleBar(QWidget):
    engineClicked = Signal()
    boardClicked = Signal()
    settingsClicked = Signal()
    themeClicked = Signal()
    minimizeClicked = Signal()
    maximizeClicked = Signal()
    closeClicked = Signal()

    def __init__(self, parent: QWidget | None = None, show_pills: bool = True) -> None:
        super().__init__(parent)
        self.setFixedHeight(64)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._drag_offset: QPoint | None = None
        self._press_pos: QPoint | None = None
        theme_manager.changed.connect(self.update)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 6, 10, 6)
        lay.setSpacing(8)

        self.logo = QLabel()
        self.logo.setPixmap(logo_pixmap(36))
        self.logo.setFixedSize(38, 38)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.logo)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(0)
        self.title_label = QLabel("ChessAI")
        self.title_label.setProperty("role", "brand")
        self.subtitle_label = QLabel("Vision Chess Assistant")
        self.subtitle_label.setProperty("role", "tertiary")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)
        lay.addLayout(title_col)
        lay.addSpacing(12)

        lay.addStretch(1)

        self.engine_pill = StatusPill("Stockfish…", "busy", clickable=True)
        self.engine_pill.setToolTip("Open Engine settings")
        self.board_pill = StatusPill("Board: idle", "idle", clickable=True)
        self.board_pill.setToolTip("Open Board recognition settings")
        self.engine_pill.clicked.connect(self.engineClicked)
        self.board_pill.clicked.connect(self.boardClicked)
        if show_pills:
            lay.addWidget(self.engine_pill)
            lay.addWidget(self.board_pill)
            lay.addSpacing(6)

        self.theme_btn = IconButton("sun", "Switch to light theme", size=36, icon_size=17, variant="secondary")
        self.settings_btn = IconButton("settings", "Settings  (Ctrl+,)", size=36, icon_size=18, variant="secondary")
        self.theme_btn.clicked.connect(self.themeClicked)
        self.settings_btn.clicked.connect(self.settingsClicked)
        lay.addWidget(self.theme_btn)
        lay.addWidget(self.settings_btn)
        lay.addSpacing(4)

        self.min_btn = IconButton("minimize", "Minimize", size=30, icon_size=14, variant="window")
        self.max_btn = IconButton("maximize", "Maximize", size=30, icon_size=13, variant="window")
        self.close_btn = IconButton("close", "Close", size=30, icon_size=14, variant="window-close")
        self.min_btn.clicked.connect(self.minimizeClicked)
        self.max_btn.clicked.connect(self.maximizeClicked)
        self.close_btn.clicked.connect(self.closeClicked)
        lay.addWidget(self.min_btn)
        lay.addWidget(self.max_btn)
        lay.addWidget(self.close_btn)

    # --------------------------------------------------------------- appearance
    def set_theme_icon(self, theme_name: str) -> None:
        if theme_name == "dark":
            self.theme_btn.set_icon_name("sun")
            self.theme_btn.setToolTip("Switch to light theme")
        else:
            self.theme_btn.set_icon_name("moon")
            self.theme_btn.setToolTip("Switch to dark theme")

    def set_maximized(self, maximized: bool) -> None:
        self.max_btn.set_icon_name("restore" if maximized else "maximize")
        self.max_btn.setToolTip("Restore" if maximized else "Maximize")
        self._update_layout_for_state(maximized)

    def _update_layout_for_state(self, maximized: bool) -> None:
        self.layout().setContentsMargins(20, 6, 10, 6)

    # ------------------------------------------------------------------- events
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            win = self.window()
            handle = win.windowHandle()
            if handle is not None:
                try:
                    if handle.startSystemMove():
                        self._drag_offset = None
                        event.accept()
                        return
                except Exception:
                    pass
            self._drag_offset = event.globalPosition().toPoint() - win.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        self._press_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            if hasattr(win, "toggle_maximize"):
                win.toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        y = self.height() - 0.5
        grad = QLinearGradient(12, y, self.width() - 12, y)
        base = QColor(t.palette.divider)
        grad.setColorAt(0.0, QColor(base.red(), base.green(), base.blue(), 0))
        grad.setColorAt(0.2, base)
        grad.setColorAt(0.8, base)
        grad.setColorAt(1.0, QColor(base.red(), base.green(), base.blue(), 0))
        painter.setPen(QPen(QBrush(grad), 1.0))
        painter.drawLine(12.0, y, self.width() - 12.0, y)
        painter.end()
