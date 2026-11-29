"""Unified population, military manpower, civilian workforce, and facility staffing ledger."""
from __future__ import annotations

import math
from typing import Any

DEFAULT_LABOR_CONFIG: dict[str, Any] = {
    "workforce_ratio": 0.55,
    "manpower_per_strength": 250,
    "max_mobilization_ratio": 0.75,
    "min_staffing_factor": 0.35,
    "construction_jobs_per_active_project": 400,
    "building_jobs": {
        "FARM": 500,
        "IRRIGATION": 600,
        "GRANARY": 300,
        "GREAT_GRANARY": 600,
        "MINE": 700,
        "WORKSHOP": 650,
        "GREAT_FORGE": 900,
        "MARKET": 400,
        "LIBRARY": 350,
        "ACADEMY": 350,
        "TEMPLE": 250,
        "BARRACKS": 300,
        "WALL": 250,
        "CITY_WALLS": 250,
    },
    "sector_buildings": {
        "agriculture": ["FARM", "IRRIGATION", "GRANARY", "GREAT_GRANARY"],
        "mining": ["MINE", "WORKSHOP", "GREAT_FORGE"],
    },
}


def labor_settings(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.get("labor") or {}
    merged = {
        **DEFAULT_LABOR_CONFIG,
        **{k: v for k, v in raw.items() if k not in {"building_jobs", "sector_buildings"}},
    }
    merged["building_jobs"] = {
        **DEFAULT_LABOR_CONFIG["building_jobs"],
        **(raw.get("building_jobs") or {}),
    }
    merged["sector_buildings"] = {
        **DEFAULT_LABOR_CONFIG["sector_buildings"],
        **(raw.get("sector_buildings") or {}),
    }
    return merged


def sector_required_jobs(country: Any, config: dict[str, Any], sector: str) -> int:
    settings = labor_settings(config)
    if sector == "construction":
        per_project = int(settings.get("construction_jobs_per_active_project", 400))
        active_count = sum(
            1 for project in getattr(country, "projects", ())
            if project.get("status", "active") == "active"
        )
        return max(0, active_count * per_project)
    jobs_table = settings["building_jobs"]
    tracked = set(settings["sector_buildings"].get(sector, ()))
    total = 0
    for building in getattr(country, "buildings", {}).values():
        if building in tracked:
            total += int(jobs_table.get(building, 0))
    return total


def labor_snapshot(country: Any, config: dict[str, Any]) -> dict[str, Any]:
    """Compute transparent manpower, civilian labor allocation, and facility staffing."""
    from core.technology import bonus

    settings = labor_settings(config)
    population = max(0, int(getattr(country, "population", 0)))
    workforce_ratio = float(settings["workforce_ratio"])
    manpower_per_strength = max(1, int(settings["manpower_per_strength"]))
    max_mobilization_ratio = float(settings["max_mobilization_ratio"])
    min_staffing = float(settings["min_staffing_factor"])

    total_workforce = int(math.floor(population * workforce_ratio))
    military_manpower = max(0, int(getattr(country, "army_strength", 0)) * manpower_per_strength)
    available_civil_labor = max(0, total_workforce - military_manpower)
    max_military_manpower = int(math.floor(total_workforce * max_mobilization_ratio))
    reserve_manpower = max(0, max_military_manpower - military_manpower)
    mobilization_ratio = (military_manpower / total_workforce) if total_workforce > 0 else 0.0
    labor_availability = (available_civil_labor / total_workforce) if total_workforce > 0 else 0.0

    baselines = config.get("workers_baseline") or {
        "agriculture": 0.6,
        "mining": 0.2,
        "construction": 0.2,
    }
    sectors: dict[str, dict[str, Any]] = {}
    for sector in ("agriculture", "mining", "construction"):
        ratio = max(0.0, float(country.workers.get(sector, 0.0)))
        baseline = float(baselines.get(sector, 0.0))
        headcount = int(math.floor(available_civil_labor * ratio))
        required_jobs = sector_required_jobs(country, config, sector)
        if required_jobs <= 0:
            staffing_factor = 1.0
        elif headcount <= 0:
            staffing_factor = min_staffing
        else:
            staffing_factor = max(min_staffing, min(1.0, headcount / required_jobs))
        tech_productivity = 1.0 + float(bonus(country, config, f"{sector}_productivity"))
        ratio_factor = (ratio / baseline) if baseline > 0 else 1.0
        effective_factor = ratio_factor * labor_availability * staffing_factor * tech_productivity
        sectors[sector] = {
            "ratio": round(ratio, 4),
            "headcount": headcount,
            "required_jobs": required_jobs,
            "staffing_factor": round(staffing_factor, 4),
            "tech_productivity": round(tech_productivity, 4),
            "effective_factor": round(effective_factor, 4),
        }

    return {
        "population": population,
        "workforce_ratio": round(workforce_ratio, 4),
        "total_workforce": total_workforce,
        "manpower_per_strength": manpower_per_strength,
        "military_manpower": military_manpower,
        "available_civil_labor": available_civil_labor,
        "max_military_manpower": max_military_manpower,
        "reserve_manpower": reserve_manpower,
        "max_additional_strength": reserve_manpower // manpower_per_strength,
        "mobilization_ratio": round(mobilization_ratio, 4),
        "max_mobilization_ratio": round(max_mobilization_ratio, 4),
        "labor_availability": round(labor_availability, 4),
        "sectors": sectors,
    }


def sector_labor_factor(country: Any, config: dict[str, Any], sector: str) -> float:
    """Effective labor multiplier used by Economy and Construction."""
    snap = labor_snapshot(country, config)
    return float(snap["sectors"][sector]["effective_factor"])


def manpower_check(country: Any, additional_strength: int, config: dict[str, Any]) -> tuple[str, str] | None:
    """Return (code, reason) if recruiting `additional_strength` exceeds mobilization cap."""
    if additional_strength <= 0:
        return None
    snap = labor_snapshot(country, config)
    needed = int(additional_strength) * int(snap["manpower_per_strength"])
    if snap["military_manpower"] + needed > snap["max_military_manpower"]:
        cur_pct = round(snap["mobilization_ratio"] * 100.0, 1)
        cap_pct = round(snap["max_mobilization_ratio"] * 100.0, 1)
        return (
            "INSUFFICIENT_MANPOWER",
            f"全国适龄人力不足（当前兵员占适龄劳力 {cur_pct}%，上限 {cap_pct}%，可增编 {snap['max_additional_strength']} 支）",
        )
    return None
