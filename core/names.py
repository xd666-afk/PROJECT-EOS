"""Unified deterministic name pool for countries, rebel states, and field armies."""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Iterable

BASE_DIR = (
    Path(sys._MEIPASS)
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parents[1]
)
NAME_POOL_PATH = BASE_DIR / "config" / "name_pool.json"


@lru_cache(maxsize=1)
def load_name_pool() -> dict[str, Any]:
    return json.loads(NAME_POOL_PATH.read_text(encoding="utf-8"))


def name_pool_payload() -> dict[str, Any]:
    return deepcopy(load_name_pool())


def _stable_index(key: str, modulus: int) -> int:
    if modulus <= 1:
        return 0
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % modulus


def pick_country_name(
    archetype: str | None = None,
    *,
    used: Iterable[str] = (),
    seed: int = 0,
    index: int = 0,
) -> str:
    """Deterministically draw an unused country name from the configured pool."""
    pool = load_name_pool()["country_names"]
    taken = {str(item).strip() for item in used if str(item).strip()}
    primary = list(pool.get(archetype or "", ()))
    general = list(pool.get("general", ()))
    extras = [
        name
        for group, items in pool.items()
        if group not in (archetype, "general")
        for name in items
    ]
    ordered = primary + general + extras
    if not ordered:
        return f"曙光联邦{index + 1}"

    start = _stable_index(f"country:{seed}:{archetype}:{index}", len(ordered))
    for offset in range(len(ordered)):
        candidate = ordered[(start + offset) % len(ordered)]
        if candidate not in taken:
            return candidate

    base = ordered[start]
    suffix = 2
    while f"{base}·{suffix}" in taken:
        suffix += 1
    return f"{base}·{suffix}"


def pick_rebel_country_name(
    trigger_city_name: str,
    era_idx: int,
    *,
    used: Iterable[str] = (),
    seed: int = 0,
    serial: int = 1,
) -> str:
    """Draw a clean, evocative realm name for a newly seceded rebel state."""
    pool = load_name_pool()
    taken = {str(item).strip() for item in used if str(item).strip()}
    if era_idx >= 7:
        suffix = "共和国"
    elif era_idx >= 5:
        suffix = "自由领"
    else:
        suffix = "独立邦"

    cleaned_city = re.sub(r"[0-9]+$", "", str(trigger_city_name or "")).rstrip("城邦")
    candidates: list[str] = []
    if cleaned_city and len(cleaned_city) >= 2:
        candidates.append(f"{cleaned_city}{suffix}")

    roots = list(pool.get("rebel_roots", ()))
    if roots:
        start = _stable_index(f"rebel:{seed}:{serial}:{trigger_city_name}", len(roots))
        for offset in range(len(roots)):
            candidates.append(f"{roots[(start + offset) % len(roots)]}{suffix}")

    for candidate in candidates:
        if candidate not in taken:
            return candidate
    return pick_country_name(None, used=taken, seed=seed + serial * 31, index=serial)


def _army_category(units: dict[str, int] | None) -> str:
    if not units:
        return "general"
    if (units.get("CANNON", 0) or 0) > 0 or (units.get("SIEGE", 0) or 0) > 0 or (units.get("MUSKETEER", 0) or 0) > 0:
        return "artillery"
    if (units.get("CAVALRY", 0) or 0) > 0 or (units.get("CHARIOT", 0) or 0) > 0:
        return "cavalry"
    if (units.get("ARCHER", 0) or 0) > (units.get("MILITIA", 0) or 0) + (units.get("HEAVY_INFANTRY", 0) or 0):
        return "archer"
    return "general"


def pick_army_name(
    country_id: str,
    army_serial: int,
    units: dict[str, int] | None = None,
    *,
    used: Iterable[str] = (),
    seed: int = 0,
) -> str:
    """Deterministically draw a unique field army name from the army pool."""
    armies_pool = load_name_pool()["army_names"]
    taken = {str(item).strip() for item in used if str(item).strip()}
    cat = _army_category(units)
    primary = list(armies_pool.get(cat, ()))
    general = list(armies_pool.get("general", ()))
    ordered = primary + [n for n in general if n not in primary]
    if not ordered:
        return f"第{max(1, int(army_serial))}军团"

    start = _stable_index(f"army:{seed}:{country_id}:{army_serial}:{cat}", len(ordered))
    for offset in range(len(ordered)):
        candidate = ordered[(start + offset) % len(ordered)]
        if candidate not in taken:
            return candidate

    base = ordered[start]
    ordinal = max(2, int(army_serial))
    while f"第{ordinal}{base}" in taken:
        ordinal += 1
    return f"第{ordinal}{base}"
