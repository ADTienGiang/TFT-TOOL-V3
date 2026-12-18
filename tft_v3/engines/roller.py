"""Auto-Roll & Auto-Buy engine supporting Fixed Econ, Slow Roll, All-In, Level-To, and Roll Gates."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..config import ConfigManager
from ..logger import get_logger
from ..platform.input import InputController
from ..platform.win32 import is_game_focused
from ..vision.capture import ScreenCapture, crop_frame
from ..vision.reader import HudReader, ShopSlotRead, _is_slot_empty
from .state import BoardStateTracker

log = get_logger("roller")


@dataclass(frozen=True, slots=True)
class RollDecision:
    action: str  # "buy" | "level" | "roll" | "wait" | "stop"
    slot_indices: tuple[int, ...] = ()
    reason: str = ""


def effective_min_gold(strategy: dict[str, Any], force_all_in: bool = False) -> int:
    if force_all_in or strategy.get("econ") == "all_in":
        return 0
    if strategy.get("econ") == "slow_roll":
        return max(int(strategy.get("min_gold", 0)), int(strategy.get("interest_cap", 50)))
    return max(0, int(strategy.get("min_gold", 10)))


def roll_gate_blocks(
    level: int | None,
    remaining_targets: dict[str, int],
    champions: dict[str, int],
    roll_gate: dict[str, Any],
) -> tuple[bool, str]:
    """Return True if all remaining target champions are gated above current player level."""
    if not roll_gate or level is None or not remaining_targets:
        return (False, "")
    unlocked_any = False
    lowest_needed_lvl = 99
    for champ in remaining_targets:
        cost = int(champions.get(champ, 1))
        gate_lvl = int(roll_gate.get(str(cost), roll_gate.get(cost, 0)) or 0)
        if gate_lvl <= level:
            unlocked_any = True
            break
        lowest_needed_lvl = min(lowest_needed_lvl, gate_lvl)
    if not unlocked_any:
        return (True, f"Chờ cấp {lowest_needed_lvl} mới roll (roll_gate)")
    return (False, "")


def decide_roll_step(
    *,
    gold: int | None,
    level: int | None,
    slots: list[ShopSlotRead],
    remaining_targets: dict[str, int],
    champions: dict[str, int],
    strategy: dict[str, Any],
    rolls_done: int,
    force_all_in: bool = False,
) -> RollDecision:
    """Pure decision kernel — testable without a running game."""
    if not remaining_targets:
        return RollDecision("stop", reason="Đã mua đủ toàn bộ tướng mục tiêu")

    # 1. Check current shop for any target champion we can afford (or buy if gold unreadable? no, need gold check if known)
    want_counts = dict(remaining_targets)
    buy_slots: list[int] = []
    sim_gold = gold if gold is not None else 999

    for slot in slots:
        if slot.empty or not slot.champion:
            continue
        need = want_counts.get(slot.champion, 0)
        if need <= 0:
            continue
        cost = slot.cost or int(champions.get(slot.champion, 1))
        if cost <= sim_gold:
            buy_slots.append(slot.index)
            want_counts[slot.champion] = need - 1
            sim_gold -= cost

    if buy_slots:
        return RollDecision("buy", slot_indices=tuple(buy_slots), reason=f"Mua {len(buy_slots)} tướng mục tiêu")

    if gold is None:
        return RollDecision("wait", reason="Chưa đọc được vàng")

    max_rolls = int(strategy.get("max_rolls", 120))
    if rolls_done >= max_rolls:
        return RollDecision("stop", reason=f"Đạt giới hạn {max_rolls} lần roll")

    floor_gold = effective_min_gold(strategy, force_all_in=force_all_in)

    # 2. Level up before rolling if level_to is configured
    level_to = int(strategy.get("level_to", 0))
    if level_to > 0 and level is not None and level < level_to:
        if gold - 4 >= floor_gold and gold >= 4:
            return RollDecision("level", reason=f"Lên cấp {level} -> {level_to}")
        return RollDecision("wait", reason=f"Tích vàng lên cấp {level_to} (hiện {gold}g / sàn {floor_gold}g)")

    # 3. Respect roll_gate if not forced all-in
    if not force_all_in:
        blocked, msg = roll_gate_blocks(level, remaining_targets, champions, strategy.get("roll_gate", {}))
        if blocked:
            return RollDecision("wait", reason=msg)

    # 4. Roll if remaining gold after paying 2g respects econ floor
    if gold >= 2 and (gold - 2) >= floor_gold:
        return RollDecision("roll", reason=f"Roll ({gold}g, sàn {floor_gold}g)")

    if force_all_in or strategy.get("econ") == "all_in":
        return RollDecision("stop", reason=f"Hết vàng All-in ({gold}g)")

    return RollDecision("wait", reason=f"Giữ kinh tế ({gold}g <= sàn {floor_gold}g)")


class AutoRollEngine:
    """Background worker executing shop OCR, target purchases, leveling, and rolling."""

    def __init__(
        self,
        config_mgr: ConfigManager,
        capture: ScreenCapture,
        reader: HudReader,
        inp: InputController,
        tracker: BoardStateTracker,
        action_lock: threading.RLock,
        on_status: Callable[[str, str], None] | None = None,
    ) -> None:
        self._cfg_mgr = config_mgr
        self._capture = capture
        self._reader = reader
        self._inp = inp
        self._tracker = tracker
        self._action_lock = action_lock
        self._on_status = on_status

        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False
        self._all_in_mode = False
        self._status_text = "Sẵn sàng"
        self._session_rolls = 0

    @property
    def is_running(self) -> bool:
        return self._running and self._thread is not None and self._thread.is_alive()

    @property
    def all_in_mode(self) -> bool:
        return self._all_in_mode

    @property
    def status_text(self) -> str:
        return self._status_text

    def _set_status(self, state: str, text: str) -> None:
        self._status_text = text
        if self._on_status:
            try:
                self._on_status(state, text)
            except Exception:
                pass

    def start(self, *, all_in: bool = False) -> bool:
        if self.is_running:
            if all_in and not self._all_in_mode:
                self._all_in_mode = True
                log.info("AutoRoll switched to ALL-IN mode")
                self._set_status("all_in", "Đang ALL-IN...")
            return True

        cfg = self._cfg_mgr.get()
        targets = cfg.get("targets", {})
        if not targets:
            log.warning("Chưa chọn tướng mục tiêu nào để Auto Roll.")
            self._set_status("idle", "Chưa chọn tướng mục tiêu")
            return False

        self._all_in_mode = all_in
        self._session_rolls = 0
        self._stop_evt.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, name="AutoRollLoop", daemon=True)
        self._thread.start()
        mode_lbl = "ALL-IN" if all_in else cfg.get("strategy", {}).get("econ", "fixed").upper()
        log.info("AutoRoll started (%s), targets=%s", mode_lbl, targets)
        self._set_status("all_in" if all_in else "rolling", f"Đang chạy ({mode_lbl})")
        return True

    def stop(self, reason: str = "Đã dừng") -> None:
        self._stop_evt.set()
        self._running = False
        self._all_in_mode = False
        self._inp.release_all()
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.5)
        self._thread = None
        self._set_status("idle", reason)
        log.info("AutoRoll stopped: %s", reason)

    def _run_loop(self) -> None:
        unreadable_waits = 0
        ignored_rolls = 0
        last_roll_ts = 0.0
        prefer_click_refresh = False

        # Brief grace period so the user's F3/F4 hotkey release doesn't collide with first 'D' tap
        time.sleep(0.08)

        try:
            while not self._stop_evt.is_set():
                cfg = self._cfg_mgr.get()
                self._inp.dry_run = bool(cfg.get("dry_run", False))

                if cfg.get("require_game_focus", True) and not cfg.get("dry_run", False):
                    if not is_game_focused(cfg.get("game_window_titles", [])):
                        self._set_status("paused", "Tạm dừng: game chưa focus")
                        time.sleep(0.25)
                        continue

                mon = self._capture.monitor
                space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
                champions = cfg.get("champions", {})
                self._reader.update_champions(champions, float(cfg.get("ocr", {}).get("match_threshold", 78)))

                frame = self._capture.grab()
                hud = self._reader.read_hud(frame, space, cfg, include_stage=False)
                for s in hud.slots:
                    if not s.empty and s.champion is None and s.raw_text.strip():
                        log.info("OCR ô %d chưa khớp: %r (score=%.1f)", s.index + 1, s.raw_text, s.score)
                self._tracker.update_hud(
                    gold=hud.gold,
                    level=hud.level,
                    slots=[s.to_dict() for s in hud.slots],
                )

                targets = cfg.get("targets", {})
                remaining = self._tracker.remaining_targets(targets)
                strategy = cfg.get("strategy", {})
                timing = cfg.get("timing", {})
                keys = cfg.get("keys", {})

                decision = decide_roll_step(
                    gold=hud.gold,
                    level=hud.level,
                    slots=hud.slots,
                    remaining_targets=remaining,
                    champions=champions,
                    strategy=strategy,
                    rolls_done=self._session_rolls,
                    force_all_in=self._all_in_mode,
                )

                if decision.action == "stop":
                    self._set_status("idle", decision.reason)
                    log.info("AutoRoll finished: %s", decision.reason)
                    break

                if decision.action == "wait":
                    if hud.gold is None:
                        unreadable_waits += 1
                        max_waits = int(strategy.get("max_waits", 50))
                        if unreadable_waits >= max_waits:
                            self._set_status("idle", "Dừng: không đọc được vàng liên tiếp")
                            log.warning("Stopping AutoRoll after %d unreadable gold reads", unreadable_waits)
                            break
                    else:
                        unreadable_waits = 0
                    self._set_status("waiting", decision.reason)
                    time.sleep(float(timing.get("loop_idle", 0.16)))
                    continue

                unreadable_waits = 0

                if decision.action == "buy":
                    click_pts = cfg.get("click_points", [])
                    shop_regs = cfg.get("regions", {}).get("shop_names", [])
                    click_cfg = timing.get("click", {})
                    after_buy = max(0.085, float(timing.get("after_buy", 0.085)))
                    any_bought = False
                    buy_failed_all = True

                    with self._action_lock:
                        for s_idx in decision.slot_indices:
                            if self._stop_evt.is_set() or s_idx >= len(click_pts):
                                break
                            slot = hud.slots[s_idx]
                            sx, sy = space.point(click_pts[s_idx])

                            bought_ok = False
                            max_attempts = 1 if cfg.get("dry_run", False) else 4
                            for attempt in range(max_attempts):
                                if self._stop_evt.is_set():
                                    break
                                # Slightly longer hover/hold on retry for Unreal Slate UI
                                hover_t = max(0.032, float(click_cfg.get("hover", 0.032))) + attempt * 0.015
                                hold_t = max(0.036, float(click_cfg.get("hold", 0.036))) + attempt * 0.015
                                # Shift aim slightly upward/center on retries in case card border blocked edge
                                oy = 0 if attempt == 0 else (-10 if attempt == 1 else (10 if attempt == 2 else 0))
                                clicked = self._inp.click(
                                    sx,
                                    sy + oy,
                                    settle=max(0.008, float(click_cfg.get("settle", 0.008))),
                                    hover=hover_t,
                                    hold=hold_t,
                                    after=max(0.014, float(click_cfg.get("after", 0.014))),
                                )
                                if not clicked:
                                    continue

                                time.sleep(after_buy)
                                if cfg.get("dry_run", False) or s_idx >= len(shop_regs):
                                    bought_ok = True
                                    break

                                # Strictly verify the card ACTUALLY disappeared (hover glow alone must NEVER count as bought!)
                                verify_frame = self._capture.grab()
                                after_crop = crop_frame(verify_frame, space.rect_local(shop_regs[s_idx]))
                                if _is_slot_empty(after_crop):
                                    bought_ok = True
                                    break
                                # Also accept if the slot now shows a different champion (e.g. round changed mid-buy)
                                raw_after = self._reader.ocr.read_text(after_crop)
                                champ_after, _, _ = self._reader.matcher.match(raw_after)
                                if champ_after != slot.champion and not raw_after.strip():
                                    bought_ok = True
                                    break
                                # Give one extra 45ms grace check for slow vanish animation before retrying click
                                time.sleep(0.045)
                                verify_frame2 = self._capture.grab()
                                after_crop2 = crop_frame(verify_frame2, space.rect_local(shop_regs[s_idx]))
                                if _is_slot_empty(after_crop2):
                                    bought_ok = True
                                    break

                            if bought_ok:
                                any_bought = True
                                buy_failed_all = False
                                if slot.champion:
                                    new_cnt = self._tracker.record_purchase(slot.champion, slot.cost)
                                    log.info(
                                        "Đã mua %s (ô %d, tiến độ %d/%d)",
                                        slot.champion,
                                        s_idx + 1,
                                        new_cnt,
                                        targets.get(slot.champion, 0),
                                    )
                                    self._set_status("buying", f"Mua {slot.champion} ({new_cnt}/{targets.get(slot.champion, 0)})")
                            else:
                                log.warning(
                                    "Click mua %s (ô %d) không ăn sau %d lần thử (đầy hàng chờ hoặc game bỏ qua click)",
                                    slot.champion,
                                    s_idx + 1,
                                    max_attempts,
                                )

                    ignored_rolls = 0
                    if buy_failed_all and not any_bought:
                        self._set_status("paused", "Không mua được (đầy hàng chờ?) — tạm dừng 1s")
                        time.sleep(1.0)
                    else:
                        # Small settle before re-reading the shop so vanished card doesn't flash back
                        time.sleep(0.04)
                    continue

                if decision.action == "level":
                    lvl_key = str(keys.get("level", "f"))
                    with self._action_lock:
                        self._inp.press_key(lvl_key)
                    self._tracker.record_level_up()
                    self._set_status("leveling", decision.reason)
                    time.sleep(float(timing.get("roll_gap", 0.21)))
                    continue

                if decision.action == "roll":
                    roll_gap = float(timing.get("roll_gap", 0.21))
                    elapsed = time.monotonic() - last_roll_ts
                    if elapsed < roll_gap:
                        time.sleep(roll_gap - elapsed)
                    if self._stop_evt.is_set():
                        break

                    prev_strip = self._reader.shop_strip(frame, space, cfg)
                    prev_gold = hud.gold
                    roll_key = str(keys.get("roll", "d"))
                    refresh_pt = cfg.get("refresh_point", [366, 1030])

                    with self._action_lock:
                        if prefer_click_refresh and len(refresh_pt) == 2:
                            rx, ry = space.point(refresh_pt)
                            self._inp.click(rx, ry, settle=0.008, hover=0.024, hold=0.032, after=0.010)
                        else:
                            self._inp.press_key(roll_key)
                    last_roll_ts = time.monotonic()
                    self._session_rolls += 1
                    self._tracker.record_roll()
                    self._set_status("all_in" if self._all_in_mode else "rolling", f"Roll #{self._session_rolls} ({prev_gold}g)")

                    if cfg.get("dry_run", False):
                        time.sleep(float(timing.get("after_roll", 0.40)))
                        continue

                    changed, new_frame = self._reader.wait_shop_changed_and_settled(
                        self._capture,
                        space,
                        cfg,
                        prev_strip,
                        timeout=float(timing.get("roll_probe", 0.38)),
                        still_frames=max(2, int(timing.get("shop_settle_frames", 2))),
                        still_sec=max(0.025, float(timing.get("shop_still_sec", 0.025))),
                    )

                    # If keyboard 'D' did not change the shop, automatically fall back to clicking the Refresh button
                    if not changed and not prefer_click_refresh and len(refresh_pt) == 2 and not self._stop_evt.is_set():
                        log.info("Phím '%s' chưa đổi shop -> thử click thẳng nút Đổi lại", roll_key)
                        rx, ry = space.point(refresh_pt)
                        with self._action_lock:
                            self._inp.click(rx, ry, settle=0.008, hover=0.028, hold=0.035, after=0.012)
                        last_roll_ts = time.monotonic()
                        changed, new_frame = self._reader.wait_shop_changed_and_settled(
                            self._capture,
                            space,
                            cfg,
                            prev_strip,
                            timeout=float(timing.get("roll_probe", 0.38)),
                            still_frames=max(2, int(timing.get("shop_settle_frames", 2))),
                            still_sec=max(0.025, float(timing.get("shop_still_sec", 0.025))),
                        )
                        if changed:
                            prefer_click_refresh = True
                            log.info("Click nút Đổi lại hoạt động ổn định -> chuyển sang dùng nút Đổi lại cho phiên này")

                    if not changed:
                        new_gold = self._reader.read_gold(new_frame, space, cfg)
                        if prev_gold is not None and new_gold == prev_gold:
                            ignored_rolls += 1
                            log.warning("Game không nhận lệnh roll (%d/%d)", ignored_rolls, int(timing.get("roll_ignored_stop", 3)))
                            if ignored_rolls >= int(timing.get("roll_ignored_stop", 3)):
                                self._set_status("idle", "Dừng: game không nhận lệnh roll (kiểm tra khóa shop/lõi)")
                                break
                        else:
                            ignored_rolls = 0
                    else:
                        ignored_rolls = 0
        except Exception:
            log.exception("Unexpected error in AutoRollEngine")
            self._set_status("error", "Lỗi AutoRoll (xem Nhật ký)")
        finally:
            self._running = False
            self._all_in_mode = False
            self._inp.release_all()
