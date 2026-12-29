"""Generate the SVG icon set, application icon and built-in piece templates.

Run from the project root:

    python scripts/generate_assets.py

The script is deterministic and only depends on PySide6 and NumPy.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ICONS: dict[str, str] = {
    "settings": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2.2M12 19.8V22M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2 12h2.2M19.8 12H22M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6"/>',
    "moon": '<path d="M20.2 14.2A8.4 8.4 0 0 1 9.8 3.8a8.4 8.4 0 1 0 10.4 10.4Z"/>',
    "close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "minimize": '<path d="M5 12h14"/>',
    "maximize": '<rect x="5" y="5" width="14" height="14" rx="2.2"/>',
    "restore": '<rect x="4.5" y="8" width="11.5" height="11.5" rx="2"/><path d="M8 8V6.5A2 2 0 0 1 10 4.5h7.5a2 2 0 0 1 2 2V14a2 2 0 0 1-2 2H16"/>',
    "play": '<path d="M8 5.5v13l11-6.5Z" fill="currentColor" stroke="none"/>',
    "pause": '<rect x="7" y="5" width="3.4" height="14" rx="1.2" fill="currentColor" stroke="none"/><rect x="13.6" y="5" width="3.4" height="14" rx="1.2" fill="currentColor" stroke="none"/>',
    "stop": '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor" stroke="none"/>',
    "scan": '<path d="M4 8.5V6a2 2 0 0 1 2-2h2.5M15.5 4H18a2 2 0 0 1 2 2v2.5M20 15.5V18a2 2 0 0 1-2 2h-2.5M8.5 20H6a2 2 0 0 1-2-2v-2.5"/><rect x="8" y="8" width="8" height="8" rx="1.6"/>',
    "copy": '<rect x="8.5" y="8.5" width="11" height="11" rx="2.2"/><path d="M15.5 8.5V6.7a2.2 2.2 0 0 0-2.2-2.2H6.7a2.2 2.2 0 0 0-2.2 2.2v6.6a2.2 2.2 0 0 0 2.2 2.2h1.8"/>',
    "upload": '<path d="M12 15V4M7.5 8.5 12 4l4.5 4.5M5 15v2.5A2.5 2.5 0 0 0 7.5 20h9a2.5 2.5 0 0 0 2.5-2.5V15"/>',
    "download": '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 15v2.5A2.5 2.5 0 0 0 7.5 20h9a2.5 2.5 0 0 0 2.5-2.5V15"/>',
    "folder": '<path d="M3.5 7.5A2.5 2.5 0 0 1 6 5h3.2l2 2.2H18a2.5 2.5 0 0 1 2.5 2.5v6.8A2.5 2.5 0 0 1 18 19H6a2.5 2.5 0 0 1-2.5-2.5Z"/>',
    "refresh": '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3M19.5 4.5v4.2h-4.2"/>',
    "flip": '<path d="M7 4v15M7 19l-3-3M7 19l3-3M17 20V5M17 5l-3 3M17 5l3 3"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
    "chevron-right": '<path d="m9 6 6 6-6 6"/>',
    "chevron-left": '<path d="m15 6-6 6 6 6"/>',
    "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "warning": '<path d="M12 4.2 21 19.5H3Z"/><path d="M12 9.5v4.4M12 16.9v.2"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.2M12 7.7v.2"/>',
    "error": '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
    "cpu": '<rect x="7" y="7" width="10" height="10" rx="2"/><rect x="10" y="10" width="4" height="4" rx="1"/><path d="M9.5 3.5V7M14.5 3.5V7M9.5 17v3.5M14.5 17v3.5M3.5 9.5H7M3.5 14.5H7M17 9.5h3.5M17 14.5h3.5"/>',
    "memory": '<rect x="3.5" y="7.5" width="17" height="9" rx="2"/><path d="M7 10.5v3M10.5 10.5v3M14 10.5v3M17.5 10.5v3M6.5 16.5v2.5M10 16.5v2.5M14 16.5v2.5M17.5 16.5v2.5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3.2 2"/>',
    "target": '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1" fill="currentColor" stroke="none"/>',
    "sparkles": '<path d="m12 3 1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8ZM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8Z"/>',
    "zap": '<path d="M13.5 2.8 5.5 13.2h5.4l-.8 8 8-10.4h-5.4Z"/>',
    "shield": '<path d="M12 3.2 19.2 6v5.6c0 4.3-2.9 7.5-7.2 9.2-4.3-1.7-7.2-4.9-7.2-9.2V6Z"/><path d="m9 12 2.2 2.2L15.2 10"/>',
    "eye": '<path d="M2.5 12S6 5.8 12 5.8 21.5 12 21.5 12 18 18.2 12 18.2 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>',
    "edit": '<path d="M4 20h4l11.2-11.2a2.2 2.2 0 0 0 0-3.1l-.9-.9a2.2 2.2 0 0 0-3.1 0L4 16Z"/><path d="m13.8 6.4 3.8 3.8"/>',
    "trash": '<path d="M4.5 7h15M9.5 7V4.8h5V7M6.5 7l.8 12.2h9.4L17.5 7M10 11v4.5M14 11v4.5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "crown": '<path d="M4 18.5 2.8 8l5.3 4L12 5.2 15.9 12l5.3-4L20 18.5Z"/><path d="M5.5 21h13"/>',
    "move": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "eye-off": '<path d="M3 3l18 18M10.6 6.1A10.7 10.7 0 0 1 12 6c6 0 9.5 6 9.5 6a17 17 0 0 1-3 3.9M6.3 7.3A16.3 16.3 0 0 0 2.5 12s3.5 6 9.5 6a9.7 9.7 0 0 0 4-.9"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
    "external": '<path d="M14 4h6v6M20 4l-9 9M18 13.5V18a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4.5"/>',
    "file": '<path d="M6 3.5h8l4 4V20.5H6Z"/><path d="M14 3.5v4h4M9 12h6M9 15.5h6"/>',
    "layers": '<path d="m12 3 9 5-9 5-9-5ZM3.5 12.5 12 17l8.5-4.5M3.5 16.5 12 21l8.5-4.5"/>',
}

LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<defs>
  <linearGradient id="bg" x1="8" y1="4" x2="56" y2="62" gradientUnits="userSpaceOnUse">
    <stop offset="0" stop-color="#6EC8FF"/><stop offset="0.48" stop-color="#4F8DFF"/><stop offset="1" stop-color="#7657F6"/>
  </linearGradient>
  <linearGradient id="sheen" x1="32" y1="3" x2="32" y2="38" gradientUnits="userSpaceOnUse">
    <stop offset="0" stop-color="#fff" stop-opacity="0.48"/><stop offset="1" stop-color="#fff" stop-opacity="0"/>
  </linearGradient>
  <linearGradient id="crown" x1="32" y1="17" x2="32" y2="50" gradientUnits="userSpaceOnUse">
    <stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#EAF2FF"/>
  </linearGradient>
  <filter id="sh" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="1.5" stdDeviation="1.6" flood-color="#1C2A70" flood-opacity="0.35"/></filter>
</defs>
<rect x="3" y="3" width="58" height="58" rx="17" fill="url(#bg)"/>
<rect x="5" y="5" width="54" height="54" rx="15" fill="none" stroke="#fff" stroke-opacity="0.35" stroke-width="1.2"/>
<path d="M5 20C5 11.7 11.7 5 20 5h24c8.3 0 15 6.7 15 15v8c-8 6-20 9-32 9-8.5 0-16-2-22-6Z" fill="url(#sheen)"/>
<g filter="url(#sh)">
<path d="M18.5 43.5 16 27l8.6 6.2L32 19.5l7.4 13.7L48 27l-2.5 16.5Z" fill="url(#crown)"/>
<rect x="18" y="45.3" width="28" height="4.8" rx="2.4" fill="#fff"/>
<circle cx="32" cy="15.8" r="2.8" fill="#fff"/>
<circle cx="15.8" cy="24.2" r="2.1" fill="#fff" fill-opacity="0.95"/>
<circle cx="48.2" cy="24.2" r="2.1" fill="#fff" fill-opacity="0.95"/>
</g>
</svg>"""


