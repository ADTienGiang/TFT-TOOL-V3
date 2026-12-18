"""Configuration loader, deep-merger, validator, and resolution coordinate scaler."""

from __future__ import annotations

import copy
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .logger import get_logger
from .paths import config_path, default_config_path

log = get_logger("config")


@dataclass(frozen=True, slots=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)

    def as_list(self) -> list[int]:
        return [self.x, self.y, self.w, self.h]

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.w // 2, self.y + self.h // 2)


@dataclass(frozen=True, slots=True)
class ScreenSpace:
    """Maps coordinates from base_resolution (e.g. 1920x1080) to actual monitor rect."""

    base_w: int
    base_h: int
    mon_left: int
    mon_top: int
    mon_w: int
    mon_h: int

    @property
    def sx(self) -> float:
        return self.mon_w / max(1, self.base_w)

    @property
    def sy(self) -> float:
        return self.mon_h / max(1, self.base_h)

    def point(self, pt: list[float] | tuple[float, float]) -> tuple[int, int]:
        x = int(round(self.mon_left + float(pt[0]) * self.sx))
        y = int(round(self.mon_top + float(pt[1]) * self.sy))
        return (x, y)

    def local_point(self, pt: list[float] | tuple[float, float]) -> tuple[int, int]:
        """Point relative to monitor origin (0, 0) for cropping a captured frame."""
        x = int(round(float(pt[0]) * self.sx))
        y = int(round(float(pt[1]) * self.sy))
        return (x, y)

    def rect_local(self, r: list[float] | tuple[float, float, float, float]) -> Rect:
        """Rectangle relative to monitor origin (0, 0) clamped inside frame bounds."""
        x = max(0, int(round(float(r[0]) * self.sx)))
        y = max(0, int(round(float(r[1]) * self.sy)))
        w = max(1, int(round(float(r[2]) * self.sx)))
        h = max(1, int(round(float(r[3]) * self.sy)))
        if x + w > self.mon_w:
            w = max(1, self.mon_w - x)
        if y + h > self.mon_h:
            h = max(1, self.mon_h - y)
        return Rect(x, y, w, h)

    def rect_screen(self, r: list[float] | tuple[float, float, float, float]) -> Rect:
        loc = self.rect_local(r)
        return Rect(self.mon_left + loc.x, self.mon_top + loc.y, loc.w, loc.h)

    def to_base_point(self, screen_x: float, screen_y: float) -> list[int]:
        bx = int(round((screen_x - self.mon_left) / max(1e-6, self.sx)))
        by = int(round((screen_y - self.mon_top) / max(1e-6, self.sy)))
        return [bx, by]

    def to_base_rect(self, x: float, y: float, w: float, h: float) -> list[int]:
        bx = int(round((x - self.mon_left) / max(1e-6, self.sx)))
        by = int(round((y - self.mon_top) / max(1e-6, self.sy)))
        bw = max(4, int(round(w / max(1e-6, self.sx))))
        bh = max(4, int(round(h / max(1e-6, self.sy))))
        return [bx, by, bw, bh]


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("targets", "champions", "roll_gate"):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigManager:
    """Thread-safe configuration manager with atomic writes and schema defaults."""

    def __init__(self, path: Path | None = None, default_path: Path | None = None) -> None:
        self._path = path or config_path()
        self._default_path = default_path or default_config_path()
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        self.reload()

    @property
    def path(self) -> Path:
        return self._path

    def _load_yaml(self, p: Path) -> dict[str, Any]:
        if not p.exists():
            return {}
        with p.open("r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
        return loaded if isinstance(loaded, dict) else {}

    def reload(self) -> dict[str, Any]:
        with self._lock:
            defaults = self._load_yaml(self._default_path)
            if not self._path.exists() and self._default_path.exists():
                shutil.copy2(self._default_path, self._path)
            user_cfg = self._load_yaml(self._path)
            merged = deep_merge(defaults, user_cfg)
            self._validate(merged)
            self._data = merged
            return copy.deepcopy(self._data)

    def _validate(self, cfg: dict[str, Any]) -> None:
        res = cfg.get("base_resolution", [1920, 1080])
        if not isinstance(res, list) or len(res) != 2 or res[0] <= 0 or res[1] <= 0:
            cfg["base_resolution"] = [1920, 1080]

        strat = cfg.setdefault("strategy", {})
        strat["min_gold"] = max(0, int(strat.get("min_gold", 10)))
        strat["interest_cap"] = max(10, min(100, int(strat.get("interest_cap", 50))))
        strat["max_rolls"] = max(1, min(1000, int(strat.get("max_rolls", 120))))
        strat["level_to"] = max(0, min(10, int(strat.get("level_to", 0))))
        strat["max_waits"] = max(5, min(500, int(strat.get("max_waits", 50))))
        if strat.get("econ") not in ("fixed", "slow_roll", "all_in"):
            strat["econ"] = "fixed"

        targets = cfg.get("targets")
        if not isinstance(targets, dict):
            cfg["targets"] = {}
        else:
            clean_targets: dict[str, int] = {}
            for name, count in targets.items():
                try:
                    c = int(count)
                    if c > 0:
                        clean_targets[str(name)] = min(9, c)
                except (TypeError, ValueError):
                    pass
            cfg["targets"] = clean_targets

        ocr = cfg.setdefault("ocr", {})
        ocr["match_threshold"] = max(40, min(100, int(ocr.get("match_threshold", 78))))

        timing = cfg.setdefault("timing", {})
        timing["roll_gap"] = max(0.05, float(timing.get("roll_gap", 0.21)))
        timing["after_buy"] = max(0.01, float(timing.get("after_buy", 0.05)))
        timing["after_roll"] = max(0.05, float(timing.get("after_roll", 0.40)))
        timing["loop_idle"] = max(0.02, float(timing.get("loop_idle", 0.16)))

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, patch: dict[str, Any], save: bool = True) -> dict[str, Any]:
        with self._lock:
            merged = deep_merge(self._data, patch)
            self._validate(merged)
            self._data = merged
            if save:
                self._write_atomic(self._data)
            return copy.deepcopy(self._data)

    def replace_targets(self, targets: dict[str, int], save: bool = True) -> dict[str, Any]:
        with self._lock:
            self._data["targets"] = copy.deepcopy(targets)
            self._validate(self._data)
            if save:
                self._write_atomic(self._data)
            return copy.deepcopy(self._data)

    def reset_calibration(self) -> dict[str, Any]:
        with self._lock:
            defaults = self._load_yaml(self._default_path)
            for key in ("regions", "click_points", "board", "scout"):
                if key in defaults:
                    self._data[key] = copy.deepcopy(defaults[key])
            self._write_atomic(self._data)
            return copy.deepcopy(self._data)

    def _write_atomic(self, data: dict[str, Any]) -> None:
        tmp = self._path.with_suffix(".yaml.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
        if self._path.exists():
            bak = self._path.with_suffix(".yaml.bak")
            try:
                shutil.copy2(self._path, bak)
            except OSError:
                pass
        tmp.replace(self._path)

    def screen_space(self, mon_left: int, mon_top: int, mon_w: int, mon_h: int) -> ScreenSpace:
        with self._lock:
            bw, bh = self._data.get("base_resolution", [1920, 1080])
        return ScreenSpace(int(bw), int(bh), mon_left, mon_top, mon_w, mon_h)
