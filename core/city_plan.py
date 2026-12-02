"""Super-simplified SimCity-style 9x9 internal city planning engine."""
from __future__ import annotations

from collections import Counter, deque
import hashlib
from typing import Any

from core.ai_rng import seeded_rng, weighted_top_pick
from core.terrain import is_water, river_bank

PLAN_SIZE = 9
PLAN_CENTER = (4, 4)

PLAN_TOOLS: dict[str, dict[str, Any]] = {
    "empty": {
        "label": "铲平空地",
        "short": "铲平",
        "category": "basic",
        "cost": 0.2,
        "upkeep": 0.0,
        "color": "#3d535c",
        "desc": "拆除当前地块上的分区或设施，恢复为可建设空地。",
    },
    "road": {
        "label": "城市街道",
        "short": "街道",
        "category": "basic",
        "cost": 0.5,
        "upkeep": 0.01,
        "color": "#9ca8ad",
        "desc": "连通市政厅与各街区；紧邻连通街道的地块才能满效率运作。",
    },
    "residential": {
        "label": "住宅区",
        "short": "住宅",
        "category": "zone",
        "cost": 1.0,
        "upkeep": 0.0,
        "color": "#6bbd76",
        "desc": "提供城市住房与人口承载力；靠近公园/水景宜居，靠近工业会受污染。",
    },
    "commerce": {
        "label": "商业区",
        "short": "商业",
        "category": "zone",
        "cost": 1.2,
        "upkeep": 0.0,
        "color": "#58a6d8",
        "desc": "提升本地税收与商业岗位；紧邻住宅与主干道收益更高。",
    },
    "industry": {
        "label": "工业坊",
        "short": "工业",
        "category": "zone",
        "cost": 1.4,
        "upkeep": 0.0,
        "color": "#d9924c",
        "desc": "大幅提高工矿产出与就业，但会向周围 2 格散发污染，建议远离住宅。",
    },
    "farm": {
        "label": "城郊农园",
        "short": "农园",
        "category": "zone",
        "cost": 0.8,
        "upkeep": 0.0,
        "color": "#a8c75e",
        "desc": "提高本地粮食供给，无污染；靠近河岸/水景可获得额外丰收加成。",
    },
    "scholar": {
        "label": "学园区",
        "short": "学园",
        "category": "zone",
        "cost": 1.6,
        "upkeep": 0.02,
        "color": "#9b82de",
        "desc": "提供额外科研产出；紧邻住宅区或公园可提升学术效率。",
    },
    "park": {
        "label": "公园广场",
        "short": "公园",
        "category": "civic",
        "cost": 1.5,
        "upkeep": 0.05,
        "radius": 2,
        "color": "#45a988",
        "desc": "覆盖周围 2 格：吸收工业污染、提升住宅地价与全城宜居度。",
    },
    "clinic": {
        "label": "医馆水井",
        "short": "医馆",
        "category": "civic",
        "cost": 2.4,
        "upkeep": 0.12,
        "radius": 3,
        "color": "#5ad1b6",
        "desc": "覆盖周围 3 格：大幅提高城市卫生水平，降低拥挤与污染病害。",
    },
    "watch": {
        "label": "治安哨所",
        "short": "哨所",
        "category": "civic",
        "cost": 2.4,
        "upkeep": 0.12,
        "radius": 3,
        "color": "#6495ed",
        "desc": "覆盖周围 3 格：显著提高治安覆盖，稳定税收与社会秩序。",
    },
    "granary_hub": {
        "label": "市集粮栈",
        "short": "粮栈",
        "category": "civic",
        "cost": 2.2,
        "upkeep": 0.08,
        "radius": 3,
        "color": "#e3b85b",
        "desc": "覆盖周围 3 格：强化邻近农园与商业效率，并提高粮食储备安全感。",
    },
}

SPECIAL_KINDS: dict[str, dict[str, Any]] = {
    "hall": {
        "label": "市政厅",
        "short": "市政厅",
        "category": "special",
        "cost": 0.0,
        "upkeep": 0.0,
        "radius": 2,
        "color": "#f0cf7b",
        "desc": "城市行政核心与道路网络起点，自带基础治安与卫生覆盖，不可拆除。",
    },
    "ruin": {
        "label": "战火废墟",
        "short": "废墟",
        "category": "special",
        "cost": 0.0,
        "upkeep": 0.0,
        "color": "#6b544d",
        "desc": "大地图围城或战火损毁留下的残垣，降低周边地价并增加疫病风险；可用任意建设画笔直接覆盖重建或铲平。",
    },
}

EDITABLE_KINDS = set(PLAN_TOOLS.keys())
ALL_PLAN_KINDS = EDITABLE_KINDS | set(SPECIAL_KINDS.keys())
ZONE_KINDS = {"residential", "commerce", "industry", "farm", "scholar"}
CIVIC_KINDS = {"park", "clinic", "watch", "granary_hub"}


