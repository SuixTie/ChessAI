"""Pytest configuration: isolated per-test data directory, offscreen Qt."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "CHESSAI_DATA_DIR", os.path.join(tempfile.gettempdir(), "chessai_pytest_data")
)


@pytest.fixture()
def isolated_data_dir(tmp_path, monkeypatch):
    """Point the per-user data dir at a fresh temporary folder."""
    monkeypatch.setenv("CHESSAI_DATA_DIR", str(tmp_path / "chessai_data"))
    return tmp_path / "chessai_data"


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app
