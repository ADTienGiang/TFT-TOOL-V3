"""Board positioning engine: fast mirror flip, decoy swap + countdown watcher, and comp deploy."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from ..config import ConfigManager
from ..data.comps import CompStore, TeamComp
from ..logger import get_logger
from ..platform.input import InputController
from ..platform.win32 import is_game_focused
from ..vision.board_vision import BOARD_COLS, BOARD_ROWS, compute_bench_slots, compute_board_grid, scan_board_occupancy
from ..vision.capture import ScreenCapture
from ..vision.reader import HudReader
from .state import BoardStateTracker

log = get_logger("board")


def compute_mirror_pairs(occupied_coords: set[tuple[int, int]]) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Pure planner returning minimal drag pairs to horizontally mirror the 4x7 board.

    In TFT, dragging a unit onto an occupied hex swaps both units in a single drag,
    and dragging an occupied hex onto an empty mirror hex moves it cleanly.
    The center column (col=3) maps to itself and needs zero moves.
    """
    moves: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for r in range(BOARD_ROWS):
        for c in range(BOARD_COLS // 2):  # cols 0, 1, 2
            mc = (BOARD_COLS - 1) - c      # cols 6, 5, 4
            left_occ = (r, c) in occupied_coords
            right_occ = (r, mc) in occupied_coords
            if left_occ and right_occ:
                moves.append(((r, c), (r, mc)))
            elif left_occ:
                moves.append(((r, c), (r, mc)))
            elif right_occ:
                moves.append(((r, mc), (r, c)))
    return moves


class BoardEngine:
    """Executes rapid board mirror flips, decoy last-second swaps, and comp deployment."""

    def __init__(
        self,
        config_mgr: ConfigManager,
        capture: ScreenCapture,
        reader: HudReader,
        inp: InputController,
        comp_store: CompStore,
        tracker: BoardStateTracker,
        action_lock: threading.RLock,
        on_status: Callable[[str, str], None] | None = None,
    ) -> None:
        self._cfg_mgr = config_mgr
        self._capture = capture
        self._reader = reader
        self._inp = inp
        self._comp_store = comp_store
        self._tracker = tracker
        self._action_lock = action_lock
        self._on_status = on_status

        self._watch_stop = threading.Event()
        self._watch_thread: threading.Thread | None = None
        self._decoy_armed_round: str | None = None

    def _emit(self, state: str, msg: str) -> None:
        if self._on_status:
            try:
                self._on_status(state, msg)
            except Exception:
                pass

    def _check_focus(self, cfg: dict[str, Any]) -> bool:
        if cfg.get("dry_run", False) or not cfg.get("require_game_focus", True):
            return True
        if not is_game_focused(cfg.get("game_window_titles", [])):
            log.warning("Bỏ qua thao tác bàn cờ: game chưa focus")
            self._emit("idle", "Game chưa focus")
            return False
        return True

    def flip_board(self, *, force_all: bool = False) -> dict[str, Any]:
        """Mirror the entire 4x7 board left-to-right using occupancy detection (or all non-center pairs)."""
        cfg = self._cfg_mgr.get()
        self._inp.dry_run = bool(cfg.get("dry_run", False))
        if not self._check_focus(cfg):
            return {"ok": False, "moved": 0, "reason": "Game chưa focus"}

        mon = self._capture.monitor
        space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        grid = compute_board_grid(space, cfg)
        drag_mode = str(cfg.get("timing", {}).get("drag_mode", "human"))
        verify = bool(cfg.get("timing", {}).get("drag_verify", True))

        with self._action_lock:
            frame = self._capture.grab()
            if force_all:
                occupied = {(r, c) for r in range(BOARD_ROWS) for c in range(BOARD_COLS // 2)}
            else:
                board_cells, _ = scan_board_occupancy(frame, space, cfg)
                occupied = {(cell.row, cell.col) for cell in board_cells if cell.occupied}

            moves = compute_mirror_pairs(occupied)
            if not moves:
                log.info("Board Flip: không phát hiện tướng ngoài cột giữa để đảo")
                self._emit("idle", "Đảo bài: không thấy tướng ngoài cột giữa")
                return {"ok": True, "moved": 0, "detected": len(occupied)}

            t0 = time.perf_counter()
            self._emit("board", f"Đang đảo bài ({len(moves)} lượt)...")
            for (r1, c1), (r2, c2) in moves:
                src = grid[r1][c1]
                dst = grid[r2][c2]
                self._inp.drag(src.screen_x, src.screen_y, dst.screen_x, dst.screen_y, mode=drag_mode)

            # Optional 1-pass verification for missed drags when using fastest mode
            retries = 0
            if verify and not force_all and not cfg.get("dry_run", False):
                time.sleep(0.06)
                after_frame = self._capture.grab()
                after_cells, _ = scan_board_occupancy(after_frame, space, cfg)
                after_occ = {(cell.row, cell.col) for cell in after_cells if cell.occupied}
                for (r1, c1), (r2, c2) in moves:
                    # Only retry clear one-way moves where source is still occupied and target is still empty
                    if (r1, c1) in after_occ and (r2, c2) not in after_occ and (r2, c2) not in occupied:
                        src = grid[r1][c1]
                        dst = grid[r2][c2]
                        self._inp.drag(src.screen_x, src.screen_y, dst.screen_x, dst.screen_y, mode="human")
                        retries += 1

            ms = int((time.perf_counter() - t0) * 1000)
            msg = f"Đã đảo bài {len(moves)} lượt ({ms}ms" + (f", bù {retries})" if retries else ")")
            log.info(msg)
            self._emit("idle", msg)
            return {"ok": True, "moved": len(moves), "retries": retries, "elapsed_ms": ms}

    def execute_decoy(self) -> dict[str, Any]:
        """Swap configured decoy hex pairs (e.g. carry left corner <-> right corner)."""
        cfg = self._cfg_mgr.get()
        self._inp.dry_run = bool(cfg.get("dry_run", False))
        if not self._check_focus(cfg):
            return {"ok": False, "swaps": 0, "reason": "Game chưa focus"}

        pairs = cfg.get("decoy", {}).get("pairs", [])
        if not pairs:
            return {"ok": False, "swaps": 0, "reason": "Chưa thiết lập cặp ô Decoy"}

        mon = self._capture.monitor
        space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        grid = compute_board_grid(space, cfg)
        drag_mode = str(cfg.get("timing", {}).get("drag_mode", "fastest"))

        with self._action_lock:
            self._emit("decoy", f"Đang đổi vị trí Decoy ({len(pairs)} cặp)...")
            swapped = 0
            for pair in pairs:
                if len(pair) != 2:
                    continue
                (r1, c1), (r2, c2) = pair
                if not (0 <= r1 < BOARD_ROWS and 0 <= c1 < BOARD_COLS and 0 <= r2 < BOARD_ROWS and 0 <= c2 < BOARD_COLS):
                    continue
                src = grid[int(r1)][int(c1)]
                dst = grid[int(r2)][int(c2)]
                self._inp.drag(src.screen_x, src.screen_y, dst.screen_x, dst.screen_y, mode=drag_mode)
                swapped += 1
            msg = f"Đã đổi vị trí Decoy ({swapped} cặp)"
            log.info(msg)
            self._emit("idle", msg)
            return {"ok": True, "swaps": swapped}

    def start_decoy_watcher(self) -> None:
        if self._watch_thread and self._watch_thread.is_alive():
            return
        self._watch_stop.clear()
        self._watch_thread = threading.Thread(target=self._decoy_watch_loop, name="DecoyWatcher", daemon=True)
        self._watch_thread.start()
        log.info("Decoy countdown watcher started")

    def stop_decoy_watcher(self) -> None:
        self._watch_stop.set()
        if self._watch_thread and self._watch_thread.is_alive():
            self._watch_thread.join(timeout=1.0)
        self._watch_thread = None

    def _decoy_watch_loop(self) -> None:
        while not self._watch_stop.is_set():
            cfg = self._cfg_mgr.get()
            decoy_cfg = cfg.get("decoy", {})
            finish_before = int(decoy_cfg.get("finish_before", 0))
            if not decoy_cfg.get("auto_watch", False) or finish_before <= 0:
                time.sleep(0.5)
                continue

            if cfg.get("require_game_focus", True) and not is_game_focused(cfg.get("game_window_titles", [])):
                time.sleep(0.4)
                continue

            mon = self._capture.monitor
            space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
            frame = self._capture.grab()
            timer = self._reader.read_timer(frame, space, cfg)
            stage = self._reader.read_stage(frame, space, cfg)
            self._tracker.update_hud(timer=timer, stage=stage)

            round_key = stage or "unknown"
            if timer is not None and timer > finish_before + 3:
                # Re-arm once a new planning phase timer appears
                self._decoy_armed_round = round_key
            elif timer is not None and 0 < timer <= finish_before and self._decoy_armed_round == round_key:
                log.info("Decoy auto-trigger @ stage %s, timer=%ds", round_key, timer)
                self._decoy_armed_round = None
                self.execute_decoy()
            time.sleep(0.20)

    def deploy_comp(self, comp_id: str | None = None) -> dict[str, Any]:
        """Deploy occupied bench units onto empty target hexes defined in the active TeamComp."""
        cfg = self._cfg_mgr.get()
        self._inp.dry_run = bool(cfg.get("dry_run", False))
        if not self._check_focus(cfg):
            return {"ok": False, "deployed": 0, "reason": "Game chưa focus"}

        cid = comp_id or cfg.get("strategy", {}).get("active_comp_id", "")
        comp: TeamComp | None = self._comp_store.get(cid) if cid else None
        if comp is None:
            return {"ok": False, "deployed": 0, "reason": "Chưa chọn đội hình đang dùng"}

        mon = self._capture.monitor
        space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        grid = compute_board_grid(space, cfg)
        bench = compute_bench_slots(space, cfg)
        drag_mode = str(cfg.get("timing", {}).get("drag_mode", "human"))

        with self._action_lock:
            frame = self._capture.grab()
            board_occ, bench_occ = scan_board_occupancy(frame, space, cfg)
            occupied_board = {(c.row, c.col) for c in board_occ if c.occupied}
            occupied_bench = [c.col for c in bench_occ if c.occupied]
            tracked_bench = self._tracker.bench_snapshot()

            # Build target hexes ordered by priority that are currently empty
            desired_units = sorted(comp.units, key=lambda u: (u.priority, u.row, u.col))
            deployed = 0
            used_bench: set[int] = set()

            for unit in desired_units:
                if (unit.row, unit.col) in occupied_board:
                    continue
                # First try matching by tracked bench name, else pick next visually occupied bench slot
                chosen_slot: int | None = None
                for idx, tracked_name in enumerate(tracked_bench):
                    if tracked_name == unit.champion and idx not in used_bench:
                        chosen_slot = idx
                        break
                if chosen_slot is None:
                    for idx in occupied_bench:
                        if idx not in used_bench:
                            chosen_slot = idx
                            break
                if chosen_slot is None:
                    break

                src = bench[chosen_slot]
                dst = grid[unit.row][unit.col]
                self._inp.drag(src.screen_x, src.screen_y, dst.screen_x, dst.screen_y, mode=drag_mode)
                self._tracker.record_deploy(chosen_slot, unit.row, unit.col)
                used_bench.add(chosen_slot)
                occupied_board.add((unit.row, unit.col))
                deployed += 1

            msg = f"Đã xếp {deployed} tướng theo đội hình {comp.name}"
            log.info(msg)
            self._emit("idle", msg)
            return {"ok": True, "deployed": deployed, "comp": comp.name}