def _seed_int(text: str) -> int:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


def _in_bounds(x: int, y: int) -> bool:
    return 0 <= x < PLAN_SIZE and 0 <= y < PLAN_SIZE


def _ortho(x: int, y: int) -> list[tuple[int, int]]:
    out = []
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = x + dx, y + dy
        if _in_bounds(nx, ny):
            out.append((nx, ny))
    return out


def _terrain_grid(city, world=None) -> list[list[str]]:
    """Build deterministic 9x9 base terrain ('land' or 'water')."""
    terrain = [["land" for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    has_water = False
    biome = "temperate"
    if world is not None:
        center_tile = world.tiles.get(tuple(city.center))
        if center_tile:
            biome = str(center_tile.get("biome", "temperate"))
            if center_tile.get("river") or river_bank(world, tuple(city.center)):
                has_water = True
            else:
                for nb in world.neighbors(*city.center):
                    if is_water(world.tiles.get(nb)):
                        has_water = True
                        break
    if has_water:
        side = _seed_int(f"{city.city_id}:water_side") % 4
        # Place a clean scenic waterfront strip along one outer edge (never touching center)
        if side == 0:
            for x in range(PLAN_SIZE):
                terrain[0][x] = "water"
        elif side == 1:
            for x in range(PLAN_SIZE):
                terrain[PLAN_SIZE - 1][x] = "water"
        elif side == 2:
            for y in range(PLAN_SIZE):
                terrain[y][0] = "water"
        else:
            for y in range(PLAN_SIZE):
                terrain[y][PLAN_SIZE - 1] = "water"
    return terrain


def default_city_plan(city, world=None) -> dict[str, Any]:
    """Generate a deterministic, lively starter 9x9 SimCity grid (pure, non-mutating)."""
    terrain = _terrain_grid(city, world)
    cells = [["empty" for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    cx, cy = PLAN_CENTER
    cells[cy][cx] = "hall"

    # Starter cross streets radiating from City Hall
    for d in (-2, -1, 1, 2):
        if terrain[cy][cx + d] == "land":
            cells[cy][cx + d] = "road"
        if terrain[cy + d][cx] == "land":
            cells[cy + d][cx] = "road"

    focus = getattr(city, "focus", "balanced")
    pop_k = float(getattr(city, "population", 10000)) / 1000.0
    seed = _seed_int(f"{city.city_id}:starter")

    # Core blocks around the crossroad, arranged so residential stays away from industry
    placements: list[tuple[int, int, str]] = [
        (3, 3, "residential"),
        (5, 3, "commerce"),
        (3, 5, "park"),
        (5, 5, "residential"),
        (2, 3, "farm"),
        (6, 5, "industry"),
    ]
    if pop_k >= 16:
        placements.extend([
            (2, 5, "residential"),
            (6, 3, "commerce"),
        ])
    if pop_k >= 26:
        placements.extend([
            (3, 2, "residential"),
            (5, 2, "scholar"),
        ])
    if focus == "growth":
        placements.append((3, 6, "farm"))
    elif focus == "industry":
        placements.append((5, 6, "industry"))
    elif focus == "commerce":
        placements.append((3, 6, "commerce"))
    elif seed % 2 == 0:
        placements.append((3, 6, "farm"))
    else:
        placements.append((5, 6, "scholar"))

    for x, y, kind in placements:
        if _in_bounds(x, y) and terrain[y][x] == "land" and cells[y][x] == "empty":
            cells[y][x] = kind

    return {
        "size": PLAN_SIZE,
        "terrain": terrain,
        "cells": cells,
    }


def get_city_plan(city, world=None) -> dict[str, Any]:
    """Return city's 9x9 plan dict WITHOUT mutating city (safe for summary/preview)."""
    plan = getattr(city, "plan", None)
    if (
        isinstance(plan, dict)
        and plan.get("size") == PLAN_SIZE
        and isinstance(plan.get("cells"), list)
        and len(plan["cells"]) == PLAN_SIZE
        and isinstance(plan.get("terrain"), list)
        and len(plan["terrain"]) == PLAN_SIZE
    ):
        return plan
    return default_city_plan(city, world)


def ensure_city_plan(city, world=None) -> dict[str, Any]:
    """Ensure city.plan is materialized and mutable (call only inside actions / sim ticks)."""
    plan = getattr(city, "plan", None)
    if (
        not isinstance(plan, dict)
        or plan.get("size") != PLAN_SIZE
        or not isinstance(plan.get("cells"), list)
        or len(plan["cells"]) != PLAN_SIZE
    ):
        plan = default_city_plan(city, world)
        city.plan = plan
    return plan


def road_connected_set(cells: list[list[str]]) -> set[tuple[int, int]]:
    """Return all road/hall coordinates reachable from City Hall (4,4)."""
    cx, cy = PLAN_CENTER
    visited: set[tuple[int, int]] = {(cx, cy)}
    queue: deque[tuple[int, int]] = deque([(cx, cy)])
    while queue:
        x, y = queue.popleft()
        for nx, ny in _ortho(x, y):
            if (nx, ny) not in visited and cells[ny][nx] in {"road", "hall"}:
                visited.add((nx, ny))
                queue.append((nx, ny))
    return visited


def evaluate_city_plan(city, world=None) -> dict[str, Any]:
    """Compute road connectivity, overlays (pollution/security/health/land_value), RCI demand, and macro effects."""
    plan = get_city_plan(city, world)
    terrain: list[list[str]] = plan["terrain"]
    cells: list[list[str]] = plan["cells"]
    connected_roads = road_connected_set(cells)

    counts: Counter[str] = Counter()
    connected_counts: Counter[str] = Counter()
    disconnected_tiles: list[list[int]] = []

    pollution_map = [[0.0 for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    security_map = [[0.0 for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    health_map = [[0.0 for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    park_map = [[0.0 for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    granary_map = [[0.0 for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    connected_map = [[False for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]

    def is_cell_connected(x: int, y: int, kind: str) -> bool:
        if kind in {"hall", "road"}:
            return (x, y) in connected_roads
        if kind == "empty":
            return any((nx, ny) in connected_roads for nx, ny in _ortho(x, y))
        return any((nx, ny) in connected_roads for nx, ny in _ortho(x, y))

    # Pass 1: connectivity & emitters
    for y in range(PLAN_SIZE):
        for x in range(PLAN_SIZE):
            kind = cells[y][x]
            conn = is_cell_connected(x, y, kind)
            connected_map[y][x] = conn
            if kind != "empty":
                counts[kind] += 1
                if conn:
                    connected_counts[kind] += 1
                elif kind not in {"hall", "ruin"}:
                    disconnected_tiles.append([x, y])

            eff = 1.0 if conn else 0.35
            if kind == "hall":
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        nx, ny = x + dx, y + dy
                        dist = abs(dx) + abs(dy)
                        if _in_bounds(nx, ny) and dist <= 3:
                            falloff = max(0.35, 1.0 - dist * 0.2)
                            security_map[ny][nx] += 38.0 * falloff
                            health_map[ny][nx] += 36.0 * falloff
            elif kind == "industry":
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        nx, ny = x + dx, y + dy
                        dist = max(abs(dx), abs(dy))
                        if _in_bounds(nx, ny) and dist <= 2:
                            amt = (42.0 if dist == 0 else (28.0 if dist == 1 else 14.0)) * eff
                            pollution_map[ny][nx] += amt
            elif kind == "park":
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        nx, ny = x + dx, y + dy
                        dist = max(abs(dx), abs(dy))
                        if _in_bounds(nx, ny) and dist <= 2:
                            falloff = 1.0 if dist <= 1 else 0.55
                            park_map[ny][nx] += 26.0 * falloff * eff
                            health_map[ny][nx] += 14.0 * falloff * eff
                            pollution_map[ny][nx] -= 14.0 * falloff * eff
            elif kind == "clinic":
                for dy in range(-3, 4):
                    for dx in range(-3, 4):
                        nx, ny = x + dx, y + dy
                        dist = max(abs(dx), abs(dy))
                        if _in_bounds(nx, ny) and dist <= 3:
                            falloff = 1.0 if dist <= 1 else (0.75 if dist == 2 else 0.45)
                            health_map[ny][nx] += 48.0 * falloff * eff
            elif kind == "watch":
                for dy in range(-3, 4):
                    for dx in range(-3, 4):
                        nx, ny = x + dx, y + dy
                        dist = max(abs(dx), abs(dy))
                        if _in_bounds(nx, ny) and dist <= 3:
                            falloff = 1.0 if dist <= 1 else (0.75 if dist == 2 else 0.45)
                            security_map[ny][nx] += 48.0 * falloff * eff
            elif kind == "granary_hub":
                for dy in range(-3, 4):
                    for dx in range(-3, 4):
                        nx, ny = x + dx, y + dy
                        dist = max(abs(dx), abs(dy))
                        if _in_bounds(nx, ny) and dist <= 3:
                            falloff = 1.0 if dist <= 1 else (0.75 if dist == 2 else 0.45)
                            granary_map[ny][nx] += 24.0 * falloff * eff
            elif kind == "ruin":
                for dy in range(-1, 2):
                    for dx in range(-1, 2):
                        nx, ny = x + dx, y + dy
                        if _in_bounds(nx, ny):
                            pollution_map[ny][nx] += 8.0 if (dx == 0 and dy == 0) else 4.0

    # Water cleanses slight pollution & adds scenic value
    water_adj = [[False for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    for y in range(PLAN_SIZE):
        for x in range(PLAN_SIZE):
            if terrain[y][x] == "water":
                pollution_map[y][x] = max(0.0, pollution_map[y][x] - 18.0)
                continue
            if any(terrain[ny][nx] == "water" for nx, ny in _ortho(x, y)):
                water_adj[y][x] = True
                pollution_map[y][x] -= 6.0

    # Clamp maps and compute land value + building growth levels (1..3)
    land_value_map = [[0.0 for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    level_map = [[0 for _ in range(PLAN_SIZE)] for _ in range(PLAN_SIZE)]
    pop_k = float(getattr(city, "population", 10000)) / 1000.0

    res_housing_bonus = 0.0
    food_bonus = 0.0
    mining_bonus = 0.0
    tax_bonus = 0.0
    research_bonus = 0.0
    upkeep_total = 0.0

    res_pollutions: list[float] = []
    res_security: list[float] = []
    res_health: list[float] = []
    res_land_values: list[float] = []
    zone_total = 0
    zone_connected = 0

    for y in range(PLAN_SIZE):
        for x in range(PLAN_SIZE):
            pollution_map[y][x] = round(max(0.0, min(100.0, pollution_map[y][x])), 1)
            security_map[y][x] = round(max(0.0, min(100.0, security_map[y][x])), 1)
            health_map[y][x] = round(max(0.0, min(100.0, health_map[y][x])), 1)
            lv = (
                42.0
                + park_map[y][x] * 0.75
                + security_map[y][x] * 0.22
                + health_map[y][x] * 0.22
                + (14.0 if water_adj[y][x] else 0.0)
                + (6.0 if connected_map[y][x] else -10.0)
                - pollution_map[y][x] * 0.85
            )
            lv = round(max(5.0, min(100.0, lv)), 1)
            land_value_map[y][x] = lv

            kind = cells[y][x]
            if kind in PLAN_TOOLS:
                upkeep_total += float(PLAN_TOOLS[kind].get("upkeep", 0.0))

            if kind in ZONE_KINDS:
                zone_total += 1
                conn = connected_map[y][x]
                if conn:
                    zone_connected += 1
                eff = 1.0 if conn else 0.35

                # Visual & productivity tier (1..3)
                if not conn:
                    lvl = 1
                elif kind == "industry":
                    lvl = 3 if (pop_k >= 26 and eff >= 1.0) else (2 if pop_k >= 14 else 1)
                elif kind == "farm":
                    lvl = 2 if (water_adj[y][x] or granary_map[y][x] >= 10) else 1
                else:
                    if lv >= 72 and pop_k >= 24:
                        lvl = 3
                    elif lv >= 52 and pop_k >= 12:
                        lvl = 2
                    else:
                        lvl = 1
                level_map[y][x] = lvl
                tier_mult = 1.0 + (lvl - 1) * 0.22

                nbs = [cells[ny][nx] for nx, ny in _ortho(x, y)]
                if kind == "residential":
                    res_pollutions.append(pollution_map[y][x])
                    res_security.append(security_map[y][x])
                    res_health.append(health_map[y][x])
                    res_land_values.append(lv)
                    # Each connected residential block adds real housing capacity
                    res_housing_bonus += 1.6 * eff * tier_mult
                elif kind == "commerce":
                    near_res = sum(1 for k in nbs if k == "residential")
                    near_hub = 1.0 + (0.15 if granary_map[y][x] >= 10 else 0.0) + near_res * 0.12
                    tax_bonus += 0.032 * eff * tier_mult * near_hub
                elif kind == "industry":
                    near_ind = sum(1 for k in nbs if k == "industry")
                    cluster = 1.0 + near_ind * 0.12
                    mining_bonus += 0.042 * eff * tier_mult * cluster
                elif kind == "farm":
                    fertile = 1.0 + (0.20 if water_adj[y][x] else 0.0) + (0.15 if granary_map[y][x] >= 10 else 0.0)
                    clean = max(0.65, 1.0 - pollution_map[y][x] * 0.004)
                    food_bonus += 0.038 * eff * tier_mult * fertile * clean
                elif kind == "scholar":
                    near_support = sum(1 for k in nbs if k in {"residential", "park", "hall"})
                    research_bonus += 0.042 * eff * tier_mult * (1.0 + near_support * 0.10)
            elif kind in CIVIC_KINDS or kind == "hall":
                level_map[y][x] = 1

    # Averages across residential districts (or whole city if no residential yet)
    avg_res_poll = sum(res_pollutions) / len(res_pollutions) if res_pollutions else 0.0
    avg_res_sec = sum(res_security) / len(res_security) if res_security else 28.0
    avg_res_hlt = sum(res_health) / len(res_health) if res_health else 28.0
    avg_res_lv = sum(res_land_values) / len(res_land_values) if res_land_values else 45.0
    connectivity_ratio = zone_connected / zone_total if zone_total > 0 else 1.0

    ruin_count = counts.get("ruin", 0)
    # Baseline-centered service & livability deltas so starter layout is near-neutral (~0)
    # and smart SimCity planning yields strong visible rewards!
    security_delta = (
        (avg_res_sec - 28.0) * 0.28
        + connected_counts.get("watch", 0) * 4.0
        - ruin_count * 1.5
        - max(0.0, (1.0 - connectivity_ratio) * 10.0)
    )
    health_delta = (
        (avg_res_hlt - 28.0) * 0.28
        + connected_counts.get("clinic", 0) * 4.5
        + connected_counts.get("park", 0) * 1.5
        - ruin_count * 2.0
        - avg_res_poll * 0.42
    )
    livability_delta = (
        (avg_res_lv - 48.0) * 0.34
        + connected_counts.get("park", 0) * 2.2
        - ruin_count * 2.5
        - avg_res_poll * 0.28
        - (1.0 - connectivity_ratio) * 12.0
    )

    # Cap bonuses gently so 9x9 planning is rewarding without breaking macro balance
    effects = {
        "housing_bonus": round(min(48.0, res_housing_bonus), 2),
        "food_bonus": round(min(0.45, food_bonus), 4),
        "mining_bonus": round(min(0.55, mining_bonus), 4),
        "tax_bonus": round(min(0.45, tax_bonus), 4),
        "research_bonus": round(min(0.45, research_bonus), 4),
        "security_delta": round(max(-18.0, min(26.0, security_delta)), 2),
        "health_delta": round(max(-22.0, min(26.0, health_delta)), 2),
        "livability_delta": round(max(-20.0, min(24.0, livability_delta)), 2),
        "upkeep": round(upkeep_total, 4),
        "food_storage_bonus": round(connected_counts.get("granary_hub", 0) * 18.0, 2),
    }

    # Classic SimCity RCI (+ Farm) demand bars in [-100, +100]
    res_n = connected_counts.get("residential", 0)
    com_n = connected_counts.get("commerce", 0)
    ind_n = connected_counts.get("industry", 0)
    frm_n = connected_counts.get("farm", 0)
    jobs_score = com_n * 1.15 + ind_n * 1.45 + frm_n * 0.75 + connected_counts.get("scholar", 0) * 0.65

    # R demand rises when jobs > residential or population is growing against residential blocks
    r_raw = (jobs_score - res_n * 1.25) * 24.0 + max(0.0, pop_k - (res_n * 3.5 + 8.0)) * 5.0 + (avg_res_lv - 45.0) * 0.7
    # C demand rises when residential population outstrips commerce shops
    c_raw = (res_n * 0.65 - com_n) * 34.0 + max(0.0, pop_k / 10.0 - com_n) * 10.0
    # I demand rises when workforce needs production jobs or commerce needs goods
    i_raw = ((res_n * 0.55 + com_n * 0.45) - ind_n) * 32.0
    # F demand rises sharply if city has food deficit, or moderate if few farms
    food_need = float(getattr(city, "food_need", 0.0))
    food_out = float(getattr(city, "food_output", 0.0))
    if food_need > 1e-9:
        ratio = food_out / food_need
        f_raw = (1.08 - ratio) * 135.0 + (max(1.0, res_n * 0.45) - frm_n) * 12.0
    else:
        f_raw = (max(1.5, res_n * 0.5) - frm_n) * 26.0

    demand = {
        "residential": int(round(max(-100.0, min(100.0, r_raw)))),
        "commerce": int(round(max(-100.0, min(100.0, c_raw)))),
        "industry": int(round(max(-100.0, min(100.0, i_raw)))),
        "farm": int(round(max(-100.0, min(100.0, f_raw)))),
    }

    return {
        "size": PLAN_SIZE,
        "center": list(PLAN_CENTER),
        "terrain": terrain,
        "cells": cells,
        "levels": level_map,
        "connected": connected_map,
        "overlays": {
            "pollution": pollution_map,
            "security": security_map,
            "health": health_map,
            "land_value": land_value_map,
        },
        "counts": dict(counts),
        "connected_counts": dict(connected_counts),
        "disconnected_count": len(disconnected_tiles),
        "disconnected_tiles": disconnected_tiles,
        "connectivity_ratio": round(connectivity_ratio, 3),
        "avg_pollution": round(avg_res_poll, 1),
        "avg_land_value": round(avg_res_lv, 1),
        "demand": demand,
        "effects": effects,
    }


def apply_city_plan_edits(
    city,
    country,
    edits: list[dict[str, Any]],
    world=None,
) -> dict[str, Any]:
    """Validate and apply one or more 9x9 tile edits, charging country treasury."""
    plan = ensure_city_plan(city, world)
    terrain = plan["terrain"]
    cells = plan["cells"]

    # Deduplicate keeping last edit per coordinate
    ordered: list[tuple[int, int, str]] = []
    seen_idx: dict[tuple[int, int], int] = {}
    for item in edits:
        x, y, kind = int(item["x"]), int(item["y"]), str(item["kind"])
        if not _in_bounds(x, y):
            raise ValueError(f"城市规划坐标越界: ({x}, {y})")
        if kind not in EDITABLE_KINDS:
            raise ValueError(f"未知的城市规划类型: {kind}")
        if (x, y) == PLAN_CENTER:
            raise ValueError("市政厅是城市核心，不能拆除或覆盖")
        if terrain[y][x] == "water":
            raise ValueError("河道/水域格子不可建设或铲平")
        key = (x, y)
        if key in seen_idx:
            ordered[seen_idx[key]] = (x, y, kind)
        else:
            seen_idx[key] = len(ordered)
            ordered.append((x, y, kind))

    applied: list[dict[str, Any]] = []
    total_cost = 0.0
    for x, y, kind in ordered:
        prev = cells[y][x]
        if prev == kind:
            continue
        cost = float(PLAN_TOOLS[kind]["cost"])
        total_cost += cost
        applied.append({"x": x, "y": y, "previous": prev, "kind": kind, "cost": cost})

    if not applied:
        return {"changed": [], "total_cost": 0.0}

    if country.treasury + 1e-9 < total_cost:
        raise PermissionError(
            f"国库不足：本次规划需要 {total_cost:.1f} 财政，当前仅余 {country.treasury:.1f}"
        )

    country.treasury = round(max(0.0, country.treasury - total_cost), 6)
    for step in applied:
        cells[step["y"]][step["x"]] = step["kind"]

    return {
        "changed": applied,
        "total_cost": round(total_cost, 3),
    }


CITY_STYLES: dict[str, dict[str, float]] = {
    "garden_city": {"park": 10.0, "residential": 7.0, "farm": 5.0, "scholar": 4.0, "industry": -6.0},
    "craft_hub": {"industry": 9.0, "commerce": 5.0, "residential": 4.0, "watch": 4.0},
    "trade_town": {"commerce": 10.0, "granary_hub": 6.0, "residential": 5.0, "park": 4.0},
    "scholar_haven": {"scholar": 11.0, "park": 7.0, "residential": 5.0, "clinic": 4.0, "industry": -5.0},
    "balanced": {"residential": 4.0, "commerce": 4.0, "farm": 4.0, "industry": 3.0},
}


def city_ai_style(city, country, day_index: int = 0) -> str:
    """Deterministic per-city urban character with gentle multi-year evolution."""
    personality = getattr(country, "personality", "neutral")
    # Slow 360-day epoch shift so cities have distinct eras without thrashing
    epoch = int(day_index) // 360
    rng = seeded_rng("city_style", city.city_id, personality, epoch)
    if personality == "aggressive":
        choices = [("craft_hub", 40), ("trade_town", 25), ("balanced", 20), ("scholar_haven", 10), ("garden_city", 5)]
    elif personality == "conservative":
        choices = [("garden_city", 35), ("scholar_haven", 25), ("balanced", 25), ("trade_town", 10), ("craft_hub", 5)]
    else:
        choices = [("balanced", 28), ("trade_town", 24), ("garden_city", 18), ("craft_hub", 16), ("scholar_haven", 14)]
    total = sum(w for _, w in choices)
    roll = rng.random() * total
    acc = 0.0
    for name, weight in choices:
        acc += weight
        if roll <= acc:
            return name
    return "balanced"


def plan_ai_step(city, country, world=None, day_index: int = 0) -> list[dict[str, Any]]:
    """Choose 1 smart, personality-varied SimCity edit with strict fiscal/spatial guardrails."""
    # Guardrail 1: National wartime / fiscal / famine spending brake
    at_war = bool(getattr(country, "at_war_with", ()))
    plague_active = int(getattr(city, "plague_days", 0) or 0) > 0
    last_econ = getattr(country, "last_economy", {}) or {}
    daily_net = float(last_econ.get("treasury_income", 0.0))
    food_crisis = float(getattr(country, "food", 100.0)) < 45.0 or (
        city.food_need > 1e-9 and city.food_output / city.food_need < 0.85
    )
    min_reserve = 28.0 if at_war else (14.0 if daily_net < -0.02 else 7.0)
    if country.treasury < min_reserve and not ((food_crisis or plague_active) and country.treasury >= 6.0):
        return []

    eval_data = evaluate_city_plan(city, world)
    terrain = eval_data["terrain"]
    cells = eval_data["cells"]
    connected = eval_data["connected"]
    poll = eval_data["overlays"]["pollution"]
    sec = eval_data["overlays"]["security"]
    hlt = eval_data["overlays"]["health"]
    demand = eval_data["demand"]
    counts = eval_data["counts"]
    rng = seeded_rng("city_plan", city.city_id, day_index // 30, int(round(country.treasury)), sum(counts.values()))
    style = city_ai_style(city, country, day_index)
    style_bias = CITY_STYLES.get(style, CITY_STYLES["balanced"])

    # Guardrail 2: Auto-bridge any disconnected buildings back to the street network
    disc_set = {tuple(pt) for pt in eval_data.get("disconnected_tiles", ())}
    if disc_set and country.treasury >= min_reserve + 0.5:
        bridge_candidates: list[tuple[float, tuple[int, int]]] = []
        for y in range(PLAN_SIZE):
            for x in range(PLAN_SIZE):
                if terrain[y][x] != "land" or cells[y][x] != "empty" or not connected[y][x]:
                    continue
                touches_disc = sum(1 for nx, ny in _ortho(x, y) if (nx, ny) in disc_set)
                if touches_disc > 0:
                    bridge_candidates.append((touches_disc * 10.0 - (abs(x - 4) + abs(y - 4)), (x, y)))
        if bridge_candidates:
            tx, ty = weighted_top_pick(bridge_candidates, rng, top_k=2, margin=4.0, temperature=2.5)
            return [{"x": tx, "y": ty, "kind": "road"}]

    # Peacetime reconstruction: clear war-damaged ruins so blocks can be rebuilt
    if not at_war and not city.siege and counts.get("ruin", 0) > 0 and country.treasury >= min_reserve + 0.5:
        ruin_tiles = [
            (x, y) for y in range(PLAN_SIZE) for x in range(PLAN_SIZE)
            if cells[y][x] == "ruin"
        ]
        if ruin_tiles:
            rx, ry = min(ruin_tiles, key=lambda pt: (abs(pt[0] - 4) + abs(pt[1] - 4), pt[1], pt[0]))
            return [{"x": rx, "y": ry, "kind": "empty"}]

    # Collect empty buildable tiles already adjacent to connected roads
    road_ready: list[tuple[int, int]] = []
    road_expand: list[tuple[int, int]] = []
    for y in range(PLAN_SIZE):
        for x in range(PLAN_SIZE):
            if terrain[y][x] != "land" or cells[y][x] != "empty":
                continue
            if connected[y][x]:
                road_ready.append((x, y))
                adj_roads = sum(1 for nx, ny in _ortho(x, y) if cells[ny][nx] in {"road", "hall"})
                if adj_roads == 1 and 1 <= x <= PLAN_SIZE - 2 and 1 <= y <= PLAN_SIZE - 2:
                    road_expand.append((x, y))

    # Guardrail 3: Relocate severely polluting inner-ring industry choking 2+ residential blocks
    if eval_data["avg_pollution"] >= 28.0 and country.treasury >= min_reserve + 0.5:
        offenders: list[tuple[float, tuple[int, int]]] = []
        for y in range(PLAN_SIZE):
            for x in range(PLAN_SIZE):
                if cells[y][x] != "industry":
                    continue
                adj_res = sum(1 for nx, ny in _ortho(x, y) if cells[ny][nx] == "residential")
                if adj_res >= 2:
                    offenders.append((adj_res * 10.0 - (abs(x - 4) + abs(y - 4)), (x, y)))
        if offenders and counts.get("industry", 0) >= 2:
            tx, ty = max(offenders, key=lambda item: item[0])[1]
            return [{"x": tx, "y": ty, "kind": "empty"}]

    # Extend street network with controlled variety when buildable road-frontage runs low
    if len(road_ready) <= 4 and road_expand and country.treasury >= min_reserve + 1.5:
        scored_roads = [
            (
                -float(abs(x - 4) + abs(y - 4)) * 1.4
                + sum(1.2 for nx, ny in _ortho(x, y) if cells[ny][nx] == "empty" and terrain[ny][nx] == "land"),
                (x, y),
            )
            for x, y in road_expand
        ]
        tx, ty = weighted_top_pick(scored_roads, rng, top_k=3, margin=3.5, temperature=2.0)
        return [{"x": tx, "y": ty, "kind": "road"}]

    if not road_ready:
        return []

    # Guardrail 4: Upkeep-aware civic budget check
    civic_affordable = (
        not at_war
        and country.treasury >= min_reserve + 8.0
        and (city.local_net >= -0.02 or city.health < 48.0 or city.security < 48.0 or eval_data["avg_pollution"] >= 20.0)
    )

    # Build scored candidate kinds (hard emergencies first, then weighted RCI + style variety)
    desired_kind: str | None = None
    if plague_active and counts.get("clinic", 0) < 2 and country.treasury >= 6.0:
        desired_kind = "clinic"
    elif food_crisis:
        desired_kind = "farm"
    elif eval_data["avg_pollution"] >= 20.0 and counts.get("park", 0) < 4 and civic_affordable:
        desired_kind = "park"
    elif city.health < 50.0 and counts.get("clinic", 0) < 2 and civic_affordable and country.treasury >= min_reserve + 10.0:
        desired_kind = "clinic"
    elif city.security < 50.0 and counts.get("watch", 0) < 2 and civic_affordable and country.treasury >= min_reserve + 10.0:
        desired_kind = "watch"
    else:
        kind_candidates: list[tuple[float, str]] = []
        for k in ("farm", "residential", "commerce", "industry"):
            d_val = float(demand.get(k, 0))
            if d_val < 5.0:
                continue
            # Guardrail: don't build more industry if pollution is already elevated
            if k == "industry" and eval_data["avg_pollution"] >= 16.0:
                continue
            score = d_val + style_bias.get(k, 0.0)
            kind_candidates.append((score, k))
        if counts.get("scholar", 0) < max(1, counts.get("residential", 0) // 2) and country.treasury >= min_reserve + 6.0:
            kind_candidates.append((18.0 + style_bias.get("scholar", 0.0), "scholar"))
        if civic_affordable and counts.get("park", 0) < max(1, counts.get("residential", 0) // 3):
            kind_candidates.append((14.0 + eval_data["avg_pollution"] * 0.6 + style_bias.get("park", 0.0), "park"))
        if civic_affordable and counts.get("granary_hub", 0) < 1 and counts.get("farm", 0) + counts.get("commerce", 0) >= 3:
            kind_candidates.append((22.0 + style_bias.get("granary_hub", 0.0), "granary_hub"))
        if not kind_candidates:
            return []
        desired_kind = weighted_top_pick(kind_candidates, rng, top_k=3, margin=18.0, temperature=10.0)

    if not desired_kind:
        return []
    cost = float(PLAN_TOOLS[desired_kind]["cost"])
    if country.treasury < cost + (3.0 if (food_crisis or plague_active) else min_reserve * 0.7):
        return []

    # Guardrail 5: Spatial safety filters before picking a tile
    safe_tiles = list(road_ready)
    if desired_kind == "industry":
        away_from_res = [
            pt for pt in safe_tiles
            if not any(cells[ny][nx] == "residential" for nx, ny in _ortho(pt[0], pt[1]))
        ]
        if away_from_res:
            safe_tiles = away_from_res
        else:
            # Don't drop an industry directly onto a residential neighbor if we can avoid it
            return []
    elif desired_kind == "residential":
        clean_tiles = [pt for pt in safe_tiles if poll[pt[1]][pt[0]] < 26.0]
        if clean_tiles:
            safe_tiles = clean_tiles

    def score_tile(pt: tuple[int, int]) -> float:
        x, y = pt
        dist_center = abs(x - 4) + abs(y - 4)
        nbs = [cells[ny][nx] for nx, ny in _ortho(x, y)]
        near_water = any(terrain[ny][nx] == "water" for nx, ny in _ortho(x, y))
        p_val = poll[y][x]
        if desired_kind == "residential":
            return -p_val * 2.6 + (8.0 if near_water else 0.0) + sum(4.0 for k in nbs if k in {"park", "residential"}) - dist_center * 1.1
        if desired_kind == "industry":
            near_res = sum(1 for k in nbs if k == "residential")
            near_ind = sum(1 for k in nbs if k == "industry")
            return dist_center * 2.5 + near_ind * 6.0 - near_res * 22.0
        if desired_kind == "commerce":
            near_res = sum(1 for k in nbs if k == "residential")
            return -dist_center * 1.8 + near_res * 5.0 - p_val * 0.5
        if desired_kind == "farm":
            return (12.0 if near_water else 0.0) + dist_center * 1.2 - p_val * 1.6
        if desired_kind == "park":
            near_res = sum(1 for k in nbs if k == "residential")
            return p_val * 1.5 + near_res * 8.0 - dist_center * 0.8
        if desired_kind == "clinic":
            return -hlt[y][x] + sum(5.0 for k in nbs if k == "residential") - dist_center * 0.5
        if desired_kind == "watch":
            return -sec[y][x] + sum(4.0 for k in nbs if k in {"residential", "commerce"}) - dist_center * 0.5
        return -p_val + sum(4.0 for k in nbs if k in {"residential", "park"}) - dist_center * 0.8

    scored_tiles = [(score_tile(pt), pt) for pt in safe_tiles]
    tx, ty = weighted_top_pick(scored_tiles, rng, top_k=3, margin=5.0, temperature=3.0)
    return [{"x": tx, "y": ty, "kind": desired_kind}]


def plan_tools_payload() -> dict[str, dict[str, Any]]:
    """Payload describing all SimCity tools for the frontend toolbar."""
    return {
        **{k: dict(v) for k, v in PLAN_TOOLS.items()},
        **{k: dict(v) for k, v in SPECIAL_KINDS.items()},
    }
