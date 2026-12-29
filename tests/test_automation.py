"""Safety controller and mouse move executor (with a fake mouse)."""
from __future__ import annotations

import threading
import time

import pytest

from automation.move_executor import (
    ExecutionPlan,
    cell_center,
    execute_plan,
    promotion_click_point,
    square_center,
    square_visual_coords,
)
from automation.safety_controller import SafetyController, SafetyStop


class FakeMouse:
    def __init__(self, on_click=None):
        self.clicks: list[tuple[float, float]] = []
        self.drags: list[tuple[float, float, float, float, float]] = []
        self.on_click = on_click

    def click(self, x, y, stop_check=None):
        self.clicks.append((x, y))
        if self.on_click is not None:
            self.on_click(len(self.clicks))

    def drag(self, x1, y1, x2, y2, duration=0.18, stop_check=None):
        self.drags.append((x1, y1, x2, y2, duration))


RECT = (100.0, 50.0, 800.0, 800.0)  # 100 px cells


# ------------------------------------------------------------ safety control
def test_safety_arm_check_and_stop():
    s = SafetyController()
    assert s.stopped and not s.armed
    with pytest.raises(SafetyStop):
        s.check()
    s.arm()
    assert s.armed and not s.stopped
    s.check()
    s.request_stop("STOP pressed")
    assert s.stopped and not s.armed
    assert s.reason == "STOP pressed"
    with pytest.raises(SafetyStop) as exc:
        s.check()
    assert "STOP pressed" in str(exc.value)


def test_safety_disarm_and_rearm():
    s = SafetyController()
    s.arm()
    s.disarm()
    assert s.stopped and not s.armed
    with pytest.raises(SafetyStop):
        s.check()
    s.arm()
    s.check()
    s.release()
    assert s.stopped and not s.armed and s.reason == ""


def test_safety_wait_is_interruptible():
    s = SafetyController()
    s.arm()
    assert s.wait(0.02) is True
    assert s.wait(0) is True

    def stopper():
        time.sleep(0.05)
        s.request_stop()

    threading.Thread(target=stopper, daemon=True).start()
    t0 = time.monotonic()
    assert s.wait(5.0) is False
    assert time.monotonic() - t0 < 1.0


# --------------------------------------------------------------- geometry
def test_square_centers_white_and_black_orientation():
    assert square_visual_coords(0, "white") == (0, 7)  # a1 bottom-left
    assert square_visual_coords(63, "white") == (7, 0)  # h8 top-right
    assert square_visual_coords(0, "black") == (7, 0)  # a1 top-right when flipped
    assert square_visual_coords(63, "black") == (0, 7)

    assert square_center(RECT, 12, "white") == (550.0, 700.0)  # e2: row 6
    assert square_center(RECT, 28, "white") == (550.0, 500.0)  # e4: row 4
    assert square_center(RECT, 12, "black") == (450.0, 200.0)  # e2 flipped: row 1
    assert square_center(RECT, 28, "black") == (450.0, 400.0)  # e4 flipped: row 3
    assert cell_center(RECT, 0, 0) == (150.0, 100.0)


def test_promotion_click_point_slots():
    # White promotes on a8 (visual top row, col 0): slots go downwards.
    assert promotion_click_point(RECT, 56, "white", "q") == (150.0, 100.0)
    assert promotion_click_point(RECT, 56, "white", "n") == (150.0, 200.0)
    assert promotion_click_point(RECT, 56, "white", "r") == (150.0, 300.0)
    assert promotion_click_point(RECT, 56, "white", "b") == (150.0, 400.0)
    # Unknown piece falls back to the queen slot.
    assert promotion_click_point(RECT, 56, "white", "x") == (150.0, 100.0)
    # With black at the bottom a1 is the visual top-right square (col 7, row 0),
    # so black's promotion slots also extend downwards from the top edge.
    assert square_visual_coords(0, "black") == (7, 0)
    assert promotion_click_point(RECT, 0, "black", "q") == (850.0, 100.0)
    assert promotion_click_point(RECT, 0, "black", "n") == (850.0, 200.0)
    assert promotion_click_point(RECT, 0, "black", "b") == (850.0, 400.0)


