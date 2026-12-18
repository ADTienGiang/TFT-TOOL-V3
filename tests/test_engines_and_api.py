"""Tests for AutoRoll decision engine, Board Flip, Item Crafting planner, Scout, and HTTP UI server."""

from __future__ import annotations

import json
import urllib.request

from tft_v3.config import ConfigManager, ScreenSpace
from tft_v3.data.recipes import plan_item_crafts, resolve_recipe
from tft_v3.engines.board import compute_mirror_pairs
from tft_v3.engines.roller import decide_roll_step
from tft_v3.engines.scout import compute_scout_points, summarize_board_bias
from tft_v3.engines.state import BoardStateTracker
from tft_v3.vision.reader import ShopSlotRead


def _slot(idx: int, name: str | None, cost: int = 1, empty: bool = False) -> ShopSlotRead:
    return ShopSlotRead(idx, name or "", name, 98.0 if name else 0.0, cost, empty)


def test_roll_decision_modes():
    champs = {"Jinx": 4, "Leona": 4, "Zoe": 1, "Janna": 5}
    slots_with_jinx = [
        _slot(0, "Zoe", 1),
        _slot(1, "Jinx", 4),
        _slot(2, "Leona", 4),
        _slot(3, None, 0, empty=True),
        _slot(4, "Jinx", 4),
    ]

    # Buys multiple matching targets within gold budget
    dec = decide_roll_step(
        gold=10,
        level=8,
        slots=slots_with_jinx,
        remaining_targets={"Jinx": 2, "Leona": 1},
        champions=champs,
        strategy={"econ": "fixed", "min_gold": 10, "max_rolls": 50, "level_to": 0, "roll_gate": {}},
        rolls_done=0,
    )
    assert dec.action == "buy"
    assert dec.slot_indices == (1, 2)  # 4g + 4g = 8g <= 10g; 3rd slot would need 12g

    # Slow roll waits at 51g (since 51 - 2 = 49 < 50), rolls at 52g
    no_hits = [_slot(i, "Zoe", 1) for i in range(5)]
    dec_wait = decide_roll_step(
        gold=51,
        level=7,
        slots=no_hits,
        remaining_targets={"Jinx": 1},
        champions=champs,
        strategy={"econ": "slow_roll", "min_gold": 10, "interest_cap": 50, "max_rolls": 50, "level_to": 0, "roll_gate": {}},
        rolls_done=0,
    )
    assert dec_wait.action == "wait"

    dec_roll = decide_roll_step(
        gold=52,
        level=7,
        slots=no_hits,
        remaining_targets={"Jinx": 1},
        champions=champs,
        strategy={"econ": "slow_roll", "min_gold": 10, "interest_cap": 50, "max_rolls": 50, "level_to": 0, "roll_gate": {}},
        rolls_done=0,
    )
    assert dec_roll.action == "roll"

    # Roll gate blocks rolling for 5-cost when level < 9
    dec_gated = decide_roll_step(
        gold=60,
        level=8,
        slots=no_hits,
        remaining_targets={"Janna": 1},
        champions=champs,
        strategy={"econ": "fixed", "min_gold": 10, "max_rolls": 50, "level_to": 0, "roll_gate": {"5": 9}},
        rolls_done=0,
    )
    assert dec_gated.action == "wait"

    # Level-to buys XP before rolling
    dec_lvl = decide_roll_step(
        gold=30,
        level=7,
        slots=no_hits,
        remaining_targets={"Jinx": 1},
        champions=champs,
        strategy={"econ": "fixed", "min_gold": 10, "max_rolls": 50, "level_to": 8, "roll_gate": {}},
        rolls_done=0,
    )
    assert dec_lvl.action == "level"

    # All-in rolls down to 2g and stops at 1g
    dec_allin_go = decide_roll_step(
        gold=2,
        level=8,
        slots=no_hits,
        remaining_targets={"Jinx": 1},
        champions=champs,
        strategy={"econ": "fixed", "min_gold": 50, "max_rolls": 50, "level_to": 0, "roll_gate": {}},
        rolls_done=0,
        force_all_in=True,
    )
    assert dec_allin_go.action == "roll"

    dec_allin_stop = decide_roll_step(
        gold=1,
        level=8,
        slots=no_hits,
        remaining_targets={"Jinx": 1},
        champions=champs,
        strategy={"econ": "fixed", "min_gold": 50, "max_rolls": 50, "level_to": 0, "roll_gate": {}},
        rolls_done=0,
        force_all_in=True,
    )
    assert dec_allin_stop.action == "stop"


