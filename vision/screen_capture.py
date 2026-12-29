"""Monitor enumeration and fast screen capture through MSS.

All screen coordinates used by the runtime (ROI, detected board, mouse clicks)
are expressed in *physical* pixels of the virtual desktop.  Qt's logical
coordinates are only used by the region-selection overlay and converted through
normalised monitor fractions, which keeps multi-monitor setups with mixed DPI
consistent.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)


class CaptureError(RuntimeError):
    """Raised when a monitor or region cannot be captured."""


@dataclass
class MonitorInfo:
    index: int
    name: str
    label: str
    physical_left: int
    physical_top: int
    physical_width: int
    physical_height: int
    logical_left: int = 0
    logical_top: int = 0
    logical_width: int = 0
    logical_height: int = 0
    dpr: float = 1.0
    primary: bool = False

    @property
    def physical_rect(self) -> tuple[int, int, int, int]:
        return self.physical_left, self.physical_top, self.physical_width, self.physical_height

    @property
    def logical_rect(self) -> tuple[int, int, int, int]:
        return self.logical_left, self.logical_top, self.logical_width, self.logical_height


def _new_mss():
    try:
        from mss import MSS

        return MSS()
    except Exception:  # pragma: no cover - older mss
        import mss as mss_module

        return mss_module.mss()


def _norm_name(name: str) -> str:
    return (name or "").replace("/", "\\").strip().lower()


def _qscreen_geometry(screen) -> tuple[int, int, int, int, float, str, bool]:
    geo = screen.geometry()
    primary = False
    try:
        from PySide6.QtGui import QGuiApplication

        primary = screen is QGuiApplication.primaryScreen()
    except Exception:
        pass
    return geo.x(), geo.y(), geo.width(), geo.height(), float(screen.devicePixelRatio()), screen.name(), primary


def list_monitors() -> list[MonitorInfo]:
    """Return all physical monitors with both physical and logical geometry."""
    try:
        sct = _new_mss()
        mss_monitors = list(sct.monitors[1:])
        sct.close()
    except Exception as exc:
        raise CaptureError(f"Screen capture backend unavailable: {exc}") from exc

    qscreens = []
    try:
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.instance() is not None:
            qscreens = list(QGuiApplication.screens())
    except Exception:
        qscreens = []

    result: list[MonitorInfo] = []
    if not qscreens:
        for i, mon in enumerate(mss_monitors):
            result.append(
                MonitorInfo(
                    index=i,
                    name=str(mon.get("name", f"Display {i + 1}")),
                    label=f"Display {i + 1} — {mon['width']}×{mon['height']}",
                    physical_left=int(mon["left"]),
                    physical_top=int(mon["top"]),
                    physical_width=int(mon["width"]),
                    physical_height=int(mon["height"]),
                    logical_left=int(mon["left"]),
                    logical_top=int(mon["top"]),
                    logical_width=int(mon["width"]),
                    logical_height=int(mon["height"]),
                    dpr=1.0,
                    primary=i == 0,
                )
            )
        return result

    used: set[int] = set()
    for qi, screen in enumerate(qscreens):
        lx, ly, lw, lh, dpr, qname, primary = _qscreen_geometry(screen)
        match_idx: int | None = None
        # 1) exact device name match
        for mi, mon in enumerate(mss_monitors):
            if mi in used:
                continue
            if qname and _norm_name(qname) == _norm_name(str(mon.get("name", ""))):
                match_idx = mi
                break
        # 2) equal monitor count: order normally matches
        if match_idx is None and len(qscreens) == len(mss_monitors) and qi < len(mss_monitors) and qi not in used:
            match_idx = qi
        # 3) geometry closest to logical size * dpr
        if match_idx is None:
            target_w, target_h = lw * dpr, lh * dpr
            best_dist = 1e18
            for mi, mon in enumerate(mss_monitors):
                if mi in used:
                    continue
                dist = abs(mon["width"] - target_w) + abs(mon["height"] - target_h)
                if dist < best_dist:
                    best_dist = dist
                    match_idx = mi
        if match_idx is None:
            match_idx = min(qi, len(mss_monitors) - 1) if mss_monitors else 0
        used.add(match_idx)
        if mss_monitors:
            mon = mss_monitors[match_idx]
            left, top, width, height = int(mon["left"]), int(mon["top"]), int(mon["width"]), int(mon["height"])
            mname = str(mon.get("name", qname))
        else:  # pragma: no cover
            left, top, width, height = int(lx * dpr), int(ly * dpr), int(lw * dpr), int(lh * dpr)
            mname = qname
        label = f"Display {qi + 1}"
        if primary:
            label += " · Primary"
        label += f" — {width}×{height}"
        result.append(
            MonitorInfo(
                index=qi,
                name=mname,
                label=label,
                physical_left=left,
                physical_top=top,
                physical_width=width,
                physical_height=height,
                logical_left=lx,
                logical_top=ly,
                logical_width=lw,
                logical_height=lh,
                dpr=dpr,
                primary=primary,
            )
        )
    return result


def get_monitor(index: int) -> MonitorInfo:
    monitors = list_monitors()
    if not monitors:
        raise CaptureError("No monitors found")
    if index < 0 or index >= len(monitors):
        log.warning("Configured monitor %s not found, falling back to monitor 0", index)
        return monitors[0]
    return monitors[index]


def region_pixel_rect(monitor: MonitorInfo, region_norm: list[float] | tuple[float, ...]) -> tuple[int, int, int, int]:
    """Convert a normalised region to an absolute physical rectangle."""
    x, y, w, h = (float(v) for v in region_norm)
    x = min(max(x, 0.0), 1.0)
    y = min(max(y, 0.0), 1.0)
    w = min(max(w, 0.0), 1.0 - x)
    h = min(max(h, 0.0), 1.0 - y)
    left = monitor.physical_left + int(round(x * monitor.physical_width))
    top = monitor.physical_top + int(round(y * monitor.physical_height))
    width = int(round(w * monitor.physical_width))
    height = int(round(h * monitor.physical_height))
    if width < 32 or height < 32:
        raise CaptureError("Selected board region is too small")
    return left, top, width, height


class ScreenCapture:
    """Thread-affine MSS wrapper (create one instance per worker thread)."""

    def __init__(self) -> None:
        self._sct = None
        self._owner_thread: int | None = None

    def _ensure(self):
        tid = threading.get_ident()
        if self._sct is None or self._owner_thread != tid:
            if self._sct is not None:
                try:
                    self._sct.close()
                except Exception:
                    pass
            self._sct = _new_mss()
            self._owner_thread = tid
        return self._sct

    def grab_rect(self, left: int, top: int, width: int, height: int) -> np.ndarray:
        """Grab an absolute physical rectangle and return a contiguous BGR array."""
        if width < 2 or height < 2:
            raise CaptureError("Capture rectangle is empty")
        try:
            shot = self._ensure().grab({"left": int(left), "top": int(top), "width": int(width), "height": int(height)})
            bgra = np.asarray(shot, dtype=np.uint8)
            if bgra.ndim != 3 or bgra.shape[2] < 3:
                raise CaptureError("Capture backend returned an unexpected image format")
            return np.ascontiguousarray(bgra[:, :, :3])
        except CaptureError:
            raise
        except Exception as exc:
            self._reset()
            raise CaptureError(f"Screen capture failed: {exc}") from exc

    def grab_monitor(self, monitor: MonitorInfo) -> np.ndarray:
        return self.grab_rect(monitor.physical_left, monitor.physical_top, monitor.physical_width, monitor.physical_height)

    def grab_region(self, monitor: MonitorInfo, region_norm: list[float] | tuple[float, ...]) -> tuple[np.ndarray, tuple[int, int, int, int]]:
        rect = region_pixel_rect(monitor, region_norm)
        frame = self.grab_rect(*rect)
        return frame, rect

    def _reset(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
        self._sct = None
        self._owner_thread = None

    def close(self) -> None:
        self._reset()
