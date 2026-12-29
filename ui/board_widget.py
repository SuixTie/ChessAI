"""Premium custom-painted chess board widget with highlights and best-move arrow."""
from __future__ import annotations

import math

import chess
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Property, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.icons import icon_pixmap, piece_pixmap
from ui.styles.theme import qc, theme_manager, tokens


class BoardWidget(QWidget):
    """Read-only board visualiser. All coordinates are derived from a FEN."""

    PIECE_CODE = {
        "P": "wP", "N": "wN", "B": "wB", "R": "wR", "Q": "wQ", "K": "wK",
        "p": "bP", "n": "bN", "b": "bB", "r": "bR", "q": "bQ", "k": "bK",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._board: chess.Board | None = chess.Board()
        self._orientation = "white"
        self._last_move: chess.Move | None = None
        self._best_move: chess.Move | None = None
        self._show_coords = True
        self._show_arrow = True
        self._board_style = "sage"
        self._placeholder = False
        self._uncertain: set[int] = set()
        self._hover_square: int | None = None
        self._arrow_progress = 1.0
        self._arrow_anim = QPropertyAnimation(self, b"arrowProgress", self)
        self._arrow_anim.setDuration(360)
        self._arrow_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(280, 280)
        self.setMouseTracking(True)
        theme_manager.changed.connect(self.update)

    # ------------------------------------------------------------- appearance
    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(560, 560)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(280, 280)

    def get_arrow_progress(self) -> float:
        return self._arrow_progress

    def set_arrow_progress(self, value: float) -> None:
        self._arrow_progress = float(value)
        self.update()

    arrowProgress = Property(float, get_arrow_progress, set_arrow_progress)

    def set_state(
        self,
        fen: str | None,
        orientation: str = "white",
        last_move_uci: str | None = None,
        best_move_uci: str | None = None,
        show_coords: bool = True,
        show_arrow: bool = True,
        board_style: str = "sage",
        placeholder: bool = False,
        uncertain_squares: list[int] | None = None,
        animate_arrow: bool = True,
    ) -> None:
        try:
            board = chess.Board(fen) if fen else None
        except ValueError:
            board = None
        old_best = self._best_move.uci() if self._best_move else None
        self._board = board
        self._orientation = "black" if orientation == "black" else "white"
        self._last_move = self._parse_move(last_move_uci)
        new_best = self._parse_move(best_move_uci)
        self._best_move = new_best
        self._show_coords = bool(show_coords)
        self._show_arrow = bool(show_arrow)
        self._board_style = board_style if board_style in ("sage", "slate", "walnut") else "sage"
        self._placeholder = bool(placeholder) or board is None
        self._uncertain = set(uncertain_squares or [])
        self._arrow_anim.stop()
        if animate_arrow and new_best is not None and new_best.uci() != old_best:
            self._arrow_anim.setStartValue(0.0)
            self._arrow_anim.setEndValue(1.0)
            self._arrow_anim.start()
        else:
            self._arrow_progress = 1.0
        self.update()

    @staticmethod
    def _parse_move(uci: str | None) -> chess.Move | None:
        if not uci:
            return None
        try:
            return chess.Move.from_uci(uci)
        except ValueError:
            return None

    # ----------------------------------------------------------------- geometry
    def _board_geometry(self) -> tuple[float, float, float]:
        side = max(40.0, float(min(self.width(), self.height())) - 6.0)
        x0 = (self.width() - side) / 2.0
        y0 = (self.height() - side) / 2.0
        return x0, y0, side

    def _visual_pos(self, square: int) -> tuple[int, int]:
        file_idx = chess.square_file(square)
        rank_idx = chess.square_rank(square)
        if self._orientation == "black":
            return 7 - file_idx, rank_idx
        return file_idx, 7 - rank_idx

    def _square_center(self, square: int, x0: float, y0: float, cell: float) -> QPointF:
        col, row = self._visual_pos(square)
        return QPointF(x0 + (col + 0.5) * cell, y0 + (row + 0.5) * cell)

    # -------------------------------------------------------------------- paint
    def paintEvent(self, event) -> None:  # noqa: N802
        t = tokens()
        p = t.palette
        pal = t.board_palette(self._board_style)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        x0, y0, side = self._board_geometry()
        radius = max(14.0, side * 0.034)
        board_rect = QRectF(x0, y0, side, side)

        # Soft outer shadow beneath the board slab.
        for i in range(6, 0, -1):
            shadow = QColor(0, 0, 0, 16 if t.is_dark else 10)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shadow)
            grow = i * 0.9
            painter.drawRoundedRect(board_rect.adjusted(-grow * 0.3, grow * 0.5, grow * 0.3, grow * 1.4), radius + grow * 0.3, radius + grow * 0.3)

        path = QPainterPath()
        path.addRoundedRect(board_rect, radius, radius)
        painter.save()
        painter.setClipPath(path)
        cell = side / 8.0

        # Squares
        light_col = qc(pal["light"])
        light_alt = qc(pal["light_alt"])
        dark_col = qc(pal["dark"])
        dark_alt = qc(pal["dark_alt"])
        for r in range(8):
            for c in range(8):
                rect = QRectF(x0 + c * cell, y0 + r * cell, cell + 0.5, cell + 0.5)
                grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
                if (r + c) % 2 == 0:
                    grad.setColorAt(0.0, light_col)
                    grad.setColorAt(1.0, light_alt)
                else:
                    grad.setColorAt(0.0, dark_col)
                    grad.setColorAt(1.0, dark_alt)
                painter.fillRect(rect, grad)

        # Last-move highlight
        if self._last_move is not None and not self._placeholder:
            hl = QColor(255, 208, 88, 96 if t.is_dark else 104)
            for sq in (self._last_move.from_square, self._last_move.to_square):
                col, row = self._visual_pos(sq)
                rect = QRectF(x0 + col * cell, y0 + row * cell, cell, cell)
                painter.fillRect(rect, hl)
                inner = rect.adjusted(cell * 0.08, cell * 0.08, -cell * 0.08, -cell * 0.08)
                pen = QPen(QColor(255, 226, 140, 140 if t.is_dark else 170), max(1.2, cell * 0.025))
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(inner, cell * 0.1, cell * 0.1)

        # Check highlight
        if self._board is not None and not self._placeholder and self._board.is_check():
            king_sq = self._board.king(self._board.turn)
            if king_sq is not None:
                col, row = self._visual_pos(king_sq)
                center = QPointF(x0 + (col + 0.5) * cell, y0 + (row + 0.5) * cell)
                rad = QRadialGradient(center, cell * 0.72)
                rad.setColorAt(0.0, QColor(255, 86, 72, 190))
                rad.setColorAt(0.55, QColor(255, 70, 60, 92))
                rad.setColorAt(1.0, QColor(255, 70, 60, 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(rad)
                painter.drawEllipse(center, cell * 0.72, cell * 0.72)

        # Hover square subtle ring
        if self._hover_square is not None and not self._placeholder:
            col, row = self._visual_pos(self._hover_square)
            rect = QRectF(x0 + col * cell, y0 + row * cell, cell, cell).adjusted(2, 2, -2, -2)
            painter.setPen(QPen(QColor(255, 255, 255, 70), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, cell * 0.1, cell * 0.1)

        # Coordinates
        if self._show_coords and not self._placeholder:
            font = QFont(t.body_font)
            font.setPixelSize(max(9, int(cell * 0.155)))
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            margin = max(3.0, cell * 0.075)
            for rc in range(8):
                # file letter on bottom row
                file_char = chr(ord("a") + rc) if self._orientation == "white" else chr(ord("h") - rc)
                sq_rect = QRectF(x0 + rc * cell, y0 + 7 * cell, cell, cell)
                is_light = (7 + rc) % 2 == 0
                painter.setPen(qc(pal["coord_on_light"] if is_light else pal["coord_on_dark"], 205))
                tw = fm.horizontalAdvance(file_char)
                painter.drawText(QPointF(sq_rect.right() - margin - tw, sq_rect.bottom() - margin + fm.ascent() * 0.25), file_char)
                # rank number on left column
                rank_char = str(8 - rc) if self._orientation == "white" else str(rc + 1)
                sq_rect = QRectF(x0, y0 + rc * cell, cell, cell)
                is_light = (rc + 0) % 2 == 0
                painter.setPen(qc(pal["coord_on_light"] if is_light else pal["coord_on_dark"], 205))
                painter.drawText(QPointF(sq_rect.left() + margin, sq_rect.top() + margin + fm.ascent()), rank_char)

        # Pieces
        if self._board is not None and not self._placeholder:
            dpr = max(1.0, float(self.devicePixelRatioF()))
            pixel = max(16, int(round(cell * dpr)))
            for sq, piece in self._board.piece_map().items():
                code = self.PIECE_CODE.get(piece.symbol())
                if not code:
                    continue
                col, row = self._visual_pos(sq)
                pm = piece_pixmap(code, pixel, True)
                pad = cell * 0.015
                target = QRectF(x0 + col * cell + pad, y0 + row * cell + pad, cell - 2 * pad, cell - 2 * pad)
                painter.drawPixmap(target, pm, QRectF(pm.rect()))

        # Uncertain squares marker (small amber corner glow)
        if self._uncertain and not self._placeholder:
            for sq in self._uncertain:
                if not (0 <= sq < 64):
                    continue
                col, row = self._visual_pos(sq)
                center = QPointF(x0 + (col + 1) * cell - cell * 0.17, y0 + row * cell + cell * 0.17)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 185, 60, 70))
                painter.drawEllipse(center, cell * 0.15, cell * 0.15)
                painter.setBrush(QColor(255, 190, 70, 235))
                painter.drawEllipse(center, cell * 0.065, cell * 0.065)

        # Best move arrow
        if self._show_arrow and self._best_move is not None and not self._placeholder and self._arrow_progress > 0.01:
            self._draw_arrow(painter, x0, y0, cell, t)

        # Empty / placeholder overlay
        if self._placeholder:
            painter.fillRect(board_rect, qc(t.palette.dim_overlay, 110 if t.is_dark else 140))
            icon_pm = icon_pixmap("scan", "#FFFFFF", 44)
            painter.drawPixmap(int(x0 + side / 2 - 22), int(y0 + side / 2 - 58), icon_pm)
            font = QFont(t.display_font)
            font.setPixelSize(18)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(QRectF(x0, y0 + side / 2 - 2, side, 34), Qt.AlignmentFlag.AlignCenter, "Select the board region")
            font.setPixelSize(12)
            font.setWeight(QFont.Weight.Normal)
            painter.setFont(font)
            painter.setPen(QColor(255, 255, 255, 190))
            painter.drawText(QRectF(x0, y0 + side / 2 + 30, side, 24), Qt.AlignmentFlag.AlignCenter, "Press Scan Board and drag around the chess board")

        painter.restore()

        # Glass edge highlight
        pen = QPen(qc(p.card_highlight, 110 if t.is_dark else 220))
        pen.setWidthF(1.1)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(board_rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        painter.end()

    def _draw_arrow(self, painter: QPainter, x0: float, y0: float, cell: float, t) -> None:
        move = self._best_move
        if move is None:
            return
        start = self._square_center(move.from_square, x0, y0, cell)
        end = self._square_center(move.to_square, x0, y0, cell)
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        length = math.hypot(dx, dy)
        if length < 1e-3:
            return
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        from_col, from_row = self._visual_pos(move.from_square)
        to_col, to_row = self._visual_pos(move.to_square)
        is_knight = (abs(from_col - to_col), abs(from_row - to_row)) in ((1, 2), (2, 1))

        # Shorten the ends so both pieces stay readable.
        start_trim = cell * 0.16
        end_trim = cell * 0.24
        p0 = QPointF(start.x() + ux * start_trim, start.y() + uy * start_trim)
        p2 = QPointF(end.x() - ux * end_trim, end.y() - uy * end_trim)
        if is_knight:
            mid = QPointF((p0.x() + p2.x()) / 2.0, (p0.y() + p2.y()) / 2.0)
            curve = cell * 0.34
            ctrl = QPointF(mid.x() + px * curve, mid.y() + py * curve)
            path = QPainterPath(p0)
            path.quadTo(ctrl, p2)
            # tangent at end for arrowhead orientation
            tx = p2.x() - ctrl.x()
            ty = p2.y() - ctrl.y()
        else:
            path = QPainterPath(p0)
            path.lineTo(p2)
            tx, ty = ux, uy
        tlen = math.hypot(tx, ty) or 1.0
        tx, ty = tx / tlen, ty / tlen
        nx, ny = -ty, tx

        width = max(6.0, cell * 0.155)
        head_len = max(13.0, cell * 0.29)
        head_half = max(9.0, cell * 0.215)
        # Trim path slightly before the arrowhead base.
        base = QPointF(p2.x() - tx * head_len * 0.72, p2.y() - ty * head_len * 0.72)
        if is_knight:
            # Approximate shortened cubic: simply draw full curve then arrow over it.
            draw_path = path
        else:
            draw_path = QPainterPath(p0)
            draw_path.lineTo(base)
        progress = max(0.0, min(1.0, self._arrow_progress))
        accent = qc(t.accent)
        glow = QColor(accent)
        glow.setAlpha(60)
        # Shadow
        shadow_pen = QPen(QColor(0, 0, 0, 55), width + 2.5)
        shadow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        shadow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.save()
        painter.setOpacity(progress)
        painter.translate(1.2, 2.0)
        painter.setPen(shadow_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(draw_path)
        painter.translate(-1.2, -2.0)
        # Main gradient stroke
        grad = QLinearGradient(p0, p2)
        grad.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 168))
        grad.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 226))
        pen = QPen(QBrush(grad), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(draw_path)
        # Start anchor dot
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 190))
        painter.drawEllipse(p0, width * 0.72, width * 0.72)
        painter.setBrush(QColor(255, 255, 255, 50))
        painter.drawEllipse(QPointF(p0.x() - width * 0.2, p0.y() - width * 0.2), width * 0.32, width * 0.32)
        # Arrow head
        tip = QPointF(p2.x(), p2.y())
        left = QPointF(tip.x() - tx * head_len + nx * head_half, tip.y() - ty * head_len + ny * head_half)
        right = QPointF(tip.x() - tx * head_len - nx * head_half, tip.y() - ty * head_len - ny * head_half)
        back = QPointF(tip.x() - tx * head_len * 0.72, tip.y() - ty * head_len * 0.72)
        head = QPainterPath(tip)
        head.lineTo(left)
        head.lineTo(back)
        head.lineTo(right)
        head.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 238))
        painter.drawPath(head)
        # Soft highlight line on arrowhead
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
        painter.drawLine(QPointF(tip.x() * 0.92 + back.x() * 0.08, tip.y() * 0.92 + back.y() * 0.08), QPointF(back.x(), back.y()))
        painter.restore()

    # ------------------------------------------------------------------- events
    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        x0, y0, side = self._board_geometry()
        x, y = event.position().x(), event.position().y()
        square = None
        if x0 <= x < x0 + side and y0 <= y < y0 + side:
            col = int((x - x0) / (side / 8.0))
            row = int((y - y0) / (side / 8.0))
            if 0 <= col < 8 and 0 <= row < 8:
                if self._orientation == "white":
                    square = chess.square(col, 7 - row)
                else:
                    square = chess.square(7 - col, row)
        if square != self._hover_square:
            self._hover_square = square
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_square is not None:
            self._hover_square = None
            self.update()
        super().leaveEvent(event)
