"""Alpha only on the surface. Foreground controls stay fully opaque."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPen
from ui.styles.theme import qc


def paint_ambient_background(painter, rect, t, radius=8, opacity=88):
    base = QColor(t.palette.bg0)
    base.setAlphaF(opacity / 100)
    painter.setBrush(base)
    painter.setPen(QPen(qc(t.palette.divider), 1))
    r = min(8, radius)
    painter.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), r, r)
