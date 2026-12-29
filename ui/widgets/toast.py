"""Lightweight glass toast notification overlay."""
from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ui.icons import icon_pixmap
from ui.styles.theme import qc, theme_manager, tokens


class ToastWidget(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedHeight(46)
        self._text = ""
        self._level = "info"
        self._opacity = 1.0
        self._anim = QPropertyAnimation(self, b"opacity", self)
        self._anim.setDuration(260)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.finished.connect(self.hide)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._anim.start)
        self.hide()
        theme_manager.changed.connect(self.update)

    def get_opacity(self) -> float:
        return self._opacity

    def set_opacity(self, value: float) -> None:
        self._opacity = float(value)
        self.update()

    opacity = Property(float, get_opacity, set_opacity)

    def _palette(self) -> tuple[str, str, str]:
        t = tokens()
        p = t.palette
        return {
            "success": (p.success, "check"),
            "warning": (p.warning, "warning"),
            "error": (p.danger, "error"),
            "danger": (p.danger, "error"),
            "info": (t.accent, "info"),
        }.get(self._level, (t.accent, "info"))

    def show_message(self, level: str, text: str, duration_ms: int = 3000) -> None:
        self._level = (level or "info").lower()
        self._text = text
        color, _icon_name = self._palette()
        fm = QFontMetrics(self.font())
        max_text_w = min(620, max(220, self.parentWidget().width() - 120)) - 66
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max_text_w)
        width = fm.horizontalAdvance(elided) + 68
        self.setFixedWidth(max(190, width))
        self._elided = elided
        self.reposition()
        self._anim.stop()
        self._opacity = 1.0
        self.show()
        self.raise_()
        self.update()
        self._timer.start(max(1200, duration_ms))

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        x = (parent.width() - self.width()) // 2
        y = parent.height() - self.height() - 118
        self.move(max(12, x), max(12, y))

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        color_hex, icon_name = self._palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(self._opacity)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        # soft shadow
        for i in range(4, 0, -1):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 18))
            painter.drawRoundedRect(rect.adjusted(-i * 0.4, i * 0.8, i * 0.4, i * 1.2), 15 + i * 0.4, 15 + i * 0.4)
        painter.setPen(QPen(qc(p.card_border, 170), 1.0))
        painter.setBrush(qc(p.popup_bg, 246))
        painter.drawRoundedRect(rect, 15, 15)
        # icon
        pm = icon_pixmap(icon_name, color_hex, 18)
        painter.drawPixmap(15, (self.height() - 18) // 2, pm)
        # text
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(qc(p.text))
        painter.drawText(QRectF(44, 0, self.width() - 56, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, getattr(self, "_elided", self._text))
        # accent bar on the right edge
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qc(color_hex, 180))
        painter.drawEllipse(QPointF(self.width() - 14, self.height() / 2.0), 2.4, 2.4)
        painter.end()
