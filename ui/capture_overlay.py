"""Full-screen translucent region selector for choosing the chess board area.

The selector is a single full-screen widget that paints the dimmed backdrop, the
selection frame, the size chip and the instruction pill itself, while the confirm
bar is a real child widget (for keyboard focus and hover).  All of these pieces
are laid out so that none of them ever covers another one:

* the instruction pill is hidden as soon as the selection reaches it (and while
  a selection is being confirmed);
* the size chip is placed just outside the selection frame, falling back to the
  nearest free corner inside the frame for full-screen selections;
* the confirm bar picks the first free slot around the selection (below, above,
  bottom edge, top edge).
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy, QWidget

from ui.icons import icon_pixmap
from ui.styles.theme import qc, theme_manager, tokens
from ui.widgets.controls import ElidedLabel
from vision.screen_capture import MonitorInfo

MIN_SELECTION = 64
PILL_TEXT = "Select the chess board area"
PILL_SUBTITLE = "Drag tightly around the 8 × 8 squares — avoid sidebars and coordinates outside the board"
BAR_HINT = "Enter to confirm  ·  Esc to cancel  ·  double-click to apply"


class _BarHintLabel(ElidedLabel):
    """Hint label that reports its full natural width but can shrink and elide."""

    def __init__(self, text: str) -> None:
        super().__init__(text, "tertiary")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(fm.horizontalAdvance(self.text()) + 6, fm.height() + 4)


class RegionSelector(QWidget):
    selected = Signal(int, list)  # monitor index, normalised [x, y, w, h]
    cancelled = Signal()

    PILL_TOP = 30.0
    PILL_HEIGHT = 78.0
    CHIP_HEIGHT = 28.0
    GAP = 8.0

    def __init__(self, monitor: MonitorInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.monitor = monitor
        self._screen = None
        screens = QGuiApplication.screens()
        if screens:
            self._screen = screens[min(max(0, monitor.index), len(screens) - 1)]
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._state = "idle"  # idle | dragging | confirm
        self._origin: QPoint | None = None
        self._current: QPoint | None = None
        self._selection = QRect()
        self._finished = False

        # Confirm bar as real child widgets so keyboard focus / hover work
        # natively and the bar is part of the same translucent overlay window.
        self.bar = QFrame(self)
        self.bar.setProperty("role", "overlayBar")
        bar_lay = QHBoxLayout(self.bar)
        bar_lay.setContentsMargins(14, 10, 12, 10)
        bar_lay.setSpacing(10)
        self.hint_label = _BarHintLabel(BAR_HINT)
        bar_lay.addWidget(self.hint_label, 1)
        self.retry_btn = QPushButton("Retry")
        self.retry_btn.setProperty("variant", "secondary")
        self.retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry_btn.clicked.connect(self._reset_selection)
        bar_lay.addWidget(self.retry_btn)
        self.confirm_btn = QPushButton("Use Selection")
        self.confirm_btn.setProperty("variant", "primary")
        self.confirm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_btn.setIcon(QIcon(icon_pixmap("check", tokens().accent_fg, 15)))
        self.confirm_btn.setIconSize(QSize(15, 15))
        self.confirm_btn.clicked.connect(self._accept)
        bar_lay.addWidget(self.confirm_btn)
        self.bar.hide()
        theme_manager.changed.connect(self.update)

    # --------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._screen is not None:
            try:
                self.setScreen(self._screen)
            except Exception:
                pass
            self.setGeometry(self._screen.geometry())
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    # ---------------------------------------------------------------- geometry
    def _clamp_point(self, pos: QPoint) -> QPoint:
        return QPoint(max(0, min(self.width() - 1, pos.x())), max(0, min(self.height() - 1, pos.y())))

    def _selection_norm(self) -> list[float]:
        r = self._selection
        w = max(1, self.width())
        h = max(1, self.height())
        return [r.x() / w, r.y() / h, r.width() / w, r.height() / h]

    def _physical_size_text(self) -> str:
        r = self._selection
        w = max(1, self.width())
        h = max(1, self.height())
        pw = int(round(r.width() / w * self.monitor.physical_width))
        ph = int(round(r.height() / h * self.monitor.physical_height))
        return f"{pw} × {ph} px"

    def _has_selection(self) -> bool:
        return self._selection.width() > 0 and self._selection.height() > 0

    @staticmethod
    def _fonts():
        t = tokens()
        f1 = QFont(t.display_font)
        f1.setPixelSize(17)
        f1.setWeight(QFont.Weight.DemiBold)
        f2 = QFont(t.body_font)
        f2.setPixelSize(12)
        f3 = QFont(t.body_font)
        f3.setPixelSize(12)
        f3.setWeight(QFont.Weight.DemiBold)
        return t, f1, f2, f3

    def _pill_rect(self) -> QRectF:
        _t, f1, f2, _f3 = self._fonts()
        w1 = QFontMetrics(f1).horizontalAdvance(PILL_TEXT)
        w2 = QFontMetrics(f2).horizontalAdvance(PILL_SUBTITLE)
        max_w = max(240.0, self.width() - 40.0)
        pill_w = min(max(w1, w2) + 96.0, max_w)
        return QRectF((self.width() - pill_w) / 2.0, self.PILL_TOP, pill_w, self.PILL_HEIGHT)

    def _pill_visible(self) -> bool:
        """The instruction pill never shares pixels with the selection frame."""
        if self._state == "confirm":
            return False
        if not self._has_selection():
            return True
        pill = self._pill_rect().adjusted(-10.0, -10.0, 10.0, 10.0)
        return not pill.intersects(QRectF(self._selection))

    def _bar_rect(self) -> QRectF:
        return QRectF(self.bar.geometry())

    def _size_chip_rect(self) -> QRectF:
        """Place the size chip outside the frame whenever there is room."""
        sel = QRectF(self._selection)
        _t, _f1, _f2, f3 = self._fonts()
        text = self._physical_size_text()
        cw = float(QFontMetrics(f3).horizontalAdvance(text) + 22)
        ch = self.CHIP_HEIGHT
        gap = self.GAP
        bounds = QRectF(self.rect()).adjusted(8.0, 8.0, -8.0, -8.0)

        def clamp_x(x: float) -> float:
            return max(bounds.left(), min(x, bounds.right() - cw))

        def clamp_y(y: float) -> float:
            return max(bounds.top(), min(y, bounds.bottom() - ch))

        above_y = sel.top() - gap - ch
        below_y = sel.bottom() + 1.0 + gap
        outside = [
            QRectF(clamp_x(sel.left()), above_y, cw, ch),               # above, left-aligned
            QRectF(clamp_x(sel.left()), below_y, cw, ch),               # below, left-aligned
            QRectF(clamp_x(sel.right() + 1.0 - cw), above_y, cw, ch),   # above, right-aligned
            QRectF(clamp_x(sel.right() + 1.0 - cw), below_y, cw, ch),   # below, right-aligned
            QRectF(sel.right() + 1.0 + gap, clamp_y(sel.top() + 10.0), cw, ch),
            QRectF(sel.right() + 1.0 + gap, clamp_y(sel.bottom() - ch - 10.0), cw, ch),
            QRectF(sel.left() - gap - cw, clamp_y(sel.top() + 10.0), cw, ch),
            QRectF(sel.left() - gap - cw, clamp_y(sel.bottom() - ch - 10.0), cw, ch),
        ]
        inside = [
            QRectF(sel.left() + 10.0, sel.top() + 10.0, cw, ch),
            QRectF(sel.right() - cw - 10.0, sel.top() + 10.0, cw, ch),
            QRectF(sel.left() + 10.0, sel.bottom() - ch - 10.0, cw, ch),
            QRectF(sel.right() - cw - 10.0, sel.bottom() - ch - 10.0, cw, ch),
        ]
        obstacles: list[QRectF] = []
        if self._pill_visible():
            obstacles.append(self._pill_rect().adjusted(-6.0, -6.0, 6.0, 6.0))
        if self.bar.isVisible():
            obstacles.append(self._bar_rect().adjusted(-6.0, -6.0, 6.0, 6.0))
        for rect in outside:
            if not bounds.contains(rect):
                continue
            if rect.intersects(sel):
                continue
            if any(rect.intersects(ob) for ob in obstacles):
                continue
            return rect
        for rect in inside:
            if not bounds.contains(rect):
                continue
            if any(rect.intersects(ob) for ob in obstacles):
                continue
            return rect
        # Degenerate case (selection fills the whole screen): clamp the first slot.
        return QRectF(clamp_x(sel.left() + 10.0), clamp_y(sel.top() + 10.0), cw, ch)

    def _bar_natural_size(self) -> tuple[float, float]:
        self.bar.setMaximumWidth(16777215)
        self.bar.setMinimumWidth(0)
        self.bar.adjustSize()
        return float(self.bar.width()), float(self.bar.height())

    def _bar_min_width(self) -> float:
        """Narrowest usable bar: both buttons, margins and a short hint fragment."""
        lay = self.bar.layout()
        m = lay.contentsMargins()
        buttons = self.retry_btn.sizeHint().width() + self.confirm_btn.sizeHint().width()
        spacing = lay.spacing()
        return float(m.left() + m.right() + buttons + 2 * spacing + 70)

    def _place_bar(self) -> None:
        """Position the confirm bar in the first free slot around the selection.

        The bar keeps its natural width whenever a free slot can hold it.  When
        only a narrow strip is free (for example a half-screen tall selection),
        the bar shrinks down to its buttons and the hint text is elided instead
        of letting the bar cover the selection.  Only if the selection leaves no
        usable strip at all does the bar fall back to the classic bottom-centre
        position on top of it.
        """
        nat_w, bh = self._bar_natural_size()
        min_w = self._bar_min_width()
        w, h = float(self.width()), float(self.height())
        margin = 12.0
        gap = 14.0
        sel = QRectF(self._selection)
        placed: tuple[float, float, float, bool] | None = None  # x, y, width, centred-positive
        if self._has_selection():
            scy = sel.center().y() - bh / 2.0

            def band_clear(y: float) -> bool:
                return (y + bh <= sel.top() - gap) or (y >= sel.bottom() + 1.0 + gap)

            # Horizontal bands: full available width, centred.
            for y in (
                h - bh - 46.0,                # classic bottom-centre slot
                sel.bottom() + 1.0 + gap,     # right below the selection
                sel.top() - gap - bh,         # right above the selection
                30.0,                         # top-centre slot
            ):
                if y < margin or y + bh > h - margin or not band_clear(y):
                    continue
                placed = (0.0, y, w - 2.0 * margin, True)
                break

            # Vertical strips beside the selection.
            if placed is None:
                right_x = sel.right() + 1.0 + gap
                right_avail = w - margin - right_x
                left_edge = sel.left() - gap
                left_avail = left_edge - margin
                if right_avail >= left_avail and right_avail >= min_w:
                    placed = (right_x, scy, right_avail, False)
                elif left_avail >= min_w:
                    placed = (margin, scy, left_avail, False)

        if placed is None:
            # Idle state or a selection so large that no free strip remains.
            placed = (0.0, h - bh - 46.0, w - 2.0 * margin, True)

        _x, y, avail, _centred = placed
        bw = min(nat_w, avail)
        y = max(margin, min(y, h - bh - margin))
        if _centred:
            x = (w - bw) / 2.0
        else:
            x = _x
        self.bar.resize(int(round(bw)), int(round(bh)))
        self.bar.move(int(round(x)), int(round(y)))

    def _reset_selection(self) -> None:
        self._state = "idle"
        self._origin = None
        self._current = None
        self._selection = QRect()
        self.bar.hide()
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
        self.update()

    def _accept(self) -> None:
        if self._selection.width() < MIN_SELECTION or self._selection.height() < MIN_SELECTION:
            return
        self._finished = True
        norm = self._selection_norm()
        self.selected.emit(self.monitor.index, norm)
        self.close()

    def _cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.cancelled.emit()
        self.close()

    # ------------------------------------------------------------------- events
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.bar.isVisible():
            self._place_bar()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._reset_selection()
            self._origin = self._clamp_point(event.position().toPoint())
            self._current = self._origin
            self._selection = QRect(self._origin, self._origin)
            self._state = "dragging"
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self._cancel()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._state == "dragging" and self._origin is not None:
            self._current = self._clamp_point(event.position().toPoint())
            self._selection = QRect(self._origin, self._current).normalized()
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._state == "dragging":
            self._current = self._clamp_point(event.position().toPoint())
            self._selection = QRect(self._origin, self._current).normalized() if self._origin is not None else QRect()
            if self._selection.width() >= MIN_SELECTION and self._selection.height() >= MIN_SELECTION:
                self._state = "confirm"
                self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
                self.bar.show()
                self._place_bar()
                self.bar.raise_()
                self.confirm_btn.setFocus()
            else:
                self._reset_selection()
            self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if self._state == "confirm":
            self._accept()
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._state == "confirm":
            self._accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._finished:
            self._finished = True
            self.cancelled.emit()
        super().closeEvent(event)

    # -------------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802
        t, f1, f2, f3 = self._fonts()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        full = QRectF(0, 0, self.width(), self.height())
        dim = QColor(4, 8, 16, 165 if t.is_dark else 135)
        if self._has_selection():
            sel = QRectF(self._selection)
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            path.addRect(full)
            path.addRect(sel)
            painter.fillPath(path, dim)
            accent = qc(t.accent)
            # subtle inner glow line
            painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 80), 5.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sel.adjusted(-2, -2, 2, 2))
            pen = QPen(accent, 2.0)
            painter.setPen(pen)
            painter.drawRect(sel)
            # corner handles
            handle_len = 16.0
            hw = 4.0
            painter.setPen(QPen(QColor("#FFFFFF"), hw, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            corners = [
                (sel.left(), sel.top(), 1, 1),
                (sel.right(), sel.top(), -1, 1),
                (sel.left(), sel.bottom(), 1, -1),
                (sel.right(), sel.bottom(), -1, -1),
            ]
            for cx, cy, dx, dy in corners:
                painter.drawLine(int(cx), int(cy), int(cx + dx * handle_len), int(cy))
                painter.drawLine(int(cx), int(cy), int(cx), int(cy + dy * handle_len))
            # size chip — never covers the selection or the confirm bar
            text = self._physical_size_text()
            painter.setFont(f3)
            chip = self._size_chip_rect()
            painter.setPen(QPen(QColor(255, 255, 255, 60), 1.0))
            painter.setBrush(qc(p.popup_bg, 235))
            painter.drawRoundedRect(chip, 10, 10)
            painter.setPen(QColor("#FFFFFF") if t.is_dark else qc(p.text))
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
        else:
            painter.fillRect(full, dim)

        # Top instruction pill — hidden while the selection overlaps its area.
        if self._pill_visible():
            pill = self._pill_rect()
            fm1 = QFontMetrics(f1)
            fm2 = QFontMetrics(f2)
            inner_w = max(40.0, pill.width() - 84.0)
            title = fm1.elidedText(PILL_TEXT, Qt.TextElideMode.ElideRight, int(inner_w))
            subtitle = fm2.elidedText(PILL_SUBTITLE, Qt.TextElideMode.ElideRight, int(inner_w))
            painter.setPen(QPen(qc(p.card_border, 150), 1.0))
            painter.setBrush(qc(p.popup_bg, 238))
            painter.drawRoundedRect(pill, 22, 22)
            pm = icon_pixmap("scan", t.accent, 30)
            painter.drawPixmap(int(pill.left() + 24), int(pill.center().y() - 15), pm)
            painter.setFont(f1)
            painter.setPen(qc(p.text))
            painter.drawText(QRectF(pill.left() + 68, pill.top() + 14, pill.width() - 84, 26), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
            painter.setFont(f2)
            painter.setPen(qc(p.text_secondary))
            painter.drawText(QRectF(pill.left() + 68, pill.top() + 41, pill.width() - 84, 24), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, subtitle)
        painter.end()
