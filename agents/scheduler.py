"""Synchronous planning with isolated per-country observations."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any

from agents.heuristic import HeuristicAgent
from core.monthly import calendar as monthly_calendar, economy_view as monthly_economy_view
from core.terrain import is_water, river_bank
from core.actions import PUBLIC_ACTIONS
from core.construction import Construction
from core.content import field_cap
from core.access import PACT_SPECS
from core.military import Military
from core.road import road_permit
from core.technology import snapshot as research_snapshot
from core.society import (
    city_static_metrics,
    city_tier,
    food_capacity,
    housing_capacity,
    specialization,
)
from core.state import (
    army_payload,
    barracks_reports,
    diplomacy_ledger,
    recruit_options,
    relation_key,
    siege_ledger,
    tribute_payload,
)


def _campaign_options(state, country) -> dict[str, dict[str, Any]]:
    """Attack orders the armies could be given, priced by the settlement's own rules.

    The observation asks `core.military` instead of running a second hop-count model, so
    the days an agent plans with are the days the engine will actually take. Every realm
    is priced, not only the ones already at war: reachability is a reason to declare one.
    """
    if country.army_strength <= 0:
        return {}
    return Military(state).strike_options(
        country.country_id,
        [other for other in state.countries if other != country.country_id],
    )


def _threat_alerts(state, country_id: str) -> list[dict[str, Any]]:
    """Which enemy columns are walking onto our own soil, and the day each arrives.

    The alert is the settlement's own clock: `incoming_threats` reads the march orders
    `march_daily` is paying down, so a column that turns around or has its corridor taken
    stops being a threat the same day, and one that is quoted at 4 days fights on the 4th.
    `relief` is the only number a defender cannot read off the attacker's route, and it is
    what turns an alert into an order — so this is the one caller that pays for the search,
    and pays it only for the realm being asked.
    """
    return Military(state).incoming_threats(
        with_relief=True, only_victim=country_id
    ).get(country_id, [])


def build_observation(state, country_id: str) -> dict[str, Any]:
    country = state.countries[country_id]
    incoming = [
        trade for trade in state.trades.values()
        if trade["target"] == country_id and trade["status"] == "PENDING"
    ]
    outgoing = [
        trade for trade in state.trades.values()
        if trade["sender"] == country_id and trade["status"] == "PENDING"
    ]
    feedback = [
        entry["result"] for entry in state.action_log
        if entry["result"]["actor"] == country_id
    ][-8:]
    recent_events = [
        event for event in state.event_log
        if event.get("country_id") == country_id
        and event["type"] not in {"economy_daily", "action_result"}
    ][-10:]
    tiles = []
    from core.road import road_connection_status
    road_cells = {
        (int(cell["tile"]["col"]), int(cell["tile"]["row"]))
        for cell in state.world.road_cells()
    }
    for coord in country.tiles:
        tile = state.world.tile(coord)
        project = Construction.project_for_tile(country, coord)
        road_connected, road_denied, _ = road_connection_status(state, country, coord)
        tiles.append({
            "col": coord[0], "row": coord[1], "biome": tile["biome"],
            "elevation_m": tile["elevation_m"], "river": tile["river"],
            "water": is_water(tile), "river_bank": river_bank(state.world,coord),
            "annual_precip_mm": tile["annual_precip_mm"],
            "building": country.buildings.get(coord),
            "road_cell": coord in road_cells or coord in country.roads,
            "road_permit": road_permit(state, country, coord) is None,
            "road_connected": road_connected,
            "road_denied": road_denied,
            "project": None if project is None else {
                "building": project["building"],
                "remaining_days": round(project["remaining_days"], 3),
            },
        })
    owned = {coord for other in state.countries.values() for coord in other.tiles}
    frontier = []
    frontier_seen = set()
    from core.frontier import evaluate_settle_site
    for coord in country.tiles:
        for neighbor in state.world.neighbors(coord[0], coord[1]):
            if neighbor in owned or neighbor in frontier_seen:
                continue
            frontier_seen.add(neighbor)
            tile = state.world.tile(neighbor)
            if tile["land"] and not tile["river"] and not tile.get("lake"):
                site = evaluate_settle_site(state, country, neighbor, force=False)
                if site["hard_blocked"] or site["requires_force"]:
                    continue
                frontier.append({
                    "col": neighbor[0], "row": neighbor[1],
                    "biome": tile["biome"], "river": tile["river"],
                    "site_score": site["score"],
                    "min_city_distance": site["min_city_distance"],
                    "total_cost": site["total_cost"],
                })
    frontier.sort(
        key=lambda item: (
            1 if (item.get("min_city_distance") or 99) >= 5 else 0,
            float(item.get("site_score", 0.0)),
            -item["row"],
            -item["col"],
        ),
        reverse=True,
    )
    frontier = frontier[:8]
    housing = housing_capacity(country, state.config)
    food_room = food_capacity(country, state.config)
    tier = city_tier(country.population)
    specialty = specialization(country)
    return {
        "country_id": country_id,
        "world_day": state.day_index,
        "date": state.date,
        "country": {
            "population": country.population,
            "calendar": monthly_calendar(state),
            **({'monthly_economy':monthly_economy_view(state,country)} if state.time_unit=='month' else {}),
            "food": country.food,
            "treasury": country.treasury,
            "tax_rate": country.tax_rate,
            "workers": country.workers,
            "research": research_snapshot(country, state.config),
            "roads": [list(p) for p in sorted(country.roads)],
            "research_field": country.research_field,
            "research_progress": country.research_progress,
            "technology": country.technology,
            "policy": country.policy,
            "buildings": {f"{c[0]},{c[1]}": b for c, b in country.buildings.items()},
            "projects": Construction.describe(country),
            "active_situations": [
                {"id": item["id"], "name": item["name"], "preset_id": item["preset_id"], "target": item["country_id"],
                 "remaining_days": max(0, item["end_day"] - state.day_index), "intensity": item["intensity"]}
                for item in state.situations.values()
                if item["status"] == "active" and country_id in item["participants"]
            ],
            "contacts": country.contacts,
            "last_economy": country.last_economy,
            "shortage_days_total": country.shortage_days_total,
            "stability": round(country.stability, 2),
            "personality": country.personality,
            "historical_memory": __import__("core.memory", fromlist=["compact_memory_context"]).compact_memory_context(country, state.day_index),
            "strategic_intent": deepcopy(country.strategic_intent),
            "housing": housing,
            "food_capacity": food_room,
            "city_tier": tier,
            "specialization": specialty,
            "outposts": len(country.outposts),
            "empire_capacity": __import__("core.frontier", fromlist=["empire_capacity"]).empire_capacity(country, state.config),
            "army_strength": country.army_strength,
            "army_cap": field_cap(country.buildings.values(), state.config),
            "army_units": dict(country.army_units),
            "army_position": list(country.army_position) if country.army_position else None,
            "armies": [army_payload(army, country, state.config) for army in country.armies],
            "barracks": barracks_reports(country, state.config),
            "recruit_options": recruit_options(country, state.config),
            "at_war_with": list(country.at_war_with),
            "war_exhaustion": round(country.war_exhaustion, 2),
            "tribute": tribute_payload(country, state.countries, state.config),
            "cities": [
                {
                    **city_static_metrics(city, country, state.world, state.config),
                    # The blockade the settlement is running against this wall, if any.
                    "siege": siege_ledger(state.countries, country, city, state.config),
                    # Which wall is the seat: its fall is the whole realm, not one more town.
                    "capital": state.is_capital(country, city),
                }
                for city in country.cities
            ],
        },
        "foreign_military": {
            other_id: other.army_strength
            for other_id, other in state.countries.items() if other_id != country_id
        },
        "campaign_options": _campaign_options(state, country),
        "incoming_threats": _threat_alerts(state, country_id),
        "tiles": tiles,
        "frontier_candidates": frontier,
        "known_countries": sorted(state.countries),
        "pending_incoming_trades": incoming,
        "pending_outgoing_trades": outgoing,
        "diplomacy": {
            "pact_specs": PACT_SPECS,
            "relations": {
                other: state.relations.get(relation_key(country_id, other), 0)
                for other in state.countries if other != country_id
            },
            "incoming_pacts": [
                proposal for proposal in state.diplomatic_proposals.values()
                if proposal["target"] == country_id and proposal["status"] == "PENDING"
            ],
            "active_pacts": [
                pact for pact in state.pacts.values()
                if country_id in (pact["sender"], pact["target"])
            ],
            "outgoing_pacts": [
                proposal for proposal in state.diplomatic_proposals.values()
                if proposal["sender"] == country_id and proposal["status"] == "PENDING"
            ],
            "ledger": diplomacy_ledger(
                country_id, state.diplomatic_proposals, state.trades, state.day_index
            ),
        },
        "recent_action_feedback": feedback,
        "recent_events": recent_events,
        "rules": {
            "allowed_actions": sorted(PUBLIC_ACTIONS),
            "game_time_unit": state.time_unit,
            "planning_interval_months": 1,
            "max_actions_per_decision": state.config["max_actions_per_decision"],
            "buildings": state.config["buildings"],
            "units": state.config["units"],
            "military": state.config["military"],
            "movement": state.config["movement"],
            "research_fields": state.config["research_fields"],
            "road_rules": state.config["road_rules"],
            "research_tree": state.config["research_tree"],
            "policies": sorted(state.config["policies"]),
            "policy_specs": state.config["policies"],
            "maximum_tax_rate": state.config["maximum_tax_rate"],
            "expansion": state.config["expansion"],
        },
    }


class AgentScheduler:
    def __init__(self, agents: dict[str, Any] | None = None) -> None:
        self.agents = agents or {}
        self.controlled_by_player: set[str] = set()

    def set_player_country(self, country_id: str | None) -> None:
        """The selected country becomes human-controlled; all others keep their controllers."""
        self.controlled_by_player = set() if country_id is None else {country_id}

    def set_agent(self, country_id: str, agent: Any) -> None:
        self.agents[country_id] = agent

    def _agent_for(self, country_id: str):
        if country_id not in self.agents:
            self.agents[country_id] = HeuristicAgent(country_id)
        return self.agents[country_id]

    async def _decide_safe(self, country_id: str, observation: dict[str, Any]):
        try:
            # Agents are untrusted: never alias live state into their observations.
            decision = await self._agent_for(country_id).decide(deepcopy(observation))
            return country_id, decision, None
        except Exception as exc:  # A controller must never crash the simulation.
            return country_id, {
                "country_id": country_id,
                "world_day": observation["world_day"],
                "actions": [{"type": "NO_OP"}],
                "reason": "Agent failure fallback",
            }, f"{type(exc).__name__}: {exc}"

    def plan(self, engine, only: set[str] | None = None) -> dict[str, list]:
        """One round of counsel. `only` narrows the table to the realms called out by an alarm.

        The engine meets every `planning_interval_days`; `Military.alarm_watch` names the
        realms whose war will not wait that long, and passes their ids here so an invasion
        costs three decisions instead of the whole board's worth.
        """
        observations = {
            country_id: build_observation(engine.state, country_id)
            for country_id in engine.state.countries
            if country_id not in self.controlled_by_player
            and (only is None or country_id in only)
        }
        if not observations:
            return {}
        if engine.state.time_unit=='month':
            from core.monthly import decorate
            observations={cid:decorate(value,engine.state) for cid,value in observations.items()}
        async def gather_decisions():
            return await asyncio.gather(*[
                self._decide_safe(country_id, observation)
                for country_id, observation in observations.items()
            ])
        decisions = asyncio.run(gather_decisions())
        results = {}
        for country_id, decision, error in decisions:
            agent = self._agent_for(country_id)
            drain_usage = getattr(agent, "drain_usage_events", None)
            if drain_usage is not None:
                for usage_event in drain_usage():
                    engine.state.record("llm_call", country_id=country_id, **usage_event)
            if error is not None:
                engine.state.record("agent_fallback", country_id=country_id, error=error)
            elif agent.__class__.__name__ == "OpenAICompatibleAgent":
                # Preserve the actual model action response, never the API key or request headers.
                engine.state.record("llm_decision", country_id=country_id, decision=decision)
                if (
                    decision.get("country_id") == country_id
                    and decision.get("world_day") == engine.state.day_index
                ):
                    raw_diary = decision.get("diary")
                    diary = raw_diary if isinstance(raw_diary, dict) else {}
                    text = str(diary.get("text") or decision.get("reason") or "").strip()
                    if text:
                        settings = getattr(agent, "settings", None)
                        engine.state.record(
                            "llm_diary",
                            country_id=country_id,
                            title=str(diary.get("title") or "决策记录")[:40],
                            mood=str(diary.get("mood") or "未说明")[:16],
                            text=text[:1600],
                            reason=str(decision.get("reason") or "")[:1000],
                            actions=decision.get("actions", [])[:4],
                            provider=getattr(settings, "provider", None),
                            model=getattr(settings, "model", None),
                            synthetic=not bool(raw_diary),
                        )
            results[country_id] = engine.apply_decision(country_id, decision)
        return results
