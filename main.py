"""ChessAI — desktop chess board recognition, Stockfish analysis and allowed automation.

Run with:  python main.py
"""
from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

# Make local packages importable when launched by double-click / PyInstaller.
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    # High-DPI: pass-through rounding keeps fractional Windows scaling (125%,
    # 150%, 175%) crisp; coordinates are converted via normalised monitor
    # fractions and physical pixels internally.
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    except Exception:
        pass
    argv = sys.argv[1:]
    if "--self-test" in argv:
        # Diagnostic mode used to verify packaged builds:
        #   ChessAI.exe --self-test report.json
        index = argv.index("--self-test")
        target = argv[index + 1] if index + 1 < len(argv) and not argv[index + 1].startswith("-") else ""
        from app.application import run_self_test

        return run_self_test(target)

    from app.application import run

    return run(sys.argv)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
