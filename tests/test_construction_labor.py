"""Tests for Model-A fixed-slot construction queue, road synergy/tiers, and unified labor/manpower."""
from __future__ import annotations

from pathlib import Path

from core.construction import (
    max_construction_slots,
    preview_building,
    tile_construction_speed_factor,
    tile_road_tier,
)
from core.labor import DEFAULT_LABOR_CONFIG, labor_settings, labor_snapshot, manpower_check, sector_labor_factor
from core.replay import replay_saved_actions
from core.rules import RuleEngine
from core.state import GameState
from core.terrain import is_water
from worldgen import hex_distance


def _fresh_engine(seed: int = 2026) -> tuple[GameState, RuleEngine, str]:
    state = GameState.new(seed=seed)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]
    country.treasury = 1000.0
    country.food = 500.0
    return state, engine, cid


def _farmable_tiles(state: GameState, country) -> list[tuple[int, int]]:
    allowed = set(state.config["buildings"]["FARM"]["allowed_biomes"])
    tiles = []
    for coord in country.tiles:
        tile = state.world.tile(coord)
        if not tile.get("land") or is_water(tile):
            continue
        if tile["biome"] not in allowed or tile["biome"] == "desert":
            continue
        if country.buildings.get(coord) not in (None, "ROAD"):
            continue
        tiles.append(coord)
    return tiles


def test_fixed_slot_queue_and_tech_slot_expansion():
    state, engine, cid = _fresh_engine()
    country = state.countries[cid]
    tiles = _farmable_tiles(state, country)
    assert len(tiles) >= 4
    assert max_construction_slots(country, state.config) == 2

    pids = []
    for coord in tiles[:4]:
        res = engine.apply_action(cid, {"type": "BUILD", "tile": {"col": coord[0], "row": coord[1]}, "building": "FARM"})
        assert res.accepted, res.reason_text
        pids.append(res.effects["project_id"])

    statuses = [p["status"] for p in country.projects]
    assert statuses == ["active", "active", "queued", "queued"]

    before = [p["remaining_days"] for p in country.projects]
    engine.step_day(force=True)
    after = [p["remaining_days"] for p in country.projects]

    assert after[0] < before[0]
    assert after[1] < before[1]
    assert after[2] == before[2]
    assert after[3] == before[3]

    # Unlocking bureaucracy grants +1 construction slot (2 -> 3)
    country.known_techs = sorted(set(country.known_techs) | {"bureaucracy"})
    assert max_construction_slots(country, state.config) == 3
    engine.step_day(force=True)
    assert country.projects[2]["status"] == "active"
    assert country.projects[2]["remaining_days"] < before[2]
    assert country.projects[3]["status"] == "queued"


def test_queue_pause_prioritize_and_cancel_refund():
    state, engine, cid = _fresh_engine()
    country = state.countries[cid]
    tiles = _farmable_tiles(state, country)
    assert len(tiles) >= 3

    pids = []
    for coord in tiles[:3]:
        res = engine.apply_action(cid, {"type": "BUILD", "tile": {"col": coord[0], "row": coord[1]}, "building": "FARM"})
        assert res.accepted
        pids.append(res.effects["project_id"])

    # Pause project 0 -> project 2 becomes active
    res = engine.apply_action(cid, {"type": "PAUSE_PROJECT", "project_id": pids[0]})
    assert res.accepted
    assert country.projects[0]["status"] == "paused"
    assert country.projects[2]["status"] == "active"

    # Resume project 0, then prioritize project 2 to index 0
    assert engine.apply_action(cid, {"type": "RESUME_PROJECT", "project_id": pids[0]}).accepted
    assert engine.apply_action(cid, {"type": "PRIORITIZE_PROJECT", "project_id": pids[2]}).accepted
    assert country.projects[0]["project_id"] == pids[2]
    assert country.projects[0]["status"] == "active"

    # Cancel project 2 before any work -> refunds 60% of 18.0 = 10.8
    treasury_before = country.treasury
    cancel_res = engine.apply_action(cid, {"type": "CANCEL_PROJECT", "project_id": pids[2]})
    assert cancel_res.accepted
    assert abs(cancel_res.effects["refund"] - 10.8) < 1e-6
    assert abs(country.treasury - (treasury_before + 10.8)) < 1e-6
    assert all(p["project_id"] != pids[2] for p in country.projects)


