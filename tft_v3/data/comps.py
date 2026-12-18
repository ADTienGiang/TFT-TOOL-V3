"""Local Team Builder / Comp Preset storage with board positions, target copies, and BIS items."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..paths import comps_path


@dataclass
class CompUnit:
    champion: str
    row: int  # 0 (frontline) .. 3 (backline)
    col: int  # 0 (left) .. 6 (right)
    copies: int = 3  # 1=1*, 3=2*, 9=3*
    priority: int = 1  # 1=core carry/tank, 2=flex, 3=filler
    items: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CompUnit":
        return cls(
            champion=str(d.get("champion", "")).strip(),
            row=max(0, min(3, int(d.get("row", 0)))),
            col=max(0, min(6, int(d.get("col", 0)))),
            copies=max(1, min(9, int(d.get("copies", 3)))),
            priority=max(1, min(3, int(d.get("priority", 1)))),
            items=[str(x) for x in d.get("items", []) if x][:3],
        )


@dataclass
class TeamComp:
    id: str
    name: str
    playstyle: str = "fast8"  # reroll | fast8 | fast9 | standard
    target_level: int = 8
    min_gold: int = 10
    econ: str = "fixed"
    notes: str = ""
    units: list[CompUnit] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "playstyle": self.playstyle,
            "target_level": self.target_level,
            "min_gold": self.min_gold,
            "econ": self.econ,
            "notes": self.notes,
            "units": [asdict(u) for u in self.units],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TeamComp":
        return cls(
            id=str(d.get("id") or uuid.uuid4().hex[:10]),
            name=str(d.get("name", "Đội hình mới")).strip() or "Đội hình mới",
            playstyle=str(d.get("playstyle", "fast8")),
            target_level=max(0, min(10, int(d.get("target_level", 8)))),
            min_gold=max(0, int(d.get("min_gold", 10))),
            econ=str(d.get("econ", "fixed")),
            notes=str(d.get("notes", "")),
            units=[CompUnit.from_dict(u) for u in d.get("units", []) if u.get("champion")],
        )

    def to_targets(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for u in self.units:
            out[u.champion] = max(out.get(u.champion, 0), u.copies)
        return out

    def item_desires(self) -> list[tuple[str, int, int, list[str]]]:
        ordered = sorted(self.units, key=lambda u: (u.priority, u.row))
        return [(u.champion, u.row, u.col, list(u.items)) for u in ordered if u.items]


def _seed_default_comps() -> list[TeamComp]:
    """Starter Set 19 presets using verified champion & item IDs from cache."""
    return [
        TeamComp(
            id="set19-jinx-fast8",
            name="Fast 8 Jinx + Leona Carry",
            playstyle="fast8",
            target_level=8,
            min_gold=10,
            econ="fixed",
            notes="Lên 8 ở 4-2, roll tìm Jinx 2* và hàng tank 4 vàng.",
            units=[
                CompUnit("Leona", row=0, col=3, copies=3, priority=1, items=["DA_GargoyleStoneplate", "DA_WarmogsArmor", "DA_BrambleVest"]),
                CompUnit("Garen", row=0, col=2, copies=3, priority=2, items=["DA_SunfireCape"]),
                CompUnit("Zac", row=0, col=4, copies=3, priority=2, items=["DA_IonicSpark"]),
                CompUnit("Thresh", row=0, col=5, copies=3, priority=2, items=[]),
                CompUnit("Jinx", row=3, col=0, copies=3, priority=1, items=["DA_GuinsoosRageblade", "DA_InfinityEdge", "DA_LastWhisper"]),
                CompUnit("Ahri", row=3, col=6, copies=3, priority=2, items=["DA_SpearOfShojin", "DA_JeweledGauntlet"]),
                CompUnit("Mel", row=3, col=5, copies=3, priority=2, items=[]),
                CompUnit("Janna", row=3, col=3, copies=1, priority=3, items=[]),
            ],
        ),
        TeamComp(
            id="set19-kaisa-reroll",
            name="Slow Roll 7 Kai'Sa + Braum",
            playstyle="reroll",
            target_level=7,
            min_gold=50,
            econ="slow_roll",
            notes="Giữ trên 50 vàng ở cấp 7 slow roll Kai'Sa 3* & Braum 3*.",
            units=[
                CompUnit("Braum", row=0, col=3, copies=9, priority=1, items=["DA_WarmogsArmor", "DA_DragonsClaw", "DA_BrambleVest"]),
                CompUnit("Amumu", row=0, col=2, copies=3, priority=2, items=["DA_SunfireCape"]),
                CompUnit("Swain", row=0, col=4, copies=3, priority=2, items=["DA_Evenshroud"]),
                CompUnit("Ekko", row=1, col=1, copies=3, priority=2, items=[]),
                CompUnit("Kai'Sa", row=3, col=6, copies=9, priority=1, items=["DA_SpearOfShojin", "DA_InfinityEdge", "DA_GiantSlayer"]),
                CompUnit("Senna", row=3, col=5, copies=3, priority=2, items=["DA_LastWhisper"]),
                CompUnit("Syndra", row=3, col=0, copies=3, priority=2, items=["DA_Morellonomicon"]),
            ],
        ),
    ]


class CompStore:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path or comps_path()
        self._lock = threading.RLock()
        self._comps: list[TeamComp] = []
        self.reload()

    def reload(self) -> list[TeamComp]:
        with self._lock:
            if not self._path.exists():
                self._comps = _seed_default_comps()
                self._save()
                return list(self._comps)
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                self._comps = [TeamComp.from_dict(x) for x in raw if isinstance(x, dict)]
            except Exception:
                self._comps = _seed_default_comps()
            return list(self._comps)

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        payload = [c.to_dict() for c in self._comps]
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock:
            return [c.to_dict() for c in self._comps]

    def get(self, comp_id: str) -> TeamComp | None:
        with self._lock:
            for c in self._comps:
                if c.id == comp_id:
                    return c
            return None

    def upsert(self, data: dict[str, Any]) -> dict[str, Any]:
        comp = TeamComp.from_dict(data)
        with self._lock:
            for idx, existing in enumerate(self._comps):
                if existing.id == comp.id:
                    self._comps[idx] = comp
                    self._save()
                    return comp.to_dict()
            self._comps.append(comp)
            self._save()
            return comp.to_dict()

    def delete(self, comp_id: str) -> bool:
        with self._lock:
            before = len(self._comps)
            self._comps = [c for c in self._comps if c.id != comp_id]
            if len(self._comps) != before:
                self._save()
                return True
            return False
