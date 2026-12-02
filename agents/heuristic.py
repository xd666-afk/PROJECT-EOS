"""Deterministic, API-free country baselines with distinct strategic preferences."""
from __future__ import annotations

from typing import Any

from agents.base import CountryAgent
from agents.personality import normalize_personality, personality_definition
from core.ai_rng import seeded_rng, weighted_top_pick

PREFERENCES = {
    "ELAR": {"policy": "AGRICULTURE", "research": "agriculture", "building": "FARM"},
    "MARIS": {"policy": "TRADE", "research": "bronze_metallurgy", "building": "ROAD"},
    "VAYR": {"policy": "INDUSTRY", "research": "bronze_metallurgy", "building": "MINE"},
    "SAHAR": {"policy": "AGRICULTURE", "research": "agriculture", "building": "FARM"},
}
DEFAULT_PROFILES = [
    {"policy": "AGRICULTURE", "research": "agriculture", "building": "FARM"},
    {"policy": "TRADE", "research": "bronze_metallurgy", "building": "ROAD"},
    {"policy": "INDUSTRY", "research": "bronze_metallurgy", "building": "MINE"},
    {"policy": "BALANCED", "research": "writing", "building": "LIBRARY"},
]
PROFILE_ALIASES = {"A": "ELAR", "B": "MARIS", "C": "VAYR", "D": "SAHAR"}