def test_road_synergy_and_road_tier_upgrades():
    state, engine, cid = _fresh_engine()
    country = state.countries[cid]
    city_center = tuple(country.cities[0].center)
    tiles = _farmable_tiles(state, country)
    connected_tile = next((t for t in tiles if hex_distance(t, city_center) <= 1), None)
    unconnected_tile = next(
        (
            t for t in tiles
            if not tile_construction_speed_factor(state, country, t, "FARM")[1]
        ),
        None,
    )
    assert connected_tile is not None
    speed_conn, is_conn = tile_construction_speed_factor(state, country, connected_tile, "FARM")
    assert is_conn is True
    assert speed_conn >= 1.25

    quote = preview_building(state, country, connected_tile, "FARM")
    assert quote["valid"] is True
    assert quote["road_connected"] is True
    assert quote["road_speed_factor"] >= 1.25

    if unconnected_tile is not None:
        speed_unconn, is_unconn = tile_construction_speed_factor(state, country, unconnected_tile, "FARM")
        assert is_unconn is False
        assert speed_conn > speed_unconn

    # Add a built road tile and test tier 2 & tier 3 upgrades
    road_tile = connected_tile
    country.roads.add(road_tile)
    assert tile_road_tier(country, road_tile) == 1

    # Without engineering tech, tier 2 upgrade is rejected
    reject = engine.apply_action(cid, {"type": "UPGRADE_ROAD", "tile": {"col": road_tile[0], "row": road_tile[1]}})
    assert not reject.accepted
    assert reject.reason_code == "TECHNOLOGY_REQUIRED"

    # Unlock engineering -> upgrade to Tier 2 (paved_road)
    country.known_techs = sorted(set(country.known_techs) | {"engineering"})
    ok = engine.apply_action(cid, {"type": "UPGRADE_ROAD", "tile": {"col": road_tile[0], "row": road_tile[1]}})
    assert ok.accepted
    assert ok.effects["target_tier"] == 2
    for _ in range(60):
        engine.step_day(force=True)
        if tile_road_tier(country, road_tile) == 2:
            break
    assert tile_road_tier(country, road_tile) == 2
    speed_t2, _ = tile_construction_speed_factor(state, country, road_tile, "FARM")
    assert speed_t2 >= 1.35


def test_unified_manpower_and_labor_pool(tmp_path: Path):
    state, engine, cid = _fresh_engine()
    country = state.countries[cid]
    country.population = 20000
    country.armies.clear()

    snap0 = labor_snapshot(country, state.config)
    assert snap0["total_workforce"] == 11000
    assert snap0["military_manpower"] == 0
    assert snap0["available_civil_labor"] == 11000
    assert snap0["labor_availability"] == 1.0
    factor_before = sector_labor_factor(country, state.config, "agriculture")

    # Recruit 4 MILITIA -> 1000 soldiers drawn from workforce
    rec = engine.apply_action(cid, {"type": "MILITARY", "operation": "RECRUIT", "unit": "MILITIA", "strength": 4})
    assert rec.accepted, rec.reason_text
    snap1 = labor_snapshot(country, state.config)
    assert snap1["military_manpower"] == 1000
    assert snap1["available_civil_labor"] == 10000
    assert snap1["labor_availability"] < 1.0
    assert sector_labor_factor(country, state.config, "agriculture") < factor_before

    # Shrink population so mobilization cap is hit
    country.population = 2000  # workforce = 1100, cap (75%) = 825, current = 1000
    issue = manpower_check(country, 1, state.config)
    assert issue is not None and issue[0] == "INSUFFICIENT_MANPOWER"
    blocked = engine.apply_action(cid, {"type": "MILITARY", "operation": "RECRUIT", "unit": "MILITIA", "strength": 1})
    assert not blocked.accepted
    assert blocked.reason_code == "INSUFFICIENT_MANPOWER"

    # Save & reload preserves road_levels and projects cleanly
    country.road_levels[tuple(country.cities[0].center)] = 2
    save_file = tmp_path / "construction_labor.json"
    state.save(save_file)
    reloaded = GameState.load(save_file)
    assert reloaded.countries[cid].road_levels[tuple(country.cities[0].center)] == 2


def test_legacy_save_replay_compatibility():
    sample = Path("examples/civil_networks/save.json")
    if sample.exists():
        replayed = replay_saved_actions(sample)
        assert replayed.day_index >= 0


def test_building_jobs_include_library_and_wall():
    state = GameState.new(seed=2026)
    for table in (DEFAULT_LABOR_CONFIG["building_jobs"], labor_settings(state.config)["building_jobs"]):
        assert table["LIBRARY"] == 350
        assert table["WALL"] == 250


