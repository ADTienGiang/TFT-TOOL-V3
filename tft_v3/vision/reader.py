"""TFT HUD & Shop reader: accent-insensitive fuzzy champion matching, gold/level/timer/stage OCR."""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from typing import Any

import cv2
import numpy as np
from rapidfuzz import fuzz, process

from ..config import Rect, ScreenSpace
from .capture import ScreenCapture, crop_frame, mean_abs_diff
from .ocr import OCREngine, PSM_SINGLE_LINE, PSM_SINGLE_WORD

_STAGE_RE = re.compile(r"(\d)\s*[-–]\s*(\d)")
_STAGE_COMPACT_RE = re.compile(r"\b([1-8])([1-7])\b")
_INT_RE = re.compile(r"\d+")


def normalize_name(text: str) -> str:
    """Strip Vietnamese/Latin diacritics and non-alphanumeric noise for robust OCR matching."""
    if not text:
        return ""
    s = text.replace("Đ", "D").replace("đ", "d")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-zA-Z0-9\s'&]", " ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


@dataclass(frozen=True, slots=True)
class ShopSlotRead:
    index: int
    raw_text: str
    champion: str | None
    score: float
    cost: int
    empty: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class HudSnapshot:
    gold: int | None
    level: int | None
    timer: int | None
    stage: str | None
    slots: list[ShopSlotRead]
    ts: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "gold": self.gold,
            "level": self.level,
            "timer": self.timer,
            "stage": self.stage,
            "slots": [s.to_dict() for s in self.slots],
            "ts": self.ts,
        }


class ChampionMatcher:
    """Fuzzy matcher over current set champion dictionary with Vietnamese accent folding."""

    def __init__(self, champions: dict[str, int], threshold: float = 78.0) -> None:
        self.threshold = float(threshold)
        self.champions = dict(champions)
        self._norm_to_orig: dict[str, str] = {}
        self._norm_choices: list[str] = []
        self.update(champions, threshold)

    def update(self, champions: dict[str, int], threshold: float | None = None) -> None:
        self.champions = dict(champions)
        if threshold is not None:
            self.threshold = float(threshold)
        self._norm_to_orig = {}
        for name in self.champions:
            norm = normalize_name(name)
            if norm:
                self._norm_to_orig[norm] = name
        self._norm_choices = list(self._norm_to_orig.keys())

    def match(self, raw_text: str) -> tuple[str | None, float, int]:
        norm = normalize_name(raw_text)
        if len(norm) < 2 or not self._norm_choices:
            return (None, 0.0, 0)
        if norm in self._norm_to_orig:
            orig = self._norm_to_orig[norm]
            return (orig, 100.0, int(self.champions.get(orig, 0)))

        # Primary pass: strict full-string similarity
        res = process.extractOne(norm, self._norm_choices, scorer=fuzz.ratio)
        best_norm = res[0] if res else ""
        best_score = float(res[1]) if res else 0.0

        # Secondary pass: handle 5-cost/7-cost glow artifacts:
        # 1) Trailing shimmer tokens like '|Zeri Fe' -> 'zeri fe', '[Rell So' -> 'rell so'
        # 2) Clipped long names like 'ron nas' inside 'baron nashor' (require >= 6 chars to avoid false hits)
        tokens = norm.split()
        if len(tokens) >= 2 and len(tokens[0]) >= 3:
            first_tok = tokens[0]
            if first_tok in self._norm_to_orig and len(tokens[1]) <= 3:
                orig = self._norm_to_orig[first_tok]
                return (orig, 95.0, int(self.champions.get(orig, 0)))

        if best_score < self.threshold and len(norm) >= 6:
            p_res = process.extractOne(norm, self._norm_choices, scorer=fuzz.partial_ratio)
            if p_res:
                p_norm, p_raw, _ = p_res
                # Require meaningful length overlap so a random word doesn't match a much longer name
                len_ratio = min(len(norm), len(p_norm)) / float(max(len(norm), len(p_norm)))
                if len_ratio >= 0.50:
                    p_score = float(p_raw) * 0.90
                    if p_score > best_score:
                        best_norm = p_norm
                        best_score = p_score

        if best_norm and len(norm) < max(2, int(len(best_norm) * 0.50)):
            return (None, round(best_score, 1), 0)

        if best_norm and best_score >= self.threshold:
            orig = self._norm_to_orig[best_norm]
            return (orig, round(best_score, 1), int(self.champions.get(orig, 0)))
        return (None, round(best_score, 1), 0)


def _is_slot_empty(crop_bgr: np.ndarray) -> bool:
    """Empty purchased shop slots are dark and low-variance compared to active white champion names."""
    if crop_bgr is None or crop_bgr.size == 0:
        return True
    hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
    v = hsv[:, :, 2]
    bright_ratio = float(np.mean(v > 145))
    return bright_ratio < 0.012


