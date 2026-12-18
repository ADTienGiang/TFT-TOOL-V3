"""Left item-bench recognizer using combined template NCC + HSV color histogram matching."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..config import Rect, ScreenSpace
from ..data.recipes import COMPONENTS, COMPONENT_BY_ID, RECIPES, RECIPE_BY_ID
from ..logger import get_logger
from ..paths import images_dir
from .capture import crop_frame

log = get_logger("vision.items")

TEMPLATE_SIZE = 32


@dataclass(frozen=True, slots=True)
class DetectedItemSlot:
    slot_index: int
    item_id: str
    name_vi: str
    score: float
    is_component: bool
    screen_x: int
    screen_y: int
    img: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class _ItemTemplate:
    item_id: str
    name_vi: str
    is_component: bool
    img_rel: str
    bgr_norm: np.ndarray  # (32, 32, 3) uint8 cropped inner 76%
    hsv_hist: np.ndarray  # normalized 2D H-S histogram


def _prepare_icon_patch(bgr: np.ndarray, margin_ratio: float = 0.12) -> tuple[np.ndarray, np.ndarray]:
    h, w = bgr.shape[:2]
    mx = max(1, int(round(w * margin_ratio)))
    my = max(1, int(round(h * margin_ratio)))
    inner = bgr[my : max(my + 2, h - my), mx : max(mx + 2, w - mx)]
    resized = cv2.resize(inner, (TEMPLATE_SIZE, TEMPLATE_SIZE), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist, alpha=1.0, beta=0.0, norm_type=cv2.NORM_L1)
    return resized, hist


def _is_item_slot_empty(slot_bgr: np.ndarray) -> bool:
    if slot_bgr is None or slot_bgr.size == 0:
        return True
    hsv = cv2.cvtColor(slot_bgr, cv2.COLOR_BGR2HSV)
    mean_v = float(np.mean(hsv[:, :, 2]))
    mean_s = float(np.mean(hsv[:, :, 1]))
    std_v = float(np.std(hsv[:, :, 2]))
    # Empty TFT item bench tiles are dark matte grey/blue with low saturation & low contrast
    return (mean_v < 48.0 and mean_s < 42.0) or std_v < 16.0


def match_patch_against_templates(
    patch_bgr: np.ndarray,
    templates: list[_ItemTemplate],
    threshold: float = 0.62,
) -> tuple[_ItemTemplate | None, float]:
    """Pure matching kernel: 0.65 * BGR NCC + 0.35 * HSV histogram correlation."""
    if not templates or patch_bgr is None or patch_bgr.size == 0:
        return (None, 0.0)
    resized, hist = _prepare_icon_patch(patch_bgr, margin_ratio=0.12)

    best_tpl: _ItemTemplate | None = None
    best_score = -1.0

    for tpl in templates:
        ncc = float(cv2.matchTemplate(resized, tpl.bgr_norm, cv2.TM_CCOEFF_NORMED)[0, 0])
        hcorr = float(cv2.compareHist(hist, tpl.hsv_hist, cv2.HISTCMP_CORREL))
        score = 0.65 * ncc + 0.35 * hcorr
        if score > best_score:
            best_score = score
            best_tpl = tpl

    if best_tpl is not None and best_score >= threshold:
        return (best_tpl, round(best_score, 3))
    return (None, round(max(0.0, best_score), 3))


class ItemBarRecognizer:
    """Loads cached TFT item icons and detects components & completed items on the left bench."""

    def __init__(self, img_root: Path | None = None) -> None:
        self._img_root = img_root or images_dir()
        self._templates: list[_ItemTemplate] = []
        self.reload_templates()

    @property
    def template_count(self) -> int:
        return len(self._templates)

    def reload_templates(self) -> int:
        loaded: list[_ItemTemplate] = []
        entries: list[tuple[str, str, bool, str]] = []
        for c in COMPONENTS:
            entries.append((c.id, c.name_vi, True, c.img))
        for r in RECIPES:
            entries.append((r.id, r.name_vi, False, r.img))

        for item_id, name_vi, is_comp, rel_img in entries:
            full = self._img_root / rel_img
            if not full.exists():
                continue
            img = cv2.imread(str(full), cv2.IMREAD_COLOR)
            if img is None or img.size == 0:
                continue
            bgr_norm, hsv_hist = _prepare_icon_patch(img, margin_ratio=0.12)
            loaded.append(
                _ItemTemplate(
                    item_id=item_id,
                    name_vi=name_vi,
                    is_component=is_comp,
                    img_rel=rel_img,
                    bgr_norm=bgr_norm,
                    hsv_hist=hsv_hist,
                )
            )
        self._templates = loaded
        log.info("Loaded %d item templates from %s", len(loaded), self._img_root)
        return len(loaded)

    def slot_rects_local(self, space: ScreenSpace, cfg: dict[str, Any]) -> list[Rect]:
        bar_raw = cfg.get("regions", {}).get("items", [14, 264, 42, 524])
        count = max(1, min(14, int(cfg.get("item_equip", {}).get("slot_count", 10))))
        bar = space.rect_local(bar_raw)
        slot_h = bar.h / float(count)
        rects: list[Rect] = []
        for i in range(count):
            sy = int(round(bar.y + i * slot_h))
            sh = max(4, int(round(slot_h)))
            # Keep icon square centered inside slot strip
            side = min(bar.w, sh)
            sx = bar.x + (bar.w - side) // 2
            sy_centered = sy + (sh - side) // 2
            rects.append(Rect(sx, sy_centered, side, side))
        return rects

    def scan_items(self, frame: np.ndarray, space: ScreenSpace, cfg: dict[str, Any]) -> list[DetectedItemSlot]:
        if not self._templates:
            self.reload_templates()
        threshold = float(cfg.get("item_equip", {}).get("match_threshold", 0.62))
        rects = self.slot_rects_local(space, cfg)
        detected: list[DetectedItemSlot] = []

        for idx, rc in enumerate(rects):
            patch = crop_frame(frame, rc)
            if _is_item_slot_empty(patch):
                continue
            tpl, score = match_patch_against_templates(patch, self._templates, threshold=threshold)
            if tpl is None:
                continue
            cx, cy = rc.center
            detected.append(
                DetectedItemSlot(
                    slot_index=idx,
                    item_id=tpl.item_id,
                    name_vi=tpl.name_vi,
                    score=score,
                    is_component=tpl.is_component,
                    screen_x=space.mon_left + cx,
                    screen_y=space.mon_top + cy,
                    img=tpl.img_rel,
                )
            )
        return detected
