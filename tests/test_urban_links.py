"""Tests for Micro (9x9 city) <-> Macro (logistics, trade, plague, siege) causal links."""
from __future__ import annotations

from pathlib import Path

from core.city_plan import ensure_city_plan, evaluate_city_plan, plan_ai_step
from core.logistics import Logistics, storage_capacities
from core.replay import replay_saved_actions
from core.simulation import Simulation
from core.society import city_livability_target, city_service_targets
from core.state import siege_ledger
from core.urban_links import (
    city_plague_risk,
    city_siege_interior_factor,
    inflict_war_ruins,
    update_city_plagues_monthly,
)


def test_plague_outbreak_from_bad_interior_and_spread_along_trade_routes():
    sim = Simulation.new()
    state = sim.state
    elar = state.countries["ELAR"]
    maris = state.countries["MARIS"]
    city = elar.cities[0]

    # Pack factories next to residential + lower health to drive high plague risk
    plan = ensure_city_plan(city, state.world)
    plan["cells"][3][3] = "residential"
    plan["cells"][3][2] = "industry"
    plan["cells"][2][3] = "industry"
    plan["cells"][2][2] = "industry"
    city.health = 28.0
    city.food_unmet = 1.0
    risk_high = city_plague_risk(city, elar, state.config, state.world)
    assert risk_high >= 55.0

    # Adding clinics sharply suppresses plague risk
    plan["cells"][3][5] = "clinic"
    plan["cells"][2][5] = "clinic"
    risk_with_clinics = city_plague_risk(city, elar, state.config, state.world)
    assert risk_with_clinics < risk_high - 30.0

    # Active plague on ELAR spreads along an active TRADE pact to MARIS
    city.plague_days = 90
    maris_city = maris.cities[0]
    maris_city.health = 35.0
    maris_city.plague_days = 0
    state.pacts["P-TRADE-1"] = {
        "proposal_id": "P-TRADE-1",
        "sender": "ELAR",
        "target": "MARIS",
        "pact": "TRADE",
        "status": "ACTIVE",
        "created_day": 0,
    }

    # Plague drops health & livability targets and AI Mayor prioritizes clinic
    clean_targets = city_service_targets(maris_city, maris, state.config, state.world)
    clean_liv = city_livability_target(maris_city, maris, state.config, state.world)

    logistics = Logistics(state)
    spread = False
    for day in range(30, 360, 30):
        state.day_index = day
        city.plague_days = 90
        update_city_plagues_monthly(state, logistics)
        if maris_city.plague_days > 0:
            spread = True
            break
    assert spread, "active plague should eventually propagate along an active TRADE route"
    assert any(ev.get("type") == "city_plague_spread" and ev.get("channel") == "trade_route" for ev in state.event_log)

    sick_targets = city_service_targets(maris_city, maris, state.config, state.world)
    sick_liv = city_livability_target(maris_city, maris, state.config, state.world)
    assert sick_targets["health"] < clean_targets["health"]
    assert sick_liv < clean_liv

    # AI Mayor reacts urgently to plague by building a clinic
    maris.treasury = 50.0
    edits = plan_ai_step(maris_city, maris, state.world, day_index=state.day_index)
    assert edits and edits[0]["kind"] == "clinic"


