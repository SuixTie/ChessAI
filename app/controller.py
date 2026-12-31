"""Application controller: orchestrates capture, Stockfish, chess state and automation."""
from __future__ import annotations

import logging
import random
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

import chess
import psutil
from PySide6.QtCore import QObject, QTimer, Slot

from app.paths import engine_dir
from app.settings import (
    DIFFICULTY_PRESETS,
    AppSettings,
    EngineSettings,
    MoveBehaviorSettings,
    sanitize_settings,
)
from app.workers import EngineDownloadWorker
from automation.move_executor import AutomationWorker, ExecutionPlan, ExecutionResult
from automation.safety_controller import SafetyController
from core.chess_manager import ChessManager
from core.game_state import (
    AnalysisSnapshot,
    BoardSnapshot,
    EngineStatus,
    MoveRecord,
    PlannedMove,
    StateManager,
)
from core.move_validator import build_board_from_placement, validate_placement
from engine.analysis import AnalysisRequest, AnalysisService
from engine.engine_settings import build_uci_options, describe_difficulty
from engine.stockfish_manager import find_engine
from vision.board_analyzer import (
    AnalyzeOptions,
    BoardAnalyzer,
    CalibrationContext,
    RecognitionFrameResult,
)
from vision.board_calibration import MAX_USER_SAMPLES_PER_CLASS, CalibrationStore
from vision.capture_worker import CaptureWorker, CaptureWorkerConfig
from vision.fen_generator import detect_bottom, grid_to_placement
from vision.piece_recognition import RecognitionUnavailable
from vision.screen_capture import CaptureError, ScreenCapture, get_monitor

log = logging.getLogger(__name__)

INVALID_GRACE_SECONDS = 2.2
SOURCE_LABELS = {
    "user": "calibrated templates",
    "builtin": "bundled templates",
    "heuristic": "heuristic mode",
    "manual": "manual position",
    "none": "no templates",
}


@dataclass
class AwaitingVerification:
    plan_id: str
    expected_placement: str
    san: str
    fen_before: str
    move_uci: str


@dataclass
class Runtime:
    running: bool = False
    scan_once: bool = False
    previous_orientation: str = "white"
    orientation_known: bool = False
    live_result: RecognitionFrameResult | None = None
    last_processed_result: RecognitionFrameResult | None = None
    planned_move: PlannedMove | None = None
    auto_scheduled: bool = False
    auto_token: int = 0
    auto_skipped_fen: str | None = None
    last_attempt_fen: str | None = None
    verification: AwaitingVerification | None = None
    verify_token: int = 0
    execution_plan_id: str | None = None
    automation_worker: AutomationWorker | None = None
    request_id: int = 0
    current_request_id: int = 0
    last_requested_signature: tuple | None = None
    last_completed_signature: tuple | None = None
    engine_ready: bool = False
    engine_name: str = "Stockfish"
    engine_version: str = ""
    engine_path: str = ""
    engine_configured_path: str | None = None
    confirmed_placement: str | None = None
    invalid_since: float | None = None
    invalid_reported: bool = False
    download_worker: EngineDownloadWorker | None = None
    download_previous_status: EngineStatus | None = None
    shutting_down: bool = False
    last_capture_error: str = ""


