"""Automatic calibration verifier and HUD horizontal offset finder."""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from ..config import ScreenSpace
from .items import ItemBarRecognizer
from .reader import HudReader


@dataclass(frozen=True, slots=True)
class CalibCheckResult:
    gold: int | None
    level: int | None
    timer: int | None
    stage: str | None
    matched_slots: int
    slots: list[dict[str, Any]]
    detected_items: list[dict[str, Any]]
    score: int  # 0..100 overall calibration quality score
    suggested_shift_x: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _shift_hud_cfg(cfg: dict[str, Any], dx: int) -> dict[str, Any]:
    if dx == 0:
        return cfg
    c = copy.deepcopy(cfg)
    regs = c.get("regions", {})
    for s in regs.get("shop_names", []):
        s[0] = int(s[0]) + dx
    for key in ("gold", "level"):
        if key in regs and len(regs[key]) == 4:
            regs[key][0] = int(regs[key][0]) + dx
    for pt in c.get("click_points", []):
        pt[0] = int(pt[0]) + dx
    return c


def evaluate_calibration(
    frame: np.ndarray,
    space: ScreenSpace,
    cfg: dict[str, Any],
    reader: HudReader,
    item_rec: ItemBarRecognizer | None = None,
) -> CalibCheckResult:
    hud = reader.read_hud(frame, space, cfg, include_stage=True)
    matched = sum(1 for s in hud.slots if s.champion is not None)
    items = item_rec.scan_items(frame, space, cfg) if item_rec else []

    score = 0
    if hud.gold is not None:
        score += 25
    if hud.level is not None:
        score += 15
    score += min(50, matched * 12)
    if hud.stage is not None or hud.timer is not None:
        score += 10

    return CalibCheckResult(
        gold=hud.gold,
        level=hud.level,
        timer=hud.timer,
        stage=hud.stage,
        matched_slots=matched,
        slots=[s.to_dict() for s in hud.slots],
        detected_items=[it.to_dict() for it in items],
        score=min(100, score),
        suggested_shift_x=0,
    )


def auto_tune_hud_shift(
    frame: np.ndarray,
    space: ScreenSpace,
    cfg: dict[str, Any],
    reader: HudReader,
    item_rec: ItemBarRecognizer | None = None,
    candidate_shifts: tuple[int, ...] = (0, -67, -30, 30, 67, -120, 120),
) -> tuple[CalibCheckResult, dict[str, Any]]:
    """Test common HUD X-offsets (e.g. default vs bot/aspect-ratio shifts) and pick the highest OCR score."""
    best_res: CalibCheckResult | None = None
    best_shift = 0
    best_cfg = cfg

    for dx in candidate_shifts:
        cand_cfg = _shift_hud_cfg(cfg, dx)
        res = evaluate_calibration(frame, space, cand_cfg, reader, item_rec)
        if best_res is None or res.score > best_res.score:
            best_res = res
            best_shift = dx
            best_cfg = cand_cfg
        if res.score >= 90 and dx == 0:
            break

    assert best_res is not None
    final_res = CalibCheckResult(
        gold=best_res.gold,
        level=best_res.level,
        timer=best_res.timer,
        stage=best_res.stage,
        matched_slots=best_res.matched_slots,
        slots=best_res.slots,
        detected_items=best_res.detected_items,
        score=best_res.score,
        suggested_shift_x=best_shift,
    )
    return final_res, best_cfg
