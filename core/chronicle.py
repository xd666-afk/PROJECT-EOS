"""Read-only historical projection of committed game records."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import math
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Literal

from core.monthly import month_index, month_label, month_start

if TYPE_CHECKING:
    from core.state import GameState

ERA_LEXICON = json.loads(
    (Path(__file__).resolve().parents[1] / "config/chronicle_lexicon.json").read_text(encoding="utf-8")
)
ERAS = tuple(ERA_LEXICON["eras"])
# These are editorial boundaries, not new simulation eras or tech prerequisites.
TECH_ERAS = {
    "iron": 1, "laws": 1, "masonry_bridges": 2, "civil_service": 2,
    "manufacturing": 3, "gunpowder": 3, "siege_artillery": 3,
    "oceanic_navigation": 3, "centralization": 3, "mercantilism": 3,
    "universities": 4, "steam_power": 5,
}
CAMPAIGN = {
    "battle", "war_declared", "peace_accepted", "peace_signed", "peace_treaty",
    "siege", "siege_started", "siege_joined", "siege_lifted", "city_fallen",
    "realm_annexed", "annexation",
}
PEACE = {"peace_accepted", "peace_signed", "peace_treaty"}
ANNEXATION = {"realm_annexed", "annexation"}
FACT_EVENTS = CAMPAIGN | {
    "research_completed", "era_advanced", "era_transition", "city_founded",
    "food_shortage", "stability_month", "stability_crisis", "hazard_impact",
    "situation_created", "situation_ended", "country_seceded",
}
Category = Literal["campaign", "crisis", "milestone", "era_transition", "situation"]
Importance = Literal["minor", "major", "landmark"]


@dataclass(frozen=True)
class FactCard:
    fact_id: str
    category: Category
    importance: Importance
    era_id: str
    start_day: int
    end_day: int
    start_label: str
    end_label: str
    actors: list[str]
    metrics: dict[str, Any]
    context_tags: list[str]
    summary_seed: str
    links: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChronicleEntry:
    entry_id: str
    fact_id: str
    granularity: Literal["timeline", "milestone"]
    era_id: str
    date_label: str
    title: str
    body: str
    epilogue: str
    source_mode: Literal["mock", "llm"]
    links: dict[str, Any]


def _digest(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def fact_revision(fact: FactCard) -> str:
    """An ongoing campaign keeps its identity, but newly recorded facts invalidate its prose."""
    return _digest([asdict(fact), ERA_LEXICON])


def _names(state):
    names = {cid: polity.get("name", cid) for cid, polity in state.world.polities.items()}
    names.update(getattr(state, "country_names", {}))
    names.update({cid: country.name for cid, country in state.countries.items()})
    return names


def _pair(event):
    actors = event.get("attacker") or event.get("sender"), (
        event.get("defender") or event.get("fallen") or event.get("target")
    )
    return tuple(sorted(actors)) if all(isinstance(cid, str) for cid in actors) else ()


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _amount(value):
    return str(int(value)) if isinstance(value, int) or value.is_integer() else str(value)


def _coord(event):
    tile = event.get("center") or event.get("tile")
    if isinstance(tile, dict) and all(type(tile.get(key)) is int for key in ("col", "row")):
        return [tile["col"], tile["row"]]
    return None


def _campaign(groups, names):
    battles = [event for event in groups if event["type"] == "battle"]
    losses = defaultdict(list)
    for battle in battles:
        for side in ("attacker", "defender"):
            loss = battle.get(f"{side}_loss")
            if _number(loss) and battle.get(side):
                losses[battle[side]].append(loss)
    cities = [e for e in groups if e["type"] == "city_fallen"]
    taken = [e for e in battles if e.get("captured")]
    treaties = [e for e in groups if e["type"] in PEACE]
    annexed = [e for e in groups if e["type"] in ANNEXATION]
    pair = _pair(groups[0])
    label = "与".join(names.get(cid, cid) for cid in pair)
    details = []
    if battles:
        details.append(f"案卷记载 {len(battles)} 场交战")
    if losses:
        details.append("已记载的部队损失为" + "、".join(
            f"{names.get(cid, cid)} {_amount(sum(losses[cid]))} 支" for cid in sorted(losses)
        ))
    if taken:
        details.append(f"战斗中记录 {len(taken)} 次地块易手")
    if cities:
        details.append("城池易主记录涉及" + "、".join(e.get("city") or e.get("city_id") or "未具名城池" for e in cities))
    last = groups[-1]
    if annexed:
        fallen = last.get("fallen") or last.get("defender")
        winner = last.get("attacker")
        outcome = f"{names.get(fallen, fallen)}被{names.get(winner, winner)}吞并"
    elif treaties:
        outcome = "双方签订和平协议"
    elif last["type"] == "siege_lifted":
        outcome = "记录止于解除围城"
    elif cities or taken:
        outcome = "案卷记录了控制权变动，未载和约"
    elif any(e["type"] == "war_declared" for e in groups):
        outcome = "双方进入战争状态，案卷尚无结局"
    else:
        outcome = "案卷未载最终结局"
    metrics = {
        "battles": len(battles), "casualties_by_country": {cid: sum(rows) for cid, rows in sorted(losses.items())},
        "tile_capture_events": len(taken), "captured_cities": [e.get("city") or e.get("city_id") for e in cities],
        "outcome": outcome,
    }
    sieges = [e for e in groups if e["type"] in {"siege", "siege_started"}]
    if sieges:
        metrics["sieges"] = len(sieges)
        details.append(f"记载 {len(sieges)} 次围城")
    # Keep verbatim terms, not a fictitious total of tribute actually paid.
    tribute = []
    for event in [*battles, *cities]:
        rows = event.get("tribute")
        if rows:
            tribute.extend(rows if isinstance(rows, list) else [rows])
    if tribute:
        metrics["recorded_tribute_terms"] = deepcopy(tribute)
    if annexed:
        metrics["annexation"] = {k: deepcopy(last[k]) for k in ("fallen", "tiles", "population", "treasury", "food", "cities") if k in last}
    elif cities:
        metrics["city_transfers"] = [
            {k: e[k] for k in ("city_id", "city", "tiles", "population") if k in e} for e in cities
        ]
    summary = f"{label}的冲突入册。" + ("；".join(details) + "。" if details else "") + outcome + "。"
    return metrics, summary, "landmark" if annexed else "major" if battles or cities or treaties else "minor"


def _campaign_groups(events, gap):
    active = {}
    for event in events:
        if event["type"] not in CAMPAIGN:
            continue
        pair = _pair(event)
        if not pair:
            continue
        group = active.get(pair)
        if group and (event["day"] - group[-1]["day"] > gap or (
            event["type"] == "war_declared" and group[-1]["type"] in PEACE
        )):
            yield active.pop(pair)
        active.setdefault(pair, []).append(event)
        if event["type"] in PEACE | ANNEXATION:
            yield active.pop(pair)
    yield from active.values()


def _crisis_periods(events, ledger, cutoff):
    """Use recorded shortages, overriding the latest month with actual totals when available."""
    months = defaultdict(lambda: defaultdict(dict))
    for event in events:
        cid = event.get("country_id")
        if not cid:
            continue
        day = event["day"]
        index = month_index(day)
        if event["type"] == "food_shortage":
            record = months[cid][index]
            for target, source in (("shortage", "shortage_units"), ("population_loss", "population_loss")):
                value = event.get(source)
                if _number(value):
                    record[target] = record.get(target, 0) + value
            record.setdefault("first", day)
            record["last"] = day
        elif event["type"] == "stability_month":
            months[cid][index]["stability"] = event
    if ledger and ledger.get("end_day", cutoff + 1) <= cutoff:
        for cid, row in ledger.get("countries", {}).items():
            if not row.get("food_shortage", 0) and not row.get("population_loss", 0):
                continue
            record = months[cid][ledger["month_index"]]
            record.update(shortage=row.get("food_shortage", 0), population_loss=row.get("population_loss", 0))
            record.setdefault("first", ledger["start_day"])
            record.setdefault("last", ledger["end_day"] - 1)
    for cid, rows in months.items():
        run = []
        previous = None
        for index, row in sorted(rows.items()):
            if run and (index != run[-1][0] + 1 or not row.get("shortage", 0)):
                yield cid, run
                run = []
            if row.get("shortage", 0):
                run.append((index, row))
            current = row.get("stability")
            if current:
                if previous and month_index(previous["day"]) + 1 == index:
                    metrics = {}
                    for key in ("stability", "population"):
                        a, b = previous.get(key), current.get(key)
                        if _number(a) and _number(b) and (a - b >= 10 if key == "stability" else a > 0 and b <= a * 0.95):
                            metrics[key] = [a, b]
                    if metrics:
                        yield cid, (previous, current, metrics)
                previous = current
        if run:
            yield cid, run


def extract_fact_cards(
    state: GameState, *, since_day: int = 0, campaign_gap_days: int = 90
) -> list[FactCard]:
    """Rebuild chronicles from the dated event stream, without altering its cursor or records."""
    if campaign_gap_days < 0:
        raise ValueError("campaign gap must be non-negative")
    events = sorted(
        (dict(event, _sequence=event.get("sequence", i)) for i, event in enumerate(state.event_log, 1)
         if event.get("type") in FACT_EVENTS and type(event.get("day")) is int and event["day"] <= state.day_index),
        key=lambda event: (event["day"], event["_sequence"]),
    )
    names = _names(state)
    cards = []
    era = 0 if state.start_era_index <= 2 else 1 if state.start_era_index <= 5 else 2
    era_changes = [((-1, -1), era)]
    for event in events:
        if event["type"] == "research_completed":
            reached = TECH_ERAS.get(event.get("node"), 1 if event.get("field") == "bronze_metallurgy" and event.get("level") == 3 else era)
        elif event["type"] in {"era_advanced", "era_transition"} and event.get("era_id") in ERAS:
            reached = ERAS.index(event["era_id"])
        else:
            continue
        if reached > era:
            era = reached
            era_changes.append(((event["day"], event["_sequence"]), era))
    era_dates = [key for key, _ in era_changes]
    observed_ends = {e.get("situation_id"): e["day"] for e in events if e["type"] == "situation_ended"}
    situations = {
        e["situation_id"]: {
            "start_day": e["day"],
            "preset_id": e.get("preset_id") or (e.get("event") or {}).get("preset_id"),
            "participants": [cid for cid in (e.get("country_id"), (e.get("event") or {}).get("partner_id")) if cid],
        }
        for e in events if e["type"] == "situation_created" and e.get("situation_id")
    }
    situations.update(state.situations)

    def add(category, importance, start, end, ids, metrics, summary, identity, *, sequence=math.inf, coord=None):
        if end < since_day:
            return
        ids = list(dict.fromkeys(cid for cid in ids if cid))
        era_id = ERAS[era_changes[bisect_right(era_dates, (end, sequence)) - 1][1]]
        tags = []
        for sid, item in situations.items():
            finish = observed_ends.get(sid, item.get("ended_day"))
            if item["start_day"] <= end and (finish is None or finish >= start) and item.get("preset_id"):
                tags.append(f'{item["preset_id"]}_active')
        links = {"country_ids": ids, "day_index": end}
        if coord is not None:
            links["tile"] = coord
        if sequence != math.inf:
            links["event_sequence"] = sequence
        cards.append(FactCard(
            _digest([state.world.sha256, state.seed, state.start_astronomical_year, category, identity])[:24],
            category, importance, era_id, start, end,
            month_label(start, state.start_astronomical_year), month_label(end, state.start_astronomical_year),
            [f"{names.get(cid, cid)}（{cid}）" if names.get(cid, cid) != cid else cid for cid in ids],
            metrics, sorted(set(tags)), summary, links,
        ))

    for group in _campaign_groups(events, campaign_gap_days):
        first, last = group[0], group[-1]
        metrics, summary, importance = _campaign(group, names)
        tile = next((p for event in reversed(group) if (p := _coord(event)) is not None), None)
        add("campaign", importance, first["day"], last["day"], _pair(first), metrics, summary,
            first["_sequence"], sequence=last["_sequence"], coord=tile)

    transitions = {key: index for key, index in era_changes[1:]}
    for event in events:
        kind, day, seq = event["type"], event["day"], event["_sequence"]
        cid = event.get("country_id")
        name = names.get(cid, cid) or "世界"
        key = (day, seq)
        if key in transitions:
            label = ERA_LEXICON["eras"][ERAS[transitions[key]]]["label"]
            if kind == "research_completed" and event.get("name"):
                detail = f"{name}完成「{event['name']}」的研究。"
            elif kind == "era_advanced" and event.get("era_name"):
                detail = f"{name}步入「{event['era_name']}」。"
            else:
                detail = f"{name}的时代变更已记入日志。"
            add("era_transition", "landmark", day, day, [cid], {"era": label, "technology": event.get("name")},
                f"{detail}编年史自此采用「{label}」。", seq, sequence=seq)
        elif kind == "research_completed":
            technology = event.get("name") or event.get("node") or event.get("field")
            if technology:
                importance = "major" if event.get("node") in TECH_ERAS or (event.get("level") or 0) >= 3 else "minor"
                add("milestone", importance, day, day, [cid], {"technology": technology},
                    f"{name}完成「{technology}」的研究。", seq, sequence=seq)
        elif kind == "country_seceded":
            parent_id = event.get("parent_id")
            rebel_id = event.get("rebel_id")
            parent_name = names.get(parent_id) or event.get("parent_name") or parent_id
            rebel_name = names.get(rebel_id) or event.get("rebel_name") or rebel_id
            city_names = "、".join(event.get("city_names") or event.get("cities") or [])
            pop = int(event.get("population") or 0)
            actors = [a for a in (parent_id, rebel_id) if isinstance(a, str)]
            add(
                "crisis", "landmark", day, day, actors,
                {"tiles_count": int(event.get("tiles_count") or 0), "population": pop},
                f"{parent_name}边疆动荡失控，{city_names}等地举旗独立，新政权「{rebel_name}」（人口 {pop}）就此诞生并与母国开战。",
                seq,
                sequence=seq,
                coord=event.get("capital"),
            )
        elif kind == "city_founded":
            metrics = {k: event[k] for k in ("name", "population", "tiles") if k in event}
            detail = f"{name}建立「{event.get('name') or event.get('city_id') or '新城'}」。"
            if _number(metrics.get("population")):
                detail += f"建城时登记人口 {_amount(metrics['population'])}。"
            add("milestone", "major", day, day, [cid], metrics, detail, seq, sequence=seq, coord=_coord(event))
        elif kind in {"hazard_impact", "stability_crisis"}:
            hazard = {"drought": "旱灾", "flood": "洪水", "earthquake": "地震"}.get(event.get("hazard_type"), "灾害")
            title = hazard if kind == "hazard_impact" else "稳定危机"
            metrics = {k: event[k] for k in ("food_loss", "treasury_loss", "stability", "population_loss") if _number(event.get(k))}
            metrics["crisis_type"] = title
            effects = "、".join(f"{label} {_amount(metrics[k])}" for k, label in (
                ("food_loss", "粮食损失"), ("treasury_loss", "财政损失"),
                ("stability", "稳定度"), ("population_loss", "人口损失")) if k in metrics)
            summary = f"{name}记录到{title}。" + (f"当期记录为{effects}。" if effects else "")
            add("crisis", "major", day, day, [cid], metrics, summary, seq, sequence=seq)
        elif kind in {"situation_created", "situation_ended"}:
            sid = event.get("situation_id")
            item = situations.get(sid, {})
            parameters = event.get("event") or {}
            intensity = parameters.get("intensity")
            if kind == "situation_created" and (intensity != 3 or sid in observed_ends or item.get("status") == "ended"):
                continue
            from core.situations import PRESETS
            preset = event.get("preset_id") or item.get("preset_id") or parameters.get("preset_id")
            title = item.get("name") or PRESETS.get(preset, {}).get("name") or preset or "观众事态"
            ids = item.get("participants") or [cid, parameters.get("partner_id")]
            metrics = {"situation_id": sid, "preset_id": preset, "name": title}
            if kind == "situation_ended":
                reason = event.get("reason") or "事态结束"
                summary = f"{name}的「{title}」事态结束。日志记载：{reason}。"
                initial, final = item.get("initial"), item.get("final")
                if initial and final:
                    delta = {k: round(final[k] - initial[k], 6) for k in ("population", "stability", "treasury")
                             if _number(initial.get(k)) and _number(final.get(k))}
                    metrics["observed_change"] = delta
                    changes = "、".join(f"{label} {'+' if delta[k]>0 else ''}{_amount(delta[k])}" for k, label in (
                        ("population", "人口"), ("stability", "稳定度"), ("treasury", "国库")) if k in delta)
                    if changes:
                        summary += f"同期净变化为{changes}，其中可能包含其他因素。"
            else:
                metrics["intensity"] = intensity
                summary = f"观众向{name}施加「{title}」。记录强度为 {intensity}。"
            add("situation", "major", item.get("start_day", day), day, ids, metrics, summary,
                sid or seq, sequence=seq)

    for cid, records in _crisis_periods(events, state.monthly_ledger, state.day_index):
        name = names.get(cid, cid)
        if isinstance(records, tuple):
            first, last, metrics = records
            changes = "、".join(f"{label}从 {_amount(metrics[k][0])} 降至 {_amount(metrics[k][1])}"
                               for k, label in (("population", "人口"), ("stability", "稳定度")) if k in metrics)
            add("crisis", "major", first["day"], last["day"], [cid], metrics,
                f"{name}相邻月报记录到显著下滑。{changes}。", ["drop", cid, last["_sequence"]], sequence=last["_sequence"])
            continue
        shortage = round(sum(row["shortage"] for _, row in records), 6)
        loss = sum(row.get("population_loss", 0) for _, row in records)
        if len(records) < 2 and not loss:
            continue
        first_index, first = records[0]
        last_index, last = records[-1]
        metrics = {"shortage_months": len(records), "food_shortage": shortage, "population_loss": loss}
        add("crisis", "major", first.get("first", month_start(first_index)), last.get("last", month_start(last_index)),
            [cid], metrics, f"{name}在连续 {len(records)} 个月有缺粮记录。累计缺粮 {_amount(shortage)} 单位，已登记人口损失 {_amount(loss)}。",
            ["shortage", cid, first_index])

    return sorted(cards, key=lambda card: (card.end_day, card.links.get("event_sequence", math.inf), card.fact_id))


_TOPICS = {
    "campaign": ("army", "交战纪要"), "crisis": ("crisis", "危机纪要"),
    "milestone": ("settlement", "发展纪要"), "era_transition": ("weaponry", "新卷启封"),
    "situation": ("economy", "事态卷宗"),
}


def grounded_copy(fact: FactCard, lexicon=ERA_LEXICON) -> dict[str, tuple[str, ...]]:
    """Finite copy choices. Era descriptors organize the archive, and assert no new facts."""
    era = lexicon["eras"][fact.era_id]
    term_key, topic = _TOPICS[fact.category]
    term = era["terms"][term_key]
    if fact.category == "campaign" and fact.actors:
        topic = "与".join(fact.actors) + "交战纪要"
    elif fact.category in {"milestone", "situation"}:
        topic = fact.metrics.get("technology") or fact.metrics.get("name") or topic
    elif fact.category == "crisis":
        topic = fact.metrics.get("crisis_type") or topic
    date = fact.start_label if fact.start_label == fact.end_label else f"{fact.start_label}至{fact.end_label}"
    return {
        "title": (f"{term} · {topic}", f"{topic} · {term}"),
        "body": (
            f"案卷所记时段为{date}。{fact.summary_seed}",
            f"{date}的记载收入本卷。{fact.summary_seed}",
        ),
        "epilogue": tuple(lexicon["observer_epilogues"][fact.category]),
    }


def accepts_copy(copy, fact: FactCard) -> bool:
    options = grounded_copy(fact)
    return isinstance(copy, dict) and set(copy) == set(options) and all(
        copy[key] in values for key, values in options.items()
    )


def render_mock_entry(fact: FactCard, lexicon=ERA_LEXICON) -> ChronicleEntry:
    choices = grounded_copy(fact, lexicon)
    index = int(_digest(fact.fact_id), 16)
    date = fact.start_label if fact.start_label == fact.end_label else f"{fact.start_label}—{fact.end_label}"
    return ChronicleEntry(
        f"chronicle-{fact.fact_id}", fact.fact_id, "timeline" if fact.importance == "minor" else "milestone",
        fact.era_id, date, *(options[index % len(options)] for options in choices.values()),
        "mock", {"day_index": fact.end_day, **deepcopy(fact.links)},
    )


def render_saved_entry(fact: FactCard, saved: dict | None) -> ChronicleEntry:
    fallback = render_mock_entry(fact)
    if saved is None or saved.get("revision") != fact_revision(fact):
        return fallback
    copy = saved.get("copy")
    return replace(fallback, **copy, source_mode="llm") if accepts_copy(copy, fact) else fallback


def filter_cards(cards, *, era=None, country_id=None, importance=None):
    if era and era not in ERAS:
        raise ValueError("未知编年史时代")
    if importance and importance not in {"minor", "major", "landmark"}:
        raise ValueError("未知编年史重要程度")
    return [
        card for card in cards if (not era or card.era_id == era)
        and (not country_id or country_id in card.links["country_ids"])
        and (not importance or card.importance == importance)
    ]


def _markdown(value: str) -> str:
    return re.sub(r"([\\`*_{}\[\]()#+.!|<>])", r"\\\1", " ".join(value.split()))


def export_chronicle_markdown(entries: list[ChronicleEntry], state: GameState) -> str:
    lines = ["# Project Eos 世界编年史", "", f"记录截至 {month_label(state.day_index, state.start_astronomical_year)}。", ""]
    if not entries:
        lines.append("本次筛选没有已成卷的记录。")
    for era_id in ERAS:
        volume = [entry for entry in entries if entry.era_id == era_id]
        if not volume:
            continue
        lines.extend([f'## {ERA_LEXICON["eras"][era_id]["label"]}', ""])
        for entry in sorted(volume, key=lambda row: row.links["day_index"]):
            marker = "大事记" if entry.granularity == "milestone" else "时间线"
            lines.extend([f"### {_markdown(entry.date_label)} · {marker} · {_markdown(entry.title)}", "",
                          _markdown(entry.body), "", f"> {_markdown(entry.epilogue)}", ""])
    return "\n".join(lines) + "\n"
