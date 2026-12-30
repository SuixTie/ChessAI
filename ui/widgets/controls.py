"""Custom-painted Liquid Glass widgets and form controls."""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.icons import icon, icon_pixmap
from ui.styles.theme import ACCENTS, qc, theme_manager, tokens


def _accent_text_on_soft() -> QColor:
    t = tokens()
    if t.is_dark:
        return QColor("#FFFFFF") if t.accent_name in ("blue", "violet") else qc(t.accent)
    return qc(t.accent) if t.accent_name != "amber" else QColor("#8A5600")


# ---------------------------------------------------------------------------
# GlassCard
# ---------------------------------------------------------------------------

class GlassCard(QFrame):
    """Translucent frosted panel with a soft layered shadow and hairline border."""

    SHADOW_X = 7
    SHADOW_TOP = 3
    SHADOW_BOTTOM = 12

    def __init__(self, parent: QWidget | None = None, radius: float = 22.0, padding: int = 18, spacing: int = 10, shadow: bool = True) -> None:
        super().__init__(parent)
        self._radius = float(radius)
        self._padding = int(padding)
        self._shadow = bool(shadow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QVBoxLayout(self)
        self._apply_margins()
        self.body.setSpacing(int(spacing))
        theme_manager.changed.connect(self.update)

    def _apply_margins(self) -> None:
        sx = self.SHADOW_X if self._shadow else 2
        top = self.SHADOW_TOP if self._shadow else 2
        bottom = self.SHADOW_BOTTOM if self._shadow else 2
        self.body.setContentsMargins(self._padding + sx, self._padding + top, self._padding + sx, self._padding + bottom)

    def card_rect(self) -> QRectF:
        if not self._shadow:
            return QRectF(self.rect()).adjusted(1, 1, -1, -1)
        return QRectF(self.rect()).adjusted(self.SHADOW_X, self.SHADOW_TOP, -self.SHADOW_X, -self.SHADOW_BOTTOM)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        card = self.card_rect()
        radius = self._radius

        if self._shadow:
            shadow_color = QColor(*p.card_shadow)
            # Soft fake blur with several expanding, faint rounded layers.
            for i in range(7, 0, -1):
                layer = QColor(shadow_color)
                layer.setAlpha(max(1, int(shadow_color.alpha() * 0.13)))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(layer)
                grow = i * 0.55
                r = card.adjusted(-grow * 0.35, -grow * 0.1 + 1.5, grow * 0.35, grow + 2.0 + i * 2.3)
                painter.drawRoundedRect(r, radius + grow * 0.35, radius + grow * 0.35)

        path = QPainterPath()
        path.addRoundedRect(card, radius, radius)
        grad = QLinearGradient(card.topLeft(), card.bottomLeft())
        grad.setColorAt(0.0, qc(p.card_top))
        grad.setColorAt(1.0, qc(p.card_bottom))
        painter.fillPath(path, grad)

        # Subtle inner top sheen.
        painter.save()
        painter.setClipPath(path)
        sheen = QLinearGradient(card.left(), card.top(), card.right(), card.top() + card.height() * 0.55)
        sheen.setColorAt(0.0, qc(p.card_highlight, 38 if t.is_dark else 120))
        sheen.setColorAt(0.35, qc(p.card_highlight, 0))
        sheen.setColorAt(1.0, qc(p.card_highlight, 0))
        painter.fillRect(card, sheen)
        painter.restore()

        # Hairline glass border.
        pen = QPen(qc(p.card_border))
        pen.setWidthF(1.0)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        # Bright specular line along the top edge.
        if card.width() > radius * 2.5:
            hl = QLinearGradient(card.left() + radius, card.top(), card.right() - radius, card.top())
            hi = qc(p.card_highlight, 150 if t.is_dark else 220)
            mid = QColor(hi)
            hl.setColorAt(0.0, QColor(hi.red(), hi.green(), hi.blue(), 0))
            hl.setColorAt(0.5, mid)
            hl.setColorAt(1.0, QColor(hi.red(), hi.green(), hi.blue(), 0))
            pen = QPen(QBrush(hl), 1.2)
            painter.setPen(pen)
            painter.drawLine(QPointF(card.left() + radius, card.top() + 0.8), QPointF(card.right() - radius, card.top() + 0.8))
        painter.end()


class InsetPanel(QFrame):
    """Rounded inset surface (QSS role=inset)."""

    def __init__(self, parent: QWidget | None = None, role: str = "inset") -> None:
        super().__init__(parent)
        self.setProperty("role", role)


# ---------------------------------------------------------------------------
# ToggleSwitch
# ---------------------------------------------------------------------------

class ToggleSwitch(QWidget):
    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._offset = 0.0 if not checked else 1.0
        self._hover = False
        self._enabled = True
        self.setFixedSize(48, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        if checked:
            self._offset = 1.0

    def get_offset(self) -> float:
        return self._offset

    def set_offset(self, value: float) -> None:
        self._offset = float(value)
        self.update()

    offset = Property(float, get_offset, set_offset)

    def isChecked(self) -> bool:  # noqa: N802
        return self._checked

    def setChecked(self, value: bool, emit: bool = False) -> None:  # noqa: N802
        value = bool(value)
        if value == self._checked:
            self._offset = 1.0 if value else 0.0
            self.update()
            if emit:
                self.toggled.emit(value)
            return
        self._checked = value
        target = 1.0 if value else 0.0
        if self.isVisible():
            self._anim.stop()
            self._anim.setStartValue(self._offset)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._offset = target
        self.update()
        if emit:
            self.toggled.emit(value)

    def toggle(self) -> None:
        self.setChecked(not self._checked, emit=True)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()) and self.isEnabled():
            self.toggle()
        super().mouseReleaseEvent(event)

    def enterEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.toggle()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.45)
        track = QRectF(2, 3, self.width() - 4, self.height() - 6)
        radius = track.height() / 2
        off_color = qc(p.scrollbar) if not t.is_dark else qc("rgba(255,255,255,42)")
        on_color = qc(t.accent)
        mix = self._offset
        color = QColor(
            int(off_color.red() + (on_color.red() - off_color.red()) * mix),
            int(off_color.green() + (on_color.green() - off_color.green()) * mix),
            int(off_color.blue() + (on_color.blue() - off_color.blue()) * mix),
            int(off_color.alpha() + (on_color.alpha() - off_color.alpha()) * mix),
        )
        if self._hover:
            color = color.lighter(108) if t.is_dark else color.darker(105)
        # focus ring
        if self.hasFocus():
            glow = QColor(t.accent)
            glow.setAlpha(70)
            painter.setPen(QPen(glow, 2.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track.adjusted(-1.5, -1.5, 1.5, 1.5), radius + 1.5, radius + 1.5)
        painter.setPen(QPen(QColor(255, 255, 255, 40 if t.is_dark else 160), 1.0))
        painter.setBrush(color)
        painter.drawRoundedRect(track, radius, radius)
        # knobs
        knob_d = track.height() - 4
        x_min = track.left() + 2
        x_max = track.right() - knob_d - 2
        kx = x_min + (x_max - x_min) * self._offset
        knob_rect = QRectF(kx, track.top() + 2, knob_d, knob_d)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 55))
        painter.drawEllipse(knob_rect.translated(0, 1.2))
        grad = QLinearGradient(knob_rect.topLeft(), knob_rect.bottomLeft())
        grad.setColorAt(0.0, QColor("#FFFFFF"))
        grad.setColorAt(1.0, QColor("#E8ECF4"))
        painter.setBrush(grad)
        painter.setPen(QPen(QColor(255, 255, 255, 230), 0.8))
        painter.drawEllipse(knob_rect)
        painter.end()


