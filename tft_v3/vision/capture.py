"""High-speed screen capture using DXGI (dxcam) with automatic MSS fallback."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

import cv2
import mss
import numpy as np

from ..config import Rect
from ..logger import get_logger
from ..platform.win32 import enable_dpi_awareness

log = get_logger("capture")


@dataclass(frozen=True, slots=True)
class MonitorInfo:
    index: int  # 1-based MSS monitor index
    left: int
    top: int
    width: int
    height: int
    is_primary: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
            "is_primary": self.is_primary,
        }


def list_monitors() -> list[MonitorInfo]:
    enable_dpi_awareness()
    out: list[MonitorInfo] = []
    with mss.MSS() as sct:
        # sct.monitors[0] is the virtual bounding box; 1..N are physical displays
        for idx, m in enumerate(sct.monitors[1:], start=1):
            is_primary = (m["left"] == 0 and m["top"] == 0)
            out.append(
                MonitorInfo(
                    index=idx,
                    left=int(m["left"]),
                    top=int(m["top"]),
                    width=int(m["width"]),
                    height=int(m["height"]),
                    is_primary=is_primary,
                )
            )
    if out and not any(m.is_primary for m in out):
        first = out[0]
        out[0] = MonitorInfo(first.index, first.left, first.top, first.width, first.height, True)
    return out


def select_monitor(monitor_setting: str | int = "auto") -> MonitorInfo:
    mons = list_monitors()
    if not mons:
        return MonitorInfo(index=1, left=0, top=0, width=1920, height=1080, is_primary=True)
    if isinstance(monitor_setting, int) or (isinstance(monitor_setting, str) and monitor_setting.isdigit()):
        idx = int(monitor_setting)
        for m in mons:
            if m.index == idx:
                return m
    for m in mons:
        if m.is_primary:
            return m
    return mons[0]


class ScreenCapture:
    """Thread-safe screen grabber preferring DXGI Desktop Duplication, falling back to MSS."""

    def __init__(self, monitor_setting: str | int = "auto", prefer_dxgi: bool = True) -> None:
        enable_dpi_awareness()
        self._lock = threading.Lock()
        self._monitor = select_monitor(monitor_setting)
        self._prefer_dxgi = prefer_dxgi
        self._dxcam_inst: Any = None
        self._backend = "mss"
        self._last_frame: np.ndarray | None = None
        self._init_dxgi()

    @property
    def monitor(self) -> MonitorInfo:
        return self._monitor

    @property
    def backend(self) -> str:
        return self._backend

    def set_monitor(self, monitor_setting: str | int) -> MonitorInfo:
        with self._lock:
            self._release_dxgi()
            self._monitor = select_monitor(monitor_setting)
            self._last_frame = None
            self._init_dxgi()
            return self._monitor

    def _init_dxgi(self) -> None:
        if not self._prefer_dxgi:
            self._backend = "mss"
            return
        try:
            import dxcam  # type: ignore

            output_idx = max(0, self._monitor.index - 1)
            cam = dxcam.create(output_idx=output_idx, output_color="BGR")
            if cam is not None:
                self._dxcam_inst = cam
                self._backend = "dxgi"
                log.info("Capture backend: DXGI (monitor #%d %dx%d)", self._monitor.index, self._monitor.width, self._monitor.height)
                return
        except Exception as e:
            log.warning("DXGI init unavailable, using MSS fallback: %s", e)
        self._dxcam_inst = None
        self._backend = "mss"

    def _release_dxgi(self) -> None:
        cam = self._dxcam_inst
        self._dxcam_inst = None
        if cam is None:
            return
        try:
            # dxcam 0.3.0 calls manual .Release() before setting comtypes pointers to None,
            # which triggers a COM double-release access violation in comtypes.__del__.
            # Dropping the comtypes references once lets __del__ invoke IUnknown::Release cleanly.
            cam._is_released = True
            try:
                cam.stop()
            except Exception:
                pass
            dup = getattr(cam, "_duplicator", None)
            if dup is not None:
                try:
                    dup.release_frame()
                except Exception:
                    pass
                if hasattr(dup, "duplicator"):
                    dup.duplicator = None
            surf = getattr(cam, "_stagesurf", None)
            if surf is not None:
                surf.width = 0
                surf.height = 0
                surf.interface = None
                surf.texture = None
        except Exception:
            pass

    def close(self) -> None:
        with self._lock:
            self._release_dxgi()

    def _grab_mss(self) -> np.ndarray:
        mon = {
            "left": self._monitor.left,
            "top": self._monitor.top,
            "width": self._monitor.width,
            "height": self._monitor.height,
        }
        with mss.MSS() as sct:
            raw = sct.grab(mon)
            bgra = np.asarray(raw, dtype=np.uint8)
            return np.ascontiguousarray(bgra[:, :, :3])

    def grab(self) -> np.ndarray:
        """Capture full monitor frame in BGR uint8 layout."""
        with self._lock:
            if self._dxcam_inst is not None:
                try:
                    frame = self._dxcam_inst.grab()
                    if frame is not None and frame.size > 0:
                        self._last_frame = frame
                        return frame.copy()
                    # DXGI returns None if desktop did not present a new frame since last grab
                    if self._last_frame is not None:
                        return self._last_frame.copy()
                except Exception as e:
                    log.warning("DXGI grab error (%s), switching to MSS", e)
                    self._release_dxgi()
                    self._backend = "mss"

            frame = self._grab_mss()
            self._last_frame = frame
            return frame.copy()

    def grab_region(self, rect_local: Rect) -> np.ndarray:
        frame = self.grab()
        return crop_frame(frame, rect_local)


def crop_frame(frame: np.ndarray, rect: Rect) -> np.ndarray:
    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, rect.x))
    y1 = max(0, min(h - 1, rect.y))
    x2 = max(x1 + 1, min(w, rect.x + rect.w))
    y2 = max(y1 + 1, min(h, rect.y + rect.h))
    return frame[y1:y2, x1:x2]


def mean_abs_diff(a: np.ndarray | None, b: np.ndarray | None) -> float:
    """Normalized [0..255] mean absolute pixel difference between two equal-sized crops."""
    if a is None or b is None or a.shape != b.shape or a.size == 0:
        return 255.0
    diff = cv2.absdiff(a, b)
    return float(np.mean(diff))
