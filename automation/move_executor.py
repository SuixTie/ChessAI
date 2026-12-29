"""Translate a legal chess move into mouse actions and execute it safely."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import chess
from PySide6.QtCore import QThread, Signal

from automation.mouse_controller import (
    FailsafeTriggered,
    MouseControlError,
    MouseController,
)
from automation.safety_controller import SafetyController, SafetyStop

log = logging.getLogger(__name__)

# Promotion overlay slot order from the back rank towards the centre, used by
# Lichess and chess.com-style promotion pickers: Queen, Knight, Rook, Bishop.
PROMOTION_ORDER = {"q": 0, "n": 1, "r": 2, "b": 3}


@dataclass
class ExecutionPlan:
    move_uci: str
    board_rect_abs: tuple[float, float, float, float]  # x, y, width, height physical px
    orientation: str = "white"  # colour at the bottom of the captured board
    click_method: str = "click"  # click | drag
    drag_duration: float = 0.18
    promotion_piece: str | None = None  # override; defaults to UCI promotion / queen
    failsafe_corner: bool = True
    cell_pause: float = 0.09


@dataclass
class ExecutionResult:
    ok: bool
    error: str = ""
    stopped: bool = False
    actions: list[str] = field(default_factory=list)


def square_visual_coords(square: chess.Square, orientation: str) -> tuple[int, int]:
    """Return (col, row) on screen; row 0 is the visually top row."""
    file_idx = chess.square_file(square)
    rank_idx = chess.square_rank(square)
    if orientation == "black":
        return 7 - file_idx, rank_idx
    return file_idx, 7 - rank_idx


def cell_center(
    board_rect_abs: tuple[float, float, float, float], col: float, row: float
) -> tuple[float, float]:
    x, y, w, h = board_rect_abs
    cell_w = w / 8.0
    cell_h = h / 8.0
    return x + (col + 0.5) * cell_w, y + (row + 0.5) * cell_h


def square_center(board_rect_abs: tuple[float, float, float, float], square: chess.Square, orientation: str) -> tuple[float, float]:
    col, row = square_visual_coords(square, orientation)
    return cell_center(board_rect_abs, col, row)


def promotion_click_point(
    board_rect_abs: tuple[float, float, float, float],
    dest_square: chess.Square,
    orientation: str,
    piece: str,
) -> tuple[float, float]:
    """Point of the promotion overlay slot for ``piece`` (q/n/r/b).

    The overlay column starts on the promotion square (Queen) and extends
    towards the board centre.  Returns the Queen square for slot 0.
    """
    piece = (piece or "q").lower()
    if piece not in PROMOTION_ORDER:
        piece = "q"
    slot = PROMOTION_ORDER[piece]
    col, row = square_visual_coords(dest_square, orientation)
    # Promotion square is on the visual top or bottom edge.
    if row <= 3:
        direction = 1
    else:
        direction = -1
    return cell_center(board_rect_abs, col, row + direction * slot)


def _validate_geometry(plan: ExecutionPlan, move: chess.Move) -> None:
    x, y, w, h = plan.board_rect_abs
    if w < 64 or h < 64:
        raise ValueError("Captured board area is too small for reliable clicking")
    if not (0.75 <= w / h <= 1.33):
        raise ValueError("Captured board area is not square")
    for sq in (move.from_square, move.to_square):
        cx, cy = square_center(plan.board_rect_abs, sq, plan.orientation)
        if not (x <= cx <= x + w and y <= cy <= y + h):
            raise ValueError("Calculated click point lies outside the captured board")


def execute_plan(plan: ExecutionPlan, mouse, safety: SafetyController) -> ExecutionResult:
    """Execute a click-click or drag move. Blocks the calling worker thread only."""
    actions: list[str] = []
    try:
        try:
            move = chess.Move.from_uci(plan.move_uci)
        except ValueError as exc:
            return ExecutionResult(False, error=f"Invalid move: {exc}")
        _validate_geometry(plan, move)
        safety.check()

        src = square_center(plan.board_rect_abs, move.from_square, plan.orientation)
        dst = square_center(plan.board_rect_abs, move.to_square, plan.orientation)
        stop = safety.is_stopped
        method = plan.click_method if plan.click_method in ("click", "drag") else "click"

        if method == "drag":
            actions.append(f"drag {plan.move_uci}")
            mouse.drag(src[0], src[1], dst[0], dst[1], duration=plan.drag_duration, stop_check=stop)
            if not safety.wait(0.10):
                raise SafetyStop(safety.reason)
        else:
            actions.append(f"click {chess.square_name(move.from_square)}")
            mouse.click(src[0], src[1], stop_check=stop)
            if not safety.wait(plan.cell_pause):
                raise SafetyStop(safety.reason)
            actions.append(f"click {chess.square_name(move.to_square)}")
            mouse.click(dst[0], dst[1], stop_check=stop)

        if move.promotion is not None:
            piece = (plan.promotion_piece or "").lower()
            if piece not in PROMOTION_ORDER:
                piece = chess.piece_symbol(move.promotion).lower()
            if piece not in PROMOTION_ORDER:
                piece = "q"
            # Give the UI time to draw the promotion picker, then choose a slot.
            if not safety.wait(0.28):
                raise SafetyStop(safety.reason)
            px, py = promotion_click_point(plan.board_rect_abs, move.to_square, plan.orientation, piece)
            safety.check()
            actions.append(f"promote {piece}")
            mouse.click(px, py, stop_check=stop)

        # Small settle delay before the controller starts verifying the board.
        if not safety.wait(0.12):
            raise SafetyStop(safety.reason)
        safety.check()
        return ExecutionResult(True, actions=actions)
    except SafetyStop as exc:
        return ExecutionResult(False, error=f"Stopped: {exc}", stopped=True, actions=actions)
    except FailsafeTriggered as exc:
        stopped = safety.is_stopped()
        return ExecutionResult(False, error=str(exc), stopped=stopped, actions=actions)
    except MouseControlError as exc:
        return ExecutionResult(False, error=f"Mouse control error: {exc}", stopped=safety.is_stopped(), actions=actions)
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("Move execution failed")
        return ExecutionResult(False, error=f"Execution error: {exc}", stopped=safety.is_stopped(), actions=actions)


class AutomationWorker(QThread):
    """Runs one mouse execution off the GUI thread."""

    executionFinished = Signal(str, object)  # plan_id, ExecutionResult

    def __init__(self, plan_id: str, plan: ExecutionPlan, safety: SafetyController, parent=None) -> None:
        super().__init__(parent)
        self.plan_id = plan_id
        self.plan = plan
        self.safety = safety

    def run(self) -> None:  # noqa: D401
        try:
            mouse = MouseController(failsafe_corner=self.plan.failsafe_corner)
        except Exception as exc:
            self.executionFinished.emit(self.plan_id, ExecutionResult(False, error=f"Mouse unavailable: {exc}", stopped=self.safety.is_stopped()))
            return
        result = execute_plan(self.plan, mouse, self.safety)
        self.executionFinished.emit(self.plan_id, result)
