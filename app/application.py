"""QApplication bootstrap: settings, theme, controller, main window and tray."""
from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from app.controller import AppController
from app.logging_setup import set_log_level, setup_logging
from app.paths import APP_NAME, APP_ORG, APP_VERSION, resource_path
from app.settings import AppSettings, SettingsManager
from ui.animations.transitions import fade_in
from ui.main_window import MainWindow
from ui.styles.theme import apply_theme

log = logging.getLogger(__name__)


class ChessAIApplication(QApplication):
    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        self.setApplicationName(APP_NAME)
        self.setApplicationDisplayName(f"{APP_NAME} — Vision Chess Assistant")
        self.setOrganizationName(APP_ORG)
        self.setApplicationVersion(APP_VERSION)
        self.setStyle("Fusion")
        try:
            self.setWindowIcon(QIcon(str(resource_path("icons", "app.ico"))))
        except Exception:
            pass
        self.setQuitOnLastWindowClosed(True)

        self.settings_manager = SettingsManager()
        setup_logging(self.settings_manager.settings.advanced.log_level)
        log.info("Starting %s %s", APP_NAME, APP_VERSION)
        self._apply_theme(self.settings_manager.settings)
        self._apply_font()

        self.controller = AppController(self.settings_manager, self)
        self.controller.state.settingsChanged.connect(self._on_settings_changed)
        self.aboutToQuit.connect(self._on_about_to_quit)

        self.window = MainWindow(self.controller)
        self.window.center_on_available_screen()
        self._startup_done = False
        self._shutdown_done = False

    def _apply_font(self) -> None:
        from ui.styles.theme import tokens

        t = tokens()
        font = QFont(t.body_font)
        font.setPointSizeF(9.8)
        self.setFont(font)

    def _apply_theme(self, settings: AppSettings) -> None:
        apply_theme(settings.appearance.theme, settings.appearance.accent)
        self._apply_font()

    def _on_settings_changed(self, settings: AppSettings) -> None:
        try:
            self._apply_theme(settings)
            set_log_level(settings.advanced.log_level)
        except Exception:
            log.exception("Failed to apply theme / logging settings")

    def start(self) -> int:
        s = self.settings_manager.settings
        if s.general.start_minimized and QSystemTrayIcon.isSystemTrayAvailable():
            # Stay in the tray; the window can be restored from the tray icon.
            pass
        else:
            self.window.show()
            if s.general.start_minimized:
                self.window.showMinimized()
            elif s.appearance.animations:
                fade_in(self.window, duration=260)
        if s.general.auto_scan_on_start and s.capture.region_norm:
            QTimer.singleShot(700, self._auto_start_scan)
        return self.exec()

    def _auto_start_scan(self) -> None:
        if self.controller.runtime.shutting_down:
            return
        if not self.controller.settings.capture.region_norm:
            return
        if not self.controller.start_scanning():
            self.controller.state.set_capture_status("inactive", "Select the board region with Scan Board")

    def _on_about_to_quit(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        try:
            if getattr(self.window, "_tray", None) is not None:
                self.window._tray.hide()
        except Exception:
            pass
        try:
            self.controller.shutdown()
        except Exception:
            log.exception("Error during shutdown")


def run(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ChessAI.Desktop.1")
        except Exception:
            pass
    app = ChessAIApplication(list(argv if argv is not None else sys.argv))
    return app.start()


def run_self_test(output_path: str = "") -> int:
    """Start the real application, check the critical subsystems, write a JSON report and exit.

    Used to verify packaged builds (``ChessAI.exe --self-test report.json``) where
    console output is not available.  Returns 0 when every check passed.
    """
    import json
    import platform
    import time
    import traceback
    from pathlib import Path

    from app.paths import builtin_templates_path, is_frozen, piece_svg_path, resource_root

    report: dict = {
        "ok": False,
        "app": APP_NAME,
        "version": APP_VERSION,
        "frozen": is_frozen(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "data_dir": data_dir_str(),
        "checks": {},
        "errors": [],
    }

    def check(name: str, fn) -> None:
        try:
            report["checks"][name] = fn()
        except Exception as exc:  # noqa: BLE001 - report every failure to the caller
            report["checks"][name] = f"FAIL: {exc}"
            report["errors"].append(f"{name}: {exc}")
            log.warning("Self-test check %s failed: %s", name, exc)

    def _imports() -> dict:
        import chess
        import cv2
        import mss
        import numpy
        import psutil
        import PySide6

        return {
            "PySide6": PySide6.__version__,
            "opencv": cv2.__version__,
            "numpy": numpy.__version__,
            "chess": chess.__version__,
            "mss": getattr(mss, "__version__", "ok"),
            "psutil": psutil.__version__,
        }

    def _resources() -> str:
        needed = [resource_path("icons", "app.ico"), resource_path("icons", "logo.svg"), builtin_templates_path()]
        needed += [
            piece_svg_path(code)
            for code in ("wK", "wQ", "wR", "wB", "wN", "wP", "bK", "bQ", "bR", "bB", "bN", "bP")
        ]
        missing = [str(p) for p in needed if not Path(p).exists()]
        if missing:
            raise FileNotFoundError("Missing bundled resources: " + ", ".join(missing))
        return f"{len(needed)} files under {resource_root()}"

    def _templates() -> str:
        from vision.board_calibration import CalibrationStore

        samples = CalibrationStore().builtin_samples()
        if len(samples) != 12:
            raise RuntimeError(f"expected 12 piece classes in builtin_templates.npz, found {len(samples)}")
        return f"12 piece classes, {sum(len(v) for v in samples.values())} template samples"

    check("imports", _imports)
    check("resources", _resources)
    check("templates", _templates)

    app: ChessAIApplication | None = None
    try:
        app = ChessAIApplication(["ChessAI"])

        def _qt_platform() -> str:
            return app.platformName()

        def _screens() -> int:
            return len(app.screens())

        def _engine_lookup() -> str:
            from engine.stockfish_manager import find_engine

            found = find_engine(app.settings_manager.settings.engine.path)
            return str(found) if found else "not found (download it from Settings → Engine)"

        def _window() -> str:
            window = app.window
            window._engine_prompted = True  # never block the self-test on a modal prompt
            window.show()
            deadline = time.monotonic() + 1.8
            while time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            if not window.isVisible():
                raise RuntimeError("main window did not become visible")
            state = app.controller.state
            size = window.size()
            summary = (
                f"{size.width()}x{size.height()}, theme={app.controller.settings.appearance.theme}, "
                f"engine={state.engine_status.state}, board={state.board.recognition_source}:{state.board.placement_fen[:20]}"
            )
            window._force_quit = True
            window.close()
            app.processEvents()
            return summary

        check("qt_platform", _qt_platform)
        check("screens", _screens)
        check("engine_lookup", _engine_lookup)
        check("window", _window)
        report["ok"] = not report["errors"]
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"startup: {exc}")
        report["checks"]["startup_traceback"] = traceback.format_exc()
    finally:
        if app is not None:
            try:
                app.controller.shutdown()
            except Exception:  # pragma: no cover - best effort on exit
                log.exception("Self-test shutdown error")

    text = json.dumps(report, indent=2, ensure_ascii=False)
    if output_path:
        try:
            Path(output_path).write_text(text, encoding="utf-8")
        except OSError as exc:
            log.error("Could not write self-test report to %s: %s", output_path, exc)
            return 2
    else:
        print(text)
    return 0 if report["ok"] else 1


def data_dir_str() -> str:
    from app.paths import data_dir

    return str(data_dir())