class HeuristicAgent(CountryAgent):
    def __init__(self, country_id: str) -> None:
        self.country_id = country_id
        # New/custom worlds may contain any number of countries. Keep the four
        # tuned profiles as special cases, but never fail for an unknown ID.
        profile_id = PROFILE_ALIASES.get(country_id, country_id)
        profile_index = sum(ord(char) for char in country_id) % len(DEFAULT_PROFILES)
        self.preference = dict(
            PREFERENCES.get(profile_id, DEFAULT_PROFILES[profile_index])
        )

    @staticmethod
    def _known_techs(country: dict[str, Any]) -> set[str]:
        known = country.get("known_techs")
        if known is not None:
            return set(known)
        return set((country.get("research") or {}).get("known") or ())

    @classmethod
    def _spec_unlocked(cls, country: dict[str, Any], spec: dict[str, Any]) -> bool:
        technology = country.get("technology", {})
        requirement = spec.get("required_technology")
        if requirement and technology.get(requirement["field"], 0) < requirement["level"]:
            return False
        req_tech = spec.get("required_tech")
        if req_tech and req_tech not in cls._known_techs(country):
            return False
        return True

    def _recruit_choice(self, observation: dict[str, Any], profile: dict[str, Any], size: int) -> str | None:
        """Preferred type that is unlocked, below its cap and actually affordable."""
        rules = observation["rules"]
        units = rules.get("units", {})
        military = rules.get("military", {})
        country = observation["country"]
        roster = country.get("army_units", {})
        # The engine raises the ceiling one garrison per barracks; the agent reads the same
        # number instead of the flat content-table floor, or it would stop recruiting early.
        if country.get("army_strength", 0) + size > country.get(
            "army_cap", military.get("maximum_strength", 0)
        ):
            return None
        order = [unit_id for unit_id in profile.get("units", []) if unit_id in units]
        default = military.get("default_unit")
        if default in units and default not in order:
            order.append(default)
        for unit_id in order:
            spec = units[unit_id]
            if not self._spec_unlocked(country, spec):
                continue
            if roster.get(unit_id, 0) + size > spec["max_count"]:
                continue
            if country["treasury"] < size * spec["cost"]["treasury"]:
                continue
            if country["food"] < size * spec["cost"]["food"]:
                continue
            return unit_id
        return None

    @staticmethod
    def _peace_gate(profile: dict[str, Any], country: dict[str, Any],
                    rules: dict[str, Any]) -> float:
        """Where this realm sues for peace, given what the same war pays it.

        Tribute is read as a share of the realm's own daily income, so 2% weighs the same
        for a large and a poor economy: collecting it buys another season of fighting,
        paying it asks for peace sooner. `capture_tribute_cap` bounds how far either goes.
        A city of its own whose walls are already starved counts the other way: the fall is
        priced before it happens, so a realm does not stand by and wait for one. The seat
        counts twice over, because a capital's fall is not one more town lost but the realm
        struck off the board — `annexation.peace_pressure` is that premium on top of the
        ordinary wall pressure.
        """
        siege = rules["military"]["siege"]
        starved = [
            (float(row["siege"]["progress"]) / max(float(row["siege"]["threshold"]), 1e-9),
             bool(row.get("capital")))
            for row in country.get("cities", []) if row.get("siege")
        ]
        threat = max((share for share, _seat in starved), default=0.0)
        seat = max((share for share, capital in starved if capital), default=0.0)
        gate = float(profile["peace_exhaustion"]) - min(1.0, threat) * float(siege["peace_pressure"])
        gate -= min(1.0, seat) * float(rules["military"]["annexation"]["peace_pressure"])
        tribute = country.get("tribute") or {}
        base = max(0.0, float(tribute.get("base_income", 0.0)))
        if base <= 0.0:
            return gate
        net = float(tribute.get("daily_collected", 0.0)) - float(tribute.get("daily_paid", 0.0))
        ratio = max(-1.0, min(1.0, net / base))
        return gate + ratio * float(rules["military"]["capture_tribute_resolve"])

    @staticmethod
    def _siege_orders(campaigns: dict[str, Any], wars: list[str], limit: int,
                      skip: tuple = ()) -> list[dict[str, Any]]:
        """Blockade the walls in reach: the enemy capital first, then the ones worth marching to.

        `siege` rows are the ledger the daily settlement advances, so a realm lying around a
        city is on the shortest road to owning it whole — worth an action slot before any
        gate battle. A blockade another realm opened first is left alone, because one wall
        lies to one realm and a second ledger on the same city is only refused.

        `siege_marches` rows are the same book one step earlier: a column that is not beside
        those walls yet but gets there in one order. The engine books the blockade the day it
        sleeps against them, so the slot spent sending it is the only way a fresh war turns
        into a captured city instead of a hundred traded gate tiles. Lying to a wall already
        reached beats marching to a new one, and an army that has an order is not given a
        second one.

        A 都城 outranks every other wall by intent, not by arithmetic: v0.40 settled that a
        capital starved whole annexes the realm with it, so the siege that ends the war is
        worth two slots more than the one that trades a gate tile. `skip` carries the armies
        already sent to meet an invasion, because pulling a column off a relief march to
        blockade a wall would leave the hex it was walking to undefended.
        """
        skip_all = set(skip)
        choices = sorted(
            (0 if row.get("capital") else 1,
             row["days_left"] if row["days_left"] is not None else 9_999,
             target, index, row)
            for target, column in campaigns.items() if target in wars
            for index, row in enumerate(column.get("siege", []))
            if row["taken_by"] is None and any(
                army_id not in skip_all for army_id in row["armies"])
        )
        orders: list[dict[str, Any]] = []
        committed = set(skip_all)
        for _capital, _days, target, _index, row in choices:
            for army_id in row["armies"]:
                if len(orders) >= limit:
                    return orders
                if army_id in committed:
                    continue
                committed.add(army_id)
                orders.append({
                    "type": "MILITARY", "operation": "ATTACK", "target": target,
                    "army_id": army_id, "tile": row["center"],
                })
        marches = sorted(
            (0 if row.get("capital") else 1,
             row["days"] + row["days_left"] if row["days_left"] is not None else 9_999,
             target, index, row)
            for target, column in campaigns.items() if target in wars
            for index, row in enumerate(column.get("siege_marches", []))
            if row["army_id"] not in committed
        )
        for _capital, _fall, target, _index, row in marches:
            if len(orders) >= limit:
                break
            if row["army_id"] in committed:
                continue
            committed.add(row["army_id"])
            orders.append({
                "type": "MILITARY", "operation": "ATTACK", "target": target,
                "army_id": row["army_id"], "tile": row["center"],
            })
        return orders

    @staticmethod
    def _defense_orders(threats: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
        """Meet the column on the gate: stand a waiting army on the hex it is walking to.

        The alert and the relief are both priced by the settlement, so an army is only pulled
        off its post when it can actually arrive first — and the hex it is sent to is the one
        the battle will be fought on, which is the only ground where `_mass` counts it. A
        defended gate is left alone: two garrisons on one hex add nothing to a battle the
        first one already holds. A column walking at the 都城 is answered before anything
        else, because losing that hex now costs the whole realm, not one more town. Second
        come the hexes whose garrison would be *destroyed* rather than routed — a column that
        lands on one of our own barracks is answered even with soldiers already standing
        there, because losing that fight spends the camp and the army with it.
        """
        wanted = sorted(
            (0 if row["capital"] else 1, 0 if HeuristicAgent._garrison_doomed(row) else 1,
             row["days_left"], -int(row["strength"]), row["army_id"], row)
            for row in threats if row.get("relief")
            and int(row["relief"]["days"]) <= int(row["days_left"])
            and (row["capital"] or int(row["defenders"]) == 0
                 or HeuristicAgent._garrison_doomed(row))
        )
        orders: list[dict[str, Any]] = []
        sent: set[str] = set()
        for _capital, _doomed, _days, _strength, _invader, row in wanted:
            if len(orders) >= limit:
                break
            army_id = row["relief"]["army_id"]
            if army_id in sent:
                continue
            sent.add(army_id)
            orders.append({
                "type": "MILITARY", "operation": "MARCH",
                "army_id": army_id, "tile": row["tile"],
            })
        return orders

    @staticmethod
    def _garrison_doomed(row: dict[str, Any]) -> bool:
        """Whether this inbound column would destroy the garrison instead of routing it."""
        rout = row.get("rout") or {}
        return bool(rout) and rout.get("garrison", {}).get("fate") == "annihilated"

    @staticmethod
    def _column_doomed(option: dict[str, Any]) -> bool:
        """Whether the settlement would find no way out for the column being ordered."""
        rout = option.get("rout") or {}
        return bool(rout) and rout.get("attacker", {}).get("fate") == "annihilated"

    @staticmethod
    def _strike_choice(campaigns: dict[str, Any], wars: list[str],
                       held: tuple = ()) -> dict[str, Any] | None:
        """The invaded realm this realm can reach soonest, with the armies that would march.

        Armies already marching report no option, so a waiting general is not asked to
        reorder a strike that is already on its way. Ties go to the gate that already holds
        the most garrisons: converging the camps is what raises the weight a battle is
        fought at, and a strike priced at the same days with more mass is the better buy.
        A column still on the road is met rather than joined: the armies that would strike
        the same gate are ordered onto its rally tile and camp there, so the gate is met by
        the whole field army at one weight instead of one garrison at a time. A second
        column earns its place only against a different gate: two armies at one gate
        still fight one battle. Armies in `held` are already blockading a wall or marching
        to a threatened hex and are not pulled off either. Between two gates reachable in
        the same days, the undefended one is the order to give: the settlement prices it at
        `unopposed_loss_rate` instead of a pitched battle, so the same march buys a hex and
        keeps its soldiers. Two more of the settlement's own numbers break the next ties: a
        gate inside a defended city is a rout rather than an attrition, so a column the quote
        says would have no way out is not sent there while an escapable gate stands; and of
        two escapable gates, the one whose hex carries the defender's barracks is the better
        buy, because a garrison that loses its camp loses the army with it.
        The hex the quote priced travels with the choice: `objective` is a gate on enemy soil
        or the field a column has pitched elsewhere, and only naming it asks for that battle.
        """
        options = sorted(
            (value["days"], 0 if value.get("unopposed") else 1,
             0 if not HeuristicAgent._column_doomed(value) else 1,
             0 if (value.get("rout") or {}).get("garrison", {}).get("fate") == "annihilated"
             else 1,
             -int(value.get("mass") or 0), target, value["army_id"], value)
            for target, value in campaigns.items()
            if target in wars and value.get("reachable") and value["army_id"] is not None
            and value["army_id"] not in held
        )
        if not options:
            return None
        _days, _cheap, _doomed, _burn, _mass, target, army_id, column = options[0]
        lead = next(
            (option for option in column.get("options", [])
             if option["army_id"] == army_id), column,
        )
        others = [
            option for option in column.get("options", [])
            if option["army_id"] != army_id and option.get("reachable")
            and option["army_id"] not in held
        ]
        rally = lead.get("march_target")
        reinforce = (
            [option["army_id"] for option in others
             if option["objective"] == lead["objective"] and option["days"] > 0]
            if lead["days"] > 0 and rally else []
        )
        companion = next(
            (option for option in others
             if option["objective"] != lead["objective"]),
            None,
        )
        return {
            "target": target, "army_id": army_id,
            "companion": None if companion is None else companion["army_id"],
            "companion_objective": None if companion is None else companion.get("objective"),
            "reinforce": reinforce, "rally": rally,
            "objective": lead.get("objective"),
        }

    @staticmethod
    def _strike_action(target: str, army_id: str,
                       objective: dict[str, int] | None) -> dict[str, Any]:
        """An ATTACK aimed at the very hex the quote priced.

        Naming the tile matters twice: the frontier the engine would pick for a bare ATTACK is
        whatever is cheapest the day the order lands, not the gap the days were counted to, and
        a column standing on ground its own realm does not hold is no frontier at all — only an
        explicit tile reaches it. A row that carries no objective keeps the old order shape and
        lets the engine choose.
        """
        action = {
            "type": "MILITARY", "operation": "ATTACK",
            "target": target, "army_id": army_id,
        }
        if objective:
            action["tile"] = objective
        return action

    def _barracks_orders(self, observation: dict[str, Any], profile: dict[str, Any],
                         rules: dict[str, Any], country: dict[str, Any]) -> list[dict[str, Any]]:
        """Keep every barracks garrison aimed at a trainable type and on the wage book."""
        barracks = rules["military"].get("barracks") or {}
        wage = float(barracks.get("daily_cost", 0.0))
        capacity = int(barracks.get("garrison_capacity", 0))
        fallback = barracks.get("default_unit") or rules["military"].get("default_unit")
        if wage <= 0 or not fallback:
            return []
        units = rules["units"]
        roster = country.get("army_units", {})
        affordable = country["treasury"] >= wage * 30.0
        # A camp that has filled its fixed garrison, or a realm already at its field ceiling,
        # keeps paying the wage for nothing: the agent stops the book instead of stalling.
        field_cap = country.get("army_cap") or rules["military"].get("maximum_strength", 0)
        orders: list[dict[str, Any]] = []
        for army in country.get("armies", []):
            if not army.get("barracks"):
                continue
            full = country.get("army_strength", 0) >= field_cap or (
                capacity > 0 and int(army.get("strength", 0)) >= capacity
            )
            want = fallback
            for unit_id in profile.get("units", []):
                spec = units.get(unit_id)
                if not spec:
                    continue
                if not self._spec_unlocked(country, spec):
                    continue
                if roster.get(unit_id, 0) + 1 > spec["max_count"]:
                    continue
                want = unit_id
                break
            if army.get("preferred_unit") != want:
                orders.append({
                    "type": "MILITARY", "operation": "SET_RECRUIT_UNIT",
                    "army_id": army["army_id"], "unit": want,
                })
            elif full and army.get("recruiting"):
                orders.append({
                    "type": "MILITARY", "operation": "SET_RECRUITING",
                    "army_id": army["army_id"], "recruiting": False,
                })
            elif affordable and not full and not army.get("recruiting"):
                orders.append({
                    "type": "MILITARY", "operation": "SET_RECRUITING",
                    "army_id": army["army_id"], "recruiting": True,
                })
        return orders

    def _decision_rng(
        self, observation: dict[str, Any], tag: str, cycle_days: int = 90
    ):
        """Deterministic per-country RNG for replay-safe strategic variety."""
        day = int(observation.get("world_day", 0))
        known_n = len(observation.get("known_countries") or ())
        period = day // max(1, cycle_days)
        return seeded_rng("heuristic", self.country_id, tag, period, known_n)

    def _strategic_mood(self, observation: dict[str, Any], personality_key: str) -> str:
        """Periodic 180-day diplomatic/economic mood weighted by national personality."""
        rng = self._decision_rng(observation, "mood", cycle_days=180)
        if personality_key == "aggressive":
            weights = [("ambitious", 46), ("mercantile", 24), ("cautious", 16), ("cultural", 14)]
        elif personality_key == "conservative":
            weights = [("cautious", 44), ("cultural", 28), ("mercantile", 22), ("ambitious", 6)]
        else:
            weights = [("mercantile", 30), ("ambitious", 24), ("cultural", 24), ("cautious", 22)]
        total = sum(w for _, w in weights)
        roll = rng.random() * total
        acc = 0.0
        for name, weight in weights:
            acc += weight
            if roll <= acc:
                return name
        return "mercantile"

    @staticmethod
    def _tax_action(country: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any] | None:
        """Foolproof adaptive tax controller with clean hysteresis bands."""
        tax = float(country.get("tax_rate", 0.10))
        max_tax = float(rules.get("maximum_tax_rate", 0.25))
        stability = float(country.get("stability", 60.0))
        treasury = float(country.get("treasury", 100.0))
        daily_net = float((country.get("last_economy") or {}).get("treasury_income", 0.0))

        # Guardrail 1: Stability crisis -> cut taxes to prevent secession/rebellion
        if stability < 44.0 and tax > 0.08 + 1e-6:
            return {"type": "SET_TAX", "rate": round(max(0.06, tax - 0.02), 2)}
        # Guardrail 2: Fiscal distress with safe stability -> modestly raise taxes (never gouge > 0.14)
        if treasury < 35.0 and daily_net < -0.05 and stability >= 58.0 and tax < min(0.14, max_tax) - 1e-6:
            return {"type": "SET_TAX", "rate": round(min(0.14, max_tax, tax + 0.02), 2)}
        # Guardrail 3: Flush treasury -> relax heavy tax back to healthy 10%
        if treasury > 260.0 and tax > 0.10 + 1e-6 and stability < 74.0:
            return {"type": "SET_TAX", "rate": round(max(0.10, tax - 0.02), 2)}
        return None

    async def decide(self, observation: dict[str, Any]) -> dict[str, Any]:
        country = observation["country"]
        rules = observation["rules"]
        personality_key = normalize_personality(country.get("personality"))
        personality = personality_definition(personality_key)
        profile = personality["mock"]
        mood = self._strategic_mood(observation, personality_key)
        actions: list[dict[str, Any]] = []
        last_econ = country.get("last_economy") or {}
        daily_net = float(last_econ.get("treasury_income", 0.0))
        food_shortage = float(last_econ.get("food_shortage", 0.0))
        stability = float(country.get("stability", 60.0))
        max_unrest = max((float(city.get("unrest", 0.0)) for city in country.get("cities", ())), default=0.0)

        wars = country.get("at_war_with", [])
        incoming_pacts = observation.get("diplomacy", {}).get("incoming_pacts", [])
        if incoming_pacts:
            pact = sorted(incoming_pacts, key=lambda item: item["created_day"])[0]
            from core.access import PACT_SPECS
            kind = pact.get("pact", "TRADE")
            minimum = PACT_SPECS.get(kind, {}).get("min_relation", 0)
            relation = observation.get("diplomacy", {}).get("relations", {}).get(pact["sender"], 0)
            # Guardrail: don't sign non-peace pacts with active enemies or bitter rivals
            if kind == "PEACE":
                accept = True
            elif pact["sender"] in wars or relation < -25:
                accept = False
            else:
                accept = (kind == "TRADE" and relation >= -10) or relation >= minimum
            actions.append({
                "type": "DIPLOMACY", "operation": "ACCEPT_PACT" if accept else "REJECT_PACT",
                "proposal_id": pact["proposal_id"],
            })

        campaigns = observation.get("campaign_options", {})
        if wars:
            emergency_peace = stability < 32.0 and country.get("army_strength", 0) == 0
            if emergency_peace or country.get("war_exhaustion", 0) >= self._peace_gate(profile, country, rules):
                actions.append({
                    "type": "DIPLOMACY", "operation": "PROPOSE_PEACE", "target": wars[0],
                })
            strike = None
            limit = rules["max_actions_per_decision"]
            defending = self._defense_orders(
                observation.get("incoming_threats", []), max(0, limit - len(actions)))
            actions.extend(defending)
            held = tuple(order["army_id"] for order in defending)
            blockading = self._siege_orders(
                campaigns, wars, max(0, limit - len(actions)), skip=held)
            actions.extend(blockading)
            held = held + tuple(order["army_id"] for order in blockading)
            if len(actions) < limit:
                strike = self._strike_choice(campaigns, wars, held)
            if strike:
                actions.append(self._strike_action(
                    strike["target"], strike["army_id"], strike["objective"]))
                # Mass first, split second: the gates are met by whoever is standing at them.
                for army_id in strike["reinforce"]:
                    if len(actions) >= limit:
                        break
                    actions.append({
                        "type": "MILITARY", "operation": "MARCH", "army_id": army_id,
                        "tile": strike["rally"],
                    })
                if strike["companion"] and len(actions) < limit:
                    actions.append(self._strike_action(
                        strike["target"], strike["companion"], strike["companion_objective"]))
        under_threat = bool(wars) or bool(observation.get("incoming_threats")) or any(
            int(strength) >= 4 for strength in (observation.get("foreign_military") or {}).values()
        )
        # Guardrail: avoid non-emergency recruitment during famine or severe fiscal deficit
        recruit_safe = under_threat or (food_shortage <= 0.0 and daily_net >= -0.15)
        if recruit_safe and (under_threat or observation["world_day"] >= profile["recruit_day"]) and len(actions) < rules["max_actions_per_decision"]:
            army = country.get("army_strength", 0)
            size = 0
            if under_threat and army < max(2, profile["army_target"]) and country["treasury"] >= 25.0 and country["food"] >= 20.0:
                size = 2 if (army == 0 and country["treasury"] >= 50.0) else 1
            elif not wars and army == 0 and country["treasury"] > profile["recruit_first"] and country["food"] > 80:
                size = 2
            elif not wars and army < profile["army_target"] and country["treasury"] > profile["recruit_extra"]:
                size = 1
            if size:
                unit_id = self._recruit_choice(observation, profile, size)
                if unit_id:
                    actions.append({
                        "type": "MILITARY", "operation": "RECRUIT",
                        "unit": unit_id, "strength": size,
                    })

        limit = rules["max_actions_per_decision"]
        for order in self._barracks_orders(observation, profile, rules, country)[:2]:
            if len(actions) >= limit:
                break
            actions.append(order)

        incoming = sorted(
            observation["pending_incoming_trades"],
            key=lambda trade: trade["offer_food"] / max(trade["request_treasury"], 0.001),
            reverse=True,
        )
        if incoming:
            trade = incoming[0]
            affordable = country["treasury"] >= trade["request_treasury"]
            fair = trade["request_treasury"] <= max(0.5, trade["offer_food"] * 0.75)
            needs_food = country["food"] < profile["trade_food"]
            operation = "ACCEPT" if affordable and fair and needs_food else "REJECT"
            actions.append({
                "type": "TRADE", "operation": operation,
                "proposal_id": trade["proposal_id"],
            })

        # Adaptive tax guardrail
        if len(actions) < limit:
            tax_act = self._tax_action(country, rules)
            if tax_act is not None:
                actions.append(tax_act)

        research_view = country.get("research")
        if research_view and not research_view["selected"] and len(actions) < limit:
            ready = [n for n in research_view["nodes"] if n["status"] == "available"]
            preferred = {"AGRICULTURE": "food", "INDUSTRY": "industry", "TRADE": "transport", "RESEARCH": "science"}.get(self.preference["policy"], "statecraft")
            mood_branch = {"ambitious": "military", "mercantile": "transport", "cultural": "science", "cautious": "food"}.get(mood, "")
            if ready:
                r_rng = self._decision_rng(observation, "research", cycle_days=60)
                min_tier = min(int(n["tier"]) for n in ready)
                tier_ready = [n for n in ready if int(n["tier"]) <= min_tier]
                scored_nodes = [
                    (
                        (3.0 if n["branch"] == preferred else 0.0)
                        + (1.8 if n["branch"] == mood_branch else 0.0)
                        - float(n["cost"]) * 0.03,
                        n,
                    )
                    for n in tier_ready
                ]
                chosen = weighted_top_pick(scored_nodes, r_rng, top_k=3, margin=3.2, temperature=1.8)
                actions.append({"type": "SET_RESEARCH", "node": chosen["id"]})
        elif not research_view:
            research = self._research_choice(country)
            if country["research_field"] != research and len(actions) < limit:
                actions.append({"type": "SET_RESEARCH", "field": research})

        policy = self.preference["policy"]
        situations = country.get("active_situations", [])
        domestic_events = {item["preset_id"] for item in situations if item["target"] == self.country_id}
        policy_specs = rules.get("policy_specs") or (rules["policies"] if isinstance(rules.get("policies"), dict) else {})
        if "drought" in domestic_events or food_shortage > 0.0 or country["food"] < 45.0:
            policy = "AGRICULTURE"
        elif wars and "MILITARY" in policy_specs and self._spec_unlocked(country, policy_specs["MILITARY"]):
            policy = "MILITARY"
        elif wars and "INDUSTRY" in policy_specs and self._spec_unlocked(country, policy_specs["INDUSTRY"]):
            policy = "INDUSTRY"
        elif "harvest" in domestic_events and country["food"] > 60:
            policy = "TRADE"
        elif "discovery" in domestic_events:
            policy = "RESEARCH"
        elif mood == "cultural" and country["food"] > 90 and stability >= 55 and "RESEARCH" in policy_specs:
            policy = "RESEARCH"
        elif mood == "mercantile" and country["food"] > 90 and "TRADE" in policy_specs:
            policy = "TRADE"
        if policy in policy_specs and not self._spec_unlocked(country, policy_specs[policy]):
            policy = "BALANCED"
        if country["policy"] != policy and len(actions) < limit:
            actions.append({"type": "SET_POLICY", "priority": policy})

        desired_workers = self._workers(country)
        if "drought" in domestic_events:
            desired_workers = {"agriculture": .6, "mining": .2, "construction": .2}
        if country["workers"] != desired_workers and len(actions) < limit:
            actions.append({"type": "ALLOCATE_WORKERS", **desired_workers})

        settle = self._settle_action(country, observation, rules, profile, actions)
        if settle:
            actions.append(settle)

        projected_treasury = country["treasury"]
        chosen_tiles = set()
        chosen_buildings = set()
        b_rng = self._decision_rng(observation, "build", cycle_days=60)
        for _ in range(2):
            if len(country["projects"]) + sum(1 for action in actions if action["type"] == "BUILD") >= 2 or len(actions) >= limit:
                break
            building = self._building_choice(country, rules, mood=mood, rng=b_rng)
            spec = rules["buildings"][building]
            if spec.get("max_per_country") and (
                building in chosen_buildings
                or sum(value == building for value in country["buildings"].values())
                + sum(project["building"] == building for project in country["projects"]) >= spec["max_per_country"]
            ):
                break
            cost = spec["cost"]
            reserve = profile.get("build_reserve", 0.0)
            if country["outposts"] >= rules["expansion"]["max_outposts"]:
                reserve = 0.0
            if projected_treasury < cost + reserve:
                break
            tile = self._choose_tile(
                [tile for tile in observation["tiles"] if (tile["col"], tile["row"]) not in chosen_tiles],
                building,
                spec=spec,
            )
            if tile is None:
                break
            chosen_tiles.add((tile["col"], tile["row"]))
            chosen_buildings.add(building)
            projected_treasury -= cost
            actions.append({
                "type": "BUILD",
                "tile": {"col": tile["col"], "row": tile["row"]},
                "building": building,
            })

        diplomacy = observation.get("diplomacy", {})
        relations = diplomacy.get("relations", {})
        memory_entries = country.get("historical_memory") or []
        intent_obj = country.get("strategic_intent") or {}
        active_intent = intent_obj.get("intent") if (
            isinstance(intent_obj, dict)
            and observation["world_day"] < int(intent_obj.get("expires_day", 0))
        ) else None
        intent_target = intent_obj.get("target_country") if active_intent else None

        def _memory_bias(partner_id: str) -> tuple[float, float]:
            from core.memory import MEMORY_SPECS
            rel_bias = 0.0
            war_delta = 0.0
            for item in memory_entries:
                spec = MEMORY_SPECS.get(item.get("tag", ""))
                if not spec:
                    continue
                strength = float(item.get("strength", 1.0))
                if item.get("other") == partner_id:
                    rel_bias += float(spec["relation_bias"]) * strength
                    war_delta += float(spec["war_propensity_delta"]) * strength
                elif item.get("other") is None:
                    war_delta += float(spec["war_propensity_delta"]) * strength * 0.5
            return max(-60.0, min(60.0, rel_bias)), max(-0.75, min(0.75, war_delta))

        active_pacts_by_partner: dict[str, set[str]] = {}
        for pact in diplomacy.get("active_pacts", []):
            other = pact["target"] if pact["sender"] == self.country_id else (
                pact["sender"] if pact["target"] == self.country_id else None
            )
            if other:
                active_pacts_by_partner.setdefault(other, set()).add(str(pact.get("pact", "TRADE")))

        partners = [partner for partner in sorted(relations) if partner not in wars]
        d_rng = self._decision_rng(observation, "diplomacy", cycle_days=60)
        if partners and len(actions) < limit:
            # Weighted partner selection instead of rigid clockwork modulo
            partner = d_rng.choice(partners)
            mem_bias, _ = _memory_bias(partner)
            relation = relations.get(partner, 0) + mem_bias
            has_pending = any(
                proposal["sender"] == self.country_id and proposal["target"] == partner
                for proposal in observation.get("diplomacy", {}).get("outgoing_pacts", [])
            )
            existing_kinds = active_pacts_by_partner.get(partner, set())
            isolated = active_intent == "diplomatic_isolation" and intent_target == partner
            if not isolated and not has_pending:
                # Choose varied pact type when relations qualify
                desired_pact: str | None = None
                if relation >= 65 and "ALLIANCE" not in existing_kinds and mood in {"cautious", "cultural"} and d_rng.random() < 0.45:
                    desired_pact = "ALLIANCE"
                elif relation >= 40 and "NON_AGGRESSION" not in existing_kinds and (mood == "cautious" or personality_key == "conservative") and d_rng.random() < 0.55:
                    desired_pact = "NON_AGGRESSION"
                elif relation >= profile["pact_relation"] and "TRADE" not in existing_kinds:
                    desired_pact = "TRADE"
                if desired_pact:
                    actions.append({
                        "type": "DIPLOMACY", "operation": "PROPOSE_PACT",
                        "target": partner, "pact": desired_pact,
                    })
                elif (
                    not wars
                    and daily_net >= 0.0
                    and relation < profile["gift_relation"]
                    and country["treasury"] > profile["gift_treasury"]
                ):
                    actions.append({
                        "type": "DIPLOMACY", "operation": "GIFT",
                        "target": partner, "amount": min(profile["gift_max"], round(country["treasury"] * 0.06, 2)),
                    })

        # Anti-suicidal war guardrails: never launch offensive wars during domestic crisis
        domestic_ready_for_war = (
            stability >= 45.0
            and float(country.get("war_exhaustion", 0.0)) < 4.0
            and country["food"] >= 45.0
            and food_shortage <= 0.0
            and country["treasury"] >= 35.0
            and not (country["treasury"] < 70.0 and daily_net < -0.05)
            and max_unrest < 45.0
        )
        allow_offensive_war = (
            domestic_ready_for_war
            and active_intent not in {"fortify_and_stockpile", "mercantile_growth"}
        )
        min_war_army = max(1, profile["war_min_army"] - (1 if active_intent == "expand_and_conquer" else 0))
        if (
            allow_offensive_war
            and not wars and country.get("army_strength", 0) >= min_war_army
            and observation["world_day"] >= profile["recruit_day"] and len(actions) < limit
        ):
            foreign = observation.get("foreign_military", {})
            own_army = int(country.get("army_strength", 0))
            rivals: list[tuple[float, str]] = []
            for partner, raw_relation in relations.items():
                pacts_with = active_pacts_by_partner.get(partner, set())
                # Guardrail: respect active alliances / non-aggression pacts (and trade pacts unless aggressive conquest)
                if "ALLIANCE" in pacts_with or "NON_AGGRESSION" in pacts_with:
                    continue
                if "TRADE" in pacts_with and personality_key != "aggressive" and active_intent != "expand_and_conquer":
                    continue
                enemy_str = int(foreign.get(partner, 0))
                # Personality-aware force advantage guardrail
                if personality_key == "conservative" and own_army < int(enemy_str * 1.5) + 2:
                    continue
                if personality_key == "neutral" and own_army < int(enemy_str * 1.2) + 1:
                    continue
                if own_army <= enemy_str:
                    continue
                mem_bias, war_delta = _memory_bias(partner)
                effective_rel = raw_relation + (mem_bias if mem_bias < 0 else mem_bias * 0.4)
                war_threshold = profile["war_relation"] + war_delta * 25.0 + (8.0 if mood == "ambitious" else (-8.0 if mood == "cautious" else 0.0))
                if active_intent == "expand_and_conquer":
                    war_threshold += 30.0 if (intent_target is None or intent_target == partner) else 10.0
                if (
                    effective_rel <= war_threshold
                    and campaigns.get(partner, {}).get("reachable")
                ):
                    score = (
                        (war_threshold - effective_rel) * 0.5
                        + (own_army - enemy_str) * 4.0
                        - float(campaigns[partner]["days"]) * 0.4
                        + (20.0 if intent_target == partner else 0.0)
                    )
                    rivals.append((score, partner))
            war_rng = self._decision_rng(observation, "war_roll", cycle_days=90)
            base_prob = 1.0 / max(1.0, float(profile["war_roll"]))
            if mood == "ambitious":
                base_prob = min(0.85, base_prob * 1.35)
            elif mood == "cautious":
                base_prob *= 0.55
            if rivals and (active_intent == "expand_and_conquer" or war_rng.random() < base_prob):
                rival = (
                    intent_target if any(p == intent_target for _, p in rivals)
                    else weighted_top_pick(rivals, war_rng, top_k=2, margin=12.0, temperature=6.0)
                )
                actions.append({
                    "type": "DIPLOMACY", "operation": "DECLARE_WAR",
                    "target": rival,
                })

        outgoing = observation["pending_outgoing_trades"]
        recent_trade_cooldown = any(
            row.get("kind") == "TRADE" and (observation["world_day"] - int(row.get("created_day", -9999))) < 180
            for row in (diplomacy.get("ledger") or {}).get("outgoing", [])
        )
        if country["food"] > profile["trade_food"] and not outgoing and not recent_trade_cooldown and len(actions) < limit:
            partners = sorted(set(observation["known_countries"]) - {self.country_id} - set(wars))
            if partners:
                t_rng = self._decision_rng(observation, "trade", cycle_days=120)
                target = t_rng.choice(partners)
                actions.append({
                    "type": "TRADE", "operation": "PROPOSE", "target": target,
                    "offer_food": 5.0, "request_treasury": 3.0,
                })

        if not actions:
            actions.append({"type": "NO_OP"})
        return {
            "country_id": self.country_id,
            "world_day": observation["world_day"],
            "actions": actions[: rules["max_actions_per_decision"]],
            "reason": ("关注中的事态：" + "、".join(item["name"] for item in situations) + "。" if situations else "") + self._reason(country, personality, mood),
        }

    def _settle_action(
        self,
        country: dict[str, Any],
        observation: dict[str, Any],
        rules: dict[str, Any],
        profile: dict[str, Any],
        actions: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        expansion = rules["expansion"]
        if len(actions) >= profile["expand_actions"]:
            return None
        # Guardrails: never recklessly settle during war, border threat, famine, or domestic unrest
        if country.get("at_war_with") or observation.get("incoming_threats"):
            return None
        if float(country.get("stability", 60.0)) < 48.0:
            return None
        if float((country.get("last_economy") or {}).get("food_shortage", 0.0)) > 0.0:
            return None
        if any(float(city.get("unrest", 0.0)) >= 45.0 for city in country.get("cities", ())):
            return None
        max_outposts = int((country.get("empire_capacity") or {}).get("max_outposts", expansion["max_outposts"]))
        if country["outposts"] >= max_outposts:
            return None
        if country["treasury"] < expansion["treasury_cost"] + profile["expand_reserve"]:
            return None
        if country["food"] < max(55.0, float(profile["expand_food"])):
            return None
        if len(country.get("buildings", {})) + len(country.get("roads", [])) < profile.get("expand_after_buildings", 0):
            return None
        candidates = observation.get("frontier_candidates") or []
        if not candidates:
            return None
        # Prevent AI city spam: prefer >=5 hex spacing and skip crowded (<4) sites once realm has >=2 cities
        city_count = len(country.get("cities", ()))
        viable = [
            tile for tile in candidates
            if float(tile.get("total_cost", expansion["treasury_cost"])) + profile["expand_reserve"] <= country["treasury"]
            and (city_count < 2 or (tile.get("min_city_distance") is None or int(tile["min_city_distance"]) >= 4))
        ]
        if not viable:
            return None
        wide = [tile for tile in viable if tile.get("min_city_distance") is None or int(tile["min_city_distance"]) >= 5]
        pool = wide if wide else viable
        s_rng = self._decision_rng(observation, "settle", cycle_days=90)
        scored = [
            (
                float(tile.get("site_score", 50.0)) * 0.2
                + (3.0 if tile.get("river") else 0.0)
                + (2.0 if tile.get("biome") == "grassland" else (1.2 if tile.get("biome") in {"forest", "savanna", "wetland"} else 0.0)),
                tile,
            )
            for tile in pool
        ]
        target = weighted_top_pick(scored, s_rng, top_k=2, margin=2.8, temperature=1.5)
        return {"type": "SETTLE", "tile": {"col": target["col"], "row": target["row"]}}

    def _workers(self, country: dict[str, Any]) -> dict[str, float]:
        if country["food"] < 60 or country["last_economy"].get("food_shortage", 0) > 0:
            return {"agriculture": 0.7, "mining": 0.1, "construction": 0.2}
        profile = personality_definition(country.get("personality"))["mock"]
        if profile.get("workers"):
            if country.get("personality") == "conservative" and country["food"] < 150:
                return {"agriculture": 0.75, "mining": 0.05, "construction": 0.2}
            return dict(profile["workers"])
        if self.preference["policy"] == "INDUSTRY":
            return {"agriculture": 0.45, "mining": 0.35, "construction": 0.2}
        if self.preference["policy"] in {"TRADE", "RESEARCH"}:
            return {"agriculture": 0.5, "mining": 0.3, "construction": 0.2}
        return {"agriculture": 0.65, "mining": 0.15, "construction": 0.2}

    def _research_choice(self, country: dict[str, Any]) -> str:
        technology = country["technology"]
        preferred = self.preference["research"]
        if technology.get("writing", 0) < 1:
            return "writing"
        if technology.get(preferred, 1) < 2:
            return preferred
        if technology.get("writing", 0) < 2:
            return "writing"
        # Advance the era instead of pouring everything into one line forever.
        lowest = min(technology.values())
        balanced_candidates = [
            field for field in ("agriculture", "bronze_metallurgy", "writing")
            if technology.get(field, 0) == lowest
        ]
        if preferred in balanced_candidates:
            return preferred
        return balanced_candidates[0] if balanced_candidates else preferred

    def _building_choice(
        self,
        country: dict[str, Any],
        rules: dict[str, Any],
        *,
        mood: str = "mercantile",
        rng=None,
    ) -> str:
        technology = country["technology"]
        counts = {"ROAD": len(country.get("roads", []))}
        for building in country["buildings"].values():
            counts[building] = counts.get(building, 0) + 1
        for project in country["projects"]:
            counts[project["building"]] = counts.get(project["building"], 0) + 1
        personality = country.get("personality", "neutral")
        wonders = (
            ("GREAT_GRANARY", "agriculture", 3, 220),
            ("GREAT_FORGE", "bronze_metallurgy", 3, 260),
            ("GREAT_LIBRARY", "writing", 3, 300),
        )
        if personality == "aggressive":
            wonders = (wonders[1], wonders[0], wonders[2])
        elif personality == "conservative":
            wonders = (wonders[0], wonders[2], wonders[1])
        for name, field, level, cost in wonders:
            if technology.get(field, 0) >= level and not counts.get(name) and country["treasury"] >= cost:
                return name
        cities = country.get("cities", [])
        low_health = any(float(city.get("health", 100)) < 45 for city in cities)
        low_security = any(float(city.get("security", 100)) < 45 for city in cities)
        # Hard guardrails: handle famine, disease, security & stability crises first
        if float(country.get("stability", 60.0)) < 46.0 and technology.get("writing", 0) >= 1 and counts.get("TEMPLE", 0) < max(1, len(cities)):
            return "TEMPLE"
        if low_health and technology.get("agriculture", 0) >= 2 and not counts.get("GRANARY"):
            return "GRANARY"
        if low_security and technology.get("writing", 0) >= 1 and not counts.get("TEMPLE"):
            return "TEMPLE"
        crowded = country["population"] / 1000.0 >= country["housing"] - 1
        if country["stability"] < 55 and technology.get("writing", 0) >= 1 and not counts.get("TEMPLE"):
            return "TEMPLE"
        near_storage_limit = country["food"] >= country.get("food_capacity", 99999) - 70
        if (country["food"] < 110 or crowded or near_storage_limit) and technology.get("agriculture", 0) >= 2 and not counts.get("GRANARY"):
            return "GRANARY"
        if country["food"] < 100:
            return "FARM"
        barracks = rules["buildings"].get("BARRACKS")
        profile = personality_definition(personality)["mock"]
        want_barracks = profile.get("barracks", 0) + max(0, len(cities) - 1)
        if barracks and counts.get("BARRACKS", 0) < want_barracks:
            ready = self._spec_unlocked(country, barracks)
            wage = float((rules["military"].get("barracks") or {}).get("daily_cost", 0.0))
            income = float((country.get("last_economy") or {}).get("treasury_income", 0.0))
            headroom = income - float(country.get("military_upkeep", 0.0))
            bills = (counts.get("BARRACKS", 0) + 1) * wage
            if ready and country["treasury"] >= barracks["cost"] and headroom * 0.4 >= bills:
                return "BARRACKS"
        road_target = int(personality_definition(personality)["mock"].get("roads", 0))
        if road_target and counts.get("ROAD", 0) < road_target:
            return "ROAD"

        # Non-emergency development: score viable unlocked buildings and sample top-3 for variety
        candidates: list[tuple[float, str]] = []
        food_full = country["food"] >= country.get("food_capacity", 99999) - 10
        if technology.get("bronze_metallurgy", 0) >= 2 and counts.get("WORKSHOP", 0) < (2 if personality == "aggressive" else 1) and country["treasury"] > 35:
            candidates.append((12.0 + (3.0 if mood == "ambitious" else 0.0), "WORKSHOP"))
        if technology.get("writing", 0) >= 1 and counts.get("LIBRARY", 0) < (2 if mood == "cultural" else 1) and country["treasury"] > 28:
            candidates.append((11.5 + (4.0 if mood == "cultural" else 0.0), "LIBRARY"))
        if technology.get("agriculture", 0) >= 3 and counts.get("MARKET", 0) < (2 if mood == "mercantile" else 1) and country["treasury"] > 40:
            candidates.append((11.5 + (4.0 if mood == "mercantile" else 0.0), "MARKET"))
        if technology.get("writing", 0) >= 1 and not counts.get("TEMPLE") and country["stability"] < 74:
            candidates.append((10.5 + (3.0 if mood == "cautious" else 0.0), "TEMPLE"))
        if not food_full:
            candidates.append((9.5 + (2.5 if self.preference["building"] == "FARM" else 0.0), "FARM"))
        # Guardrail against endless mine spam past diminishing returns
        if counts.get("MINE", 0) < (4 if personality == "aggressive" else 3) or food_full:
            candidates.append((9.5 + (2.5 if self.preference["building"] == "MINE" else 0.0) + (2.0 if food_full else 0.0), "MINE"))
        preferred = self.preference["building"]
        if preferred in rules["buildings"] and (preferred == "ROAD" or self._spec_unlocked(country, rules["buildings"][preferred])):
            if counts.get(preferred, 0) < 3:
                candidates.append((10.5, preferred))

        if candidates:
            if rng is not None:
                return weighted_top_pick(candidates, rng, top_k=3, margin=3.0, temperature=2.2)
            return max(candidates, key=lambda item: item[0])[1]
        return "MINE" if food_full else "FARM"

    @staticmethod
    def _choose_tile(
        tiles: list[dict[str, Any]],
        building: str,
        spec: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        allowed_biomes = set(spec.get("allowed_biomes", ())) if spec else set()
        candidates = [
            tile for tile in tiles
            if (building == "ROAD" or tile["building"] in (None, "ROAD")) and not tile["project"]
            and (building == "ROAD" or not tile.get("water", bool(tile.get("river")) or tile["biome"] in {"ocean", "lake"}))
            and (not allowed_biomes or tile["biome"] in allowed_biomes)
            and not (building == "FARM" and tile["biome"] == "desert" and not tile.get("river_bank") and not tile.get("river"))
        ]
        if building == "ROAD":
            candidates = [
                tile for tile in candidates
                if tile.get("road_connected") and not tile.get("road_cell") and tile.get("road_permit", True)
            ]
        if not candidates:
            return None
        def score(tile: dict[str, Any]) -> tuple[float, int, int]:
            if building == "FARM":
                biome = {"grassland": 4.0, "wetland": 4.5, "savanna": 3.5,
                         "forest": 2.8, "steppe": 2.0, "desert": 0.4}.get(tile["biome"], 0.0)
                value = biome + (1.5 if tile["river"] or tile.get("river_bank") else 0.0) - tile["elevation_m"] / 2000.0
            elif building == "MINE":
                value = tile["elevation_m"] / 500.0 + (0.4 if tile["river"] else 0.0)
            elif building == "ROAD":
                value = 1.8 - abs(tile["elevation_m"] - 400.0) / 1000.0 + (0.4 if tile["river"] else 0.0)
            else:
                value = 2.0 - abs(tile["elevation_m"] - 400.0) / 1000.0 + (0.5 if tile["river"] else 0.0)
            return value, -tile["row"], -tile["col"]
        return max(candidates, key=score)

    def _reason(self, country: dict[str, Any], personality: dict[str, Any], mood: str = "") -> str:
        mood_labels = {"ambitious": "进取", "mercantile": "重商", "cultural": "崇文", "cautious": "守成"}
        mood_tag = f" · 当前倾向：{mood_labels[mood]}" if mood in mood_labels else ""
        return (
            f"{self.country_id} · {personality['label']}性格（{personality['tagline']}）{mood_tag}："
            f"优先 {self.preference['building']}、{self.preference['research']} 研究与 "
            f"{self.preference['policy']} 政策；当前粮食 {country['food']:.1f}，"
            f"财政 {country['treasury']:.1f}。"
        )
