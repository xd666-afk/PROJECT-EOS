"""Provincial unrest accumulation, overextension fragmentation, and secession execution."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from core.frontier import empire_capacity
from core.memory import evolve_personality, record_memory
from core.state import CityState, CountryState, relation_key
from worldgen import hex_distance

REBEL_COLOR_PALETTE = [
    "#e08a58",
    "#72c49e",
    "#c974a8",
    "#8db3e2",
    "#d4b464",
    "#d66b6b",
    "#68b8b0",
    "#a89be0",
]


def _pick_rebel_color(state: Any, serial: int) -> str:
    used = {
        str(getattr(c, "color", "") or "").lower()
        for c in state.countries.values()
    }
    used.update(str(p.get("color", "")).lower() for p in state.world.polities.values())
    for offset in range(len(REBEL_COLOR_PALETTE)):
        candidate = REBEL_COLOR_PALETTE[(serial - 1 + offset) % len(REBEL_COLOR_PALETTE)]
        if candidate.lower() not in used:
            return candidate
    return REBEL_COLOR_PALETTE[(serial - 1) % len(REBEL_COLOR_PALETTE)]


def _rebel_name(trigger_city: CityState, parent: CountryState, state: Any) -> str:
    from core.names import pick_rebel_country_name
    from core.society import era_info

    tech_min = min(parent.technology.values()) if parent.technology else 1
    era_idx = int(era_info(state.config, tech_min, state.start_era_index).get("index", 1))
    if "gunpowder" in getattr(parent, "known_techs", ()):
        era_idx = max(era_idx, 7)
    existing = {c.name for c in state.countries.values()} | set(getattr(state, "country_names", {}).values())
    return pick_rebel_country_name(
        trigger_city.name,
        era_idx,
        used=existing,
        seed=int(getattr(state, "seed", 0) or 0),
        serial=int(getattr(state, "next_secession_number", 1) or 1),
    )


def update_provincial_unrest(state: Any) -> list[dict[str, Any]]:
    """Advance daily unrest for non-capital cities; return newly triggered secession candidates."""
    candidates: list[dict[str, Any]] = []
    for country in list(state.countries.values()):
        if len(country.cities) < 2:
            for city in country.cities:
                city.unrest = 0.0
            continue
        capital = state.capital_center(country.country_id)
        cap_info = empire_capacity(country, state.config)
        overext = int(cap_info["overextension_cities"])
        garrison_tiles = {
            army.tile for army in country.armies
            if army.tile is not None and army.strength > 0
        }
        best_trigger: tuple[float, CityState] | None = None
        for city in country.cities:
            if state.is_capital(country, city):
                city.unrest = 0.0
                continue
            in_crisis = overext > 0 or country.stability < 45.0 or country.war_exhaustion >= 10.0
            delta = 0.0
            if overext > 0:
                delta += 0.08 * overext
            if country.stability < 40.0:
                delta += (40.0 - country.stability) * 0.008
            if country.war_exhaustion >= 10.0:
                delta += (country.war_exhaustion - 10.0) * 0.015
            if capital is not None and (overext > 0 or country.stability < 50.0):
                dist = hex_distance(city.center, capital)
                if dist >= 12:
                    delta += 0.03
                elif dist >= 8:
                    delta += 0.01
            if city.security < 35.0:
                delta += 0.05
            if city.food_unmet > 0.0:
                delta += 0.06
            if bool(getattr(city, "supply_cut", False)):
                delta += 0.05
            if int(getattr(city, "plague_days", 0) or 0) > 0:
                delta += 0.04
            if city.budget == "austerity":
                delta += 0.03

            if country.stability >= 55.0 and overext == 0:
                delta -= 0.35
            if city.security >= 55.0:
                delta -= 0.20
            if any(hex_distance(g_tile, city.center) <= 1 for g_tile in garrison_tiles):
                delta -= 0.30

            prev = float(getattr(city, "unrest", 0.0))
            ceiling = 100.0 if in_crisis else 85.0
            city.unrest = round(max(0.0, min(ceiling, prev + delta)), 4)
            if prev < 65.0 <= city.unrest:
                recent_warn = any(
                    ev.get("type") == "provincial_unrest_warning"
                    and ev.get("city_id") == city.city_id
                    and (state.day_index - int(ev.get("day", -999))) < 90
                    for ev in state.event_log[-30:]
                )
                if not recent_warn:
                    state.record(
                        "provincial_unrest_warning",
                        country_id=country.country_id,
                        city_id=city.city_id,
                        city_name=city.name,
                        unrest=round(city.unrest, 1),
                    )
            if city.unrest >= 100.0:
                if best_trigger is None or city.unrest > best_trigger[0]:
                    best_trigger = (city.unrest, city)
        if best_trigger is not None:
            candidates.append({
                "parent_id": country.country_id,
                "city_id": best_trigger[1].city_id,
            })
    return candidates


def execute_secession(state: Any, parent_id: str, trigger_city_id: str) -> dict[str, Any]:
    """Split rebellious non-capital province(s) into a new independent realm."""
    from core.actions import ActionRejected
    from core.logistics import reconcile_stocks

    parent = state.countries.get(parent_id)
    if parent is None:
        raise ActionRejected("UNKNOWN_COUNTRY", f"母国不存在: {parent_id}")
    trigger_city = next((c for c in parent.cities if c.city_id == trigger_city_id), None)
    if trigger_city is None:
        raise ActionRejected("UNKNOWN_CITY", f"起义城市不存在: {trigger_city_id}")
    if state.is_capital(parent, trigger_city) or len(parent.cities) < 2:
        raise ActionRejected("CAPITAL_CANNOT_SECEDE", "都城或独城国家不能分裂")

    rebel_cities = [trigger_city]
    for city in parent.cities:
        if city is trigger_city or state.is_capital(parent, city):
            continue
        if float(getattr(city, "unrest", 0.0)) >= 60.0 and hex_distance(city.center, trigger_city.center) <= 8:
            rebel_cities.append(city)

    serial = int(getattr(state, "next_secession_number", 1))
    state.next_secession_number = serial + 1
    rebel_id = f"{parent_id}_R{serial}"
    rebel_name = _rebel_name(trigger_city, parent, state)
    rebel_color = _pick_rebel_color(state, serial)
    rebel_flag = None
    try:
        from core.flags import generate_flag
        rebel_flag = generate_flag(state.seed + state.day_index + serial, rebel_id, rebel_color, None)
    except Exception:
        rebel_flag = None

    rebel_tiles = {coord for city in rebel_cities for coord in city.tiles}
    rebel_city_ids = {city.city_id for city in rebel_cities}
    parent.cities = [city for city in parent.cities if city.city_id not in rebel_city_ids]
    parent.tiles = [coord for coord in parent.tiles if coord not in rebel_tiles]
    parent.outposts = [coord for coord in parent.outposts if coord not in rebel_tiles]

    rebel_buildings: dict[tuple[int, int], str] = {}
    for coord in list(parent.buildings):
        if coord in rebel_tiles:
            rebel_buildings[coord] = parent.buildings.pop(coord)

    rebel_roads: set[tuple[int, int]] = set()
    for coord in list(parent.roads):
        if coord in rebel_tiles:
            parent.roads.remove(coord)
            rebel_roads.add(coord)

    rebel_road_levels: dict[tuple[int, int], int] = {}
    for coord in list(getattr(parent, "road_levels", {})):
        if coord in rebel_tiles:
            rebel_road_levels[coord] = parent.road_levels.pop(coord)

    parent.projects = [
        proj for proj in parent.projects
        if tuple(proj["tile"]) not in rebel_tiles
    ]

    for city in rebel_cities:
        city.unrest = 0.0
        city.siege = None

    rebel_pop = max(500, sum(max(0, int(c.population)) for c in rebel_cities))
    rebel_food = sum(float(c.food_stock or 0.0) for c in rebel_cities)
    parent.food = max(0.0, parent.food - rebel_food)
    parent.population = max(0, sum(max(0, int(c.population)) for c in parent.cities))

    grant = min(parent.treasury * 0.22, 120.0)
    parent.treasury = max(0.0, parent.treasury - grant)
    rebel_treasury = max(60.0, grant)

    rebel = CountryState(
        country_id=rebel_id,
        name=rebel_name,
        population=rebel_pop,
        food=max(40.0, rebel_food),
        treasury=rebel_treasury,
        tiles=sorted(rebel_tiles),
        technology=deepcopy(parent.technology),
        tax_rate=parent.tax_rate,
        workers=deepcopy(parent.workers),
        research_field=parent.research_field,
        research_progress=deepcopy(parent.research_progress),
        research_initialized=parent.research_initialized,
        known_techs=list(parent.known_techs),
        tech_progress=deepcopy(parent.tech_progress),
        research_node=parent.research_node,
        roads=rebel_roads,
        road_levels=rebel_road_levels,
        policy="BALANCED",
        buildings=rebel_buildings,
        projects=[],
        contacts=sorted(cid for cid in state.countries if cid != rebel_id),
        outposts=[],
        stability=62.0,
        cities=rebel_cities,
        personality="aggressive",
        capital_coord=trigger_city.center,
        color=rebel_color,
        parent_country_id=parent_id,
        flag=rebel_flag,
    )

    # Spawn a modest independence garrison so the new realm can defend itself
    best_unit = "MILITIA"
    for candidate_unit in ("MUSKETEER", "HEAVY_INFANTRY", "ARCHER", "MILITIA"):
        spec = state.config["units"].get(candidate_unit)
        if not spec:
            continue
        req = spec.get("required_technology")
        req_node = spec.get("required_tech")
        if req and rebel.technology.get(req["field"], 0) < req["level"]:
            continue
        if req_node and req_node not in rebel.known_techs:
            continue
        best_unit = candidate_unit
        break
    rebel.new_army(tile=trigger_city.center, units={best_unit: 2})

    state.countries[rebel_id] = rebel
    state.country_names[rebel_id] = rebel_name
    state.weather.register_country(rebel_id, trigger_city.center)

    for other_id, other in state.countries.items():
        if other_id == rebel_id:
            continue
        if rebel_id not in other.contacts:
            other.contacts.append(rebel_id)
        rel = -85 if other_id == parent_id else 0
        state.relations[relation_key(rebel_id, other_id)] = rel

    if rebel_id not in parent.at_war_with:
        parent.at_war_with.append(rebel_id)
    if parent_id not in rebel.at_war_with:
        rebel.at_war_with.append(parent_id)

    record_memory(
        parent, "blood_feud", day=state.day_index, other=rebel_id, weight=1.5,
        summary=f"{rebel_name}举旗独立分裂",
    )
    record_memory(
        rebel, "war_aggressor", day=state.day_index, other=parent_id, weight=1.5,
        summary=f"脱离{parent.name}独立建国",
    )
    evolve_personality(parent, state.day_index)

    # Cascade protection for parent empire
    parent.stability = min(65.0, parent.stability + 10.0)
    for city in parent.cities:
        city.unrest = max(0.0, float(getattr(city, "unrest", 0.0)) - 20.0)

    reconcile_stocks(parent, state.config)
    reconcile_stocks(rebel, state.config)

    state.record(
        "country_seceded",
        parent_id=parent_id,
        parent_name=parent.name,
        rebel_id=rebel_id,
        rebel_name=rebel_name,
        cities=[c.city_id for c in rebel_cities],
        city_names=[c.name for c in rebel_cities],
        tiles_count=len(rebel_tiles),
        population=rebel_pop,
        capital={"col": trigger_city.center[0], "row": trigger_city.center[1]},
    )
    return {
        "parent_id": parent_id,
        "rebel_id": rebel_id,
        "rebel_name": rebel_name,
        "cities": [c.city_id for c in rebel_cities],
        "population": rebel_pop,
    }