# ---------------------------------------------------------------------------
# SegmentedControl
# ---------------------------------------------------------------------------

class SegmentedControl(QWidget):
    changed = Signal(str)

    def __init__(self, options: Iterable[tuple[str, str]], value: str | None = None, parent: QWidget | None = None, segment_width: int | None = None) -> None:
        super().__init__(parent)
        self._options = list(options)
        values = [v for v, _ in self._options]
        self._value = value if value in values else (values[0] if values else "")
        self._segment_width = segment_width
        self._indicator = float(max(0, values.index(self._value))) if self._value else 0.0
        self._hover_index = -1
        self._enabled = True
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(40)
        self._recalc_size()
        self._anim = QPropertyAnimation(self, b"indicator", self)
        self._anim.setDuration(190)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        theme_manager.changed.connect(self._on_theme)

    def _on_theme(self) -> None:
        self._recalc_size()
        self.update()

    def _segment_widths(self) -> list[float]:
        fm = QFontMetrics(self.font())
        pad = 34 if not self._segment_width else 0
        widths = []
        for _v, label in self._options:
            if self._segment_width:
                widths.append(float(self._segment_width))
            else:
                widths.append(float(max(72, fm.horizontalAdvance(label) + pad)))
        return widths

    def _recalc_size(self) -> None:
        widths = self._segment_widths()
        total = sum(widths) + 8
        self.setFixedWidth(int(math.ceil(total)))

    def _x_for_index(self, index: float) -> float:
        widths = self._segment_widths()
        x = 4.0
        for i, w in enumerate(widths):
            if i >= index:
                if i == int(index):
                    return x + (index - i) * w
                return x
            x += w
        return x - widths[-1]

    def _width_for_index(self, index: int) -> float:
        widths = self._segment_widths()
        return widths[max(0, min(len(widths) - 1, index))]

    def get_indicator(self) -> float:
        return self._indicator

    def set_indicator(self, value: float) -> None:
        self._indicator = float(value)
        self.update()

    indicator = Property(float, get_indicator, set_indicator)

    def value(self) -> str:
        return self._value

    def set_value(self, value: str, emit: bool = False) -> None:
        values = [v for v, _ in self._options]
        if value not in values:
            return
        if value == self._value:
            return
        old_index = values.index(self._value) if self._value in values else 0
        self._value = value
        target = float(values.index(value))
        if self.isVisible():
            self._anim.stop()
            self._anim.setStartValue(self._indicator)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._indicator = target
        self.update()
        if emit:
            self.changed.emit(value)

    def _index_at(self, x: float) -> int:
        widths = self._segment_widths()
        pos = 4.0
        for i, w in enumerate(widths):
            if pos <= x < pos + w:
                return i
            pos += w
        return -1

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            idx = self._index_at(event.position().x())
            if idx >= 0:
                self.set_value(self._options[idx][0], emit=True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._index_at(event.position().x()) if self.isEnabled() else -1
        if idx != self._hover_index:
            self._hover_index = idx
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hover_index = -1
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        values = [v for v, _ in self._options]
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and values:
            idx = values.index(self._value)
            idx = (idx + (1 if event.key() == Qt.Key.Key_Right else -1)) % len(values)
            self.set_value(values[idx], emit=True)
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.5)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(qc(p.inset_border), 1.0))
        painter.setBrush(qc(p.inset_bg))
        painter.drawRoundedRect(outer, 13, 13)

        idx = int(round(self._indicator))
        widths = self._segment_widths()
        ind_w = self._width_for_index(idx)
        x = self._x_for_index(self._indicator)
        ind_rect = QRectF(x, 4, ind_w, self.height() - 8)
        # selected pill
        shadow = QColor(0, 0, 0, 50 if t.is_dark else 28)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shadow)
        painter.drawRoundedRect(ind_rect.translated(0, 1.2), 10, 10)
        painter.setBrush(qc(t.accent_soft))
        painter.setPen(QPen(qc(t.accent, 150), 1.0))
        painter.drawRoundedRect(ind_rect, 10, 10)

        font = QFont(self.font())
        pos = 4.0
        selected_color = _accent_text_on_soft()
        for i, ((_value, label), w) in enumerate(zip(self._options, widths)):
            rect = QRectF(pos, 0, w, self.height())
            selected = self._options[i][0] == self._value
            if selected:
                font.setWeight(QFont.Weight.DemiBold)
                painter.setPen(selected_color)
            elif i == self._hover_index:
                font.setWeight(QFont.Weight.Medium)
                painter.setPen(qc(p.text))
            else:
                font.setWeight(QFont.Weight.Medium)
                painter.setPen(qc(p.text_secondary))
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
            pos += w
        painter.end()


