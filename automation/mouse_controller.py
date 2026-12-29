"""DPI-independent mouse control via Win32 SendInput with a pyautogui fallback.

Coordinates are absolute *physical* virtual-desktop pixels, the same coordinate
space MSS uses for screen capture.  SendInput's absolute coordinates are
normalised over the virtual desktop, which avoids scaling problems on systems
with multiple monitors and different display scaling factors.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import time
from typing import Callable

log = logging.getLogger(__name__)


class MouseControlError(RuntimeError):
    pass


class FailsafeTriggered(RuntimeError):
    pass


StopCheck = Callable[[], bool] | None


class _Win32Backend:
    SM_XVIRTUALSCREEN = 76
    SM_YVIRTUALSCREEN = 77
    SM_CXVIRTUALSCREEN = 78
    SM_CYVIRTUALSCREEN = 79
    INPUT_MOUSE = 0
    MOUSEEVENTF_MOVE = 0x0001
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_ABSOLUTE = 0x8000
    MOUSEEVENTF_VIRTUALDESK = 0x4000

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise MouseControlError("Win32 backend is only available on Windows")
        from ctypes import wintypes

        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        ULONG_PTR = ctypes.c_size_t

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

        class POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        self._MOUSEINPUT = MOUSEINPUT
        self._INPUT = INPUT
        self._POINT = POINT
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT
        self.user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self.user32.GetSystemMetrics.restype = ctypes.c_int
        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        self.user32.GetCursorPos.restype = wintypes.BOOL

    def virtual_rect(self) -> tuple[int, int, int, int]:
        return (
            int(self.user32.GetSystemMetrics(self.SM_XVIRTUALSCREEN)),
            int(self.user32.GetSystemMetrics(self.SM_YVIRTUALSCREEN)),
            int(self.user32.GetSystemMetrics(self.SM_CXVIRTUALSCREEN)),
            int(self.user32.GetSystemMetrics(self.SM_CYVIRTUALSCREEN)),
        )

    def position(self) -> tuple[int, int]:
        pt = self._POINT()
        if not self.user32.GetCursorPos(ctypes.byref(pt)):
            raise MouseControlError("GetCursorPos failed")
        return int(pt.x), int(pt.y)

    def _send_mouse(self, flags: int, dx: int = 0, dy: int = 0) -> None:
        mi = self._MOUSEINPUT(dx, dy, 0, flags, 0, 0)
        inp = self._INPUT(type=self.INPUT_MOUSE, mi=mi)
        sent = self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(self._INPUT))
        if sent != 1:
            err = ctypes.get_last_error()
            raise MouseControlError(f"SendInput failed (error {err})")

    def move_absolute(self, x: float, y: float) -> None:
        vx, vy, vw, vh = self.virtual_rect()
        if vw <= 1 or vh <= 1:
            raise MouseControlError("Virtual desktop has no usable geometry")
        nx = int(round((float(x) - vx) * 65535.0 / (vw - 1)))
        ny = int(round((float(y) - vy) * 65535.0 / (vh - 1)))
        nx = max(0, min(65535, nx))
        ny = max(0, min(65535, ny))
        self._send_mouse(self.MOUSEEVENTF_MOVE | self.MOUSEEVENTF_ABSOLUTE | self.MOUSEEVENTF_VIRTUALDESK, nx, ny)

    def button_down(self, right: bool = False) -> None:
        self._send_mouse(self.MOUSEEVENTF_RIGHTDOWN if right else self.MOUSEEVENTF_LEFTDOWN)

    def button_up(self, right: bool = False) -> None:
        self._send_mouse(self.MOUSEEVENTF_RIGHTUP if right else self.MOUSEEVENTF_LEFTUP)


class _PyAutoGUIBackend:
    """Fallback for non-Windows systems (or if SendInput is unavailable)."""

    def __init__(self) -> None:
        import pyautogui

        pyautogui.FAILSAFE = False
        pyautogui.PAUSE = 0.0
        self._gui = pyautogui

    def virtual_rect(self) -> tuple[int, int, int, int]:
        return (0, 0, self._gui.size().width, self._gui.size().height)

    def position(self) -> tuple[int, int]:
        p = self._gui.position()
        return int(p.x), int(p.y)

    def move_absolute(self, x: float, y: float) -> None:
        self._gui.moveTo(int(round(x)), int(round(y)), duration=0)

    def button_down(self, right: bool = False) -> None:
        self._gui.mouseDown(button="right" if right else "left")

    def button_up(self, right: bool = False) -> None:
        self._gui.mouseUp(button="right" if right else "left")


def _sleep_interruptible(seconds: float, stop_check: StopCheck = None) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if stop_check is not None and stop_check():
            raise FailsafeTriggered("Execution cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.02, remaining))


class MouseController:
    """High-level mouse primitives in physical virtual-desktop coordinates."""

    def __init__(self, failsafe_corner: bool = True) -> None:
        self.failsafe_corner = failsafe_corner
        self._backend = None
        try:
            self._backend = _Win32Backend()
        except Exception as exc:
            log.info("Win32 mouse backend unavailable (%s); trying pyautogui", exc)
            try:
                self._backend = _PyAutoGUIBackend()
            except Exception as exc2:
                raise MouseControlError(f"No mouse backend available: {exc2}") from exc2

    def _failsafe_check(self, stop_check: StopCheck = None) -> None:
        if stop_check is not None and stop_check():
            raise FailsafeTriggered("Execution cancelled")
        if not self.failsafe_corner:
            return
        try:
            vx, vy, vw, vh = self._backend.virtual_rect()
            x, y = self._backend.position()
            if x <= vx + 2 and y <= vy + 2:
                raise FailsafeTriggered("Failsafe: cursor is in the top-left corner of the desktop")
        except FailsafeTriggered:
            raise
        except Exception:
            pass

    def position(self) -> tuple[int, int]:
        return self._backend.position()

    def move_to(self, x: float, y: float, stop_check: StopCheck = None) -> None:
        self._failsafe_check(stop_check)
        self._backend.move_absolute(x, y)

    def click(self, x: float, y: float, right: bool = False, hold: float = 0.045, stop_check: StopCheck = None) -> None:
        self._failsafe_check(stop_check)
        self._backend.move_absolute(x, y)
        _sleep_interruptible(0.015, stop_check)
        self._failsafe_check(stop_check)
        self._backend.button_down(right=right)
        try:
            _sleep_interruptible(hold, stop_check)
        finally:
            # Always release the button even if stop was requested mid-hold.
            try:
                self._backend.button_up(right=right)
            except Exception:
                pass

    def drag(
        self, x1: float, y1: float, x2: float, y2: float, duration: float = 0.18,
        stop_check: StopCheck = None, steps: int = 14,
    ) -> None:
        self._failsafe_check(stop_check)
        self._backend.move_absolute(x1, y1)
        _sleep_interruptible(0.02, stop_check)
        self._failsafe_check(stop_check)
        self._backend.button_down(right=False)
        try:
            steps = max(3, int(steps))
            for i in range(1, steps + 1):
                t = i / steps
                # Smooth ease-in-out path.
                eased = t * t * (3.0 - 2.0 * t)
                x = x1 + (x2 - x1) * eased
                y = y1 + (y2 - y1) * eased
                _sleep_interruptible(duration / steps, stop_check)
                self._failsafe_check(stop_check)
                self._backend.move_absolute(x, y)
            _sleep_interruptible(0.03, stop_check)
        finally:
            try:
                self._backend.button_up(right=False)
            except Exception:
                pass
