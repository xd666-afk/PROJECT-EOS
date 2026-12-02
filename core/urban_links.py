"""Micro (9x9 city interior) <-> Macro (logistics, trade routes, war, siege) causal links."""
from __future__ import annotations

from typing import Any

from core.ai_rng import seeded_rng
from core.city_plan import PLAN_CENTER, PLAN_SIZE, ensure_city_plan, evaluate_city_plan


def city_plague_risk(city, country, config: dict[str, Any], world=None) -> float:
    """Compute monthly outbreak risk (0..100) from 9x9 interior pollution, crowding, health & famine."""
    eval_data = evaluate_city_plan(city, world)
    avg_poll = float(eval_data.get("avg_pollution", 0.0))
    counts = eval_data.get("connected_counts") or {}
    clinics = int(counts.get("clinic", 0))
    parks = int(counts.get("park", 0))
    ruins = int((eval_data.get("counts") or {}).get("ruin", 0))

    from core.society import city_housing
    housing = max(1.0, city_housing(city, country, config, world))
    crowding = max(0.0, city.population / 1000.0 - housing)

    risk = 0.0
    if avg_poll >= 14.0:
        risk += (avg_poll - 12.0) * 1.35
    if city.health < 52.0:
        risk += (52.0 - city.health) * 1.45
    if crowding > 0.0:
        risk += min(28.0, crowding * 3.8)
    if city.food_unmet > 1e-6:
        risk += 18.0
    if city.siege:
        risk += 14.0
    if ruins > 0:
        risk += min(18.0, ruins * 4.5)

    # Civic healthcare & parks suppress outbreak risk strongly
    risk -= clinics * 22.0
    risk -= parks * 5.0
    if city.health >= 65.0:
        risk -= (city.health - 65.0) * 0.6
    return round(max(0.0, min(100.0, risk)), 1)


def city_siege_interior_factor(city, world=None) -> float:
    """How the city's 9x9 interior & internal crises modify siege speed (1.0 for normal starter cities)."""
    factor = 1.0
    plan = getattr(city, "plan", None)
    if isinstance(plan, dict):
        eval_data = evaluate_city_plan(city, world)
        watches = int((eval_data.get("connected_counts") or {}).get("watch", 0))
        if watches > 0:
            factor -= min(0.20, watches * 0.08)
    if float(getattr(city, "food_unmet", 0.0)) > 1e-6:
        factor += 0.15
    if int(getattr(city, "plague_days", 0) or 0) > 0:
        factor += 0.15
    if float(getattr(city, "security", 55.0)) < 35.0:
        factor += 0.10
    return round(max(0.75, min(1.40, factor)), 3)


def inflict_war_ruins(
    city,
    world=None,
    *,
    count: int = 1,
    reason: str = "siege",
    day_index: int = 0,
) -> list[dict[str, Any]]:
    """Turn outer-ring built 9x9 blocks into charred 'ruin' tiles during siege or conquest."""
    plan = ensure_city_plan(city, world)
    cells = plan["cells"]
    candidates: list[tuple[float, int, int, str]] = []
    for y in range(PLAN_SIZE):
        for x in range(PLAN_SIZE):
            if (x, y) == PLAN_CENTER:
                continue
            kind = cells[y][x]
            if kind in {"empty", "ruin", "hall", "road"}:
                continue
            dist = abs(x - PLAN_CENTER[0]) + abs(y - PLAN_CENTER[1])
            # Outer blocks get hit first during siege bombardment
            priority = dist * 2.5 + (2.0 if kind in {"farm", "industry", "commerce"} else 0.0)
            candidates.append((priority, x, y, kind))
    if not candidates:
        return []

    rng = seeded_rng("war_ruins", city.city_id, day_index, reason, len(candidates))
    candidates.sort(key=lambda item: (-item[0], item[2], item[1]))
    damaged: list[dict[str, Any]] = []
    pool = list(candidates[: max(count * 3, 4)])
    for _ in range(min(count, len(pool))):
        idx = rng.randrange(len(pool))
        _, x, y, prev_kind = pool.pop(idx)
        cells[y][x] = "ruin"
        damaged.append({"x": x, "y": y, "previous": prev_kind})
    return damaged


