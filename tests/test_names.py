"""Tests for the unified deterministic country and army name pool."""
from __future__ import annotations

from core.names import (
    load_name_pool,
    pick_army_name,
    pick_country_name,
    pick_rebel_country_name,
)
from core.state import ArmyState, GameState, army_payload
import mapgen


def test_name_pool_loads_and_generates_unique_country_names():
    pool = load_name_pool()
    assert len(pool["country_names"]["river_valley"]) >= 8
    assert len(pool["army_names"]["general"]) >= 20

    used: set[str] = set()
    for idx, archetype in enumerate(["river_valley", "maritime", "highland", "semiarid"] * 3):
        name = pick_country_name(archetype, used=used, seed=2026, index=idx)
        assert name and name not in used
        assert not name.startswith("国家")
        used.add(name)


def test_normalize_countries_replaces_blank_or_letter_placeholders_from_pool():
    normalized = mapgen.normalize_countries([
        {"name": "", "archetype": "river_valley"},
        {"name": "国家B", "archetype": "maritime"},
        {"name": "自定义古国", "archetype": "highland"},
    ])
    names = [item["name"] for item in normalized]
    assert names[0] and not names[0].startswith("国家")
    assert names[1] and not names[1].startswith("国家")
    assert names[2] == "自定义古国"
    assert len(set(names)) == 3


def test_new_army_draws_from_pool_and_fingerprint_ignores_cosmetic_army_name():
    state = GameState.new(seed=9191)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]

    a1 = country.new_army(tile=country.tiles[0], units={"MILITIA": 2})
    a2 = country.new_army(tile=country.tiles[0], units={"CANNON": 1})
    a3 = country.new_army(tile=country.tiles[0], units={"CAVALRY": 2})

    assert a1.name and a1.name != a1.army_id
    assert a2.name and a2.name != a2.army_id
    assert a3.name and a3.name != a3.army_id
    assert len({a1.name, a2.name, a3.name}) == 3

    # Legacy army without stored name still receives a pool display name in payload
    legacy = ArmyState(army_id=f"{cid}-A99", tile=country.tiles[0], units={"ARCHER": 2})
    payload = army_payload(legacy, country, state.config)
    assert payload["name"] and payload["name"] != legacy.army_id

    # Fingerprint must ignore cosmetic army names to preserve deterministic replay
    fp_before = state.fingerprint()
    a1.name = "自定义近卫军"
    assert state.fingerprint() == fp_before


def test_rebel_country_name_is_clean_and_unique():
    used = {"青原独立邦"}
    name = pick_rebel_country_name("青原城7", era_idx=2, used=used, seed=100, serial=2)
    assert name and name not in used
    assert "7" not in name