# ---------------------------------------------------------------------------
# IconButton
# ---------------------------------------------------------------------------

class IconButton(QPushButton):
    def __init__(
        self,
        icon_name: str,
        tooltip: str = "",
        size: int = 34,
        icon_size: int = 18,
        variant: str = "ghost",
        role: str = "text_secondary",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._role = role
        self._variant = variant
        self.setProperty("variant", variant)
        self.setFixedSize(size, size)
        self.setIconSize(QSize(icon_size, icon_size))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if tooltip:
            self.setToolTip(tooltip)
        self._refresh_icon()
        theme_manager.changed.connect(self._refresh_icon)

    def _refresh_icon(self) -> None:
        t = tokens()
        color = getattr(t.palette, self._role, None) or t.palette.text
        if self._variant == "window" and self._icon_name == "close":
            # Keep close icon readable on hover (red background).
            color = t.palette.text_secondary
        self.setIcon(icon(self._icon_name, color, self._icon_size))

    def set_icon_name(self, name: str) -> None:
        self._icon_name = name
        self._refresh_icon()

    def set_role(self, role: str) -> None:
        self._role = role
        self._refresh_icon()


# ---------------------------------------------------------------------------
# StatusPill
# ---------------------------------------------------------------------------

class StatusPill(QWidget):
    clicked = Signal()

    def __init__(self, text: str = "", level: str = "idle", clickable: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self._level = level
        self._clickable = clickable
        self._pulse = 0.0
        self._pulse_dir = 1.0
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._animate_pulse)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if clickable else Qt.FocusPolicy.NoFocus)
        theme_manager.changed.connect(self._on_theme)

    def _on_theme(self) -> None:
        self.updateGeometry()
        self.update()

    def set_status(self, text: str, level: str = "idle", tooltip: str = "") -> None:
        self._text = text
        self._level = level
        if tooltip:
            self.setToolTip(tooltip)
        if level == "busy":
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.updateGeometry()
        self.update()

    def _animate_pulse(self) -> None:
        self._pulse += 0.08 * self._pulse_dir
        if self._pulse >= 1.0:
            self._pulse = 1.0
            self._pulse_dir = -1.0
        elif self._pulse <= 0.0:
            self._pulse = 0.0
            self._pulse_dir = 1.0
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(fm.horizontalAdvance(self._text) + (50 if self._clickable else 36), 32)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._clickable and event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self._clickable and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        level_colors = {
            "ok": p.success, "success": p.success,
            "warn": p.warning, "warning": p.warning,
            "error": p.danger, "danger": p.danger,
            "busy": t.accent, "download": t.accent, "accent": t.accent,
            "idle": p.text_tertiary,
        }
        dot_color = qc(level_colors.get(self._level, p.text_tertiary))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(qc(p.glass_button_border), 1.0))
        painter.setBrush(qc(p.glass_button_bg))
        painter.drawRoundedRect(rect, 12, 12)
        if self._level == "busy":
            painter.setOpacity(0.85)
        painter.setBrush(qc(p.scrollbar, 18 if t.is_dark else 28))
        painter.drawRoundedRect(rect, 12, 12)
        painter.setOpacity(1.0)
        # dot + glow
        center = QPointF(16, self.height() / 2.0)
        if self._level == "busy":
            glow = QColor(dot_color)
            glow.setAlpha(int(70 + 70 * self._pulse))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            r = 6.5 + self._pulse * 1.5
            painter.drawEllipse(center, r, r)
        glow2 = QColor(dot_color)
        glow2.setAlpha(55)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow2)
        painter.drawEllipse(center, 5.0, 5.0)
        painter.setBrush(dot_color)
        painter.drawEllipse(center, 3.3, 3.3)
        # text
        font = QFont(self.font())
        font.setPointSizeF(max(8.5, font.pointSizeF() - 0.8))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(qc(p.text))
        text_rect = QRectF(27, 0, self.width() - 27 - (24 if self._clickable else 10), self.height())
        elided = QFontMetrics(font).elidedText(self._text, Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        if self._clickable:
            pm = icon_pixmap("chevron-right", p.text_tertiary, 12)
            painter.drawPixmap(int(self.width() - 23), int(self.height() / 2 - 6), pm)
        painter.end()


# ---------------------------------------------------------------------------
# ElidedLabel
# ---------------------------------------------------------------------------

class TurnIndicator(QWidget):
    """Glass pill showing whose turn it is; clicking flips the side to move."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._turn = "white"
        self._check = False
        self._game_over = False
        self._game_over_text = ""
        self._hover = False
        self.setFixedHeight(30)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("Click to switch the side to move")
        theme_manager.changed.connect(self._on_theme)

    def _on_theme(self) -> None:
        self.updateGeometry()
        self.update()

    def set_state(self, turn: str, check: bool = False, game_over: bool = False, game_over_text: str = "") -> None:
        self._turn = "black" if turn == "black" else "white"
        self._check = bool(check)
        self._game_over = bool(game_over)
        self._game_over_text = game_over_text
        self._refresh_cursor()
        self.updateGeometry()
        self.update()

    def _refresh_cursor(self) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor if self._game_over else Qt.CursorShape.PointingHandCursor)

    def _label(self) -> str:
        if self._game_over:
            return self._game_over_text or "Game over"
        text = "White to move" if self._turn == "white" else "Black to move"
        if self._check:
            text += " · Check"
        return text

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(fm.horizontalAdvance(self._label()) + 42, 30)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
            and not self._game_over
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if not self._game_over and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(qc(t.accent if self._hover else p.inset_border), 1.0))
        painter.setBrush(qc(p.inset_bg))
        painter.drawRoundedRect(rect, 11, 11)
        # side disc
        c = QPointF(17, self.height() / 2.0)
        if self._turn == "white":
            grad = QLinearGradient(c.x() - 6, c.y() - 6, c.x() + 6, c.y() + 6)
            grad.setColorAt(0.0, QColor("#FFFFFF"))
            grad.setColorAt(1.0, QColor("#D7DEE8"))
            painter.setBrush(grad)
            painter.setPen(QPen(QColor(10, 16, 28, 90), 1.0))
        else:
            grad = QLinearGradient(c.x() - 6, c.y() - 6, c.x() + 6, c.y() + 6)
            grad.setColorAt(0.0, QColor("#3A4558"))
            grad.setColorAt(1.0, QColor("#0D1320"))
            painter.setBrush(grad)
            painter.setPen(QPen(QColor(255, 255, 255, 80), 1.0))
        painter.drawEllipse(c, 6.2, 6.2)
        font = QFont(self.font())
        font.setPointSizeF(max(8.5, font.pointSizeF() - 0.5))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        if self._game_over:
            painter.setPen(qc(p.text_secondary))
        elif self._check:
            painter.setPen(qc(p.warning))
        else:
            painter.setPen(qc(p.text))
        fm = QFontMetrics(font)
        text = fm.elidedText(self._label(), Qt.TextElideMode.ElideRight, self.width() - 36)
        painter.drawText(QRectF(28, 0, self.width() - 34, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.end()


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", role: str = "secondary", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._role = role
        self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text or "")
        self.setToolTip(text or "")

    def set_role(self, role: str) -> None:
        if role == self._role:
            return
        self._role = role
        self.setProperty("role", role)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(80, fm.height() + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, QFontMetrics(self.font()).height() + 4)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        color = {
            "secondary": p.text_secondary, "tertiary": p.text_tertiary,
            "warning": p.warning, "danger": p.danger, "success": p.success,
            "mono": p.text_secondary, "eyebrow": p.text_tertiary,
        }.get(self._role, p.text)
        font = QFont(self.font())
        if self._role == "eyebrow":
            font.setPointSizeF(max(7.5, font.pointSizeF() - 2.0))
            font.setWeight(QFont.Weight.Bold)
        elif self._role == "mono":
            font.setFamilies([t.mono_font])
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1.2))
        else:
            font.setPointSizeF(max(8.0, font.pointSizeF() - 0.6))
        painter = QPainter(self)
        painter.setFont(font)
        painter.setPen(qc(color))
        fm = QFontMetrics(font)
        elided = fm.elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(QRectF(0, 0, self.width(), self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        painter.end()


# ---------------------------------------------------------------------------
# EvalBar
# ---------------------------------------------------------------------------

class EvalBar(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cp: int | None = None
        self._mate: int | None = None
        self._available = False
        self.setFixedHeight(10)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme_manager.changed.connect(self.update)

    def set_eval(self, cp: int | None, mate: int | None, available: bool = True) -> None:
        self._cp = cp
        self._mate = mate
        self._available = available
        self.update()

    def _share(self) -> float:
        if not self._available:
            return 0.5
        if self._mate is not None:
            return 1.0 if self._mate > 0 else 0.0
        cp = self._cp or 0
        return 0.5 + 0.5 * math.tanh(cp / 420.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0, 1, 0, -1)
        radius = rect.height() / 2
        painter.setPen(QPen(qc(p.inset_border), 1.0))
        painter.setBrush(qc(p.inset_bg))
        painter.drawRoundedRect(rect, radius, radius)
        if not self._available:
            painter.end()
            return
        share = max(0.0, min(1.0, self._share()))
        inner = rect.adjusted(1.5, 1.5, -1.5, -1.5)
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(inner, inner.height() / 2, inner.height() / 2)
        painter.setClipPath(clip)
        # dark half
        dark_grad = QLinearGradient(inner.topLeft(), inner.bottomRight())
        dark_grad.setColorAt(0.0, QColor("#2A3448"))
        dark_grad.setColorAt(1.0, QColor("#141B2B"))
        painter.fillRect(inner, dark_grad)
        # white share
        white_w = inner.width() * share
        white_rect = QRectF(inner.left(), inner.top(), white_w, inner.height())
        white_grad = QLinearGradient(white_rect.topLeft(), white_rect.topRight())
        white_grad.setColorAt(0.0, QColor("#FFFFFF"))
        white_grad.setColorAt(1.0, QColor("#E3E9F4"))
        painter.fillRect(white_rect, white_grad)
        # marker
        x = inner.left() + white_w
        glow = QColor(t.accent)
        glow.setAlpha(80)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawRoundedRect(QRectF(x - 5, inner.top(), 10, inner.height()), 4, 4)
        painter.setBrush(qc(t.accent))
        painter.drawRoundedRect(QRectF(x - 1.6, inner.top() - 1, 3.2, inner.height() + 2), 1.6, 1.6)
        painter.restore()
        painter.end()


# ---------------------------------------------------------------------------
# GlassComboBox
# ---------------------------------------------------------------------------

class GlassComboBox(QComboBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMaxVisibleItems(12)
        theme_manager.changed.connect(self._on_theme)

    def _on_theme(self) -> None:
        self.update()

    def add_option(self, label: str, value: Any = None) -> None:
        self.addItem(label, value if value is not None else label)

    def set_options(self, options: list[tuple[str, Any]], current: Any = None) -> None:
        self.blockSignals(True)
        self.clear()
        for label, value in options:
            self.addItem(label, value)
        if current is not None:
            self.set_value(current)
        self.blockSignals(False)

    def value(self) -> Any:
        return self.currentData()

    def set_value(self, value: Any, emit: bool = False) -> None:
        idx = self.findData(value)
        if idx >= 0:
            if emit:
                self.setCurrentIndex(idx)
            else:
                self.blockSignals(True)
                self.setCurrentIndex(idx)
                self.blockSignals(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = tokens().palette.text_tertiary
        pm = icon_pixmap("chevron-down", color, 12)
        painter.drawPixmap(self.width() - 25, (self.height() - 12) // 2, pm)
        painter.end()


# ---------------------------------------------------------------------------
# StepperSpinBox
# ---------------------------------------------------------------------------

class StepperSpinBox(QFrame):
    valueChanged = Signal(float)

    def __init__(
        self,
        minimum: float = 0.0,
        maximum: float = 100.0,
        step: float = 1.0,
        decimals: int = 0,
        suffix: str = "",
        value: float = 0.0,
        width: int = 136,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._min = float(minimum)
        self._max = float(maximum)
        self._step = float(step) if step else 1.0
        self._decimals = int(decimals)
        self._suffix = suffix or ""
        self._value = float(min(max(value, self._min), self._max))
        self.setProperty("role", "inset")
        self.setFixedSize(width, 36)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(0)
        self.btn_minus = QPushButton()
        self.btn_plus = QPushButton()
        for b, name in ((self.btn_minus, "minus"), (self.btn_plus, "plus")):
            b.setFixedSize(28, 28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setIconSize(QSize(13, 13))
            b.setProperty("stepper", True)
            b.setIcon(icon(name, tokens().palette.text_secondary, 13))
            lay.addWidget(b)
        self.edit = QLineEdit()
        self.edit.setObjectName("stepperEdit")
        self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.edit.setFixedHeight(28)
        self.edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.edit.setStyleSheet(
            "QLineEdit#stepperEdit { border: none; background: transparent; padding: 0px 2px; "
            "font-weight: 650; font-size: 13px; }"
        )
        lay.addWidget(self.edit, 1)
        self.btn_minus.clicked.connect(lambda: self._nudge(-1))
        self.btn_plus.clicked.connect(lambda: self._nudge(1))
        self.edit.editingFinished.connect(self._commit_text)
        self._refresh_text()
        self._update_buttons()
        theme_manager.changed.connect(self._refresh_icon)
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        t = tokens()
        self.btn_minus.setIcon(icon("minus", t.palette.text_secondary, 13))
        self.btn_plus.setIcon(icon("plus", t.palette.text_secondary, 13))
        color = qc(t.palette.muted if not self.isEnabled() else t.palette.text).name()
        self.edit.setStyleSheet(
            "QLineEdit#stepperEdit { border: none; background: transparent; padding: 0px 2px; "
            f"font-weight: 650; font-size: 13px; color: {color}; }}"
        )

    def _format(self, value: float) -> str:
        if self._decimals <= 0:
            text = str(int(round(value)))
        else:
            text = f"{value:.{self._decimals}f}"
        return f"{text}{self._suffix}"

    def _refresh_text(self) -> None:
        self.edit.setText(self._format(self._value))

    def _update_buttons(self) -> None:
        self.btn_minus.setEnabled(self.isEnabled() and self._value > self._min + 1e-9)
        self.btn_plus.setEnabled(self.isEnabled() and self._value < self._max - 1e-9)

    def _round(self, value: float) -> float:
        factor = 10 ** self._decimals
        return round(value * factor) / factor if factor else round(value)

    def value(self) -> float:
        return self._value

    def setValue(self, value: float, emit: bool = False) -> None:  # noqa: N802
        try:
            value = float(value)
        except (TypeError, ValueError):
            return
        value = self._round(max(self._min, min(self._max, value)))
        changed = abs(value - self._value) > 1e-9
        self._value = value
        self._refresh_text()
        self._update_buttons()
        if emit and changed:
            self.valueChanged.emit(self._value)

    def _nudge(self, direction: int) -> None:
        self.setValue(self._value + direction * self._step, emit=True)

    def _commit_text(self) -> None:
        raw = self.edit.text().strip()
        if self._suffix and raw.lower().endswith(self._suffix.strip().lower()):
            raw = raw[: -len(self._suffix.strip())]
        raw = raw.replace(",", ".")
        match = re.search(r"-?\d+(?:\.\d+)?", raw)
        if not match:
            self._refresh_text()
            return
        try:
            value = float(match.group(0))
        except ValueError:
            self._refresh_text()
            return
        self.setValue(value, emit=True)
        self._refresh_text()

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        self.edit.setEnabled(enabled)
        self._update_buttons()
        self._refresh_icon()

    def wheelEvent(self, event) -> None:  # noqa: N802
        # Only change value when the editor has focus, preventing accidental edits
        # while scrolling a settings page.
        if self.edit.hasFocus():
            self._nudge(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            event.ignore()


# ---------------------------------------------------------------------------
# AccentPicker
# ---------------------------------------------------------------------------

class AccentPicker(QWidget):
    changed = Signal(str)

    def __init__(self, value: str = "blue", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value = value if value in ACCENTS else "blue"
        self._hover = -1
        self._keys = list(ACCENTS.keys())
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(len(self._keys) * 34 + 4, 38)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        theme_manager.changed.connect(self.update)

    def value(self) -> str:
        return self._value

    def set_value(self, value: str, emit: bool = False) -> None:
        if value in ACCENTS and value != self._value:
            self._value = value
            self.update()
            if emit:
                self.changed.emit(value)

    def _index_at(self, x: float) -> int:
        idx = int((x - 4) // 34)
        return idx if 0 <= idx < len(self._keys) else -1

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._index_at(event.position().x())
        if idx >= 0:
            self.set_value(self._keys[idx], emit=True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self._index_at(event.position().x())
        if idx != self._hover:
            self._hover = idx
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for i, key in enumerate(self._keys):
            cx = 4 + i * 34 + 15
            cy = self.height() / 2
            color = qc(ACCENTS[key]["dark" if t.is_dark else "light"])
            selected = key == self._value
            if selected:
                ring = QColor(t.palette.text)
                ring.setAlpha(220)
                painter.setPen(QPen(ring, 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), 14, 14)
            if i == self._hover and not selected:
                painter.setPen(QPen(qc(t.palette.card_highlight, 160), 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), 14, 14)
            grad = QRadialGradient(QPointF(cx - 3, cy - 4), 16)
            grad.setColorAt(0.0, color.lighter(125))
            grad.setColorAt(1.0, color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(cx, cy), 10, 10)
            if selected:
                pm = icon_pixmap("check", ACCENTS[key]["fg"], 12)
                painter.drawPixmap(int(cx - 6), int(cy - 6), pm)
        painter.end()


# ---------------------------------------------------------------------------
# Small helper widgets
# ---------------------------------------------------------------------------

def hline(role: str = "divider") -> QFrame:
    line = QFrame()
    line.setProperty("role", role)
    line.setFrameShape(QFrame.Shape.NoFrame)
    line.setFixedHeight(1)
    return line


def label(text: str, role: str = "", wrap: bool = False) -> QLabel:
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    lbl.setWordWrap(wrap)
    return lbl


class BusySpinner(QWidget):
    """Small rotating arc shown while Stockfish is thinking."""

    def __init__(self, size: int = 16, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._angle = 0.0
        self._active = False
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        theme_manager.changed.connect(self.update)

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        if self._active and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._active:
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._angle = (self._angle + 6.0) % 360.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        base = QColor(t.accent)
        base.setAlpha(50)
        painter.setPen(QPen(base, 2.0))
        painter.drawEllipse(rect)
        arc = QColor(t.accent)
        pen = QPen(arc, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, int(-self._angle * 16), int(-100 * 16))
        painter.end()
