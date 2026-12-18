"""Hex-grid geometry interpolation (4x7 board + 9 bench) and occupancy/star detection."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import cv2
import numpy as np

from ..config import Rect, ScreenSpace
from .capture import crop_frame

BOARD_ROWS = 4
BOARD_COLS = 7
BENCH_SLOTS = 9


@dataclass(frozen=True, slots=True)
class HexCell:
    row: int
    col: int
    base_x: float
    base_y: float
    screen_x: int
    screen_y: int


@dataclass(frozen=True, slots=True)
class BenchCell:
    index: int
    base_x: float
    base_y: float
    screen_x: int
    screen_y: int


@dataclass(frozen=True, slots=True)
class CellOccupancy:
    kind: str  # "board" | "bench"
    row: int
    col: int
    occupied: bool
    estimated_stars: int  # 0 if unknown/empty, 1..3
    confidence: float
    screen_x: int
    screen_y: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_board_grid(space: ScreenSpace, cfg: dict[str, Any]) -> list[list[HexCell]]:
    """Interpolate 4 rows x 7 hex columns from per-row [left_endpoint, right_endpoint]."""
    rows_cfg = cfg.get("board", {}).get("rows", [])
    if len(rows_cfg) < BOARD_ROWS:
        rows_cfg = [
            [[564, 445], [1249, 443]],
            [[603, 515], [1321, 515]],
            [[533, 593], [1271, 593]],
            [[578, 668], [1346, 667]],
        ]

    grid: list[list[HexCell]] = []
    for r in range(BOARD_ROWS):
        (lx, ly), (rx, ry) = rows_cfg[r]
        row_cells: list[HexCell] = []
        for c in range(BOARD_COLS):
            t = c / float(BOARD_COLS - 1)
            bx = float(lx) + (float(rx) - float(lx)) * t
            by = float(ly) + (float(ry) - float(ly)) * t
            sx, sy = space.point((bx, by))
            row_cells.append(HexCell(row=r, col=c, base_x=bx, base_y=by, screen_x=sx, screen_y=sy))
        grid.append(row_cells)
    return grid


def compute_bench_slots(space: ScreenSpace, cfg: dict[str, Any]) -> list[BenchCell]:
    """Interpolate 9 bench slots from [left_slot, right_slot]."""
    bench_cfg = cfg.get("board", {}).get("bench", [[429, 800], [1368, 799]])
    (lx, ly), (rx, ry) = bench_cfg
    out: list[BenchCell] = []
    for idx in range(BENCH_SLOTS):
        t = idx / float(BENCH_SLOTS - 1)
        bx = float(lx) + (float(rx) - float(lx)) * t
        by = float(ly) + (float(ry) - float(ly)) * t
        sx, sy = space.point((bx, by))
        out.append(BenchCell(index=idx, base_x=bx, base_y=by, screen_x=sx, screen_y=sy))
    return out


def analyze_unit_patch(hp_bar_bgr: np.ndarray, body_bgr: np.ndarray) -> tuple[bool, int, float]:
    """Estimate if a hex/bench cell holds an allied unit and its star level (1..3) from HP bar + HSV.

    Allied TFT units display a bright green health bar above the hex and a star emblem:
    - 1-star: bronze/warm brown emblem
    - 2-star: bright silver/white emblem
    - 3-star: saturated gold/yellow emblem
    """
    if hp_bar_bgr is None or hp_bar_bgr.size == 0:
        return (False, 0, 0.0)

    hsv = cv2.cvtColor(hp_bar_bgr, cv2.COLOR_BGR2HSV)
    h = hsv[:, :, 0]
    s = hsv[:, :, 1]
    v = hsv[:, :, 2]

    # Allied green HP bar mask (OpenCV hue 36..86, decent saturation & brightness)
    green_mask = (h >= 36) & (h <= 86) & (s >= 95) & (v >= 100)
    green_ratio = float(np.mean(green_mask))

    # Gold star emblem (3-star)
    gold_mask = (h >= 16) & (h <= 34) & (s >= 130) & (v >= 165)
    gold_ratio = float(np.mean(gold_mask))

    # Silver star emblem (2-star)
    silver_mask = (s <= 45) & (v >= 205)
    silver_ratio = float(np.mean(silver_mask))

    # Body contrast fallback when HP bar is hidden/occluded
    body_edges = 0.0
    if body_bgr is not None and body_bgr.size > 0:
        gray = cv2.cvtColor(body_bgr, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 60, 150)
        body_edges = float(np.mean(edges > 0))

    if green_ratio >= 0.022:
        stars = 1
        if gold_ratio >= 0.018:
            stars = 3
        elif silver_ratio >= 0.032:
            stars = 2
        conf = min(1.0, 0.55 + green_ratio * 6.0)
        return (True, stars, round(conf, 3))

    if body_edges >= 0.16 and gold_ratio >= 0.015:
        return (True, 3, 0.52)

    return (False, 0, round(green_ratio * 10.0, 3))


def scan_board_occupancy(
    frame: np.ndarray,
    space: ScreenSpace,
    cfg: dict[str, Any],
) -> tuple[list[CellOccupancy], list[CellOccupancy]]:
    """Scan all 28 board hexes and 9 bench slots for unit presence and star tier."""
    grid = compute_board_grid(space, cfg)
    bench = compute_bench_slots(space, cfg)

    board_states: list[CellOccupancy] = []
    hp_w = max(24, int(round(72 * space.sx)))
    hp_h = max(14, int(round(36 * space.sy)))
    hp_offset_y = int(round(58 * space.sy))
    body_r = max(16, int(round(28 * space.sx)))

    for row_cells in grid:
        for cell in row_cells:
            lx = cell.screen_x - space.mon_left
            ly = cell.screen_y - space.mon_top
            hp_rect = Rect(lx - hp_w // 2, ly - hp_offset_y - hp_h // 2, hp_w, hp_h)
            body_rect = Rect(lx - body_r, ly - body_r, body_r * 2, body_r * 2)
            occ, stars, conf = analyze_unit_patch(crop_frame(frame, hp_rect), crop_frame(frame, body_rect))
            board_states.append(
                CellOccupancy(
                    kind="board",
                    row=cell.row,
                    col=cell.col,
                    occupied=occ,
                    estimated_stars=stars,
                    confidence=conf,
                    screen_x=cell.screen_x,
                    screen_y=cell.screen_y,
                )
            )

    bench_states: list[CellOccupancy] = []
    for slot in bench:
        lx = slot.screen_x - space.mon_left
        ly = slot.screen_y - space.mon_top
        hp_rect = Rect(lx - hp_w // 2, ly - hp_offset_y - hp_h // 2, hp_w, hp_h)
        body_rect = Rect(lx - body_r, ly - body_r, body_r * 2, body_r * 2)
        occ, stars, conf = analyze_unit_patch(crop_frame(frame, hp_rect), crop_frame(frame, body_rect))
        bench_states.append(
            CellOccupancy(
                kind="bench",
                row=-1,
                col=slot.index,
                occupied=occ,
                estimated_stars=stars,
                confidence=conf,
                screen_x=slot.screen_x,
                screen_y=slot.screen_y,
            )
        )

    return board_states, bench_states
