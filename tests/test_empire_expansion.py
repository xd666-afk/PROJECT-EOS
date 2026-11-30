"""Tests for dynamic empire capacity, overextension, natural city border growth, and strategic AI frontier expansion."""
from __future__ import annotations

from pathlib import Path

from core.frontier import (
    choose_border_growth,
    choose_frontier,
    city_tile_cap,
    effective_max_outposts,
    empire_capacity,
)
from core.replay import replay_saved_actions
from core.rules import RuleEngine
from core.state import CityState, GameState


def test_dynamic_empire_capacity_and_overextension():
    state = GameState.new(seed=5050)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=False)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]

    # Early Bronze Age baseline: 4 outposts (5 total cities)
    country.known_techs = []
    cap0 = empire_capacity(country, state.config)
    assert cap0["max_outposts"] == 4
    assert cap0["overextension_cities"] == 0
    assert cap0["upkeep_multiplier"] == 1.0

    # Researching laws + bureaucracy + centralization + CENTRALIZATION policy raises capacity to 12 outposts
    country.known_techs = ["laws", "bureaucracy", "centralization"]
    country.policy = "CENTRALIZATION"
    cap1 = empire_capacity(country, state.config)
    assert cap1["max_outposts"] == 4 + 1 + 2 + 3 + 2
    assert effective_max_outposts(country, state.config) == 12

    # Simulate overextension: reset techs/policy and add extra conquered cities beyond cap (5)
    country.known_techs = []
    country.policy = "BALANCED"
    base_center = country.cities[0].center
    for idx in range(6):
        country.cities.append(
            CityState(
                city_id=f"{cid}-EXTRA-{idx}",
                name=f"远省{idx}",
                center=base_center,
                population=1000,
                focus="balanced",
                tiles=[base_center],
            )
        )
    cap_over = empire_capacity(country, state.config)
    assert cap_over["overextension_cities"] == 2
    assert cap_over["upkeep_multiplier"] > 1.0
    assert cap_over["stability_drag_per_day"] > 0.0

    country.stability = 70.0
    engine.step_day(force=True)
    # Overextension applies real stability drag during settlement
    assert country.stability <= 70.0


def test_natural_city_border_growth_and_deterministic_replay(tmp_path: Path):
    state = GameState.new(seed=6060)
    engine = RuleEngine(state, enable_city_manager=False, enable_frontier_ai=True)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]
    city = country.cities[0]
    initial_city_tiles = len(city.tiles)
    assert city_tile_cap(city, country, state.config) > initial_city_tiles

    growth = choose_border_growth(state, country)
    assert growth is not None

    # Advance to day 90 -> _expand_frontiers triggers quarterly CLAIM_BORDER
    for _ in range(91):
        engine.step_day(force=True)

    assert len(city.tiles) > initial_city_tiles
    assert any(
        e["type"] == "city_border_expanded" and e["country_id"] == cid
        for e in state.event_log
    )

    # Save & replay reproduces exact expanded borders and fingerprint
    save_path = tmp_path / "border_growth_save.json"
    state.save(save_path)
    replayed = replay_saved_actions(save_path)
    assert replayed.fingerprint() == state.fingerprint()
    assert len(replayed.countries[cid].cities[0].tiles) == len(city.tiles)


def test_strategic_frontier_selection_returns_valid_dry_land():
    state = GameState.new(seed=7070)
    cid = sorted(state.countries)[0]
    country = state.countries[cid]
    for personality in ("conservative", "neutral", "aggressive"):
        country.personality = personality
        coord = choose_frontier(state, country)
        assert coord is not None
        tile = state.world.tile(coord)
        assert tile["land"] and not tile.get("river") and not tile.get("lake")
