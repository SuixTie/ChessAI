from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from app.settings import AppSettings, sanitize_settings
from ui.styles.background import paint_ambient_background
from ui.styles.theme import tokens


def test_opacity_limits():
    for value, expected in [(20,60), (130,100), (91,91), ('invalid',88)]:
        settings = AppSettings()
        settings.appearance.surface_opacity = value
        assert sanitize_settings(settings).appearance.surface_opacity == expected


def test_flat_surface(qapp):
    for opacity in (60, 88, 100):
        img = QImage(120, 100, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        with QPainter(img) as painter:
            paint_ambient_background(painter, QRectF(img.rect()), tokens(), 8, opacity)
        assert img.pixelColor(20, 20) == img.pixelColor(70, 75)
        assert abs(img.pixelColor(45, 45).alphaF() - opacity / 100) < 0.005
