"""Fixed-slot construction queue with road synergy, road tiers, and labor-backed progress."""
from __future__ import annotations

import math
from typing import Any

from core.labor import sector_labor_factor
from core.state import GameState, tile_key
from worldgen import hex_distance

DEFAULT_CONSTRUCTION_CONFIG: dict[str, Any] = {
    "base_slots": 2,
    "max_slots": 6,
    "cancel_refund_ratio": 0.6,
    "road_connected_speed_factor": 1.25,
    "unconnected_speed_factor": 1.0,
    "road_tiers": {
        "1": {
            "id": "dirt_road",
            "label": "土路驿道",
            "cost": 15.0,
            "days": 30.0,
            "production_bonus": 0.18,
            "speed_factor": 1.25,
            "required_tech": None,
        },
        "2": {
            "id": "paved_road",
            "label": "石板大道",
            "cost": 22.0,
            "days": 38.0,
            "production_bonus": 0.28,
            "speed_factor": 1.35,
            "required_tech": "engineering",
        },
        "3": {
            "id": "railroad",
            "label": "蒸汽铁路",
            "cost": 36.0,
            "days": 52.0,
            "production_bonus": 0.42,
            "speed_factor": 1.50,
            "required_tech": "steam_power",
        },
    },
}


def construction_settings(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.get("construction") or {}
    merged = {**DEFAULT_CONSTRUCTION_CONFIG, **{k: v for k, v in raw.items() if k != "road_tiers"}}
    merged["road_tiers"] = {
        **DEFAULT_CONSTRUCTION_CONFIG["road_tiers"],
        **(raw.get("road_tiers") or {}),
    }
    return merged


def road_tier_spec(config: dict[str, Any], tier: int) -> dict[str, Any]:
    tiers = construction_settings(config)["road_tiers"]
    return dict(tiers.get(str(int(tier)), tiers["1"]))


def max_construction_slots(country: Any, config: dict[str, Any]) -> int:
    from core.technology import bonus

    settings = construction_settings(config)
    base = int(settings["base_slots"])
    cap = int(settings["max_slots"])
    extra = int(round(bonus(country, config, "construction_slots")))
    return max(1, min(cap, base + extra))


def tile_road_tier(country: Any, coord: tuple[int, int]) -> int:
    levels = getattr(country, "road_levels", None) or {}
    if coord in levels:
        return max(1, int(levels[coord]))
    if coord in getattr(country, "roads", ()) or country.buildings.get(coord) == "ROAD":
        return 1
    return 0


def best_adjacent_road_tier(state: GameState, country: Any, coord: tuple[int, int]) -> int:
    """Return the highest built road tier on or adjacent to `coord` (0 if unconnected)."""
    from core.road import built_roads, road_connection_status

    best = tile_road_tier(country, coord)
    if any(tuple(city.center) == coord for city in country.cities):
        best = max(best, 1)
    for road_coord in built_roads(country):
        if hex_distance(coord, road_coord) <= 1:
            best = max(best, tile_road_tier(country, road_coord) or 1)
    if best == 0:
        connected, _, _ = road_connection_status(state, country, coord, include_pending=False)
        if connected:
            best = 1
    return best


def tile_construction_speed_factor(
    state: GameState, country: Any, coord: tuple[int, int], building: str
) -> tuple[float, bool]:
    """Return (speed_multiplier, is_road_connected) for a construction project."""
    if building in {"ROAD", "ROAD_UPGRADE"}:
        return 1.0, True
    settings = construction_settings(state.config)
    tier = best_adjacent_road_tier(state, country, coord)
    if tier > 0:
        spec = road_tier_spec(state.config, tier)
        return float(spec.get("speed_factor", settings["road_connected_speed_factor"])), True
    return float(settings["unconnected_speed_factor"]), False


def _project_block_reason(
    state: GameState,
    country: Any,
    project: dict[str, Any],
    pending_ids: set[str],
) -> str | None:
    from core.road import built_roads, road_connection_status, road_permit
    from core.terrain import is_water

    coord = tuple(project["tile"])
    building = project["building"]
    if building not in {"ROAD", "ROAD_UPGRADE"} and is_water(state.world.tiles.get(coord)):
        return "水面不能放置建筑，请迁移至岸上陆地"
    if project.get("depends_on") in pending_ids:
        return "等待前一段道路完工"
    if building == "ROAD":
        permit = road_permit(state, country, coord)
        connected = road_connection_status(state, country, coord, include_pending=False)[0]
        if permit or not connected:
            return permit[1] if permit else "道路接入点失效，等待重新连通"
    if building == "ROAD_UPGRADE":
        if coord not in country.tiles:
            return "道路地块已不属于本国"
        if coord not in built_roads(country) and not state.world.is_road_cell(coord):
            return "目标地块不存在可升级道路"
    return None


class _CountryProjectsView:
    """Read-only proxy exposing evaluated project copies without mutating CountryState."""

    def __init__(self, country: Any, projects: list[dict[str, Any]]) -> None:
        self._country = country
        self.projects = projects

    def __getattr__(self, name: str) -> Any:
        return getattr(self._country, name)


def _evaluate_queue_statuses(
    state: GameState, country: Any, projects: list[dict[str, Any]]
) -> dict[str, int]:
    """Compute `status`, `road_connected`, `speed_factor`, and `blocked_reason` on `projects`."""
    slots = max_construction_slots(country, state.config)
    pending_ids = {p["project_id"] for p in projects}
    counts = {"active": 0, "queued": 0, "paused": 0, "blocked": 0}
    for project in projects:
        if project.get("paused"):
            project["status"] = "paused"
            project.pop("blocked_reason", None)
            counts["paused"] += 1
            continue
        reason = _project_block_reason(state, country, project, pending_ids)
        if reason:
            project["status"] = "blocked"
            project["blocked_reason"] = reason
            counts["blocked"] += 1
            continue
        project.pop("blocked_reason", None)
        speed, connected = tile_construction_speed_factor(
            state, country, tuple(project["tile"]), project["building"]
        )
        project["road_connected"] = connected
        project["speed_factor"] = round(speed, 4)
        if counts["active"] < slots:
            project["status"] = "active"
            counts["active"] += 1
        else:
            project["status"] = "queued"
            counts["queued"] += 1
    return counts


def refresh_queue_statuses(
    state: GameState, country: Any, *, mutate: bool = True
) -> dict[str, int]:
    """Synchronize `status` (active/queued/paused/blocked) without advancing days."""
    target_projects = country.projects if mutate else [dict(p) for p in country.projects]
    return _evaluate_queue_statuses(state, country, target_projects)


def construction_summary(state: GameState, country: Any) -> dict[str, Any]:
    """Read-only dashboard & AI summary of concurrent slots, queue state, and labor speed."""
    preview_projects = [dict(p) for p in country.projects]
    counts = _evaluate_queue_statuses(state, country, preview_projects)
    country_view = _CountryProjectsView(country, preview_projects)
    slots = max_construction_slots(country, state.config)
    labor_factor = sector_labor_factor(country_view, state.config, "construction")
    policy_factor = float(state.config["policies"][country.policy]["construction"])
    return {
        "max_slots": slots,
        "active": counts["active"],
        "queued": counts["queued"],
        "paused": counts["paused"],
        "blocked": counts["blocked"],
        "daily_base_progress": round(labor_factor * policy_factor, 4),
        "projects": Construction.describe(country_view),
    }


def preview_building(
    state: GameState,
    country: Any,
    coord: tuple[int, int],
    building: str,
) -> dict[str, Any]:
    """Read-only placement quote: validity, cost, road synergy, estimated days & adjacency."""
    from core.road import built_roads, river_width, road_connection_status, road_permit, road_quote
    from core.situations import factor as situation_factor
    from core.society import zone_adjacency
    from core.terrain import is_water, river_bank

    coord = tuple(coord)
    if building not in state.config["buildings"]:
        return {"valid": False, "reason_code": "INVALID_PARAMETER", "reason": f"未知建筑: {building}"}
    spec = state.config["buildings"][building]
    tile = state.world.tiles.get(coord)
    if tile is None or coord not in country.tiles:
        return {"valid": False, "reason_code": "TILE_NOT_OWNED", "reason": "目标地块不属于本国"}
    if not tile.get("land"):
        return {"valid": False, "reason_code": "INVALID_TERRAIN", "reason": "海域不能建设"}
    if building != "ROAD" and is_water(tile):
        return {"valid": False, "reason_code": "WATER_TILE", "reason": "水面不能放置建筑，请选择岸上陆地"}
    conflicts = any(
        tuple(p["tile"]) == coord
        and (p["building"] == "ROAD" if building == "ROAD" else p["building"] not in {"ROAD", "ROAD_UPGRADE"})
        for p in country.projects
    )
    if conflicts or (building != "ROAD" and country.buildings.get(coord) not in (None, "ROAD")):
        return {"valid": False, "reason_code": "BUILDING_CONFLICT", "reason": "同类设施已经存在或正在建设"}
    if building == "ROAD":
        if coord in built_roads(country) or state.world.is_road_cell(coord):
            return {"valid": False, "reason_code": "ROAD_EXISTS", "reason": "该地块已经是道路"}
        permit = road_permit(state, country, coord)
        if permit:
            return {"valid": False, "reason_code": permit[0], "reason": permit[1]}
        if tile.get("river") and river_width(state.world, coord) != 1:
            return {
                "valid": False,
                "reason_code": "ROAD_BRIDGE_PLAN_REQUIRED",
                "reason": "多格河道请使用整段道路规划，从一侧陆地跨到另一侧陆地",
            }
        connected, denied, _ = road_connection_status(state, country, coord)
        if not connected:
            return {
                "valid": False,
                "reason_code": "ROAD_DIPLOMACY_REQUIRED" if denied else "ROAD_NOT_CONNECTED",
                "reason": f"与 {'、'.join(denied)} 外交不足" if denied else "道路必须与城市或已有道路相邻",
            }
    if tile["biome"] not in spec["allowed_biomes"]:
        return {"valid": False, "reason_code": "INVALID_TERRAIN", "reason": f"{tile['biome']} 不适合建设 {spec['label']}"}
    if building == "FARM" and tile["biome"] == "desert" and not river_bank(state.world, coord):
        return {"valid": False, "reason_code": "INVALID_TERRAIN", "reason": "荒漠农田须位于紧邻河流的岸上陆地"}
    required = spec.get("required_technology")
    if required and country.technology.get(required["field"], 0) < required["level"]:
        return {
            "valid": False,
            "reason_code": "TECHNOLOGY_REQUIRED",
            "reason": f"{spec['label']} 需要 {required['field']} 达到 {required['level']} 级",
        }
    req_tech = spec.get("required_tech")
    if req_tech and req_tech not in getattr(country, "known_techs", ()):
        tech_name = state.config.get("research_tree", {}).get(req_tech, {}).get("name", req_tech)
        return {
            "valid": False,
            "reason_code": "TECHNOLOGY_REQUIRED",
            "reason": f"{spec['label']} 需研究「{tech_name}」",
        }
    if spec.get("requires_river") and not river_bank(state.world, coord):
        return {"valid": False, "reason_code": "REQUIRES_RIVER", "reason": f"{spec['label']} 必须建在临河岸上陆地"}
    if building == "TRADE_PORT" and not any(
        is_water(state.world.tiles.get(nb))
        for nb in state.world.neighbors(*coord)
    ):
        return {"valid": False, "reason_code": "REQUIRES_WATER_ACCESS", "reason": "远洋商港必须建在沿海或临河的岸上陆地"}
    limit = spec.get("max_per_country")
    if limit is not None:
        existing = sum(value == building for value in country.buildings.values())
        existing += sum(project["building"] == building for project in country.projects)
        if existing >= limit:
            return {"valid": False, "reason_code": "BUILDING_UNIQUE_LIMIT", "reason": f"{spec['label']} 全国最多建设 {limit} 座"}
    if spec.get("on_city_center") and not any(city.center == coord for city in country.cities):
        return {"valid": False, "reason_code": "NOT_CITY_CENTER", "reason": f"{spec['label']} 只能建在城池中心格"}

    preview_projects = [dict(p) for p in country.projects]
    counts = _evaluate_queue_statuses(state, country, preview_projects)
    country_view = _CountryProjectsView(country, preview_projects)
    cost, work_days = road_quote(state, country, coord) if building == "ROAD" else (float(spec["cost"]), float(spec["days"]))
    speed_factor, road_connected = tile_construction_speed_factor(state, country, coord, building)
    labor_factor = sector_labor_factor(country_view, state.config, "construction")
    policy_factor = float(state.config["policies"][country.policy]["construction"])
    daily_rate = labor_factor * policy_factor * situation_factor(state, country.country_id, "construction") * speed_factor
    estimated_days = math.ceil(work_days / daily_rate) if daily_rate > 1e-9 else None
    city = next((item for item in country.cities if coord in item.tiles), None)
    adjacency = zone_adjacency(city, coord, state.world) if city else {"food": 1.0, "mining": 1.0, "tax": 1.0, "research": 1.0}
    slots = max_construction_slots(country, state.config)
    will_queue = counts["active"] >= slots
    return {
        "valid": True,
        "building": building,
        "label": spec["label"],
        "tile": {"col": coord[0], "row": coord[1]},
        "cost": round(cost, 4),
        "affordable": country.treasury + 1e-9 >= cost,
        "work_days": round(work_days, 4),
        "estimated_days": estimated_days,
        "road_connected": road_connected,
        "road_speed_factor": round(speed_factor, 4),
        "will_queue": will_queue,
        "active_slots": counts["active"],
        "max_slots": slots,
        "city_id": city.city_id if city else None,
        "adjacency": adjacency,
    }


class Construction:
    def __init__(self, state: GameState) -> None:
        self.state = state

    def advance_all(self) -> None:
        from core.situations import account, factor

        for country in self.state.countries.values():
            if not country.projects:
                continue
            refresh_queue_statuses(self.state, country)
            slots = max_construction_slots(country, self.state.config)
            labor_factor = sector_labor_factor(country, self.state.config, "construction")
            policy_factor = float(self.state.config["policies"][country.policy]["construction"])
            normal_progress = labor_factor * policy_factor
            daily_progress = normal_progress * factor(self.state, country.country_id, "construction")

            completed = []
            pending_ids = {p["project_id"] for p in country.projects}
            active_used = 0

            for project in country.projects:
                if project.get("paused"):
                    project["status"] = "paused"
                    project.pop("blocked_reason", None)
                    continue
                reason = _project_block_reason(self.state, country, project, pending_ids)
                if reason:
                    project["status"] = "blocked"
                    project["blocked_reason"] = reason
                    continue
                project.pop("blocked_reason", None)
                coord = tuple(project["tile"])
                tile_speed, road_connected = tile_construction_speed_factor(
                    self.state, country, coord, project["building"]
                )
                project["road_connected"] = road_connected
                project["speed_factor"] = round(tile_speed, 4)

                if active_used >= slots:
                    project["status"] = "queued"
                    continue

                active_used += 1
                project["status"] = "active"
                effective_normal = normal_progress * tile_speed
                effective_daily = daily_progress * tile_speed
                account(
                    self.state,
                    country.country_id,
                    "construction",
                    min(project["remaining_days"], effective_normal),
                    min(project["remaining_days"], effective_daily),
                )
                project["remaining_days"] = max(0.0, project["remaining_days"] - effective_daily)
                if project["remaining_days"] <= 1e-12:
                    if project["building"] == "ROAD":
                        country.roads.add(coord)
                        country.road_levels[coord] = max(country.road_levels.get(coord, 1), 1)
                    elif project["building"] == "ROAD_UPGRADE":
                        target_tier = int(project.get("target_tier", 2))
                        country.roads.add(coord)
                        country.road_levels[coord] = max(country.road_levels.get(coord, 1), target_tier)
                    else:
                        country.buildings[coord] = project["building"]
                    completed.append(project)
                    self.state.record(
                        "construction_completed",
                        country_id=country.country_id,
                        project_id=project["project_id"],
                        tile={"col": coord[0], "row": coord[1]},
                        building=project["building"],
                        target_tier=project.get("target_tier"),
                    )
            if completed:
                completed_ids = {project["project_id"] for project in completed}
                country.projects = [
                    project for project in country.projects
                    if project["project_id"] not in completed_ids
                ]
                refresh_queue_statuses(self.state, country)

    @staticmethod
    def project_for_tile(country, coord: tuple[int, int]):
        return next(
            (project for project in country.projects if tuple(project["tile"]) == coord),
            None,
        )

    @staticmethod
    def describe(country) -> list[dict]:
        return [
            {
                "project_id": project["project_id"],
                "tile": tile_key(tuple(project["tile"])),
                "building": project["building"],
                "target_tier": project.get("target_tier"),
                "status": project.get("status", "active"),
                "paused": bool(project.get("paused", False)),
                "blocked_reason": project.get("blocked_reason"),
                "road_connected": bool(project.get("road_connected", False)),
                "speed_factor": float(project.get("speed_factor", 1.0)),
                "remaining_days": round(project["remaining_days"], 4),
                "total_days": round(float(project.get("total_days", project["remaining_days"])), 4),
                "cost": round(float(project.get("cost", 0.0)), 4),
            }
            for project in country.projects
        ]
