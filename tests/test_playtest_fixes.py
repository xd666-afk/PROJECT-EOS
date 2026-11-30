"""Regression tests for the 7 bugs uncovered by the browser + 10-year headless playtests."""
from __future__ import annotations

import asyncio
from pathlib import Path

from agents.dual_ai import DualLayerAgent, detect_high_value_triggers
from agents.heuristic import HeuristicAgent
from agents.scheduler import build_observation
from core.memory import record_memory
from core.messages import _messages_for_event
from core.replay import replay_saved_actions
from core.rules import RuleEngine
from core.state import CityState, GameState
from core.terrain import is_water


def test_p0_city_id_never_collides_after_losing_a_city():
    state = GameState.new(seed=1111)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]
    country.treasury = 500.0
    country.population = 30000
    # Simulate having C1 and C3 (C2 was captured by an enemy)
    center = country.cities[0].center
    country.cities.append(
        CityState(city_id=f"{cid}-C3", name="青原城2", center=center, population=2000, focus="balanced", tiles=[center])
    )
    # Find a valid adjacent unowned dry land tile to settle
    owned = {t for c in state.countries.values() for t in c.tiles}
    target = next(
        nb for t in country.tiles for nb in state.world.neighbors(*t)
        if nb not in owned and state.world.tile(nb)["land"] and not is_water(state.world.tile(nb))
    )
    res = engine.apply_action(cid, {"type": "SETTLE", "tile": {"col": target[0], "row": target[1]}})
    assert res.accepted, res.reason_text
    ids = [c.city_id for c in country.cities]
    names = [c.name for c in country.cities]
    assert len(ids) == len(set(ids)), f"duplicate city_id: {ids}"
    assert len(names) == len(set(names)), f"duplicate city name: {names}"
    assert f"{cid}-C4" in ids


def test_p0_strategic_intent_replays_deterministically(tmp_path: Path):
    state = GameState.new(seed=2222)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cids = sorted(state.countries)
    cid, rival = cids[0], cids[1]
    # Trigger diplomatic_threshold via a real logged action (no out-of-band state mutation)
    assert engine.apply_action(cid, {"type": "DIPLOMACY", "operation": "DECLARE_WAR", "target": rival}).accepted
    dual = DualLayerAgent(
        cid,
        slow_callable=lambda _p: {
            "intent": "fortify_and_stockpile",
            "target_country": None,
            "duration_days": 360,
            "statement": "战时固守积粮。",
        },
    )
    obs = build_observation(state, cid)
    dec = asyncio.run(dual.decide(obs))
    engine.apply_decision(cid, dec)
    engine.step_day(force=True)

    save_path = tmp_path / "dual_replay.json"
    state.save(save_path)
    replayed = replay_saved_actions(save_path)
    assert replayed.countries[cid].strategic_intent == state.countries[cid].strategic_intent
    assert replayed.fingerprint() == state.fingerprint()


def test_p1_dual_ai_respects_cooldown_during_sustained_crisis():
    state = GameState.new(seed=3333)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]
    country.stability = 20.0
    country.strategic_intent = {
        "intent": "fortify_and_stockpile",
        "target_country": None,
        "issued_day": 100,
        "expires_day": 460,
        "statement": "已进入固守积粮",
        "triggers": ["severe_crisis"],
        "source": "llm",
    }
    state.day_index = 131  # 31 days later, within 90-day cooldown
    obs = build_observation(state, cid)
    assert detect_high_value_triggers(obs, last_slow_day=100, cooldown_days=90) == []


def test_p1_research_completed_message_never_prints_none():
    state = GameState.new(seed=4444)
    cid = sorted(state.countries)[0]
    msgs = _messages_for_event(
        state,
        {"type": "research_completed", "country_id": cid, "node": "coinage", "name": "货币经济", "field": None, "level": None},
    )
    assert len(msgs) == 1
    assert "None" not in msgs[0]["text"]
    assert "货币经济" in msgs[0]["text"]


def test_p2_ai_defender_recruits_while_at_war():
    state = GameState.new(seed=5555)
    cids = sorted(state.countries)
    defender, attacker = cids[0], cids[1]
    c = state.countries[defender]
    c.at_war_with = [attacker]
    c.armies.clear()
    c.treasury = 80.0
    c.food = 80.0
    state.day_index = 30  # even before normal recruit_day!
    obs = build_observation(state, defender)
    dec = asyncio.run(HeuristicAgent(defender).decide(obs))
    assert any(a["type"] == "MILITARY" and a.get("operation") == "RECRUIT" for a in dec["actions"])


def test_p2_aid_gratitude_merges_across_31_day_months():
    state = GameState.new(seed=6666)
    cids = sorted(state.countries)
    a, b = cids[0], cids[1]
    cb = state.countries[b]
    for day in (31, 62, 93, 124):
        record_memory(cb, "aid_gratitude", day=day, other=a, summary="赠礼")
    aid_entries = [m for m in cb.memory if m["tag"] == "aid_gratitude" and m["other"] == a]
    assert len(aid_entries) == 1


def test_p2_trade_port_rejects_strictly_inland_tile():
    state = GameState.new(seed=7777)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cid = sorted(state.countries)[0]
    c = state.countries[cid]
    c.treasury = 500.0
    c.known_techs = sorted(set(c.known_techs) | {"oceanic_navigation"})
    inland = next(
        (
            t for t in c.tiles
            if state.world.tile(t)["land"]
            and not is_water(state.world.tile(t))
            and not any(is_water(state.world.tiles.get(nb)) for nb in state.world.neighbors(*t))
            and state.world.tile(t)["biome"] in state.config["buildings"]["TRADE_PORT"]["allowed_biomes"]
        ),
        None,
    )
    if inland is not None:
        res = engine.apply_action(cid, {"type": "BUILD", "tile": {"col": inland[0], "row": inland[1]}, "building": "TRADE_PORT"})
        assert not res.accepted
        assert res.reason_code == "REQUIRES_WATER_ACCESS"
