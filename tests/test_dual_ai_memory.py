"""Tests for Fast/Slow Dual-Layer AI and Structured Historical Memory."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agents.dual_ai import DualLayerAgent, detect_high_value_triggers
from agents.heuristic import HeuristicAgent
from agents.llm_adapter import CallBudget, LLMSettings
from agents.scheduler import build_observation
from core.memory import (
    bilateral_memory_modifiers,
    compact_memory_context,
    evolve_personality,
    record_memory,
)
from core.rules import RuleEngine
from core.simulation import Simulation
from core.state import GameState


def test_fast_ai_multi_year_deterministic_zero_llm():
    def _run_two_years(seed: int) -> str:
        sim = Simulation.new(seed=seed)
        agents = {cid: HeuristicAgent(cid) for cid in sim.state.countries}
        for day in range(730):
            if day % 90 == 0:
                for cid in sorted(sim.state.countries):
                    obs = build_observation(sim.state, cid)
                    decision = asyncio.run(agents[cid].decide(obs))
                    sim.engine.apply_decision(cid, decision)
            sim.engine.step_day(force=True)
        return sim.state.fingerprint()

    fp1 = _run_two_years(7777)
    fp2 = _run_two_years(7777)
    assert fp1 == fp2


def test_dual_ai_triggers_only_on_high_value_nodes_and_executes_intent():
    state = GameState.new(seed=8080)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cids = sorted(state.countries)
    actor, rival = cids[0], cids[1]
    country = state.countries[actor]
    country.treasury = 400.0
    country.food = 300.0
    country.stability = 75.0
    state.day_index = 200

    # Calm state -> 0 triggers, 0 slow calls
    obs_calm = build_observation(state, actor)
    assert detect_high_value_triggers(obs_calm) == []

    seen_payloads: list[dict] = []

    def mock_slow(payload: dict) -> dict:
        seen_payloads.append(payload)
        return {
            "intent": "fortify_and_stockpile",
            "target_country": None,
            "duration_days": 360,
            "statement": "面对饥荒危机，全国转向固守积粮。",
        }

    dual = DualLayerAgent(actor, slow_callable=mock_slow, cooldown_days=90)
    dec_calm = asyncio.run(dual.decide(obs_calm))
    assert dual.slow_calls == 0
    assert dual.fast_calls == 1
    assert "strategic_intent" not in dec_calm

    # Record historical memory and trigger severe food crisis -> slow layer wakes up!
    record_memory(country, "blood_feud", day=190, other=rival, summary="边境失地")
    country.food = 5.0
    obs_crisis = build_observation(state, actor)
    triggers = detect_high_value_triggers(obs_crisis)
    assert "severe_crisis" in triggers

    dec_crisis = asyncio.run(dual.decide(obs_crisis))
    assert dual.slow_calls == 1
    assert dec_crisis["strategic_intent"]["intent"] == "fortify_and_stockpile"
    assert dec_crisis["strategic_intent"]["source"] == "llm"
    assert dec_crisis["public_statement"] == "面对饥荒危机，全国转向固守积粮。"

    # Compact historical memory is included in the slow LLM prompt context
    user_ctx = json.loads(seen_payloads[0]["messages"][1]["content"])
    assert any(item["tag"] == "blood_feud" and item["other"] == rival for item in user_ctx["historical_memory"])

    # RuleEngine persists strategic_intent and records strategic_intent_set event
    engine.apply_decision(actor, dec_crisis)
    assert country.strategic_intent["intent"] == "fortify_and_stockpile"
    assert any(e["type"] == "strategic_intent_set" and e["country_id"] == actor for e in state.event_log)

    # Budget-exhausted real LLM settings gracefully fall back to deterministic intent
    empty_budget = CallBudget(max_calls=0, max_cost_usd=0.0)
    settings = LLMSettings(provider="mock", model="mock", base_url="https://example.test", api_key_env="NONE")
    fallback_dual = DualLayerAgent(actor, settings=settings, budget=empty_budget)
    dec_fb = asyncio.run(fallback_dual.decide(obs_crisis))
    assert dec_fb["strategic_intent"]["source"] == "fallback"
    assert dec_fb["strategic_intent"]["intent"] == "fortify_and_stockpile"


def test_structured_historical_memory_affects_ai_and_evolves_personality(tmp_path: Path):
    state = GameState.new(seed=9090)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cids = sorted(state.countries)
    a, b = cids[0], cids[1]
    ca, cb = state.countries[a], state.countries[b]
    ca.treasury = 500.0
    cb.treasury = 500.0

    # Gift records aid_gratitude on recipient
    assert engine.apply_action(a, {"type": "DIPLOMACY", "operation": "GIFT", "target": b, "amount": 20.0}).accepted
    assert any(m["tag"] == "aid_gratitude" and m["other"] == a for m in cb.memory)
    mod_pos = bilateral_memory_modifiers(cb, a, state.day_index)
    assert mod_pos["relation_bias"] > 0
    assert mod_pos["war_propensity_delta"] < 0

    # War declaration records war_aggressor on defender
    assert engine.apply_action(a, {"type": "DIPLOMACY", "operation": "DECLARE_WAR", "target": b}).accepted
    assert any(m["tag"] == "war_aggressor" and m["other"] == a for m in cb.memory)

    # Capture event records blood_feud on defender & imperial_triumph on attacker
    state.record("city_captured", attacker=a, defender=b, city_id=cb.cities[0].city_id)
    assert any(m["tag"] == "blood_feud" and m["other"] == a for m in cb.memory)
    assert any(m["tag"] == "imperial_triumph" and m["other"] == b for m in ca.memory)
    mod_neg = bilateral_memory_modifiers(cb, a, state.day_index)
    assert mod_neg["relation_bias"] < 0
    assert mod_neg["war_propensity_delta"] > 0

    # Personality evolution: repeated imperial triumphs shift neutral -> aggressive
    ca.personality = "neutral"
    record_memory(ca, "imperial_triumph", day=state.day_index + 40, other=b, weight=1.5)
    record_memory(ca, "blood_feud", day=state.day_index + 80, other=b, weight=1.5)
    new_p, changed = evolve_personality(ca, state.day_index + 80)
    assert changed is True and new_p == "aggressive"

    # Compact context & save/load round-trip
    ctx = compact_memory_context(cb, state.day_index)
    assert len(ctx) >= 2
    save_file = tmp_path / "memory_save.json"
    state.save(save_file)
    reloaded = GameState.load(save_file)
    assert len(reloaded.countries[b].memory) == len(cb.memory)
