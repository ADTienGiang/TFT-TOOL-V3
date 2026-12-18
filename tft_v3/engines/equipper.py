"""Auto item recognition, crafting planner, and drag-and-drop item equipper."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from ..config import ConfigManager
from ..data.comps import CompStore
from ..data.recipes import CraftStep, plan_item_crafts
from ..logger import get_logger
from ..platform.input import InputController
from ..platform.win32 import is_game_focused
from ..vision.board_vision import compute_board_grid
from ..vision.capture import ScreenCapture
from ..vision.items import DetectedItemSlot, ItemBarRecognizer

log = get_logger("equipper")


class ItemEquipEngine:
    """Scans left item bar, computes craft plan for active comp, and equips items onto target hexes."""

    def __init__(
        self,
        config_mgr: ConfigManager,
        capture: ScreenCapture,
        item_rec: ItemBarRecognizer,
        comp_store: CompStore,
        inp: InputController,
        action_lock: threading.RLock,
        on_status: Callable[[str, str], None] | None = None,
    ) -> None:
        self._cfg_mgr = config_mgr
        self._capture = capture
        self._item_rec = item_rec
        self._comp_store = comp_store
        self._inp = inp
        self._action_lock = action_lock
        self._on_status = on_status

    def _emit(self, state: str, msg: str) -> None:
        if self._on_status:
            try:
                self._on_status(state, msg)
            except Exception:
                pass

    def scan_and_plan(self, comp_id: str | None = None) -> tuple[list[DetectedItemSlot], list[CraftStep]]:
        cfg = self._cfg_mgr.get()
        mon = self._capture.monitor
        space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        frame = self._capture.grab()
        detected = self._item_rec.scan_items(frame, space, cfg)

        cid = comp_id or cfg.get("strategy", {}).get("active_comp_id", "")
        comp = self._comp_store.get(cid) if cid else None
        desires = comp.item_desires() if comp else []

        slot_pairs = [(d.slot_index, d.item_id) for d in detected]
        plan = plan_item_crafts(slot_pairs, desires)
        return detected, plan

    def equip_for_active_comp(self, comp_id: str | None = None, *, max_items: int = 6) -> dict[str, Any]:
        cfg = self._cfg_mgr.get()
        self._inp.dry_run = bool(cfg.get("dry_run", False))
        if not cfg.get("dry_run", False) and cfg.get("require_game_focus", True):
            if not is_game_focused(cfg.get("game_window_titles", [])):
                return {"ok": False, "equipped": [], "reason": "Game chưa focus"}

        cid = comp_id or cfg.get("strategy", {}).get("active_comp_id", "")
        comp = self._comp_store.get(cid) if cid else None
        if comp is None:
            return {"ok": False, "equipped": [], "reason": "Chưa chọn đội hình để lắp đồ"}

        mon = self._capture.monitor
        space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        grid = compute_board_grid(space, cfg)
        equipped_log: list[dict[str, Any]] = []
        used_desires: set[tuple[str, int, int, str]] = set()

        with self._action_lock:
            self._emit("equipping", "Đang quét cột trang bị...")
            for _ in range(max_items):
                frame = self._capture.grab()
                detected = self._item_rec.scan_items(frame, space, cfg)
                if not detected:
                    break

                slot_lookup = {d.slot_index: d for d in detected}
                # Filter out items we already equipped in this burst
                filtered_desires: list[tuple[str, int, int, list[str]]] = []
                for champ, r, c, items in comp.item_desires():
                    rem = [it for it in items if (champ, r, c, it) not in used_desires]
                    if rem:
                        filtered_desires.append((champ, r, c, rem))

                plan = plan_item_crafts([(d.slot_index, d.item_id) for d in detected], filtered_desires)
                if not plan:
                    break

                step = plan[0]
                dst = grid[step.target_row][step.target_col]
                self._emit("equipping", f"Lắp {step.item_name} -> {step.target_champion}")

                # Drag components in descending slot index order so removing the lower slot
                # never shifts the upper slot's index before the second drag!
                ordered_slots = sorted(step.slot_indices, reverse=True)
                for s_idx in ordered_slots:
                    det = slot_lookup.get(s_idx)
                    if det is None:
                        continue
                    self._inp.drag(det.screen_x, det.screen_y, dst.screen_x, dst.screen_y, mode="human")
                    time.sleep(0.14)

                used_desires.add((step.target_champion, step.target_row, step.target_col, step.item_id))
                equipped_log.append(
                    {
                        "champion": step.target_champion,
                        "row": step.target_row,
                        "col": step.target_col,
                        "item_id": step.item_id,
                        "item_name": step.item_name,
                        "slots_used": list(step.slot_indices),
                    }
                )
                log.info("Đã lắp %s cho %s tại (%d, %d)", step.item_name, step.target_champion, step.target_row, step.target_col)
                if cfg.get("dry_run", False):
                    # In dry_run the screen doesn't change, so execute only planned steps without re-looping identically
                    break
                time.sleep(0.22)

        msg = f"Đã lắp {len(equipped_log)} trang bị" if equipped_log else "Không có món ghép phù hợp trên cột đồ"
        self._emit("idle", msg)
        return {"ok": True, "equipped": equipped_log, "message": msg}
