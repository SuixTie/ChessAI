"""Background capture + recognition worker thread."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace

import cv2
from PySide6.QtCore import QThread, Signal

from app.paths import debug_dir
from vision.board_analyzer import AnalyzeOptions, BoardAnalyzer, RecognitionFrameResult
from vision.board_calibration import CalibrationStore
from vision.screen_capture import CaptureError, MonitorInfo, ScreenCapture, get_monitor

log = logging.getLogger(__name__)


@dataclass
class CaptureWorkerConfig:
    active: bool = False
    monitor_index: int = 0
    region_norm: list[float] | None = None
    fps: float = 2.0
    orientation_setting: str = "auto"
    detection_sensitivity: float = 0.5
    auto_detect_board: bool = True
    use_templates: bool = True
    fallback_heuristic: bool = True
    stable_frames: int = 2
    min_confidence: float = 0.60
    save_debug_frames: bool = False
    previous_orientation: str = "white"
    previous_orientation_resolved: bool = False


class CaptureWorker(QThread):
    """Continuously captures the selected region and recognises the board.

    The worker never touches widgets.  Results are delivered through Qt signals
    and include absolute physical board coordinates for the mouse executor.
    """

    resultReady = Signal(object)  # RecognitionFrameResult
    captureError = Signal(str)
    workerStopped = Signal()

    def __init__(self, store: CalibrationStore, parent=None) -> None:
        super().__init__(parent)
        self.store = store
        self._lock = threading.RLock()
        self._config = CaptureWorkerConfig()
        self._wake = threading.Event()
        self._stop_event = threading.Event()
        self._monitor: MonitorInfo | None = None
        self._board_rect: tuple[int, int, int, int] | None = None
        self._det_conf = 0.0
        self._det_method = "grid"
        self._last_placement: str | None = None
        self._reference_placement: str | None = None
        self._stable_count = 0
        self._previous_orientation = "white"
        self._previous_orientation_resolved = False
        self._configured = False
        self._orientation_setting = "auto"
        self._use_templates = True
        self._fallback = True
        self._stable_frames = 2
        self._min_confidence = 0.6
        self._monitor_index = 0
        self._region_norm: list[float] | None = None
        self._auto_detect = True
        self._sensitivity = 0.5
        self._reset_detection = True
        self._rescan_requested = True
        self._reset_stability = False
        self._store_version = -1
        self._scan_id = 0
        self._last_debug_save = 0.0
        self._last_status_message = ""

    # ----------------------------------------------------------- thread API
    def configure(self, config: CaptureWorkerConfig) -> None:
        now = time.time()
        with self._lock:
            old = self._config
            self._config = replace(config, region_norm=list(config.region_norm) if config.region_norm else None)
            if config.orientation_setting in ("white", "black"):
                # Explicit orientation always wins and is immediately resolved.
                self._previous_orientation = config.orientation_setting
                self._previous_orientation_resolved = True
            elif not self._configured:
                # First configuration under auto orientation: accept the
                # controller's seed (e.g. an explicit recognition setting).
                seed = config.previous_orientation
                self._previous_orientation = seed if seed in ("white", "black") else "white"
                self._previous_orientation_resolved = bool(config.previous_orientation_resolved)
            self._configured = True
            if (
                old.monitor_index != config.monitor_index
                or old.region_norm != config.region_norm
                or old.auto_detect_board != config.auto_detect_board
                or old.detection_sensitivity != config.detection_sensitivity
            ):
                self._reset_detection = True
                if old.monitor_index != config.monitor_index or old.region_norm != config.region_norm:
                    self._monitor = None
            if (
                old.orientation_setting != config.orientation_setting
                or old.use_templates != config.use_templates
                or old.fallback_heuristic != config.fallback_heuristic
                or old.stable_frames != config.stable_frames
                or old.min_confidence != config.min_confidence
                or old.active != config.active
            ):
                self._reset_stability = True
            if not config.active:
                self._reset_stability = True
        self._wake.set()

    def set_active(self, active: bool) -> None:
        with self._lock:
            self._config = replace(self._config, active=active)
            self._reset_stability = True
        self._wake.set()

    def force_rescan(self) -> None:
        with self._lock:
            self._rescan_requested = True
            self._reset_detection = True
            self._reset_stability = True
        self._wake.set()

    def reset_stability(self) -> None:
        with self._lock:
            self._reset_stability = True
        self._wake.set()

    def seed_orientation(self, orientation: str, resolved: bool = True) -> None:
        """Set the known board orientation (e.g. after calibration/manual fix)."""
        with self._lock:
            if orientation in ("white", "black"):
                self._previous_orientation = orientation
                self._previous_orientation_resolved = bool(resolved)
            self._reference_placement = None
            self._reset_stability = True
        self._wake.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()
        self.requestInterruption()

    # ----------------------------------------------------------- internals
    def _snapshot(self) -> CaptureWorkerConfig:
        with self._lock:
            return replace(self._config)

    def _consume_flags(self) -> tuple[bool, bool, bool]:
        with self._lock:
            reset_det = self._reset_detection
            rescan = self._rescan_requested
            reset_stab = self._reset_stability
            self._reset_detection = False
            self._rescan_requested = False
            self._reset_stability = False
        return reset_det, rescan, reset_stab

    def _reset_buffers(self) -> None:
        self._last_placement = None
        self._stable_count = 0

    def _save_debug_frame(self, frame, label: str) -> None:
        now = time.time()
        if now - self._last_debug_save < 5.0:
            return
        self._last_debug_save = now
        try:
            path = debug_dir() / f"{label}_{time.strftime('%Y%m%d_%H%M%S')}.png"
            cv2.imwrite(str(path), frame)
            log.info("Saved debug frame %s", path)
        except Exception as exc:  # pragma: no cover
            log.debug("Could not save debug frame: %s", exc)

    def _options(self, cfg: CaptureWorkerConfig) -> AnalyzeOptions:
        previous = self._previous_orientation if cfg.orientation_setting == "auto" else cfg.orientation_setting
        return AnalyzeOptions(
            orientation_setting=cfg.orientation_setting,
            previous_orientation=previous,
            previous_orientation_resolved=self._previous_orientation_resolved,
            previous_placement=self._reference_placement or "",
            detection_sensitivity=cfg.detection_sensitivity,
            auto_detect_board=cfg.auto_detect_board,
            use_templates=cfg.use_templates,
            fallback_heuristic=cfg.fallback_heuristic,
            min_confidence=cfg.min_confidence,
        )

    def run(self) -> None:  # noqa: C901 - thread loop
        capture = ScreenCapture()
        analyzer = BoardAnalyzer(self.store)
        log.info("Capture worker started")
        try:
            while not self._stop_event.is_set():
                self._wake.clear()
                cfg = self._snapshot()
                reset_det, rescan, reset_stab = self._consume_flags()

                store_version = self.store.version
                if store_version != self._store_version:
                    self._store_version = store_version
                    reset_stab = True

                if reset_det:
                    self._board_rect = None
                    self._monitor = None
                    self._reference_placement = None
                if rescan:
                    self._board_rect = None
                    self._reference_placement = None
                if reset_stab or cfg.orientation_setting != self._orientation_setting:
                    self._reset_buffers()
                if cfg.orientation_setting != self._orientation_setting:
                    self._reference_placement = None
                self._orientation_setting = cfg.orientation_setting
                if cfg.orientation_setting in ("white", "black"):
                    self._previous_orientation = cfg.orientation_setting
                    self._previous_orientation_resolved = True

                if not cfg.active or not cfg.region_norm:
                    if reset_stab:
                        self._reset_buffers()
                    self._wake.wait(0.25)
                    continue

                started = time.perf_counter()
                frame = None
                try:
                    if self._monitor is None:
                        self._monitor = get_monitor(cfg.monitor_index)
                    frame, roi_rect = capture.grab_region(self._monitor, cfg.region_norm)
                    if self._board_rect is not None:
                        # Validate cached crop still fits (monitor resolution can change).
                        bx, by, bw, bh = self._board_rect
                        if bx + bw > frame.shape[1] or by + bh > frame.shape[0]:
                            self._board_rect = None
                    opts = self._options(cfg)
                    result, detection = analyzer.analyze(
                        frame,
                        opts,
                        cached_rect=self._board_rect,
                        force_detect=self._board_rect is None,
                    )
                    if result is None:
                        # Cached crop invalid: retry once with fresh detection.
                        self._board_rect = None
                        result, detection = analyzer.analyze(frame, opts, cached_rect=None, force_detect=True)
                    if detection is not None:
                        self._board_rect = detection.rect
                        self._det_conf = detection.confidence
                        self._det_method = detection.method
                    if result is None:
                        raise CaptureError("Could not locate the board inside the selected region")

                    bx, by, bw, bh = result.board_rect
                    result.board_rect_abs = (roi_rect[0] + bx, roi_rect[1] + by, bw, bh)
                    result.monitor_rect = self._monitor.physical_rect
                    result.roi_rect = roi_rect
                    result.detection_confidence = self._det_conf
                    result.detection_method = self._det_method
                    self._scan_id += 1
                    result.scan_id = self._scan_id

                    if result.error:
                        self._reset_buffers()
                        result.stable = False
                        self.captureError.emit(result.error)
                        if cfg.save_debug_frames and frame is not None:
                            self._save_debug_frame(frame, "recognition_error")
                    else:
                        if (
                            cfg.orientation_setting == "auto"
                            and result.orientation_resolved
                            and result.orientation in ("white", "black")
                        ):
                            self._previous_orientation = result.orientation
                            self._previous_orientation_resolved = True
                        if result.placement_fen == self._last_placement:
                            self._stable_count += 1
                        else:
                            self._last_placement = result.placement_fen
                            self._stable_count = 1
                        result.stable = self._stable_count >= max(1, cfg.stable_frames)
                        if result.stable and result.orientation_resolved:
                            # Only stable boards become the continuity reference.
                            self._reference_placement = result.placement_fen
                        if not result.stable and result.confidence < 0.25 and cfg.save_debug_frames:
                            self._save_debug_frame(frame, "low_confidence")
                    self.resultReady.emit(result)
                except CaptureError as exc:
                    self._monitor = None
                    msg = str(exc)
                    if msg != self._last_status_message:
                        log.warning("Capture error: %s", msg)
                        self._last_status_message = msg
                    self.captureError.emit(msg)
                    if cfg.save_debug_frames and frame is not None:
                        self._save_debug_frame(frame, "capture_error")
                    self._wake.wait(0.8)
                    continue
                except Exception as exc:  # pragma: no cover - defensive
                    log.exception("Unexpected capture worker error")
                    if frame is not None and cfg.save_debug_frames:
                        self._save_debug_frame(frame, "worker_error")
                    self.captureError.emit(f"Capture error: {exc}")
                    self._wake.wait(0.8)
                    continue

                elapsed = time.perf_counter() - started
                interval = 1.0 / max(0.5, min(10.0, float(cfg.fps)))
                remaining = interval - elapsed
                if remaining > 0.01:
                    self._wake.wait(remaining)
        finally:
            capture.close()
            log.info("Capture worker stopped")
            self.workerStopped.emit()
