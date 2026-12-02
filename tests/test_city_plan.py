"""Tests for the super-simplified SimCity 9x9 internal city planning system."""
from __future__ import annotations

from pathlib import Path

from core.city_plan import PLAN_CENTER, PLAN_SIZE, evaluate_city_plan
from core.replay import replay_saved_actions
from core.simulation import Simulation
from core.society import city_housing, city_livability_target, city_service_targets
from live_server import LiveSession


def test_default_city_plan_is_pure_and_preserves_fingerprint():
    sim = Simulation.new()
    state = sim.state
    fp_before = state.fingerprint()
    country = state.countries["ELAR"]
    city = country.cities[0]
    assert city.plan is None

    eval_data = evaluate_city_plan(city, state.world)
    assert eval_data["size"] == PLAN_SIZE
    assert eval_data["cells"][PLAN_CENTER[1]][PLAN_CENTER[0]] == "hall"
    assert set(eval_data["demand"]) == {"residential", "commerce", "industry", "farm"}
    assert set(eval_data["overlays"]) == {"pollution", "security", "health", "land_value"}
    assert city.plan is None
    assert state.fingerprint() == fp_before

    summary = state.summary()
    assert summary["countries"]["ELAR"]["cities"][0]["plan"]["size"] == PLAN_SIZE
    assert state.fingerprint() == fp_before


def test_set_city_plan_validates_guards_and_charges_treasury():
    sim = Simulation.new()
    engine = sim.engine
    country = sim.state.countries["ELAR"]
    city = country.cities[0]
    start_treasury = country.treasury

    # Cannot overwrite City Hall (4, 4)
    bad_hall = engine.apply_action("ELAR", {
        "type": "SET_CITY_PLAN",
        "city_id": city.city_id,
        "edits": [{"x": 4, "y": 4, "kind": "road"}],
    })
    assert not bad_hall.accepted
    assert bad_hall.reason_code == "INVALID_PARAMETER"

    # Find an empty buildable tile adjacent to an existing road
    plan = evaluate_city_plan(city, sim.state.world)
    target = None
    for y in range(PLAN_SIZE):
        for x in range(PLAN_SIZE):
            if plan["terrain"][y][x] == "land" and plan["cells"][y][x] == "empty" and plan["connected"][y][x]:
                target = (x, y)
                break
        if target:
            break
    assert target is not None

    housing_before = city_housing(city, country, sim.state.config, sim.state.world)
    res = engine.apply_action("ELAR", {
        "type": "SET_CITY_PLAN",
        "city_id": city.city_id,
        "edits": [{"x": target[0], "y": target[1], "kind": "residential"}],
    })
    assert res.accepted
    assert country.treasury < start_treasury
    assert city.plan is not None
    assert city.plan["cells"][target[1]][target[0]] == "residential"
    assert city_housing(city, country, sim.state.config, sim.state.world) > housing_before

    # Insufficient treasury rejection
    country.treasury = 0.1
    broke = engine.apply_action("ELAR", {
        "type": "SET_CITY_PLAN",
        "city_id": city.city_id,
        "edits": [{"x": target[0], "y": target[1], "kind": "clinic"}],
    })
    assert not broke.accepted
    assert broke.reason_code == "INSUFFICIENT_TREASURY"


def test_road_connectivity_pollution_and_civic_services():
    sim = Simulation.new()
    engine = sim.engine
    country = sim.state.countries["ELAR"]
    city = country.cities[0]
    country.treasury = 200.0

    # Place a disconnected residential block in an isolated corner (1, 1)
    plan0 = evaluate_city_plan(city, sim.state.world)
    corner = (1, 1) if plan0["terrain"][1][1] == "land" else (7, 7)
    res_disc = engine.apply_action("ELAR", {
        "type": "SET_CITY_PLAN",
        "city_id": city.city_id,
        "edits": [{"x": corner[0], "y": corner[1], "kind": "residential"}],
    })
    assert res_disc.accepted
    eval_disc = evaluate_city_plan(city, sim.state.world)
    assert [corner[0], corner[1]] in eval_disc["disconnected_tiles"]

    # Place heavy industry right next to residential (3, 3) vs civic mitigation
    base_targets = city_service_targets(city, country, sim.state.config, sim.state.world)
    base_liv = city_livability_target(city, country, sim.state.config, sim.state.world)

    pollute = engine.apply_action("ELAR", {
        "type": "SET_CITY_PLAN",
        "city_id": city.city_id,
        "edits": [
            {"x": 3, "y": 2, "kind": "industry"},
            {"x": 2, "y": 2, "kind": "industry"},
            {"x": 2, "y": 3, "kind": "industry"},
        ],
    })
    assert pollute.accepted
    polluted_targets = city_service_targets(city, country, sim.state.config, sim.state.world)
    polluted_liv = city_livability_target(city, country, sim.state.config, sim.state.world)
    assert polluted_targets["health"] < base_targets["health"]
    assert polluted_liv < base_liv

    # Build clinic + watch + park nearby to restore services & livability
    mitigate = engine.apply_action("ELAR", {
        "type": "SET_CITY_PLAN",
        "city_id": city.city_id,
        "edits": [
            {"x": 4, "y": 3, "kind": "road"},
            {"x": 5, "y": 3, "kind": "clinic"},
            {"x": 5, "y": 5, "kind": "watch"},
            {"x": 3, "y": 5, "kind": "park"},
        ],
    })
    assert mitigate.accepted
    healed_targets = city_service_targets(city, country, sim.state.config, sim.state.world)
    assert healed_targets["security"] > polluted_targets["security"]
    assert healed_targets["health"] > polluted_targets["health"]


def test_ai_city_manager_expands_city_plan_and_replays_deterministically(tmp_path):
    sim = Simulation.new(use_mock_agents=False)
    sim.step_months(4)

    # At least one AI-managed city should have materialized & expanded its 9x9 plan
    assert any(
        city.plan is not None
        for country in sim.state.countries.values()
        for city in country.cities
    )

    save_path = tmp_path / "simcity_replay.json"
    sim.state.save(save_path)
    replayed = replay_saved_actions(save_path)
    assert replayed.fingerprint() == sim.state.fingerprint()


def test_live_session_exposes_city_plan_tools_and_dashboard_hooks():
    session = LiveSession(paused=True)
    snap = session.snapshot()
    assert "city_plan_tools" in snap
    for tool in ("road", "residential", "commerce", "industry", "farm", "scholar", "park", "clinic", "watch", "granary_hub"):
        assert tool in snap["city_plan_tools"]
    city = snap["countries"]["ELAR"]["cities"][0]
    assert city["plan"]["size"] == PLAN_SIZE

    html = Path("d:/DDDatg/PROJECT-EOS/dashboard.html").read_text(encoding="utf-8")
    for token in (
        "cityPlanCanvas",
        "cityRciBars",
        "cityPlanToolbar",
        "cityOverlayBar",
        "cityPlanEffectsCard",
        "cityQuickManualBtn",
        "SET_CITY_PLAN",
    ):
        assert token in html
