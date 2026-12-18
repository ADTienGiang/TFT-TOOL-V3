"""Tests for native libtesseract-5.dll OCR, fuzzy matching, item recognition, and board vision."""

from __future__ import annotations

import cv2
import numpy as np

from tft_v3.config import ConfigManager, ScreenSpace
from tft_v3.paths import images_dir
from tft_v3.vision.board_vision import analyze_unit_patch, compute_bench_slots, compute_board_grid
from tft_v3.vision.items import ItemBarRecognizer, match_patch_against_templates
from tft_v3.vision.ocr import OCREngine
from tft_v3.vision.reader import ChampionMatcher, normalize_name


def _render_hud_crop(text: str, width: int = 240, height: int = 44) -> np.ndarray:
    img = np.full((height, width, 3), (22, 18, 14), dtype=np.uint8)
    cv2.putText(img, text, (12, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (245, 245, 245), 2, cv2.LINE_AA)
    return img


def test_vietnamese_normalization_and_fuzzy_match():
    assert normalize_name("Ngộ Không") == "ngo khong"
    assert normalize_name("Đai Khổng Lồ") == "dai khong lo"

    champs = {
        "Ngộ Không": 4,
        "Kai'Sa": 3,
        "Jinx": 4,
        "Dr. Mundo": 5,
        "Zoe": 1,
        "Baron Nashor": 7,
        "Zeri": 5,
        "Rell": 5,
    }
    matcher = ChampionMatcher(champs, threshold=74.0)

    c1, s1, cost1 = matcher.match("Ngo Khong")
    assert c1 == "Ngộ Không" and s1 == 100.0 and cost1 == 4

    c2, s2, _ = matcher.match("Kai Sa")
    assert c2 == "Kai'Sa" and s2 >= 80.0

    c3, _, _ = matcher.match("Jlnx")
    assert c3 == "Jinx"

    # Real 5-cost / 7-cost shimmer artifacts captured from live logs
    c_baron, s_baron, cost_b = matcher.match("ron Nas")
    assert c_baron == "Baron Nashor" and s_baron >= 74.0 and cost_b == 7

    c_zeri, _, _ = matcher.match("|Zeri Fe")
    assert c_zeri == "Zeri"

    c_rell, _, _ = matcher.match("[Rell So")
    assert c_rell == "Rell"

    # Tiny noise must still be rejected
    c_noise, _, _ = matcher.match("ai.")
    assert c_noise is None


def test_native_tesseract_dll_ocr_synthetic_hud():
    ocr = OCREngine(prefer_native_dll=True)
    try:
        assert ocr.is_ready
        assert ocr.backend == "native_dll"

        txt_name = ocr.read_text(_render_hud_crop("Jinx"))
        assert "jinx" in normalize_name(txt_name)

        # Simulated 7-cost Baron Nashor card with bright gold/magenta shimmer behind white text
        from PIL import Image, ImageDraw, ImageFont

        baron_bg = np.zeros((28, 140, 3), dtype=np.uint8)
        baron_bg[:, :] = (30, 175, 245)  # saturated golden/orange 5g/7g glow (BGR)
        baron_bg[:, 0:3] = (0, 220, 255)  # bright gold left border
        pil_baron = Image.fromarray(cv2.cvtColor(baron_bg, cv2.COLOR_BGR2RGB))
        try:
            f_name = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 16)
        except OSError:
            f_name = ImageFont.load_default()
        ImageDraw.Draw(pil_baron).text((6, 4), "Baron Nashor", fill=(250, 250, 250), font=f_name)
        baron_bgr = cv2.cvtColor(np.asarray(pil_baron), cv2.COLOR_RGB2BGR)
        baron_txt = ocr.read_text(baron_bgr, filter_color_glow=True)
        assert "baron" in normalize_name(baron_txt) and "nashor" in normalize_name(baron_txt)

        txt_gold = ocr.read_int(_render_hud_crop("54", width=110, height=44))
        assert txt_gold == "54"

        # Single dim '0' rendered with real Windows TrueType font + bright 255 border glint
        from PIL import Image, ImageDraw, ImageFont

        pil_im = Image.new("RGB", (60, 28), (16, 20, 24))
        draw = ImageDraw.Draw(pil_im)
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 20)
        except OSError:
            font = ImageFont.load_default()
        draw.text((22, 2), "0", fill=(130, 130, 130), font=font)
        dim0 = cv2.cvtColor(np.asarray(pil_im), cv2.COLOR_RGB2BGR)
        dim0[0:2, 0:4] = (255, 255, 255)
        assert ocr.read_int(dim0) == "0"

        for sample in ("1", "2", "7", "9", "55", "130"):
            p2 = Image.new("RGB", (72, 30), (16, 20, 24))
            ImageDraw.Draw(p2).text((12, 3), sample, fill=(245, 245, 245), font=font)
            got = ocr.read_int(cv2.cvtColor(np.asarray(p2), cv2.COLOR_RGB2BGR))
            assert got == sample, f"expected {sample!r}, got {got!r}"
    finally:
        ocr.close()


def test_item_bar_recognizer_real_templates():
    rec = ItemBarRecognizer(img_root=images_dir())
    assert rec.template_count >= 45

    # Take two real cached icons, downscale to in-game ~34px icon size and slightly alter brightness
    for target_id, rel in [
        ("DA_Component_BFSword", "tft-item/DA_Component_BFSword.png"),
        ("DA_GuinsoosRageblade", "tft-item/DA_GuinsoosRageblade.png"),
        ("DA_InfinityEdge", "tft-item/DA_InfinityEdge.png"),
    ]:
        raw = cv2.imread(str(images_dir() / rel), cv2.IMREAD_COLOR)
        assert raw is not None
        sim = cv2.resize(raw, (34, 34), interpolation=cv2.INTER_AREA)
        sim = np.clip(sim.astype(np.float32) * 0.92 + 6, 0, 255).astype(np.uint8)
        tpl, score = match_patch_against_templates(sim, rec._templates, threshold=0.62)
        assert tpl is not None and tpl.item_id == target_id
        assert score >= 0.80


def test_board_geometry_and_star_detection():
    cfg = ConfigManager().get()
    space = ScreenSpace(1920, 1080, 0, 0, 1920, 1080)
    grid = compute_board_grid(space, cfg)
    bench = compute_bench_slots(space, cfg)
    assert len(grid) == 4 and all(len(r) == 7 for r in grid)
    assert len(bench) == 9
    assert grid[0][0].screen_x < grid[0][6].screen_x
    assert bench[0].screen_x < bench[8].screen_x

    # Empty dark patch
    dark = np.full((36, 72, 3), 25, dtype=np.uint8)
    occ, stars, _ = analyze_unit_patch(dark, dark)
    assert occ is False and stars == 0

    # Synthetic allied green HP bar + gold 3-star emblem (OpenCV BGR)
    hp3 = np.full((36, 72, 3), 25, dtype=np.uint8)
    hp3[14:22, 18:66] = (40, 210, 40)   # bright green HP bar
    hp3[10:24, 4:16] = (20, 210, 240)   # bright gold 3* badge
    occ3, stars3, conf3 = analyze_unit_patch(hp3, dark)
    assert occ3 is True and stars3 == 3 and conf3 >= 0.6