def test_summary_and_preview_building_do_not_mutate_fingerprint():
    from copy import deepcopy
    from core.construction import refresh_queue_statuses
    from live_server import LiveSession

    state, engine, cid = _fresh_engine()
    country = state.countries[cid]
    tiles = _farmable_tiles(state, country)
    assert len(tiles) >= 4
    for coord in tiles[:3]:
        assert engine.apply_action(cid, {
            "type": "BUILD", "tile": {"col": coord[0], "row": coord[1]}, "building": "FARM",
        }).accepted

    # Case 1: unrefreshed legacy-like project dict missing computed fields
    for p in country.projects:
        for key in ("status", "road_connected", "speed_factor"):
            p.pop(key, None)
    fp_before = state.fingerprint()
    raw_projects_before = deepcopy(country.projects)

    counts = refresh_queue_statuses(state, country, mutate=False)
    assert counts["active"] == 2 and counts["queued"] == 1
    assert state.fingerprint() == fp_before
    assert country.projects == raw_projects_before

    summary = state.summary()
    assert summary["countries"][cid]["construction"]["active"] == 2
    assert state.fingerprint() == fp_before

    quote = preview_building(state, country, tiles[3], "FARM")
    assert quote["valid"] is True
    assert state.fingerprint() == fp_before

    # Case 2: unlocking bureaucracy increases max_slots without advance_all yet
    country.known_techs = sorted(set(country.known_techs) | {"bureaucracy"})
    fp_after_tech = state.fingerprint()
    summary2 = state.summary()
    assert summary2["countries"][cid]["construction"]["max_slots"] == 3
    assert summary2["countries"][cid]["construction"]["active"] == 3
    assert state.fingerprint() == fp_after_tech
    quote2 = preview_building(state, country, tiles[3], "FARM")
    assert quote2["active_slots"] == 3 and quote2["will_queue"] is True
    assert state.fingerprint() == fp_after_tech

    session = LiveSession(paused=True)
    session.control("take_control", "ELAR")
    for p in session.simulation.state.countries[session.player_country].projects:
        p.pop("status", None)
    session_fp = session.simulation.state.fingerprint()
    session.snapshot()
    assert session.simulation.state.fingerprint() == session_fp


def test_conquest_transfers_road_levels_and_clears_defender():
    state, engine, cid = _fresh_engine()
    att = state.countries["ELAR"]
    defn = state.countries["MARIS"]
    engine.diplomacy.set_relation("ELAR", "MARIS", -100)
    att.at_war_with = ["MARIS"]
    defn.at_war_with = ["ELAR"]

    # 1) _battle tile transfer preserves Tier 3 road and clears defender.road_levels
    battle_tile = next(c for c in defn.tiles if c != defn.cities[0].center)
    defn.roads.add(battle_tile)
    defn.road_levels[battle_tile] = 3
    defn.armies.clear()
    att.armies.clear()
    att_army = att.new_army(tile=battle_tile, units={"MILITIA": 6})
    old_weather_uniform = state.weather.uniform
    state.weather.uniform = lambda lo, hi: 1.0
    try:
        res = engine.military._battle(att, defn, att_army, battle_tile, expedition=False)
    finally:
        state.weather.uniform = old_weather_uniform
    assert res["captured"] is True
    assert battle_tile in att.roads
    assert tile_road_tier(att, battle_tile) == 3
    assert battle_tile not in defn.roads
    assert battle_tile not in defn.road_levels

    # 2) _fall_city + _annex transfers Tier 2 & Tier 3 roads and clears defender.road_levels
    defn_city = defn.cities[0]
    city_road = defn_city.center
    other_tile = next(c for c in defn.tiles if c != city_road)
    defn_city.tiles.remove(other_tile)
    defn.roads.add(city_road)
    defn.road_levels[city_road] = 3
    defn.roads.add(other_tile)
    defn.road_levels[other_tile] = 2

    fall = engine.military._fall_city(att, defn, defn_city, {"attacker": "ELAR", "progress": 100.0})
    assert "annexation" in fall
    assert city_road in att.roads and tile_road_tier(att, city_road) == 3
    assert other_tile in att.roads and tile_road_tier(att, other_tile) == 2
    assert not defn.road_levels


