"""Tests for rule AI & AI city mayor controlled uncertainty and foolproof guardrails."""
from __future__ import annotations

import asyncio

from agents.heuristic import HeuristicAgent
from agents.scheduler import build_observation
from core.ai_rng import seeded_rng, weighted_top_pick
from core.city_plan import city_ai_style, ensure_city_plan, evaluate_city_plan, plan_ai_step
from core.replay import replay_saved_actions
from core.simulation import Simulation


def test_weighted_top_pick_respects_foolproof_margin_and_shows_variety():
    # Bad candidate (-50) must NEVER be chosen when margin=5.0
    scored = [(10.0, "safe_a"), (9.0, "safe_b"), (-50.0, "suicidal")]
    picks = {
        weighted_top_pick(scored, seeded_rng("test", i), top_k=3, margin=5.0, temperature=2.0)
        for i in range(40)
    }
    assert "suicidal" not in picks
    assert picks == {"safe_a", "safe_b"}


def test_ai_mayor_guardrails_wartime_brake_disconnected_bridge_and_pollution_cleanup():
    sim = Simulation.new()
    country = sim.state.countries["ELAR"]
    city = country.cities[0]

    # Guardrail 1: wartime spending brake protects low treasury
    country.at_war_with = ["VAYR"]
    country.treasury = 18.0
    country.food = 120.0
    assert plan_ai_step(city, country, sim.state.world, day_index=120) == []

    # Guardrail 2: auto-bridges a disconnected residential block back to roads
    country.at_war_with = []
    country.treasury = 120.0
    plan = ensure_city_plan(city, sim.state.world)
    # Place a disconnected residential at (1, 4) with empty bridge at (2, 4) -> wait (2,4) is road in starter!
    # Pick (1, 3) connected via (2, 3) or pick (1, 1) next to an empty road-connected (2, 1)?
    # Starter roads are (2..6, 4) and (4, 2..6). So (1, 4) is land & connected to (2, 4) road.
    # Let's put an isolated residential at (0, 4) if land, bridged by (1, 4) which touches road (2, 4).
    if plan["terrain"][4][0] == "land" and plan["terrain"][4][1] == "land":
        plan["cells"][4][1] = "empty"
        plan["cells"][4][0] = "residential"
        edits = plan_ai_step(city, country, sim.state.world, day_index=60)
        assert edits == [{"x": 1, "y": 4, "kind": "road"}]

    # Guardrail 3: cleans up severely polluting factory choking 2+ residential blocks
    sim2 = Simulation.new()
    c2 = sim2.state.countries["ELAR"]
    city2 = c2.cities[0]
    c2.treasury = 150.0
    p2 = ensure_city_plan(city2, sim2.state.world)
    p2["cells"][3][3] = "residential"
    p2["cells"][5][3] = "residential"
    p2["cells"][4][3] = "road"
    # Surround residential with factories so avg_pollution >= 28 and factory at (3,2) or (2,3) touches 2 residential
    p2["cells"][3][2] = "residential"
    p2["cells"][2][3] = "industry"
    p2["cells"][2][2] = "industry"
    p2["cells"][4][2] = "industry"
    ev2 = evaluate_city_plan(city2, sim2.state.world)
    assert ev2["avg_pollution"] >= 28.0
    edits2 = plan_ai_step(city2, c2, sim2.state.world, day_index=90)
    assert edits2 and edits2[0]["kind"] == "empty"


def test_ai_mayor_style_varies_across_cities_and_epochs():
    sim = Simulation.new()
    styles = set()
    for cid, country in sim.state.countries.items():
        city = country.cities[0]
        for day in (0, 360, 720, 1080):
            styles.add(city_ai_style(city, country, day))
    assert len(styles) >= 3


