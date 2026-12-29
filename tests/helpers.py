"""Test helpers: render synthetic screen regions with real SVG pieces."""
from __future__ import annotations

import io
import os
from pathlib import Path

import chess
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
PIECES = ROOT / "resources" / "pieces"

_piece_cache: dict[tuple[str, int], QImage] = {}


def piece_image(code: str, size: int) -> QImage:
    key = (code, size)
    if key not in _piece_cache:
        renderer = QSvgRenderer(QByteArray((PIECES / f"{code}.svg").read_bytes()))
        img = QImage(size, size, QImage.Format.Format_RGBA8888)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(p, QRectF(0, 0, size, size))
        p.end()
        _piece_cache[key] = img
    return _piece_cache[key]


def render_board_image(
    board: chess.Board,
    orientation: str = "white",
    board_px: int = 640,
    roi_size: tuple[int, int] | None = None,
    board_origin: tuple[int, int] | None = None,
    light: str = "#F0EADF",
    dark: str = "#6E8C8C",
    bg: str = "#1B2230",
    with_frame: bool = True,
    pad_frac: float = 0.045,
) -> np.ndarray:
    """Render a BGR ROI image containing a chess board."""
    if roi_size is None:
        roi_size = (board_px + 80, board_px + 80)
    if board_origin is None:
        board_origin = ((roi_size[0] - board_px) // 2, (roi_size[1] - board_px) // 2)
    img = QImage(roi_size[0], roi_size[1], QImage.Format.Format_RGB888)
    img.fill(QColor(bg))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    ox, oy = board_origin
    if with_frame:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0D1118"))
        p.drawRoundedRect(ox - 10, oy - 10, board_px + 20, board_px + 20, 12, 12)
    cell = board_px / 8.0
    for r in range(8):
        for c in range(8):
            is_light = (r + c) % 2 == 0
            p.fillRect(QRectF(ox + c * cell, oy + r * cell, cell, cell), QColor(light if is_light else dark))
    for r in range(8):
        for c in range(8):
            if orientation == "white":
                sq = chess.square(c, 7 - r)
            else:
                sq = chess.square(7 - c, r)
            piece = board.piece_at(sq)
            if piece is None:
                continue
            code = ("w" if piece.color == chess.WHITE else "b") + piece.symbol().upper()
            pad = cell * pad_frac
            imgp = piece_image(code, int(cell) - 2)
            p.drawImage(QRectF(ox + c * cell + pad, oy + r * cell + pad, cell - 2 * pad, cell - 2 * pad), imgp)
    p.end()
    ptr = img.constBits()
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((roi_size[1], roi_size[0], 3)).copy()
    return np.ascontiguousarray(arr[:, :, ::-1])  # RGB -> BGR


def bgr_to_rgb(arr: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(arr[:, :, ::-1])


def grid_matches_placement(labels, placement_fen: str, orientation: str) -> bool:
    from vision.fen_generator import grid_to_placement

    return grid_to_placement(labels, orientation) == placement_fen