def update_city_plagues_monthly(state, logistics) -> None:
    """Monthly micro->macro->micro plague cycle: outbreak from bad 9x9 layout, spread via grain & trade routes."""
    world = state.world
    config = state.config
    day_index = int(state.day_index)

    # Snapshot currently infected cities BEFORE spreading so contagion is one hop per month
    already_infected: list[tuple[Any, Any]] = [
        (country, city)
        for country in state.countries.values()
        for city in country.cities
        if int(getattr(city, "plague_days", 0) or 0) > 0
    ]

    # 1. Advance existing plagues (mortality + clinic-accelerated recovery)
    for country, city in already_infected:
        eval_data = evaluate_city_plan(city, world)
        clinics = int((eval_data.get("connected_counts") or {}).get("clinic", 0))
        mortality_rate = max(0.0025, 0.011 - clinics * 0.0035)
        loss = min(max(0, city.population - 500), max(1, int(round(city.population * mortality_rate))))
        if loss > 0:
            city.population = max(500, city.population - loss)
            country.population = max(sum(c.population for c in country.cities), 0)
        city.unrest = round(min(100.0, float(getattr(city, "unrest", 0.0)) + 2.5), 4)
        recovery_step = 30 + clinics * 15
        city.plague_days = max(0, int(city.plague_days) - recovery_step)
        if city.plague_days == 0:
            state.record(
                "city_plague_ended",
                country_id=country.country_id,
                city_id=city.city_id,
                city_name=city.name,
            )

    # 2. Spread active plagues along real domestic grain supply routes AND active cross-border TRADE pacts
    spread_targets: list[tuple[Any, Any, str, str, str]] = []
    seen_targets: set[str] = {c.city_id for _, c in already_infected}

    for country, source_city in already_infected:
        if source_city.plague_days <= 0:
            continue
        # 2a. Domestic grain supply routes
        city_by_id = {c.city_id: c for c in country.cities}
        for route in logistics.routes(country):
            if route.get("status") != "connected":
                continue
            other_id = (
                route["target"] if route["source"] == source_city.city_id
                else (route["source"] if route["target"] == source_city.city_id else None)
            )
            if not other_id or other_id in seen_targets or other_id not in city_by_id:
                continue
            target_city = city_by_id[other_id]
            target_eval = evaluate_city_plan(target_city, world)
            t_clinics = int((target_eval.get("connected_counts") or {}).get("clinic", 0))
            spread_prob = max(0.05, 0.42 - t_clinics * 0.16 - max(0.0, target_city.health - 55.0) * 0.008)
            rng = seeded_rng("plague_spread_dom", source_city.city_id, target_city.city_id, day_index)
            if rng.random() < spread_prob:
                seen_targets.add(target_city.city_id)
                spread_targets.append((country, target_city, source_city.name, "domestic_supply", country.name))

        # 2b. Cross-border TRADE pacts (trade routes carry disease!)
        for pact in state.pacts.values():
            if pact.get("status") != "ACTIVE" or pact.get("pact") != "TRADE":
                continue
            partner_id = (
                pact["target"] if pact["sender"] == country.country_id
                else (pact["sender"] if pact["target"] == country.country_id else None)
            )
            partner = state.countries.get(partner_id) if partner_id else None
            if not partner or not partner.cities:
                continue
            # Trade enters through the partner's capital / largest trade city
            target_city = max(partner.cities, key=lambda c: c.population)
            if target_city.city_id in seen_targets:
                continue
            target_eval = evaluate_city_plan(target_city, world)
            t_clinics = int((target_eval.get("connected_counts") or {}).get("clinic", 0))
            if t_clinics >= 2 and target_city.health >= 70.0:
                continue
            spread_prob = max(0.04, 0.30 - t_clinics * 0.12 - max(0.0, target_city.health - 55.0) * 0.007)
            rng = seeded_rng("plague_spread_trade", source_city.city_id, target_city.city_id, day_index)
            if rng.random() < spread_prob:
                seen_targets.add(target_city.city_id)
                spread_targets.append((partner, target_city, source_city.name, "trade_route", country.name))

    for target_country, target_city, source_name, channel, source_country_name in spread_targets:
        target_city.plague_days = 60
        state.record(
            "city_plague_spread",
            country_id=target_country.country_id,
            city_id=target_city.city_id,
            city_name=target_city.name,
            from_city=source_name,
            from_country=source_country_name,
            channel=channel,
        )

    # 3. Spontaneous urban outbreaks when a city's 9x9 interior breeds high plague_risk (>= 45)
    for country in state.countries.values():
        for city in country.cities:
            if city.city_id in seen_targets or int(getattr(city, "plague_days", 0) or 0) > 0:
                continue
            risk = city_plague_risk(city, country, config, world)
            if risk < 45.0:
                continue
            prob = min(0.55, (risk - 40.0) / 100.0)
            rng = seeded_rng("plague_outbreak", city.city_id, day_index)
            if rng.random() < prob:
                city.plague_days = 90 if risk >= 70.0 else 60
                seen_targets.add(city.city_id)
                state.record(
                    "city_plague_outbreak",
                    country_id=country.country_id,
                    city_id=city.city_id,
                    city_name=city.name,
                    risk=risk,
                    days=city.plague_days,
                )
