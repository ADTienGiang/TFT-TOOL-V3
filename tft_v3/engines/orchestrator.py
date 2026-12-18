"""Central application orchestrator tying together config, capture, OCR, engines, hotkeys, and overlay."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from ..config import ConfigManager
from ..data.comps import CompStore
from ..data.ddragon import extract_champion_costs, load_library, sync_from_ddragon
from ..logger import get_logger, get_ring_handler
from ..platform.hotkeys import HotkeyManager
from ..platform.input import InputController
from ..platform.win32 import enable_dpi_awareness, get_foreground_title, is_game_focused
from ..vision.autocalib import auto_tune_hud_shift, evaluate_calibration
from ..vision.capture import ScreenCapture, list_monitors
from ..vision.items import ItemBarRecognizer
from ..vision.ocr import OCREngine
from ..vision.reader import HudReader
from .board import BoardEngine
from .equipper import ItemEquipEngine
from .roller import AutoRollEngine
from .scout import ScoutEngine
from .state import BoardStateTracker

log = get_logger("orchestrator")


class AppOrchestrator:
    def __init__(self) -> None:
        enable_dpi_awareness()
        self.config_mgr = ConfigManager()
        cfg = self.config_mgr.get()

        self.action_lock = threading.RLock()
        self.capture = ScreenCapture(monitor_setting=cfg.get("monitor", "auto"), prefer_dxgi=True)
        self.ocr = OCREngine(
            tesseract_cmd=str(cfg.get("ocr", {}).get("tesseract_cmd", "auto")),
            prefer_native_dll=bool(cfg.get("ocr", {}).get("prefer_native_dll", True)),
        )
        self.reader = HudReader(
            ocr=self.ocr,
            champions=cfg.get("champions", {}),
            match_threshold=float(cfg.get("ocr", {}).get("match_threshold", 78)),
        )
        self.item_rec = ItemBarRecognizer()
        self.inp = InputController(dry_run=bool(cfg.get("dry_run", False)))
        self.comp_store = CompStore()
        self.tracker = BoardStateTracker()
        self.hotkeys = HotkeyManager()

        self._status_lock = threading.Lock()
        self._state = "idle"
        self._status_msg = "Sẵn sàng"
        self._overlay_cb: Callable[[dict[str, Any]], None] | None = None

        self.roller = AutoRollEngine(
            self.config_mgr,
            self.capture,
            self.reader,
            self.inp,
            self.tracker,
            self.action_lock,
            on_status=self._on_engine_status,
        )
        self.board = BoardEngine(
            self.config_mgr,
            self.capture,
            self.reader,
            self.inp,
            self.comp_store,
            self.tracker,
            self.action_lock,
            on_status=self._on_engine_status,
        )
        self.scout = ScoutEngine(
            self.config_mgr,
            self.capture,
            self.inp,
            self.action_lock,
            on_status=self._on_engine_status,
        )
        self.equipper = ItemEquipEngine(
            self.config_mgr,
            self.capture,
            self.item_rec,
            self.comp_store,
            self.inp,
            self.action_lock,
            on_status=self._on_engine_status,
        )

        self._hud_stop = threading.Event()
        self._hud_thread: threading.Thread | None = None

        self._bind_hotkeys()
        self.hotkeys.start()
        self.board.start_decoy_watcher()
        self._start_hud_monitor()

    def _start_hud_monitor(self) -> None:
        if self._hud_thread and self._hud_thread.is_alive():
            return
        self._hud_stop.clear()
        self._hud_thread = threading.Thread(target=self._hud_monitor_loop, name="LiveHudMonitor", daemon=True)
        self._hud_thread.start()

    def _hud_monitor_loop(self) -> None:
        """Keep Overlay & UI gold/level/stage fresh while idle in-game without stealing input."""
        while not self._hud_stop.wait(0.8):
            if self.roller.is_running:
                continue
            try:
                cfg = self.config_mgr.get()
                if not is_game_focused(cfg.get("game_window_titles", [])):
                    continue
                mon = self.capture.monitor
                space = self.config_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
                frame = self.capture.grab()
                gold = self.reader.read_gold(frame, space, cfg)
                level = self.reader.read_level(frame, space, cfg)
                stage = self.reader.read_stage(frame, space, cfg)
                if gold is not None or level is not None or stage is not None:
                    self.tracker.update_hud(gold=gold, level=level, stage=stage)
                    if self._overlay_cb:
                        self._overlay_cb(self.get_live_state())
            except Exception:
                pass

    def set_overlay_callback(self, cb: Callable[[dict[str, Any]], None] | None) -> None:
        self._overlay_cb = cb

    def _on_engine_status(self, state: str, msg: str) -> None:
        with self._status_lock:
            self._state = state
            self._status_msg = msg
        if self._overlay_cb:
            try:
                self._overlay_cb(self.get_live_state())
            except Exception:
                pass

    def _bind_hotkeys(self) -> None:
        keys = self.config_mgr.get().get("keys", {})
        self.hotkeys.clear()
        bindings = {
            "toggle_roll": (keys.get("toggle_roll", "f3"), self.toggle_roll),
            "all_in": (keys.get("all_in", "f4"), self.trigger_all_in),
            "board_flip": (keys.get("board_flip", "f5"), lambda: self.board.flip_board()),
            "decoy": (keys.get("decoy", "f6"), lambda: self.board.execute_decoy()),
            "scout": (keys.get("scout", "f7"), lambda: self.scout.run_scout()),
            "item_equip": (keys.get("item_equip", "f8"), lambda: self.equipper.equip_for_active_comp()),
            "deploy_comp": (keys.get("deploy_comp", "f9"), lambda: self.board.deploy_comp()),
            "kill": (keys.get("kill", "f12"), self.emergency_stop),
        }
        for name, (spec, fn) in bindings.items():
            if spec:
                self.hotkeys.register(name, str(spec), fn)
        log.info("Hotkeys active: %s", {k: v[0] for k, v in bindings.items()})

    def toggle_roll(self) -> dict[str, Any]:
        if self.roller.is_running:
            self.roller.stop("Đã tắt bằng hotkey/UI")
            return {"running": False, "status": self.roller.status_text}
        ok = self.roller.start(all_in=False)
        return {"running": ok, "status": self.roller.status_text}

    def trigger_all_in(self) -> dict[str, Any]:
        ok = self.roller.start(all_in=True)
        return {"running": ok, "status": self.roller.status_text}

    def emergency_stop(self) -> dict[str, Any]:
        self.roller.stop("DỪNG KHẨN CẤP (F12)")
        self.scout.stop()
        self.inp.release_all()
        self._on_engine_status("idle", "DỪNG KHẨN CẤP (F12)")
        return {"ok": True}

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        old_mon = self.config_mgr.get().get("monitor")
        updated = self.config_mgr.update(patch, save=True)
        self.inp.dry_run = bool(updated.get("dry_run", False))
        self.reader.update_champions(
            updated.get("champions", {}),
            float(updated.get("ocr", {}).get("match_threshold", 78)),
        )
        if patch.get("monitor") is not None and updated.get("monitor") != old_mon:
            self.capture.set_monitor(updated.get("monitor", "auto"))
        if "keys" in patch:
            self._bind_hotkeys()
        return updated

    def apply_comp_to_roll(self, comp_id: str) -> dict[str, Any]:
        comp = self.comp_store.get(comp_id)
        if comp is None:
            return {"ok": False, "error": "Không tìm thấy đội hình"}
        targets = comp.to_targets()
        self.config_mgr.replace_targets(targets, save=True)
        updated = self.config_mgr.update(
            {
                "strategy": {
                    "active_comp_id": comp.id,
                    "econ": comp.econ if comp.econ in ("fixed", "slow_roll", "all_in") else "fixed",
                    "min_gold": comp.min_gold,
                    "level_to": comp.target_level,
                }
            },
            save=True,
        )
        log.info("Applied comp '%s' -> %d target champions", comp.name, len(targets))
        return {"ok": True, "config": updated, "comp": comp.to_dict()}

    def test_ocr_live(self) -> dict[str, Any]:
        cfg = self.config_mgr.get()
        mon = self.capture.monitor
        space = self.config_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        frame = self.capture.grab()
        res = evaluate_calibration(frame, space, cfg, self.reader, self.item_rec)
        self.tracker.update_hud(
            gold=res.gold,
            level=res.level,
            stage=res.stage,
            timer=res.timer,
            slots=res.slots,
        )
        return res.to_dict()

    def run_auto_calibrate(self) -> dict[str, Any]:
        cfg = self.config_mgr.get()
        mon = self.capture.monitor
        space = self.config_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
        frame = self.capture.grab()
        res, tuned_cfg = auto_tune_hud_shift(frame, space, cfg, self.reader, self.item_rec)
        if res.suggested_shift_x != 0 and res.score >= 30:
            self.config_mgr.update(
                {
                    "regions": tuned_cfg["regions"],
                    "click_points": tuned_cfg["click_points"],
                },
                save=True,
            )
            log.info("Auto-calibrate applied shift_x=%d (score=%d)", res.suggested_shift_x, res.score)
        return res.to_dict()

    def sync_season_data(self, lang: str = "vi_vn", download_icons: bool = True) -> dict[str, Any]:
        lib = sync_from_ddragon(lang=lang, download_icons=download_icons)
        champ_costs = extract_champion_costs(lib)
        if champ_costs:
            self.config_mgr.update({"champions": champ_costs}, save=True)
            self.reader.update_champions(champ_costs, float(self.config_mgr.get()["ocr"]["match_threshold"]))
        self.item_rec.reload_templates()
        return {
            "ok": True,
            "version": lib.get("version"),
            "set": lib.get("set"),
            "champions": len(lib.get("champions", [])),
            "items": len(lib.get("items", [])),
            "traits": len(lib.get("traits", [])),
            "augments": len(lib.get("augments", [])),
        }

    def get_diagnostics(self) -> dict[str, Any]:
        mon = self.capture.monitor
        return {
            "capture_backend": self.capture.backend,
            "ocr_backend": self.ocr.backend,
            "ocr_version": self.ocr.version,
            "ocr_ready": self.ocr.is_ready,
            "item_templates_loaded": self.item_rec.template_count,
            "active_monitor": mon.to_dict(),
            "monitors": [m.to_dict() for m in list_monitors()],
            "foreground_window": get_foreground_title(),
            "dry_run": bool(self.config_mgr.get().get("dry_run", False)),
        }

    def get_live_state(self) -> dict[str, Any]:
        cfg = self.config_mgr.get()
        with self._status_lock:
            state = self._state
            status_msg = self._status_msg
        snap = self.tracker.snapshot(cfg.get("targets", {}))
        return {
            "state": state,
            "status_text": status_msg,
            "rolling": self.roller.is_running,
            "all_in": self.roller.all_in_mode,
            "dry_run": bool(cfg.get("dry_run", False)),
            "econ": cfg.get("strategy", {}).get("econ", "fixed"),
            "min_gold": cfg.get("strategy", {}).get("min_gold", 10),
            "active_comp_id": cfg.get("strategy", {}).get("active_comp_id", ""),
            "tracker": snap,
            "logs": get_ring_handler().recent(80),
            "ts": time.time(),
        }

    def shutdown(self) -> None:
        log.info("Shutting down AppOrchestrator...")
        self._hud_stop.set()
        if self._hud_thread and self._hud_thread.is_alive():
            self._hud_thread.join(timeout=1.2)
        self.roller.stop("Thoát ứng dụng")
        self.board.stop_decoy_watcher()
        self.scout.stop()
        self.hotkeys.stop()
        self.inp.release_all()
        self.capture.close()
        self.ocr.close()
