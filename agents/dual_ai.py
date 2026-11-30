"""Fast/Slow Dual-Layer AI architecture: high-frequency Heuristic + event-triggered Slow LLM."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from agents.base import CountryAgent
from agents.heuristic import HeuristicAgent
from agents.llm_adapter import BudgetExceeded, CallBudget, LLMError, LLMSettings, post_chat_completion
from agents.personality import personality_definition

STRATEGIC_INTENTS: dict[str, dict[str, Any]] = {
    "fortify_and_stockpile": {
        "label": "固守积粮",
        "description": "优先粮食储备、农业与防御建设，避免主动宣战",
    },
    "expand_and_conquer": {
        "label": "积极扩张",
        "description": "集中军备与道路建设，对目标国保持军事高压",
    },
    "diplomatic_isolation": {
        "label": "外交孤立",
        "description": "孤立敌对目标国，积极与第三方缔结协定",
    },
    "mercantile_growth": {
        "label": "重商发展",
        "description": "优先贸易、市场、商港与科研，维系和平环境",
    },
    "balanced_governance": {
        "label": "均衡治理",
        "description": "维持粮食、财政、科研与军备的稳健平衡",
    },
}


def detect_high_value_triggers(
    observation: dict[str, Any],
    *,
    last_slow_day: int | None = None,
    cooldown_days: int = 90,
) -> list[str]:
    """Identify high-value historical nodes that justify waking the Slow LLM layer."""
    world_day = int(observation.get("world_day", 0))
    country = observation.get("country") or {}
    diplomacy = observation.get("diplomacy") or {}
    recent_events = observation.get("recent_events") or []

    triggers: list[str] = []

    # 1. Era advancement
    if any(
        event.get("type") == "era_advanced"
        and (last_slow_day is None or int(event.get("day", -1)) > last_slow_day)
        for event in recent_events
    ):
        triggers.append("era_advancement")

    # 2. Active audience situation ("事态")
    if country.get("active_situations"):
        triggers.append("major_situation")

    # 3. Severe crisis: famine / fiscal collapse / stability collapse
    food = float(country.get("food", 100.0))
    treasury = float(country.get("treasury", 100.0))
    stability = float(country.get("stability", 60.0))
    last_econ = country.get("last_economy") or {}
    net_income = float(last_econ.get("treasury_income", 0.0))
    if food < 15.0 or (treasury < 5.0 and net_income < 0.0) or stability < 35.0:
        triggers.append("severe_crisis")

    # 4. Diplomatic threshold crossing: war active, high war exhaustion, or deep hostility (<= -30)
    relations = diplomacy.get("relations") or {}
    at_war = country.get("at_war_with") or []
    war_exhaustion = float(country.get("war_exhaustion", 0.0))
    if at_war or war_exhaustion >= 8.0 or any(float(val) <= -30.0 for val in relations.values()):
        triggers.append("diplomatic_threshold")

    if not triggers:
        return []

    # Respect cooldown unless an era advancement occurs, or a NEW severe crisis hits
    # (do not spam Slow LLM every month when already executing fortify_and_stockpile for an ongoing crisis).
    current_intent = (country.get("strategic_intent") or {}).get("intent")
    new_crisis = "severe_crisis" in triggers and current_intent != "fortify_and_stockpile"
    emergency = "era_advancement" in triggers or new_crisis
    if last_slow_day is not None and (world_day - last_slow_day) < cooldown_days and not emergency:
        return []
    return triggers


def fallback_strategic_intent(
    observation: dict[str, Any],
    triggers: list[str],
) -> dict[str, Any]:
    """Deterministic zero-cost fallback strategic intent when LLM is unavailable or over budget."""
    world_day = int(observation.get("world_day", 0))
    country = observation.get("country") or {}
    diplomacy = observation.get("diplomacy") or {}
    personality = str(country.get("personality", "neutral"))
    at_war = list(country.get("at_war_with") or [])
    relations = diplomacy.get("relations") or {}

    if "severe_crisis" in triggers:
        intent = "fortify_and_stockpile"
        target = None
        statement = "国内面临严峻危机，决定收缩开支、优先积粮与维稳。"
    elif at_war:
        intent = "expand_and_conquer" if personality == "aggressive" else "fortify_and_stockpile"
        target = at_war[0]
        statement = f"面对与 {target} 的战事，确立阶段性战略部署。"
    elif "diplomatic_threshold" in triggers:
        hostile = sorted(relations.items(), key=lambda item: float(item[1]))
        target = hostile[0][0] if hostile and float(hostile[0][1]) <= -30.0 else None
        intent = "expand_and_conquer" if (personality == "aggressive" and target) else "diplomatic_isolation"
        statement = f"外交局势趋紧，对 {target or '周边'} 采取针对性战略姿态。"
    elif "era_advancement" in triggers:
        intent = "mercantile_growth" if personality != "aggressive" else "expand_and_conquer"
        target = None
        statement = "时代更替之际，重新校准国家中长期发展方略。"
    else:
        intent = "balanced_governance"
        target = None
        statement = "根据当前局势保持稳健治理。"

    return {
        "intent": intent,
        "target_country": target,
        "issued_day": world_day,
        "expires_day": world_day + 360,
        "statement": statement,
        "triggers": list(triggers),
        "source": "fallback",
    }


def _validate_slow_intent(
    raw: dict[str, Any],
    observation: dict[str, Any],
    triggers: list[str],
    *,
    source: str = "llm",
) -> dict[str, Any]:
    intent = str(raw.get("intent", "")).strip()
    if intent not in STRATEGIC_INTENTS:
        raise LLMError(f"unsupported strategic intent: {intent!r}")
    world_day = int(observation.get("world_day", 0))
    duration = int(raw.get("duration_days", 360))
    duration = max(90, min(720, duration))
    target = raw.get("target_country")
    known = set((observation.get("diplomacy") or {}).get("relations", {}).keys())
    if target is not None:
        target = str(target)
        if target not in known:
            target = None
    statement = str(raw.get("statement") or STRATEGIC_INTENTS[intent]["description"]).strip()[:240]
    return {
        "intent": intent,
        "target_country": target,
        "issued_day": world_day,
        "expires_day": world_day + duration,
        "statement": statement,
        "triggers": list(triggers),
        "source": source,
    }


class DualLayerAgent(CountryAgent):
    """Fast deterministic HeuristicAgent paired with event-triggered Slow LLM strategic intent layer."""

    def __init__(
        self,
        country_id: str,
        *,
        fast_agent: CountryAgent | None = None,
        settings: LLMSettings | None = None,
        budget: CallBudget | None = None,
        slow_callable: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        cooldown_days: int = 90,
    ) -> None:
        self.country_id = country_id
        self.fast_agent = fast_agent or HeuristicAgent(country_id)
        self.settings = settings
        self.budget = budget
        self.slow_callable = slow_callable
        self.cooldown_days = int(cooldown_days)
        self.last_slow_day: int | None = None
        self.slow_calls: int = 0
        self.fast_calls: int = 0
        self.active_intent: dict[str, Any] | None = None

    def _build_slow_payload(self, observation: dict[str, Any], triggers: list[str]) -> dict[str, Any]:
        country = observation.get("country") or {}
        personality = personality_definition(country.get("personality"))
        compact_context = {
            "country_id": self.country_id,
            "world_day": observation.get("world_day", 0),
            "date": (observation.get("date") or {}).get("label"),
            "triggers": triggers,
            "personality": {
                "id": country.get("personality", "neutral"),
                "label": personality["label"],
                "tagline": personality["tagline"],
            },
            "macro": {
                "population": country.get("population"),
                "food": round(float(country.get("food", 0.0)), 2),
                "treasury": round(float(country.get("treasury", 0.0)), 2),
                "stability": country.get("stability"),
                "army_strength": country.get("army_strength"),
                "at_war_with": country.get("at_war_with"),
                "war_exhaustion": country.get("war_exhaustion"),
                "policy": country.get("policy"),
            },
            "active_situations": country.get("active_situations") or [],
            "relations": (observation.get("diplomacy") or {}).get("relations") or {},
            "historical_memory": country.get("historical_memory") or [],
            "current_intent": self.active_intent or country.get("strategic_intent"),
        }
        system = (
            "Output one JSON object only. 你是国家最高战略规划层（慢思考 AI）。"
            f"当前国家性格：{personality['label']}（{personality['tagline']}）。"
            "只输出中长期战略意图 JSON，不要输出具体微操动作，不要 Markdown。"
            f"intent 必须是以下之一：{', '.join(STRATEGIC_INTENTS)}。"
            "结构：{\"intent\": str, \"target_country\": str|null, \"duration_days\": int(90-720), \"statement\": str(不超过120字的公开表态)}。"
            "严格依据提供的历史记忆、外交关系、事态与宏观数据决策，不得编造不存在的数字。"
        )
        return {
            "model": self.settings.model if self.settings else "mock-slow-strategist",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(compact_context, ensure_ascii=False, separators=(",", ":"))},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
            "max_tokens": 300,
        }

    def _invoke_slow(self, observation: dict[str, Any], triggers: list[str]) -> dict[str, Any]:
        payload = self._build_slow_payload(observation, triggers)
        if self.slow_callable is not None:
            raw = self.slow_callable(payload)
            self.slow_calls += 1
            return _validate_slow_intent(raw, observation, triggers, source="llm")
        if self.settings is None or self.budget is None:
            return fallback_strategic_intent(observation, triggers)
        try:
            self.budget.reserve()
            response = post_chat_completion(self.settings, payload)
            self.slow_calls += 1
            self.budget.record(
                response.get("usage"),
                self.settings.input_price_per_million_usd,
                self.settings.output_price_per_million_usd,
            )
            content = response["choices"][0]["message"]["content"]
            raw = json.loads(content) if isinstance(content, str) else content
            return _validate_slow_intent(raw, observation, triggers, source="llm")
        except (BudgetExceeded, LLMError, KeyError, IndexError, TypeError, json.JSONDecodeError, OSError):
            return fallback_strategic_intent(observation, triggers)

    async def decide(self, observation: dict[str, Any]) -> dict[str, Any]:
        world_day = int(observation.get("world_day", 0))
        country = observation.get("country") or {}
        if self.active_intent is None and country.get("strategic_intent"):
            self.active_intent = dict(country["strategic_intent"])
        if self.active_intent and world_day >= int(self.active_intent.get("expires_day", 0)):
            self.active_intent = None

        triggers = detect_high_value_triggers(
            observation,
            last_slow_day=self.last_slow_day,
            cooldown_days=self.cooldown_days,
        )
        new_intent = None
        if triggers:
            new_intent = await asyncio.to_thread(self._invoke_slow, observation, triggers)
            self.active_intent = new_intent
            self.last_slow_day = world_day

        # Inject active strategic intent into observation copy for the Fast layer to decompose & execute
        fast_obs = dict(observation)
        fast_country = dict(country)
        fast_country["strategic_intent"] = self.active_intent
        fast_obs["country"] = fast_country

        self.fast_calls += 1
        decision = await self.fast_agent.decide(fast_obs)
        if new_intent is not None:
            decision = dict(decision)
            decision["strategic_intent"] = new_intent
            decision["public_statement"] = new_intent["statement"]
        return decision
