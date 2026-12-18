"""Match state tracker: tracks purchased copies, target completion, bench/board roster."""

from __future__ import annotations

import threading
import time
from typing import Any


class BoardStateTracker:
    """Tracks bought copies per champion and lightweight board/bench state without game memory."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._bought: dict[str, int] = {}
        self._bench_names: list[str | None] = [None] * 9
        self._board_names: dict[tuple[int, int], str] = {}
        self._rolls_done = 0
        self._gold_spent = 0
        self._last_gold: int | None = None
        self._last_level: int | None = None
        self._last_stage: str | None = None
        self._last_timer: int | None = None
        self._last_slots: list[dict[str, Any]] = []
        self._started_at: float = time.time()

    def reset_match(self) -> None:
        with self._lock:
            self._bought.clear()
            self._bench_names = [None] * 9
            self._board_names.clear()
            self._rolls_done = 0
            self._gold_spent = 0
            self._started_at = time.time()

    def set_bought_count(self, champion: str, count: int) -> None:
        with self._lock:
            c = max(0, min(9, int(count)))
            if c == 0:
                self._bought.pop(champion, None)
            else:
                self._bought[champion] = c

    def record_purchase(self, champion: str, cost: int = 0) -> int:
        with self._lock:
            new_count = self._bought.get(champion, 0) + 1
            self._bought[champion] = new_count
            self._gold_spent += max(0, int(cost))
            # Maintain bench slot count across 1* -> 2* (at 3, 6) and 2* -> 3* (at 9) merges:
            # 1->1, 2->2, 3->1(2*), 4->2, 5->3, 6->2(2*,2*), 7->3, 8->4, 9->1(3*)
            if new_count % 9 == 0:
                to_remove = 3
                for i in range(len(self._bench_names) - 1, -1, -1):
                    if self._bench_names[i] == champion and to_remove > 0:
                        self._bench_names[i] = None
                        to_remove -= 1
            elif new_count % 3 == 0:
                for i in range(len(self._bench_names) - 1, -1, -1):
                    if self._bench_names[i] == champion:
                        self._bench_names[i] = None
                        break
            else:
                for i in range(len(self._bench_names)):
                    if self._bench_names[i] is None:
                        self._bench_names[i] = champion
                        break
            return new_count

    def record_roll(self) -> int:
        with self._lock:
            self._rolls_done += 1
            self._gold_spent += 2
            return self._rolls_done

    def record_level_up(self) -> None:
        with self._lock:
            self._gold_spent += 4

    def record_deploy(self, bench_idx: int, row: int, col: int) -> None:
        with self._lock:
            name = self._bench_names[bench_idx] if 0 <= bench_idx < 9 else None
            if 0 <= bench_idx < 9:
                self._bench_names[bench_idx] = None
            if name:
                self._board_names[(row, col)] = name

    def update_hud(
        self,
        *,
        gold: int | None = None,
        level: int | None = None,
        stage: str | None = None,
        timer: int | None = None,
        slots: list[dict[str, Any]] | None = None,
    ) -> None:
        with self._lock:
            if gold is not None:
                self._last_gold = gold
            if level is not None:
                self._last_level = level
            if stage is not None:
                self._last_stage = stage
            if timer is not None:
                self._last_timer = timer
            if slots is not None:
                self._last_slots = list(slots)

    def bought_counts(self) -> dict[str, int]:
        with self._lock:
            return dict(self._bought)

    def remaining_targets(self, targets: dict[str, int]) -> dict[str, int]:
        with self._lock:
            rem: dict[str, int] = {}
            for champ, needed in targets.items():
                have = self._bought.get(champ, 0)
                left = max(0, int(needed) - have)
                if left > 0:
                    rem[champ] = left
            return rem

    def bench_snapshot(self) -> list[str | None]:
        with self._lock:
            return list(self._bench_names)

    def snapshot(self, targets: dict[str, int]) -> dict[str, Any]:
        with self._lock:
            progress = {}
            for champ, want in targets.items():
                have = self._bought.get(champ, 0)
                progress[champ] = {"have": have, "want": int(want), "done": have >= int(want)}
            return {
                "gold": self._last_gold,
                "level": self._last_level,
                "stage": self._last_stage,
                "timer": self._last_timer,
                "slots": list(self._last_slots),
                "rolls_done": self._rolls_done,
                "gold_spent": self._gold_spent,
                "bought": dict(self._bought),
                "progress": progress,
                "bench": list(self._bench_names),
                "uptime_sec": int(time.time() - self._started_at),
            }
