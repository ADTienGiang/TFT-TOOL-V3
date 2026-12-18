"""Fast opponent scout engine: clicks right-hand player strip, captures boards, detects carry side."""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

import cv2
import numpy as np

from ..config import ConfigManager, Rect, ScreenSpace
from ..logger import get_logger
from ..paths import scout_dir
from ..platform.input import InputController
from ..platform.win32 import is_game_focused
from ..vision.board_vision import scan_board_occupancy
from ..vision.capture import ScreenCapture, crop_frame

log = get_logger("scout")


@dataclass(frozen=True, slots=True)
class ScoutReportItem:
    slot: int
    image_file: str
    total_units: int
    left_units: int
    right_units: int
    backline_bias: str  # "Trái" | "Phải" | "Cân bằng" | "Trống"
    ts: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_scout_points(space: ScreenSpace, cfg: dict[str, Any]) -> list[tuple[int, int]]:
    """Compute click centers for the N opponents along the right-hand scout band."""
    sc = cfg.get("scout", {})
    band = sc.get("band", [1829, 132, 24, 720])
    slots = max(1, min(8, int(sc.get("slots", 7))))
    bx, by, bw, bh = [float(v) for v in band]
    cx = bx + bw / 2.0
    step = bh / float(slots)
    pts: list[tuple[int, int]] = []
    for i in range(slots):
        cy = by + (i + 0.5) * step
        pts.append(space.point((cx, cy)))
    return pts


def summarize_board_bias(occupied_coords: list[tuple[int, int]]) -> tuple[int, int, str]:
    left = sum(1 for _, c in occupied_coords if c <= 2)
    right = sum(1 for _, c in occupied_coords if c >= 4)
    back_left = sum(1 for r, c in occupied_coords if r >= 2 and c <= 2)
    back_right = sum(1 for r, c in occupied_coords if r >= 2 and c >= 4)
    if not occupied_coords:
        return (0, 0, "Trống")
    if back_left > back_right:
        return (left, right, "Trái")
    if back_right > back_left:
        return (left, right, "Phải")
    if left > right:
        return (left, right, "Trái")
    if right > left:
        return (left, right, "Phải")
    return (left, right, "Cân bằng")


class ScoutEngine:
    """Scans all opponent boards rapidly and stores snapshots for instant review."""

    def __init__(
        self,
        config_mgr: ConfigManager,
        capture: ScreenCapture,
        inp: InputController,
        action_lock: threading.RLock,
        on_status: Callable[[str, str], None] | None = None,
    ) -> None:
        self._cfg_mgr = config_mgr
        self._capture = capture
        self._inp = inp
        self._action_lock = action_lock
        self._on_status = on_status
        self._stop_evt = threading.Event()
        self._reports: list[ScoutReportItem] = []
        self._lock = threading.Lock()

    def last_reports(self) -> list[dict[str, Any]]:
        with self._lock:
            return [r.to_dict() for r in self._reports]

    def stop(self) -> None:
        self._stop_evt.set()

    def _emit(self, state: str, msg: str) -> None:
        if self._on_status:
            try:
                self._on_status(state, msg)
            except Exception:
                pass

    def run_scout(self) -> dict[str, Any]:
        cfg = self._cfg_mgr.get()
        self._inp.dry_run = bool(cfg.get("dry_run", False))
        if not cfg.get("dry_run", False) and cfg.get("require_game_focus", True):
            if not is_game_focused(cfg.get("game_window_titles", [])):
                return {"ok": False, "reports": [], "reason": "Game chưa focus"}

        self._stop_evt.clear()
        mon = self._capture.monitor
        space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        pts = compute_scout_points(space, cfg)
        sc = cfg.get("scout", {})
        dwell = max(0.08, float(sc.get("dwell_sec", 0.24)))
        save_img = bool(sc.get("capture_screenshots", True))
        home_key = str(cfg.get("keys", {}).get("home", "space"))

        board_crop_rect = space.rect_local([340, 210, 1240, 620])
        out_dir = scout_dir()
        reports: list[ScoutReportItem] = []

        with self._action_lock:
            self._emit("scouting", f"Đang Scout {len(pts)} nhà...")
            for idx, (sx, sy) in enumerate(pts, start=1):
                if self._stop_evt.is_set():
                    break
                self._inp.click(sx, sy, settle=0.005, hover=0.012, hold=0.018, after=0.005)
                time.sleep(dwell)
                frame = self._capture.grab()
                board_occ, _ = scan_board_occupancy(frame, space, cfg)
                coords = [(c.row, c.col) for c in board_occ if c.occupied]
                left_n, right_n, bias = summarize_board_bias(coords)

                fname = f"opponent_{idx}.jpg"
                if save_img:
                    crop = crop_frame(frame, board_crop_rect)
                    thumb = cv2.resize(crop, (620, 310), interpolation=cv2.INTER_AREA)
                    cv2.imwrite(str(out_dir / fname), thumb, [cv2.IMWRITE_JPEG_QUALITY, 78])

                reports.append(
                    ScoutReportItem(
                        slot=idx,
                        image_file=fname if save_img else "",
                        total_units=len(coords),
                        left_units=left_n,
                        right_units=right_n,
                        backline_bias=bias,
                        ts=time.time(),
                    )
                )

            if sc.get("return_home", True) and not self._stop_evt.is_set():
                self._inp.press_key(home_key)

        with self._lock:
            self._reports = reports

        msg = f"Scout xong {len(reports)} nhà"
        log.info(msg)
        self._emit("idle", msg)
        return {"ok": True, "reports": [r.to_dict() for r in reports]}
