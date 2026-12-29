"""Full-screen translucent region selector for choosing the chess board area."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from ui.icons import icon_pixmap
from ui.styles.theme import qc, theme_manager, tokens
from vision.screen_capture import MonitorInfo

MIN_SELECTION = 64


class RegionSelector(QWidget):
    selected = Signal(int, list)  # monitor index, normalised [x, y, w, h]
    cancelled = Signal()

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

        # Confirm bar as real widgets so keyboard focus / hover work natively.
        self.bar = QFrame()
        self.bar.setProperty("role", "overlayBar")
        self.bar.setWindowFlags(Qt.WindowType.Widget)
        bar_lay = QHBoxLayout(self.bar)
        bar_lay.setContentsMargins(14, 10, 12, 10)
        bar_lay.setSpacing(10)
        hint = QLabel("Enter to confirm  ·  Esc to cancel  ·  double-click to apply")
        hint.setProperty("role", "tertiary")
        bar_lay.addWidget(hint)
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

    def _place_bar(self) -> None:
        self.bar.adjustSize()
        bw, bh = self.bar.width(), self.bar.height()
        x = (self.width() - bw) // 2
        y = self.height() - bh - 46
        # Keep the bar inside the window on small screens.
        x = max(12, min(x, self.width() - bw - 12))
        y = max(12, min(y, self.height() - bh - 12))
        self.bar.move(x, y)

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
                self._place_bar()
                self.bar.show()
                self.bar.raise_()
                self.confirm_btn.setFocus()
            else:
                self._reset_selection()
            self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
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
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        full = QRectF(0, 0, self.width(), self.height())
        dim = QColor(4, 8, 16, 165 if t.is_dark else 135)
        if self._selection.width() > 0 and self._selection.height() > 0:
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            path.addRect(full)
            path.addRect(QRectF(self._selection))
            painter.fillPath(path, dim)
            sel = QRectF(self._selection)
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
            # size chip just above/inside the top-left corner
            text = self._physical_size_text()
            font = QFont(t.body_font)
            font.setPixelSize(12)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(text)
            chip = QRectF(sel.left() + 10, sel.top() + 10, tw + 22, 28)
            if chip.right() > self.width() - 10:
                chip.moveRight(self.width() - 10)
            painter.setPen(QPen(QColor(255, 255, 255, 60), 1.0))
            painter.setBrush(qc(p.popup_bg, 235))
            painter.drawRoundedRect(chip, 10, 10)
            painter.setPen(QColor("#FFFFFF") if t.is_dark else qc(p.text))
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
        else:
            painter.fillRect(full, dim)

        # Top instruction glass pill
        title = "Select the chess board area"
        subtitle = "Drag tightly around the 8 × 8 squares — avoid sidebars and coordinates outside the board"
        f1 = QFont(t.display_font)
        f1.setPixelSize(17)
        f1.setWeight(QFont.Weight.DemiBold)
        f2 = QFont(t.body_font)
        f2.setPixelSize(12)
        painter.setFont(f1)
        w1 = painter.fontMetrics().horizontalAdvance(title)
        painter.setFont(f2)
        w2 = painter.fontMetrics().horizontalAdvance(subtitle)
        pill_w = max(w1, w2) + 96
        pill_h = 78
        pill = QRectF((self.width() - pill_w) / 2, 30, pill_w, pill_h)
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
