"""Tests for natural & man-made city founding constraints and hard-founding penalties."""
from __future__ import annotations

from pathlib import Path

from core.frontier import (
    MAX_FORCE_OVER_CAP,
    choose_frontier,
    effective_max_outposts,
    evaluate_settle_site,
)
from core.replay import replay_saved_actions
from core.rules import RuleEngine
from core.state import CityState, GameState
from core.terrain import is_water
from live_server import LiveSession
from worldgen import hex_distance


def _adjacent_unowned_land(state: GameState, country):
    owned = {t for c in state.countries.values() for t in c.tiles}
    out = []
    seen = set()
    for origin in country.tiles:
        for nb in state.world.neighbors(*origin):
            if nb in owned or nb in seen:
                continue
            seen.add(nb)
            tile = state.world.tile(nb)
            if tile["land"] and not is_water(tile):
                out.append(nb)
    return out


def test_hard_minimum_city_distance_cannot_be_forced():
    state = GameState.new(seed=9101)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    elar = state.countries["ELAR"]
    elar.treasury = 500.0
    candidates = _adjacent_unowned_land(state, elar)
    target = candidates[0]

    # Put a city 2 hexes away from target -> hard blocked even with force=True
    near_tile = next(nb for nb in state.world.neighbors(*target) if state.world.tile(nb)["land"])
    elar.cities.append(
        CityState(
            city_id="ELAR-C9",
            name="近邻城",
            center=near_tile,
            population=2000,
            focus="balanced",
            tiles=[near_tile],
        )
    )
    assert hex_distance(target, near_tile) == 1
    site = evaluate_settle_site(state, elar, target, force=True)
    assert site["hard_blocked"] is True
    assert site["hard_reason_code"] == "TOO_CLOSE_TO_CITY"

    res = engine.apply_action("ELAR", {
        "type": "SETTLE",
        "tile": {"col": target[0], "row": target[1]},
        "force": True,
    })
    assert not res.accepted
    assert res.reason_code == "TOO_CLOSE_TO_CITY"


def test_harsh_natural_site_requires_force_and_applies_penalties():
    state = GameState.new(seed=9202)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    elar = state.countries["ELAR"]
    elar.treasury = 300.0
    elar.food = 150.0
    elar.stability = 70.0
    target = _adjacent_unowned_land(state, elar)[0]

    # Mutate target tile to harsh alpine terrain (no river)
    state.world.tile(target)["biome"] = "alpine"
    state.world.tile(target)["elevation_m"] = 1400.0

    # Normal SETTLE must be rejected with FORCE_REQUIRED
    denied = engine.apply_action("ELAR", {
        "type": "SETTLE",
        "tile": {"col": target[0], "row": target[1]},
    })
    assert not denied.accepted
    assert denied.reason_code == "FORCE_REQUIRED"

    # Forced SETTLE succeeds and applies treasury + food + stability + unrest/livability penalties
    treasury_before = elar.treasury
    food_before = elar.food
    stab_before = elar.stability
    forced = engine.apply_action("ELAR", {
        "type": "SETTLE",
        "tile": {"col": target[0], "row": target[1]},
        "force": True,
    })
    assert forced.accepted
    assert forced.effects["forced"] is True
    assert elar.treasury < treasury_before - state.config["expansion"]["treasury_cost"]
    assert elar.food < food_before
    assert elar.stability < stab_before
    new_city = elar.cities[-1]
    assert new_city.livability < 55.0
    assert new_city.unrest >= 12.0


def test_over_cap_and_wartime_hard_founding_and_hard_limit():
    state = GameState.new(seed=9303)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    elar = state.countries["ELAR"]
    elar.treasury = 800.0
    elar.food = 250.0
    elar.stability = 75.0
    max_out = effective_max_outposts(elar, state.config)

    # Fill outposts up to administrative cap
    elar.outposts = [(0, i) for i in range(max_out)]
    target = _adjacent_unowned_land(state, elar)[0]

    # Normal SETTLE hits OUTPOST_LIMIT
    denied = engine.apply_action("ELAR", {
        "type": "SETTLE",
        "tile": {"col": target[0], "row": target[1]},
    })
    assert not denied.accepted
    assert denied.reason_code == "OUTPOST_LIMIT"

    # Forced SETTLE breaks cap while eating heavy stability & unrest penalty
    stab_before = elar.stability
    res = engine.apply_action("ELAR", {
        "type": "SETTLE",
        "tile": {"col": target[0], "row": target[1]},
        "force": True,
    })
    assert res.accepted
    assert elar.stability <= stab_before - 8.0
    assert elar.cities[-1].unrest >= 25.0

    # Reaching max_out + MAX_FORCE_OVER_CAP hits absolute hard limit
    elar.outposts = [(0, i) for i in range(max_out + MAX_FORCE_OVER_CAP)]
    target2 = next(
        t for t in _adjacent_unowned_land(state, elar)
        if all(hex_distance(t, c.center) >= 3 for c in elar.cities)
    )
    hard_cap = engine.apply_action("ELAR", {
        "type": "SETTLE",
        "tile": {"col": target2[0], "row": target2[1]},
        "force": True,
    })
    assert not hard_cap.accepted
    assert hard_cap.reason_code == "OUTPOST_HARD_LIMIT"


def test_settle_preview_is_pure_and_forced_settle_replays_deterministically(tmp_path: Path):
    session = LiveSession(paused=True)
    session.control("take_control", "ELAR")
    state = session.simulation.state
    elar = state.countries["ELAR"]
    target = _adjacent_unowned_land(state, elar)[0]

    fp_before = state.fingerprint()
    preview = session.settle_preview("ELAR", {"col": target[0], "row": target[1]})
    assert preview["ok"] is True
    assert preview["site"]["grade"] in {"S", "A", "B", "C", "D"}
    assert "natural_factors" in preview["site"] and "manmade_factors" in preview["site"]
    assert state.fingerprint() == fp_before

    # Real logged wartime declaration + forced settle replays byte-for-byte identically
    sim_state = GameState.new(seed=9404)
    engine = RuleEngine(sim_state, enable_city_manager=False, enable_frontier_ai=False)
    r_target = _adjacent_unowned_land(sim_state, sim_state.countries["ELAR"])[0]
    war = engine.apply_action("ELAR", {
        "type": "DIPLOMACY",
        "operation": "DECLARE_WAR",
        "target": "VAYR",
    })
    assert war.accepted
    res = engine.apply_action("ELAR", {
        "type": "SETTLE",
        "tile": {"col": r_target[0], "row": r_target[1]},
        "force": True,
    })
    assert res.accepted
    assert res.effects["forced"] is True
    save_path = tmp_path / "forced_settle_replay.json"
    sim_state.save(save_path)
    replayed = replay_saved_actions(save_path)
    assert replayed.fingerprint() == sim_state.fingerprint()

    html = Path("d:/DDDatg/PROJECT-EOS/dashboard.html").read_text(encoding="utf-8")
    for token in ("/api/settle_preview", "settleSiteCard", "settleForceBtn", "硬吃惩罚强建"):
        assert token in html
