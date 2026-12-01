"""Tests for provincial unrest, overextension fragmentation, secession execution, and replay safety."""
from __future__ import annotations

from pathlib import Path

from core.chronicle import extract_fact_cards, render_mock_entry
from core.replay import replay_saved_actions
from core.rules import RuleEngine
from core.secession import update_provincial_unrest
from core.state import CityState, GameState
from core.terrain import is_water
from live_server import LiveSession


def _add_distant_province(state: GameState, cid: str, name: str = "远疆") -> CityState:
    country = state.countries[cid]
    owned = {t for c in state.countries.values() for t in c.tiles}
    capital = state.capital_center(cid)
    # Pick a dry unowned land tile preferably far from capital
    candidates = [
        coord for coord, tile in state.world.tiles.items()
        if coord not in owned and tile.get("land") and not is_water(tile)
    ]
    assert candidates
    center = max(candidates, key=lambda p: abs(p[0] - capital[0]) + abs(p[1] - capital[1]))
    claimed = [center]
    for nb in state.world.neighbors(*center):
        if nb not in owned and state.world.tile(nb).get("land") and not is_water(state.world.tile(nb)):
            claimed.append(nb)
            if len(claimed) >= 3:
                break
    for coord in claimed:
        country.tiles.append(coord)
        country.outposts.append(coord) if coord == center else None
    city = CityState(
        city_id=f"{cid}-PROV-1",
        name=name,
        center=center,
        population=3000,
        focus="balanced",
        tiles=claimed,
        founded_day=state.day_index,
        food_stock=35.0,
    )
    country.cities.append(city)
    country.population += 3000
    return city


def test_unrest_accumulates_under_overextension_and_cools_with_garrison():
    state = GameState.new(seed=8181)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]
    country.known_techs = []
    country.stability = 30.0
    country.war_exhaustion = 12.0
    # Add 6 cities to exceed base capacity (5)
    for idx in range(5):
        _add_distant_province(state, cid, name=f"边城{idx}")
    province = country.cities[-1]
    capital = country.cities[0]

    for _ in range(10):
        update_provincial_unrest(state)

    assert capital.unrest == 0.0
    assert province.unrest > 0.0

    # Cool down: high stability, zero overextension, high security, and friendly garrison
    country.cities = [capital, province]
    country.stability = 80.0
    country.war_exhaustion = 0.0
    province.security = 80.0
    province.food_unmet = 0.0
    country.new_army(tile=province.center, units={"MILITIA": 2})
    before = province.unrest
    update_provincial_unrest(state)
    assert province.unrest < before


def test_secession_execution_conservation_chronicle_and_30_day_survival(tmp_path: Path):
    state = GameState.new(seed=8282)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=True)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]
    # Found a real second city via logged SETTLE action so replay starts from the same world
    owned = {t for c in state.countries.values() for t in c.tiles}
    settle_target = next(
        nb for t in country.tiles for nb in state.world.neighbors(*t)
        if nb not in owned and state.world.tile(nb)["land"] and not is_water(state.world.tile(nb))
    )
    res = engine.apply_action(cid, {"type": "SETTLE", "tile": {"col": settle_target[0], "row": settle_target[1]}})
    assert res.accepted
    province = country.cities[-1]
    assert engine.apply_action(cid, {"type": "TRIGGER_SECESSION", "city_id": province.city_id}).accepted

    rebel_id = f"{cid}_R1"
    assert rebel_id in state.countries
    rebel = state.countries[rebel_id]
    assert rebel.parent_country_id == cid
    assert rebel.flag is not None
    assert rebel.color
    assert rebel_id in country.at_war_with
    assert cid in rebel.at_war_with
    assert any(m["tag"] == "blood_feud" and m["other"] == rebel_id for m in country.memory)
    assert any(m["tag"] == "war_aggressor" and m["other"] == cid for m in rebel.memory)

    for c in state.countries.values():
        assert c.population == sum(city.population for city in c.cities)

    # Landmark chronicle card is generated for the secession
    facts = extract_fact_cards(state)
    secession_facts = [f for f in facts if "独立" in f.summary_seed or f.importance == "landmark"]
    assert secession_facts
    entry = render_mock_entry(secession_facts[0])
    assert entry.title and entry.body and entry.epilogue

    # Survive 30 days of weather, hazards, economy, military, and scheduler without KeyErrors
    for _ in range(30):
        engine.step_day(force=True)

    # Save & deterministic replay matches fingerprint
    save_path = tmp_path / "secession_save.json"
    state.save(save_path)
    replayed = replay_saved_actions(save_path)
    assert replayed.fingerprint() == state.fingerprint()
    assert rebel_id in replayed.countries


def test_live_session_and_legacy_save_after_secession(monkeypatch, tmp_path: Path):
    import live_server
    monkeypatch.setattr(live_server, "SAVE_DIR", tmp_path)
    session = LiveSession(speed=1.0, maximum_day=1, paused=True)
    try:
        state = session.simulation.state
        cid = sorted(state.countries)[0]
        prov = _add_distant_province(state, cid, name="西漠")
        res = session.simulation.engine.apply_action(cid, {"type": "TRIGGER_SECESSION", "city_id": prov.city_id})
        assert res.accepted
        snap = session.snapshot()
        rebel_id = f"{cid}_R1"
        assert rebel_id in snap["countries"]
        assert snap["countries"][rebel_id]["name"]
        assert snap["countries"][rebel_id]["flag"] is not None
        agents = session.agent_payload()
        assert rebel_id in agents["countries"]
    finally:
        session._stop.set()
        session.thread.join(timeout=2)

    sample = Path("examples/civil_networks/save.json")
    if sample.exists():
        replayed = replay_saved_actions(sample)
        assert replayed.day_index >= 0
