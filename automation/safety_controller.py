"""Emergency-stop safety primitives shared by the executor and controller."""
from __future__ import annotations

import threading
import time


class SafetyStop(RuntimeError):
    """Raised internally when execution is cancelled by STOP or a failsafe."""


class SafetyController:
    """A re-armable stop flag with interruptible waits.

    STOP sets the event immediately.  ``MoveExecutor`` checks the flag before
    every mouse action and sleeps via :meth:`wait`, so an in-flight action stops
    after at most the current primitive (a few tens of milliseconds).
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._event = threading.Event()
        self._armed = False
        self._reason = ""

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    @property
    def armed(self) -> bool:
        with self._lock:
            return self._armed and not self._event.is_set()

    @property
    def stopped(self) -> bool:
        with self._lock:
            return self._event.is_set() or not self._armed

    def arm(self) -> None:
        with self._lock:
            self._event.clear()
            self._armed = True
            self._reason = ""

    def disarm(self) -> None:
        with self._lock:
            self._armed = False
            if not self._reason:
                self._reason = "Execution finished"

    def request_stop(self, reason: str = "Stopped by user") -> None:
        with self._lock:
            self._reason = reason
            self._armed = False
            self._event.set()

    def release(self) -> None:
        """Clear a stop flag without arming (used when resetting UI state)."""
        with self._lock:
            self._event.clear()
            self._armed = False
            self._reason = ""

    def check(self) -> None:
        """Raise SafetyStop when execution must not continue."""
        with self._lock:
            if self._event.is_set():
                raise SafetyStop(self._reason or "Stopped")
            if not self._armed:
                raise SafetyStop(self._reason or "Automation is not armed")

    def is_stopped(self) -> bool:
        return self.stopped

    def wait(self, seconds: float) -> bool:
        """Interruptible sleep. Returns False if a stop was requested."""
        if seconds <= 0:
            return not self.stopped
        deadline = time.monotonic() + seconds
        while True:
            if self.stopped:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return not self.stopped
            # Wake immediately when stop() is called.
            if self._event.wait(min(remaining, 0.05)):
                return False