# --------------------------------------------------------------- execution
def test_execute_click_move():
    mouse = FakeMouse()
    safety = SafetyController()
    safety.arm()
    plan = ExecutionPlan(move_uci="e2e4", board_rect_abs=RECT, orientation="white", cell_pause=0.005)
    res = execute_plan(plan, mouse, safety)
    assert res.ok and not res.stopped and res.error == ""
    assert mouse.clicks == [(550.0, 700.0), (550.0, 500.0)]
    assert mouse.drags == []
    assert res.actions == ["click e2", "click e4"]


def test_execute_drag_move_black_orientation():
    mouse = FakeMouse()
    safety = SafetyController()
    safety.arm()
    plan = ExecutionPlan(move_uci="e7e5", board_rect_abs=RECT, orientation="black", click_method="drag", drag_duration=0.2)
    res = execute_plan(plan, mouse, safety)
    assert res.ok
    # e7 flipped: file 4 -> col 3, rank 7 -> row 6; e5 -> row 4
    assert mouse.drags == [(450.0, 700.0, 450.0, 500.0, 0.2)]
    assert mouse.clicks == []
    assert res.actions == ["drag e7e5"]


def test_execute_promotion_adds_overlay_click():
    mouse = FakeMouse()
    safety = SafetyController()
    safety.arm()
    plan = ExecutionPlan(move_uci="a7a8q", board_rect_abs=RECT, orientation="white", cell_pause=0.005)
    res = execute_plan(plan, mouse, safety)
    assert res.ok
    # a7 -> a8 click, then promote click on the queen slot (a8 square centre).
    assert mouse.clicks == [(150.0, 200.0), (150.0, 100.0), (150.0, 100.0)]
    assert res.actions == ["click a7", "click a8", "promote q"]


def test_execute_promotion_override_piece():
    mouse = FakeMouse()
    safety = SafetyController()
    safety.arm()
    plan = ExecutionPlan(
        move_uci="a7a8q", board_rect_abs=RECT, orientation="white",
        promotion_piece="n", cell_pause=0.005,
    )
    res = execute_plan(plan, mouse, safety)
    assert res.ok
    assert mouse.clicks[-1] == (150.0, 200.0)  # knight slot (row 1)
    assert "promote n" in res.actions


def test_execute_refuses_unarmed_or_stopped():
    safety = SafetyController()
    mouse = FakeMouse()
    plan = ExecutionPlan(move_uci="e2e4", board_rect_abs=RECT, cell_pause=0.005)
    res = execute_plan(plan, mouse, safety)
    assert not res.ok and res.stopped and mouse.clicks == []
    safety.arm()
    safety.request_stop("STOP")
    res2 = execute_plan(plan, mouse, safety)
    assert not res2.ok and res2.stopped and mouse.clicks == []


def test_execute_stops_between_clicks_when_stop_requested():
    safety = SafetyController()
    safety.arm()

    def on_click(n):
        if n == 1:
            safety.request_stop("STOP mid-move")

    mouse = FakeMouse(on_click=on_click)
    plan = ExecutionPlan(move_uci="e2e4", board_rect_abs=RECT, cell_pause=0.05)
    res = execute_plan(plan, mouse, safety)
    assert not res.ok and res.stopped
    assert len(mouse.clicks) == 1  # destination click was never sent
    assert "mid-move" in res.error


def test_execute_rejects_invalid_and_bad_geometry():
    safety = SafetyController()
    safety.arm()
    mouse = FakeMouse()
    bad_move = ExecutionPlan(move_uci="e2e9", board_rect_abs=RECT)
    res = execute_plan(bad_move, mouse, safety)
    assert not res.ok and "Invalid move" in res.error

    tiny = ExecutionPlan(move_uci="e2e4", board_rect_abs=(0, 0, 40, 40))
    res2 = execute_plan(tiny, mouse, safety)
    assert not res2.ok and "Execution error" in res2.error

    stretched = ExecutionPlan(move_uci="e2e4", board_rect_abs=(0, 0, 800, 200))
    res3 = execute_plan(stretched, mouse, safety)
    assert not res3.ok and "Execution error" in res3.error
    assert mouse.clicks == []
