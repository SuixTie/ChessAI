"""Qt worker threads for tasks orchestrated by the application controller."""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QThread, Signal

from engine.stockfish_manager import (
    DownloadCancelled,
    EngineDownloadError,
    download_latest_stockfish,
)

log = logging.getLogger(__name__)


class EngineDownloadWorker(QThread):
    """Downloads and installs Stockfish without blocking the GUI."""

    progress = Signal(object)  # dict(stage, percent, message, received, total)
    finishedDownload = Signal(bool, str, str)  # success, path_or_message, error

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D401
        try:
            path = download_latest_stockfish(
                progress_cb=lambda data: self.progress.emit(data),
                cancel_event=self._cancel,
            )
            self.finishedDownload.emit(True, str(path), "")
        except DownloadCancelled:
            self.finishedDownload.emit(False, "", "Download cancelled")
        except EngineDownloadError as exc:
            log.error("Stockfish download failed: %s", exc)
            self.finishedDownload.emit(False, "", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("Unexpected Stockfish download error")
            self.finishedDownload.emit(False, "", f"Unexpected download error: {exc}")
