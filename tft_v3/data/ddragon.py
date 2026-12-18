"""TFT seasonal data loader and Riot Data Dragon / CommunityDragon synchronizer."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import requests

from ..logger import get_logger
from ..paths import cache_dir, images_dir

log = get_logger("ddragon")

DDRAGON_VERSIONS_URL = "https://ddragon.leagueoflegends.com/api/versions.json"
DDRAGON_BASE = "https://ddragon.leagueoflegends.com/cdn"
CDRAGON_TFT_BASE = "https://raw.communitydragon.org/latest/cdragon/tft"


def library_file(lang: str = "vi_vn") -> Path:
    return cache_dir() / f"library_{lang.lower()}.json"


def load_library(lang: str = "vi_vn") -> dict[str, Any]:
    p = library_file(lang)
    if not p.exists():
        # Fall back to any cached library file
        for cand in sorted(cache_dir().glob("library_*.json")):
            p = cand
            break
    if not p.exists():
        return {
            "set": 0,
            "version": "unknown",
            "source": "empty",
            "lang": lang,
            "champions": [],
            "traits": [],
            "items": [],
            "augments": [],
            "fetched_at": 0,
        }
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def extract_champion_costs(lib: dict[str, Any]) -> dict[str, int]:
    """Return {champion_name: cost} map sorted by cost then name."""
    out: dict[str, int] = {}
    champs = sorted(
        lib.get("champions", []),
        key=lambda c: (int(c.get("cost", 1)), str(c.get("name", ""))),
    )
    for c in champs:
        name = str(c.get("name", "")).strip()
        cost = int(c.get("cost", 0))
        if name and cost > 0:
            out[name] = cost
    return out


def _detect_latest_set_number(champ_entries: list[dict[str, Any]]) -> int:
    counts: dict[int, int] = {}
    for entry in champ_entries:
        cid = str(entry.get("id", ""))
        m = re.search(r"(?:TFT|DA_[^\d]*)(\d{1,2})", cid)
        if m:
            num = int(m.group(1))
            if 1 <= num <= 99:
                counts[num] = counts.get(num, 0) + 1
    if not counts:
        return 0
    return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]


def _classify_item(item_id: str, name: str) -> str:
    low_id = item_id.lower()
    if "component" in low_id:
        return "Thành phần"
    if "emblem" in low_id:
        return "Ấn"
    if "radiant" in low_id:
        return "Ánh Sáng"
    if "artifact" in low_id:
        return "Tạo Tác"
    if "consumable" in low_id:
        return "Tiêu hao"
    return "Hoàn chỉnh"


def _download_image(url: str, dest: Path, timeout: float = 12.0) -> bool:
    if dest.exists() and dest.stat().st_size > 100:
        return True
    try:
        resp = requests.get(url, timeout=timeout)
        if resp.status_code == 200 and len(resp.content) > 100:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(resp.content)
            return True
    except Exception:
        pass
    return False


def sync_from_ddragon(
    lang: str = "vi_vn",
    download_icons: bool = True,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Fetch latest TFT patch metadata from Riot Data Dragon and optionally cache icons."""
    locale = "vi_VN" if lang.lower().startswith("vi") else "en_US"

    def _emit(msg: str) -> None:
        log.info(msg)
        if progress_cb:
            try:
                progress_cb(msg)
            except Exception:
                pass

    _emit("Đang lấy phiên bản mới nhất từ Riot Data Dragon...")
    versions = requests.get(DDRAGON_VERSIONS_URL, timeout=15).json()
    if not versions:
        raise RuntimeError("Data Dragon returned empty versions list")
    version = str(versions[0])
    _emit(f"Phát hiện patch {version} ({locale}), đang tải dữ liệu TFT...")

    base_data = f"{DDRAGON_BASE}/{version}/data/{locale}"
    champ_json = requests.get(f"{base_data}/tft-champion.json", timeout=20).json()
    trait_json = requests.get(f"{base_data}/tft-trait.json", timeout=20).json()
    item_json = requests.get(f"{base_data}/tft-item.json", timeout=20).json()
    try:
        aug_json = requests.get(f"{base_data}/tft-augments.json", timeout=20).json()
    except Exception:
        aug_json = {"data": {}}

    raw_champs = list(champ_json.get("data", {}).values())
    set_num = _detect_latest_set_number(raw_champs)

    # Filter champions belonging to the dominant active set when tier/cost is valid
    champions: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    icon_tasks: list[tuple[str, Path]] = []

    for c in raw_champs:
        cid = str(c.get("id", ""))
        name = str(c.get("name", "")).strip()
        cost = int(c.get("tier", 0) or 0)
        if not name or cost <= 0 or name in seen_names:
            continue
        if set_num and not re.search(rf"{set_num}\b|TFT{set_num}_|{set_num}_", cid):
            # Keep entries that explicitly carry the active set number if available
            if any(re.search(rf"(?:TFT|DA_[^\d]*){set_num}", str(x.get("id", ""))) for x in raw_champs):
                if str(set_num) not in cid:
                    continue
        img_full = c.get("image", {}).get("full", "")
        rel_img = f"tft-champion/{img_full}" if img_full else ""
        champions.append(
            {
                "id": cid,
                "name": name,
                "cost": cost,
                "img": rel_img,
                "traits": [],
            }
        )
        seen_names.add(name)
        if download_icons and img_full:
            icon_tasks.append((f"{DDRAGON_BASE}/{version}/img/tft-champion/{img_full}", images_dir() / rel_img))

    # Fallback: if strict set filter produced too few champs, include all positive-tier champs
    if len(champions) < 30:
        champions.clear()
        seen_names.clear()
        for c in raw_champs:
            name = str(c.get("name", "")).strip()
            cost = int(c.get("tier", 0) or 0)
            if not name or cost <= 0 or name in seen_names:
                continue
            img_full = c.get("image", {}).get("full", "")
            rel_img = f"tft-champion/{img_full}" if img_full else ""
            champions.append(
                {"id": str(c.get("id", "")), "name": name, "cost": cost, "img": rel_img, "traits": []}
            )
            seen_names.add(name)
            if download_icons and img_full:
                icon_tasks.append((f"{DDRAGON_BASE}/{version}/img/tft-champion/{img_full}", images_dir() / rel_img))

    traits: list[dict[str, Any]] = []
    for t in trait_json.get("data", {}).values():
        tid = str(t.get("id", ""))
        name = str(t.get("name", "")).strip()
        if not name:
            continue
        img_full = t.get("image", {}).get("full", "")
        rel_img = f"tft-trait/{img_full}" if img_full else ""
        traits.append({"id": tid, "name": name, "img": rel_img, "desc": "", "effects": [], "champions": []})
        if download_icons and img_full:
            icon_tasks.append((f"{DDRAGON_BASE}/{version}/img/tft-trait/{img_full}", images_dir() / rel_img))

    items: list[dict[str, Any]] = []
    for it in item_json.get("data", {}).values():
        iid = str(it.get("id", ""))
        name = str(it.get("name", "")).strip()
        if not name:
            continue
        img_full = it.get("image", {}).get("full", "")
        rel_img = f"tft-item/{img_full}" if img_full else ""
        items.append(
            {
                "id": iid,
                "name": name,
                "img": rel_img,
                "category": _classify_item(iid, name),
                "desc": "",
                "from": [],
            }
        )
        if download_icons and img_full:
            icon_tasks.append((f"{DDRAGON_BASE}/{version}/img/tft-item/{img_full}", images_dir() / rel_img))

    augments: list[dict[str, Any]] = []
    for a in aug_json.get("data", {}).values():
        aid = str(a.get("id", ""))
        name = str(a.get("name", "")).strip()
        if not name:
            continue
        img_full = a.get("image", {}).get("full", "")
        rel_img = f"tft-augment/{img_full}" if img_full else ""
        augments.append({"id": aid, "name": name, "img": rel_img, "desc": str(a.get("desc", ""))})

    # Optional enrichment from CommunityDragon (traits per champion + item recipes)
    try:
        cd_lang = "vi_vn" if lang.lower().startswith("vi") else "en_us"
        cd_resp = requests.get(f"{CDRAGON_TFT_BASE}/{cd_lang}.json", timeout=20)
        if cd_resp.status_code == 200:
            cd_data = cd_resp.json()
            sets = cd_data.get("sets", {})
            target_set = sets.get(str(set_num)) if str(set_num) in sets else None
            if not target_set and sets:
                max_k = max((int(k) for k in sets if k.isdigit()), default=0)
                target_set = sets.get(str(max_k))
            if target_set:
                trait_by_champ = {
                    str(c.get("name", "")).strip(): list(c.get("traits", []))
                    for c in target_set.get("champions", [])
                }
                for ch in champions:
                    if ch["name"] in trait_by_champ:
                        ch["traits"] = trait_by_champ[ch["name"]]
    except Exception:
        log.debug("CommunityDragon enrichment skipped (offline or schema mismatch)")

    if download_icons and icon_tasks:
        missing = [(u, p) for u, p in icon_tasks if not p.exists()]
        if missing:
            _emit(f"Đang tải {len(missing)} icon mới...")
            with ThreadPoolExecutor(max_workers=12) as pool:
                list(pool.map(lambda pair: _download_image(pair[0], pair[1]), missing))

    champions.sort(key=lambda c: (c["cost"], c["name"]))
    lib = {
        "set": set_num,
        "version": version,
        "source": "Riot Data Dragon",
        "lang": lang.lower(),
        "champions": champions,
        "traits": traits,
        "items": items,
        "augments": augments,
        "fetched_at": int(time.time()),
    }

    dest = library_file(lang)
    tmp = dest.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, indent=2)
    tmp.replace(dest)
    _emit(f"Đồng bộ xong patch {version}: {len(champions)} tướng, {len(items)} đồ, {len(traits)} tộc/hệ.")
    return lib
