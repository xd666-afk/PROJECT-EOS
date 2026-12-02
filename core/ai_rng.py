"""Deterministic seeded variation helpers for rule-based AI and AI city mayors."""
from __future__ import annotations

import hashlib
import math
import random
from typing import Any, Sequence, TypeVar

T = TypeVar("T")


def seeded_rng(*parts: Any) -> random.Random:
    """Return an isolated deterministic RNG from arbitrary seed components."""
    payload = "|".join(str(part) for part in parts)
    digest = hashlib.sha256(payload.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def weighted_top_pick(
    scored: Sequence[tuple[float, T]],
    rng: random.Random,
    *,
    top_k: int = 3,
    margin: float | None = None,
    temperature: float = 1.0,
) -> T:
    """Sample among the top-K safe candidates with softmax weights.

    `margin` acts as a foolproof guardrail: candidates scoring more than `margin`
    below the top score are never eligible to be picked.
    """
    if not scored:
        raise ValueError("weighted_top_pick requires at least one scored candidate")
    ranked = sorted(scored, key=lambda pair: pair[0], reverse=True)
    best_score = float(ranked[0][0])
    pool = []
    for score, item in ranked[: max(1, top_k)]:
        if margin is not None and best_score - float(score) > margin:
            continue
        pool.append((float(score), item))
    if len(pool) == 1:
        return pool[0][1]
    temp = max(float(temperature), 1e-6)
    weights = [math.exp(max(-30.0, (score - best_score) / temp)) for score, _ in pool]
    total = sum(weights)
    if total <= 0.0:
        return pool[0][1]
    pick = rng.random() * total
    acc = 0.0
    for weight, (_, item) in zip(weights, pool):
        acc += weight
        if pick <= acc:
            return item
    return pool[-1][1]
