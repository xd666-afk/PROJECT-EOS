"""Local-only real-time observer for the existing Project Eos simulation."""
from __future__ import annotations

import argparse
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from dataclasses import asdict
from urllib import error, request
from urllib.parse import parse_qs, urlparse
from core import chronicle, monthly
import webbrowser

from agents.heuristic import HeuristicAgent
from agents.historian import HistorianNarrator
from agents.llm_adapter import (
    BudgetExceeded,
    CallBudget,
    LLMSettings,
    OpenAICompatibleAgent,
    load_agents,
)
from agents.personality import normalize_personality, personality_definition, personality_label
from agents.providers import provider_payload, resolve_simple_settings
from agents.scheduler import AgentScheduler
from core.city_plan import plan_tools_payload
from core.flags import catalog_payload, generate_flag, validate_flag
from core.messages import compose_ruler_messages, record_ruler_messages
from core.military import Military
from core.simulation import Simulation
from map_sizes import DEFAULT_MAP_SIZE, MAP_SIZES, map_size_spec

import sys

BASE_DIR = (
    Path(sys._MEIPASS)
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parent
)
DATA_DIR = (
    Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ProjectEos"
    if getattr(sys, "frozen", False)
    else BASE_DIR / "runs"
)
DASHBOARD_HTML = BASE_DIR / "dashboard.html"
SAVE_DIR = DATA_DIR / "saves"
API_PRESETS = [
    {"id": "deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    {"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    {"id": "siliconflow", "label": "硅基流动 (SiliconFlow)", "base_url": "https://api.siliconflow.cn/v1", "model": "deepseek-ai/DeepSeek-V3"},
    {"id": "ollama", "label": "本地 Ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:14b"},
    {"id": "custom", "label": "自定义 OpenAI 兼容", "base_url": "", "model": ""},
]


def _mask_api_key(key: str) -> str:
    cleaned = str(key or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "*" * len(cleaned)
    return f"{cleaned[:4]}***{cleaned[-4:]}"
ASSETS_DIR = BASE_DIR / "assets"
COUNTRY_COLORS = {
    "ELAR": "#e7b45f",
    "MARIS": "#63b1c9",
    "VAYR": "#d97f75",
    "SAHAR": "#b98bcb",
}
COUNTRY_NAMES = {
    "ELAR": "埃兰河谷城邦联盟",
    "MARIS": "玛瑞斯海湾城邦",
    "VAYR": "维尔山麓诸侯",
    "SAHAR": "萨赫尔河岸王国",
}
FALLBACK_PALETTE = [
    "#e7b45f", "#63b1c9", "#d97f75", "#b98bcb",
    "#8fbf7f", "#d6a36f", "#7f9ed6", "#c98fae",
    "#9fc9b4", "#c4b56f", "#aa8fd1", "#d68a8a",
]


def load_key_file(path: Path) -> None:
    """Inject one local key into this process without printing or persisting it."""
    text = path.read_text(encoding="utf-8-sig").strip()
    keys = re.findall(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}", text)
    if not keys and re.fullmatch(r"[A-Za-z0-9_-]{16,}", text):
        keys = [text]
    if len(keys) != 1:
        raise RuntimeError("API key file must contain exactly one key")
    os.environ.setdefault("EOS_API_KEY", keys[0])


def project_world(world_data: dict) -> dict:
    """Compact tile table the canvas draws, shared by the live map and the painter."""
    metadata = world_data["metadata"]
    polities = []
    for index, (country_id, polity) in enumerate(
            {polity["id"]: polity for polity in world_data["polities"]}.items()):
        polities.append({
            "id": country_id,
            "name": polity["name"],
            "color": (
                polity.get("color")
                or COUNTRY_COLORS.get(country_id)
                or FALLBACK_PALETTE[index % len(FALLBACK_PALETTE)]
            ),
            "archetype": polity.get("type"),
            "capital": polity["capital"],
            **({"flag": polity["flag"]} if polity.get("flag") is not None else {}),
        })
    tiles = [
        [
            tile["col"], tile["row"], 1 if tile["land"] else 0,
            tile["biome"], tile["owner_id"] or "", 1 if tile["river"] else 0,
            [tile["downstream"]["col"], tile["downstream"]["row"]]
            if tile.get("downstream") else None,
            tile["elevation_m"], tile["annual_precip_mm"],
            tile["annual_mean_temp_c"], round(tile.get("slope", 0), 4),
            1 if tile.get("lake") else 0,
        ]
        for tile in world_data["tiles"]
    ]
    return {
        "metadata": {
            "grid_width": metadata["grid_width"],
            "grid_height": metadata["grid_height"],
            "map_size": metadata.get("map_size"),
            "map_size_label": metadata.get("map_size_label"),
            "cell_area_km2": metadata["cell_area_km2"],
            "hex_radius_km": metadata["hex_radius_km"],
            "schema_version": metadata.get("schema_version", 1),
            "generator": metadata.get("generator", "mapgen_v1"),
            "terrain_mode": metadata.get("terrain_mode"),
            "hydrology_model": metadata.get("hydrology_model"),
            "river_depth_model": metadata.get("river_depth_model"),
            "seed": metadata.get("seed"),
            "terrain_texture_url": (
                f"/api/terrain?seed={metadata.get('seed')}"
                if metadata.get("terrain_texture") else None
            ),
        },
        "polities": polities,
        "tiles": tiles,
        "river_cells": world_data.get("river_cells", []),
        "lake_cells": world_data.get("lake_cells", []),
        "world_summary": world_data.get("world_summary", {}),
        "road_cells": world_data.get("road_cells", []),
        "rendering": world_data.get("rendering", {}),
    }


class LiveSession:
    def __init__(
        self,
        speed: float = 1.0,
        maximum_day: int = 365,
        paused: bool = False,
        scheduler: AgentScheduler | None = None,
        budget: CallBudget | None = None,
        agent_meta: dict | None = None,
        load_path: Path | None = None,
        historian: HistorianNarrator | None = None,
    ) -> None:
        self.lock = threading.RLock()
        self.scheduler = scheduler
        self.budget = budget or CallBudget()
        self.historian = historian or HistorianNarrator()
        self._historian_lock = threading.Lock()
        self.agent_meta = agent_meta or {}
        from core.state import DEFAULT_RULES

        # The painter prices marches with the same rules table the engine will load, so the
        # draft never needs a running simulation to answer "how many days is that?".
        self.rules = json.loads(DEFAULT_RULES.read_text(encoding="utf-8"))
        self.player_country: str | None = None
        self.current_save_id: str | None = None
        self.current_save_name: str | None = None
        self.load_path = load_path
        self.simulation = self._new_simulation()
        self._sync_personality_meta()
        if budget is None and historian is None:
            self._restore_local_api_settings()
        self._message_cursor = len(self.simulation.state.event_log)
        self._last_message_days: dict[str, int] = {}
        self.speed = speed
        from core import monthly
        self.maximum_day = monthly.after_months(self.simulation.state.day_index,max(1,round(maximum_day*12/365)))
        self.paused = paused
        self.finished = False
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

    def _new_simulation(self) -> Simulation:
        simulation = (
            Simulation.load(self.load_path, use_mock_agents=True)
            if self.load_path else Simulation.new(use_mock_agents=True)
        )
        if self.scheduler is None:
            self.scheduler = simulation.scheduler
        else:
            simulation.scheduler = self.scheduler
            simulation.engine.planner = self.scheduler
        self.scheduler.set_player_country(self.player_country)
        from core import monthly
        monthly.enable(simulation.state)
        return simulation

    def _emit_ruler_messages(self) -> None:
        state = self.simulation.state
        start = self._message_cursor
        self._message_cursor = len(state.event_log)
        if start >= len(state.event_log):
            return
        messages = compose_ruler_messages(
            state,
            state.event_log[start:],
            self._last_message_days,
            self.player_country,
        )
        record_ruler_messages(state, messages)

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            should_save = False
            with self.lock:
                if not self.paused and self.simulation.state.day_index < self.maximum_day:
                    self.simulation.step_months(1)
                    self._emit_ruler_messages()
                    day = self.simulation.state.day_index
                    if day >= self.maximum_day:
                        self.maximum_day = monthly.after_months(self.maximum_day, 12)
                        should_save = True
                    else:
                        should_save = True
                speed = self.speed
            if should_save:
                self.save_current()
            self._stop.wait(max(0.03, 1.0 / speed))

    def stop(self) -> None:
        self._stop.set()
        self.thread.join(timeout=2)
        self.save_current()

    def _save_meta_path(self, slot_id: str) -> Path:
        return SAVE_DIR / f"{slot_id}.meta.json"

    def save_current(self, name: str | None = None) -> dict:
        with self.lock:
            SAVE_DIR.mkdir(parents=True, exist_ok=True)
            if self.current_save_id is None:
                self.current_save_id = f"save_{int(time.time() * 1000)}_{self.simulation.state.seed}"
            if name:
                self.current_save_name = name[:50]
            if not self.current_save_name:
                self.current_save_name = f"{self.simulation.state.date['label']} 的世界"
            path = SAVE_DIR / f"{self.current_save_id}.json"
            self.simulation.state.save(path)
            meta = {
                "id": self.current_save_id,
                "name": self.current_save_name,
                "day": self.simulation.state.day_index,
                "month_number": monthly.month_index(self.simulation.state.day_index)+1,
                "time_unit": "month",
                "date": monthly.month_label(self.simulation.state.day_index,self.simulation.state.start_astronomical_year),
                "seed": self.simulation.state.seed,
                "map_size": self.simulation.state.world.data["metadata"].get("map_size"),
                "grid_width": self.simulation.state.world.data["metadata"]["grid_width"],
                "grid_height": self.simulation.state.world.data["metadata"]["grid_height"],
                "start_year": self.simulation.state.start_astronomical_year,
                "era": self.simulation.state.summary()["era"]["name"],
                "countries": {
                    key: value.name for key, value in self.simulation.state.countries.items()
                },
                "player_country": self.player_country,
                "saved_at": datetime.now(timezone.utc).isoformat(),
                "file": path.name,
            }
            self._save_meta_path(self.current_save_id).write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return meta

    def list_saves(self) -> list[dict]:
        SAVE_DIR.mkdir(parents=True, exist_ok=True)
        saves = []
        for meta_path in SAVE_DIR.glob("*.meta.json"):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if (SAVE_DIR / meta.get("file", "")).exists():
                saves.append(meta)
        saves.sort(key=lambda item: item.get("saved_at", ""), reverse=True)
        return saves

    def load_game(self, slot_id: str) -> dict:
        with self.lock:
            meta_path = self._save_meta_path(slot_id)
            if not meta_path.exists():
                return {"ok": False, "error": "存档不存在"}
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            save_path = SAVE_DIR / meta["file"]
            try:
                simulation = Simulation.load(save_path, use_mock_agents=True)
            except Exception as exc:
                return {"ok": False, "error": f"存档加载失败：{type(exc).__name__}"}
            preserved_agents = dict(self.scheduler.agents) if self.scheduler else {}
            preserved_meta = dict(self.agent_meta)
            from core import monthly
            monthly.enable(simulation.state)
            self.simulation = simulation
            # Keep the configured LLM seats across loads; a save must not silently
            # downgrade a model-controlled country to the heuristic controller.
            simulation.scheduler = AgentScheduler({
                country_id: agent
                for country_id, agent in preserved_agents.items()
                if country_id in simulation.state.countries
            })
            simulation.engine.planner = simulation.scheduler
            self.scheduler = simulation.scheduler
            self.agent_meta = {
                country_id: preserved_meta.get(
                    country_id,
                    {"mode": "mock", "provider": None, "model": None, "api_key_env": None},
                )
                for country_id in simulation.state.countries
            }
            self._sync_personality_meta()
            restored_player = meta.get("player_country")
            self.player_country = (
                restored_player
                if restored_player in simulation.state.countries
                else None
            )
            self.scheduler.set_player_country(self.player_country)
            self.paused = True
            self.finished = False
            self.maximum_day = monthly.after_months(simulation.state.day_index,12)
            self._message_cursor=len(simulation.state.event_log)
            self._last_message_days={}
            self.current_save_id = slot_id
            self.current_save_name = meta.get("name")
            return {"ok": True, "save": meta}

    def delete_save(self, slot_id: str) -> dict:
        with self.lock:
            meta_path = self._save_meta_path(slot_id)
            if not meta_path.exists():
                return {"ok": False, "error": "存档不存在"}
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            (SAVE_DIR / meta["file"]).unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            if slot_id == self.current_save_id:
                self.current_save_id = None
                self.current_save_name = None
            return {"ok": True}

    def control(self, action: str, value: object = None) -> dict:
        with self.lock:
            if action == "pause":
                self.paused = True
            elif action == "resume":
                if self.finished:
                    return {"ok": False, "error": "本轮已完成，请使用单步继续观察"}
                self.paused = False
            elif action in {"step","step_month"}:
                self.simulation.step_months(1)
                self._emit_ruler_messages()
                self.save_current()
                if self.simulation.state.day_index >= self.maximum_day:
                    self.maximum_day = monthly.after_months(self.maximum_day, 12)
            elif action == "speed":
                speed = float(value)
                if not 0.25 <= speed <= 64:
                    return {"ok": False, "error": "速度必须在 0.25 到 64 日/秒"}
                self.speed = speed
            elif action == "take_control":
                if value not in self.simulation.state.countries:
                    return {"ok": False, "error": "unknown country"}
                self.player_country = str(value)
                self.scheduler.set_player_country(self.player_country)
                for city in self.simulation.state.countries[self.player_country].cities:
                    city.managed_by = "manual"
                self.paused = True
                self.simulation.state.record(
                    "control_changed", country_id=self.player_country, mode="player"
                )
            elif action == "observe":
                seat = self.simulation.state.countries.get(self.player_country or "")
                for city in (seat.cities if seat is not None else []):
                    if city.managed_by == "manual":
                        city.managed_by = "ai"
                self.player_country = None
                self.scheduler.set_player_country(None)
                self.simulation.state.record("control_changed", country_id=None, mode="observer")
            elif action == "extend_round":
                from core.monthly import after_months
                self.maximum_day = after_months(self.maximum_day,12)
                self.finished = False
                self.paused = True
            elif action == "reset":
                paused = self.paused
                self.simulation = self._new_simulation()
                self.maximum_day=monthly.after_months(self.simulation.state.day_index,12)
                self._message_cursor = len(self.simulation.state.event_log)
                self._last_message_days = {}
                self.paused = paused
                self.finished = False
            else:
                return {"ok": False, "error": "unknown control"}
            return {
                "ok": True,
                "paused": self.paused,
                "speed": self.speed,
                "player_country": self.player_country,
            }

    def set_country_flag(self, country_id: str, flag, randomize: bool = False) -> dict:
        if not isinstance(country_id, str) or not isinstance(randomize, bool):
            raise ValueError("请提供国家编号和有效的随机选项。")
        with self.lock:
            state = self.simulation.state
            country = state.countries.get(country_id)
            if country is None:
                raise ValueError("找不到这个国家。")
            previous = country.flag
            if randomize:
                polity = state.world.polities[country_id]
                flag = generate_flag(secrets.randbits(64), country_id, polity.get("color"), polity.get("type"))
            country.flag = validate_flag(flag) if flag is not None else None
            try:
                if self.current_save_id is not None:
                    self.save_current()
            except OSError as exc:
                country.flag = previous
                raise ValueError("旗帜保存失败，请检查存档目录后重试。") from exc
            return {"ok": True, "country_id": country_id, "flag": deepcopy(country.flag)}

    def start_new_game(
        self,
        countries: list[dict] | None,
        base_seed: int | None,
        save_name: str | None = None,
        start_astronomical_year: int = -799,
        draft: dict | None = None,
        map_size: str = DEFAULT_MAP_SIZE,
    ) -> dict:
        from mapgen import generate_fair_world, normalize_countries

        with self.lock:
            if draft is not None:
                from mapgen_custom import build_world_from_draft, write_draft_world

                world = build_world_from_draft(draft, seed=base_seed)
                path = write_draft_world(world, output_dir=SAVE_DIR.parent / "worlds")
            else:
                map_size_spec(map_size)
                normalized = normalize_countries(countries)
                world, path = generate_fair_world(
                    normalized,
                    base_seed=base_seed,
                    generation_version="v3",
                    map_size=map_size,
                    output_dir=SAVE_DIR.parent / "worlds",
                )
            simulation = Simulation.new(world_path=path, seed=world["metadata"]["seed"])
            start_era = simulation.state.configure_starting_era(start_astronomical_year)
            from core import monthly
            monthly.enable(simulation.state)
            self.simulation = simulation
            self._message_cursor = len(simulation.state.event_log)
            self._last_message_days = {}
            self.scheduler = simulation.scheduler
            self.agent_meta = {
                country_id: {
                    "mode": "mock", "provider": None, "model": None,
                    "api_key_env": None,
                    "personality": normalize_personality(
                        simulation.state.countries[country_id].personality
                    ),
                }
                for country_id in (p["id"] for p in world["polities"])
            }
            self.scheduler.set_player_country(None)
            self.player_country = None
            self.paused = True
            self.finished = False
            self.maximum_day = 365
            self._message_cursor = len(simulation.state.event_log)
            self._last_message_days = {}
            self.current_save_id = None
            self.current_save_name = None
            simulation.state.record(
                "world_generated",
                seed=world["metadata"]["seed"],
                fairness=world["metadata"]["fairness"]["score"],
            )
            draft_name = world["metadata"].get("draft_name")
            default_name = save_name or (
                f"手绘世界 {draft_name} {world['metadata']['seed']}" if draft_name
                else f"新世界 {world['metadata']['seed']}"
            )
            save = self.save_current(default_name)
            return {
                "ok": True,
                "seed": world["metadata"]["seed"],
                "generator": world["metadata"].get("generator"),
                "map_size": world["metadata"].get("map_size"),
                "grid_width": world["metadata"]["grid_width"],
                "grid_height": world["metadata"]["grid_height"],
                "fairness": world["metadata"]["fairness"],
                "countries": {p["id"]: p["name"] for p in world["polities"]},
                "path": str(path),
                "save": save,
                "start_year": start_astronomical_year,
                "start_era": start_era,
            }

    def _sync_personality_meta(self) -> None:
        for country_id, country in self.simulation.state.countries.items():
            meta = self.agent_meta.setdefault(
                country_id,
                {"mode": "mock", "provider": None, "model": None, "api_key_env": None},
            )
            meta["personality"] = normalize_personality(
                getattr(country, "personality", meta.get("personality"))
            )
            country.personality = meta["personality"]

    def agent_payload(self) -> dict:
        with self.lock:
            for cid, c in self.simulation.state.countries.items():
                self.agent_meta.setdefault(
                    cid,
                    {"mode": "mock", "provider": "mock", "model": "heuristic", "personality": c.personality},
                )
            countries = {}
            for country_id, meta in self.agent_meta.items():
                env_name = meta.get("api_key_env") or f"EOS_AGENT_{country_id}_API_KEY"
                if meta.get("provider_id"):
                    configured = bool(os.environ.get(env_name))
                else:
                    configured = bool(
                        os.environ.get(env_name) or os.environ.get("EOS_API_KEY")
                    )
                last_call = next(
                    (
                        event
                        for event in reversed(self.simulation.state.event_log)
                        if event["type"] == "llm_call"
                        and event.get("country_id") == country_id
                        and event.get("sequence", 0)
                        > meta.get("configured_sequence", 0)
                    ),
                    None,
                )
                realm = self.simulation.state.countries.get(country_id)
                personality = (
                    getattr(realm, "personality", None)
                    or meta.get("personality")
                    or "neutral"
                )
                countries[country_id] = {
                    **meta,
                    "eliminated": country_id in self.simulation.state.eliminated,
                    "personality": normalize_personality(personality),
                    "personality_label": personality_label(personality),
                    "api_key_env": env_name,
                    "key_configured": (
                        meta.get("mode") == "openai_compatible" and configured
                    ),
                    "last_call": (
                        {
                            "status": last_call.get("status"),
                            "error_type": last_call.get("error_type"),
                            "http_status": last_call.get("http_status"),
                            "day": last_call.get("day"),
                            "date": last_call.get("date"),
                        }
                        if last_call else None
                    ),
                }
            return {
                "countries": countries,
                "providers": provider_payload(),
                "budget": self.budget.summary(),
                "player_country": self.player_country,
            }

    def diary_payload(self, country_id: str | None = None, limit: int = 80) -> dict:
        with self.lock:
            entries = [
                deepcopy(event)
                for event in self.simulation.state.event_log
                if event["type"] in {"llm_diary", "ruler_message"}
                and (country_id is None or event.get("country_id") == country_id)
            ][-limit:]
            return {
                "entries": entries,
                "countries": {
                    key: {
                        "name": value.name,
                        "mode": self.agent_meta.get(key, {}).get("mode", "mock"),
                        "provider": self.agent_meta.get(key, {}).get("provider"),
                        "model": self.agent_meta.get(key, {}).get("model"),
                    }
                    for key, value in self.simulation.state.countries.items()
                },
            }

    def configure_agent(self, country_id: str, settings: dict) -> dict:
        with self.lock:
            if country_id not in self.simulation.state.countries:
                return {"ok": False, "error": "unknown country"}
            country = self.simulation.state.countries[country_id]
            raw_personality = settings.get("personality", getattr(country, "personality", "neutral"))
            requested_personality = normalize_personality(raw_personality)
            mode = settings.get("mode")
            if mode == "mock":
                agent = HeuristicAgent(country_id)
                meta = {"mode": "mock", "provider": None, "model": None, "api_key_env": None, "last_test": None, "personality": requested_personality}
            elif mode == "openai_compatible":
                provider_id = str(settings.get("provider_id") or "").strip()
                resolved = dict(settings)
                if provider_id:
                    try:
                        preset, env_name = resolve_simple_settings(country_id, provider_id)
                    except (ValueError, TypeError) as exc:
                        return {"ok": False, "error": f"unknown provider preset: {exc}"}
                    api_key = settings.get("api_key")
                    key_text = api_key.strip() if isinstance(api_key, str) else ""
                    if key_text:
                        # Simple setup: keep the key only in this process, never in
                        # saves, logs, /api/state, or the response payload.
                        os.environ[env_name] = key_text
                    previous_meta = self.agent_meta.get(country_id, {})
                    previous_provider = previous_meta.get("provider_id") or (
                        previous_meta.get("provider")
                        if previous_meta.get("mode") == "openai_compatible"
                        else None
                    )
                    if not key_text and previous_provider and previous_provider != provider_id:
                        return {"ok": False, "error": "切换厂商请重新填写 API Key"}
                    if not os.environ.get(env_name):
                        return {"ok": False, "error": "请填写 API Key"}
                    requested_model = str(
                        settings.get("model") or preset["model"]
                    ).strip()
                    allowed_models = {
                        item["id"] for item in preset.get("models", [])
                    }
                    if requested_model not in allowed_models:
                        return {"ok": False, "error": "该厂商预设不支持这个模型，请从模型列表选择"}
                    resolved = {
                        "provider": preset["label"],
                        "model": requested_model,
                        "base_url": preset["base_url"],
                        "api_key_env": env_name,
                        "timeout_seconds": preset["timeout_seconds"],
                        "retries": preset["retries"],
                        "max_output_tokens": preset["max_output_tokens"],
                    }
                try:
                    llm_settings = LLMSettings.from_dict(country_id, resolved)
                except (ValueError, KeyError, TypeError) as exc:
                    return {"ok": False, "error": f"invalid model settings: {exc}"}
                if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", llm_settings.api_key_env):
                    return {"ok": False, "error": "api_key_env must be an environment variable name"}
                agent = OpenAICompatibleAgent(country_id, llm_settings, self.budget)
                meta = {
                    "mode": "openai_compatible",
                    "provider": llm_settings.provider,
                    "provider_id": provider_id or None,
                    "model": llm_settings.model,
                    "base_url": llm_settings.base_url,
                    "api_key_env": llm_settings.api_key_env,
                    "last_test": None,
                    "personality": requested_personality,
                }
            else:
                return {"ok": False, "error": "mode must be mock or openai_compatible"}
            country.personality = requested_personality
            if mode == "openai_compatible":
                self._ensure_call_budget()
            self.scheduler.set_agent(country_id, agent)
            meta["configured_sequence"] = len(self.simulation.state.event_log)
            self.agent_meta[country_id] = meta
            self.simulation.state.record(
                "agent_configured",
                country_id=country_id,
                mode=meta["mode"],
                provider=meta["provider"],
                model=meta["model"],
                personality=requested_personality,
            )
            return {"ok": True, "country_id": country_id, **self.agent_payload()["countries"][country_id]}

    def set_personality(self, country_id: str, personality: object) -> dict:
        with self.lock:
            country = self.simulation.state.countries.get(country_id)
            if country is None:
                return {"ok": False, "error": "unknown country"}
            requested = str(personality or "").strip().lower()
            if requested not in {"aggressive", "neutral", "conservative"}:
                return {"ok": False, "error": "personality must be aggressive, neutral or conservative"}
            country.personality = requested
            meta = self.agent_meta.setdefault(
                country_id,
                {"mode": "mock", "provider": None, "model": None, "api_key_env": None},
            )
            meta["personality"] = requested
            self.simulation.state.record(
                "agent_personality_changed",
                country_id=country_id,
                personality=requested,
                label=personality_label(requested),
            )
            return {
                "ok": True,
                "country_id": country_id,
                "personality": requested,
                "personality_label": personality_label(requested),
                "tagline": personality_definition(requested)["tagline"],
            }

    def _ensure_call_budget(self) -> None:
        """A UI-configured LLM seat needs a real planning budget too.

        CLI budget flags remain authoritative when set; otherwise enable a
        conservative per-run budget so the seat does not pass its connection
        test and then fail every planning call with BudgetExceeded.
        """
        changed = False
        if self.budget.max_calls is None:
            self.budget.max_calls = 40
            changed = True
        if self.budget.max_cost_usd is None:
            self.budget.max_cost_usd = 1.0
            changed = True
        if changed:
            for meta in self.agent_meta.values():
                meta["configured_sequence"] = len(self.simulation.state.event_log)
            self.simulation.state.record(
                "budget_configured",
                max_calls=self.budget.max_calls,
                max_cost_usd=self.budget.max_cost_usd,
            )

    def _local_secrets_path(self) -> Path:
        return SAVE_DIR.parent / "local_secrets.json"

    def _read_local_api_file(self) -> dict:
        path = self._local_secrets_path()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _restore_local_api_settings(self) -> None:
        data = self._read_local_api_file()
        if not data:
            return
        api_key = str(data.get("api_key") or "").strip()
        if api_key and not os.environ.get("EOS_API_KEY"):
            os.environ["EOS_API_KEY"] = api_key
        if data.get("max_calls") is not None and data.get("max_cost_usd") is not None:
            self.budget.max_calls = int(data["max_calls"])
            self.budget.max_cost_usd = float(data["max_cost_usd"])
        base_url = str(data.get("base_url") or "").strip()
        model = str(data.get("model") or "").strip()
        provider = str(data.get("provider") or "custom").strip() or "custom"
        if base_url and model:
            try:
                settings = LLMSettings.from_dict(
                    "HISTORIAN",
                    {"provider": provider, "model": model, "base_url": base_url, "api_key_env": "EOS_API_KEY"},
                )
                self.historian = HistorianNarrator(settings, self.budget)
            except ValueError:
                pass

    def get_api_settings(self) -> dict:
        with self.lock:
            data = self._read_local_api_file()
            active_key = str(data.get("api_key") or os.environ.get("EOS_API_KEY") or "").strip()
            return {
                "ok": True,
                "configured": bool(active_key),
                "api_key_masked": _mask_api_key(active_key),
                "provider": str(data.get("provider") or "deepseek"),
                "base_url": str(data.get("base_url") or "https://api.deepseek.com/v1"),
                "model": str(data.get("model") or "deepseek-chat"),
                "ai_mode": str(data.get("ai_mode") or "dual"),
                "max_calls": self.budget.max_calls if self.budget.max_calls is not None else int(data.get("max_calls", 200)),
                "max_cost_usd": self.budget.max_cost_usd if self.budget.max_cost_usd is not None else float(data.get("max_cost_usd", 2.0)),
                "presets": API_PRESETS,
                "budget": self.budget.summary(),
            }

    def save_api_settings(self, payload: dict) -> dict:
        from agents.dual_ai import DualLayerAgent
        with self.lock:
            existing = self._read_local_api_file()
            clear_key = bool(payload.get("clear_key", False))
            incoming_key = str(payload.get("api_key") or "").strip()
            if clear_key:
                api_key = ""
                os.environ.pop("EOS_API_KEY", None)
            elif incoming_key:
                api_key = incoming_key
                os.environ["EOS_API_KEY"] = api_key
            else:
                api_key = str(existing.get("api_key") or os.environ.get("EOS_API_KEY") or "").strip()
                if api_key:
                    os.environ["EOS_API_KEY"] = api_key

            provider = str(payload.get("provider") or existing.get("provider") or "deepseek").strip() or "deepseek"
            base_url = str(payload.get("base_url") if "base_url" in payload else existing.get("base_url") or "https://api.deepseek.com/v1").strip()
            model = str(payload.get("model") if "model" in payload else existing.get("model") or "deepseek-chat").strip()
            ai_mode = str(payload.get("ai_mode") or existing.get("ai_mode") or "dual").strip()
            if ai_mode not in {"mock", "dual", "llm"}:
                return {"ok": False, "error": "ai_mode 只能是 mock、dual 或 llm"}

            max_calls = int(payload.get("max_calls", existing.get("max_calls", 200)))
            max_cost_usd = float(payload.get("max_cost_usd", existing.get("max_cost_usd", 2.0)))
            if max_calls < 0 or max_cost_usd < 0:
                return {"ok": False, "error": "预算次数与费用必须非负"}
            self.budget.max_calls = max_calls
            self.budget.max_cost_usd = max_cost_usd

            llm_settings = None
            if ai_mode in {"dual", "llm"} or (base_url and model):
                if not base_url or not model:
                    if ai_mode != "mock":
                        return {"ok": False, "error": "请填写完整的 Base URL 和模型名称"}
                else:
                    try:
                        llm_settings = LLMSettings.from_dict(
                            "GLOBAL",
                            {"provider": provider, "model": model, "base_url": base_url, "api_key_env": "EOS_API_KEY"},
                        )
                    except ValueError as exc:
                        return {"ok": False, "error": str(exc)}

            saved = {
                "api_key": api_key,
                "provider": provider,
                "base_url": base_url,
                "model": model,
                "ai_mode": ai_mode,
                "max_calls": max_calls,
                "max_cost_usd": max_cost_usd,
            }
            secrets_path = self._local_secrets_path()
            secrets_path.parent.mkdir(parents=True, exist_ok=True)
            secrets_path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")

            if llm_settings is not None:
                self.historian = HistorianNarrator(llm_settings, self.budget)
            else:
                self.historian = HistorianNarrator()

            if payload.get("apply_to_all", True) and self.scheduler is not None:
                for cid in list(self.simulation.state.countries):
                    if ai_mode == "mock" or llm_settings is None:
                        self.scheduler.agents[cid] = HeuristicAgent(cid)
                        self.agent_meta[cid] = {
                            "mode": "mock",
                            "provider": "mock",
                            "model": "heuristic",
                            "personality": self.simulation.state.countries[cid].personality,
                        }
                    elif ai_mode == "dual":
                        self.scheduler.agents[cid] = DualLayerAgent(
                            cid, settings=llm_settings, budget=self.budget
                        )
                        self.agent_meta[cid] = {
                            "mode": "dual_layer",
                            "provider": provider,
                            "model": model,
                            "base_url": base_url,
                            "api_key_env": "EOS_API_KEY",
                            "personality": self.simulation.state.countries[cid].personality,
                        }
                    else:
                        self.scheduler.agents[cid] = OpenAICompatibleAgent(
                            cid, llm_settings, self.budget
                        )
                        self.agent_meta[cid] = {
                            "mode": "openai_compatible",
                            "provider": provider,
                            "model": model,
                            "base_url": base_url,
                            "api_key_env": "EOS_API_KEY",
                            "personality": self.simulation.state.countries[cid].personality,
                        }
            return self.get_api_settings()

    def test_api_settings(self) -> dict:
        from agents.llm_adapter import post_chat_completion
        cfg = self.get_api_settings()
        if not cfg["configured"]:
            return {"ok": False, "error": "请先输入并保存 API Key"}
        if not cfg["base_url"] or not cfg["model"]:
            return {"ok": False, "error": "请先填写 Base URL 与模型名称"}
        try:
            settings = LLMSettings.from_dict(
                "TEST",
                {"provider": cfg["provider"], "model": cfg["model"], "base_url": cfg["base_url"], "api_key_env": "EOS_API_KEY", "timeout_seconds": 15.0},
            )
            resp = post_chat_completion(
                settings,
                {
                    "model": settings.model,
                    "messages": [{"role": "user", "content": "Reply with OK"}],
                    "max_tokens": 16,
                    "temperature": 0.0,
                },
            )
            reply = str(resp["choices"][0]["message"]["content"]).strip()[:80]
            return {"ok": True, "reply": reply or "OK"}
        except Exception as exc:
            return {"ok": False, "error": f"连接失败：{exc}"}

    def configure_budget(self, max_calls: object, max_cost_usd: object) -> dict:
        with self.lock:
            try:
                calls = int(max_calls)
                cost = float(max_cost_usd)
            except (TypeError, ValueError):
                return {"ok": False, "error": "预算必须是数字"}
            if calls < 1 or calls < self.budget.calls:
                return {"ok": False, "error": "调用上限不能低于已用次数或 1"}
            if cost <= 0:
                return {"ok": False, "error": "费用上限必须大于 0"}
            self.budget.max_calls = calls
            self.budget.max_cost_usd = cost
            for meta in self.agent_meta.values():
                meta["configured_sequence"] = len(self.simulation.state.event_log)
            self.simulation.state.record(
                "budget_configured", max_calls=calls, max_cost_usd=cost
            )
            return {"ok": True, "budget": self.budget.summary()}

    def test_agent(self, country_id: str) -> dict:
        """Make one tiny chat call to verify the key/model/endpoint."""
        with self.lock:
            agent = self.scheduler.agents.get(country_id)
            if agent is None or not isinstance(agent, OpenAICompatibleAgent):
                return {"ok": False, "error": "当前席位不是 LLM，请先保存模型配置"}
            settings = agent.settings
            api_key = os.environ.get(settings.api_key_env) or os.environ.get("EOS_API_KEY")
            if not api_key:
                return {"ok": False, "error": "没有可用的 API Key"}
            configured_budget = (
                self.budget.max_calls is not None
                and self.budget.max_cost_usd is not None
            )
            probe_budget = self.budget if configured_budget else CallBudget(1, 0.10)
            try:
                probe_budget.reserve()
            except BudgetExceeded as exc:
                return {"ok": False, "error": str(exc), "budget": probe_budget.summary()}
            payload = {
                "model": settings.model,
                "messages": [{"role": "user", "content": "Reply with OK only."}],
                "max_tokens": 8,
                "temperature": 0,
                "stream": False,
            }
            req = request.Request(
                settings.endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            started = time.perf_counter()
            result: dict = {
                "ok": False,
                "provider": settings.provider,
                "model": settings.model,
                "base_url": settings.base_url,
                "tested_day": self.simulation.state.day_index,
                "tested_date": self.simulation.state.date["label"],
            }
            try:
                with request.urlopen(req, timeout=min(settings.timeout_seconds, 30)) as response:
                    status_code = int(response.status)
                    body = response.read().decode("utf-8", errors="replace")
                data = json.loads(body)
                if not isinstance(data, dict) or not data.get("choices"):
                    raise ValueError("响应缺少 choices")
                usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
                cost = probe_budget.record(
                    usage, settings.input_price_per_million_usd,
                    settings.output_price_per_million_usd,
                )
                result.update({
                    "ok": True,
                    "status_code": status_code,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "usage": usage if usage is not None else "unknown",
                    "estimated_cost_usd": cost if cost is not None else "unknown",
                    "message": "连接成功，Key、模型与端点可用",
                })
            except error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                message = raw[:240] if raw else str(exc.reason)
                result.update({
                    "ok": False,
                    "status_code": int(exc.code),
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": f"HTTP {exc.code}: {message}",
                })
            except (error.URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                result.update({
                    "ok": False,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": f"网络错误: {str(reason)[:240]}",
                })
            except (ValueError, json.JSONDecodeError) as exc:
                result.update({
                    "ok": False,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": f"响应解析失败: {str(exc)[:240]}",
                })
            meta = self.agent_meta.setdefault(country_id, {})
            meta["last_test"] = result
            self.simulation.state.record(
                "agent_test",
                country_id=country_id,
                ok=result["ok"],
                status_code=result.get("status_code"),
                latency_ms=result.get("latency_ms"),
                provider=settings.provider,
                model=settings.model,
                error=result.get("error"),
            )
            return result

    def player_action(self, actor: str, action: object) -> dict:
        with self.lock:
            if self.player_country is None:
                return {"ok": False, "error": "当前为观战模式，请先介入一个国家"}
            if actor != self.player_country:
                return {"ok": False, "error": "只能为自己接管的国家下达动作"}
            if (
                isinstance(action, dict)
                and action.get("type") == "SET_CITY_GOVERNANCE"
                and action.get("managed_by") == "llm"
                and self.agent_meta.get(actor, {}).get("mode") != "openai_compatible"
            ):
                return {"ok": False, "error": "LLM 托管需要先把该国 AI 设为模型控制"}
            result = self.simulation.engine.apply_action(actor, action)
            return {"ok": result.accepted, "result": result.to_dict()}

    @staticmethod
    def _chronicle_cache(state):
        return {row["fact_id"]: row for row in state.chronicle_entries
                if isinstance(row, dict) and isinstance(row.get("fact_id"), str)}

    def chronicle_payload(self, filters: dict, *, page: int = 1) -> dict:
        if not isinstance(page, int) or page < 1:
            raise ValueError("页码必须是正整数")
        with self.lock:
            state = self.simulation.state
            cards = chronicle.extract_fact_cards(state)
            archive = self._chronicle_cache(state)
            countries = {cid: row.get("name", cid) for cid, row in state.world.polities.items()}
            countries.update({cid: country.name for cid, country in state.countries.items()})
            calendar = monthly.calendar(state)
        matches = chronicle.filter_cards(cards, **filters)
        page_size = 30
        pages = max(1, (len(matches) + page_size - 1) // page_size)
        page = min(page, pages)
        visible = list(reversed(matches))[(page - 1) * page_size:page * page_size]
        return {
            "ok": True, "calendar": calendar, "page": page, "pages": pages, "total": len(matches),
            "eras": [{"id": key, "label": value["label"]} for key, value in chronicle.ERA_LEXICON["eras"].items()],
            "countries": countries, "llm_configured": self.historian.settings is not None,
            "records": [{"fact": asdict(card), "entry": asdict(chronicle.render_saved_entry(card, archive.get(card.fact_id)))}
                        for card in visible],
        }

    def export_chronicle(self, filters: dict) -> str:
        with self.lock:
            state = self.simulation.state
            cards = chronicle.filter_cards(chronicle.extract_fact_cards(state), **filters)
            archive = self._chronicle_cache(state)
            entries = [chronicle.render_saved_entry(card, archive.get(card.fact_id)) for card in cards]
            return chronicle.export_chronicle_markdown(entries, state)

    def compile_chronicle(self, fact_id: str) -> dict:
        # Serialize explicit requests, but never hold the simulation lock during provider I/O.
        with self._historian_lock:
            with self.lock:
                state = self.simulation.state
                cards = chronicle.extract_fact_cards(state)
                index = next((i for i, fact in enumerate(cards) if fact.fact_id == fact_id), None)
                if index is None:
                    raise ValueError("找不到这条编年史记录")
                fact = cards[index]
                archive = self._chronicle_cache(state)
                entry = chronicle.render_saved_entry(fact, archive.get(fact_id))
                if entry.source_mode == "llm":
                    return {"ok": True, "entry": asdict(entry)}
                previous = next((card for card in reversed(cards[:index]) if card.importance != "minor"), None)
                previous_summary = "。".join(previous.summary_seed.split("。")[:2]).rstrip("。") + "。" if previous else ""
                revision = chronicle.fact_revision(fact)
            entry = self.historian.narrate(fact, previous_summary)
            with self.lock:
                if self.simulation.state is not state:
                    raise ValueError("世界已切换，请重新打开编年史")
                updated = next((card for card in chronicle.extract_fact_cards(state) if card.fact_id == fact_id), None)
                if updated is None or chronicle.fact_revision(updated) != revision:
                    raise ValueError("该记录已有新的事实，请刷新后重试")
                if entry.source_mode == "llm":
                    archive[fact_id] = {"fact_id": fact_id, "revision": revision,
                                        "copy": {key: getattr(entry, key) for key in ("title", "body", "epilogue")}}
                    state.chronicle_entries = list(archive.values())
            return {"ok": True, "entry": asdict(entry)}

    def situation_payload(self, situation_id: str | None = None) -> dict:
        from core import situations
        from core import monthly
        with self.lock:
            state = self.simulation.state
            situations.capture(state)
            if situation_id:
                if situation_id not in state.situations:
                    raise ValueError("找不到这个事态")
                return {"ok": True, "situation": monthly.situation_view(state, state.situations[situation_id], detailed=True)}
            presets=situations.catalog()
            for spec in presets:
                spec['default_duration_months']=3
                spec['description']=spec['description'].replace('每日','持续')
            return {"ok": True, "presets": presets, "active_limit": 12,
                    "situations": [monthly.situation_view(state, item) for item in reversed(list(state.situations.values()))]}

    def change_situation(self, payload: dict) -> dict:
        from core import situations
        from core import monthly
        if not isinstance(payload, dict):
            raise ValueError("事态请求必须是对象")
        with self.lock:
            state = self.simulation.state
            operation = payload.get("operation")
            if operation == "create":
                event=deepcopy(payload.get('event'))
                if not isinstance(event,dict):raise ValueError('请选择事件参数')
                if 'duration' in event:raise ValueError('现在按月运行，请使用 duration_months')
                months=situations.integer(event.pop('duration_months',3),'持续月数',1,24)
                event['duration']=monthly.after_months(state.day_index,months)-state.day_index
                item = situations.create(state, event)
            elif operation == "update":
                changes=deepcopy(payload.get('changes'))
                if not isinstance(changes,dict):raise ValueError('请选择调整参数')
                if 'remaining_days' in changes:raise ValueError('现在按月运行，请使用 remaining_months')
                if 'remaining_months' in changes:
                    months=situations.integer(changes.pop('remaining_months'),'剩余月数',1,24)
                    changes['remaining_days']=monthly.after_months(state.day_index,months)-state.day_index
                item = situations.update(state, payload.get("id"), changes)
            elif operation == "end":
                item = situations.end(state, payload.get("id"))
            else:
                raise ValueError("未知事态操作")
            self.save_current()
            return {"ok": True, "situation": monthly.situation_view(state,item,detailed=True)}

    def road_preview(self, actor, start, end):
        from core.actions import ActionRejected, validate_action
        from core.road_planner import plan
        with self.lock:
            if actor != self.player_country or actor not in self.simulation.state.countries:
                return {"ok": False, "error": "请先接管道路所属国家"}
            try:
                action = validate_action(actor, {"type": "BUILD_ROAD_ROUTE", "from": start, "to": end}, self.simulation.state.config)
                quote = plan(self.simulation.state, self.simulation.state.countries[actor],
                             (action["from"]["col"], action["from"]["row"]), (action["to"]["col"], action["to"]["row"]))
                quote['estimated_months']=monthly.road_months(self.simulation.state,self.simulation.state.countries[actor],quote)
                return {"ok": True, "quote": quote}
            except ActionRejected as exc:
                return {"ok": False, "code": exc.code, "error": exc.text}

    def building_preview(self, actor, tile, building):
        from core.construction import preview_building
        with self.lock:
            if actor != self.player_country or actor not in self.simulation.state.countries:
                return {"ok": False, "error": "请先接管建设所属国家"}
            if not isinstance(tile, dict) or "col" not in tile or "row" not in tile:
                return {"ok": False, "code": "INVALID_PARAMETER", "error": "tile 必须包含 col 与 row"}
            col, row = tile.get("col"), tile.get("row")
            if isinstance(col, bool) or isinstance(row, bool) or not isinstance(col, int) or not isinstance(row, int):
                return {"ok": False, "code": "INVALID_PARAMETER", "error": "tile 的 col 与 row 必须是整数"}
            coord = (col, row)
            country = self.simulation.state.countries[actor]
            quote = preview_building(self.simulation.state, country, coord, str(building or ""))
            if quote.get("valid") and quote.get("estimated_days") is not None:
                quote["estimated_months"] = monthly.months_for_days(
                    self.simulation.state.day_index, quote["estimated_days"]
                )
            return {"ok": bool(quote.get("valid")), "quote": quote, **({} if quote.get("valid") else {"code": quote.get("reason_code"), "error": quote.get("reason")})}

    def settle_preview(self, actor, tile):
        from core.frontier import evaluate_settle_site
        with self.lock:
            if actor != self.player_country or actor not in self.simulation.state.countries:
                return {"ok": False, "error": "请先接管国家再评估建城选址"}
            if not isinstance(tile, dict) or "col" not in tile or "row" not in tile:
                return {"ok": False, "code": "INVALID_PARAMETER", "error": "tile 必须包含 col 与 row"}
            col, row = tile.get("col"), tile.get("row")
            if isinstance(col, bool) or isinstance(row, bool) or not isinstance(col, int) or not isinstance(row, int):
                return {"ok": False, "code": "INVALID_PARAMETER", "error": "tile 的 col 与 row 必须是整数"}
            country = self.simulation.state.countries[actor]
            site = evaluate_settle_site(self.simulation.state, country, (col, row), force=False)
            return {"ok": True, "site": site}

    def map_preview(self, draft: dict) -> dict:
        """Playability report for a painted draft — pure, so hovering never blocks the sim."""
        from mapgen_custom import draft_report

        return {"ok": True, "report": draft_report(draft)}

    def march_preview(self, draft: dict, start, target) -> dict:
        """March timing for a draft, priced by core.movement.Movement over those tiles."""
        from mapgen_custom import march_preview

        return march_preview(draft, self.rules, start, target)

    def seat(self) -> str | None:
        """The realm the player still holds a chair at, or None once it has been annexed.

        `player_country` is kept as the historical seat so the panel can say whose throne
        was taken; everything that prices orders or draws tables reads this instead.
        """
        if self.player_country is None:
            return None
        return self.player_country if self.player_country in self.simulation.state.countries else None

    def campaign_quotes(self) -> dict:
        """March prices per army against this realm's current wars, for the military panel.

        Only the commanded country gets a quote: the observer view has no one to give orders,
        and `strike_options` answers empty while at peace, so an idle game pays nothing.
        """
        seat = self.seat()
        if seat is None:
            return {}
        return Military(self.simulation.state).strike_options(seat)

    def tile_strikes(self, col: int, row: int) -> dict:
        """Who stands on one tile and what each of my armies would pay to take it.

        The panel asks per click rather than per frame: pricing a tile runs the same route
        search a march order runs, so keeping it off the snapshot keeps the clock smooth.
        The enemy columns walking *at* this tile are not priced here — the snapshot already
        ships every realm's alerts, and the panel filters that by tile.
        """
        with self.lock:
            state = self.simulation.state
            grid = state.world.data["metadata"]
            if not (0 <= col < int(grid["grid_width"]) and 0 <= row < int(grid["grid_height"])):
                return {"ok": False, "error": "坐标不在地图范围内"}
            military = Military(state)
            return {"ok": True, "tile": military.tile_strikes(self.seat(), (col, row))}

    def world_payload(self) -> dict:
        with self.lock:
            state=self.simulation.state
            payload=project_world(state.world.data)
            for polity in payload['polities']:
                center=state.capital_center(polity['id'])
                if center is not None:
                    x,y=center
                    polity['capital']={'col':x,'row':y,'q':x-(y-(y&1))//2,'r':y}
            return payload

    def snapshot(self) -> dict:
        with self.lock:
            summary = self.simulation.state.summary()
            for cid,country in self.simulation.state.countries.items():
                summary['countries'][cid]['monthly_economy']=monthly.economy_view(self.simulation.state,country)
                summary['countries'][cid]['monthly_city_economy']=deepcopy(self.simulation.state.monthly_ledger.get('cities',{}))
                summary['countries'][cid]['building_months']={key:monthly.construction_months(self.simulation.state,country,spec['days']) for key,spec in self.simulation.state.config['buildings'].items()}
            threats = Military(self.simulation.state).incoming_threats()
            from core.access import access_rights, PACT_SPECS
            state = self.simulation.state
            access = {cid: {other: access_rights(state, cid, other)
                            for other in state.countries if cid != other}
                      for cid in state.countries}
            recent = [
                deepcopy(event) for event in self.simulation.state.event_log
                if event["type"] not in {"economy_daily"}
            ][-35:]
            from core.road import road_permit, road_quote, river_width
            buildings = []
            projects = []
            for country_id, country in self.simulation.state.countries.items():
                for coord, building in country.buildings.items():
                    buildings.append([coord[0], coord[1], building, country_id])
                for project in country.projects:
                    total = max(float(project["total_days"]), 1.0)
                    status_text = (
                        "已暂停" if project.get("paused")
                        else project.get("blocked_reason")
                        or ("等待前一段道路完工" if project.get("depends_on") in {p["project_id"] for p in country.projects}
                            else ("排队中" if project.get("status") == "queued" else "施工中"))
                    )
                    projects.append([
                        project["tile"][0], project["tile"][1],
                        project["building"], country_id,
                        round(project["remaining_days"], 1),
                        round(1.0 - project["remaining_days"] / total, 4),
                        total,
                        status_text,
                        project.get("route_id"),
                    ])
            llm_calls = [
                deepcopy(event) for event in self.simulation.state.event_log
                if event["type"] == "llm_call"
            ]
            llm_decisions = [
                deepcopy(event) for event in self.simulation.state.event_log
                if event["type"] == "llm_decision"
            ]
            return {
                "day": self.simulation.state.day_index,
                "calendar": monthly.calendar(state),
                "time_unit": "month",
                "date": summary["date"],
                "paused": self.paused,
                "finished": self.finished,
                "speed": self.speed,
                "maximum_day": self.maximum_day,
                "player_country": self.player_country,
                "mode": "player" if self.seat() else "observer",
                "eliminated": summary["eliminated"],
                "current_save_id": self.current_save_id,
                "current_save_name": self.current_save_name,
                "era": summary["era"],
                "building_specs": self.simulation.state.config["buildings"],
                "unit_specs": self.simulation.state.config["units"],
                "military_specs": self.simulation.state.config["military"],
                "movement_specs": self.simulation.state.config["movement"],
                "pact_specs": PACT_SPECS,
                "border_access": access,
                "transport_specs": state.config["transport"],
                "transport_network": {
                    cid: self.simulation.engine.economy.logistics.routes(country)
                    for cid, country in state.countries.items()
                },
                "campaign_quotes": self.campaign_quotes(),
                "incoming_threats": threats,
                "policy_options": sorted(self.simulation.state.config["policies"]),
                "research_fields": self.simulation.state.config["research_fields"],
                "tech_tree": self.simulation.state.config["tech_tree"],
                "research_tree": state.config["research_tree"],
                "road_rules": state.config["road_rules"],
                "road_permits": {cid: {f"{p[0]},{p[1]}": {"allowed": permit is None, "reason": permit[1] if permit else "", "cost": road_quote(state, country, p)[0], "days": road_quote(state, country, p)[1], "bridge_plan": bool(state.world.tile(p).get("river") and river_width(state.world, p) != 1)} for p in country.tiles for permit in [road_permit(state, country, p)]} for cid, country in state.countries.items()},
                "roads": [[p[0], p[1], cid] for cid, country in state.countries.items() for p in sorted(country.roads)],
                "eras": self.simulation.state.config["eras"],
                "research_max_level": self.simulation.state.config["research_max_level"],
                "research_base_threshold": self.simulation.state.config["research_base_threshold"],
                "city_focuses": self.simulation.state.config["city_focuses"],
                "city_zones": self.simulation.state.config["city_zones"],
                "city_budgets": self.simulation.state.config["city_budgets"],
                "city_plan_tools": plan_tools_payload(),
                "maximum_tax_rate": self.simulation.state.config["maximum_tax_rate"],
                "diplomacy_levels": self.simulation.state.config.get("diplomacy", {}).get("levels", []),
                "road_connection_level": self.simulation.state.road_connection_level(),
                "expansion": self.simulation.state.config["expansion"],
                "countries": summary["countries"],
                "ranking": summary["ranking"],
                "leader": summary["leader"],
                "victory": summary["victory"],
                "recent_events": recent,
                "situations": self.situation_payload()["situations"],
                "buildings": buildings,
                "projects": projects,
                "projects_months": [[*p[:4],monthly.construction_months(state,state.countries[p[3]],p[4]),*p[5:]] for p in projects],
                "agents": self.agent_meta,
                "latest_llm_decision": llm_decisions[-1] if llm_decisions else None,
                "latest_llm_call": llm_calls[-1] if llm_calls else None,
                "llm_budget": self.budget.summary(),
                "fairness": self.simulation.state.world.data["metadata"].get("fairness"),
                "start_year": self.simulation.state.start_astronomical_year,
                "start_era_index": self.simulation.state.start_era_index,
                "action_counts": {
                    "accepted": sum(
                        entry["result"]["accepted"] for entry in self.simulation.state.action_log
                    ),
                    "rejected": sum(
                        not entry["result"]["accepted"] for entry in self.simulation.state.action_log
                    ),
                },
                "trades": summary["trades"],
            }


class Handler(BaseHTTPRequestHandler):
    session: LiveSession

    def _send(self, status: int, body: bytes, content_type: str, *, filename: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if filename is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: int = 200, *, monthly_fields: bool = True) -> None:
        if monthly_fields:
            with self.session.lock:
                payload = monthly.decorate(payload, self.session.simulation.state)
        self._send(
            status,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send(200, DASHBOARD_HTML.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/world":
            self._json(self.session.world_payload())
        elif path == "/api/terrain":
            world_data = self.session.simulation.state.world.data
            reference = world_data.get("metadata", {}).get("terrain_texture")
            target = (BASE_DIR / reference).resolve() if reference else None
            if target and target.is_relative_to(BASE_DIR.resolve()) and target.is_file():
                self._send(200, target.read_bytes(), "image/png")
            else:
                self._json({"error": "terrain texture not found"}, 404)
        elif path == "/api/state":
            self._json(self.session.snapshot())
        elif path == "/api/chronicle":
            query = parse_qs(urlparse(self.path).query)
            filters = {key: query[key][0] for key in ("era", "country_id", "importance") if key in query}
            try:
                result = self.session.chronicle_payload(filters, page=int(query.get("page", ["1"])[0]))
                self._json(result, monthly_fields=False)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400, monthly_fields=False)
        elif path == "/api/situations":
            try:
                situation_id = parse_qs(urlparse(self.path).query).get("id", [None])[0]
                self._json(self.session.situation_payload(situation_id))
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 404)
        elif path == "/api/agents":
            self._json(self.session.agent_payload())
        elif path == "/api/flags/catalog":
            self._json({"flag_catalog": catalog_payload()})
        elif path == "/api/setup":
            from core.names import name_pool_payload
            from mapgen import ARCHETYPES, CORE_TILES, DEFAULT_COUNTRIES, country_ids
            from mapgen_custom import DRAFT_HEIGHT, DRAFT_WIDTH, palette

            movement = self.session.rules["movement"]
            costs = movement["biome_cost"]
            self._json({
                "map_sizes": [{"id": key, **value} for key, value in MAP_SIZES.items()],
                "default_map_size": DEFAULT_MAP_SIZE,
                "countries": [
                    {**country, "flag_preview": generate_flag(2000, country_id, country["color"], country["archetype"])}
                    for country_id, country in zip(country_ids(len(DEFAULT_COUNTRIES)), DEFAULT_COUNTRIES)
                ],
                "name_pool": name_pool_payload(),
                "flag_catalog": catalog_payload(),
                "archetypes": ARCHETYPES,
                "core_tiles": CORE_TILES,
                "draft": {
                    "width": DRAFT_WIDTH,
                    "height": DRAFT_HEIGHT,
                    "brushes": [
                        dict(brush, march_cost=costs.get(brush["biome"]))
                        for brush in palette()
                    ],
                    "daily_budget": movement["daily_budget"],
                    "road_cost": movement["road_cost"],
                    "maximum_order_cost": movement["maximum_order_cost"],
                    "biome_cost": costs,
                },
            })
        elif path == "/api/saves":
            self._json({
                "saves": self.session.list_saves(),
                "current": self.session.current_save_id,
            })
        elif path == "/api/settings/api":
            self._json(self.session.get_api_settings(), monthly_fields=False)
        elif path == "/api/diary":
            params = parse_qs(urlparse(self.path).query)
            country_id = params.get("country", [None])[0]
            try:
                limit = min(200, max(1, int(params.get("limit", ["80"])[0])))
            except ValueError:
                limit = 80
            self._json(self.session.diary_payload(country_id, limit))
        elif path == "/api/tile_strikes":
            params = parse_qs(urlparse(self.path).query)
            try:
                col = int(params.get("col", [""])[0])
                row = int(params.get("row", [""])[0])
            except ValueError:
                self._json({"ok": False, "error": "col、row 必须是整数"}, 400)
                return
            self._json(self.session.tile_strikes(col, row))
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        elif path.startswith("/assets/"):
            target = (ASSETS_DIR / path.removeprefix("/assets/")).resolve()
            if target.is_relative_to(ASSETS_DIR.resolve()) and target.is_file():
                content_types = {
                    ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8",
                    ".png": "image/png", ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg", ".webp": "image/webp",
                }
                self._send(200, target.read_bytes(), content_types.get(target.suffix.lower(), "application/octet-stream"))
            else:
                self._json({"error": "asset not found"}, 404)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        if self.path not in {
            "/api/control", "/api/action", "/api/agents", "/api/agents/test",
            "/api/agents/budget", "/api/agents/personality", "/api/new_game", "/api/saves",
            "/api/map_preview", "/api/march_preview", "/api/road_preview", "/api/building_preview", "/api/settle_preview",
            "/api/country/flag", "/api/flags/preview",
            "/api/situations", "/api/chronicle/export", "/api/chronicle/compile",
            "/api/settings/api", "/api/settings/api/test",
        }:
            self._json({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("请求必须是 JSON 对象")
            if self.path == "/api/chronicle/export":
                filters = {key: payload[key] for key in ("era", "country_id", "importance") if key in payload}
                markdown = self.session.export_chronicle(filters)
                self._send(200, markdown.encode("utf-8"), "text/markdown; charset=utf-8",
                           filename="project-eos-chronicle.md")
                return
            if self.path == "/api/chronicle/compile":
                result = self.session.compile_chronicle(payload.get("fact_id"))
                self._json(result, monthly_fields=False)
                return
            if self.path == "/api/settings/api":
                result = self.session.save_api_settings(payload)
                self._json(result, monthly_fields=False)
                return
            if self.path == "/api/settings/api/test":
                result = self.session.test_api_settings()
                self._json(result, monthly_fields=False)
                return
            if self.path == "/api/country/flag":
                if "flag" not in payload and payload.get("randomize") is not True:
                    raise ValueError("请提供旗帜，或选择随机生成。")
                result = self.session.set_country_flag(
                    payload.get("country_id"), payload.get("flag"), payload.get("randomize", False)
                )
            elif self.path == "/api/flags/preview":
                country_id, color, archetype = (payload.get(key) for key in ("country_id", "color", "archetype"))
                if not isinstance(country_id, str) or not 1 <= len(country_id) <= 32:
                    raise ValueError("请提供有效的国家编号。")
                seed = payload.get("seed")
                if seed is not None and type(seed) is not int:
                    raise ValueError("预览种子必须是整数。")
                result = {"ok": True, "flag": generate_flag(
                    secrets.randbits(64) if seed is None else seed, country_id, color,
                    archetype if isinstance(archetype, str) else None,
                )}
            elif self.path == "/api/situations":
                result = self.session.change_situation(payload)
            elif self.path == "/api/agents/test":
                result = self.session.test_agent(str(payload.get("country_id", "")))
            elif self.path == "/api/agents/budget":
                result = self.session.configure_budget(
                    payload.get("max_calls"), payload.get("max_cost_usd")
                )
            elif self.path == "/api/agents/personality":
                result = self.session.set_personality(
                    str(payload.get("country_id", "")), payload.get("personality")
                )
            elif self.path == "/api/agents":
                result = self.session.configure_agent(
                    str(payload.get("country_id", "")), payload.get("settings", {})
                )
            elif self.path == "/api/saves":
                operation = payload.get("operation")
                if operation == "save":
                    result = {"ok": True, "save": self.session.save_current(payload.get("name"))}
                elif operation == "load":
                    result = self.session.load_game(str(payload.get("id", "")))
                elif operation == "delete":
                    result = self.session.delete_save(str(payload.get("id", "")))
                else:
                    result = {"ok": False, "error": "unknown save operation"}
            elif self.path == "/api/new_game":
                seed = payload.get("seed")
                start_year = payload.get("start_year", -799)
                result = self.session.start_new_game(
                    payload.get("countries"),
                    None if seed in (None, "") else int(seed),
                    payload.get("save_name"),
                    int(start_year),
                    payload.get("draft"),
                    payload.get("map_size", DEFAULT_MAP_SIZE),
                )
            elif self.path == "/api/map_preview":
                result = self.session.map_preview(payload.get("draft") or {})
            elif self.path == "/api/march_preview":
                result = self.session.march_preview(
                    payload.get("draft") or {}, payload.get("from"), payload.get("to")
                )
            elif self.path == "/api/road_preview":
                result = self.session.road_preview(str(payload.get("actor", "")), payload.get("from"), payload.get("to"))
            elif self.path == "/api/building_preview":
                result = self.session.building_preview(str(payload.get("actor", "")), payload.get("tile"), payload.get("building"))
            elif self.path == "/api/settle_preview":
                result = self.session.settle_preview(str(payload.get("actor", "")), payload.get("tile"))
            elif self.path == "/api/action":
                result = self.session.player_action(
                    str(payload.get("actor", "")), payload.get("action")
                )
            else:
                result = self.session.control(
                    str(payload.get("action", "")), payload.get("value")
                )
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            result = {"ok": False, "error": str(exc)}
        self._json(result)

    def log_message(self, fmt: str, *args) -> None:
        if not self.path.startswith("/api/state"):
            print("live:", fmt % args)


def main() -> int:
    parser = argparse.ArgumentParser(description="Project Eos local real-time observer")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--speed", type=float, default=1.0, help="game months per real second")
    parser.add_argument("--months", type=int, default=12)
    parser.add_argument("--days", type=int, default=None, help="legacy horizon; use --months")
    parser.add_argument("--paused", action="store_true")
    parser.add_argument("--load", type=Path, help="load a JSON save without overwriting its source")
    parser.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    parser.add_argument("--models", type=Path, help="per-country Mock/LLM JSON configuration")
    parser.add_argument("--historian-config", type=Path, help="optional historian JSON settings and separate budget")
    parser.add_argument("--api-key-file", type=Path, help="local key file read once into process memory")
    parser.add_argument("--max-calls", type=int, default=None)
    parser.add_argument("--max-cost-usd", type=float, default=None)
    args = parser.parse_args()
    if args.months<1 or (args.days is not None and args.days<1):
        parser.error('模拟期限必须大于零；默认以月为单位')
    if args.host not in {"127.0.0.1", "localhost"}:
        raise SystemExit("Refusing non-loopback host: this dashboard has no authentication")

    budget = CallBudget(args.max_calls, args.max_cost_usd)
    scheduler = None
    agent_meta = {}
    historian = None
    if args.historian_config:
        settings = json.loads(args.historian_config.read_text(encoding="utf-8"))
        limits = CallBudget(settings.get("max_calls"), settings.get("max_cost_usd"))
        historian = HistorianNarrator(LLMSettings.from_dict("HISTORIAN", settings), limits)
    if args.api_key_file and (args.models or historian):
        load_key_file(args.api_key_file)
    if args.models:
        config_data = json.loads(args.models.read_text(encoding="utf-8"))
        agent_meta = {
            country_id: {
                "mode": settings.get("mode", "mock"),
                "provider": settings.get("provider"),
                "model": settings.get("model"),
            }
            for country_id, settings in config_data["countries"].items()
        }
        scheduler = AgentScheduler(load_agents(args.models, budget))

    session = LiveSession(
        args.speed, args.days if args.days is not None else round(args.months*365/12), args.paused,
        scheduler, budget, agent_meta, args.load, historian=historian
    )
    if args.load:
        # Import into a fresh local slot so the menu's Continue/Load controls
        # can open it; subsequent autosaves never replace the source file.
        session.save_current(name=args.load.stem)
    Handler.session = session
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    url = f"http://{args.host}:{args.port}/"
    print(f"Project Eos live dashboard: {url}")
    print(f"Real-time: {args.speed} game month(s) per second; horizon {args.months} month(s).")
    if agent_meta:
        controllers = ", ".join(
            f"{country}={meta['provider'] or 'mock'}:{meta['model'] or 'rules'}"
            for country, meta in agent_meta.items()
        )
        print(f"Controllers: {controllers}")
        print(
            f"API budget: {args.max_calls} call(s), "
            f"{args.max_cost_usd} USD known-cost limit"
        )
    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping and saving...")
    finally:
        server.server_close()
        session.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
