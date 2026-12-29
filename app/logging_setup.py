"""Central logging configuration with rotation and uncaught-exception capture."""
from __future__ import annotations

import logging
import logging.handlers
import sys
import traceback

from app.paths import APP_NAME, logs_dir

_CONFIGURED = False


def setup_logging(level: str = "INFO") -> logging.Logger:
    global _CONFIGURED
    numeric = getattr(logging, str(level).upper(), logging.INFO)
    root = logging.getLogger()
    if not _CONFIGURED:
        root.setLevel(numeric)
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-7s | %(name)-24s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        try:
            file_handler = logging.handlers.RotatingFileHandler(
                logs_dir() / "chessai.log", maxBytes=2_500_000, backupCount=4, encoding="utf-8"
            )
            file_handler.setFormatter(fmt)
            root.addHandler(file_handler)
        except OSError:
            pass
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        root.addHandler(stream)
        logging.getLogger("PIL").setLevel(logging.WARNING)
        logging.getLogger("chess.engine").setLevel(logging.WARNING)
        _CONFIGURED = True
    else:
        root.setLevel(numeric)

    def _excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logging.getLogger("uncaught").critical(
            "Unhandled exception:\n%s", "".join(traceback.format_exception(exc_type, exc, tb))
        )
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _excepthook
    return logging.getLogger(APP_NAME)


def set_log_level(level: str) -> None:
    logging.getLogger().setLevel(getattr(logging, str(level).upper(), logging.INFO))
