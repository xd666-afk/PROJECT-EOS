"""Dynamic empire administrative capacity, natural city border growth, and strategic AI frontier expansion."""
from __future__ import annotations

from typing import Any

from core.terrain import is_water, river_bank
from worldgen import hex_distance

EMPIRE_CAPACITY_TECH_BONUSES: dict[str, int] = {
    "laws": 1,
    "bureaucracy": 2,
    "civil_service": 2,
    "centralization": 3,
    "modern_engineering": 3,
}

HARSH_BIOMES = {"desert", "alpine", "tundra"}
FERTILE_BIOMES = {"grassland", "forest", "wetland", "savanna"}
MIN_CITY_DISTANCE_HARD = 3
IDEAL_CITY_DISTANCE = 5
MAX_FORCE_OVER_CAP = 3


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


def nearest_city_distance(state, coord: tuple[int, int]) -> tuple[int | None, str | None]:
    """Return hex distance and name of the closest existing city center anywhere on the map."""
    best_dist: int | None = None
    best_name: str | None = None
    for country in state.countries.values():
        for city in country.cities:
            d = hex_distance(coord, city.center)
            if best_dist is None or d < best_dist:
                best_dist = d
                best_name = city.name
    return best_dist, best_name


def evaluate_settle_site(
    state,
    country,
    coord: tuple[int, int],
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Evaluate natural & man-made founding constraints and hard-founding penalties (pure)."""
    expansion = state.config["expansion"]
    base_cost = float(expansion["treasury_cost"])
    min_pop = int(expansion["minimum_population"])
    cap = empire_capacity(country, state.config)
    max_outposts = int(cap["max_outposts"])
    current_outposts = len(country.outposts)
    tile = state.world.tile(coord)
    owned = _owned_map(state)

    hard_reason_code: str | None = None
    hard_reason: str | None = None

    if not tile.get("land"):
        if tile.get("lake"):
            hard_reason_code = "LAKE_TILE"
            hard_reason = "不能在内湖水面建立前哨；请选择相邻的干燥陆地"
        else:
            hard_reason_code = "INVALID_TERRAIN"
            hard_reason = "不能在海域建立前哨"
    elif coord in owned:
        hard_reason_code = "TILE_ALREADY_OWNED"
        hard_reason = f"地块已属于 {owned[coord]}"
    elif tile.get("lake") or tile.get("biome") == "lake":
        hard_reason_code = "LAKE_TILE"
        hard_reason = "不能在湖泊水面上建城；请选择岸上陆地"
    elif tile.get("river"):
        hard_reason_code = "RIVER_TILE"
        hard_reason = "不能在河道水面上建城；请选择相邻的干燥陆地"
    elif not any(hex_distance(coord, own) == 1 for own in country.tiles):
        hard_reason_code = "NOT_ADJACENT"
        hard_reason = "前哨必须与本国现有领土相邻"

    min_dist, nearest_name = nearest_city_distance(state, coord)
    if hard_reason_code is None and min_dist is not None and min_dist < MIN_CITY_DISTANCE_HARD:
        hard_reason_code = "TOO_CLOSE_TO_CITY"
        hard_reason = f"距离 {nearest_name or '已有城市'} 仅 {min_dist} 格（建城绝对最小城距为 {MIN_CITY_DISTANCE_HARD} 格）"

    if hard_reason_code is None and country.population < min_pop:
        hard_reason_code = "POPULATION_REQUIRED"
        hard_reason = f"人口不足以支持开拓（需 ≥ {min_pop:,}）"

    if hard_reason_code is None and current_outposts >= max_outposts + MAX_FORCE_OVER_CAP:
        hard_reason_code = "OUTPOST_HARD_LIMIT"
        hard_reason = f"已达强建极限（超过行政承载上限 {MAX_FORCE_OVER_CAP} 座），无法继续硬建"

    # Natural factors
    biome = str(tile.get("biome", "unknown"))
    elev = float(tile.get("elevation_m", 0.0))
    has_river = river_bank(state.world, coord)
    has_water_neighbor = has_river or any(
        is_water(state.world.tiles.get(nb)) for nb in state.world.neighbors(*coord)
    )
    harsh_biome = biome in HARSH_BIOMES and not (biome == "desert" and has_river)

    natural_factors: list[dict[str, str]] = []
    manmade_factors: list[dict[str, str]] = []
    force_reasons: list[str] = []

    cost_mult = 1.0
    food_cost = 0.0
    stability_penalty = 0.0
    initial_livability = 60.0
    initial_unrest = 0.0
    score = 55.0

    # 1. Natural: water access
    if has_river:
        natural_factors.append({"label": "临河淡水", "status": "good", "detail": "水源充沛：造价 -10%，初始宜居 +5"})
        cost_mult -= 0.10
        initial_livability += 5.0
        score += 22.0
    elif has_water_neighbor:
        natural_factors.append({"label": "临海/临湖", "status": "good", "detail": "水运便利：造价 -5%，初始宜居 +3"})
        cost_mult -= 0.05
        initial_livability += 3.0
        score += 14.0
    elif biome in FERTILE_BIOMES:
        natural_factors.append({"label": "内陆降水", "status": "ok", "detail": "温和内陆，无额外水源惩罚"})
        score += 6.0
    else:
        natural_factors.append({"label": "缺水荒地", "status": "warn", "detail": "远离水源：造价 +25%，初始宜居 -8"})
        cost_mult += 0.25
        initial_livability -= 8.0
        score -= 16.0

    # 2. Natural: biome & harshness
    if harsh_biome:
        natural_factors.append({
            "label": "恶劣地貌（需强建）",
            "status": "bad",
            "detail": f"{biome} 地带生存艰难：造价 +55%、耗粮 18、稳定 -4、初始动荡 +12",
        })
        cost_mult += 0.55
        food_cost += 18.0
        stability_penalty += 4.0
        initial_livability -= 12.0
        initial_unrest += 12.0
        score -= 28.0
        force_reasons.append("自然地貌恶劣（荒漠/高寒/冻原）")
    elif biome == "grassland":
        natural_factors.append({"label": "肥沃平原", "status": "good", "detail": "极佳筑城地基"})
        score += 12.0
    elif biome in {"savanna", "forest", "wetland"}:
        natural_factors.append({"label": "宜居地貌", "status": "ok", "detail": "常规筑城条件"})
        score += 6.0

    # 3. Natural: high elevation
    if elev >= 1100.0:
        natural_factors.append({"label": "高海拔崎岖", "status": "warn", "detail": f"海拔 {int(elev)}m 施工艰难：造价 +20%"})
        cost_mult += 0.20
        score -= 10.0

    # 4. Man-made: spacing from nearest city
    if min_dist is None or min_dist >= IDEAL_CITY_DISTANCE:
        manmade_factors.append({"label": "宽敞城距", "status": "good", "detail": f"距最近城市 {min_dist or '—'} 格（≥{IDEAL_CITY_DISTANCE} 格理想间距）"})
        score += 18.0
    elif min_dist == 4:
        manmade_factors.append({"label": "城距偏紧", "status": "warn", "detail": f"距 {nearest_name} 仅 4 格：造价 +15%、宜居 -3、动荡 +4"})
        cost_mult += 0.15
        initial_livability -= 3.0
        initial_unrest += 4.0
        score -= 8.0
    elif min_dist == 3:
        manmade_factors.append({"label": "城域拥挤", "status": "warn", "detail": f"距 {nearest_name} 仅 3 格：造价 +30%、宜居 -6、动荡 +8"})
        cost_mult += 0.30
        initial_livability -= 6.0
        initial_unrest += 8.0
        score -= 18.0
    else:
        manmade_factors.append({"label": "城距过近（禁建）", "status": "bad", "detail": f"距 {nearest_name} 仅 {min_dist} 格（至少需 3 格）"})
        score -= 40.0

    # 5. Man-made: road / supply proximity
    road_coords = set(getattr(country, "roads", ())) | {
        c for c, b in country.buildings.items() if b == "ROAD"
    } | {city.center for city in country.cities}
    nearest_supply = min((hex_distance(coord, p) for p in road_coords), default=99)
    if nearest_supply <= 2:
        manmade_factors.append({"label": "补给通畅", "status": "good", "detail": f"距路网/城心 {nearest_supply} 格"})
        score += 8.0
    elif nearest_supply >= 4:
        manmade_factors.append({"label": "孤悬无路", "status": "warn", "detail": f"距最近道路/城心 {nearest_supply} 格：造价 +15%、初始动荡 +5"})
        cost_mult += 0.15
        initial_unrest += 5.0
        score -= 10.0

    # 6. Man-made: empire administrative capacity
    over_cap = current_outposts >= max_outposts
    if over_cap:
        manmade_factors.append({
            "label": f"超行政承载 ({current_outposts}/{max_outposts} · 需强建)",
            "status": "bad",
            "detail": "硬破上限建城：造价 +80%、全国稳定 -8、新城初始动荡 +25，且触发帝国过扩拖累",
        })
        cost_mult += 0.80
        stability_penalty += 8.0
        initial_unrest += 25.0
        score -= 22.0
        force_reasons.append(f"超出当前帝国承载上限（{current_outposts}/{max_outposts}）")
    else:
        manmade_factors.append({
            "label": f"行政承载 ({current_outposts}/{max_outposts})",
            "status": "good",
            "detail": "在当前帝国承载上限内",
        })

    # 7. Man-made: wartime or severe political instability
    at_war = bool(getattr(country, "at_war_with", ()))
    low_stab = float(getattr(country, "stability", 60.0)) < 40.0
    if at_war or low_stab:
        why_pol = "战时开拓" if at_war else "国内动荡(稳定<40)"
        manmade_factors.append({
            "label": f"{why_pol}（需强建）",
            "status": "bad",
            "detail": "强行抽调民夫建城：造价 +30%、全国稳定 -5、初始动荡 +15",
        })
        cost_mult += 0.30
        stability_penalty += 5.0
        initial_unrest += 15.0
        score -= 15.0
        force_reasons.append(why_pol)

    total_cost = round(max(base_cost * 0.85, base_cost * cost_mult), 1)
    food_cost = round(food_cost, 1)
    stability_penalty = round(stability_penalty, 1)
    initial_livability = round(max(25.0, min(75.0, initial_livability)), 1)
    initial_unrest = round(max(0.0, min(60.0, initial_unrest)), 1)
    score = round(max(0.0, min(100.0, score)), 1)

    if score >= 82:
        grade, grade_label = "S", "黄金宝地"
    elif score >= 66:
        grade, grade_label = "A", "优良选址"
    elif score >= 48:
        grade, grade_label = "B", "常规可行"
    elif score >= 30:
        grade, grade_label = "C", "勉强可建"
    else:
        grade, grade_label = "D", "恶劣险地"

    requires_force = bool(force_reasons)
    money_ok = country.treasury + 1e-9 >= total_cost
    food_ok = country.food + 1e-9 >= food_cost
    can_normal = hard_reason_code is None and not requires_force and money_ok and food_ok
    can_force = hard_reason_code is None and requires_force and money_ok and food_ok

    # Determine rejection reason if evaluated for actual execution
    exec_reason_code = hard_reason_code
    exec_reason = hard_reason
    if exec_reason_code is None and requires_force and not force:
        if over_cap:
            exec_reason_code = "OUTPOST_LIMIT"
            exec_reason = f"已达到当前帝国行政承载上限（{max_outposts} 座新城）；如需突破请使用「硬吃惩罚强建」"
        else:
            exec_reason_code = "FORCE_REQUIRED"
            exec_reason = f"选址存在重度限制（{'、'.join(force_reasons)}），需确认「硬吃惩罚强建」"
    if exec_reason_code is None and not money_ok:
        exec_reason_code = "INSUFFICIENT_TREASURY"
        exec_reason = f"建城需要 {total_cost:.1f} 财政单位（当前仅余 {country.treasury:.1f}）"
    if exec_reason_code is None and not food_ok:
        exec_reason_code = "INSUFFICIENT_FOOD"
        exec_reason = f"恶劣选址开拓需额外消耗 {food_cost:.1f} 粮食（当前仅余 {country.food:.1f}）"

    return {
        "tile": {"col": coord[0], "row": coord[1]},
        "biome": biome,
        "elevation_m": round(elev, 1),
        "hard_blocked": hard_reason_code is not None,
        "hard_reason_code": hard_reason_code,
        "hard_reason": hard_reason,
        "exec_allowed": exec_reason_code is None,
        "exec_reason_code": exec_reason_code,
        "exec_reason": exec_reason,
        "requires_force": requires_force,
        "force_reasons": force_reasons,
        "can_settle_normal": can_normal,
        "can_settle_force": can_force,
        "min_city_distance": min_dist,
        "nearest_city_name": nearest_name,
        "base_cost": base_cost,
        "total_cost": total_cost,
        "food_cost": food_cost,
        "stability_penalty": stability_penalty,
        "initial_livability": initial_livability,
        "initial_unrest": initial_unrest,
        "score": score,
        "grade": grade,
        "grade_label": grade_label,
        "natural_factors": natural_factors,
        "manmade_factors": manmade_factors,
        "outposts": current_outposts,
        "max_outposts": max_outposts,
        "over_cap": over_cap,
        "money_ok": money_ok,
        "food_ok": food_ok,
    }


def choose_frontier(state, country) -> tuple[int, int] | None:
    """Pick a strategic adjacent unowned land tile respecting natural & spacing constraints."""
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
            site = evaluate_settle_site(state, country, coord, force=False)
            # AI never breaks hard rules or voluntarily eats force-founding harsh/over-cap penalties
            if site["hard_blocked"] or site["requires_force"]:
                continue
            min_dist = site["min_city_distance"]
            own_neighbors = sum(
                1 for nb in state.world.neighbors(*coord)
                if owned.get(nb) == country.country_id
            )
            foreign_neighbor = any(
                neighbor in owned and owned[neighbor] != country.country_id
                for neighbor in state.world.neighbors(*coord)
            )
            mineral_bonus = 2.0 if (aggressive and float(tile.get("elevation_m", 0)) >= 600.0) else 0.0
            if aggressive:
                border_score = 3.0 if foreign_neighbor else 1.0
            elif conservative:
                border_score = 0.0 if foreign_neighbor else 8.0
            else:
                border_score = 0.0 if foreign_neighbor else 4.0
            # Strongly reward >=5 hex spacing so AI cities spread naturally instead of clustering
            spacing_score = 26.0 if (min_dist is None or min_dist >= IDEAL_CITY_DISTANCE) else (
                8.0 if min_dist == 4 else -14.0
            )
            cohesion_bonus = max(0, own_neighbors - 1) * 2.5
            score = (
                site["score"] * 0.45
                + spacing_score
                + border_score
                + cohesion_bonus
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
    if getattr(country, "at_war_with", ()) or float(getattr(country, "stability", 60.0)) < 48.0:
        return False
    last_founded = max((city.founded_day for city in country.cities), default=0)
    # Escalating cooldown after first outpost prevents map-wide city spam
    effective_interval = interval_days + max(0, len(country.cities) - 1) * 60
    return state.day_index - last_founded >= effective_interval
