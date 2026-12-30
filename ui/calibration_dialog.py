"""Interactive board calibration dialog.

Lets the user correct recognised pieces on the actual captured screenshot and
optionally learn templates for the current board theme.  "Auto-learn from the
starting position" provides one-click calibration for standard piece sets.
"""
from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.controller import AppController
from ui.dialogs import GlassDialog, MessageDialog
from ui.icons import icon_pixmap, piece_pixmap
from ui.styles.theme import make_transparent, qc, theme_manager, tokens
from ui.widgets.controls import ElidedLabel, InsetPanel, SegmentedControl, ToggleSwitch, hline
from vision.board_analyzer import CalibrationContext
from vision.fen_generator import standard_visual_grid

PIECE_NAMES = {
    "wK": ("King", "White king"), "wQ": ("Queen", "White queen"), "wR": ("Rook", "White rook"),
    "wB": ("Bishop", "White bishop"), "wN": ("Knight", "White knight"), "wP": ("Pawn", "White pawn"),
    "bK": ("King", "Black king"), "bQ": ("Queen", "Black queen"), "bR": ("Rook", "Black rook"),
    "bB": ("Bishop", "Black bishop"), "bN": ("Knight", "Black knight"), "bP": ("Pawn", "Black pawn"),
}


class CalibrationCanvas(QWidget):
    """Screenshot preview with an editable 8×8 overlay."""

    cellClicked = Signal(int, int)
    # Reserved strip at the top of the canvas for the status pill, so the pill can
    # never cover the screenshot, the board or its coordinate labels.
    HEADER_HEIGHT = 44.0
    STATUS_TOP = 11.0
    STATUS_HEIGHT = 28.0

    def __init__(self, ctx: CalibrationContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._grid = [row[:] for row in ctx.grid.labels]
        self._original = [row[:] for row in ctx.grid.labels]
        self._dirty: set[tuple[int, int]] = set()
        self._orientation = ctx.orientation
        self._brush: str | None = None  # None=inspect, "."=empty, else piece code
        self._hover: tuple[int, int] | None = None
        self._uncertain = set(ctx.grid.uncertain)
        self._status_text = self._default_status()
        rgb = cv2.cvtColor(ctx.roi_bgr, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        self._image = QImage(np.ascontiguousarray(rgb).data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(560, 380)
        self.setMouseTracking(True)
        theme_manager.changed.connect(self.update)

    # --------------------------------------------------------------- accessors
    def labels(self) -> list[list[str]]:
        return [row[:] for row in self._grid]

    def orientation(self) -> str:
        return self._orientation

    def _default_status(self) -> str:
        src = {"user": "Calibrated templates", "builtin": "Bundled templates", "heuristic": "Heuristic mode", "none": "No templates"}.get(self.ctx.grid.source, self.ctx.grid.source)
        return f"{src} · {int(round(self.ctx.confidence * 100))}% confidence"

    def set_orientation(self, orientation: str) -> None:
        self._orientation = "black" if orientation == "black" else "white"
        self.update()

    def set_brush(self, brush: str | None) -> None:
        self._brush = brush
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor if brush is not None else Qt.CursorShape.ArrowCursor))
        self.update()

    def set_status(self, text: str) -> None:
        self._status_text = text
        self.setToolTip(text)
        self.update()

    def _status_font(self) -> QFont:
        t = tokens()
        font = QFont(t.body_font)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        return font

    def _status_chip_rect(self) -> QRectF:
        fm = QFontMetrics(self._status_font())
        max_text_w = max(40, self.width() - 28 - 34)
        shown = fm.elidedText(self._status_text, Qt.TextElideMode.ElideRight, max_text_w)
        sw = float(min(max_text_w, fm.horizontalAdvance(shown)) + 34)
        return QRectF(14.0, self.STATUS_TOP, sw, self.STATUS_HEIGHT)

    def reset(self) -> None:
        self._grid = [row[:] for row in self._original]
        self._dirty.clear()
        self.set_status(self._default_status())
        self.update()

    def set_standard_layout(self) -> None:
        self._grid = standard_visual_grid(self._orientation)
        self._dirty = {(r, c) for r in range(8) for c in range(8)}
        self.update()

    # ---------------------------------------------------------------- geometry
    def _layout(self) -> tuple[QRectF, QRectF, float, float]:
        margin = 22.0
        top = margin + self.HEADER_HEIGHT
        avail_w = max(50.0, self.width() - 2 * margin)
        avail_h = max(50.0, self.height() - top - margin)
        iw, ih = self._image.width(), self._image.height()
        scale = min(avail_w / iw, avail_h / ih)
        tw, th = iw * scale, ih * scale
        target = QRectF((self.width() - tw) / 2.0, top + (avail_h - th) / 2.0, tw, th)
        bx, by, bw, bh = self.ctx.board_rect
        board = QRectF(target.x() + bx * scale, target.y() + by * scale, bw * scale, bh * scale)
        return target, board, board.width() / 8.0, board.height() / 8.0

    def _cell_at(self, pos: QPointF) -> tuple[int, int] | None:
        _target, board, cw, ch = self._layout()
        if not board.contains(pos):
            return None
        col = int((pos.x() - board.left()) / cw)
        row = int((pos.y() - board.top()) / ch)
        if 0 <= col < 8 and 0 <= row < 8:
            return row, col
        return None

    # ------------------------------------------------------------------ events
    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        cell = self._cell_at(event.position())
        if cell != self._hover:
            self._hover = cell
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._brush is not None:
            cell = self._cell_at(event.position())
            if cell is not None:
                row, col = cell
                new_label = "." if self._brush == "." else self._brush
                if self._grid[row][col] != new_label:
                    self._grid[row][col] = new_label
                    if new_label == self._original[row][col]:
                        self._dirty.discard((row, col))
                    else:
                        self._dirty.add((row, col))
                    self._uncertain.discard((row, col))
                    self.update()
                self.cellClicked.emit(row, col)
        super().mousePressEvent(event)

    # -------------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Matte backdrop
        back = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QPen(qc(p.inset_border), 1.0))
        painter.setBrush(qc(p.inset_bg))
        painter.drawRoundedRect(back, 16, 16)

        target, board, cw, ch = self._layout()
        clip = QPainterPath()
        clip.addRoundedRect(target, 12, 12)
        painter.save()
        painter.setClipPath(clip)
        painter.drawImage(target, self._image)
        # Dim everything outside the detected 8×8 grid for focus.
        dim_path = QPainterPath()
        dim_path.setFillRule(Qt.FillRule.OddEvenFill)
        dim_path.addRect(target)
        dim_path.addRect(board)
        painter.fillPath(dim_path, QColor(3, 7, 14, 105))
        painter.restore()

        # Coordinate labels around the board
        font = QFont(t.body_font)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        painter.setPen(qc(p.text_secondary))
        for col in range(8):
            letter = chr(ord("a") + col) if self._orientation == "white" else chr(ord("h") - col)
            cx = board.left() + (col + 0.5) * cw
            tw = fm.horizontalAdvance(letter)
            y = board.top() - 8
            if y - fm.ascent() < target.top() + 2:
                y = board.top() + fm.ascent() + 4
            painter.drawText(QPointF(cx - tw / 2.0, y), letter)
        for row in range(8):
            number = str(8 - row) if self._orientation == "white" else str(row + 1)
            cy = board.top() + (row + 0.5) * ch
            tw = fm.horizontalAdvance(number)
            x = board.left() - 8 - tw
            if x < 4:
                x = board.right() - tw - 6
                painter.setPen(QColor("#FFFFFF"))
            else:
                painter.setPen(qc(p.text_secondary))
            painter.drawText(QPointF(x, cy + fm.ascent() * 0.35), number)
        painter.setPen(qc(p.text_secondary))

        # Pieces (drawn from the edited grid so corrections are instant)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        pixel = max(16, int(round(min(cw, ch) * 0.86 * dpr)))
        for r in range(8):
            for c in range(8):
                label = self._grid[r][c]
                if label in (".", "", None):
                    continue
                pm = piece_pixmap(label, pixel, True)
                pad_x = cw * 0.07
                pad_y = ch * 0.05
                rect = QRectF(board.left() + c * cw + pad_x, board.top() + r * ch + pad_y, cw - 2 * pad_x, ch - 2 * pad_y)
                painter.drawPixmap(rect, pm, QRectF(pm.rect()))

        # Grid overlay
        accent = qc(t.accent)
        for i in range(9):
            x = board.left() + i * cw
            y = board.top() + i * ch
            # dark halo for contrast on any board theme
            painter.setPen(QPen(QColor(0, 0, 0, 110), 2.6))
            painter.drawLine(QPointF(x, board.top()), QPointF(x, board.bottom()))
            painter.drawLine(QPointF(board.left(), y), QPointF(board.right(), y))
            painter.setPen(QPen(QColor(255, 255, 255, 215), 1.15))
            painter.drawLine(QPointF(x, board.top()), QPointF(x, board.bottom()))
            painter.drawLine(QPointF(board.left(), y), QPointF(board.right(), y))
        painter.setPen(QPen(accent, 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(board)

        # Dirty + uncertain markers
        for r, c in self._dirty:
            rect = QRectF(board.left() + c * cw + 3, board.top() + r * ch + 3, cw - 6, ch - 6)
            painter.setPen(QPen(accent, 2.0))
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 28))
            painter.drawRoundedRect(rect, 5, 5)
        for r, c in self._uncertain:
            if (r, c) in self._dirty:
                continue
            center = QPointF(board.left() + (c + 0.84) * cw, board.top() + (r + 0.16) * ch)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qc(p.warning))
            painter.drawEllipse(center, 4.2, 4.2)

        # Hover feedback + brush ghost
        if self._hover is not None and self._brush is not None:
            r, c = self._hover
            rect = QRectF(board.left() + c * cw, board.top() + r * ch, cw, ch)
            painter.setPen(QPen(QColor(255, 255, 255, 200), 1.6))
            painter.setBrush(QColor(255, 255, 255, 28))
            painter.drawRect(rect)
            if self._brush == ".":
                painter.setPen(QPen(QColor(255, 95, 86, 230), max(2.5, cw * 0.06)))
                inset = cw * 0.28
                painter.drawLine(QPointF(rect.left() + inset, rect.top() + inset), QPointF(rect.right() - inset, rect.bottom() - inset))
                painter.drawLine(QPointF(rect.right() - inset, rect.top() + inset), QPointF(rect.left() + inset, rect.bottom() - inset))
            else:
                pm = piece_pixmap(self._brush, pixel, True)
                painter.save()
                painter.setOpacity(0.62)
                pad_x, pad_y = cw * 0.07, ch * 0.05
                painter.drawPixmap(QRectF(rect.left() + pad_x, rect.top() + pad_y, cw - 2 * pad_x, ch - 2 * pad_y), pm, QRectF(pm.rect()))
                painter.restore()
        elif self._hover is not None:
            r, c = self._hover
            rect = QRectF(board.left() + c * cw, board.top() + r * ch, cw, ch)
            painter.setPen(QPen(QColor(255, 255, 255, 150), 1.4))
            painter.setBrush(QColor(255, 255, 255, 16))
            painter.drawRect(rect)

        # Status pill in its reserved header strip (never covers the board image).
        sf = self._status_font()
        painter.setFont(sf)
        sfm = painter.fontMetrics()
        chip = self._status_chip_rect()
        shown = sfm.elidedText(self._status_text, Qt.TextElideMode.ElideRight, int(chip.width() - 28))
        painter.setPen(QPen(qc(p.card_border, 140), 1.0))
        painter.setBrush(qc(p.popup_bg, 236))
        painter.drawRoundedRect(chip, 10, 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(chip.left() + 14, chip.center().y()), 3.4, 3.4)
        painter.setPen(qc(p.text))
        painter.drawText(QRectF(chip.left() + 23, chip.top(), chip.width() - 28, chip.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, shown)
        painter.end()


class CalibrationDialog(GlassDialog):
    """Calibration workflow for the currently captured board region."""

    def __init__(self, parent: QWidget | None, controller: AppController, ctx: CalibrationContext) -> None:
        super().__init__(parent, "Board Calibration", icon_name="target", width=1160)
        self.controller = controller
        self.ctx = ctx
        self._orientation = ctx.orientation if ctx.orientation in ("white", "black") else "white"
        self._auto_start = False
        self._tool_buttons: dict[str, QToolButton] = {}
        self.setFixedSize(1160, 720)
        self._build_ui()

    def _build_ui(self) -> None:
        desc = QLabel(
            "Check the recognised pieces against the live board. Pick a piece (or Empty) and click any wrong square, "
            "or load the starting layout to calibrate all pieces at once."
        )
        desc.setProperty("role", "secondary")
        desc.setWordWrap(True)
        self.body_layout.addWidget(desc)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(14)
        self.canvas = CalibrationCanvas(self.ctx)
        self.canvas.cellClicked.connect(self._on_cell_edited)
        content.addWidget(self.canvas, 1)

        side = make_transparent(QWidget())
        side.setFixedWidth(326)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(10)

        # Orientation ---------------------------------------------------------
        orient_panel = InsetPanel()
        ol = QVBoxLayout(orient_panel)
        ol.setContentsMargins(11, 9, 11, 10)
        ol.setSpacing(6)
        orow = QHBoxLayout()
        otitle = QLabel("Board orientation")
        otitle.setProperty("role", "subheading")
        orow.addWidget(otitle)
        orow.addStretch(1)
        ol.addLayout(orow)
        self.orient_seg = SegmentedControl(
            [("white", "White bottom"), ("black", "Black bottom")], value=self._orientation
        )
        self.orient_seg.setFixedHeight(36)
        self.orient_seg.changed.connect(self._set_orientation)
        ol.addWidget(self.orient_seg, 0, Qt.AlignmentFlag.AlignLeft)
        sl.addWidget(orient_panel)

        # Palette -------------------------------------------------------------
        pal_panel = InsetPanel()
        pl = QVBoxLayout(pal_panel)
        pl.setContentsMargins(10, 9, 10, 10)
        pl.setSpacing(7)
        prow = QHBoxLayout()
        ptitle = QLabel("Piece palette")
        ptitle.setProperty("role", "subheading")
        prow.addWidget(ptitle)
        prow.addStretch(1)
        self.tool_label = QLabel("Inspect")
        self.tool_label.setProperty("role", "tertiary")
        prow.addWidget(self.tool_label)
        pl.addLayout(prow)
        grid = make_transparent(QWidget())
        gl = QGridLayout(grid)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(5)
        tools = [
            ("inspect", "Inspect"), ("wK", "King"), ("wQ", "Queen"), ("wR", "Rook"), ("wB", "Bishop"),
            ("wN", "Knight"), ("wP", "Pawn"), ("empty", "Empty"), ("bK", "King"), ("bQ", "Queen"),
            ("bR", "Rook"), ("bB", "Bishop"), ("bN", "Knight"), ("bP", "Pawn"),
        ]
        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        for idx, (key, caption) in enumerate(tools):
            btn = self._make_tool_button(key, caption)
            self._tool_buttons[key] = btn
            self._tool_group.addButton(btn, idx)
            gl.addWidget(btn, idx // 5, idx % 5)
        gl.setRowStretch(3, 0)
        for col in range(5):
            gl.setColumnStretch(col, 1)
        pl.addWidget(grid)
        self.tools_grid = gl
        self.tool_buttons_widget = grid
        pl.addWidget(hline())
        opt_row = QHBoxLayout()
        opt_row.setContentsMargins(0, 0, 0, 0)
        opt_row.setSpacing(8)
        opt_text = QVBoxLayout()
        opt_text.setSpacing(1)
        l1 = QLabel("Learn templates from this board")
        l1.setProperty("role", "secondary")
        self.template_info = ElidedLabel("", "tertiary")
        opt_text.addWidget(l1)
        opt_text.addWidget(self.template_info)
        opt_row.addLayout(opt_text, 1)
        self.learn_switch = ToggleSwitch(True)
        opt_row.addWidget(self.learn_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        pl.addLayout(opt_row)
        sl.addWidget(pal_panel)

        # Actions ------------------------------------------------------------
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)
        self.auto_btn = QPushButton("Auto-learn from start")
        self.auto_btn.setProperty("variant", "soft")
        self.auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_btn.setIcon(QIcon(icon_pixmap("sparkles", tokens().accent, 15)))
        self.auto_btn.setIconSize(QSize(15, 15))
        self.auto_btn.setToolTip(
            "Use this when the board shows the standard starting position. All 12 pieces are learned from your theme."
        )
        self.auto_btn.clicked.connect(self._auto_learn_start)
        btn_row.addWidget(self.auto_btn, 1)
        self.reset_btn = QPushButton("Reset edits")
        self.reset_btn.setProperty("variant", "secondary")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._reset_edits)
        btn_row.addWidget(self.reset_btn)
        sl.addLayout(btn_row)

        note_wrap = InsetPanel()
        nl = QVBoxLayout(note_wrap)
        nl.setContentsMargins(11, 8, 11, 9)
        nl.setSpacing(3)
        self.hint_label = QLabel(
            "Auto-learn expects the starting position on screen. For mid-game positions use the palette; "
            "only corrected squares are added as templates."
        )
        self.hint_label.setProperty("role", "tertiary")
        self.hint_label.setWordWrap(True)
        nl.addWidget(self.hint_label)
        clear_row = QHBoxLayout()
        clear_row.setContentsMargins(0, 2, 0, 0)
        self.error_label = QLabel("")
        self.error_label.setProperty("role", "danger")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        nl.addWidget(self.error_label)
        self.clear_btn = QPushButton("Clear custom templates")
        self.clear_btn.setProperty("variant", "ghost")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setStyleSheet("text-align: left; padding: 3px 0px; font-size: 12px;")
        self.clear_btn.clicked.connect(self._clear_custom)
        clear_row.addWidget(self.clear_btn)
        clear_row.addStretch(1)
        nl.addLayout(clear_row)
        sl.addWidget(note_wrap)
        sl.addStretch(1)

        content.addWidget(side, 0)
        self.body_layout.addLayout(content, 1)

        self.start_footer()
        self.add_button("Cancel", "ghost", self.reject)
        self.apply_btn = self.add_button("Apply Calibration", "primary", self._apply, default=True, icon_name="check")
        # Needs both the palette labels and ``clear_btn`` to exist.
        self._refresh_template_info()

    def _make_tool_button(self, key: str, caption: str) -> QToolButton:
        btn = QToolButton()
        btn.setProperty("variant", "palette")
        btn.setCheckable(True)
        btn.setAutoExclusive(False)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        btn.setIconSize(QSize(22, 22))
        btn.setFixedSize(52, 52)
        btn.setText(caption)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if key == "inspect":
            btn.setIcon(QIcon(icon_pixmap("eye", tokens().palette.text_secondary, 22)))
            btn.setToolTip("Inspect: hover squares without changing them")
            btn.setChecked(True)
        elif key == "empty":
            btn.setIcon(QIcon(icon_pixmap("trash", tokens().palette.text_secondary, 22)))
            btn.setToolTip("Erase: mark a square as empty")
        else:
            name, tip = PIECE_NAMES[key]
            btn.setIcon(QIcon(piece_pixmap(key, 52, with_shadow=False)))
            btn.setToolTip(tip)
        btn.clicked.connect(lambda _=False, k=key: self._select_tool(k))
        return btn

    def _refresh_template_info(self) -> None:
        summary = self.controller.calibration_summary()
        if summary["has_user"]:
            self.template_info.setText(f"Custom: {summary['samples']} samples · {len(summary['classes'])}/12 pieces")
        else:
            self.template_info.setText("Using bundled templates · no custom samples")
        if getattr(self, "clear_btn", None) is not None:
            self.clear_btn.setVisible(bool(summary["has_user"]))

    # ------------------------------------------------------------------ actions
    def _select_tool(self, key: str) -> None:
        if key == "inspect":
            self.canvas.set_brush(None)
            self.tool_label.setText("Inspect")
            return
        if key == "empty":
            self.canvas.set_brush(".")
            self.tool_label.setText("Erase square")
            return
        self.canvas.set_brush(key)
        self.tool_label.setText(PIECE_NAMES[key][1])

    def _on_cell_edited(self, row: int, col: int) -> None:
        # Editing after auto-learn still counts as a custom correction.
        self.error_label.setVisible(False)

    def _set_orientation(self, value: str) -> None:
        self._orientation = value
        self.canvas.set_orientation(value)
        if self._auto_start:
            self.canvas.set_standard_layout()
            self.canvas.set_status("Starting layout loaded — press Apply to learn")
        else:
            self.canvas.set_status(self.canvas._default_status())

    def _auto_learn_start(self) -> None:
        self._auto_start = True
        self.canvas.set_orientation(self._orientation)
        self.canvas.set_standard_layout()
        self._select_tool("inspect")
        self._tool_buttons["inspect"].setChecked(True)
        self.canvas.set_status("Starting layout loaded — press Apply to learn all 12 pieces")
        self.hint_label.setText(
            "Starting layout is loaded for your current orientation. Press Apply while the board still shows the "
            "initial position — all 12 pieces will be sampled from your board theme."
        )

    def _reset_edits(self) -> None:
        self._auto_start = False
        self.canvas.reset()
        self._select_tool("inspect")
        self._tool_buttons["inspect"].setChecked(True)
        self.hint_label.setText(
            "Auto-learn expects the starting position on screen. For mid-game positions use the palette; "
            "only corrected squares are added as templates."
        )
        self.error_label.setVisible(False)

    def _clear_custom(self) -> None:
        self.controller.reset_calibration()
        self._refresh_template_info()
        self._select_tool("inspect")
        self._tool_buttons["inspect"].setChecked(True)
        self.canvas.set_status(self.canvas._default_status())

    def _apply(self) -> None:
        labels = self.canvas.labels()
        learn = self.learn_switch.isChecked()
        try:
            self.controller.apply_calibration(
                labels,
                self._orientation,
                squares_rgb=self.ctx.squares_rgb,
                learn=learn,
                replace_all=bool(learn and self._auto_start),
                confidence=self.ctx.confidence,
            )
        except ValueError as exc:
            self.error_label.setText(f"Cannot apply: {exc}")
            self.error_label.setVisible(True)
            return
        self.accept()
