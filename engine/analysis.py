"""Asynchronous Stockfish analysis worker (UCI via python-chess).

A single dedicated QThread owns the engine process.  The GUI never blocks on
Stockfish: new requests replace stale ones, and a new request or configuration
change immediately stops the current search through python-chess' thread-safe
``SimpleAnalysisResult.stop()``.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

import chess
import chess.engine
from PySide6.QtCore import QThread, Signal

from app.settings import EngineSettings, MoveBehaviorSettings
from core.game_state import AnalysisSnapshot, CandidateLine, PlannedMove, format_eval
from engine.engine_settings import select_play_line

log = logging.getLogger(__name__)


@dataclass
class AnalysisRequest:
    request_id: int
    fen: str
    depth: int
    time_s: float
    multipv: int
    play_rng: object | None = None
    move_behavior: MoveBehaviorSettings | None = None
    meta: dict = field(default_factory=dict)


def _line_from_info(info: dict, board: chess.Board, rank: int) -> CandidateLine | None:
    score_obj = info.get("score")
    pv = list(info.get("pv") or [])
    if score_obj is None or not pv:
        return None
    try:
        score = score_obj.pov(chess.WHITE)
    except Exception:
        return None
    mate = score.mate()
    cp = score.score() if mate is None else None
    if mate is not None:
        score_text = f"M{mate}" if mate > 0 else f"-M{abs(mate)}"
    else:
        score_text = format_eval(cp, None)

    pv_uci: list[str] = []
    pv_san: list[str] = []
    probe = board.copy(stack=False)
    for move in pv[:14]:
        try:
            san = probe.san(move)
        except Exception:
            break
        pv_uci.append(move.uci())
        pv_san.append(san)
        try:
            probe.push(move)
        except Exception:
            break
    if not pv_uci:
        return None
    depth = int(info.get("depth") or 0)
    return CandidateLine(
        rank=rank,
        move_uci=pv_uci[0],
        move_san=pv_san[0],
        score_cp=cp,
        mate_in=mate,
        score_text=score_text,
        depth=depth,
        pv_uci=pv_uci,
        pv_san=pv_san,
    )


def _build_snapshot(
    request: AnalysisRequest,
    board: chess.Board,
    lines: dict[int, CandidateLine],
    engine_name: str,
    info: dict | None,
    complete: bool,
    move_behavior: MoveBehaviorSettings | None,
) -> AnalysisSnapshot:
    ordered = [lines[k] for k in sorted(lines.keys())][: max(1, request.multipv)]
    top = ordered[0] if ordered else None
    snapshot = AnalysisSnapshot(
        request_id=request.request_id,
        fen=request.fen,
        engine_name=engine_name,
        complete=complete,
        lines=ordered,
        best_move_uci=top.move_uci if top else None,
        best_move_san=top.move_san if top else None,
        eval_cp=top.score_cp if top else None,
        mate_in=top.mate_in if top else None,
        eval_text=format_eval(top.score_cp, top.mate_in) if top else "--",
    )
    chosen = select_play_line(ordered, move_behavior, request.play_rng) if (ordered and move_behavior) else top
    if chosen is not None:
        snapshot.play_line = chosen
        snapshot.play_move_uci = chosen.move_uci
        snapshot.play_move_san = chosen.move_san
    if info:
        snapshot.depth = int(info.get("depth") or (top.depth if top else 0))
        snapshot.seldepth = int(info.get("seldepth") or 0)
        snapshot.time_s = float(info.get("time") or 0) / 1000.0
        snapshot.nodes = int(info.get("nodes") or 0)
        snapshot.nps = int(info.get("nps") or 0)
        snapshot.hashfull = int(info.get("hashfull") or 0)
    elif top is not None:
        snapshot.depth = top.depth
    return snapshot


class AnalysisService(QThread):
    """Owns one Stockfish process and serves analysis requests sequentially."""

    engineStateChanged = Signal(object)  # dict: state, message, name, version, path
    analysisUpdate = Signal(object)  # AnalysisSnapshot (complete=False)
    analysisComplete = Signal(object)  # AnalysisSnapshot (complete=True)
    analysisError = Signal(int, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop_event = threading.Event()

        self._desired_path: str = ""
        self._options: dict = {}
        self._config_version: int = 0
        self._applied_version: int = -1
        self._auto_restart: bool = True
        self._restart_requested: bool = False
        self._generation: int = 0
        self._pending: AnalysisRequest | None = None
        self._current_analysis = None
        self._engine: chess.engine.SimpleEngine | None = None
        self._engine_path: str | None = None
        self._engine_name: str = "Stockfish"
        self._last_state: tuple[str, str] = ("", "")
        self._open_failures: int = 0
        self._open_blocked_version: int = -1

    # ------------------------------------------------------------ public API
    def configure(
        self,
        engine_path: str,
        options: dict,
        new_game: bool = True,
        auto_restart: bool = True,
    ) -> None:
        """Set engine path and UCI options. Cancels any running analysis."""
        with self._lock:
            changed_path = engine_path != self._desired_path
            self._desired_path = engine_path or ""
            self._options = dict(options or {})
            self._auto_restart = bool(auto_restart)
            self._config_version += 1
            self._generation += 1
            self._pending = None
            self._open_blocked_version = -1
            if changed_path:
                self._applied_version = -1
            analysis = self._current_analysis
        if analysis is not None:
            self._safe_stop(analysis)
        self._wake.set()

    def restart_engine(self) -> None:
        with self._lock:
            self._restart_requested = True
            self._generation += 1
            self._pending = None
            self._applied_version = -1
            self._open_blocked_version = -1
            analysis = self._current_analysis
        if analysis is not None:
            self._safe_stop(analysis)
        self._wake.set()

    def request_analysis(self, request: AnalysisRequest) -> None:
        """Queue the latest request, replacing any unfinished older request."""
        with self._lock:
            self._pending = request
            self._generation += 1
            analysis = self._current_analysis
        if analysis is not None:
            self._safe_stop(analysis)
        self._wake.set()

    def cancel_analysis(self) -> None:
        with self._lock:
            self._pending = None
            self._generation += 1
            analysis = self._current_analysis
        if analysis is not None:
            self._safe_stop(analysis)
        self._wake.set()

    def shutdown(self) -> None:
        """Stop analysis and terminate the engine process (call before app exit)."""
        self._stop_event.set()
        with self._lock:
            self._pending = None
            self._generation += 1
            analysis = self._current_analysis
        if analysis is not None:
            self._safe_stop(analysis)
        self._wake.set()
        if self.isRunning():
            if not self.wait(6000):
                log.warning("Analysis worker did not stop in time; terminating thread")
                self.terminate()
                self.wait(1500)

    # -------------------------------------------------------------- internals
    @staticmethod
    def _safe_stop(analysis) -> None:
        try:
            analysis.stop()
        except Exception:
            pass

    def _emit_state(self, state: str, message: str, path: str = "", name: str = "", version: str = "") -> None:
        key = (state, message)
        if key == self._last_state:
            return
        self._last_state = key
        self.engineStateChanged.emit(
            {"state": state, "message": message, "path": path, "name": name, "version": version}
        )

    def _close_engine(self, quit_gracefully: bool = True) -> None:
        engine = self._engine
        self._engine = None
        self._engine_path = None
        self._current_analysis = None
        if engine is None:
            return
        try:
            if quit_gracefully:
                engine.quit()
            else:
                engine.close()
        except Exception:
            try:
                engine.close()
            except Exception:
                pass

    def _open_engine(self, path: str) -> chess.engine.SimpleEngine:
        engine = chess.engine.SimpleEngine.popen_uci(path, timeout=12.0)
        self._engine = engine
        self._engine_path = path
        info = engine.id or {}
        self._engine_name = str(info.get("name") or "Stockfish")
        return engine

    def _apply_options(self, engine: chess.engine.SimpleEngine, options: dict) -> dict:
        supported = engine.options
        # Keep only supported, non-automatically-managed options.
        to_set = {}
        for key, value in options.items():
            if key == "MultiPV":
                continue
            if key in supported:
                opt = supported[key]
                if opt.type == "button":
                    continue
                if opt.type == "check" and isinstance(value, (int, bool)):
                    value = bool(value)
                if opt.type == "spin":
                    try:
                        value = int(max(opt.min, min(opt.max, value)))
                    except Exception:
                        continue
                to_set[key] = value
        if to_set:
            engine.configure(to_set)
        return to_set

    def run(self) -> None:  # noqa: C901 - worker loop
        log.info("Analysis worker started")
        try:
            while not self._stop_event.is_set():
                self._wake.clear()
                with self._lock:
                    if self._stop_event.is_set():
                        break
                    desired_path = self._desired_path
                    options = dict(self._options)
                    config_version = self._config_version
                    generation = self._generation
                    pending = self._pending
                    restart = self._restart_requested
                    self._restart_requested = False
                    auto_restart = self._auto_restart

                # --- engine lifecycle -------------------------------------
                if restart and self._engine is not None:
                    log.info("Restarting engine by request")
                    self._close_engine()
                    self._applied_version = -1
                if self._engine is not None and self._engine_path != desired_path:
                    self._close_engine()
                    self._applied_version = -1

                if self._engine is None:
                    if self._open_blocked_version == config_version:
                        self._wake.wait(0.25)
                        continue
                    if not desired_path:
                        self._emit_state("missing", "Stockfish is not installed")
                        self._wake.wait(0.3)
                        continue
                    try:
                        self._emit_state("starting", "Starting Stockfish…", path=desired_path)
                        engine = self._open_engine(desired_path)
                        applied = self._apply_options(engine, options)
                        self._applied_version = config_version
                        self._open_failures = 0
                        info = engine.id or {}
                        version = self._engine_name.replace("Stockfish", "").strip()
                        log.info("Engine ready: %s (%s), options: %s", self._engine_name, desired_path, sorted(applied.keys()))
                        self._emit_state(
                            "ready", f"{self._engine_name} ready", path=desired_path,
                            name=self._engine_name, version=version,
                        )
                    except Exception as exc:
                        self._close_engine(quit_gracefully=False)
                        self._open_failures += 1
                        log.error("Could not start engine %s: %s", desired_path, exc)
                        self._emit_state(
                            "error", f"Cannot start Stockfish: {exc}", path=desired_path
                        )
                        if auto_restart:
                            self._wake.wait(min(5.0, 1.0 + 0.5 * self._open_failures))
                        else:
                            # Wait for a new configuration / explicit restart.
                            self._open_blocked_version = config_version
                            self._wake.wait(0.25)
                        continue
                elif self._applied_version != config_version:
                    try:
                        self._apply_options(self._engine, options)
                        self._applied_version = config_version
                        version = self._engine_name.replace("Stockfish", "").strip()
                        self._emit_state(
                            "ready", f"{self._engine_name} ready", path=desired_path or self._engine_path or "",
                            name=self._engine_name, version=version,
                        )
                    except Exception as exc:
                        log.error("Engine options failed: %s", exc)
                        self._close_engine(quit_gracefully=False)
                        self._applied_version = -1
                        self._emit_state("error", f"Engine option error: {exc}", path=desired_path)
                        if auto_restart:
                            self._wake.wait(1.2)
                        continue

                # --- take pending request ---------------------------------
                with self._lock:
                    if self._pending is not None and self._generation == generation:
                        request = self._pending
                        self._pending = None
                    else:
                        request = None
                if request is None:
                    self._wake.wait(0.2)
                    continue

                self._run_analysis(request, generation, auto_restart, desired_path, options, config_version)
        finally:
            self._close_engine(quit_gracefully=True)
            log.info("Analysis worker stopped")

    def _is_stale(self, generation: int) -> bool:
        with self._lock:
            return self._generation != generation or self._stop_event.is_set()

    def _run_analysis(
        self, request: AnalysisRequest, generation: int, auto_restart: bool,
        desired_path: str, options: dict, config_version: int,
    ) -> None:  # noqa: C901
        engine = self._engine
        if engine is None or self._is_stale(generation):
            return
        try:
            board = chess.Board(request.fen)
        except ValueError as exc:
            self.analysisError.emit(request.request_id, f"Invalid FEN for analysis: {exc}")
            return
        if board.is_game_over(claim_draw=True):
            # Nothing to search; controller normally checks before requesting.
            self._emit_finished_empty(request)
            return

        limit = chess.engine.Limit(depth=max(1, int(request.depth)), time=max(0.05, float(request.time_s)))
        multipv = max(1, min(8, int(request.multipv)))
        lines: dict[int, CandidateLine] = {}
        last_info: dict | None = None
        last_emit = 0.0
        try:
            ctx = engine.analysis(board, limit, multipv=multipv)
            with ctx as analysis:
                with self._lock:
                    self._current_analysis = analysis
                    stale = self._generation != generation or self._stop_event.is_set()
                if stale:
                    self._safe_stop(analysis)
                try:
                    for info in analysis:
                        if self._is_stale(generation):
                            self._safe_stop(analysis)
                            break
                        mpv = info.get("multipv")
                        if mpv is None or info.get("score") is None or not info.get("pv"):
                            continue
                        mpv_int = int(mpv)
                        if mpv_int < 1 or mpv_int > multipv:
                            continue
                        parsed = _line_from_info(info, board, mpv_int)
                        if parsed is None:
                            continue
                        lines[mpv_int] = parsed
                        last_info = info
                        now = time.monotonic()
                        if now - last_emit >= 0.12 and not self._is_stale(generation):
                            last_emit = now
                            snapshot = _build_snapshot(
                                request, board, lines, self._engine_name, last_info, False, request.move_behavior
                            )
                            self.analysisUpdate.emit(snapshot)
                finally:
                    with self._lock:
                        if self._current_analysis is analysis:
                            self._current_analysis = None
        except (chess.engine.EngineTerminatedError, BrokenPipeError, EOFError, OSError) as exc:
            if self._is_stale(generation):
                return
            log.error("Engine terminated unexpectedly: %s", exc)
            self._close_engine(quit_gracefully=False)
            self._applied_version = -1
            self._emit_state("error", "Stockfish stopped unexpectedly — restarting…", path=desired_path)
            self.analysisError.emit(request.request_id, "Stockfish stopped unexpectedly")
            # Requeue this request if it is still the latest one.
            with self._lock:
                if self._generation == generation and self._pending is None:
                    self._pending = request
                    self._generation += 1
            if auto_restart:
                self._wake.wait(0.8)
            else:
                with self._lock:
                    self._pending = None
                self._wake.wait(0.5)
            return
        except Exception as exc:
            if self._is_stale(generation):
                return
            log.exception("Analysis failed")
            self.analysisError.emit(request.request_id, f"Analysis failed: {exc}")
            # If the engine got into a bad state, recycle it on the next request.
            try:
                self._engine = engine
                self._apply_options(engine, options)
            except Exception:
                self._close_engine(quit_gracefully=False)
                self._applied_version = -1
            return

        if self._is_stale(generation):
            return
        if not lines:
            self.analysisError.emit(request.request_id, "Engine returned no analysis lines")
            return
        snapshot = _build_snapshot(
            request, board, lines, self._engine_name, last_info, True, request.move_behavior
        )
        self.analysisComplete.emit(snapshot)

    def _emit_finished_empty(self, request: AnalysisRequest) -> None:
        snapshot = AnalysisSnapshot(
            request_id=request.request_id, fen=request.fen, engine_name=self._engine_name,
            complete=True, eval_text="--",
        )
        self.analysisComplete.emit(snapshot)