def test_enemy_army_interdicts_grain_supply_route_and_granary_hub_adds_storage():
    sim = Simulation.new()
    state = sim.state
    elar = state.countries["ELAR"]
    vayr = state.countries["VAYR"]

    # Found a second city for ELAR so there is a real domestic grain route
    from core.state import CityState
    second_tile = next(
        coord for coord in elar.tiles
        if coord != elar.cities[0].center and state.world.tile(coord)["land"]
        and abs(coord[0] - elar.cities[0].center[0]) + abs(coord[1] - elar.cities[0].center[1]) >= 2
    )
    city2 = CityState(
        city_id="ELAR-C2",
        name="边城",
        center=second_tile,
        population=8000,
        focus="balanced",
        tiles=[second_tile],
    )
    elar.cities.append(city2)

    # Granary hub inside 9x9 plan boosts local city food_capacity
    storage_capacities(elar, state.config)
    cap_before = city2.food_capacity
    p2 = ensure_city_plan(city2, state.world)
    p2["cells"][3][3] = "granary_hub"
    storage_capacities(elar, state.config)
    assert city2.food_capacity > cap_before + 10.0

    # Baseline route is connected in peacetime
    logistics = Logistics(state)
    routes_peace = logistics.routes(elar)
    assert routes_peace and routes_peace[0]["status"] == "connected"
    path = [tuple(c) for c in routes_peace[0]["path"]]
    assert len(path) >= 3

    # Enemy army stepping onto intermediate corridor tile cuts the route (or besieges city2)
    elar.at_war_with = ["VAYR"]
    vayr.at_war_with = ["ELAR"]
    # Place enemy army on all neighbors around city2 except city2 itself to guarantee complete interdiction
    neighbors = [nb for nb in state.world.neighbors(*city2.center) if state.world.tile(nb)["land"]]
    for idx, nb in enumerate(neighbors):
        army = vayr.new_army(nb, {"CAVALRY": 1})
        assert army.tile == nb

    routes_cut = logistics.routes(elar)
    assert routes_cut and routes_cut[0]["status"] == "blocked"
    assert routes_cut[0]["interdicted"] is True
    assert routes_cut[0]["reason"] == "敌军切断陆路粮道"

    # Settle logistics marks city2.supply_cut = True
    city2.food_need = 1.0
    logistics.settle(elar, {elar.cities[0].city_id: 20.0, city2.city_id: 0.0}, 0.0)
    assert city2.supply_cut is True


def test_siege_interior_factor_and_war_ruins_reconstruction():
    sim = Simulation.new()
    state = sim.state
    elar = state.countries["ELAR"]
    vayr = state.countries["VAYR"]
    city = elar.cities[0]

    # Untouched starter city has exact 1.0 siege interior factor
    assert city_siege_interior_factor(city, state.world) == 1.0

    # Watch towers inside 9x9 plan slow enemy siege
    plan = ensure_city_plan(city, state.world)
    plan["cells"][3][3] = "watch"
    plan["cells"][5][3] = "watch"
    assert city_siege_interior_factor(city, state.world) < 0.90

    # Famine + plague inside city accelerates siege collapse
    city.food_unmet = 2.0
    city.plague_days = 60
    assert city_siege_interior_factor(city, state.world) > 1.05

    # Siege bombardment turns outer 9x9 blocks into ruins, and AI Mayor cleans them in peacetime
    damaged = inflict_war_ruins(city, state.world, count=2, reason="siege_bombard", day_index=100)
    assert len(damaged) == 2
    ev = evaluate_city_plan(city, state.world)
    assert ev["counts"].get("ruin", 0) == 2

    city.plague_days = 0
    city.food_unmet = 0.0
    city.siege = None
    elar.at_war_with = []
    elar.treasury = 120.0
    edits = plan_ai_step(city, elar, state.world, day_index=130)
    assert edits and edits[0]["kind"] == "empty"
    assert city.plan["cells"][edits[0]["y"]][edits[0]["x"]] == "ruin"


def test_urban_links_replay_determinism_and_dashboard_hooks(tmp_path):
    sim = Simulation.new()
    sim.run(90)
    save_path = tmp_path / "urban_links_replay.json"
    sim.state.save(save_path)
    replayed = replay_saved_actions(save_path)
    assert replayed.fingerprint() == sim.state.fingerprint()

    html = Path("d:/DDDatg/PROJECT-EOS/dashboard.html").read_text(encoding="utf-8")
    for token in (
        "cityLinkAlerts",
        "city_plague_outbreak",
        "city_plague_spread",
        "city_supply_interdicted",
        "city_war_damage",
        "kind==='ruin'",
    ):
        assert token in html
