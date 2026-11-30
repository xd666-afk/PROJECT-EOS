"""Dynamic empire administrative capacity, natural city border growth, and strategic AI frontier expansion."""
from __future__ import annotations

from typing import Any

from core.terrain import is_water, river_bank

EMPIRE_CAPACITY_TECH_BONUSES: dict[str, int] = {
    "laws": 1,
    "bureaucracy": 2,
    "civil_service": 2,
    "centralization": 3,
    "modern_engineering": 3,
}


def _owned_map(state) -> dict[tuple[int, int], str]:
    return {
        coord: country.country_id
        for country in state.countries.values()
        for coord in country.tiles
    }


def empire_capacity(country: Any, config: dict[str, Any]) -> dict[str, Any]:
    """Compute dynamic outpost/city capacity and overextension penalties for a realm."""
    expansion = config.get("expansion") or {}
    base_outposts = int(expansion.get("max_outposts", 4))
    known = set(getattr(country, "known_techs", ()))
    tech_bonus = sum(
        bonus for tech_id, bonus in EMPIRE_CAPACITY_TECH_BONUSES.items()
        if tech_id in known
    )
    policy_bonus = 2 if getattr(country, "policy", "") == "CENTRALIZATION" else 0
    max_outposts = base_outposts + tech_bonus + policy_bonus
    # Base capital + max_outposts = administrative city capacity
    max_cities = max_outposts + 1
    current_cities = len(getattr(country, "cities", ()))
    overextension_cities = max(0, current_cities - max_cities)
    upkeep_mult = round(1.0 + overextension_cities * 0.12, 4)
    stability_drag = round(overextension_cities * 0.04, 4)
    return {
        "base_outposts": base_outposts,
        "tech_bonus": tech_bonus,
        "policy_bonus": policy_bonus,
        "max_outposts": max_outposts,
        "max_cities": max_cities,
        "current_cities": current_cities,
        "overextension_cities": overextension_cities,
        "upkeep_multiplier": upkeep_mult,
        "stability_drag_per_day": stability_drag,
    }


def effective_max_outposts(country: Any, config: dict[str, Any]) -> int:
    return int(empire_capacity(country, config)["max_outposts"])


def city_tile_cap(city: Any, country: Any, config: dict[str, Any]) -> int:
    """Maximum tiles a city can naturally absorb as its population and era grow."""
    expansion = config.get("expansion") or {}
    base_tiles = int(expansion.get("city_tiles", 5))
    pop_step = max(500, int(expansion.get("border_growth_pop_step", 1800)))
    max_tiles = int(expansion.get("max_city_tiles", 28))
    pop_bonus = max(0, int(getattr(city, "population", 0)) // pop_step)
    known = set(getattr(country, "known_techs", ()))
    tech_bonus = sum(1 for key in ("laws", "bureaucracy", "centralization", "modern_engineering") if key in known)
    return min(max_tiles, base_tiles + pop_bonus + tech_bonus)


def choose_border_growth(state, country) -> tuple[str, tuple[int, int]] | None:
    """Pick one eligible city and its best adjacent unowned dry land tile for natural border growth."""
    owned = _owned_map(state)
    best_choice: tuple[float, int, int, str, tuple[int, int]] | None = None
    for city in country.cities:
        cap = city_tile_cap(city, country, state.config)
        if len(city.tiles) >= cap:
            continue
        seen: set[tuple[int, int]] = set()
        for origin in city.tiles:
            for coord in state.world.neighbors(*origin):
                if coord in owned or coord in seen:
                    continue
                seen.add(coord)
                tile = state.world.tile(coord)
                if not tile.get("land") or is_water(tile):
                    continue
                own_neighbors = sum(
                    1 for nb in state.world.neighbors(*coord)
                    if owned.get(nb) == country.country_id
                )
                foreign_neighbors = sum(
                    1 for nb in state.world.neighbors(*coord)
                    if nb in owned and owned[nb] != country.country_id
                )
                biome_score = {
                    "grassland": 4.0, "savanna": 3.2,
                    "wetland": 2.8, "forest": 2.6, "steppe": 2.0,
                    "desert": 0.8, "alpine": 0.4, "tundra": 0.4,
                }.get(tile["biome"], 0.5)
                score = (
                    biome_score
                    + (3.0 if river_bank(state.world, coord) else 0.0)
                    + own_neighbors * 3.5  # strong enclave / gap-filling preference
                    - foreign_neighbors * 1.5
                    - (abs(coord[0] - city.center[0]) + abs(coord[1] - city.center[1])) * 0.25
                )
                candidate = (score, -coord[1], -coord[0], city.city_id, coord)
                if best_choice is None or candidate > best_choice:
                    best_choice = candidate
    if best_choice is None:
        return None
    return best_choice[3], best_choice[4]


def choose_frontier(state, country) -> tuple[int, int] | None:
    """Pick a strategic adjacent unowned land tile for founding a new outpost/city."""
    owned = _owned_map(state)
    personality = str(getattr(country, "personality", "neutral"))
    intent = (getattr(country, "strategic_intent", None) or {}).get("intent")
    aggressive = personality == "aggressive" or intent == "expand_and_conquer"
    conservative = personality == "conservative" or intent == "fortify_and_stockpile"

    candidates: dict[tuple[int, int], tuple[float, int, int]] = {}
    capital = country.cities[0].center if country.cities else (0, 0)
    for origin in country.tiles:
        for coord in state.world.neighbors(*origin):
            if coord in owned or coord in candidates:
                continue
            tile = state.world.tile(coord)
            if not tile.get("land") or is_water(tile):
                continue
            own_neighbors = sum(
                1 for nb in state.world.neighbors(*coord)
                if owned.get(nb) == country.country_id
            )
            foreign_neighbor = any(
                neighbor in owned and owned[neighbor] != country.country_id
                for neighbor in state.world.neighbors(*coord)
            )
            biome = {
                "grassland": 4.0, "savanna": 3.2,
                "wetland": 3.0, "forest": 2.6, "steppe": 2.0,
                "desert": 0.8, "alpine": 0.2, "tundra": 0.2,
            }.get(tile["biome"], 0.5)
            mineral_bonus = 2.0 if (aggressive and float(tile.get("elevation_m", 0)) >= 600.0) else 0.0
            if aggressive:
                border_score = 3.0 if foreign_neighbor else 1.0
            elif conservative:
                border_score = 0.0 if foreign_neighbor else 8.0
            else:
                border_score = 0.0 if foreign_neighbor else 4.0
            cohesion_bonus = max(0, own_neighbors - 1) * 3.5
            score = (
                border_score
                + cohesion_bonus
                + (3.5 if river_bank(state.world, coord) else 0.0)
                + biome
                + mineral_bonus
                - abs(coord[0] - capital[0]) * 0.01
                - abs(coord[1] - capital[1]) * 0.01
            )
            candidates[coord] = (score, -coord[1], -coord[0])
    if not candidates:
        return None
    return max(candidates, key=candidates.get)


def frontier_ready(state, country, interval_days: int, treasury_reserve: float) -> bool:
    expansion = state.config["expansion"]
    if len(country.outposts) >= effective_max_outposts(country, state.config):
        return False
    if country.population < expansion["minimum_population"]:
        return False
    if country.treasury < expansion["treasury_cost"] + treasury_reserve:
        return False
    last_founded = max((city.founded_day for city in country.cities), default=0)
    return state.day_index - last_founded >= interval_days
