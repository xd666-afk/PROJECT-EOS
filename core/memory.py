"""Structured historical memory tags and personality evolution for countries."""
from __future__ import annotations

from typing import Any

MEMORY_SPECS: dict[str, dict[str, Any]] = {
    "blood_feud": {
        "label": "世仇·夺城失地",
        "relation_bias": -25.0,
        "war_propensity_delta": 0.35,
        "decay_days": 3650,
        "personality_axis": "aggressive",
    },
    "war_aggressor": {
        "label": "宿敌·悍然宣战",
        "relation_bias": -15.0,
        "war_propensity_delta": 0.20,
        "decay_days": 1825,
        "personality_axis": "aggressive",
    },
    "treaty_breaker": {
        "label": "背信·撕毁条约",
        "relation_bias": -20.0,
        "war_propensity_delta": 0.25,
        "decay_days": 1825,
        "personality_axis": "conservative",
    },
    "aid_gratitude": {
        "label": "救济之恩",
        "relation_bias": 12.0,
        "war_propensity_delta": -0.25,
        "decay_days": 1460,
        "personality_axis": "conservative",
    },
    "long_ally": {
        "label": "传统盟友",
        "relation_bias": 15.0,
        "war_propensity_delta": -0.30,
        "decay_days": 1825,
        "personality_axis": "conservative",
    },
    "famine_trauma": {
        "label": "饥馑创伤",
        "relation_bias": 0.0,
        "war_propensity_delta": -0.15,
        "decay_days": 1460,
        "personality_axis": "conservative",
    },
    "imperial_triumph": {
        "label": "开疆拓土",
        "relation_bias": 0.0,
        "war_propensity_delta": 0.15,
        "decay_days": 1825,
        "personality_axis": "aggressive",
    },
}

MAX_MEMORY_ENTRIES = 32


def record_memory(
    country: Any,
    tag: str,
    *,
    day: int,
    other: str | None = None,
    summary: str = "",
    weight: float = 1.0,
) -> dict[str, Any]:
    """Record or refresh a structured historical memory tag on `country`."""
    spec = MEMORY_SPECS.get(tag)
    if spec is None:
        raise ValueError(f"unknown memory tag: {tag!r}")
    memories: list[dict[str, Any]] = getattr(country, "memory", None)
    if memories is None:
        country.memory = []
        memories = country.memory
    entry = {
        "tag": tag,
        "label": spec["label"],
        "other": other,
        "day": int(day),
        "weight": round(max(0.1, float(weight)), 3),
        "summary": str(summary or spec["label"])[:160],
    }
    # Merge identical recent tag+other within a generous window (handles 31-day months cleanly)
    merge_window = 180 if tag in {"aid_gratitude", "long_ally"} else 90
    for existing in reversed(memories):
        if existing.get("tag") == tag and existing.get("other") == other and abs(int(day) - int(existing.get("day", 0))) <= merge_window:
            existing["day"] = int(day)
            existing["weight"] = round(min(3.0, float(existing.get("weight", 1.0)) + 0.5 * float(weight)), 3)
            if summary:
                existing["summary"] = entry["summary"]
            return existing
    memories.append(entry)
    if len(memories) > MAX_MEMORY_ENTRIES:
        memories.sort(key=lambda item: (int(item.get("day", 0)), float(item.get("weight", 1.0))))
        del memories[:-MAX_MEMORY_ENTRIES]
    return entry


def _decay_factor(entry: dict[str, Any], current_day: int) -> float:
    spec = MEMORY_SPECS.get(entry.get("tag", ""))
    if spec is None:
        return 0.0
    age = max(0, int(current_day) - int(entry.get("day", 0)))
    decay_days = max(1, int(spec["decay_days"]))
    if age >= decay_days:
        return 0.0
    return max(0.0, 1.0 - age / decay_days) * float(entry.get("weight", 1.0))


def bilateral_memory_modifiers(country: Any, other_id: str, current_day: int) -> dict[str, Any]:
    """Compute decayed diplomatic affinity & war propensity modifiers toward `other_id`."""
    relation_bias = 0.0
    war_propensity_delta = 0.0
    tags: list[str] = []
    for entry in getattr(country, "memory", ()):
        other = entry.get("other")
        if other is not None and other != other_id:
            continue
        strength = _decay_factor(entry, current_day)
        if strength <= 1e-6:
            continue
        spec = MEMORY_SPECS[entry["tag"]]
        if other == other_id:
            relation_bias += float(spec["relation_bias"]) * strength
            war_propensity_delta += float(spec["war_propensity_delta"]) * strength
            if entry["tag"] not in tags:
                tags.append(entry["tag"])
        else:
            # Self-memories (famine_trauma, imperial_triumph) lightly adjust general war propensity
            war_propensity_delta += float(spec["war_propensity_delta"]) * strength * 0.5
    return {
        "relation_bias": round(max(-60.0, min(60.0, relation_bias)), 3),
        "war_propensity_delta": round(max(-0.75, min(0.75, war_propensity_delta)), 4),
        "tags": tags,
    }


def evolve_personality(country: Any, current_day: int) -> tuple[str, bool]:
    """Deterministically evolve country personality from accumulated historical memory.

    Returns (new_personality, changed).
    """
    from agents.personality import normalize_personality

    current = normalize_personality(getattr(country, "personality", "neutral"))
    aggression_score = 0.0
    caution_score = 0.0
    for entry in getattr(country, "memory", ()):
        strength = _decay_factor(entry, current_day)
        if strength <= 1e-6:
            continue
        axis = MEMORY_SPECS[entry["tag"]]["personality_axis"]
        # Only traumatic/landmark memories (feuds, triumphs, famines, treaty breaches) strongly shift personality;
        # routine gifts/pacts exert gentle drift so warlords do not flip to pacifist from a single treaty.
        drift_scale = 0.2 if entry["tag"] in {"aid_gratitude", "long_ally"} else 1.0
        if axis == "aggressive":
            aggression_score += strength * drift_scale
        elif axis == "conservative":
            caution_score += strength * drift_scale

    net = aggression_score - caution_score
    target = current
    if net >= 2.2:
        target = "aggressive"
    elif net <= -2.2:
        target = "conservative"
    elif -0.8 <= net <= 0.8 and (aggression_score + caution_score) >= 3.0:
        target = "neutral"

    changed = target != current
    if changed:
        country.personality = target
    return target, changed


def compact_memory_context(country: Any, current_day: int, limit: int = 8) -> list[dict[str, Any]]:
    """Compact list of active historical memories for LLM prompts and observations."""
    active: list[tuple[float, dict[str, Any]]] = []
    for entry in getattr(country, "memory", ()):
        strength = _decay_factor(entry, current_day)
        if strength <= 0.05:
            continue
        active.append((
            strength,
            {
                "tag": entry["tag"],
                "label": entry.get("label", MEMORY_SPECS[entry["tag"]]["label"]),
                "other": entry.get("other"),
                "day": int(entry.get("day", 0)),
                "strength": round(strength, 2),
                "summary": entry.get("summary", ""),
            },
        ))
    active.sort(key=lambda pair: (-pair[0], -pair[1]["day"]))
    return [item for _, item in active[:limit]]
