"""Ambient Liquid Glass background painting shared by windows and dialogs."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QRadialGradient

from ui.styles.theme import ThemeTokens, qc


def paint_ambient_background(painter: QPainter, rect: QRectF, t: ThemeTokens, radius: float = 22.0) -> None:
    """Paint a deep gradient with big, soft, blurred-looking colour blobs."""
    p = t.palette
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    if radius > 0.1:
        path.addRoundedRect(rect, radius, radius)
    else:
        path.addRect(rect)
    painter.save()
    painter.setClipPath(path)

    base = QLinearGradient(rect.topLeft(), rect.bottomRight())
    base.setColorAt(0.0, qc(p.bg0))
    base.setColorAt(0.52, qc(p.bg1))
    base.setColorAt(1.0, qc(p.bg2))
    painter.fillRect(rect, base)

    w, h = rect.width(), rect.height()
    blobs = [
        (p.blob1, QPointF(rect.left() + w * 0.14, rect.top() + h * 0.08), max(w, h) * 0.62),
        (p.blob2, QPointF(rect.left() + w * 0.90, rect.top() + h * 0.18), max(w, h) * 0.55),
        (p.blob3, QPointF(rect.left() + w * 0.74, rect.top() + h * 0.96), max(w, h) * 0.60),
    ]
    for (r, g, b, a), center, radius_px in blobs:
        rad = QRadialGradient(center, radius_px)
        rad.setColorAt(0.0, QColor(r, g, b, a))
        rad.setColorAt(0.42, QColor(r, g, b, int(a * 0.45)))
        rad.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rad)
        painter.drawEllipse(center, radius_px, radius_px)

    # Soft top light leak for a glassy, backlit feel.
    top_glow = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + h * 0.35))
    if t.is_dark:
        top_glow.setColorAt(0.0, QColor(255, 255, 255, 20))
        top_glow.setColorAt(1.0, QColor(255, 255, 255, 0))
    else:
        top_glow.setColorAt(0.0, QColor(255, 255, 255, 150))
        top_glow.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(rect, top_glow)
    painter.restore()

    # Subtle outer edge stroke (rounds the corners visually).
    if radius > 0.1:
        border = QColor(255, 255, 255, 46 if t.is_dark else 170)
        painter.setPen(border)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