class HudReader:
    """Reads shop slots, gold, level, stage, timer, and tracks shop animation settling."""

    def __init__(self, ocr: OCREngine, champions: dict[str, int], match_threshold: float = 78.0) -> None:
        self.ocr = ocr
        self.matcher = ChampionMatcher(champions, threshold=match_threshold)

    def update_champions(self, champions: dict[str, int], match_threshold: float) -> None:
        self.matcher.update(champions, match_threshold)

    def read_shop_slots(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any]) -> list[ShopSlotRead]:
        regions = cfg.get("regions", {}).get("shop_names", [])
        results: list[ShopSlotRead] = []
        for idx, r in enumerate(regions[:5]):
            crop = crop_frame(frame, space.rect_local(r))
            if _is_slot_empty(crop):
                results.append(ShopSlotRead(idx, "", None, 0.0, 0, True))
                continue
            # Pass 1: whiteness filter (strips colorful 5-cost/7-cost gold & prismatic shimmer)
            raw = self.ocr.read_text(crop, psm=PSM_SINGLE_LINE, filter_color_glow=True)
            champ, score, cost = self.matcher.match(raw)
            # Pass 2: fallback to raw HSV V channel if Pass 1 did not match
            if champ is None:
                raw2 = self.ocr.read_text(crop, psm=PSM_SINGLE_LINE, filter_color_glow=False)
                champ2, score2, cost2 = self.matcher.match(raw2)
                if champ2 is not None or score2 > score:
                    raw, champ, score, cost = raw2, champ2, score2, cost2
            results.append(ShopSlotRead(idx, raw, champ, score, cost, False))
        return results

    def read_gold(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any]) -> int | None:
        r = cfg.get("regions", {}).get("gold")
        if not r:
            return None
        crop = crop_frame(frame, space.rect_local(r))
        txt = self.ocr.read_int(crop)
        if not txt:
            # Retry with slightly taller/wider box in case font sits near crop edge
            r_wide = [max(0, int(r[0]) + 2), max(0, int(r[1]) - 3), int(r[2]) + 6, int(r[3]) + 6]
            txt = self.ocr.read_int(crop_frame(frame, space.rect_local(r_wide)))
        m = _INT_RE.search(txt)
        if not m:
            return None
        val = int(m.group(0))
        return val if 0 <= val <= 999 else None

    def read_level(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any]) -> int | None:
        r = cfg.get("regions", {}).get("level")
        if not r:
            return None
        crop = crop_frame(frame, space.rect_local(r))
        txt = self.ocr.read_int(crop)
        m = _INT_RE.search(txt)
        if not m:
            return None
        val = int(m.group(0))
        return val if 1 <= val <= 11 else None

    def read_timer(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any]) -> int | None:
        r = cfg.get("regions", {}).get("timer")
        if not r:
            return None
        crop = crop_frame(frame, space.rect_local(r))
        txt = self.ocr.read_int(crop)
        m = _INT_RE.search(txt)
        if not m:
            return None
        val = int(m.group(0))
        return val if 0 <= val <= 99 else None

    def read_stage(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any]) -> str | None:
        r = cfg.get("regions", {}).get("stage")
        if not r:
            return None
        crop = crop_frame(frame, space.rect_local(r))
        txt = self.ocr.read_text(crop, psm=PSM_SINGLE_LINE, whitelist="0123456789-")
        m = _STAGE_RE.search(txt)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
        m2 = _STAGE_COMPACT_RE.search(txt)
        if m2:
            return f"{m2.group(1)}-{m2.group(2)}"
        return None

    def read_hud(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any], *, include_stage: bool = False) -> HudSnapshot:
        return HudSnapshot(
            gold=self.read_gold(frame, space, cfg),
            level=self.read_level(frame, space, cfg),
            timer=self.read_timer(frame, space, cfg) if include_stage else None,
            stage=self.read_stage(frame, space, cfg) if include_stage else None,
            slots=self.read_shop_slots(frame, space, cfg),
            ts=time.time(),
        )

    def shop_strip(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any]) -> np.ndarray | None:
        """Crop bounding strip covering all 5 shop cards (portrait art + names) for reliable diffing."""
        regions = cfg.get("regions", {}).get("shop_names", [])
        if not regions:
            return None
        rects = [space.rect_local(r) for r in regions[:5]]
        x1 = min(rc.x for rc in rects)
        y2 = max(rc.y + rc.h for rc in rects)
        art_ext = int(round(110 * space.sy))
        y1 = max(0, min(rc.y for rc in rects) - art_ext)
        x2 = max(rc.x + rc.w for rc in rects)
        return crop_frame(frame, Rect(x1, y1, max(1, x2 - x1), max(1, y2 - y1)))

    def wait_shop_changed_and_settled(
        self,
        capture: ScreenCapture,
        space: ScreenSpace,
        cfg: dict[str, Any],
        prev_strip: np.ndarray | None,
        *,
        timeout: float = 0.45,
        still_frames: int = 2,
        still_sec: float = 0.015,
        change_threshold: float = 3.2,
        settle_threshold: float = 1.6,
    ) -> tuple[bool, np.ndarray]:
        """Wait until the shop strip changes from prev_strip and then stays visually stable."""
        deadline = time.monotonic() + max(0.05, timeout)
        changed = prev_strip is None
        last_strip: np.ndarray | None = None
        stable_count = 0
        latest_frame = capture.grab()

        while time.monotonic() < deadline:
            latest_frame = capture.grab()
            cur_strip = self.shop_strip(latest_frame, space, cfg)
            if not changed and prev_strip is not None:
                if mean_abs_diff(prev_strip, cur_strip) >= change_threshold:
                    changed = True
                    last_strip = cur_strip
                    stable_count = 0
                    time.sleep(still_sec)
                    continue
            else:
                if last_strip is not None and mean_abs_diff(last_strip, cur_strip) <= settle_threshold:
                    stable_count += 1
                    if stable_count >= max(1, still_frames):
                        return (True, latest_frame)
                else:
                    stable_count = 0
                last_strip = cur_strip
            time.sleep(still_sec)

        return (changed, latest_frame)
