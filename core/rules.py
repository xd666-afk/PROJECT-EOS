"""The sole writer of dynamic world state: validation, atomic actions, and daily ticks."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from core.actions import ActionRejected, ActionResult, validate_action
from core.clock import GameClock
from core.city_governance import CityManager
from core.construction import Construction
from core.diplomacy import Diplomacy
from core.economy import Economy
from core.military import Military
from core.state import CityState, GameState
from worldgen import hex_distance


class RuleEngine:
    def __init__(
        self,
        state: GameState,
        clock: GameClock | None = None,
        planner: Any | None = None,
        enable_city_manager: bool = True,
        enable_frontier_ai: bool = True,
    ) -> None:
        self.state = state
        self.clock = clock or GameClock()
        self.planner = planner
        self.enable_city_manager = enable_city_manager
        self.enable_frontier_ai = enable_frontier_ai
        self.economy = Economy(state)
        self.construction = Construction(state)
        self.diplomacy = Diplomacy(state)
        self.military = Military(state)
        self.city_manager = CityManager(state)

    def apply_action(self, actor: str, raw_action: Any) -> ActionResult:
        action_id = f"A{self.state.next_action_number:08d}"
        self.state.next_action_number += 1
        action_type = raw_action.get("type") if isinstance(raw_action, dict) else "INVALID"
        if not isinstance(action_type, str):
            action_type = "INVALID"
        normalized = None
        try:
            if actor not in self.state.countries:
                raise ActionRejected("UNKNOWN_COUNTRY", f"提交国不存在: {actor}")
            normalized = validate_action(actor, raw_action, self.state.config)
            action_type = normalized["type"]
            effects = self._execute(actor, normalized)
            from core.logistics import reconcile_stocks
            for entity in self.state.countries.values():
                reconcile_stocks(entity, self.state.config)
            result = ActionResult(
                action_id, actor, action_type, True, "OK", "动作已审核并执行",
                self.state.day_index, effects,
            )
        except ActionRejected as exc:
            result = ActionResult(
                action_id, actor, action_type, False, exc.code, exc.text,
                self.state.day_index, {},
            )
        entry = {
            "action": normalized if normalized is not None else {"type": action_type},
            "result": result.to_dict(),
        }
        self.state.action_log.append(entry)
        self.state.add_receipt(result, entry["action"])
        self.state.record(
            "action_result",
            action_id=result.action_id,
            actor=actor,
            action_type=result.action_type,
            accepted=result.accepted,
            reason_code=result.reason_code,
            reason_text=result.reason_text,
            effects=result.effects,
        )
        return result

    def apply_decision(self, actor: str, decision: Any) -> list[ActionResult]:
        try:
            if not isinstance(decision, dict):
                raise ActionRejected("INVALID_DECISION", "国家决议必须是 JSON 对象")
            if decision.get("country_id") != actor:
                raise ActionRejected("IDENTITY_MISMATCH", "country_id 与 Agent 所代表国家不一致")
            if decision.get("world_day") != self.state.day_index:
                raise ActionRejected("STALE_DECISION", "决议中的 world_day 与当前游戏日不一致")
            actions = decision.get("actions")
            if not isinstance(actions, list):
                raise ActionRejected("INVALID_DECISION", "actions 必须是数组")
            if len(actions) > self.state.config["max_actions_per_decision"]:
                raise ActionRejected("TOO_MANY_ACTIONS", "单次决议动作数量超过上限")
            if "reason" in decision and not isinstance(decision["reason"], str):
                raise ActionRejected("INVALID_DECISION", "reason 必须是字符串")
        except ActionRejected as exc:
            self.state.record(
                "agent_decision_rejected",
                country_id=actor,
                reason_code=exc.code,
                reason_text=exc.text,
            )
            return [self.apply_action(actor, {"type": "NO_OP"})]
        if isinstance(decision.get("strategic_intent"), dict):
            country = self.state.countries.get(actor)
            if country is not None:
                country.strategic_intent = deepcopy(decision["strategic_intent"])
                self.state.record(
                    "strategic_intent_set",
                    country_id=actor,
                    intent=country.strategic_intent.get("intent"),
                    target_country=country.strategic_intent.get("target_country"),
                    statement=country.strategic_intent.get("statement", ""),
                    triggers=country.strategic_intent.get("triggers", []),
                    source=country.strategic_intent.get("source", "llm"),
                    strategic_intent=deepcopy(country.strategic_intent),
                )
        self.state.record(
            "agent_decision",
            country_id=actor,
            reason=decision.get("reason", "")[:1000],
            action_count=len(actions),
        )
        return [self.apply_action(actor, action) for action in actions]

    def _execute(self, actor: str, action: dict[str, Any]) -> dict[str, Any]:
        country = self.state.countries[actor]
        action_type = action["type"]
        if action_type == "TRIGGER_SECESSION":
            from core.secession import execute_secession
            return execute_secession(self.state, actor, action["city_id"])
        if action_type == "NO_OP":
            return {"no_op": True}
        if action_type == "CLAIM_BORDER":
            city = next((item for item in country.cities if item.city_id == action["city_id"]), None)
            if city is None:
                raise ActionRejected("UNKNOWN_CITY", "城市不存在或不属于本国")
            coord = (action["tile"]["col"], action["tile"]["row"])
            tile = self.state.world.tile(coord)
            from core.terrain import is_water
            if not tile.get("land") or is_water(tile):
                raise ActionRejected("INVALID_TERRAIN", "只能向相邻干燥陆地自然扩边")
            if any(coord in other.tiles for other in self.state.countries.values()):
                raise ActionRejected("TILE_ALREADY_OWNED", "目标地块已有归属")
            if not any(hex_distance(coord, own) == 1 for own in city.tiles):
                raise ActionRejected("NOT_ADJACENT", "自然扩边地块必须与该城城域相邻")
            from core.society import default_zone
            country.tiles.append(coord)
            city.tiles.append(coord)
            city.zones[coord] = default_zone(city.center, coord, tile)
            self.state.record(
                "city_border_expanded",
                country_id=actor,
                city_id=city.city_id,
                city_name=city.name,
                tile=action["tile"],
                city_tiles=len(city.tiles),
            )
            return {"city_id": city.city_id, "tile": action["tile"], "city_tiles": len(city.tiles)}
        if action_type == "SETTLE":
            coord = (action["tile"]["col"], action["tile"]["row"])
            force = bool(action.get("force", False))
            from core.frontier import evaluate_settle_site
            site = evaluate_settle_site(self.state, country, coord, force=force)
            if not site["exec_allowed"]:
                raise ActionRejected(site["exec_reason_code"], site["exec_reason"])
            cost = float(site["total_cost"])
            food_cost = float(site["food_cost"])
            stability_penalty = float(site["stability_penalty"])
            def _city_name(tile: dict[str, Any], ordinal: int) -> str:
                roots = {
                    "grassland": "青原", "forest": "林湾", "savanna": "金野",
                    "steppe": "长风", "desert": "沙泉", "wetland": "泽城",
                    "alpine": "高岭", "tundra": "霜原",
                }
                root = roots.get(tile["biome"], "新地")
                return f"{root}城" if ordinal <= 1 else f"{root}城{ordinal}"

            country.treasury = round(max(0.0, country.treasury - cost), 6)
            if food_cost > 0.0:
                country.food = round(max(0.0, country.food - food_cost), 6)
                from core.logistics import reconcile_stocks
                reconcile_stocks(country)
            if stability_penalty > 0.0:
                country.stability = round(max(0.0, country.stability - stability_penalty), 4)
            country.tiles.append(coord)
            country.outposts.append(coord)
            occupied = {
                cell for entity in self.state.countries.values() for cell in entity.tiles
            }
            claimed = [coord]
            queue = [coord]
            while queue and len(claimed) < self.state.config["expansion"].get("city_tiles", 5):
                current = queue.pop(0)
                for neighbor in self.state.world.neighbors(*current):
                    if len(claimed) >= self.state.config["expansion"].get("city_tiles", 5):
                        break
                    if neighbor in occupied or neighbor in claimed:
                        continue
                    nb_tile = self.state.world.tile(neighbor)
                    if not nb_tile["land"]:
                        continue
                    claimed.append(neighbor)
                    country.tiles.append(neighbor)
                    queue.append(neighbor)
            source_city = max(country.cities, key=lambda city: city.population)
            settlers = min(1500, max(0, source_city.population - 2000))
            source_city.population -= settlers
            existing_nums = [
                int(existing.city_id[len(f"{actor}-C"):])
                for existing in country.cities
                if existing.city_id.startswith(f"{actor}-C") and existing.city_id[len(f"{actor}-C"):].isdigit()
            ]
            city_number = max(existing_nums, default=len(country.cities)) + 1
            existing_names = {existing.name for existing in country.cities}
            ordinal = len(country.outposts)
            chosen_name = _city_name(self.state.world.tile(coord), ordinal)
            while chosen_name in existing_names:
                ordinal += 1
                chosen_name = _city_name(self.state.world.tile(coord), ordinal)
            from core.society import default_zone
            city = CityState(
                city_id=f"{actor}-C{city_number}",
                name=chosen_name,
                center=coord,
                population=settlers,
                focus="balanced",
                tiles=claimed,
                founded_day=self.state.day_index,
                zones={
                    cell: default_zone(coord, cell, self.state.world.tile(cell))
                    for cell in claimed
                },
                managed_by=source_city.managed_by,
                livability=float(site["initial_livability"]),
                unrest=float(site["initial_unrest"]),
            )
            country.cities.append(city)
            self.state.record(
                "city_founded", country_id=actor, city_id=city.city_id,
                name=city.name, population=settlers, tiles=len(claimed),
                tile={"col": coord[0], "row": coord[1]},
                forced=bool(force and site["requires_force"]),
                site_grade=site["grade"],
                stability_penalty=stability_penalty,
                initial_unrest=float(site["initial_unrest"]),
            )
            self.state.record(
                "outpost_founded",
                country_id=actor,
                tile=action["tile"],
                cost=cost,
                total_outposts=len(country.outposts),
                forced=bool(force and site["requires_force"]),
            )
            return {
                "tile": action["tile"],
                "cost": cost,
                "food_cost": food_cost,
                "stability_penalty": stability_penalty,
                "forced": bool(force and site["requires_force"]),
                "site_grade": site["grade"],
                "outposts": len(country.outposts),
            }
        if action_type == "BUILD_ROAD_ROUTE":
            from core.construction import refresh_queue_statuses
            from core.road_planner import plan, enqueue
            quote = plan(self.state, country, (action["from"]["col"], action["from"]["row"]),
                         (action["to"]["col"], action["to"]["row"]))
            result = enqueue(self.state, country, quote)
            refresh_queue_statuses(self.state, country)
            return result
        if action_type in {"PRIORITIZE_PROJECT", "PAUSE_PROJECT", "RESUME_PROJECT", "CANCEL_PROJECT"}:
            from core.construction import construction_settings, refresh_queue_statuses
            project_id = action["project_id"]
            index = next(
                (idx for idx, item in enumerate(country.projects) if item["project_id"] == project_id),
                None,
            )
            if index is None:
                raise ActionRejected("UNKNOWN_PROJECT", f"工程不存在: {project_id}")
            project = country.projects[index]
            if action_type == "PRIORITIZE_PROJECT":
                country.projects.insert(0, country.projects.pop(index))
                project["paused"] = False
                refresh_queue_statuses(self.state, country)
                self.state.record(
                    "construction_prioritized",
                    country_id=actor,
                    project_id=project_id,
                    building=project["building"],
                )
                return {"project_id": project_id, "status": project.get("status", "active")}
            if action_type == "PAUSE_PROJECT":
                project["paused"] = True
                refresh_queue_statuses(self.state, country)
                self.state.record(
                    "construction_paused",
                    country_id=actor,
                    project_id=project_id,
                    building=project["building"],
                )
                return {"project_id": project_id, "status": "paused"}
            if action_type == "RESUME_PROJECT":
                project["paused"] = False
                refresh_queue_statuses(self.state, country)
                self.state.record(
                    "construction_resumed",
                    country_id=actor,
                    project_id=project_id,
                    building=project["building"],
                )
                return {"project_id": project_id, "status": project.get("status", "active")}
            # CANCEL_PROJECT
            country.projects.pop(index)
            for other in country.projects:
                if other.get("depends_on") == project_id:
                    other["depends_on"] = None
            settings = construction_settings(self.state.config)
            refund_ratio = float(settings.get("cancel_refund_ratio", 0.6))
            total_days = max(1e-9, float(project.get("total_days", project.get("remaining_days", 1.0))))
            remaining_ratio = max(0.0, min(1.0, float(project.get("remaining_days", 0.0)) / total_days))
            original_cost = float(project.get("cost", 0.0))
            refund = round(original_cost * remaining_ratio * refund_ratio, 4)
            country.treasury += refund
            refresh_queue_statuses(self.state, country)
            self.state.record(
                "construction_cancelled",
                country_id=actor,
                project_id=project_id,
                building=project["building"],
                refund=refund,
            )
            return {
                "project_id": project_id,
                "building": project["building"],
                "refund": refund,
            }
        if action_type == "UPGRADE_ROAD":
            from core.construction import (
                refresh_queue_statuses,
                road_tier_spec,
                tile_road_tier,
            )
            from core.road import built_roads
            coord = (action["tile"]["col"], action["tile"]["row"])
            if coord not in country.tiles:
                raise ActionRejected("TILE_NOT_OWNED", "目标地块不属于本国")
            if coord not in built_roads(country) and not self.state.world.is_road_cell(coord):
                raise ActionRejected("ROAD_NOT_FOUND", "该地块尚未建成道路，无法升级")
            if any(tuple(p["tile"]) == coord and p["building"] == "ROAD_UPGRADE" for p in country.projects):
                raise ActionRejected("BUILDING_CONFLICT", "该路段已在升级队列中")
            current_tier = max(1, tile_road_tier(country, coord))
            target_tier = action["target_tier"] if action["target_tier"] is not None else current_tier + 1
            if target_tier <= current_tier or target_tier > 3:
                raise ActionRejected("ROAD_MAX_TIER", "该道路已达最高等级或目标等级无效")
            spec = road_tier_spec(self.state.config, target_tier)
            req_tech = spec.get("required_tech")
            if req_tech and req_tech not in getattr(country, "known_techs", ()):
                tech_name = self.state.config["research_tree"].get(req_tech, {}).get("name", req_tech)
                raise ActionRejected("TECHNOLOGY_REQUIRED", f"升级「{spec['label']}」需要研究「{tech_name}」")
            cost = float(spec["cost"])
            duration = float(spec["days"])
            if country.treasury + 1e-9 < cost:
                raise ActionRejected("INSUFFICIENT_TREASURY", f"道路升级需要 {cost} 财政单位")
            country.treasury -= cost
            project_id = f"P{self.state.next_project_number:06d}"
            self.state.next_project_number += 1
            project = {
                "project_id": project_id,
                "tile": coord,
                "building": "ROAD_UPGRADE",
                "target_tier": target_tier,
                "remaining_days": duration,
                "total_days": duration,
                "started_day": self.state.day_index,
                "cost": cost,
            }
            country.projects.append(project)
            refresh_queue_statuses(self.state, country)
            self.state.record(
                "construction_started",
                country_id=actor,
                project_id=project_id,
                tile=action["tile"],
                building="ROAD_UPGRADE",
                target_tier=target_tier,
                cost=cost,
            )
            return {"project_id": project_id, "cost": cost, "duration_days": duration, "target_tier": target_tier}
        if action_type == "BUILD":
            coord = (action["tile"]["col"], action["tile"]["row"])
            if coord not in country.tiles:
                raise ActionRejected("TILE_NOT_OWNED", "目标地块不属于本国")
            tile = self.state.world.tile(coord)
            if not tile["land"]:
                raise ActionRejected("INVALID_TERRAIN", "海域不能建设")
            building = action["building"]
            from core.terrain import is_water, river_bank
            if building != 'ROAD' and is_water(tile):
                raise ActionRejected('WATER_TILE', '河流、湖泊和海洋水面不能放置建筑；请选择岸上陆地')
            from core.road import built_roads, road_permit, road_quote
            conflicts = any(
                tuple(p["tile"]) == coord
                and (p["building"] == "ROAD" if building == "ROAD" else p["building"] not in {"ROAD", "ROAD_UPGRADE"})
                for p in country.projects
            )
            if conflicts or (building != "ROAD" and country.buildings.get(coord) not in (None, "ROAD")):
                raise ActionRejected("BUILDING_CONFLICT", "同类设施已经存在或正在建设")
            if building == "ROAD":
                if coord in built_roads(country) or self.state.world.is_road_cell(coord):
                    raise ActionRejected("ROAD_EXISTS", "该地块已经是道路")
                permit = road_permit(self.state, country, coord)
                if permit:
                    raise ActionRejected(*permit)
                if tile.get("river"):
                    from core.road import river_width
                    if river_width(self.state.world, coord) != 1:
                        raise ActionRejected("ROAD_BRIDGE_PLAN_REQUIRED", "多格河道请使用整段道路规划，从一侧陆地跨到另一侧陆地")
            spec = self.state.config["buildings"][building]
            if tile["biome"] not in spec["allowed_biomes"]:
                raise ActionRejected("INVALID_TERRAIN", f"{tile['biome']} 不适合建设 {building}")
            if building == "FARM" and tile["biome"] == "desert" and not river_bank(self.state.world,coord):
                raise ActionRejected("INVALID_TERRAIN", "荒漠农田须位于紧邻河流的岸上陆地")
            required = spec.get("required_technology")
            if required and country.technology.get(required["field"], 0) < required["level"]:
                raise ActionRejected(
                    "TECHNOLOGY_REQUIRED",
                    f"{building} 需要 {required['field']} 达到 {required['level']} 级",
                )
            required_tech = spec.get("required_tech")
            if required_tech and required_tech not in getattr(country, "known_techs", ()):
                tech_name = self.state.config.get("research_tree", {}).get(required_tech, {}).get("name", required_tech)
                raise ActionRejected(
                    "TECHNOLOGY_REQUIRED",
                    f"{spec['label']} 需研究「{tech_name}」",
                )
            if spec.get("requires_river") and not river_bank(self.state.world,coord):
                raise ActionRejected("REQUIRES_RIVER", f"{building} 必须建在紧邻河流的岸上陆地")
            if building == "TRADE_PORT" and not any(
                is_water(self.state.world.tiles.get(nb))
                for nb in self.state.world.neighbors(*coord)
            ):
                raise ActionRejected("REQUIRES_WATER_ACCESS", "远洋商港必须建在沿海或临河的岸上陆地")
            limit = spec.get("max_per_country")
            if limit is not None:
                existing = sum(value == building for value in country.buildings.values())
                existing += sum(project["building"] == building for project in country.projects)
                if existing >= limit:
                    raise ActionRejected(
                        "BUILDING_UNIQUE_LIMIT", f"{building} 全国最多建设 {limit} 座"
                    )
            if spec.get("on_city_center") and not any(
                city.center == coord for city in country.cities
            ):
                raise ActionRejected(
                    "NOT_CITY_CENTER", f"{building} 只能建在城池中心格上：先选中一座城"
                )
            cost = road_quote(self.state, country, coord)[0] if building == "ROAD" else float(spec["cost"])
            duration = road_quote(self.state, country, coord)[1] if building == "ROAD" else float(spec["days"])
            if country.treasury + 1e-9 < cost:
                raise ActionRejected("INSUFFICIENT_TREASURY", f"建设需要 {cost} 财政单位")
            if building == "ROAD":
                if self.state.world.is_road_cell(coord):
                    raise ActionRejected("ROAD_EXISTS", "该地块已经是道路")
                from core.road import road_connection_status
                connected, denied, _ = road_connection_status(self.state, country, coord)
                if not connected:
                    if denied:
                        names = "、".join(denied)
                        raise ActionRejected(
                            "ROAD_DIPLOMACY_REQUIRED",
                            f"与 {names} 的外交等级不足以连通道路",
                        )
                    raise ActionRejected(
                        "ROAD_NOT_CONNECTED",
                        "道路必须与城市或已有道路相邻",
                    )
            country.treasury -= cost
            project_id = f"P{self.state.next_project_number:06d}"
            self.state.next_project_number += 1
            project = {
                "project_id": project_id,
                "tile": coord,
                "building": building,
                "remaining_days": duration,
                "total_days": duration,
                "started_day": self.state.day_index,
                "cost": cost,
            }
            if building == "ROAD":
                dependency = next((p["project_id"] for p in country.projects if p["building"] == "ROAD" and hex_distance(coord, tuple(p["tile"])) == 1), None)
                project["depends_on"] = dependency
            country.projects.append(project)
            from core.construction import refresh_queue_statuses
            refresh_queue_statuses(self.state, country)
            self.state.record(
                "construction_started",
                country_id=actor,
                project_id=project_id,
                tile=action["tile"],
                building=building,
                cost=cost,
            )
            return {"project_id": project_id, "cost": cost, "duration_days": duration}
        if action_type == "ALLOCATE_WORKERS":
            previous = deepcopy(country.workers)
            country.workers = {
                key: action[key] for key in ("agriculture", "mining", "construction")
            }
            return {"previous": previous, "workers": deepcopy(country.workers)}
        if action_type == "SET_CITY_GOVERNANCE":
            city = next(
                (item for item in country.cities if item.city_id == action["city_id"]),
                None,
            )
            if city is None:
                raise ActionRejected("UNKNOWN_CITY", "城市不存在或不属于本国")
            previous = city.managed_by
            city.managed_by = action["managed_by"]
            self.state.record(
                "city_governance_changed", country_id=actor, city_id=city.city_id,
                previous=previous, managed_by=city.managed_by,
            )
            return {"city_id": city.city_id, "previous": previous, "managed_by": city.managed_by}
        if action_type == "SET_CITY_ZONE":
            city = next(
                (item for item in country.cities if item.city_id == action["city_id"]),
                None,
            )
            if city is None:
                raise ActionRejected("UNKNOWN_CITY", "城市不存在或不属于本国")
            coord = (action["tile"]["col"], action["tile"]["row"])
            if coord not in city.tiles:
                raise ActionRejected("TILE_NOT_IN_CITY", "地块不属于该城市")
            if action["zone"] not in self.state.config["city_zones"]:
                raise ActionRejected("INVALID_PARAMETER", "未知城市分区")
            from core.terrain import is_water
            if action['zone']!='unzoned' and is_water(self.state.world.tile(coord)):
                raise ActionRejected('WATER_TILE','水面不能划设住宅、农田或其他城市分区')
            previous = city.zones.get(coord, "unzoned")
            city.zones[coord] = action["zone"]
            self.state.record(
                "city_zone_changed", country_id=actor, city_id=city.city_id,
                tile=action["tile"], previous=previous, zone=action["zone"],
            )
            return {
                "city_id": city.city_id, "tile": action["tile"],
                "previous": previous, "zone": action["zone"],
            }
        if action_type == "SET_CITY_PLAN":
            city = next(
                (item for item in country.cities if item.city_id == action["city_id"]),
                None,
            )
            if city is None:
                raise ActionRejected("UNKNOWN_CITY", "城市不存在或不属于本国")
            from core.city_plan import apply_city_plan_edits
            try:
                outcome = apply_city_plan_edits(
                    city, country, action["edits"], self.state.world
                )
            except PermissionError as exc:
                raise ActionRejected("INSUFFICIENT_TREASURY", str(exc)) from exc
            except ValueError as exc:
                raise ActionRejected("INVALID_PARAMETER", str(exc)) from exc
            if outcome["changed"]:
                self.state.record(
                    "city_plan_updated",
                    country_id=actor,
                    city_id=city.city_id,
                    changed=len(outcome["changed"]),
                    total_cost=outcome["total_cost"],
                )
            return {
                "city_id": city.city_id,
                "changed": outcome["changed"],
                "total_cost": outcome["total_cost"],
                "treasury": round(country.treasury, 3),
            }
        if action_type == "SET_CITY_FOCUS":
            city = next(
                (item for item in country.cities if item.city_id == action["city_id"]),
                None,
            )
            if city is None:
                raise ActionRejected("UNKNOWN_CITY", "城市不存在或不属于本国")
            if action["focus"] not in self.state.config["city_focuses"]:
                raise ActionRejected("INVALID_PARAMETER", "未知城市发展方针")
            previous = city.focus
            city.focus = action["focus"]
            self.state.record(
                "city_focus_changed", country_id=actor, city_id=city.city_id,
                previous=previous, focus=city.focus,
            )
            return {"city_id": city.city_id, "previous": previous, "focus": city.focus}
        if action_type == "SET_CITY_BUDGET":
            city = next(
                (item for item in country.cities if item.city_id == action["city_id"]),
                None,
            )
            if city is None:
                raise ActionRejected("UNKNOWN_CITY", "城市不存在或不属于本国")
            if action["budget"] not in self.state.config["city_budgets"]:
                raise ActionRejected("INVALID_PARAMETER", "未知城市预算档位")
            previous = city.budget
            city.budget = action["budget"]
            self.state.record(
                "city_budget_changed", country_id=actor, city_id=city.city_id,
                previous=previous, budget=city.budget,
            )
            return {"city_id": city.city_id, "previous": previous, "budget": city.budget}
        if action_type == "SET_TAX":
            previous = country.tax_rate
            country.tax_rate = action["rate"]
            return {"previous_rate": previous, "rate": country.tax_rate}
        if action_type == "SET_RESEARCH":
            from core.technology import select, legacy_target
            node = action.get("node")
            if node is None:
                node = legacy_target(country, self.state.config, action["field"])
                if node is None:
                    raise ActionRejected("RESEARCH_MAXED", "该研究领域已达到当前上限")
            result = select(country, self.state.config, node)
            if "field" in action:
                country.research_field = action["field"]
                result["field"] = action["field"]
            return result

        if action_type == "DIPLOMACY":
            operation = action["operation"]
            if operation == "GIFT":
                return self.diplomacy.gift(actor, action)
            if operation == "PROPOSE_PACT":
                return self.diplomacy.propose_pact(actor, action)
            if operation == "DECLARE_WAR":
                return self.diplomacy.declare_war(actor, action["target"])
            if operation == "PROPOSE_PEACE":
                return self.diplomacy.propose_peace(actor, action["target"])
            if operation == "REVOKE_PACT":
                return self.diplomacy.revoke_pact(actor, action["proposal_id"])
            return self.diplomacy.respond_pact(actor, action)
        if action_type == "MILITARY":
            operation = action["operation"]
            if operation == "RECRUIT":
                return self.military.recruit(
                    actor, action["unit"], action["strength"], action.get("army_id")
                )
            if operation == "MARCH":
                return self.military.march(
                    actor, (action["tile"]["col"], action["tile"]["row"]), action.get("army_id")
                )
            if operation == "SET_RECRUITING":
                return self.military.set_recruiting(actor, action.get("army_id"), action["recruiting"])
            if operation == "SET_RECRUIT_UNIT":
                return self.military.set_recruit_unit(actor, action.get("army_id"), action["unit"])
            objective = action.get("tile")
            return self.military.attack(
                actor, action["target"], action.get("army_id"),
                None if objective is None else (objective["col"], objective["row"]),
            )
        if action_type == "SET_POLICY":
            policy_id = action["priority"]
            policy_spec = self.state.config["policies"][policy_id]
            required_tech = policy_spec.get("required_tech")
            if required_tech and required_tech not in getattr(country, "known_techs", ()):
                tech_name = self.state.config.get("research_tree", {}).get(required_tech, {}).get("name", required_tech)
                raise ActionRejected(
                    "TECHNOLOGY_REQUIRED",
                    f"{policy_spec.get('label', policy_id)} 需研究「{tech_name}」",
                )
            previous = country.policy
            country.policy = policy_id
            return {"previous_policy": previous, "policy": country.policy}
        if action_type == "TRADE":
            if action["operation"] == "PROPOSE":
                return self.diplomacy.propose(actor, action)
            return self.diplomacy.respond(actor, action)
        raise ActionRejected("UNKNOWN_ACTION", "动作未实现")

    def step_day(self, force: bool = False) -> bool:
        if self.clock.paused and not force:
            return False
        from core import situations
        situations.begin_day(self.state)
        situation_replans = situations.replan_due(self.state)
        self.diplomacy.expire_due()
        self.diplomacy.expire_proposals()
        interval = self.state.config["planning_interval_days"]
        monthly_batch=getattr(self,'_monthly_batch',False)
        monthly_first=getattr(self,'_monthly_first',False)
        if monthly_first or (not monthly_batch and self.state.day_index % interval == 0):
            if self.planner is not None:
                self.planner.plan(self)
            if self.enable_city_manager:
                self.city_manager.plan(self)
        elif self.planner is not None and not monthly_batch:
            # A council held every 90 days cannot answer a 17-day blockade, so the realms the
            # alert is about sit down today; everyone else keeps the ordinary rhythm.
            alarmed = self.military.alarm_watch() | situation_replans
            if alarmed:
                self.planner.plan(self, only=alarmed)
        if self.enable_frontier_ai and (not monthly_batch or monthly_first):
            self._expand_frontiers()
        current_weather = self.state.weather.sample(self.state.day_index)
        self.state.weather.observe_day(
            current_weather["rain"], current_weather["temperature"]
        )
        self.economy.settle_all(current_weather)
        self.military.tribute_daily()
        self.military.march_daily()
        self.military.siege_daily()
        self.military.upkeep_daily()
        self.construction.advance_all()
        self.military.barracks_daily()
        from core.secession import update_provincial_unrest
        secession_candidates = update_provincial_unrest(self.state)
        if self.enable_frontier_ai and (not monthly_batch or monthly_first):
            for cand in secession_candidates:
                self.apply_action(
                    cand["parent_id"],
                    {"type": "TRIGGER_SECESSION", "city_id": cand["city_id"]},
                )
        from core.society import era_info
        for country in self.state.countries.values():
            before_era = era_info(
                self.state.config,
                min(country.technology.values(), default=1),
                self.state.start_era_index,
                country.known_techs,
            )
            self.economy.advance_research(country)
            after_era = era_info(
                self.state.config,
                min(country.technology.values(), default=1),
                self.state.start_era_index,
                country.known_techs,
            )
            if after_era["index"] > before_era["index"]:
                self.state.record(
                    "era_advanced",
                    country_id=country.country_id,
                    era_index=after_era["index"],
                    era_id=after_era.get("id", ""),
                    era_name=after_era["name"],
                    era_short=after_era["short"],
                )
        if self.state.weather.is_month_end(self.state.day_index):
            monthly = self.state.weather.complete_month(self.state.day_index)
            self.state.record("weather_month", **monthly)
            self._apply_hazards(monthly)
            from core.urban_links import update_city_plagues_monthly
            update_city_plagues_monthly(self.state, self.economy.logistics)
            self.economy.update_city_services_monthly()
            self.economy.update_city_livability_monthly()
            self.economy.grow_population_monthly()
            self.economy.update_stability_monthly()
            self.military.update_monthly()
            self.economy.apply_social_events()
        from core.logistics import reconcile_stocks
        for country in self.state.countries.values():
            reconcile_stocks(country, self.state.config)
        self.state.day_index += 1
        situations.finish_day(self.state)
        return True

    def step_month(self, force: bool = False) -> bool:
        if self.clock.paused and not force:return False
        from core import monthly
        monthly.enable(self.state)
        period=monthly.begin_period(self.state)
        state=self.state
        listeners=state._listeners
        logs={key:(getattr(state,key),len(getattr(state,key))) for key in ('event_log','action_log')}
        memo={id(state.world):state.world,id(state.config):state.config}
        checkpoint={key:deepcopy(value,memo) for key,value in state.__dict__.items()
                    if key not in {'world','config','_listeners','event_log','action_log'}}
        buffered=[];state._listeners=[buffered.append]
        self._monthly_batch=True
        try:
            self.state.record('monthly_period_started',end_day=period['end_day'])
            while self.state.day_index<period['end_day']:
                self._monthly_first=self.state.day_index==period['start_day']
                self.step_day(force=True)
                monthly.collect(self.state,period)
            monthly.finish_period(self.state,period)
        except BaseException:
            for key,value in checkpoint.items():setattr(state,key,value)
            for key,(entries,length) in logs.items():
                del entries[length:];setattr(state,key,entries)
            raise
        finally:
            self._monthly_batch=False;self._monthly_first=False
            state._listeners=listeners
        for event in buffered:
            for listener in listeners:listener(event)
        return True

    def _expand_frontiers(self) -> None:
        """Natural city border growth + AI frontier outpost expansion."""
        from core.frontier import choose_border_growth, choose_frontier, frontier_ready

        # 1. Civ-6 style natural city border growth every 90 days (quarterly) for all realms
        if self.state.day_index >= 90 and self.state.day_index % 90 == 0:
            for country in list(self.state.countries.values()):
                growth = choose_border_growth(self.state, country)
                if growth is None:
                    continue
                city_id, coord = growth
                self.apply_action(
                    country.country_id,
                    {"type": "CLAIM_BORDER", "city_id": city_id, "tile": {"col": coord[0], "row": coord[1]}},
                )

        # 2. AI frontier outpost settlement
        expansion = self.state.config["expansion"]
        interval = int(expansion.get("ai_interval_days", 120))
        reserve = float(expansion.get("ai_treasury_reserve", 20.0))
        player_countries = getattr(self.planner, "controlled_by_player", set()) or set()
        for country in self.state.countries.values():
            if country.country_id in player_countries:
                continue
            if not frontier_ready(self.state, country, interval, reserve):
                continue
            target = choose_frontier(self.state, country)
            if target is None:
                continue
            from core.frontier import evaluate_settle_site
            site = evaluate_settle_site(self.state, country, target, force=False)
            if site["hard_blocked"] or site["requires_force"]:
                continue
            if len(country.cities) >= 2 and site["min_city_distance"] is not None and site["min_city_distance"] < 4:
                continue
            if country.treasury < float(site["total_cost"]) + reserve:
                continue
            result = self.apply_action(
                country.country_id,
                {"type": "SETTLE", "tile": {"col": target[0], "row": target[1]}},
            )
            if result.accepted:
                self.state.record(
                    "ai_frontier_expansion",
                    country_id=country.country_id,
                    tile={"col": target[0], "row": target[1]},
                    outposts=len(country.outposts),
                )

    def _apply_hazards(self, monthly: dict[str, Any]) -> None:
        weather_config = self.state.config["weather"]
        for country_id, summary in monthly["countries"].items():
            country = self.state.countries.get(country_id)
            if country is None:
                # A realm taken at its capital still gets weather over its soil, but there is
                # no treasury left to burn and no granary left to empty.
                continue
            capital_coord = self.state.capital_center(country_id)
            if capital_coord is None:
                continue
            tile = self.state.world.tile(capital_coord)
            rain_ratio = summary["rain_anomaly_ratio"]
            specifications = (
                ("flood", weather_config["flood_monthly_rate"], max(0.0, rain_ratio - 0.85)),
                ("drought", weather_config["drought_monthly_rate"], max(0.0, 1.05 - rain_ratio)),
            )
            for hazard_type, rate, intensity in specifications:
                exposure = float(tile["hazards"][hazard_type])
                chance = min(0.95, rate * exposure * intensity)
                if chance <= 0.0 or self.state.weather.random() >= chance:
                    continue
                severity = self.state.weather.uniform(0.15, 0.85)
                loss = country.food * severity * weather_config["maximum_food_loss_fraction"]
                country.food = max(0.0, country.food - loss)
                self.state.record(
                    "hazard_impact",
                    country_id=country_id,
                    hazard_type=hazard_type,
                    severity=round(severity, 6),
                    exposure_index=exposure,
                    rain_anomaly_ratio=rain_ratio,
                    sampling_probability=round(chance, 8),
                    food_loss=round(loss, 6),
                    food_remaining=round(country.food, 6),
                    note="概率为游戏参数；暴露指数不是年发生概率",
                )
