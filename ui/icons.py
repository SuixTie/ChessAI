"""Cached SVG icon and chess-piece rendering helpers."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from app.paths import icon_path, piece_svg_path, resource_path
from ui.styles.theme import tokens

_icon_cache: dict[tuple[str, str, int, float], QPixmap] = {}
_piece_cache: dict[tuple[str, int, bool], QPixmap] = {}
_logo_cache: dict[tuple[int, float], QPixmap] = {}


def _render_svg_bytes(data: bytes, pixel_size: int, dpr: float = 2.0) -> QPixmap:
    target = max(4, int(round(pixel_size * dpr)))
    pm = QPixmap(target, target)
    pm.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(data))
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, target, target))
    painter.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon_pixmap(name: str, color: str, size: int = 18, dpr: float = 2.0) -> QPixmap:
    key = (name, color, int(size), float(dpr))
    cached = _icon_cache.get(key)
    if cached is not None:
        return cached
    path = icon_path(name)
    try:
        raw = path.read_text(encoding="utf-8").replace("currentColor", color)
        data = raw.encode("utf-8")
    except OSError:
        data = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="2"><circle cx="12" cy="12" r="8"/></svg>'
        ).encode("utf-8")
    pm = _render_svg_bytes(data, int(size), dpr)
    if len(_icon_cache) > 512:
        _icon_cache.clear()
    _icon_cache[key] = pm
    return pm


def icon(name: str, color: str | None = None, size: int = 18) -> QIcon:
    return QIcon(icon_pixmap(name, color or tokens().palette.text, size))


def logo_pixmap(size: int = 36, dpr: float = 2.0) -> QPixmap:
    key = (int(size), float(dpr))
    if key not in _logo_cache:
        try:
            data = resource_path("icons", "logo.svg").read_bytes()
        except OSError:
            data = b""
        _logo_cache[key] = _render_svg_bytes(data, size, dpr)
    return _logo_cache[key]


def piece_pixmap(code: str, pixel_size: int, with_shadow: bool = True) -> QPixmap:
    """Render a chess piece (e.g. 'wN') at a *pixel* size with a soft shadow."""
    pixel_size = max(8, int(pixel_size))
    key = (code, pixel_size, with_shadow)
    cached = _piece_cache.get(key)
    if cached is not None:
        return cached
    path = piece_svg_path(code)
    try:
        renderer = QSvgRenderer(QByteArray(path.read_bytes()))
    except Exception:
        renderer = QSvgRenderer()
    if not renderer.isValid():
        pm = QPixmap(pixel_size, pixel_size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F5F7FC"))
        p.drawEllipse(QRectF(pixel_size * 0.2, pixel_size * 0.2, pixel_size * 0.6, pixel_size * 0.6))
        p.end()
        _piece_cache[key] = pm
        return pm

    pad = max(2, int(pixel_size * 0.06))
    draw_size = pixel_size - 2 * pad
    base = QPixmap(pixel_size, pixel_size)
    base.fill(Qt.GlobalColor.transparent)
    p = QPainter(base)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    if with_shadow:
        # Build a soft, offset silhouette of the piece for depth.
        shadow = QPixmap(pixel_size, pixel_size)
        shadow.fill(Qt.GlobalColor.transparent)
        sp = QPainter(shadow)
        sp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(sp, QRectF(pad, pad, draw_size, draw_size))
        sp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        sp.fillRect(shadow.rect(), QColor(0, 0, 0, 70))
        sp.end()
        offset_x = max(1.0, pixel_size * 0.018)
        offset_y = max(1.5, pixel_size * 0.035)
        p.setOpacity(0.42)
        for dx, dy, scale_alpha in ((0.0, 0.0, 0.45), (offset_x * 0.5, offset_y * 0.5, 0.75), (offset_x, offset_y, 1.0)):
            p.setOpacity(0.38 * scale_alpha)
            p.drawPixmap(int(round(dx)), int(round(dy)), shadow)
        p.setOpacity(1.0)

    renderer.render(p, QRectF(pad, pad, draw_size, draw_size))
    p.end()
    if len(_piece_cache) > 160:
        _piece_cache.clear()
    _piece_cache[key] = base
    return base


def clear_icon_caches() -> None:
    _icon_cache.clear()
    _piece_cache.clear()
    _logo_cache.clear()