def test_country_ai_blocks_suicidal_war_and_reckless_settling():
    sim = Simulation.new(use_mock_agents=False)
    state = sim.state
    country = state.countries["VAYR"]
    country.personality = "aggressive"
    country.treasury = 180.0
    country.food = 150.0
    # Give VAYR strong army & bitter enemy relation
    state.relations[("ELAR", "VAYR")] = -80.0
    obs = build_observation(state, "VAYR")
    obs["world_day"] = 360
    obs["country"]["army_strength"] = 10
    obs["foreign_military"] = {"ELAR": 1, "MARIS": 1, "SAHAR": 1}
    obs["campaign_options"] = {"ELAR": {"reachable": True, "days": 4, "army_id": "VAYR-A1"}}

    # Guardrail: low stability (< 45) blocks offensive war AND settling
    obs["country"]["stability"] = 38.0
    obs["frontier_candidates"] = [{"col": 10, "row": 10, "river": True, "biome": "grassland"}]
    decision = asyncio.run(HeuristicAgent("VAYR").decide(obs))
    assert not any(a.get("operation") == "DECLARE_WAR" for a in decision["actions"])
    assert not any(a.get("type") == "SETTLE" for a in decision["actions"])
    # And triggers stability-relief tax cut if tax > 0.08
    assert any(a.get("type") == "SET_TAX" and a["rate"] < obs["country"]["tax_rate"] for a in decision["actions"])

    # Guardrail: famine blocks offensive war and settling even when stability is high
    obs["country"]["stability"] = 75.0
    obs["country"]["last_economy"] = {"treasury_income": 2.0, "food_shortage": 5.0}
    decision_famine = asyncio.run(HeuristicAgent("VAYR").decide(obs))
    assert not any(a.get("operation") == "DECLARE_WAR" for a in decision_famine["actions"])
    assert not any(a.get("type") == "SETTLE" for a in decision_famine["actions"])

    # Guardrail: active ALLIANCE pact blocks declaring war on ally
    obs["country"]["last_economy"] = {"treasury_income": 2.0, "food_shortage": 0.0}
    obs["diplomacy"]["active_pacts"] = [{"sender": "VAYR", "target": "ELAR", "pact": "ALLIANCE"}]
    decision_ally = asyncio.run(HeuristicAgent("VAYR").decide(obs))
    assert not any(a.get("operation") == "DECLARE_WAR" and a.get("target") == "ELAR" for a in decision_ally["actions"])


def test_country_ai_emergency_peace_and_tax_adjustment():
    sim = Simulation.new()
    obs = build_observation(sim.state, "ELAR")
    obs["country"]["at_war_with"] = ["VAYR"]
    obs["country"]["army_strength"] = 0
    obs["country"]["stability"] = 28.0
    obs["country"]["war_exhaustion"] = 1.0
    decision = asyncio.run(HeuristicAgent("ELAR").decide(obs))
    assert any(a.get("operation") == "PROPOSE_PEACE" and a.get("target") == "VAYR" for a in decision["actions"])

    # Tax guardrail raises modestly under fiscal deficit with healthy stability
    tax_up = HeuristicAgent._tax_action(
        {"tax_rate": 0.10, "stability": 65.0, "treasury": 20.0, "last_economy": {"treasury_income": -0.2}},
        {"maximum_tax_rate": 0.25},
    )
    assert tax_up == {"type": "SET_TAX", "rate": 0.12}


def test_rule_ai_strategic_variety_and_deterministic_replay(tmp_path):
    # Verify periodic strategic mood varies across countries & epochs while replay is exact
    sim = Simulation.new()
    moods = set()
    for cid in sim.state.countries:
        agent = HeuristicAgent(cid)
        obs = build_observation(sim.state, cid)
        for day in (0, 180, 360, 540, 720):
            obs["world_day"] = day
            moods.add(agent._strategic_mood(obs, "neutral"))
    assert len(moods) >= 3

    sim.run(120)
    save_path = tmp_path / "ai_guardrails_replay.json"
    sim.state.save(save_path)
    replayed = replay_saved_actions(save_path)
    assert replayed.fingerprint() == sim.state.fingerprint()
