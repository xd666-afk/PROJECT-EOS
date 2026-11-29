"""Tests for Era 1-4 progression, advanced_eras, Era 4 research nodes, and required_tech gates."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest

from agents.heuristic import HeuristicAgent
from agents.scheduler import build_observation
from core import chronicle
from core.construction import preview_building
from core.content import ContentError, validate_content
from core.messages import compose_ruler_messages
from core.replay import replay_saved_actions
from core.rules import RuleEngine
from core.society import era_info
from core.state import GameState, recruit_options, unit_unlocked
from core.technology import advance, initialize, select

ROOT = Path(__file__).resolve().parents[1]
ERA4_NODES = (
    "gunpowder",
    "siege_artillery",
    "oceanic_navigation",
    "centralization",
    "mercantilism",
)


def _unlock_prereqs(country, config, node_id: str) -> None:
    tree = config["research_tree"]
    seen = set(country.known_techs)

    def add_parents(key: str) -> None:
        for parent in tree[key]["requires"]:
            if parent not in seen:
                add_parents(parent)
                seen.add(parent)

    add_parents(node_id)
    country.known_techs = sorted(seen)
    for key in seen:
        grant = tree[key].get("legacy")
        if grant:
            country.technology[grant["field"]] = max(
                country.technology.get(grant["field"], 0), grant["level"]
            )


def test_shipped_rules_with_era4_nodes_and_advanced_eras_validate(state):
    validate_content(state.config)
    assert len(state.config["eras"]) == 6
    assert state.config["research_max_level"] == 6
    for branch in state.config["tech_tree"].values():
        assert len(branch["levels"]) == 6
    adv_ids = [era["id"] for era in state.config["advanced_eras"]]
    assert adv_ids == ["early_modern_age", "modern_engineering"]
    tree = state.config["research_tree"]
    for node_id in ERA4_NODES:
        assert node_id in tree
        for parent in tree[node_id]["requires"]:
            assert tree[parent]["tier"] < tree[node_id]["tier"]
    assert tree["steam_power"]["tier"] == 8
    assert tree["modern_engineering"]["tier"] == 9
    assert tree["alpine_engineering"]["tier"] == 10
    assert tree["arid_engineering"]["tier"] == 10


def test_advanced_eras_validation_rejects_invalid_definitions(state):
    base = state.config

    bad_index = deepcopy(base)
    bad_index["advanced_eras"][0]["index"] = 6
    with pytest.raises(ContentError, match="index"):
        validate_content(bad_index)

    non_increasing = deepcopy(base)
    non_increasing["advanced_eras"][1]["index"] = 7
    with pytest.raises(ContentError, match="index"):
        validate_content(non_increasing)

    missing_name = deepcopy(base)
    missing_name["advanced_eras"][0]["name"] = ""
    with pytest.raises(ContentError, match="name"):
        validate_content(missing_name)

    missing_short = deepcopy(base)
    missing_short["advanced_eras"][0]["short"] = ""
    with pytest.raises(ContentError, match="short"):
        validate_content(missing_short)

    missing_id = deepcopy(base)
    missing_id["advanced_eras"][0]["id"] = ""
    with pytest.raises(ContentError, match="id"):
        validate_content(missing_id)

    duplicate_id = deepcopy(base)
    duplicate_id["advanced_eras"][1]["id"] = "early_modern_age"
    with pytest.raises(ContentError, match="重复"):
        validate_content(duplicate_id)

    bad_min_level = deepcopy(base)
    bad_min_level["advanced_eras"][0]["min_tech_level"] = 7
    with pytest.raises(ContentError, match="min_tech_level"):
        validate_content(bad_min_level)

    bad_any = deepcopy(base)
    bad_any["advanced_eras"][0]["required_any_techs"].append("laser_rifles")
    with pytest.raises(ContentError, match="未知研究"):
        validate_content(bad_any)

    bad_all = deepcopy(base)
    bad_all["advanced_eras"][1]["required_all_techs"] = ["orbital_elevator"]
    with pytest.raises(ContentError, match="未知研究"):
        validate_content(bad_all)


def test_content_validation_supports_and_checks_era4_optional_fields(state):
    valid = deepcopy(state.config)
    valid["units"]["MUSKETEER"] = {
        "label": "火绳枪兵",
        "color": "#a85c32",
        "power": 3.4,
        "defense": 2.4,
        "max_count": 8,
        "cost": {"treasury": 14.0, "food": 8.0},
        "upkeep_per_day": 0.14,
        "required_technology": None,
        "required_tech": "gunpowder",
        "siege_multiplier": 1.25,
        "wall_breach": 0.15,
        "counters": {"MILITIA": 0.2},
        "terrain": {"grassland": 1.05},
    }
    valid["buildings"]["HARBOR"] = {
        "label": "商港",
        "cost": 45.0,
        "days": 60.0,
        "allowed_biomes": ["grassland", "forest"],
        "required_technology": None,
        "required_tech": "oceanic_navigation",
        "requires_coast": True,
    }
    valid["policies"]["CENTRALIZATION"] = {
        "label": "中央集权",
        "food": 0.96,
        "mining": 1.08,
        "construction": 1.2,
        "research": 1.05,
        "tax": 1.25,
        "stability": -4.0,
        "required_tech": "centralization",
        "mobilization_bonus": 0.08,
        "construction_slots": 1,
        "corruption_factor": 0.5,
        "city_security_penalty": 4.0,
        "unrest_chance_bonus": 0.08,
        "tariff_bonus": 0.0,
        "partner_yield_penalty": 0.0,
        "trade_relation_gain_factor": 1.0,
        "monthly_relation_drift": -1,
    }
    valid["stability"]["policy_bonus"]["CENTRALIZATION"] = -4.0
    validate_content(valid)

    bad_unit_tech = deepcopy(valid)
    bad_unit_tech["units"]["MUSKETEER"]["required_tech"] = "unknown_node"
    with pytest.raises(ContentError, match="required_tech"):
        validate_content(bad_unit_tech)

    bad_siege_mult = deepcopy(valid)
    bad_siege_mult["units"]["MUSKETEER"]["siege_multiplier"] = 12.0
    with pytest.raises(ContentError, match="siege_multiplier"):
        validate_content(bad_siege_mult)

    bad_breach = deepcopy(valid)
    bad_breach["units"]["MUSKETEER"]["wall_breach"] = 1.5
    with pytest.raises(ContentError, match="wall_breach"):
        validate_content(bad_breach)

    bad_building_tech = deepcopy(valid)
    bad_building_tech["buildings"]["HARBOR"]["required_tech"] = "unknown_node"
    with pytest.raises(ContentError, match="required_tech"):
        validate_content(bad_building_tech)

    bad_coast = deepcopy(valid)
    bad_coast["buildings"]["HARBOR"]["requires_coast"] = "yes"
    with pytest.raises(ContentError, match="requires_coast"):
        validate_content(bad_coast)

    bad_policy_tech = deepcopy(valid)
    bad_policy_tech["policies"]["CENTRALIZATION"]["required_tech"] = "unknown_node"
    with pytest.raises(ContentError, match="required_tech"):
        validate_content(bad_policy_tech)


def test_era_1_to_8_progression_and_step_day_era_advanced_events():
    engine = RuleEngine(
        GameState.new(seed=2000),
        planner=None,
        enable_city_manager=False,
        enable_frontier_ai=False,
    )
    state = engine.state
    country = state.countries["ELAR"]
    country.food = 10_000.0
    country.treasury = 10_000.0

    # Era 1 at game start
    assert era_info(state.config, min(country.technology.values()), state.start_era_index, country.known_techs)["index"] == 1

    # Advance through Eras 2 -> 6 by raising legacy lines via tech completion
    for level in range(2, 7):
        for field in state.config["research_fields"]:
            node_id = next(
                key for key, node in state.config["research_tree"].items()
                if node.get("legacy") == {"field": field, "level": level}
            )
            _unlock_prereqs(country, state.config, node_id)
            select(country, state.config, node_id)
            country.tech_progress[node_id] = float(state.config["research_tree"][node_id]["cost"])
            engine.step_day(force=True)
        expected = era_info(state.config, min(country.technology.values()), state.start_era_index, country.known_techs)
        assert expected["index"] == level

    era_events = [e for e in state.event_log if e["type"] == "era_advanced" and e["country_id"] == "ELAR"]
    assert [e["era_index"] for e in era_events] == [2, 3, 4, 5, 6]

    # Legacy level 6 alone must NOT enter Era 7 (early_modern_age)
    assert state.summary()["countries"]["ELAR"]["era"]["index"] == 6

    # Complete an Era 4 research node -> step_day advances to Era 7 and emits era_advanced
    _unlock_prereqs(country, state.config, "gunpowder")
    select(country, state.config, "gunpowder")
    country.tech_progress["gunpowder"] = float(state.config["research_tree"]["gunpowder"]["cost"])
    engine.step_day(force=True)

    era7 = state.summary()["countries"]["ELAR"]["era"]
    assert era7["index"] == 7
    assert era7["id"] == "early_modern_age"
    assert era7["name"] == "火药与大航海前夜"
    assert state.summary()["era"]["index"] == 7
    latest_era_event = [e for e in state.event_log if e["type"] == "era_advanced"][-1]
    assert latest_era_event["era_index"] == 7
    assert latest_era_event["era_id"] == "early_modern_age"
    assert latest_era_event["era_name"] == "火药与大航海前夜"

    # Completing a second Era 4 node must NOT emit another era_advanced for Era 7
    before_count = sum(1 for e in state.event_log if e["type"] == "era_advanced" and e["country_id"] == "ELAR")
    _unlock_prereqs(country, state.config, "oceanic_navigation")
    select(country, state.config, "oceanic_navigation")
    country.tech_progress["oceanic_navigation"] = float(state.config["research_tree"]["oceanic_navigation"]["cost"])
    engine.step_day(force=True)
    after_count = sum(1 for e in state.event_log if e["type"] == "era_advanced" and e["country_id"] == "ELAR")
    assert after_count == before_count

    # Advance to Era 8 (modern_engineering)
    _unlock_prereqs(country, state.config, "modern_engineering")
    select(country, state.config, "modern_engineering")
    country.tech_progress["modern_engineering"] = float(state.config["research_tree"]["modern_engineering"]["cost"])
    engine.step_day(force=True)

    era8 = state.summary()["countries"]["ELAR"]["era"]
    assert era8["index"] == 8
    assert era8["id"] == "modern_engineering"
    assert era8["name"] == "现代工程文明"
    latest_era_event = [e for e in state.event_log if e["type"] == "era_advanced"][-1]
    assert latest_era_event["era_index"] == 8
    assert latest_era_event["era_id"] == "modern_engineering"

    # core/technology.py::advance() itself does NOT emit era_advanced
    country2 = state.countries["MARIS"]
    _unlock_prereqs(country2, state.config, "gunpowder")
    select(country2, state.config, "gunpowder")
    advance(state, country2, 1000.0)
    assert state.event_log[-1]["type"] == "research_completed"
    assert state.event_log[-1]["node"] == "gunpowder"


@pytest.mark.parametrize("node_id", ERA4_NODES)
def test_chronicle_assigns_era4_nodes_to_early_modern_age(state, node_id):
    state.day_index = 10
    node_name = state.config["research_tree"][node_id]["name"]
    state.record("research_completed", country_id="ELAR", node=node_id, name=node_name)
    cards = chronicle.extract_fact_cards(state)
    transition = next(card for card in cards if card.category == "era_transition")
    assert transition.era_id == "early_modern_age"
    assert transition.metrics["era"] == "第四卷：火药与大航海前夜"


def test_chronicle_handles_era_advanced_and_preserves_steam_power(state):
    state.day_index = 5
    state.record("research_completed", country_id="ELAR", node="gunpowder", name="火药与火器")
    state.record(
        "era_advanced",
        country_id="ELAR",
        era_index=7,
        era_id="early_modern_age",
        era_name="火药与大航海前夜",
        era_short="时代 VII · 大航海前夜",
    )
    state.day_index = 20
    state.record("research_completed", country_id="ELAR", node="steam_power", name="蒸汽动力")
    cards = chronicle.extract_fact_cards(state)
    transitions = [card for card in cards if card.category == "era_transition"]
    assert [t.era_id for t in transitions] == ["early_modern_age", "industrial_revolution"]


def test_required_tech_gating_for_units_buildings_policies_and_ai():
    state = GameState.new(seed=2000)
    config = state.config
    config["units"]["MUSKETEER"] = {
        "label": "火绳枪兵",
        "color": "#a85c32",
        "power": 3.4,
        "defense": 2.4,
        "max_count": 8,
        "cost": {"treasury": 14.0, "food": 8.0},
        "upkeep_per_day": 0.14,
        "required_technology": None,
        "required_tech": "gunpowder",
        "counters": {},
        "terrain": {},
    }
    config["buildings"]["HARBOR"] = {
        "label": "商港",
        "cost": 20.0,
        "days": 30.0,
        "allowed_biomes": ["grassland", "forest", "savanna", "steppe", "wetland", "desert"],
        "required_technology": None,
        "required_tech": "oceanic_navigation",
    }
    config["policies"]["CENTRALIZATION"] = {
        "label": "中央集权",
        "food": 0.96,
        "mining": 1.08,
        "construction": 1.2,
        "research": 1.05,
        "tax": 1.25,
        "stability": -4.0,
        "required_tech": "centralization",
    }
    config["stability"]["policy_bonus"]["CENTRALIZATION"] = -4.0
    validate_content(config)

    engine = RuleEngine(state, planner=None, enable_city_manager=False, enable_frontier_ai=False)
    country = state.countries["ELAR"]
    country.treasury = 10_000.0
    country.food = 10_000.0
    free_tile = next(
        coord for coord in country.tiles
        if coord not in country.buildings and not state.world.tile(coord).get("river")
    )
    country.buildings[free_tile] = "BARRACKS"
    army = country.new_army(tile=free_tile, recruiting=True)

    # 1. Locked before research
    assert not unit_unlocked(country, "MUSKETEER", config)
    options_before = {row["unit"]: row for row in recruit_options(country, config)}
    assert options_before["MUSKETEER"]["unlocked"] is False
    assert options_before["MUSKETEER"]["reason"] == "需研究「火药与火器」"

    res_recruit = engine.apply_action("ELAR", {
        "type": "MILITARY", "operation": "RECRUIT", "unit": "MUSKETEER", "strength": 1, "army_id": army.army_id,
    })
    assert not res_recruit.accepted and res_recruit.reason_code == "TECHNOLOGY_REQUIRED"

    res_set_unit = engine.apply_action("ELAR", {
        "type": "MILITARY", "operation": "SET_RECRUIT_UNIT", "army_id": army.army_id, "unit": "MUSKETEER",
    })
    assert not res_set_unit.accepted and res_set_unit.reason_code == "TECHNOLOGY_REQUIRED"

    build_tile = next(
        coord for coord in country.tiles
        if coord not in country.buildings and not state.world.tile(coord).get("river")
    )
    preview_locked = preview_building(state, country, build_tile, "HARBOR")
    assert preview_locked["valid"] is False and preview_locked["reason_code"] == "TECHNOLOGY_REQUIRED"

    res_build = engine.apply_action("ELAR", {
        "type": "BUILD", "tile": {"col": build_tile[0], "row": build_tile[1]}, "building": "HARBOR",
    })
    assert not res_build.accepted and res_build.reason_code == "TECHNOLOGY_REQUIRED"

    res_policy = engine.apply_action("ELAR", {"type": "SET_POLICY", "priority": "CENTRALIZATION"})
    assert not res_policy.accepted and res_policy.reason_code == "TECHNOLOGY_REQUIRED"

    # HeuristicAgent skips locked units and locked preferred policy
    agent = HeuristicAgent("ELAR")
    agent.preference["policy"] = "CENTRALIZATION"
    obs = build_observation(state, "ELAR")
    assert agent._recruit_choice(obs, {"units": ["MUSKETEER", "MILITIA"]}, 1) == "MILITIA"
    decision = asyncio.run(agent.decide(obs))
    assert not any(
        a.get("type") == "SET_POLICY" and a.get("priority") == "CENTRALIZATION"
        for a in decision["actions"]
    )

    # 2. Unlocked after research
    country.known_techs = sorted(set(country.known_techs) | {"gunpowder", "oceanic_navigation", "centralization"})
    assert unit_unlocked(country, "MUSKETEER", config)
    options_after = {row["unit"]: row for row in recruit_options(country, config)}
    assert options_after["MUSKETEER"]["unlocked"] is True
    assert options_after["MUSKETEER"]["can_recruit"] is True

    assert engine.apply_action("ELAR", {
        "type": "MILITARY", "operation": "SET_RECRUIT_UNIT", "army_id": army.army_id, "unit": "MUSKETEER",
    }).accepted
    assert engine.apply_action("ELAR", {
        "type": "MILITARY", "operation": "RECRUIT", "unit": "MUSKETEER", "strength": 1, "army_id": army.army_id,
    }).accepted
    assert preview_building(state, country, build_tile, "HARBOR")["valid"] is True
    assert engine.apply_action("ELAR", {
        "type": "BUILD", "tile": {"col": build_tile[0], "row": build_tile[1]}, "building": "HARBOR",
    }).accepted
    assert engine.apply_action("ELAR", {"type": "SET_POLICY", "priority": "CENTRALIZATION"}).accepted
    assert country.policy == "CENTRALIZATION"

    obs_unlocked = build_observation(state, "ELAR")
    assert agent._recruit_choice(obs_unlocked, {"units": ["MUSKETEER", "MILITIA"]}, 1) == "MUSKETEER"


def test_messages_format_era_advanced(state):
    event = {
        "type": "era_advanced",
        "country_id": "MARIS",
        "era_index": 7,
        "era_id": "early_modern_age",
        "era_name": "火药与大航海前夜",
        "era_short": "时代 VII · 大航海前夜",
    }
    messages = compose_ruler_messages(state, [event], {})
    assert len(messages) == 1
    assert messages[0]["country_id"] == "MARIS"
    assert "火药与大航海前夜" in messages[0]["text"]


@pytest.mark.parametrize("save_rel", [
    "examples/hexfirst/save.json",
    "examples/civil_networks/save.json",
])
def test_legacy_saves_load_with_advanced_eras_and_replay_cleanly(save_rel):
    save_path = ROOT / save_rel
    loaded = GameState.load(save_path)
    assert [era["id"] for era in loaded.config["advanced_eras"]] == [
        "early_modern_age",
        "modern_engineering",
    ]
    for node_id in ERA4_NODES:
        assert node_id in loaded.config["research_tree"]
    assert replay_saved_actions(save_path).fingerprint() == loaded.fingerprint()
