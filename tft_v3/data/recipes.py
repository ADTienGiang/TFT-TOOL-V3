"""TFT base component definitions, 39 standard crafting recipes, and craft planner."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ComponentDef:
    id: str
    short: str
    name_vi: str
    name_en: str
    img: str


@dataclass(frozen=True, slots=True)
class RecipeDef:
    id: str
    name_vi: str
    name_en: str
    comp_a: str
    comp_b: str
    img: str


COMPONENTS: tuple[ComponentDef, ...] = (
    ComponentDef("DA_Component_BFSword", "bf", "Kiếm B.F.", "B.F. Sword", "tft-item/DA_Component_BFSword.png"),
    ComponentDef("DA_Component_RecurveBow", "bow", "Cung Gỗ", "Recurve Bow", "tft-item/DA_Component_RecurveBow.png"),
    ComponentDef("DA_Component_NeedlesslyLargeRod", "rod", "Gậy Quá Khổ", "Needlessly Large Rod", "tft-item/DA_Component_NeedlesslyLargeRod.png"),
    ComponentDef("DA_Component_TearOfTheGoddess", "tear", "Nước Mắt Nữ Thần", "Tear of the Goddess", "tft-item/DA_Component_TearOfTheGoddess.png"),
    ComponentDef("DA_Component_ChainVest", "vest", "Giáp Lưới", "Chain Vest", "tft-item/DA_Component_ChainVest.png"),
    ComponentDef("DA_Component_NegatronCloak", "cloak", "Áo Choàng Bạc", "Negatron Cloak", "tft-item/DA_Component_NegatronCloak.png"),
    ComponentDef("DA_Component_GiantsBelt", "belt", "Đai Khổng Lồ", "Giant's Belt", "tft-item/DA_Component_GiantsBelt.png"),
    ComponentDef("DA_Component_SparringGloves", "glove", "Găng Đấu Tập", "Sparring Gloves", "tft-item/DA_Component_SparringGloves.png"),
    ComponentDef("DA_Component_Spatula", "spat", "Xẻng Vàng", "Spatula", "tft-item/DA_Component_Spatula.png"),
    ComponentDef("DA_Component_FryingPan", "pan", "Chảo Vàng", "Frying Pan", "tft-item/DA_Component_FryingPan.png"),
)

COMPONENT_BY_ID: dict[str, ComponentDef] = {c.id: c for c in COMPONENTS}
COMPONENT_BY_SHORT: dict[str, ComponentDef] = {c.short: c for c in COMPONENTS}

# Standard 8x8 symmetric TFT crafting matrix (36 core items) + 3 Tactician items (Spatula/Pan)
# Verified against library_vi_vn.json item IDs in cache.
_RAW_RECIPES: tuple[tuple[str, str, str, str, str], ...] = (
    # B.F. Sword combinations
    ("DA_Deathblade", "Kiếm Tử Thần", "Deathblade", "bf", "bf"),
    ("DA_GiantSlayer", "Diệt Khổng Lồ", "Giant Slayer", "bf", "bow"),
    ("DA_HextechGunblade", "Kiếm Súng Hextech", "Hextech Gunblade", "bf", "rod"),
    ("DA_SpearOfShojin", "Ngọn Giáo Shojin", "Spear of Shojin", "bf", "tear"),
    ("DA_EdgeOfNight", "Áo Choàng Bóng Tối", "Edge of Night", "bf", "vest"),
    ("DA_Bloodthirster", "Huyết Kiếm", "Bloodthirster", "bf", "cloak"),
    ("DA_SteraksGage", "Móng Vuốt Sterak", "Sterak's Gage", "bf", "belt"),
    ("DA_InfinityEdge", "Vô Cực Kiếm", "Infinity Edge", "bf", "glove"),
    # Recurve Bow combinations
    ("DA_RedBuff", "Bùa Đỏ", "Red Buff", "bow", "bow"),
    ("DA_GuinsoosRageblade", "Cuồng Đao Guinsoo", "Guinsoo's Rageblade", "bow", "rod"),
    ("DA_VoidStaff", "Trượng Hư Vô", "Void Staff", "bow", "tear"),
    ("DA_TitansResolve", "Quyền Năng Khổng Lồ", "Titan's Resolve", "bow", "vest"),
    ("DA_KrakensFury", "Thịnh Nộ Thủy Quái", "Kraken's Fury", "bow", "cloak"),
    ("DA_NashorsTooth", "Nanh Nashor", "Nashor's Tooth", "bow", "belt"),
    ("DA_LastWhisper", "Cung Xanh", "Last Whisper", "bow", "glove"),
    # Needlessly Large Rod combinations
    ("DA_RabadonsDeathcap", "Mũ Phù Thủy Rabadon", "Rabadon's Deathcap", "rod", "rod"),
    ("DA_ArchangelsStaff", "Quyền Trượng Thiên Thần", "Archangel's Staff", "rod", "tear"),
    ("DA_Crownguard", "Vương Miện Hoàng Gia", "Crownguard", "rod", "vest"),
    ("DA_IonicSpark", "Nỏ Sét", "Ionic Spark", "rod", "cloak"),
    ("DA_Morellonomicon", "Quỷ Thư Morello", "Morellonomicon", "rod", "belt"),
    ("DA_JeweledGauntlet", "Găng Bảo Thạch", "Jeweled Gauntlet", "rod", "glove"),
    # Tear of the Goddess combinations
    ("DA_BlueBuff", "Bùa Xanh", "Blue Buff", "tear", "tear"),
    ("DA_ProtectorsVow", "Lời Thề Hộ Vệ", "Protector's Vow", "tear", "vest"),
    ("DA_AdaptiveHelm", "Mũ Thích Nghi", "Adaptive Helm", "tear", "cloak"),
    ("DA_SpiritVisage", "Giáp Tâm Linh", "Spirit Visage", "tear", "belt"),
    ("DA_HandOfJustice", "Bàn Tay Công Lý", "Hand of Justice", "tear", "glove"),
    # Chain Vest combinations
    ("DA_BrambleVest", "Áo Choàng Gai", "Bramble Vest", "vest", "vest"),
    ("DA_GargoyleStoneplate", "Thú Tượng Thạch Giáp", "Gargoyle Stoneplate", "vest", "cloak"),
    ("DA_SunfireCape", "Áo Choàng Lửa", "Sunfire Cape", "vest", "belt"),
    ("DA_SteadfastHeart", "Trái Tim Kiên Định", "Steadfast Heart", "vest", "glove"),
    # Negatron Cloak combinations
    ("DA_DragonsClaw", "Vuốt Rồng", "Dragon's Claw", "cloak", "cloak"),
    ("DA_Evenshroud", "Giáp Vai Nguyệt Thần", "Evenshroud", "cloak", "belt"),
    ("DA_Quicksilver", "Áo Choàng Thủy Ngân", "Quicksilver", "cloak", "glove"),
    # Giant's Belt combinations
    ("DA_WarmogsArmor", "Giáp Máu Warmog", "Warmog's Armor", "belt", "belt"),
    ("DA_StrikersFlail", "Chùy Đoản Côn", "Striker's Flail", "belt", "glove"),
    # Sparring Gloves combinations
    ("DA_ThiefsGloves", "Găng Đạo Tặc", "Thief's Gloves", "glove", "glove"),
    # Spatula / Frying Pan combinations
    ("DA_TacticiansCrown", "Vương Miện Chiến Thuật", "Tactician's Crown", "spat", "spat"),
    ("DA_TacticiansCape", "Áo Choàng Chiến Thuật", "Tactician's Cape", "spat", "pan"),
    ("DA_TacticiansShield", "Lá Chắn Chiến Thuật", "Tactician's Shield", "pan", "pan"),
)


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


RECIPES: tuple[RecipeDef, ...] = tuple(
    RecipeDef(
        id=item_id,
        name_vi=name_vi,
        name_en=name_en,
        comp_a=COMPONENT_BY_SHORT[sa].id,
        comp_b=COMPONENT_BY_SHORT[sb].id,
        img=f"tft-item/{item_id}.png",
    )
    for item_id, name_vi, name_en, sa, sb in _RAW_RECIPES
)

RECIPE_BY_ID: dict[str, RecipeDef] = {r.id: r for r in RECIPES}
RECIPE_BY_PAIR: dict[tuple[str, str], RecipeDef] = {
    _pair_key(r.comp_a, r.comp_b): r for r in RECIPES
}


def resolve_recipe(comp_a_id: str, comp_b_id: str) -> RecipeDef | None:
    return RECIPE_BY_PAIR.get(_pair_key(comp_a_id, comp_b_id))


def resolve_item_id(query: str) -> str | None:
    """Resolve an item by exact ID, Vietnamese name, or English name (case-insensitive)."""
    q = query.strip()
    if q in RECIPE_BY_ID or q in COMPONENT_BY_ID:
        return q
    ql = q.lower()
    for r in RECIPES:
        if r.name_vi.lower() == ql or r.name_en.lower() == ql or r.id.lower() == ql:
            return r.id
    for c in COMPONENTS:
        if c.name_vi.lower() == ql or c.name_en.lower() == ql or c.short == ql:
            return c.id
    return None


@dataclass(frozen=True, slots=True)
class CraftStep:
    """One concrete action to equip/combine items from detected left-bar slots onto a unit hex."""

    target_champion: str
    target_row: int
    target_col: int
    item_id: str
    item_name: str
    slot_indices: tuple[int, ...]  # 1 slot for direct completed item, 2 slots for component combine
    component_ids: tuple[str, ...]


def plan_item_crafts(
    detected_slots: list[tuple[int, str]],
    unit_desires: list[tuple[str, int, int, list[str]]],
) -> list[CraftStep]:
    """Pure planner matching available item-bar slots to desired unit items in priority order.

    Args:
        detected_slots: list of (slot_index, item_or_component_id) currently on the item bench.
        unit_desires: ordered list of (champion_name, row, col, [desired_item_id, ...]).

    Returns:
        Ordered list of CraftStep actions without reusing any slot index twice.
    """
    free_slots: dict[str, list[int]] = {}
    for slot_idx, item_id in detected_slots:
        free_slots.setdefault(item_id, []).append(slot_idx)

    steps: list[CraftStep] = []

    for champ, row, col, desired_ids in unit_desires:
        for raw_id in desired_ids:
            item_id = resolve_item_id(raw_id) or raw_id
            # Case 1: completed item (or exact desired item) already sitting on item bench
            if free_slots.get(item_id):
                s = free_slots[item_id].pop(0)
                rec = RECIPE_BY_ID.get(item_id)
                name = rec.name_vi if rec else item_id
                steps.append(
                    CraftStep(
                        target_champion=champ,
                        target_row=row,
                        target_col=col,
                        item_id=item_id,
                        item_name=name,
                        slot_indices=(s,),
                        component_ids=(item_id,),
                    )
                )
                continue

            # Case 2: craftable from two components on the item bench
            rec = RECIPE_BY_ID.get(item_id)
            if not rec:
                continue
            ca, cb = rec.comp_a, rec.comp_b
            if ca == cb:
                avail = free_slots.get(ca, [])
                if len(avail) >= 2:
                    s1 = avail.pop(0)
                    s2 = avail.pop(0)
                    steps.append(
                        CraftStep(
                            target_champion=champ,
                            target_row=row,
                            target_col=col,
                            item_id=rec.id,
                            item_name=rec.name_vi,
                            slot_indices=(s1, s2),
                            component_ids=(ca, cb),
                        )
                    )
            else:
                avail_a = free_slots.get(ca, [])
                avail_b = free_slots.get(cb, [])
                if avail_a and avail_b:
                    s1 = avail_a.pop(0)
                    s2 = avail_b.pop(0)
                    steps.append(
                        CraftStep(
                            target_champion=champ,
                            target_row=row,
                            target_col=col,
                            item_id=rec.id,
                            item_name=rec.name_vi,
                            slot_indices=(s1, s2),
                            component_ids=(ca, cb),
                        )
                    )

    return steps


def export_recipes_for_ui() -> dict:
    return {
        "components": [
            {"id": c.id, "short": c.short, "name_vi": c.name_vi, "name_en": c.name_en, "img": c.img}
            for c in COMPONENTS
        ],
        "recipes": [
            {
                "id": r.id,
                "name_vi": r.name_vi,
                "name_en": r.name_en,
                "comp_a": r.comp_a,
                "comp_b": r.comp_b,
                "img": r.img,
            }
            for r in RECIPES
        ],
    }
