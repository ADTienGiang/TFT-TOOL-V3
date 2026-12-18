"""Bridge API exposed to both PyWebView JS and local HTTP JSON endpoints."""

from __future__ import annotations

import threading
from typing import Any

from ..data.ddragon import load_library
from ..data.recipes import export_recipes_for_ui
from ..engines.orchestrator import AppOrchestrator
from ..logger import get_ring_handler
from .calibrator import VisualCalibrator
from .overlay import GameOverlay


class DesktopAPI:
    def __init__(self, orch: AppOrchestrator, overlay: GameOverlay) -> None:
        self._orch = orch
        self._overlay = overlay
        self._calibrator = VisualCalibrator(
            orch.config_mgr,
            orch.capture,
            orch.reader,
            orch.item_rec,
            on_saved=lambda cfg: self._overlay.update_config(cfg),
        )

    # --- State & Config ---
    def get_bootstrap(self) -> dict[str, Any]:
        return {
            "config": self._orch.config_mgr.get(),
            "library": load_library("vi_vn"),
            "recipes": export_recipes_for_ui(),
            "comps": self._orch.comp_store.list_all(),
            "diagnostics": self._orch.get_diagnostics(),
            "live": self._orch.get_live_state(),
            "scout_reports": self._orch.scout.last_reports(),
        }

    def get_live_state(self) -> dict[str, Any]:
        return self._orch.get_live_state()

    def get_diagnostics(self) -> dict[str, Any]:
        return self._orch.get_diagnostics()

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cfg = self._orch.update_config(patch)
        self._overlay.update_config(cfg)
        return {"ok": True, "config": cfg}

    def set_targets(self, targets: dict[str, int]) -> dict[str, Any]:
        cfg = self._orch.config_mgr.replace_targets(targets, save=True)
        self._overlay.update_state(self._orch.get_live_state())
        return {"ok": True, "targets": cfg["targets"]}

    def set_bought_count(self, champion: str, count: int) -> dict[str, Any]:
        self._orch.tracker.set_bought_count(champion, count)
        st = self._orch.get_live_state()
        self._overlay.update_state(st)
        return {"ok": True, "live": st}

    def reset_match(self) -> dict[str, Any]:
        self._orch.tracker.reset_match()
        st = self._orch.get_live_state()
        self._overlay.update_state(st)
        return {"ok": True, "live": st}

    # --- Automation Actions ---
    def toggle_roll(self) -> dict[str, Any]:
        return self._orch.toggle_roll()

    def trigger_all_in(self) -> dict[str, Any]:
        return self._orch.trigger_all_in()

    def emergency_stop(self) -> dict[str, Any]:
        return self._orch.emergency_stop()

    def flip_board(self, force_all: bool = False) -> dict[str, Any]:
        return self._orch.board.flip_board(force_all=bool(force_all))

    def execute_decoy(self) -> dict[str, Any]:
        return self._orch.board.execute_decoy()

    def deploy_comp(self, comp_id: str = "") -> dict[str, Any]:
        return self._orch.board.deploy_comp(comp_id or None)

    def run_scout(self) -> dict[str, Any]:
        return self._orch.scout.run_scout()

    def get_scout_reports(self) -> list[dict[str, Any]]:
        return self._orch.scout.last_reports()

    # --- Items ---
    def scan_items(self, comp_id: str = "") -> dict[str, Any]:
        detected, plan = self._orch.equipper.scan_and_plan(comp_id or None)
        return {
            "ok": True,
            "detected": [d.to_dict() for d in detected],
            "plan": [
                {
                    "champion": s.target_champion,
                    "row": s.target_row,
                    "col": s.target_col,
                    "item_id": s.item_id,
                    "item_name": s.item_name,
                    "slot_indices": list(s.slot_indices),
                }
                for s in plan
            ],
        }

    def equip_items(self, comp_id: str = "") -> dict[str, Any]:
        return self._orch.equipper.equip_for_active_comp(comp_id or None)

    # --- Comps CRUD ---
    def list_comps(self) -> list[dict[str, Any]]:
        return self._orch.comp_store.list_all()

    def save_comp(self, comp_data: dict[str, Any]) -> dict[str, Any]:
        saved = self._orch.comp_store.upsert(comp_data)
        return {"ok": True, "comp": saved, "comps": self._orch.comp_store.list_all()}

    def delete_comp(self, comp_id: str) -> dict[str, Any]:
        ok = self._orch.comp_store.delete(comp_id)
        return {"ok": ok, "comps": self._orch.comp_store.list_all()}

    def apply_comp(self, comp_id: str) -> dict[str, Any]:
        res = self._orch.apply_comp_to_roll(comp_id)
        if res.get("ok"):
            self._overlay.update_state(self._orch.get_live_state())
        return res

    # --- Calibration & Library ---
    def test_ocr(self) -> dict[str, Any]:
        return self._orch.test_ocr_live()

    def auto_calibrate(self) -> dict[str, Any]:
        return self._orch.run_auto_calibrate()

    def reset_calibration(self) -> dict[str, Any]:
        cfg = self._orch.config_mgr.reset_calibration()
        return {"ok": True, "config": cfg}

    def open_visual_calibrator(self) -> dict[str, Any]:
        started = self._calibrator.open_async()
        return {"ok": started}

    def sync_season_data(self, lang: str = "vi_vn", download_icons: bool = True) -> dict[str, Any]:
        res = self._orch.sync_season_data(lang=lang, download_icons=bool(download_icons))
        return {
            **res,
            "library": load_library(lang),
            "config": self._orch.config_mgr.get(),
        }

    def clear_logs(self) -> dict[str, Any]:
        get_ring_handler().clear()
        return {"ok": True}
