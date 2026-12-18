"""Tests for Win32 ABI structs, hotkeys, ConfigManager, and ScreenSpace scaling."""

from __future__ import annotations

import ctypes
from pathlib import Path

import pytest

from tft_v3.config import ConfigManager, ScreenSpace
from tft_v3.platform.hotkeys import parse_hotkey
from tft_v3.platform.input import INPUT, InputController, key_name_to_vk


def test_win32_input_struct_size():
    # Win32 INPUT must be 40 bytes on x64 and 28 bytes on x86
    expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert ctypes.sizeof(INPUT) == expected


def test_hotkey_parser():
    mods, vk = parse_hotkey("f3")
    assert mods == ()
    assert vk == key_name_to_vk("f3")

    mods2, vk2 = parse_hotkey("ctrl+shift+f5")
    assert set(mods2) == {0x11, 0x10}
    assert vk2 == key_name_to_vk("f5")

    with pytest.raises(ValueError):
        parse_hotkey("not_a_real_key_xyz")


def test_screen_space_scaling_roundtrip():
    sp = ScreenSpace(base_w=1920, base_h=1080, mon_left=1920, mon_top=0, mon_w=2560, mon_h=1440)
    sx, sy = sp.point((960, 540))
    assert (sx, sy) == (1920 + 1280, 720)
    back = sp.to_base_point(sx, sy)
    assert back == [960, 540]

    r = sp.rect_screen([100, 200, 300, 40])
    assert (r.x, r.y, r.w, r.h) == (1920 + 133, 267, 400, 53)


def test_config_manager_validation_and_persistence(tmp_path: Path):
    default_p = tmp_path / "config.default.yaml"
    user_p = tmp_path / "config.yaml"
    default_p.write_text(
        "base_resolution: [1920, 1080]\n"
        "strategy: {econ: fixed, min_gold: 10, interest_cap: 50, max_rolls: 50, level_to: 0}\n"
        "ocr: {match_threshold: 78}\n"
        "targets: {}\n",
        encoding="utf-8",
    )
    mgr = ConfigManager(path=user_p, default_path=default_p)
    assert user_p.exists()

    updated = mgr.update({"strategy": {"econ": "invalid", "min_gold": -5}, "ocr": {"match_threshold": 150}})
    assert updated["strategy"]["econ"] == "fixed"
    assert updated["strategy"]["min_gold"] == 0
    assert updated["ocr"]["match_threshold"] == 100

    mgr.replace_targets({"Jinx": 3, "Ahri": 15, "Bad": 0})
    reloaded = ConfigManager(path=user_p, default_path=default_p).get()
    assert reloaded["targets"] == {"Jinx": 3, "Ahri": 9}


def test_input_controller_dry_run_safe():
    inp = InputController(dry_run=True)
    inp.click(100, 200, settle=0.0, hover=0.0, hold=0.0, after=0.0)
    inp.drag(100, 200, 300, 400, mode="fastest")
    inp.press_key("d", hold=0.0, after=0.0)
    inp.release_all()