def test_board_mirror_flip_planner():
    # (0,3) is center -> ignored; (3,0) & (3,6) both occupied -> 1 swap; (0,1) only -> 1 move; (1,5) only -> 1 move
    moves = compute_mirror_pairs({(0, 3), (3, 0), (3, 6), (0, 1), (1, 5)})
    assert ((0, 3), (0, 3)) not in moves
    assert ((3, 0), (3, 6)) in moves
    assert ((0, 1), (0, 5)) in moves
    assert ((1, 5), (1, 1)) in moves
    assert len(moves) == 3


def test_item_crafting_planner_no_slot_reuse():
    rec = resolve_recipe("DA_Component_BFSword", "DA_Component_SparringGloves")
    assert rec is not None and rec.id == "DA_InfinityEdge"

    detected = [
        (0, "DA_Component_BFSword"),
        (1, "DA_Component_SparringGloves"),
        (2, "DA_Component_GiantsBelt"),
        (3, "DA_Component_GiantsBelt"),
        (4, "DA_GuinsoosRageblade"),  # completed item directly on bench
    ]
    desires = [
        ("Jinx", 3, 0, ["DA_GuinsoosRageblade", "DA_InfinityEdge"]),
        ("Leona", 0, 3, ["DA_WarmogsArmor", "DA_InfinityEdge"]),  # second IE cannot reuse slots 0,1
    ]
    steps = plan_item_crafts(detected, desires)
    assert [(s.target_champion, s.item_id, s.slot_indices) for s in steps] == [
        ("Jinx", "DA_GuinsoosRageblade", (4,)),
        ("Jinx", "DA_InfinityEdge", (0, 1)),
        ("Leona", "DA_WarmogsArmor", (2, 3)),
    ]


def test_state_tracker_and_scout_helpers():
    tr = BoardStateTracker()
    tr.record_purchase("Jinx", 4)
    tr.record_purchase("Jinx", 4)
    assert tr.remaining_targets({"Jinx": 3}) == {"Jinx": 1}
    assert tr.bench_snapshot().count("Jinx") == 2
    tr.record_purchase("Jinx", 4)
    # 3 copies merge into 1 upgraded 2-star unit on bench
    assert tr.remaining_targets({"Jinx": 3}) == {}
    assert tr.bench_snapshot().count("Jinx") == 1
    # Continue to 9 copies -> merges to 1 three-star unit on bench
    for _ in range(6):
        tr.record_purchase("Jinx", 4)
    assert tr.bench_snapshot().count("Jinx") == 1

    cfg = ConfigManager().get()
    space = ScreenSpace(1920, 1080, 0, 0, 1920, 1080)
    pts = compute_scout_points(space, cfg)
    assert len(pts) == 7
    assert pts[0][1] < pts[6][1]

    left_n, right_n, bias = summarize_board_bias([(3, 0), (3, 1), (0, 3), (0, 5)])
    assert left_n == 2 and right_n == 1 and bias == "Trái"


def test_embedded_http_ui_server_endpoints():
    from tft_v3.engines.orchestrator import AppOrchestrator
    from tft_v3.ui.api import DesktopAPI
    from tft_v3.ui.desktop import start_local_server

    class _DummyOverlay:
        def update_config(self, _cfg):
            pass

        def update_state(self, _st):
            pass

    orch = AppOrchestrator()
    server = None
    try:
        api = DesktopAPI(orch, _DummyOverlay())  # type: ignore[arg-type]
        server, url = start_local_server(api, port=0)

        with urllib.request.urlopen(url, timeout=5) as r:
            assert r.status == 200
            html = r.read().decode("utf-8")
            assert "TFT TOOL V3" in html

        req = urllib.request.Request(
            f"{url}api/get_bootstrap",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 200
            boot = json.loads(r.read().decode("utf-8"))
            assert len(boot["comps"]) >= 2
            assert boot["diagnostics"]["ocr_ready"] is True
            assert len(boot["recipes"]["recipes"]) == 39
    finally:
        if server:
            server.shutdown()
        orch.shutdown()
