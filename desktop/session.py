"""Desktop game session wrapping core Simulation, saves, and pure sandbox stepping."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import secrets
from typing import Any

from core import monthly
from core.actions import ActionResult
from core.simulation import Simulation
from desktop.paths import resource_path, user_data_dir
from desktop.theme import BUILD_NAMES, DEFAULT_COUNTRY_HEX, hex_to_rgb
import mapgen_v3


class DesktopSession:
    """Single-process simulation controller for the native Pygame desktop app."""

    def __init__(self) -> None:
        self.simulation: Simulation | None = None
        self.current_save_path: Path | None = None
        self.paused: bool = True
        self.speed: int = 2
        self._accumulator: float = 0.0
        self.selected_country: str | None = None
        self.selected_tile: tuple[int, int] | None = None
        self.player_country: str | None = None
        self.toast_text: str = ""
        self.toast_timer: float = 0.0
        self.toast_error: bool = False

    @property
    def state(self):
        return self.simulation.state if self.simulation else None

    def show_toast(self, text: str, error: bool = False, duration: float = 3.0) -> None:
        self.toast_text = text
        self.toast_error = error
        self.toast_timer = duration

    def new_world(
        self,
        seed: int | None = None,
        map_size: str = "small",
        fallback_only: bool = False,
    ) -> None:
        rules_path = resource_path("config", "rules.json")
        actual_seed = secrets.randbelow(2_000_000_000) if seed is None else int(seed)
        world_dir = user_data_dir() / "worlds"
        world_path: Path
        if not fallback_only:
            try:
                _, world_path = mapgen_v3.generate_fair_world_v3(
                    base_seed=actual_seed,
                    attempts=6,
                    output_dir=world_dir,
                    map_size=map_size,
                )
            except Exception:
                world_path = resource_path("output", "world_2000BCE.json")
        else:
            world_path = resource_path("output", "world_2000BCE.json")

        self.simulation = Simulation.new(
            world_path=world_path,
            config_path=rules_path,
            seed=actual_seed,
            use_mock_agents=True,
        )
        self.current_save_path = None
        self.paused = True
        self._accumulator = 0.0
        self.player_country = None
        self.selected_country = next(iter(self.simulation.state.countries), None)
        self.selected_tile = (
            self.simulation.state.capital_center(self.selected_country)
            if self.selected_country
            else None
        )
        self.show_toast(f"新世界已生成 · 种子 {actual_seed}")

    def list_saves(self) -> list[dict[str, Any]]:
        save_dir = user_data_dir() / "saves"
        rows: list[dict[str, Any]] = []
        for path in sorted(save_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.name.endswith(".meta.json"):
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                day = int(raw.get("day_index", 0))
                countries = len(raw.get("countries", {}))
                seed = raw.get("seed", "-")
                start_year = int(raw.get("start_astronomical_year", -799))
                label = monthly.month_label(day, start_year)
                rows.append({
                    "id": path.stem,
                    "path": path,
                    "name": path.stem,
                    "day": day,
                    "month": monthly.month_index(day) + 1,
                    "date_label": label,
                    "countries": countries,
                    "seed": seed,
                    "mtime": path.stat().st_mtime,
                })
            except Exception:
                continue
        return rows

    def save_game(self, name: str | None = None) -> Path:
        if self.simulation is None:
            raise RuntimeError("没有正在运行的存档可保存")
        save_dir = user_data_dir() / "saves"
        if name:
            stem = "".join(ch for ch in name if ch.isalnum() or ch in ("-", "_")) or "autosave"
            target = save_dir / f"{stem}.json"
        elif self.current_save_path is not None:
            target = self.current_save_path
        else:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = save_dir / f"eos_{stamp}_{self.simulation.state.seed}.json"
        self.simulation.state.save(target)
        self.current_save_path = target
        self.show_toast(f"已保存：{target.name}")
        return target

    def load_game(self, path: str | Path) -> None:
        target = Path(path)
        self.simulation = Simulation.load(target, use_mock_agents=True)
        self.current_save_path = target
        self.paused = True
        self._accumulator = 0.0
        self.player_country = None
        if self.selected_country not in self.simulation.state.countries:
            self.selected_country = next(iter(self.simulation.state.countries), None)
        self.selected_tile = (
            self.simulation.state.capital_center(self.selected_country)
            if self.selected_country
            else None
        )
        self.show_toast(f"已载入：{target.name}")

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self._accumulator = 0.0

    def set_speed(self, speed: int) -> None:
        if speed in (1, 2, 4, 8):
            self.speed = speed

    def step_month(self) -> int:
        if self.simulation is None:
            return 0
        target_day = monthly.after_months(self.simulation.state.day_index, 1)
        days = max(1, target_day - self.simulation.state.day_index)
        done = self.simulation.run(days, force=True)
        self._heal_selection()
        return done

    def tick(self, dt: float) -> None:
        if self.toast_timer > 0.0:
            self.toast_timer = max(0.0, self.toast_timer - dt)
            if self.toast_timer == 0.0:
                self.toast_text = ""
        if self.simulation is None or self.paused:
            return
        self._accumulator += dt * float(self.speed)
        steps = min(4, int(self._accumulator))
        if steps > 0:
            self._accumulator -= steps
            self.simulation.run(steps, force=True)
            self._heal_selection()

    def _heal_selection(self) -> None:
        if self.state is None:
            return
        if self.selected_country not in self.state.countries:
            self.selected_country = next(iter(self.state.countries), None)
        if self.player_country not in self.state.countries:
            self.player_country = None
            if self.simulation and self.simulation.scheduler is not None:
                self.simulation.scheduler.set_player_country(None)

    def toggle_intervene(self, cid: str | None = None) -> None:
        target = cid or self.selected_country
        if self.state is None or target not in self.state.countries:
            return
        if self.player_country == target:
            self.player_country = None
            if self.simulation.scheduler is not None:
                self.simulation.scheduler.set_player_country(None)
            self.show_toast("已切回全AI观战模式")
        else:
            self.player_country = target
            if self.simulation.scheduler is not None:
                self.simulation.scheduler.set_player_country(target)
            self.show_toast(f"已介入治理：{self.country_name(target)}")

    def issue_player_action(self, action: dict[str, Any]) -> ActionResult | None:
        if self.simulation is None or self.player_country is None:
            return None
        res = self.simulation.engine.apply_action(self.player_country, action)
        if not res.accepted:
            self.show_toast(res.reason_text or res.reason_code, error=True)
        return res

    def date_label(self) -> str:
        if self.state is None:
            return "未载入世界"
        m_num = monthly.month_index(self.state.day_index) + 1
        label = monthly.month_label(self.state.day_index, self.state.start_astronomical_year)
        return f"{label} · 游戏月 {m_num}"

    def country_name(self, cid: str | None) -> str:
        if not cid or self.state is None:
            return "无"
        country = self.state.countries.get(cid)
        if country is not None:
            return country.name
        return self.state.country_names.get(
            cid,
            self.state.world.polities.get(cid, {}).get("name", cid),
        )

    def country_color(self, cid: str | None) -> tuple[int, int, int]:
        if not cid:
            return (214, 170, 93)
        if self.state is not None:
            country = self.state.countries.get(cid)
            if country is not None and country.color:
                return hex_to_rgb(country.color)
            polity = self.state.world.polities.get(cid)
            if polity and polity.get("color"):
                return hex_to_rgb(polity["color"])
        return hex_to_rgb(DEFAULT_COUNTRY_HEX.get(cid, "#d6aa5d"))

    def country_building_summary(self, cid: str) -> list[tuple[str, int]]:
        if self.state is None:
            return []
        country = self.state.countries.get(cid)
        if country is None:
            return []
        counts: dict[str, int] = {}
        for building in country.buildings.values():
            if building == "ROAD":
                continue
            counts[building] = counts.get(building, 0) + 1
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))

    def recent_events(self, limit: int = 12) -> list[str]:
        if self.state is None:
            return []
        lines: list[str] = []
        for ev in reversed(self.state.event_log):
            text = self._format_event(ev)
            if text:
                lines.append(text)
            if len(lines) >= limit:
                break
        return lines

    def _format_event(self, ev: dict[str, Any]) -> str | None:
        etype = ev.get("type", "")
        day = ev.get("day", 0)
        m_num = monthly.month_index(day) + 1
        if etype == "country_seceded":
            pname = self.country_name(ev.get("parent_id"))
            rname = ev.get("rebel_name") or self.country_name(ev.get("rebel_id"))
            return f"[月{m_num}] 独立起义：{rname} 从 {pname} 分裂独立"
        if etype == "provincial_unrest_warning":
            cname = self.country_name(ev.get("country_id"))
            return f"[月{m_num}] 行省动荡：{cname} · {ev.get('city_name', '')} ({ev.get('unrest', '')}%)"
        if etype == "war_declared":
            return f"[月{m_num}] 宣战：{self.country_name(ev.get('actor'))} → {self.country_name(ev.get('target'))}"
        if etype == "peace_signed":
            return f"[月{m_num}] 停战：{self.country_name(ev.get('country_id'))} 与 {self.country_name(ev.get('target'))}"
        if etype == "city_captured":
            return f"[月{m_num}] 攻陷：{self.country_name(ev.get('attacker'))} 占领 {ev.get('city_name', '')}"
        if etype == "city_founded":
            return f"[月{m_num}] 建城：{self.country_name(ev.get('country_id'))} 建立 {ev.get('city_name', '')}"
        if etype == "ruler_message":
            cname = self.country_name(ev.get("country_id"))
            return f"[月{m_num}] {cname}：{ev.get('title', '政令')}"
        if etype == "build_completed":
            b = BUILD_NAMES.get(ev.get("building", ""), ev.get("building", ""))
            return f"[月{m_num}] 建成：{self.country_name(ev.get('country_id'))} 完成 {b}"
        return None
