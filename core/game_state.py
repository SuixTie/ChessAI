"""Runtime chess / UI snapshots and the central observable state object."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, Signal

# ---------------------------------------------------------------------------
# Snapshots exchanged between the controller and the UI
# ---------------------------------------------------------------------------


@dataclass
class MoveRecord:
    ply: int
    move_uci: str
    san: str
    fen_after: str
    color: str
    origin: str = "recognized"  # recognized | automated | manual | fen | pgn
    timestamp: float = field(default_factory=time.time)


@dataclass
class BoardSnapshot:
    fen: str
    placement_fen: str
    turn: str = "white"
    orientation: str = "white"  # colour displayed at the bottom
    status: str = "idle"  # idle | ok | review | invalid | no_region | capture_error
    message: str = ""
    confidence: float = 0.0
    recognition_source: str = "manual"  # user | builtin | heuristic | manual | none
    last_move_uci: str | None = None
    last_move_san: str | None = None
    check: bool = False
    game_over: bool = False
    game_over_reason: str = ""
    accepted: bool = False  # trusted enough for automatic execution
    confirmed_by_user: bool = False
    capture_time: float = 0.0
    board_rect_abs: tuple[float, float, float, float] | None = None
    monitor_rect: tuple[int, int, int, int] | None = None
    uncertain_squares: list[int] = field(default_factory=list)

    @property
    def is_trusted(self) -> bool:
        return self.status in ("ok", "idle") and self.accepted


@dataclass
class CandidateLine:
    rank: int
    move_uci: str
    move_san: str
    score_cp: int | None  # White POV
    mate_in: int | None  # White POV, + = White mates, - = Black mates
    score_text: str
    depth: int = 0
    pv_uci: list[str] = field(default_factory=list)
    pv_san: list[str] = field(default_factory=list)


@dataclass
class AnalysisSnapshot:
    request_id: int
    fen: str
    engine_name: str = "Stockfish"
    complete: bool = False
    depth: int = 0
    seldepth: int = 0
    time_s: float = 0.0
    nodes: int = 0
    nps: int = 0
    hashfull: int = 0
    eval_cp: int | None = None  # White POV
    mate_in: int | None = None  # White POV
    eval_text: str = "--"
    lines: list[CandidateLine] = field(default_factory=list)
    best_move_uci: str | None = None
    best_move_san: str | None = None
    play_move_uci: str | None = None
    play_move_san: str | None = None
    play_line: CandidateLine | None = None

    @property
    def best_line(self) -> CandidateLine | None:
        return self.lines[0] if self.lines else None


@dataclass
class PlannedMove:
    move_uci: str
    move_san: str
    fen: str
    expected_placement_fen: str
    origin: str = "auto"  # auto | assist
    created_at: float = field(default_factory=time.time)


@dataclass
class EngineStatus:
    state: str = "starting"  # starting | ready | analyzing | missing | error | downloading
    message: str = "Starting engine…"
    name: str = ""
    path: str = ""
    version: str = ""
    progress: int = -1  # download progress 0..100 or -1

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state, "message": self.message, "name": self.name,
            "path": self.path, "version": self.version, "progress": self.progress,
        }


@dataclass
class CaptureStatus:
    state: str = "inactive"  # inactive | waiting_region | scanning | live | error
    message: str = "Select a board region to begin"

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state, "message": self.message}


@dataclass
class AutomationStatus:
    state: str = "idle"  # idle | waiting_delay | confirm | executing | verifying | assist_ready | error | stopped
    message: str = "Idle"
    move_san: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state, "message": self.message, "move_san": self.move_san}


def format_eval(score_cp: int | None, mate_in: int | None) -> str:
    """Human readable evaluation from White's point of view."""
    if mate_in is not None:
        return f"M{mate_in}" if mate_in > 0 else f"-M{abs(mate_in)}"
    if score_cp is None:
        return "--"
    value = score_cp / 100.0
    if abs(score_cp) < 5:
        return "0.00"
    return f"{value:+.2f}"


def format_nodes(nodes: int) -> str:
    if nodes >= 1_000_000_000:
        return f"{nodes / 1_000_000_000:.2f}B"
    if nodes >= 1_000_000:
        return f"{nodes / 1_000_000:.1f}M"
    if nodes >= 1_000:
        return f"{nodes / 1_000:.1f}K"
    return str(nodes)


# ---------------------------------------------------------------------------
# Observable state
# ---------------------------------------------------------------------------


class StateManager(QObject):
    """Holds runtime state and emits typed signals for the UI layer."""

    engineStatusChanged = Signal(object)
    captureStatusChanged = Signal(object)
    boardChanged = Signal(object)
    analysisChanged = Signal(object)
    historyChanged = Signal(object)
    runningChanged = Signal(bool)
    modeChanged = Signal(str)
    automationChanged = Signal(object)
    resourcesChanged = Signal(dict)
    settingsChanged = Signal(object)
    toast = Signal(str, str)  # level, message
    confirmationRequested = Signal(object)  # PlannedMove
    engineMissing = Signal()
    engineDownloadFinished = Signal(bool, str)  # success, path or error message
    settingsRequested = Signal(str)  # page key
    regionSelectionFinished = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.engine_status = EngineStatus()
        self.capture_status = CaptureStatus()
        self.board = BoardSnapshot(fen="", placement_fen="")
        self.analysis: AnalysisSnapshot | None = None
        self.history: list[MoveRecord] = []
        self.running = False
        self.mode = "analysis"
        self.automation = AutomationStatus()
        self.resources: dict[str, float] = {"cpu": 0.0, "ram": 0.0, "process_mb": 0.0}
        self.selected_square: int | None = None
        self.analysis_active = False

    # -- setters ---------------------------------------------------------
    def set_engine_status(self, status: EngineStatus | dict[str, Any]) -> None:
        if isinstance(status, dict):
            status = EngineStatus(**{k: status[k] for k in EngineStatus.__dataclass_fields__ if k in status})
        self.engine_status = status
        self.engineStatusChanged.emit(status)

    def set_capture_status(self, state: str, message: str) -> None:
        self.capture_status = CaptureStatus(state, message)
        self.captureStatusChanged.emit(self.capture_status)

    def set_board(self, snapshot: BoardSnapshot) -> None:
        self.board = snapshot
        self.boardChanged.emit(snapshot)

    def set_analysis(self, analysis: AnalysisSnapshot | None, active: bool | None = None) -> None:
        self.analysis = analysis
        if active is not None:
            self.analysis_active = active
        self.analysisChanged.emit(analysis)

    def set_history(self, history: list[MoveRecord]) -> None:
        self.history = list(history)
        self.historyChanged.emit(list(self.history))

    def set_running(self, value: bool) -> None:
        if self.running != value:
            self.running = value
            self.runningChanged.emit(value)

    def set_mode(self, mode: str) -> None:
        if self.mode != mode:
            self.mode = mode
            self.modeChanged.emit(mode)

    def set_automation(self, state: str, message: str, move_san: str | None = None) -> None:
        self.automation = AutomationStatus(state, message, move_san)
        self.automationChanged.emit(self.automation)

    def set_resources(self, data: dict[str, float]) -> None:
        self.resources = data
        self.resourcesChanged.emit(data)

    def emit_toast(self, message: str, level: str = "info") -> None:
        self.toast.emit(level, message)