def test_upgrade_road_replay_saved_actions_determinism(tmp_path: Path):
    state = GameState.new(seed=2026)
    state.configure_starting_era(300)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cid = "ELAR"
    country = state.countries[cid]
    assert "engineering" in country.known_techs
    road_tile = next(t for t in _farmable_tiles(state, country) if hex_distance(t, country.cities[0].center) <= 1)
    assert engine.apply_action(cid, {
        "type": "BUILD", "tile": {"col": road_tile[0], "row": road_tile[1]}, "building": "ROAD",
    }).accepted
    for _ in range(40):
        engine.step_day(force=True)
        if road_tile in country.roads:
            break
    assert road_tile in country.roads

    up = engine.apply_action(cid, {
        "type": "UPGRADE_ROAD", "tile": {"col": road_tile[0], "row": road_tile[1]}, "target_tier": 2,
    })
    assert up.accepted, up.reason_text
    for _ in range(5):
        engine.step_day(force=True)
    save_file = tmp_path / "upgrade_road_replay.json"
    state.save(save_file)
    replayed = replay_saved_actions(save_file)
    assert replayed.fingerprint() == state.fingerprint()


def test_advance_all_refreshes_queue_statuses_and_road_planner_uses_labor():
    from core.road_planner import plan

    state, engine, cid = _fresh_engine()
    country = state.countries[cid]
    country.population = 2000  # workforce = 1100, construction headcount = 220 -> 1 active: 220/400=0.55; 2 active: 220/800=0.35
    tiles = _farmable_tiles(state, country)
    assert len(tiles) >= 2
    for coord in tiles[:2]:
        assert engine.apply_action(cid, {
            "type": "BUILD", "tile": {"col": coord[0], "row": coord[1]}, "building": "FARM",
        }).accepted

    # Block project 0 mid-day without calling refresh_queue_statuses
    country.projects[0]["depends_on"] = country.projects[1]["project_id"]
    before_p1 = country.projects[1]["remaining_days"]
    engine.construction.advance_all()
    assert country.projects[0]["status"] == "blocked"
    # With project 0 refreshed to blocked BEFORE sector_labor_factor, only 1 active project exists (staffing 0.55 vs 0.35)
    expected_rate = sector_labor_factor(country, state.config, "construction")
    expected_rate *= float(state.config["policies"][country.policy]["construction"])
    expected_rate *= tile_construction_speed_factor(state, country, tuple(country.projects[1]["tile"]), "FARM")[0]
    assert country.projects[1]["remaining_days"] == round(before_p1 - expected_rate, 12) or abs(
        country.projects[1]["remaining_days"] - (before_p1 - expected_rate)
    ) < 1e-9

    # road_planner.plan reflects sector_labor_factor rather than raw workers/baseline
    city_center = tuple(country.cities[0].center)
    dry_adj = next(
        n for n in state.world.neighbors(*city_center)
        if n in country.tiles and state.world.tile(n)["land"] and not state.world.tile(n)["river"]
    )
    quote_full = plan(state, country, city_center, dry_adj)
    country.armies.clear()
    country.population = 2000
    country.new_army(units={"MILITIA": 2})  # reduces available_civil_labor via military_manpower
    quote_mobilized = plan(state, country, city_center, dry_adj)
    assert quote_mobilized["estimated_days"] > quote_full["estimated_days"]


def test_preview_building_rejects_multi_hex_river_for_road():
    from copy import deepcopy
    from dataclasses import replace

    state, engine, cid = _fresh_engine()
    country = state.countries[cid]
    country.known_techs = sorted(set(country.known_techs) | {"masonry_bridges"})
    tiles = {(x, y): {"col": x, "row": y, "land": True, "river": x in (2, 3),
                      "biome": "grassland", "elevation_m": 0, "annual_precip_mm": 500}
             for x in range(8) for y in range(6)}
    data = deepcopy(state.world.data)
    data["metadata"].update(grid_width=8, grid_height=6)
    data["road_cells"] = []
    state.world = replace(state.world, tiles=tiles, data=data)
    country.tiles = list(tiles)
    country.cities = country.cities[:1]
    country.cities[0].center = (1, 3)
    country.cities[0].tiles = list(tiles)
    country.buildings.clear()
    country.roads.clear()
    country.projects.clear()

    quote = preview_building(state, country, (2, 3), "ROAD")
    assert quote["valid"] is False
    assert quote["reason_code"] == "ROAD_BRIDGE_PLAN_REQUIRED"
    res = engine.apply_action(cid, {"type": "BUILD", "tile": {"col": 2, "row": 3}, "building": "ROAD"})
    assert not res.accepted and res.reason_code == "ROAD_BRIDGE_PLAN_REQUIRED"
