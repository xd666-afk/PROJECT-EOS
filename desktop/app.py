"""Main Pygame application controller, event loop, and headless smoke verification."""
from __future__ import annotations

import ctypes
import math
from pathlib import Path
import sys
from typing import Any

import pygame

from desktop.map_renderer import HexMapRenderer, MAP_LAYERS
from desktop.session import DesktopSession
from desktop.theme import FontBook, IconCache
from desktop.ui import HitButton, HudView, LoadSaveView, MainMenuView, PauseOverlay

LAYER_CYCLE = tuple(key for key, _ in MAP_LAYERS)


def _enable_windows_hidpi() -> None:
    """Opt into native Windows DPI awareness so DWM does not blur the Pygame surface."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class DesktopApp:
    """Native Pygame-CE desktop client for Project EOS."""

    def __init__(
        self,
        width: int = 1600,
        height: int = 960,
        *,
        fullscreen: bool = False,
        headless: bool = False,
    ) -> None:
        self.width = width
        self.height = height
        self.fullscreen = fullscreen
        self.headless = headless

        if not headless:
            _enable_windows_hidpi()

        pygame.init()
        pygame.font.init()
        if not headless and not fullscreen:
            info = pygame.display.Info()
            if info.current_w > 0 and info.current_h > 0:
                width = min(width, max(1024, int(info.current_w * 0.92)))
                height = min(height, max(680, int(info.current_h * 0.88)))
                self.width, self.height = width, height
        flags = pygame.FULLSCREEN if fullscreen else pygame.RESIZABLE
        self.screen = pygame.display.set_mode((width, height), flags)
        pygame.display.set_caption("Project Eos · 本地文明沙盘")

        self.clock = pygame.time.Clock()
        self.fonts = FontBook()
        self.icons = IconCache()
        self.session = DesktopSession()
        self.map_renderer = HexMapRenderer(self.fonts, self.icons)

        self.menu_view = MainMenuView()
        self.load_view = LoadSaveView()
        self.hud_view = HudView()
        self.pause_overlay = PauseOverlay()

        self.mode: str = "menu"  # "menu" | "load" | "game"
        self.return_to: str = "menu"
        self.pause_open: bool = False
        self.map_mode: str = "satellite"
        self.living_enabled: bool = True
        self.living_phase: float = 0.0
        self.running: bool = True

        self._hits: list[HitButton] = []
        self._dragging: bool = False
        self._moved: bool = False
        self._drag_pos: tuple[int, int] = (0, 0)
        self._hover_tile: tuple[int, int] | None = None

    def start_new_world(self, seed: int | None = None, *, fallback_only: bool = False) -> None:
        self.session.new_world(seed=seed, fallback_only=fallback_only)
        self.mode = "game"
        self.pause_open = False
        self.map_renderer.camera_initialized = False

    def load_save(self, path: str | Path) -> None:
        self.session.load_game(path)
        self.mode = "game"
        self.pause_open = False
        self.map_renderer.camera_initialized = False

    def render_frame(self) -> None:
        mouse_pos = pygame.mouse.get_pos() if not self.headless else (0, 0)
        if self.mode == "menu":
            self._hits = self.menu_view.render(self.screen, self.fonts, self.session, mouse_pos)
        elif self.mode == "load":
            self._hits = self.load_view.render(self.screen, self.fonts, self.session, mouse_pos)
        else:
            vp = self.hud_view.map_viewport(self.screen.get_size())
            self.map_renderer.render(
                self.screen,
                vp,
                self.session,
                map_mode=self.map_mode,
                living_enabled=self.living_enabled,
                living_phase=self.living_phase,
                hover_tile=None if self.pause_open else self._hover_tile,
            )
            self._hits = self.hud_view.render(
                self.screen,
                self.fonts,
                self.session,
                self.map_mode,
                self.living_enabled,
                mouse_pos,
            )
            if self.pause_open:
                self._hits = self.pause_overlay.render(self.screen, self.fonts, self.session, mouse_pos)

        if not self.headless:
            pygame.display.flip()

    def _trigger_button(self, hit: HitButton) -> None:
        act = hit.action
        if act == "new_world":
            self.start_new_world()
        elif act == "continue" and hit.payload:
            self.load_save(hit.payload)
        elif act == "open_load":
            self.return_to = "game" if (self.mode == "game" and self.session.state is not None) else "menu"
            self.mode = "load"
            self.pause_open = False
        elif act == "back_menu":
            if self.mode == "load" and self.return_to == "game" and self.session.state is not None:
                self.mode = "game"
                self.pause_open = True
            else:
                self.mode = "menu"
                self.pause_open = False
        elif act == "load_save" and hit.payload:
            self.load_save(hit.payload)
        elif act == "quit":
            self.running = False
        elif act == "toggle_pause":
            self.session.toggle_pause()
        elif act == "set_speed" and hit.payload:
            self.session.set_speed(int(hit.payload))
        elif act == "step_month":
            self.session.step_month()
        elif act == "toggle_layer_menu":
            self.hud_view.layer_menu_open = not self.hud_view.layer_menu_open
        elif act == "cycle_layer":
            idx = LAYER_CYCLE.index(self.map_mode) if self.map_mode in LAYER_CYCLE else 0
            self.map_mode = LAYER_CYCLE[(idx + 1) % len(LAYER_CYCLE)]
            self.hud_view.layer_menu_open = False
        elif act == "set_layer" and hit.payload in LAYER_CYCLE:
            self.map_mode = str(hit.payload)
            self.hud_view.layer_menu_open = False
        elif act == "fit_world":
            self.map_renderer.show_whole_map(self.hud_view.map_viewport(self.screen.get_size()))
            self.hud_view.layer_menu_open = False
        elif act == "toggle_living":
            self.living_enabled = not self.living_enabled
        elif act == "save_game":
            self.session.save_game()
        elif act == "pause_menu":
            self.pause_open = True
        elif act == "resume_pause":
            self.pause_open = False
        elif act == "toggle_left":
            self.hud_view.show_left = not self.hud_view.show_left
        elif act == "toggle_right":
            self.hud_view.show_right = not self.hud_view.show_right
        elif act == "select_country" and hit.payload:
            self.session.selected_country = hit.payload
            cap = self.session.state.capital_center(hit.payload)
            if cap is not None:
                self.session.selected_tile = cap
                self.map_renderer.focus_coord(cap, self.hud_view.map_viewport(self.screen.get_size()))
        elif act == "toggle_intervene":
            self.session.toggle_intervene(hit.payload)

    def handle_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.QUIT:
            self.running = False
            return
        if event.type == pygame.VIDEORESIZE:
            self.screen = pygame.display.set_mode((max(800, event.w), max(600, event.h)), pygame.RESIZABLE)
            if self.mode == "game" and self.session.state is not None:
                vp = self.hud_view.map_viewport(self.screen.get_size())
                self.map_renderer.constrain_camera(vp)
            return

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                if self.mode == "game":
                    if self.hud_view.layer_menu_open:
                        self.hud_view.layer_menu_open = False
                    else:
                        self.pause_open = not self.pause_open
                elif self.mode == "load":
                    self.mode = self.return_to
                    if self.return_to == "game":
                        self.pause_open = True
            elif self.mode == "game" and not self.pause_open:
                if event.key == pygame.K_SPACE:
                    self.session.toggle_pause()
                elif event.key == pygame.K_l:
                    self.living_enabled = not self.living_enabled
                elif event.key == pygame.K_f:
                    self.map_renderer.show_whole_map(self.hud_view.map_viewport(self.screen.get_size()))
                elif event.key == pygame.K_m:
                    idx = LAYER_CYCLE.index(self.map_mode) if self.map_mode in LAYER_CYCLE else 0
                    self.map_mode = LAYER_CYCLE[(idx + 1) % len(LAYER_CYCLE)]
                elif event.key == pygame.K_s and (event.mod & pygame.KMOD_CTRL):
                    self.session.save_game()
                elif event.key in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
                    self.session.set_speed({pygame.K_1: 1, pygame.K_2: 2, pygame.K_3: 4, pygame.K_4: 8}[event.key])
            return

        if event.type == pygame.MOUSEWHEEL and self.mode == "game" and not self.pause_open:
            pos = pygame.mouse.get_pos()
            vp = self.hud_view.map_viewport(self.screen.get_size())
            if vp.collidepoint(pos):
                factor = math.exp(event.y * 0.14)
                self.map_renderer.zoom_at(pos, factor, vp)
            return

        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for hit in reversed(self._hits):
                if hit.rect.collidepoint(event.pos):
                    if hit.action not in ("toggle_layer_menu", "set_layer", "fit_world"):
                        self.hud_view.layer_menu_open = False
                    self._trigger_button(hit)
                    return
            if self.hud_view.layer_menu_open:
                self.hud_view.layer_menu_open = False
                return
            if self.mode == "game" and not self.pause_open:
                vp = self.hud_view.map_viewport(self.screen.get_size())
                if vp.collidepoint(event.pos):
                    self._dragging = True
                    self._moved = False
                    self._drag_pos = event.pos
            return

        if event.type == pygame.MOUSEMOTION:
            if self._dragging:
                dx = event.pos[0] - self._drag_pos[0]
                dy = event.pos[1] - self._drag_pos[1]
                if abs(dx) + abs(dy) > 3:
                    self._moved = True
                self._drag_pos = event.pos
                vp = self.hud_view.map_viewport(self.screen.get_size())
                self.map_renderer.pan(dx, dy, vp)
            elif self.mode == "game" and not self.pause_open:
                vp = self.hud_view.map_viewport(self.screen.get_size())
                self._hover_tile = self.map_renderer.screen_to_tile(
                    event.pos[0], event.pos[1], vp, self.session.state
                )
            return

        if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            was_moved = self._moved
            self._dragging = False
            self._moved = False
            if not was_moved and self.mode == "game" and not self.pause_open:
                vp = self.hud_view.map_viewport(self.screen.get_size())
                if vp.collidepoint(event.pos):
                    tile = self.map_renderer.screen_to_tile(
                        event.pos[0], event.pos[1], vp, self.session.state
                    )
                    if tile is not None:
                        self.session.selected_tile = tile
                        owner = next(
                            (cid for cid, c in self.session.state.countries.items() if tile in c.tiles),
                            None,
                        )
                        if owner:
                            self.session.selected_country = owner

    def update(self, dt: float) -> None:
        if self.mode == "game" and not self.pause_open:
            self.session.tick(dt)
            if not self.session.paused:
                speed_mult = max(0.5, min(3.5, math.sqrt(float(self.session.speed))))
                self.living_phase += dt * speed_mult

    def run(self) -> int:
        while self.running:
            dt = min(0.08, self.clock.tick(60) / 1000.0)
            for event in pygame.event.get():
                self.handle_event(event)
            self.update(dt)
            self.render_frame()
        pygame.quit()
        return 0

    def run_headless_smoke(self) -> dict[str, Any]:
        """Exercise menu, new world, simulation stepping, layers, pause, and save/load headlessly."""
        self.render_frame()
        self.start_new_world(seed=4242, fallback_only=True)
        self.session.paused = False
        self.session.step_month()
        self.session.step_month()
        self.update(0.2)

        for layer in LAYER_CYCLE:
            self.map_mode = layer
            self.render_frame()

        self.pause_open = True
        self.render_frame()
        self.pause_open = False

        save_path = self.session.save_game(name="__smoke_test_tmp")
        try:
            self.load_save(save_path)
            self.render_frame()
            result = {
                "day": self.session.state.day_index,
                "countries": len(self.session.state.countries),
                "save_path": str(save_path),
            }
        finally:
            if save_path.exists():
                save_path.unlink()
            pygame.quit()
        return result