def write_icons() -> None:
    icons_dir = ROOT / "resources" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    for name, body in ICONS.items():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" '
            f'stroke-linejoin="round">{body}</svg>'
        )
        (icons_dir / f"{name}.svg").write_text(svg, encoding="utf-8")
    (icons_dir / "logo.svg").write_text(LOGO_SVG, encoding="utf-8")
    # Check-mark image used by QSS checkboxes / item views.
    (icons_dir / "check-black.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#000000" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="m5 12.5 4.5 4.5L19 7.5"/></svg>',
        encoding="utf-8",
    )


def render_svg(svg_path: Path, size: int) -> "object":
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(QByteArray(svg_path.read_bytes()))
    image = QImage(size, size, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def qimage_to_rgb_array(image) -> "object":
    import numpy as np
    from PySide6.QtGui import QImage

    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = image.width(), image.height()
    ptr = image.constBits()
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((h, w, 4)).copy()
    return arr  # RGBA


def generate_builtin_templates() -> None:
    """Render Cburnett piece SVGs on canonical light/dark squares (64x64)."""
    import numpy as np
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter

    pieces_dir = ROOT / "resources" / "pieces"
    out = ROOT / "resources" / "templates" / "builtin_templates.npz"
    out.parent.mkdir(parents=True, exist_ok=True)

    square_colors = {
        "light": (("#F0EADF", "#E7E0D2")),
        "dark": (("#6E8C8C", "#648080")),
    }
    arrays: dict[str, np.ndarray] = {}
    size = 64
    for color in ("w", "b"):
        for kind in "KQRBNP":
            image = render_svg(pieces_dir / f"{color}{kind}.svg", size)
            rgba = qimage_to_rgb_array(image)
            for sq_name, (top_hex, bottom_hex) in square_colors.items():
                canvas = QImage(size, size, QImage.Format.Format_RGBA8888)
                canvas.fill(Qt.GlobalColor.transparent)
                p = QPainter(canvas)
                grad = QLinearGradient(0, 0, 0, size)
                grad.setColorAt(0, QColor(top_hex))
                grad.setColorAt(1, QColor(bottom_hex))
                p.fillRect(0, 0, size, size, grad)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                pad = 4.0
                p.drawImage(QRectF(pad, pad, size - 2 * pad, size - 2 * pad), image)
                p.end()
                rgb = qimage_to_rgb_array(canvas)[:, :, :3].copy()
                arrays[f"{color}{kind}_{sq_name}"] = rgb
    np.savez_compressed(out, **arrays)
    print(f"builtin templates: {len(arrays)} samples -> {out}")


def generate_app_icon() -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QImage, QPainter

    ico_dir = ROOT / "resources" / "icons"
    sizes = [16, 24, 32, 48, 64, 128, 256]
    icon = QIcon()
    # Compose a multi-resolution ICO manually from PNG-encoded images.
    import struct

    pngs: list[tuple[int, bytes]] = []
    for size in sizes:
        image = render_svg(ico_dir / "logo.svg", size).convertToFormat(QImage.Format.Format_RGBA8888)
        from PySide6.QtCore import QBuffer, QIODevice, QByteArray

        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buf, "PNG")
        buf.close()
        pngs.append((size, bytes(ba)))
        if size == 256:
            image.save(str(ico_dir / "logo_256.png"), "PNG")

    # ICO container with embedded PNGs
    header = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    entries = b""
    data = b""
    for size, png in pngs:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
        data += png
    (ico_dir / "app.ico").write_bytes(header + entries + data)
    print(f"app icon -> {ico_dir / 'app.ico'}")


def main() -> None:
    from PySide6.QtGui import QGuiApplication

    # QSvgRenderer/QPainter text-free rendering works offscreen.
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    write_icons()
    generate_builtin_templates()
    generate_app_icon()
    print("assets generated")


if __name__ == "__main__":
    main()
