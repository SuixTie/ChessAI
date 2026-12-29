"""Application paths and resource resolution (source and PyInstaller builds)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "ChessAI"
APP_VERSION = "1.0.0"
APP_ORG = "ChessAI"


def project_root() -> Path:
    """Return the source project root (directory containing main.py)."""
    return Path(__file__).resolve().parent.parent


def resource_root() -> Path:
    """Root folder containing bundled resources (works in frozen builds)."""
    bundled = getattr(sys, "_MEIPASS", None)
    base = Path(bundled) if bundled else project_root()
    candidate = base / "resources"
    if candidate.exists():
        return candidate
    return project_root() / "resources"


def resource_path(*parts: str) -> Path:
    return resource_root().joinpath(*parts)


def icon_path(name: str) -> Path:
    return resource_path("icons", f"{name}.svg")


def piece_svg_path(code: str) -> Path:
    """code is e.g. 'wK' or 'bP'."""
    return resource_path("pieces", f"{code}.svg")


def builtin_templates_path() -> Path:
    return resource_path("templates", "builtin_templates.npz")


def data_dir() -> Path:
    """Writable per-user data directory."""
    override = os.environ.get("CHESSAI_DATA_DIR")
    if override:
        path = Path(override).expanduser()
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        path = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_path() -> Path:
    return data_dir() / "settings.json"


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def engine_dir() -> Path:
    path = data_dir() / "engine"
    path.mkdir(parents=True, exist_ok=True)
    return path


def calibration_dir() -> Path:
    path = data_dir() / "calibration"
    path.mkdir(parents=True, exist_ok=True)
    return path


def debug_dir() -> Path:
    path = data_dir() / "debug"
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))