class AppController(QObject):
    """Single coordinating object used by the UI layer.

    All public methods are intended to be called from the GUI thread.  Worker
    threads communicate through Qt signals, which are queued to this object.
    """

    def __init__(self, settings_manager, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.state = StateManager(self)
        self.chess = ChessManager()
        self.store = CalibrationStore()
        self.safety = SafetyController()
        self.runtime = Runtime()
        self.live_overlap = None
        self.failed_frame = None
        self._rng = random.Random()

        self.runtime.previous_orientation = self._initial_orientation()
        self.runtime.orientation_known = self.settings.recognition.orientation in ("white", "black")
        self.state.set_mode(self.settings.move_behavior.mode)

        # Engine analysis service ------------------------------------------------
        self.analysis_service = AnalysisService(self)
        self.analysis_service.engineStateChanged.connect(self._on_engine_state)
        self.analysis_service.analysisUpdate.connect(self._on_analysis_update)
        self.analysis_service.analysisComplete.connect(self._on_analysis_complete)
        self.analysis_service.analysisError.connect(self._on_analysis_error)

        # Capture worker ---------------------------------------------------------
        self.capture_worker = CaptureWorker(self.store, self)
        self.capture_worker.resultReady.connect(self._on_recognition_result)
        self.capture_worker.captureError.connect(self._on_capture_error)

        # Resource polling -------------------------------------------------------
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass
        self._resource_timer = QTimer(self)
        self._resource_timer.setInterval(int(self.settings.advanced.resource_poll_interval * 1000))
        self._resource_timer.timeout.connect(self._poll_resources)

        # Initial state ----------------------------------------------------------
        self._set_initial_board_snapshot()
        self._configure_engine_service(initial=True)
        self.capture_worker.start()
        self.analysis_service.start()
        self._push_capture_config()
        self._resource_timer.start()
        self.state.set_capture_status("inactive", self._initial_capture_message())

    # ------------------------------------------------------------------ helpers
    @property
    def settings(self) -> AppSettings:
        return self.settings_manager.settings

    def _initial_orientation(self) -> str:
        setting = self.settings.recognition.orientation
        if setting in ("white", "black"):
            return setting
        return "white"

    def _initial_capture_message(self) -> str:
        if not self.settings.capture.region_norm:
            return "Select the board region with Scan Board"
        return "Board region ready — press Start or Scan Board"

    def _set_initial_board_snapshot(self) -> None:
        cm = self.chess
        self.runtime.confirmed_placement = cm.placement_fen
        snapshot = BoardSnapshot(
            fen=cm.fen,
            placement_fen=cm.placement_fen,
            turn=cm.turn_name,
            orientation=self._initial_orientation(),
            status="idle",
            message="Starting position — select the board region to begin",
            confidence=1.0,
            recognition_source="manual",
            last_move_uci=None,
            last_move_san=None,
            accepted=True,
            confirmed_by_user=True,
            capture_time=time.time(),
            board_rect_abs=None,
            monitor_rect=None,
        )
        self.state.set_board(snapshot)
        self.state.set_history([])

    def _source_label(self, source: str) -> str:
        return SOURCE_LABELS.get(source, source)

    # -------------------------------------------------------------- engine setup
    def _resolve_engine_path(self) -> str:
        configured = (self.settings.engine.path or "").strip()
        if configured:
            return configured
        found = find_engine("")
        return str(found) if found else ""

    def _configure_engine_service(self, initial: bool = False) -> None:
        path = self._resolve_engine_path()
        path_changed = path != self.runtime.engine_configured_path
        options = build_uci_options(self.settings.engine)
        auto_restart = self.settings.advanced.auto_restart_engine
        if initial or path_changed:
            self.runtime.engine_configured_path = path
            self.runtime.engine_ready = False
            self.runtime.last_requested_signature = None
            self.runtime.last_completed_signature = None
            self.state.set_engine_status(EngineStatus("starting", "Starting Stockfish…", path=path))
            if not initial:
                self.state.set_analysis(None, active=False)
        self.analysis_service.configure(path, options, new_game=True, auto_restart=auto_restart)

    @Slot(object)
    def _on_engine_state(self, data: dict) -> None:
        if self.runtime.shutting_down:
            return
        name = data.get("name") or self.runtime.engine_name or "Stockfish"
        state_name = str(data.get("state") or "starting")
        message = str(data.get("message") or "")
        path = str(data.get("path") or self.runtime.engine_path or "")
        version = str(data.get("version") or self.runtime.engine_version or "")
        if name:
            self.runtime.engine_name = name
        if version:
            self.runtime.engine_version = version
        self.runtime.engine_path = path

        if state_name == "ready":
            self.runtime.engine_ready = True
            self.state.set_engine_status(EngineStatus("ready", message, name, path, version))
            self._maybe_request_analysis("engine_ready")
        elif state_name == "starting":
            self.runtime.engine_ready = False
            self.state.set_engine_status(EngineStatus("starting", message, name, path, version))
        elif state_name == "missing":
            self.runtime.engine_ready = False
            self.state.set_engine_status(EngineStatus("missing", "Stockfish is not installed", "", "", ""))
            self._clear_analysis_for_engine_loss()
        elif state_name == "error":
            was_ready = self.runtime.engine_ready
            self.runtime.engine_ready = False
            self.state.set_engine_status(EngineStatus("error", message, name, path, version))
            self._clear_analysis_for_engine_loss()
            if was_ready:
                self._abort_automation("Engine error", set_state=False)
                self.state.emit_toast(message or "Stockfish error", "warning")
        else:
            self.state.set_engine_status(EngineStatus(state_name, message, name, path, version))

    def _clear_analysis_for_engine_loss(self) -> None:
        self.runtime.last_requested_signature = None
        self.runtime.last_completed_signature = None
        if self.state.analysis is not None or self.state.analysis_active:
            self.state.set_analysis(None, active=False)
        if not self._in_flight():
            self._clear_planned_only()
            if self.state.automation.state not in ("error", "stopped"):
                self.state.set_automation("idle", "Waiting for Stockfish")

    def restart_engine(self) -> None:
        path = self._resolve_engine_path()
        options = build_uci_options(self.settings.engine)
        self.runtime.engine_configured_path = path
        self.runtime.engine_ready = False
        self.runtime.last_requested_signature = None
        self.runtime.last_completed_signature = None
        self._abort_automation("Engine restart", set_state=False)
        self.state.set_analysis(None, active=False)
        self.state.set_engine_status(EngineStatus("starting", "Restarting Stockfish…", path=path))
        self.analysis_service.configure(
            path, options, new_game=True, auto_restart=self.settings.advanced.auto_restart_engine
        )
        self.analysis_service.restart_engine()

    # ------------------------------------------------------------- settings apply
    def apply_settings(self, new_settings: AppSettings) -> None:
        old = self.settings.copy()
        sanitize_settings(new_settings)
        self.settings_manager.update(new_settings)
        new = self.settings

        mode_changed = old.move_behavior.mode != new.move_behavior.mode
        engine_changed = old.engine != new.engine or old.advanced.auto_restart_engine != new.advanced.auto_restart_engine
        move_changed = old.move_behavior != new.move_behavior
        capture_changed = old.capture != new.capture
        recognition_changed = old.recognition != new.recognition
        appearance_changed = old.appearance != new.appearance
        advanced_changed = old.advanced != new.advanced
        region_changed = (
            old.capture.monitor != new.capture.monitor or old.capture.region_norm != new.capture.region_norm
        )
        geometry_changed = (
            old.capture.auto_detect_board != new.capture.auto_detect_board
            or old.recognition.detection_sensitivity != new.recognition.detection_sensitivity
            or region_changed
        )
        analysis_relevant = (
            engine_changed
            or old.move_behavior.variability != new.move_behavior.variability
        )

        # Abort automation that was planned or running under old rules.
        if mode_changed or engine_changed or move_changed or geometry_changed or recognition_changed:
            self.runtime.auto_skipped_fen = None
            self._abort_automation("Settings changed", set_state=not mode_changed)

        if mode_changed:
            self.state.set_mode(new.move_behavior.mode)
            self.state.set_automation("idle", "Mode changed")
            log.info("Mode changed to %s", new.move_behavior.mode)
        elif move_changed and not self._in_flight():
            self.state.set_automation("idle", "Settings updated")

        if recognition_changed and not self._auto_bottom() and new.recognition.orientation in ("white", "black"):
            self.runtime.previous_orientation = new.recognition.orientation
            self.runtime.orientation_known = True
        side_changed = old.move_behavior.auto_side != new.move_behavior.auto_side
        if side_changed or mode_changed or geometry_changed or recognition_changed:
            self.runtime.live_result = None
        if capture_changed or recognition_changed or side_changed or mode_changed:
            self.failed_frame = None
            self.runtime.last_processed_result = None
            self.runtime.invalid_since = None
            self.runtime.invalid_reported = False
            if new.capture.region_norm is None and (self.runtime.running or self.runtime.scan_once):
                self.pause_scanning("Board region cleared")
            self._push_capture_config()

        if engine_changed:
            previous_path = self.runtime.engine_configured_path
            new_path = self._resolve_engine_path()
            path_changed = new_path != previous_path
            if path_changed:
                self._configure_engine_service(initial=False)
            else:
                self.analysis_service.configure(
                    new_path, build_uci_options(new.engine), new_game=True,
                    auto_restart=new.advanced.auto_restart_engine,
                )
                self.runtime.last_requested_signature = None
                self.runtime.last_completed_signature = None
                if self.runtime.engine_ready:
                    self._maybe_request_analysis("engine_settings", force=True)
        elif analysis_relevant and self.runtime.engine_ready:
            self._maybe_request_analysis("settings", force=True)

        if advanced_changed:
            self._resource_timer.setInterval(int(new.advanced.resource_poll_interval * 1000))

        # Refresh automation availability if conditions were relaxed.
        if not self._in_flight() and not analysis_relevant and not mode_changed and not move_changed:
            self._resume_after_automation()

        self.state.settingsChanged.emit(new)

    def set_mode(self, mode: str) -> None:
        if mode not in ("analysis", "assist", "automatic"):
            return
        if mode == self.settings.move_behavior.mode:
            return
        new = self.settings.copy()
        new.move_behavior.mode = mode
        self.apply_settings(new)

    def toggle_theme(self) -> None:
        new = self.settings.copy()
        new.appearance.theme = "light" if new.appearance.theme == "dark" else "dark"
        self.apply_settings(new)

    # ------------------------------------------------------------ capture config
    def _auto_bottom(self) -> bool:
        mb = self.settings.move_behavior
        return mb.mode == "automatic" and mb.auto_side == "auto"

    def _build_capture_config(self) -> CaptureWorkerConfig:
        s = self.settings
        active = bool(
            (self.runtime.scan_once or (self.runtime.running and s.capture.auto_update))
            and s.capture.region_norm
            and not self.runtime.shutting_down
        )
        return CaptureWorkerConfig(
            active=active,
            monitor_index=s.capture.monitor,
            region_norm=s.capture.region_norm,
            fps=s.capture.fps,
            orientation_setting="auto" if self._auto_bottom() else s.recognition.orientation,
            detection_sensitivity=s.recognition.detection_sensitivity,
            auto_detect_board=s.capture.auto_detect_board,
            use_templates=s.recognition.use_templates,
            fallback_heuristic=s.recognition.fallback_heuristic,
            stable_frames=s.recognition.stable_frames,
            min_confidence=s.recognition.min_confidence,
            save_debug_frames=s.advanced.save_debug_frames,
            previous_orientation=self.runtime.previous_orientation,
            previous_orientation_resolved=self.runtime.orientation_known,
        )

    def _push_capture_config(self) -> None:
        self.capture_worker.configure(self._build_capture_config())

    def _capture_active(self) -> bool:
        return bool(self.runtime.running or self.runtime.scan_once)

    # ---------------------------------------------------------------- region ops
    def set_region(self, monitor_index: int, region_norm: list[float]) -> None:
        new = self.settings.copy()
        new.capture.monitor = max(0, int(monitor_index))
        new.capture.region_norm = [float(v) for v in region_norm]
        self.apply_settings(new)
        self.runtime.invalid_since = None
        self.runtime.invalid_reported = False
        self.state.set_capture_status("inactive", "Board region saved — press Scan Board or Start")
        self.state.regionSelectionFinished.emit(True)
        self.state.emit_toast("Board region saved", "success")

    def clear_region(self) -> None:
        new = self.settings.copy()
        new.capture.region_norm = None
        self.apply_settings(new)
        self.state.set_capture_status("inactive", "Select the board region with Scan Board")
        self.state.regionSelectionFinished.emit(False)

    # ------------------------------------------------------------ scan / running
    def manual_snapshot(self) -> None:
        """Called with all application windows hidden. Never arm live tracking."""
        self.failed_frame = None
        ctx = self.capture_for_calibration()
        res = ctx.as_snapshot()
        self.runtime.last_processed_result = None
        self.runtime.invalid_since = None
        self.runtime.invalid_reported = False
        self.runtime.scan_once = True
        try:
            self._process_valid_recognition(res)
            if self.state.board.status == "invalid":
                self.failed_frame = ctx
        finally:
            self.runtime.scan_once = False

    def scan_board(self) -> str:
        """One-shot snapshot, or force re-scan while live.

        Returns ``'no_region'`` when the UI must open the region selector,
        otherwise ``'started'``.
        """
        if not self.settings.capture.region_norm:
            return "no_region"
        if self.runtime.running:
            self.capture_worker.force_rescan()
            self.state.set_capture_status("scanning", "Re-scanning the board…")
            return "started"
        self.runtime.scan_once = True
        self.runtime.last_processed_result = None
        self.runtime.invalid_since = None
        self.runtime.invalid_reported = False
        self.state.set_capture_status("scanning", "Capturing a snapshot of the board…")
        self._push_capture_config()
        self.capture_worker.force_rescan()
        return "started"

    def start_scanning(self) -> bool:
        if not self.settings.capture.region_norm:
            return False
        if self.runtime.running:
            return True
        if not self.settings.capture.auto_update:
            # Auto-update disabled: Start behaves as a single manual snapshot and
            # automatic mouse play stays unavailable (no live verification).
            self.scan_board()
            self.state.emit_toast("Auto-update is off — captured a single snapshot", "info")
            return True
        self.failed_frame = None
        self.runtime.live_result = None
        self.runtime.running = True
        self.runtime.scan_once = False
        self.runtime.last_processed_result = None
        self.runtime.last_attempt_fen = None
        self.runtime.invalid_since = None
        self.runtime.invalid_reported = False
        self.runtime.auto_skipped_fen = None
        self.state.set_running(True)
        self.state.set_capture_status("scanning", "Scanning selected region…")
        if self.state.automation.state in ("stopped", "error", "idle"):
            self.state.set_automation("idle", "Watching the board")
        self._push_capture_config()
        log.info("Live scanning started")
        return True

    def toggle_scanning(self) -> None:
        if self.runtime.running:
            self.pause_scanning("Paused")
        else:
            self.start_scanning()

    def pause_scanning(
        self,
        reason: str = "Paused",
        capture_state: str = "paused",
        automation_state: str = "idle",
    ) -> None:
        was_active = self.runtime.running or self.runtime.scan_once
        self.runtime.running = False
        self.runtime.scan_once = False
        self.runtime.auto_token += 1
        self.runtime.auto_scheduled = False
        self.runtime.planned_move = None
        self.runtime.last_attempt_fen = None
        self.runtime.invalid_since = None
        self.runtime.invalid_reported = False
        self.runtime.verify_token += 1
        self.runtime.verification = None
        self.runtime.execution_plan_id = None
        if self.runtime.automation_worker is not None:
            self.safety.request_stop(reason)
        else:
            self.safety.disarm()
        self.capture_worker.set_active(False)
        # Cancel an unfinished analysis, but keep a completed result on screen.
        if self.runtime.last_completed_signature != self.runtime.last_requested_signature:
            self.analysis_service.cancel_analysis()
            self.runtime.last_requested_signature = None
            self.runtime.last_completed_signature = None
            self.state.set_analysis(None, active=False)
        self.state.set_running(False)
        if was_active or capture_state == "error":
            self.state.set_capture_status(capture_state, reason)
        if automation_state == "stopped":
            self.state.set_automation("stopped", reason)
        elif self.state.automation.state not in ("error",) or automation_state == "idle":
            self.state.set_automation(automation_state, reason)
        if was_active:
            log.info("Scanning paused: %s", reason)

    def emergency_stop(self) -> None:
        """STOP button / F8: halt automation immediately and pause scanning."""
        log.warning("Emergency stop requested")
        self.runtime.auto_token += 1
        self.runtime.auto_scheduled = False
        self.runtime.planned_move = None
        self.runtime.verify_token += 1
        self.runtime.verification = None
        self.runtime.execution_plan_id = None
        self.safety.request_stop("Stopped by user (STOP)")
        self.pause_scanning(
            "Stopped by user — automation halted", capture_state="paused", automation_state="stopped"
        )
        self.state.set_automation("stopped", "Stopped by user — automation halted")
        self.state.emit_toast("Emergency stop — automation halted", "warning")

    # -------------------------------------------------------------- capture errors
    @Slot(str)
    def _on_capture_error(self, message: str) -> None:
        if self.runtime.shutting_down:
            return
        msg = message.strip() or "Capture error"
        if msg == self.runtime.last_capture_error and self.state.capture_status.state == "error":
            return
        self.runtime.last_capture_error = msg
        log.warning("Capture worker reported: %s", msg)
        self.state.set_capture_status("error", msg)
        if self.runtime.running and self.settings.move_behavior.auto_stop_on_error:
            self._abort_automation("Capture error", set_state=False)
            self.pause_scanning(f"Capture error: {msg}", capture_state="error", automation_state="error")
            self.state.set_automation("error", msg)
            self.state.emit_toast(msg, "warning")
        elif self.runtime.scan_once:
            self.runtime.scan_once = False
            self.capture_worker.set_active(False)
        self.state.set_automation("error", msg)

    # ------------------------------------------------------------- recognition
    @Slot(object)
    def _on_recognition_result(self, res: RecognitionFrameResult) -> None:
        if self.runtime.shutting_down:
            return
        active = self.runtime.running or self.runtime.scan_once
        if not active:
            return
        if self.runtime.running and self.live_overlap and self.live_overlap():
            self.pause_scanning("ChessAI covers the board. Move it aside and press Start.")
            return
        if res.error:
            self._handle_invalid_recognition(res, [res.error])
            return

        # Verification of a just-executed move happens before the stability
        # gate.  An exact match with the expected position is conclusive even
        # if a transient overlay or animation frame prevents the next frame
        # from matching, so a single frame is enough to avoid a false timeout.
        if self.runtime.verification is not None:
            if res.placement_fen == self.runtime.verification.expected_placement:
                self._complete_verification(self.runtime.verification.plan_id)
            elif self.runtime.automation_worker is None:
                # Still waiting for the board to update; do not restart work.
                pass

        if not res.stable:
            self.state.set_capture_status("scanning", "Stabilising board view…")
            return

        last = self.runtime.last_processed_result
        if (
            last is not None
            and last.placement_fen == res.placement_fen
            and last.orientation == res.orientation
            and last.source == res.source
            and not self.runtime.scan_once
        ):
            # Nothing changed — refresh geometry in the background, keep UI quiet.
            self.runtime.live_result = res
            if self.state.capture_status.state != "live":
                self.state.set_capture_status("live", self._live_capture_message(res))
            return

        self.runtime.live_result = res
        self._process_valid_recognition(res)

    def _live_capture_message(self, res: RecognitionFrameResult) -> str:
        pct = int(round(res.confidence * 100))
        return f"Live · {self._source_label(res.source)} · {pct}% confidence"

    def _process_valid_recognition(self, res: RecognitionFrameResult) -> None:
        cm = self.chess
        prev_placement = cm.placement_fen
        placement_changed = res.placement_fen != prev_placement
        if placement_changed:
            self.runtime.confirmed_placement = None
            self.runtime.invalid_reported = False

        update = cm.sync_placement(
            res.placement_fen,
            preferred_turn=cm.turn_color(),
            origin="recognized",
            orientation=res.orientation,
        )
        if update.kind == "invalid" and sum(bool(code and code not in (".", "empty")) for row in res.visual_grid for code in row) > 32:
            self._handle_invalid_recognition(res, ["More than 32 pieces detected. Select only the 8×8 board or correct the labels in Calibrate."])
            return
        if update.kind == "invalid":
            self._handle_invalid_recognition(res, update.errors or [update.message or "Invalid position"])
            return

        self.runtime.invalid_since = None
        self.runtime.invalid_reported = False
        self.runtime.previous_orientation = res.orientation
        if res.orientation_resolved:
            self.runtime.orientation_known = True
        self.runtime.last_processed_result = res

        if update.changed:
            log.info("Board update (%s): %s", update.kind, update.message)
            self.state.set_history(cm.history)
            # Cancel a stale prepared move when the position changed outside an
            # in-flight execution.
            if not self._in_flight():
                self.runtime.auto_token += 1
                self.runtime.auto_scheduled = False
                self.runtime.planned_move = None
        if self.runtime.last_attempt_fen and cm.fen != self.runtime.last_attempt_fen:
            self.runtime.last_attempt_fen = None

        configured_min = float(self.settings.recognition.min_confidence)
        trusted = (
            res.source in ("user", "builtin")
            and res.confidence >= configured_min
            and not res.uncertain_squares
        )
        confirmed = self.runtime.confirmed_placement == cm.placement_fen
        accepted = bool((trusted or confirmed) and res.source != "none")
        if accepted:
            status = "ok"
            if confirmed and not trusted:
                message = "Position confirmed by you"
            elif res.source == "user":
                message = "Board matched your calibrated pieces"
            else:
                message = "Board recognised with bundled templates"
        else:
            status = "review"
            if res.source == "heuristic":
                message = "Heuristic recognition — confirm the position or calibrate templates"
            elif res.uncertain_squares:
                message = (
                    f"{len(res.uncertain_squares)} square(s) uncertain — check the board or calibrate"
                )
            elif res.confidence < configured_min:
                message = "Recognition confidence is below the safety threshold — please check"
            else:
                message = "Recognition needs review — check pieces or calibrate"

        has_history_move = update.kind == "same" and cm.last_move is not None
        snapshot = BoardSnapshot(
            fen=cm.fen,
            placement_fen=cm.placement_fen,
            turn=cm.turn_name,
            orientation=res.orientation,
            status=status,
            message=message,
            confidence=res.confidence,
            recognition_source=res.source,
            last_move_uci=cm.last_move.move_uci if has_history_move else None,
            last_move_san=cm.last_move.san if has_history_move else None,
            check=cm.board.is_check(),
            game_over=cm.is_game_over(),
            game_over_reason=cm.game_over_reason(),
            accepted=accepted,
            confirmed_by_user=confirmed,
            capture_time=res.timestamp,
            board_rect_abs=tuple(float(v) for v in res.board_rect_abs),  # type: ignore[arg-type]
            monitor_rect=tuple(int(v) for v in res.monitor_rect),  # type: ignore[arg-type]
            uncertain_squares=list(res.uncertain_squares),
        )
        self.state.set_board(snapshot)
        self.state.set_capture_status("live", self._live_capture_message(res))

        self._finish_scan_once_if_needed()
        self._maybe_request_analysis("recognition")
        self._resume_after_automation()

    def _finish_scan_once_if_needed(self) -> None:
        if self.runtime.scan_once:
            self.runtime.scan_once = False
            self.capture_worker.set_active(False)
            self.runtime.last_processed_result = None  # allow fresh scan when resumed
            self.state.set_capture_status("paused", "Position captured — press Start to track live")

    def _handle_invalid_recognition(self, res: RecognitionFrameResult, errors: list[str]) -> None:
        now = time.monotonic()
        if self.runtime.invalid_since is None:
            self.runtime.invalid_since = now
        self.runtime.last_processed_result = None
        detail = "; ".join(e for e in errors if e) or "Invalid or uncertain board configuration"
        elapsed = now - self.runtime.invalid_since
        persistent = self.runtime.scan_once or elapsed >= INVALID_GRACE_SECONDS

        # Stop any planned move immediately; an in-flight click is left to its
        # verification timeout or STOP.
        if not self._in_flight():
            self._clear_planned_only()
            self.analysis_service.cancel_analysis()
            self.runtime.last_requested_signature = None
            self.runtime.last_completed_signature = None
            self.state.set_analysis(None, active=False)

        base = self.state.board
        snap = replace(
            base,
            status="invalid",
            message=("Invalid position: " + detail) if persistent else "Checking board — position looks incomplete…",
            confidence=float(res.confidence),
            recognition_source=res.source,
            accepted=False,
            confirmed_by_user=False,
            capture_time=res.timestamp,
            board_rect_abs=tuple(float(v) for v in res.board_rect_abs) if res.board_rect_abs else None,
            monitor_rect=tuple(int(v) for v in res.monitor_rect) if res.monitor_rect else base.monitor_rect,
            uncertain_squares=list(res.uncertain_squares),
        )
        self.state.set_board(snap)

        if not persistent:
            self.state.set_capture_status("scanning", "Board looks incomplete — waiting for the move to finish…")
            return

        if self.runtime.invalid_reported:
            return
        self.runtime.invalid_reported = True
        log.warning("Persistent invalid board: %s", detail)
        self.state.set_capture_status("error", f"Invalid position: {detail}")
        self.state.set_automation("error", "Invalid position — moves are blocked")
        if self.runtime.scan_once:
            self.runtime.scan_once = False
            self.capture_worker.set_active(False)
        if self.runtime.running and self.settings.move_behavior.auto_stop_on_error:
            # Keep the invalid snapshot visible, pause the worker.
            self.pause_scanning(
                "Stopped: recognition error", capture_state="error", automation_state="error"
            )
            self.state.set_automation("error", f"Recognition error: {detail}")
            self.state.emit_toast("Recognition error — scanning stopped", "warning")

    def _clear_planned_only(self) -> None:
        self.runtime.auto_token += 1
        self.runtime.auto_scheduled = False
        self.runtime.planned_move = None

    # -------------------------------------------------------- verification flow
    def _in_flight(self) -> bool:
        return self.runtime.automation_worker is not None or self.runtime.verification is not None

    def _automation_busy(self) -> bool:
        return (
            self.runtime.automation_worker is not None
            or self.runtime.verification is not None
            or self.runtime.auto_scheduled
            or (self.runtime.planned_move is not None and self.state.automation.state == "confirm")
        )

    def _abort_automation(self, reason: str, set_state: bool = True) -> None:
        self.runtime.auto_token += 1
        self.runtime.auto_scheduled = False
        self.runtime.planned_move = None
        self.runtime.verify_token += 1
        self.runtime.verification = None
        if self.runtime.automation_worker is not None:
            self.runtime.execution_plan_id = None  # ignore the stale result
            self.safety.request_stop(reason)
        else:
            self.runtime.execution_plan_id = None
            self.safety.disarm()
        if set_state and self.state.automation.state not in ("stopped", "error"):
            self.state.set_automation("idle", "Ready")

    # -------------------------------------------------------------- analysis flow
    def _analysis_signature(self) -> tuple:
        e = self.settings.engine
        return (
            self.chess.fen,
            int(e.depth),
            float(e.move_time),
            int(e.multi_pv),
            int(e.skill_level),
            bool(e.use_elo_limit),
            int(e.elo_limit),
            int(e.threads),
            int(e.hash_mb),
            int(e.move_overhead_ms),
            int(self.settings.move_behavior.variability),
        )

    def _maybe_request_analysis(self, reason: str = "", force: bool = False) -> None:
        if self.runtime.shutting_down:
            return
        cm = self.chess
        if cm.is_game_over():
            self._cancel_current_analysis()
            if not self._in_flight():
                self._clear_planned_only()
                self.state.set_automation("idle", cm.game_over_reason() or "Game over")
            return
        if not self.runtime.engine_ready:
            return
        sig = self._analysis_signature()
        if not force and sig == self.runtime.last_requested_signature:
            return
        if not self._in_flight():
            self._clear_planned_only()
            if self.state.automation.state not in ("error", "stopped"):
                self.state.set_automation("idle", "Analyzing…")
        self.runtime.request_id += 1
        rid = self.runtime.request_id
        self.runtime.current_request_id = rid
        self.runtime.last_requested_signature = sig
        self.runtime.last_completed_signature = None
        e = self.settings.engine
        request = AnalysisRequest(
            request_id=rid,
            fen=cm.fen,
            depth=int(e.depth),
            time_s=float(e.move_time),
            multipv=int(e.multi_pv),
            play_rng=random.Random(),
            move_behavior=self.settings.copy().move_behavior,
            meta={"reason": reason},
        )
        self.state.set_analysis(None, active=True)
        log.info(
            "Request #%d: %s (%s, depth %d, %.2fs, multipv %d)",
            rid, cm.fen, reason, request.depth, request.time_s, request.multipv,
        )
        self.analysis_service.request_analysis(request)

    def _cancel_current_analysis(self) -> None:
        self.runtime.last_requested_signature = None
        self.runtime.last_completed_signature = None
        self.analysis_service.cancel_analysis()
        if self.state.analysis is not None or self.state.analysis_active:
            self.state.set_analysis(None, active=False)

    @Slot(object)
    def _on_analysis_update(self, snapshot: AnalysisSnapshot) -> None:
        if self.runtime.shutting_down or snapshot.request_id != self.runtime.current_request_id:
            return
        if self.runtime.last_requested_signature is None:
            return
        if snapshot.fen != self.chess.fen:
            return
        self.state.set_analysis(snapshot, active=True)

    @Slot(object)
    def _on_analysis_complete(self, snapshot: AnalysisSnapshot) -> None:
        if self.runtime.shutting_down or snapshot.request_id != self.runtime.current_request_id:
            return
        if snapshot.fen != self.chess.fen:
            return
        self.runtime.last_completed_signature = self.runtime.last_requested_signature
        self.state.set_analysis(snapshot, active=False)
        log.info(
            "Analysis #%d complete: best %s (%s) depth %s",
            snapshot.request_id, snapshot.best_move_san, snapshot.eval_text, snapshot.depth,
        )
        self._schedule_after_analysis(snapshot)

    @Slot(int, str)
    def _on_analysis_error(self, request_id: int, message: str) -> None:
        if self.runtime.shutting_down or request_id != self.runtime.current_request_id:
            return
        self.runtime.last_requested_signature = None
        self.runtime.last_completed_signature = None
        self.state.set_analysis(None, active=False)
        if self.runtime.engine_ready:
            self.state.set_automation("error", message)
        log.warning("Analysis error: %s", message)

    # ------------------------------------------------------------- move planning
    def _make_planned(self, snapshot: AnalysisSnapshot, origin: str) -> PlannedMove | None:
        if not snapshot.play_move_uci:
            return None
        try:
            move = chess.Move.from_uci(snapshot.play_move_uci)
        except ValueError:
            return None
        if move not in self.chess.board.legal_moves:
            return None
        probe = self.chess.board.copy(stack=False)
        probe.push(move)
        return PlannedMove(
            move_uci=move.uci(),
            move_san=snapshot.play_move_san or self.chess.move_san(move),
            fen=self.chess.fen,
            expected_placement_fen=probe.board_fen(),
            origin=origin,
        )

    def _side_block_reason(self, live: RecognitionFrameResult) -> str:
        side = self.settings.move_behavior.auto_side
        if side == "turn":
            return ""
        if side == "auto":
            if (not live.stable or live.error or live.uncertain_squares or
                    live.orientation != self.state.board.orientation):
                return "Auto: waiting for a stable board orientation"
            if not live.orientation_resolved:
                return "Auto: bottom colour unclear. Choose White only or Black only."
            grid_has_pieces = any(
                cell not in (".", "", None) for row in live.visual_grid for cell in row
            )
            if not grid_has_pieces:
                return "Auto: waiting for a stable board orientation"
            detected = detect_bottom(live.visual_grid)
            if detected is not None and detected != live.orientation:
                return "Auto: bottom colour unclear. Choose White only or Black only."
            side = live.orientation
        if side != self.chess.turn_name:
            return f"Waiting for {side} to move"
        return ""

    def _schedule_after_analysis(self, snapshot: AnalysisSnapshot) -> None:
        if self.runtime.shutting_down:
            return
        if not snapshot.complete or snapshot.fen != self.chess.fen:
            return
        if snapshot.request_id != self.runtime.current_request_id:
            return
        if self.chess.is_game_over():
            return
        if not snapshot.play_move_uci:
            return
        mode = self.settings.move_behavior.mode
        if mode == "analysis":
            if not self._in_flight():
                self.runtime.planned_move = None
                self.state.set_automation("idle", "Analysis only")
            return

        if self._automation_busy():
            return

        if mode == "assist":
            planned = self._make_planned(snapshot, "assist")
            if planned is None:
                return
            self.runtime.planned_move = planned
            message = (
                f"Ready to play {planned.move_san} — confirm when you are ready"
                if self.runtime.running
                else f"Best move {planned.move_san} — press Start to track the board"
            )
            self.state.set_automation("assist_ready", message, planned.move_san)
            return

        # Automatic mode -----------------------------------------------------
        mb = self.settings.move_behavior
        if not self.runtime.running:
            self.runtime.planned_move = None
            self.state.set_automation("idle", "Press Start to enable automatic play")
            return
        if not mb.mouse_control_enabled:
            self.runtime.planned_move = None
            self.state.set_automation("error", "Mouse control is disabled in Settings")
            return
        board_snapshot = self.state.board
        if not board_snapshot.accepted or board_snapshot.status not in ("ok", "idle"):
            self.runtime.planned_move = None
            self.state.set_automation("idle", "Position is not trusted — automatic play is blocked")
            return
        if board_snapshot.fen != self.chess.fen or board_snapshot.board_rect_abs is None:
            self.runtime.planned_move = None
            self.state.set_automation("idle", "Waiting for a verified board position on screen")
            return
        live = self.runtime.live_result
        if live is None or live.placement_fen != self.chess.placement_fen:
            self.runtime.planned_move = None
            self.state.set_automation("idle", "Waiting for a verified board position on screen")
            return
        blocked = self._side_block_reason(live)
        if blocked:
            self.runtime.planned_move = None
            self.state.set_automation("idle", blocked)
            return
        if self.runtime.auto_skipped_fen == self.chess.fen:
            self.runtime.planned_move = None
            self.state.set_automation("idle", "Move skipped — make a move or press Scan Board")
            return
        if self.runtime.last_attempt_fen == self.chess.fen:
            self.runtime.planned_move = None
            self.state.set_automation("idle", "Move already attempted for this position")
            return
        planned = self._make_planned(snapshot, "auto")
        if planned is None:
            return
        self.runtime.planned_move = planned
        if mb.require_confirmation:
            self.state.set_automation("confirm", f"Confirm {planned.move_san}?", planned.move_san)
            self.state.confirmationRequested.emit(planned)
            return
        delay = self._rng.uniform(mb.move_delay_min, mb.move_delay_max)
        self.runtime.auto_token += 1
        token = self.runtime.auto_token
        self.runtime.auto_scheduled = True
        self.state.set_automation("waiting_delay", f"Playing {planned.move_san} in {delay:.2f}s…", planned.move_san)
        QTimer.singleShot(int(max(0.0, delay) * 1000), lambda: self._on_auto_delay_elapsed(token))

    def _on_auto_delay_elapsed(self, token: int) -> None:
        if token != self.runtime.auto_token or self.runtime.shutting_down:
            return
        self.runtime.auto_scheduled = False
        if not self.runtime.running or self.settings.move_behavior.mode != "automatic":
            if not self._in_flight():
                self.state.set_automation("idle", "Automatic play cancelled")
            return
        self._execute_planned_move()

    def confirm_planned_move(self, execute: bool) -> None:
        """Result of the confirmation dialog in Automatic Mode."""
        planned = self.runtime.planned_move
        if planned is None or planned.origin != "auto":
            return
        if self.settings.move_behavior.mode != "automatic":
            return
        if execute:
            if not self.runtime.running:
                self.state.set_automation("idle", "Press Start to enable automatic play")
                return
            self.runtime.auto_token += 1
            self.runtime.auto_scheduled = False
            self._execute_planned_move()
        else:
            self.runtime.auto_skipped_fen = planned.fen
            self.runtime.planned_move = None
            self.state.set_automation("idle", f"Skipped {planned.move_san}", planned.move_san)

    def play_planned_from_ui(self) -> None:
        """User clicked the action button in the analysis card / confirm overlay."""
        if self.runtime.shutting_down:
            return
        mode = self.settings.move_behavior.mode
        planned = self.runtime.planned_move
        if mode == "analysis":
            return
        if mode == "automatic":
            if planned is None:
                return
            if self.state.automation.state == "confirm":
                self.confirm_planned_move(True)
            elif self.state.automation.state == "waiting_delay":
                self.runtime.auto_token += 1
                self.runtime.auto_scheduled = False
                self._execute_planned_move()
            return
        # Assist mode: explicit user confirmation.
        if planned is None or planned.origin != "assist":
            return
        if not self.runtime.running:
            self.state.emit_toast("Press Start first so the board can be tracked and verified.", "info")
            return
        self._execute_planned_move()

    def _validate_plan_ready(self, planned: PlannedMove) -> tuple[bool, str]:
        cm = self.chess
        mode = self.settings.move_behavior.mode
        mb = self.settings.move_behavior
        if mode not in ("assist", "automatic"):
            return False, "Automatic execution is disabled in Analysis mode"
        if not self.runtime.running:
            return False, "Scanning is paused — press Start to track the board"
        if not mb.mouse_control_enabled:
            return False, "Mouse control is disabled in Settings"
        if planned.fen != cm.fen:
            return False, "The board changed since the move was calculated"
        try:
            move = chess.Move.from_uci(planned.move_uci)
        except ValueError:
            return False, "The planned move is invalid"
        if move not in cm.board.legal_moves:
            return False, "The planned move is no longer legal"
        snapshot = self.state.board
        if snapshot.fen != cm.fen or not snapshot.accepted or snapshot.status not in ("ok", "idle"):
            return False, "Position is not confirmed — check the board or calibrate"
        if snapshot.board_rect_abs is None:
            return False, "No verified board position on screen"
        live = self.runtime.live_result
        if live is None or live.placement_fen != cm.placement_fen:
            return False, "Board on screen does not match the analysed position"
        if mode == "automatic":
            blocked = self._side_block_reason(live)
            if blocked:
                return False, blocked
        if self._in_flight():
            return False, "Another move is already being executed"
        return True, ""

    def _execute_planned_move(self) -> None:
        planned = self.runtime.planned_move
        if planned is None:
            return
        ok, reason = self._validate_plan_ready(planned)
        if not ok:
            self.runtime.planned_move = None
            self.runtime.auto_scheduled = False
            self.state.set_automation("error" if "disabled" in reason.lower() else "idle", reason, planned.move_san)
            if "disabled" in reason.lower():
                self.state.emit_toast(reason, "warning")
            return
        snapshot = self.state.board
        mb = self.settings.move_behavior
        move = chess.Move.from_uci(planned.move_uci)
        assert snapshot.board_rect_abs is not None
        plan_id = uuid.uuid4().hex
        exec_plan = ExecutionPlan(
            move_uci=planned.move_uci,
            board_rect_abs=snapshot.board_rect_abs,
            orientation=snapshot.orientation,
            click_method=mb.click_method,
            drag_duration=mb.drag_duration,
            promotion_piece=mb.promotion_piece if move.promotion is not None else None,
            failsafe_corner=True,
        )
        self.safety.arm()
        self.runtime.execution_plan_id = plan_id
        self.runtime.verification = None
        self.runtime.verify_token += 1
        self.runtime.auto_scheduled = False
        self.runtime.last_attempt_fen = planned.fen
        self.state.set_automation("executing", f"Playing {planned.move_san}…", planned.move_san)
        log.info(
            "Executing %s (%s) at physical board %s, orientation=%s, method=%s",
            planned.move_san, planned.move_uci, snapshot.board_rect_abs, snapshot.orientation, mb.click_method,
        )
        worker = AutomationWorker(plan_id, exec_plan, self.safety, self)
        worker.executionFinished.connect(self._on_execution_finished)
        self.runtime.automation_worker = worker
        worker.start()

    @Slot(str, object)
    def _on_execution_finished(self, plan_id: str, result: ExecutionResult) -> None:
        worker = self.runtime.automation_worker
        if worker is not None:
            try:
                worker.deleteLater()
            except Exception:
                pass
        self.runtime.automation_worker = None
        if self.runtime.shutting_down:
            self.safety.disarm()
            return
        if plan_id != self.runtime.execution_plan_id:
            # Stale result from an aborted plan; STOP/settings change already reset state.
            if not self._in_flight():
                self.safety.disarm()
            return
        self.runtime.execution_plan_id = None
        planned = self.runtime.planned_move
        san = planned.move_san if planned else "move"
        if result.stopped or self.safety.is_stopped():
            self.safety.disarm()
            self.runtime.planned_move = None
            if self.state.automation.state in ("executing", "verifying"):
                self.state.set_automation("idle", "Execution stopped", san)
            return
        if not result.ok:
            self.safety.disarm()
            self.runtime.planned_move = None
            self._automation_failed(result.error or "Move execution failed")
            return
        if planned is None:
            self.safety.disarm()
            return
        if not self.settings.move_behavior.verify_moves:
            self.safety.disarm()
            self.runtime.planned_move = None
            self.state.set_automation("idle", f"Played {san}", san)
            log.info("Executed %s (verification disabled)", san)
            return
        self.runtime.verification = AwaitingVerification(
            plan_id=plan_id,
            expected_placement=planned.expected_placement_fen,
            san=san,
            fen_before=planned.fen,
            move_uci=planned.move_uci,
        )
        self.state.set_automation("verifying", f"Verifying {san} on the board…", san)
        self.runtime.verify_token += 1
        token = self.runtime.verify_token
        timeout_ms = int(self.settings.move_behavior.move_timeout * 1000)
        QTimer.singleShot(timeout_ms, lambda: self._on_verify_timeout(token))
        # Fast path: the capture worker may already have observed the new board.
        live = self.runtime.live_result
        if (
            live is not None
            and live.stable
            and live.placement_fen == self.runtime.verification.expected_placement
        ):
            self._complete_verification(plan_id)

    def _complete_verification(self, plan_id: str) -> None:
        verification = self.runtime.verification
        if verification is None or verification.plan_id != plan_id:
            return
        self.runtime.verification = None
        self.runtime.verify_token += 1
        self.safety.disarm()
        self.runtime.planned_move = None
        self.state.set_automation("idle", f"{verification.san} confirmed on the board", verification.san)
        log.info("Verified executed move %s on the board", verification.san)

    def _on_verify_timeout(self, token: int) -> None:
        if token != self.runtime.verify_token or self.runtime.verification is None:
            return
        verification = self.runtime.verification
        self.runtime.verification = None
        self.runtime.verify_token += 1
        self.safety.disarm()
        self.runtime.planned_move = None
        timeout = self.settings.move_behavior.move_timeout
        self._automation_failed(
            f"Verification failed: {verification.san} did not appear on the board within {timeout:.1f}s",
            already_disarmed=True,
        )

    def _automation_failed(self, message: str, already_disarmed: bool = False) -> None:
        log.error("Automation failure: %s", message)
        if not already_disarmed:
            self.safety.disarm()
        self.runtime.planned_move = None
        self.runtime.auto_scheduled = False
        self.runtime.auto_token += 1
        self.runtime.verification = None
        self.runtime.verify_token += 1
        # Never retry the same position automatically after a failure.
        self.runtime.auto_skipped_fen = self.chess.fen
        if self.runtime.running and self.settings.move_behavior.auto_stop_on_error:
            self.pause_scanning(
                "Automatic play stopped after an error", capture_state="paused", automation_state="error"
            )
        self.state.set_automation("error", message)
        self.state.emit_toast(message, "warning")

    def _resume_after_automation(self) -> None:
        if self.runtime.shutting_down or self._automation_busy():
            return
        snapshot = self.state.analysis
        if snapshot is None or not snapshot.complete:
            return
        if snapshot.fen != self.chess.fen or snapshot.request_id != self.runtime.current_request_id:
            return
        if self.runtime.last_completed_signature is None:
            return
        if self.runtime.last_completed_signature != self.runtime.last_requested_signature:
            return
        self._schedule_after_analysis(snapshot)

    # ------------------------------------------------------------- manual actions
    def _pause_for_manual_action(self) -> None:
        if self.runtime.running or self.runtime.scan_once:
            self.pause_scanning("Paused for manual position", capture_state="paused", automation_state="idle")

    def _manual_orientation(self) -> str:
        setting = self.settings.recognition.orientation
        if setting in ("white", "black"):
            return setting
        return self.runtime.previous_orientation if self.runtime.previous_orientation in ("white", "black") else "white"

    def _set_manual_snapshot(self, message: str, status: str = "idle", source: str = "manual") -> None:
        self.failed_frame = None
        cm = self.chess
        self.runtime.last_processed_result = None
        self.runtime.live_result = None
        self.runtime.confirmed_placement = cm.placement_fen
        snapshot = BoardSnapshot(
            fen=cm.fen,
            placement_fen=cm.placement_fen,
            turn=cm.turn_name,
            orientation=self._manual_orientation(),
            status=status,
            message=message,
            confidence=1.0,
            recognition_source=source,
            last_move_uci=cm.last_move.move_uci if cm.last_move else None,
            last_move_san=cm.last_move.san if cm.last_move else None,
            check=cm.board.is_check(),
            game_over=cm.is_game_over(),
            game_over_reason=cm.game_over_reason(),
            accepted=True,
            confirmed_by_user=True,
            capture_time=time.time(),
            board_rect_abs=None,
            monitor_rect=None,
        )
        self.state.set_board(snapshot)
        self.state.set_history(cm.history)

    def load_fen(self, fen: str) -> None:
        """Load a full FEN. Raises ValueError with a readable message."""
        self._pause_for_manual_action()
        new_board = self.chess.load_fen(fen)
        self._clear_planned_only()
        self.runtime.auto_skipped_fen = None
        self.runtime.last_attempt_fen = None
        self.state.set_automation("idle", "Manual FEN loaded")
        self._set_manual_snapshot("Manual FEN loaded — press Analyze to evaluate", status="idle")
        log.info("Loaded FEN %s", new_board.fen())
        self._request_after_manual_change()

    def load_pgn(self, pgn_text: str) -> dict[str, str]:
        self._pause_for_manual_action()
        headers = self.chess.load_pgn(pgn_text)
        self._clear_planned_only()
        self.runtime.auto_skipped_fen = None
        self.runtime.last_attempt_fen = None
        self.state.set_automation("idle", "PGN loaded")
        self._set_manual_snapshot("PGN loaded — use Start or Analyze to evaluate", status="idle")
        log.info("Loaded PGN (%d moves)", len(self.chess.history))
        self._request_after_manual_change()
        return headers

    def reset_position(self) -> None:
        self._pause_for_manual_action()
        self.chess.reset_startpos()
        self._clear_planned_only()
        self.runtime.auto_skipped_fen = None
        self.runtime.last_attempt_fen = None
        self.state.set_automation("idle", "Starting position")
        self._set_manual_snapshot("Starting position — select the board region or press Analyze", status="idle")
        self._request_after_manual_change()

    def _request_after_manual_change(self) -> None:
        if self.runtime.engine_ready:
            self._maybe_request_analysis("manual_position", force=True)

    def toggle_turn(self) -> bool:
        """Flip side to move; raises ValueError if the position would be illegal."""
        try:
            self.chess.toggle_turn()
        except ValueError as exc:
            self.state.emit_toast(f"Cannot switch side to move: {exc}", "warning")
            return False
        cm = self.chess
        base = self.state.board
        self.runtime.confirmed_placement = cm.placement_fen
        snapshot = replace(
            base,
            fen=cm.fen,
            placement_fen=cm.placement_fen,
            turn=cm.turn_name,
            status="ok" if base.accepted else base.status,
            last_move_uci=None,
            last_move_san=None,
            check=cm.board.is_check(),
            game_over=cm.is_game_over(),
            game_over_reason=cm.game_over_reason(),
            confirmed_by_user=True,
            capture_time=time.time(),
        )
        self.state.set_board(snapshot)
        self._maybe_request_analysis("turn_changed", force=True)
        return True

    def confirm_position(self) -> None:
        """User confirmed that the recognised/edited board matches reality."""
        cm = self.chess
        if self.state.board.status == "invalid" and self.state.board.fen == cm.fen and not self._last_recognition_valid():
            self.state.emit_toast("Fix the invalid board first (Calibrate / Load FEN).", "warning")
            return
        self.runtime.confirmed_placement = cm.placement_fen
        base = self.state.board
        snapshot = replace(
            base,
            status="ok" if base.fen == cm.fen else base.status,
            accepted=True,
            confirmed_by_user=True,
            message="Position confirmed by you",
        )
        self.state.set_board(snapshot)
        if self._in_flight():
            self._maybe_request_analysis("confirmed", force=True)
        else:
            self._maybe_request_analysis("confirmed")
            self._resume_after_automation()
        self.state.emit_toast("Position confirmed", "success")

    def _last_recognition_valid(self) -> bool:
        live = self.runtime.live_result
        return bool(live is not None and not live.error and live.placement_fen == self.chess.placement_fen)

    def analyze_current_position(self) -> bool:
        if self.runtime.shutting_down:
            return False
        if not self.runtime.engine_ready:
            self.state.emit_toast("Stockfish is not available. Check Engine settings.", "warning")
            return False
        if self.chess.is_game_over():
            self.state.emit_toast("The game is over — nothing to analyze.", "info")
            return False
        if not self.runtime.running and self.runtime.scan_once:
            self.pause_scanning("Paused")
        self._maybe_request_analysis("manual_request", force=True)
        return True

    # --------------------------------------------------------------- calibration
    def capture_for_calibration(self) -> CalibrationContext:
        s = self.settings
        if not s.capture.region_norm:
            raise RuntimeError("Select a board region first.")
        try:
            monitor = get_monitor(s.capture.monitor)
            capture = ScreenCapture()
            try:
                frame, roi_rect = capture.grab_region(monitor, s.capture.region_norm)
            finally:
                capture.close()
        except CaptureError as exc:
            raise RuntimeError(f"Could not capture the board: {exc}") from exc
        analyzer = BoardAnalyzer(self.store)
        opts = AnalyzeOptions(
            orientation_setting="auto" if self._auto_bottom() else s.recognition.orientation,
            previous_orientation=self._manual_orientation(),
            previous_orientation_resolved=self.runtime.orientation_known,
            previous_placement=self.chess.placement_fen if self.runtime.orientation_known else "",
            detection_sensitivity=s.recognition.detection_sensitivity,
            auto_detect_board=s.capture.auto_detect_board,
            use_templates=s.recognition.use_templates,
            fallback_heuristic=s.recognition.fallback_heuristic,
            min_confidence=s.recognition.min_confidence,
        )
        try:
            return analyzer.calibration_context(frame, opts, monitor.index, monitor.physical_rect, roi_rect)
        except RecognitionUnavailable as exc:
            raise RuntimeError(f"Recognition templates are unavailable: {exc}") from exc
        except Exception as exc:
            raise RuntimeError(f"Could not analyse the captured board: {exc}") from exc

    def apply_calibration(
        self,
        labels: list[list[str]],
        orientation: str,
        squares_rgb: list[list[object]] | None = None,
        learn: bool = True,
        replace_all: bool = False,
        confidence: float = 1.0,
        learn_cells: set[tuple[int, int]] | None = None,
    ) -> None:
        """Apply manually corrected pieces and (optionally) train templates.

        ``learn_cells`` restricts template learning to selected visual cells
        (used for manual corrections, where unchanged squares still carry the
        original recognition and must not be learned with wrong labels).
        ``None`` learns every labelled square on the board.
        """
        if orientation not in ("white", "black"):
            raise ValueError("Orientation must be white or black")
        placement = grid_to_placement(labels, orientation)
        board, validation = build_board_from_placement(placement, preferred_turn=self.chess.turn_color())
        if board is None or not validation.ok:
            raise ValueError("; ".join(validation.errors) or "Impossible chess position")
        self._pause_for_manual_action()

        # Persist orientation explicitly so the overlay, calibration and worker agree.
        new_settings = self.settings.copy()
        if new_settings.recognition.orientation != orientation:
            new_settings.recognition.orientation = orientation
        else:
            new_settings.recognition.min_confidence = new_settings.recognition.min_confidence
        self.apply_settings(new_settings)

        learned = 0
        if learn and squares_rgb is not None:
            allowed = None if learn_cells is None else {(int(r), int(c)) for r, c in learn_cells}
            # Collect every labelled square per class, split by square colour.
            # Pieces look different on light and dark squares (outline contrast,
            # anti-aliasing, bevels), so the stored samples alternate between
            # both colours instead of taking the first few squares in scan order
            # (which put all four pawn samples on the same rank).
            by_class: dict[str, tuple[list[object], list[object]]] = {}
            for r in range(8):
                for c in range(8):
                    if allowed is not None and (r, c) not in allowed:
                        continue
                    label = labels[r][c]
                    if label in (".", "", None):
                        continue
                    try:
                        arr = squares_rgb[r][c]
                    except Exception:
                        arr = None
                    if arr is None:
                        continue
                    light, dark = by_class.setdefault(label, ([], []))
                    (light if (r + c) % 2 == 0 else dark).append(arr)
            samples: dict[str, list[object]] = {}
            for label, (light, dark) in by_class.items():
                picked: list[object] = []
                for i in range(max(len(light), len(dark))):
                    if i < len(light):
                        picked.append(light[i])
                    if i < len(dark):
                        picked.append(dark[i])
                samples[label] = picked[:MAX_USER_SAMPLES_PER_CLASS]
            if samples:
                if replace_all:
                    # Replace the classes shown on the board; keep learned
                    # templates for pieces absent from this position (e.g. a
                    # mid-game FEN without queens) instead of silently falling
                    # back to the bundled set for them.
                    learned = self.store.add_samples(samples, replace=True)  # type: ignore[arg-type]
                else:
                    learned = self.store.add_samples(samples, replace=False)  # type: ignore[arg-type]
        self.chess.load_placement(validation.placement_fen, turn=board.turn, origin="manual")
        self.failed_frame = None
        self.runtime.previous_orientation = orientation
        self.runtime.orientation_known = True
        self.runtime.last_processed_result = None
        self.runtime.live_result = None
        self.runtime.invalid_since = None
        self.runtime.invalid_reported = False
        self.runtime.auto_skipped_fen = None
        self.runtime.last_attempt_fen = None
        self._clear_planned_only()
        self.runtime.confirmed_placement = self.chess.placement_fen
        cm = self.chess
        snapshot = BoardSnapshot(
            fen=cm.fen,
            placement_fen=cm.placement_fen,
            turn=cm.turn_name,
            orientation=orientation,
            status="ok",
            message="Board calibrated — position confirmed" if learn else "Position corrected — confirmed",
            confidence=float(confidence),
            recognition_source="user" if (learn and (learned > 0 or self.store.has_user_templates())) else "manual",
            last_move_uci=None,
            last_move_san=None,
            check=cm.board.is_check(),
            game_over=cm.is_game_over(),
            game_over_reason=cm.game_over_reason(),
            accepted=True,
            confirmed_by_user=True,
            capture_time=time.time(),
            board_rect_abs=None,
            monitor_rect=None,
        )
        self.state.set_board(snapshot)
        self.state.set_history([])
        self.state.set_capture_status("paused", "Calibration applied — press Scan Board or Start")
        self.state.set_automation("idle", "Calibration applied")
        self.capture_worker.seed_orientation(orientation, resolved=True)
        self._maybe_request_analysis("calibration", force=True)
        self.state.emit_toast(
            f"Calibration applied — {learned} template sample(s) learned" if learn and learned else "Position confirmed",
            "success",
        )

    def reset_calibration(self) -> None:
        self.store.clear_user()
        self.capture_worker.reset_stability()
        self.runtime.last_processed_result = None
        self.state.emit_toast("Custom templates cleared — bundled templates active", "info")

    def calibration_summary(self) -> dict:
        classes = self.store.user_classes()
        return {
            "has_user": self.store.has_user_templates(),
            "samples": self.store.user_sample_count(),
            "classes": classes,
        }

    # --------------------------------------------------- Stockfish auto-download
    def download_stockfish(self) -> None:
        if self.runtime.download_worker is not None and self.runtime.download_worker.isRunning():
            return
        self.runtime.download_previous_status = self.state.engine_status
        worker = EngineDownloadWorker(self)
        worker.progress.connect(self._on_download_progress)
        worker.finishedDownload.connect(self._on_download_finished)
        self.runtime.download_worker = worker
        prev = self.state.engine_status
        self.state.set_engine_status(
            EngineStatus("downloading", "Checking the official Stockfish release…", prev.name, prev.path, prev.version, 0)
        )
        worker.start()
        log.info("Stockfish auto-download started")

    def cancel_stockfish_download(self) -> None:
        worker = self.runtime.download_worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            self.state.set_engine_status(
                replace(self.state.engine_status, message="Cancelling download…")
            )

    def _on_download_progress(self, data: dict) -> None:
        if self.runtime.shutting_down:
            return
        prev = self.state.engine_status
        percent = int(data.get("percent", -1))
        self.state.set_engine_status(
            EngineStatus(
                "downloading",
                str(data.get("message") or "Downloading Stockfish…"),
                prev.name,
                prev.path,
                prev.version,
                percent,
            )
        )

    def _on_download_finished(self, success: bool, path_or_message: str, error: str) -> None:
        worker = self.runtime.download_worker
        if worker is not None:
            try:
                worker.deleteLater()
            except Exception:
                pass
        self.runtime.download_worker = None
        previous = self.runtime.download_previous_status
        self.runtime.download_previous_status = None
        if self.runtime.shutting_down:
            return
        if success:
            log.info("Stockfish downloaded to %s", path_or_message)
            new = self.settings.copy()
            new.engine.path = path_or_message
            self.apply_settings(new)
            self.state.emit_toast("Stockfish installed — engine is starting", "success")
            self.state.engineDownloadFinished.emit(True, path_or_message)
        else:
            log.warning("Stockfish download did not finish: %s", error)
            message = error or "Download failed"
            restored = previous or EngineStatus("missing", "Stockfish is not installed")
            if restored.state == "downloading":
                restored = EngineStatus("missing", "Stockfish is not installed")
            self.state.set_engine_status(restored)
            level = "info" if "cancel" in message.lower() else "warning"
            self.state.emit_toast(message, level)
            self.state.engineDownloadFinished.emit(False, message)

    # ------------------------------------------------------------------ resources
    def _poll_resources(self) -> None:
        if self.runtime.shutting_down:
            return
        try:
            cpu = float(psutil.cpu_percent(interval=None))
            vm = psutil.virtual_memory()
            ram = float(vm.percent)
            proc_mb = float(psutil.Process().memory_info().rss) / (1024 * 1024)
        except Exception:
            cpu, ram, proc_mb = 0.0, 0.0, 0.0
        self.state.set_resources({"cpu": cpu, "ram": ram, "process_mb": proc_mb})

    # ------------------------------------------------------------------- shutdown
    def shutdown(self) -> None:
        if self.runtime.shutting_down:
            return
        self.runtime.shutting_down = True
        log.info("Shutting down controller")
        self._resource_timer.stop()
        self.safety.request_stop("Application closing")
        self.runtime.auto_token += 1
        self.runtime.verify_token += 1
        self.runtime.verification = None
        worker = self.runtime.download_worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            worker.wait(2500)
        self.capture_worker.stop()
        if not self.capture_worker.wait(3500):
            log.warning("Capture worker did not stop in time")
        self.analysis_service.shutdown()
        auto = self.runtime.automation_worker
        if auto is not None:
            auto.wait(2000)
        log.info("Controller shutdown complete")

