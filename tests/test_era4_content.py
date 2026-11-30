"""Tests for Era 4 ('火药与大航海前夜 / Early Modern Age') content: firearms, cannons, policies, buildings, cross-region trade."""
from __future__ import annotations

from core.rules import RuleEngine
from core.state import GameState, siege_ledger
from core.terrain import is_water


def _setup_era4_world(seed: int = 4040):
    state = GameState.new(seed=seed)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cids = sorted(state.countries)
    a, b = cids[0], cids[1]
    for cid in (a, b):
        state.countries[cid].treasury = 2000.0
        state.countries[cid].food = 1000.0
    return state, engine, a, b


def test_firearms_and_cannon_gating_and_wall_breach():
    state, engine, a, b = _setup_era4_world()
    country_a = state.countries[a]
    country_b = state.countries[b]

    # Before unlocking gunpowder / siege_artillery, recruitment is rejected
    r1 = engine.apply_action(a, {"type": "MILITARY", "operation": "RECRUIT", "unit": "MUSKETEER", "strength": 1})
    r2 = engine.apply_action(a, {"type": "MILITARY", "operation": "RECRUIT", "unit": "CANNON", "strength": 1})
    assert not r1.accepted and r1.reason_code == "TECHNOLOGY_REQUIRED"
    assert not r2.accepted and r2.reason_code == "TECHNOLOGY_REQUIRED"

    # Unlock gunpowder & siege_artillery -> recruit succeeds
    country_a.known_techs = sorted(set(country_a.known_techs) | {"gunpowder", "siege_artillery"})
    ok1 = engine.apply_action(a, {"type": "MILITARY", "operation": "RECRUIT", "unit": "MUSKETEER", "strength": 2})
    ok2 = engine.apply_action(a, {"type": "MILITARY", "operation": "RECRUIT", "unit": "CANNON", "strength": 1})
    assert ok1.accepted, ok1.reason_text
    assert ok2.accepted, ok2.reason_text

    # Cannon breaches city walls & accelerates siege compared to equal-strength heavy infantry
    city_b = country_b.cities[0]
    country_b.buildings[city_b.center] = "WALL"
    country_b.armies.clear()
    siege_tile = next(t for t in state.world.neighbors(*city_b.center) if state.world.tile(t).get("land"))

    army_inf = country_a.new_army(tile=siege_tile, units={"HEAVY_INFANTRY": 1})
    ledger_inf = siege_ledger(
        state.countries, country_b, city_b, state.config,
        siege={"attacker": a, "armies": [army_inf.army_id], "progress": 0.0, "started_day": 0},
    )
    army_can = country_a.new_army(tile=siege_tile, units={"CANNON": 1})
    ledger_can = siege_ledger(
        state.countries, country_b, city_b, state.config,
        siege={"attacker": a, "armies": [army_can.army_id], "progress": 0.0, "started_day": 0},
    )
    assert ledger_inf is not None and ledger_can is not None
    assert ledger_can["attack_power"] > ledger_inf["attack_power"]
    assert ledger_can["defense_power"] < ledger_inf["defense_power"]
    assert ledger_can["daily"] > ledger_inf["daily"]


def test_era4_policies_buildings_and_cross_region_trade():
    state, engine, a, b = _setup_era4_world()
    country_a = state.countries[a]

    # Policies gated by tech
    rej_c = engine.apply_action(a, {"type": "SET_POLICY", "priority": "CENTRALIZATION"})
    rej_m = engine.apply_action(a, {"type": "SET_POLICY", "priority": "MERCANTILISM"})
    assert not rej_c.accepted and rej_c.reason_code == "TECHNOLOGY_REQUIRED"
    assert not rej_m.accepted and rej_m.reason_code == "TECHNOLOGY_REQUIRED"

    # Unlock centralization, mercantilism, oceanic_navigation, gunpowder
    country_a.known_techs = sorted(
        set(country_a.known_techs) | {"centralization", "mercantilism", "oceanic_navigation", "gunpowder"}
    )
    assert engine.apply_action(a, {"type": "SET_POLICY", "priority": "CENTRALIZATION"}).accepted
    assert engine.apply_action(a, {"type": "SET_POLICY", "priority": "MERCANTILISM"}).accepted

    # Build FOUNDRY on dry land and TRADE_PORT on a coastal/river-bank tile
    land_tiles = [
        t for t in country_a.tiles
        if state.world.tile(t).get("land")
        and not is_water(state.world.tile(t))
        and country_a.buildings.get(t) in (None, "ROAD")
        and state.world.tile(t)["biome"] in state.config["buildings"]["TRADE_PORT"]["allowed_biomes"]
    ]
    water_adj_tiles = [
        t for t in land_tiles
        if any(is_water(state.world.tiles.get(nb)) for nb in state.world.neighbors(*t))
    ]
    assert len(land_tiles) >= 2 and len(water_adj_tiles) >= 1
    port_tile = water_adj_tiles[0]
    foundry_tile = next(t for t in land_tiles if t != port_tile)
    b1 = engine.apply_action(a, {"type": "BUILD", "tile": {"col": foundry_tile[0], "row": foundry_tile[1]}, "building": "FOUNDRY"})
    b2 = engine.apply_action(a, {"type": "BUILD", "tile": {"col": port_tile[0], "row": port_tile[1]}, "building": "TRADE_PORT"})
    assert b1.accepted, b1.reason_text
    assert b2.accepted, b2.reason_text

    # Active TRADE pact + oceanic_navigation/mercantilism generates cross-region trade income
    state.pacts["PACT-ERA4-TRADE"] = {
        "proposal_id": "PACT-ERA4-TRADE",
        "sender": a,
        "target": b,
        "pact": "TRADE",
        "status": "ACTIVE",
        "created_day": 0,
        "expires_day": 999,
    }
    engine.step_day(force=True)
    assert country_a.last_economy.get("cross_region_trade_income", 0.0) > 0.0
