# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for ChessAI (Windows).

Single-file build (default):
    pyinstaller ChessAI.spec --noconfirm --clean

One-folder build (starts faster, easier to inspect):
    $env:CHESSAI_ONEDIR = "1"; pyinstaller ChessAI.spec --noconfirm --clean

Output:
    single-file:  dist/ChessAI.exe
    one-folder:   dist/ChessAI/ChessAI.exe

Stockfish is NOT bundled into the executable.  ChessAI looks for an existing
engine on the system and can download the official Stockfish release on first
use (stored in %LOCALAPPDATA%\\ChessAI\\engine).
"""
import os
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
ONEDIR = os.environ.get("CHESSAI_ONEDIR", "") not in ("", "0", "false", "False")

ICON = str(ROOT / "resources" / "icons" / "app.ico")
VERSION_FILE = str(ROOT / "packaging" / "version_info.txt")

datas = [
    (str(ROOT / "resources" / "icons"), "resources/icons"),
    (str(ROOT / "resources" / "pieces"), "resources/pieces"),
    (str(ROOT / "resources" / "templates"), "resources/templates"),
]

# Imported lazily by code paths PyInstaller cannot see statically.
hiddenimports = [
    "automation.mouse_controller",
    "automation.move_executor",
    "ui.animations.transitions",
    "ui.widgets.toast",
    "ui.capture_overlay",
    "ui.calibration_dialog",
]

# Qt modules and heavy libraries that ChessAI never imports.  Keeping them out
# shrinks the build from ~450 MB to a practical size.
excludes = [
    "tkinter",
    "pytest",
    "_pytest",
    "pydoc",
    "doctest",
    "unittest",
    "matplotlib",
    "scipy",
    "pandas",
    "IPython",
    "notebook",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtWebSockets",
    "PySide6.QtWebChannel",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "PySide6.QtHttpServer",
    "PySide6.QtSpatialAudio",
    "PySide6.QtGraphs",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtOpenGL",
]
# QtSvg is required (piece rendering + SVG icons); QtNetwork is not used
# directly, but keep it out only if Qt does not pull it in on its own.

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe_kwargs = dict(
    name="ChessAI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
    version=VERSION_FILE,
)

if ONEDIR:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        **exe_kwargs,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="ChessAI",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        runtime_tmpdir=None,
        **exe_kwargs,
    )
