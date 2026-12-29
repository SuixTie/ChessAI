"""Frameless translucent top-level window base with native move/resize support."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ui.styles.background import paint_ambient_background
from ui.styles.theme import theme_manager, tokens


class FramelessWindow(QWidget):
    """A rounded, translucent top-level window.

    Native OS move/snap/resize is delegated to Qt's ``startSystemMove`` and
    ``startSystemResize`` (Windows 10/11), so DPI scaling, multi-monitor and
    Aero snap keep working without custom hit-test hacks.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        dialog: bool = False,
        resizable: bool = False,
        radius: float = 22.0,
        outer_shadow: int = 0,
        edge_margin: int = 6,
        titlebar_height: int = 64,
    ) -> None:
        super().__init__(parent)
        self._dialog = bool(dialog)
        self._resizable = bool(resizable)
        self._radius = float(radius)
        self._outer_shadow = int(outer_shadow)
        self._edge_margin = int(edge_margin)
        self.titlebar_height = int(titlebar_height)
        flags = Qt.WindowType.Dialog if dialog else Qt.WindowType.Window
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | flags
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.root_layout = QVBoxLayout(self)
        self.root_layout.setSpacing(0)
        self._apply_layout_margins()
        theme_manager.changed.connect(self.update)

    # ------------------------------------------------------------------ layout
    def _base_margins(self) -> tuple[int, int, int, int]:
        if self._dialog:
            s = self._outer_shadow
            return s, max(0, s - 4), s, s
        if self.isMaximized():
            return 0, 0, 0, 0
        m = self._edge_margin if self._resizable else 0
        return m, m, m, m

    def _apply_layout_margins(self) -> None:
        self.root_layout.setContentsMargins(*self._base_margins())

    def ambient_rect(self) -> QRectF:
        if self._dialog and self._outer_shadow > 0:
            s = self._outer_shadow
            return QRectF(self.rect()).adjusted(s, max(0, s - 4), -s, -s)
        return QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

    def content_rect(self) -> QRectF:
        """Rect available to the real UI content (inside resize strip)."""
        r = self.ambient_rect()
        if self._resizable and not self.isMaximized():
            m = self._edge_margin
            return r.adjusted(m, m, -m, -m)
        if self._dialog:
            return r
        return r

    # ----------------------------------------------------------------- painting
    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.ambient_rect()
        radius = 0.0 if (self.isMaximized() and not self._dialog) else self._radius
        if self._dialog and self._outer_shadow > 0:
            # Layered soft shadow behind the dialog.
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            for i in range(self._outer_shadow, 0, -1):
                alpha = int(10 + 70 * (1.0 - i / max(1, self._outer_shadow)) ** 2)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, min(alpha, 55)))
                painter.drawRoundedRect(rect.adjusted(-i * 0.35, -i * 0.2 + 2, i * 0.35, i * 0.6 + 3), radius + i * 0.3, radius + i * 0.3)
        paint_ambient_background(painter, rect, t, radius)
        painter.end()

    # ------------------------------------------------------------------- events
    def _edge_at(self, x: float, y: float) -> Qt.Edge | None:
        if not self._resizable or self.isMaximized():
            return None
        m = max(8, self._edge_margin + 3)
        r = self.ambient_rect()
        left = x <= r.left() + m
        right = x >= r.right() - m
        top = y <= r.top() + m
        bottom = y >= r.bottom() - m
        edges = Qt.Edge(0)
        if left:
            edges |= Qt.Edge.LeftEdge
        if right:
            edges |= Qt.Edge.RightEdge
        if top:
            edges |= Qt.Edge.TopEdge
        if bottom:
            edges |= Qt.Edge.BottomEdge
        return edges if edges != Qt.Edge(0) else None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            edge = self._edge_at(event.position().x(), event.position().y())
            handle = self.windowHandle()
            if edge is not None and handle is not None:
                try:
                    if handle.startSystemResize(edge):
                        event.accept()
                        return
                except Exception:
                    pass
        super().mousePressEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange:
            self._apply_layout_margins()
            self.on_window_state_changed()
            self.update()

    def on_window_state_changed(self) -> None:
        """Hook for subclasses (e.g. to update maximize button icon)."""

    def toggle_maximize(self) -> None:
        if not self._resizable:
            return
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def closeEvent(self, event) -> None:  # noqa: N802
        super().closeEvent(event)
