"""Delegable AI city managers. They only touch cities explicitly marked as delegated."""
from __future__ import annotations

from collections import Counter

from core.ai_rng import seeded_rng, weighted_top_pick
from core.city_plan import plan_ai_step
from core.society import city_housing
from core.terrain import is_water


class CityManager:
    FOCUS_BY_COUNTRY = {
        "ELAR": "growth",
        "SAHAR": "growth",
        "MARIS": "commerce",
        "VAYR": "industry",
    }
    FOCUS_BY_ARCHETYPE = {
        "river_valley": "growth",
        "semiarid": "growth",
        "maritime": "commerce",
        "highland": "industry",
    }
    FOCUS_ZONE = {"growth": "farm", "industry": "industry", "commerce": "commerce"}

    def __init__(self, state) -> None:
        self.state = state

    def plan(self, engine) -> None:
        for country in self.state.countries.values():
            polity = self.state.world.polities.get(country.country_id, {})
            national_focus = self.FOCUS_BY_COUNTRY.get(
                country.country_id,
                self.FOCUS_BY_ARCHETYPE.get(polity.get("type"), "balanced"),
            )
            for city in country.cities:
                if city.managed_by != "ai":
                    continue
                self_sufficiency = (
                    city.food_output / city.food_need if city.food_need > 1e-9 else 1.0
                )
                food_pressed = self_sufficiency < 0.95
                health_pressed = city.health < self.state.config["city_services"][
                    "low_threshold"
                ]
                personality = getattr(country, "personality", "neutral")
                day_index = int(getattr(self.state, "day_index", 0))
                if food_pressed:
                    desired_focus = "growth"
                elif personality == "aggressive":
                    desired_focus = "industry"
                elif day_index >= 180 and not health_pressed and self_sufficiency >= 1.12:
                    rng = seeded_rng("city_focus", city.city_id, day_index // 180)
                    focus_pool = [
                        (10.0, national_focus),
                        (6.5, "commerce"),
                        (6.0, "industry" if personality != "conservative" else "growth"),
                        (5.0, "balanced"),
                    ]
                    desired_focus = weighted_top_pick(focus_pool, rng, top_k=3, margin=5.5, temperature=3.0)
                else:
                    desired_focus = national_focus
                if desired_focus != "balanced" and city.focus != desired_focus:
                    engine.apply_action(country.country_id, {
                        "type": "SET_CITY_FOCUS",
                        "city_id": city.city_id,
                        "focus": desired_focus,
                    })
                desired_budget = self._desired_budget(country, city, personality)
                if city.budget != desired_budget:
                    engine.apply_action(country.country_id, {
                        "type": "SET_CITY_BUDGET",
                        "city_id": city.city_id,
                        "budget": desired_budget,
                    })
                desired_zone = self._desired_zone(
                    country, city, desired_focus, food_pressed, health_pressed
                )
                if desired_zone is not None:
                    zone_counts = Counter(city.zones.values())
                    target_count = max(1, len(city.tiles) // 6)
                    if desired_zone == "farm" and food_pressed:
                        target_count = max(target_count, len(city.tiles) // 4)
                    # Guardrail: stop overwriting hexes once the city already hit its target mix
                    need_hex_zone = zone_counts.get(desired_zone, 0) < target_count or (
                        desired_zone == "residential" and health_pressed and zone_counts.get("industry", 0) > 0
                    )
                    candidates = [
                        coord for coord in city.tiles
                        if coord != city.center and city.zones.get(coord) != desired_zone
                        and not is_water(self.state.world.tile(coord))
                    ] if need_hex_zone else []
                    if desired_zone == "residential" and health_pressed:
                        industry_candidates = [
                            coord for coord in candidates
                            if city.zones.get(coord) == "industry"
                        ]
                        if industry_candidates:
                            candidates = industry_candidates
                    if candidates:
                        z_rng = seeded_rng("city_hex_zone", city.city_id, day_index // 30, desired_zone)
                        scored = [
                            (
                                sum(
                                    2.0 for neighbor in self.state.world.neighbors(*coord)
                                    if city.zones.get(neighbor) == desired_zone
                                ) - 0.5 * (abs(coord[0] - city.center[0]) + abs(coord[1] - city.center[1])),
                                coord,
                            )
                            for coord in candidates
                        ]
                        target = weighted_top_pick(scored, z_rng, top_k=3, margin=2.5, temperature=1.8)
                        engine.apply_action(country.country_id, {
                            "type": "SET_CITY_ZONE",
                            "city_id": city.city_id,
                            "tile": {"col": target[0], "row": target[1]},
                            "zone": desired_zone,
                        })
                plan_edits = plan_ai_step(city, country, self.state.world, day_index)
                if plan_edits:
                    engine.apply_action(country.country_id, {
                        "type": "SET_CITY_PLAN",
                        "city_id": city.city_id,
                        "edits": plan_edits,
                    })

    def _desired_budget(self, country, city, personality: str = "neutral") -> str:
        low_service = min(city.security, city.health) < self.state.config[
            "city_services"
        ]["low_threshold"]
        at_war = bool(getattr(country, "at_war_with", ()))
        # Guardrail: wartime treasury protection (still allow investment if livability is critically low)
        if at_war and country.treasury < 25 and city.livability >= 45:
            return "austerity" if (country.treasury < 12 and city.local_net < 0) else "balanced"
        if personality == "aggressive":
            if low_service and country.treasury >= 10:
                return "investment"
            if city.livability < 58 and country.treasury >= 15:
                return "investment"
            return "balanced" if country.treasury >= 8 else "austerity"
        if country.treasury < 10 and city.local_net < 0:
            return "austerity"
        if low_service and country.treasury >= 15:
            return "investment"
        if city.livability < 55 and country.treasury >= 25:
            return "investment"
        return "balanced"

    def _desired_zone(
        self,
        country,
        city,
        focus: str,
        food_pressed: bool = False,
        health_pressed: bool = False,
    ) -> str | None:
        housing = city_housing(city, country, self.state.config)
        crowded = city.population / 1000.0 >= housing - 2
        zone_counts = Counter(city.zones.values())
        if food_pressed:
            farm_target = max(1, len(city.tiles) // 4)
            if zone_counts.get("farm", 0) < farm_target:
                return "farm"
        residential = zone_counts.get("residential", 0)
        if health_pressed and residential < max(1, len(city.tiles) // 6):
            return "residential"
        if crowded and residential < max(1, len(city.tiles) // 6):
            return "residential"
        return self.FOCUS_ZONE.get(focus)
