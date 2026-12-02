"""Native Pygame hexagonal map renderer with pre-baked terrain atlas, rivers, trade links, Living Map figurines, and Stellaris-style country bars."""
from __future__ import annotations

from collections import deque
import math
from typing import Any

import pygame

from desktop.session import DesktopSession
from desktop.theme import (
    BATHYMETRY,
    BIOME_RGB,
    BUILD_COLORS,
    LAKE_BLUE,
    OCEAN_OUTER_POLITICAL,
    OCEAN_OUTER_ROUTES,
    OCEAN_OUTER_SATELLITE,
    RIVER_BLUE,
    SHORE_RIM,
    TEXT_PRIMARY,
    FontBook,
    IconCache,
)
from worldgen import DIR_EVEN, DIR_ODD, hex_distance

SQRT3 = math.sqrt(3.0)
ATLAS_RES = 14
HEX_UNIT_VERTICES = [
    (math.cos(math.radians(60 * i - 30)), math.sin(math.radians(60 * i - 30)))
    for i in range(6)
]


def hex_center(coord: tuple[int, int] | list[int]) -> tuple[float, float]:
    col, row = int(coord[0]), int(coord[1])
    return SQRT3 * (col + 0.5 * (row & 1)), 1.5 * row


def hex_polygon(x: float, y: float, radius: float = 1.0) -> list[tuple[float, float]]:
    return [(x + dx * radius, y + dy * radius) for dx, dy in HEX_UNIT_VERTICES]


class HexMapRenderer:
    """Interactive pan/zoom hex map renderer matching Project EOS world coordinates."""

    def __init__(self, fonts: FontBook, icons: IconCache) -> None:
        self.fonts = fonts
        self.icons = icons
        self._world_sha: str | None = None
        self._grid_w: int = 72
        self._grid_h: int = 54
        self._atlas: pygame.Surface | None = None
        self._atlas_ox: float = 1.0
        self._atlas_oy: float = 1.0
        self._river_tiles: set[tuple[int, int]] = set()
        self._lake_tiles: set[tuple[int, int]] = set()
        self._living_movers: list[dict[str, Any]] = []
        self._living_key: str = ""

        self.fit_scale: float = 12.0
        self.base_off_x: float = 0.0
        self.base_off_y: float = 0.0
        self.zoom: float = 1.0
        self.pan_x: float = 0.0
        self.pan_y: float = 0.0
        self.camera_initialized: bool = False

    def ensure_atlas(self, state: Any) -> None:
        world = state.world
        if world.sha256 == self._world_sha and self._atlas is not None:
            return
        self._world_sha = world.sha256
        meta = world.data["metadata"]
        self._grid_w = int(meta["grid_width"])
        self._grid_h = int(meta["grid_height"])

        self._lake_tiles = {
            (cell["tile"]["col"], cell["tile"]["row"])
            for cell in world.data.get("lake_cells", [])
        }
        self._river_tiles = {
            (cell["tile"]["col"], cell["tile"]["row"])
            for cell in world.data.get("river_cells", [])
        }
        for coord, tile in world.tiles.items():
            if tile.get("land") and tile.get("river"):
                self._river_tiles.add(coord)
            if tile.get("lake") or tile.get("biome") == "lake":
                self._lake_tiles.add(coord)

        # Compute ocean bathymetry BFS depth from coast
        depths: dict[tuple[int, int], int] = {}
        queue: deque[tuple[int, int]] = deque()
        for coord, tile in world.tiles.items():
            if not tile.get("land"):
                for nb in world.neighbors(*coord):
                    if world.tiles.get(nb, {}).get("land"):
                        depths[coord] = 0
                        queue.append(coord)
                        break
        while queue:
            cur = queue.popleft()
            cur_d = depths[cur]
            for nb in world.neighbors(*cur):
                t_nb = world.tiles.get(nb)
                if t_nb and not t_nb.get("land") and nb not in depths:
                    depths[nb] = min(2, cur_d + 1)
                    queue.append(nb)

        world_w = SQRT3 * (self._grid_w + 0.5) + 2.0
        world_h = 1.5 * (self._grid_h - 1) + 2.0
        surf_w = max(64, int(math.ceil(world_w * ATLAS_RES)))
        surf_h = max(64, int(math.ceil(world_h * ATLAS_RES)))
        atlas = pygame.Surface((surf_w, surf_h))
        atlas.fill(OCEAN_OUTER_SATELLITE)

        ox, oy = self._atlas_ox, self._atlas_oy
        for coord, tile in world.tiles.items():
            x, y = hex_center(coord)
            is_lake = coord in self._lake_tiles
            is_river = bool(tile.get("land")) and coord in self._river_tiles and not is_lake
            if is_lake:
                color = LAKE_BLUE
            elif is_river:
                color = RIVER_BLUE
            elif tile.get("land"):
                color = BIOME_RGB.get(tile.get("biome", "grassland"), (120, 159, 112))
            else:
                color = BATHYMETRY[depths.get(coord, 2)]

            pts = [((px + ox) * ATLAS_RES, (py + oy) * ATLAS_RES) for px, py in hex_polygon(x, y, 1.03)]
            pygame.draw.polygon(atlas, color, pts)

            if tile.get("land"):
                dirs = DIR_ODD if coord[1] & 1 else DIR_EVEN
                for side, (dx, dy) in enumerate(dirs):
                    nb = (coord[0] + dx, coord[1] + dy)
                    if depths.get(nb) == 0:
                        v1 = HEX_UNIT_VERTICES[side]
                        v2 = HEX_UNIT_VERTICES[(side + 1) % 6]
                        p1 = ((x + v1[0] + ox) * ATLAS_RES, (y + v1[1] + oy) * ATLAS_RES)
                        p2 = ((x + v2[0] + ox) * ATLAS_RES, (y + v2[1] + oy) * ATLAS_RES)
                        pygame.draw.line(atlas, SHORE_RIM, p1, p2, 1)

        self._atlas = atlas
        self.camera_initialized = False

    def _base_metrics(self, viewport: pygame.Rect) -> None:
        w, h = max(320, viewport.width), max(240, viewport.height)
        bw = SQRT3 * (72 + 1)
        bh = 1.5 * (54 + 1)
        self.fit_scale = min((w - 50) / bw, (h - 66) / bh)
        self.base_off_x = (w - bw * self.fit_scale) / 2.0 + SQRT3 * self.fit_scale * 0.5
        self.base_off_y = (h - bh * self.fit_scale) / 2.0 + 1.5 * self.fit_scale

    def min_zoom(self, viewport: pygame.Rect) -> float:
        if not self.fit_scale:
            return 0.35
        w, h = max(320, viewport.width), max(240, viewport.height)
        whole = min(
            (w - 26) / (SQRT3 * (self._grid_w + 0.5) * self.fit_scale),
            (h - 72) / ((1.5 * self._grid_h + 1) * self.fit_scale),
        )
        return max(0.2, min(0.7, whole * 0.92))

    def constrain_camera(self, viewport: pygame.Rect, free_margin: bool = True) -> None:
        scale = self.fit_scale * self.zoom
        w, h = viewport.width, viewport.height
        pad_x = min(w * 0.32, max(240.0, w * 0.25)) if free_margin else 0.0
        pad_y = min(h * 0.28, max(130.0, h * 0.20)) if free_margin else 0.0

        def fit(offset: float, pan: float, minimum: float, maximum: float, end: float, pad: float) -> float:
            if not free_margin and (maximum - minimum) * scale <= end:
                return (end - (minimum + maximum) * scale) / 2.0 - offset
            min_pan = pad - offset - maximum * scale
            max_pan = (end - pad) - offset - minimum * scale
            if min_pan > max_pan:
                return (min_pan + max_pan) / 2.0
            return max(min_pan, min(max_pan, pan))

        self.pan_x = fit(self.base_off_x, self.pan_x, -1.0, SQRT3 * (self._grid_w - 0.5) + 1.0, float(w), pad_x)
        self.pan_y = fit(self.base_off_y, self.pan_y, -1.0, 1.5 * (self._grid_h - 1) + 1.0, float(h), pad_y)

    def fit_map(self, viewport: pygame.Rect, session: DesktopSession) -> None:
        self._base_metrics(viewport)
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        if session.state is not None and session.selected_country:
            cap = session.state.capital_center(session.selected_country)
            if cap:
                wx, wy = hex_center(cap)
                self.pan_x = viewport.width / 2.0 - self.base_off_x - wx * self.fit_scale
                self.pan_y = viewport.height / 2.0 - self.base_off_y - wy * self.fit_scale
        self.constrain_camera(viewport)
        self.camera_initialized = True

    def show_whole_map(self, viewport: pygame.Rect) -> None:
        self._base_metrics(viewport)
        self.zoom = min(
            (viewport.width - 26) / (SQRT3 * (self._grid_w + 0.5) * self.fit_scale),
            (viewport.height - 72) / ((1.5 * self._grid_h + 1) * self.fit_scale),
        )
        self.constrain_camera(viewport, free_margin=False)
        self.camera_initialized = True

    def focus_coord(self, coord: tuple[int, int] | list[int], viewport: pygame.Rect) -> None:
        scale = self.fit_scale * self.zoom
        wx, wy = hex_center(coord)
        self.pan_x = viewport.width / 2.0 - self.base_off_x - wx * scale
        self.pan_y = viewport.height / 2.0 - self.base_off_y - wy * scale
        self.constrain_camera(viewport)

    def pan(self, dx: float, dy: float, viewport: pygame.Rect) -> None:
        self.pan_x += dx
        self.pan_y += dy
        self.constrain_camera(viewport)

    def zoom_at(self, screen_pos: tuple[int, int], factor: float, viewport: pygame.Rect) -> None:
        mx = screen_pos[0] - viewport.left
        my = screen_pos[1] - viewport.top
        old = self.zoom
        self.zoom = max(self.min_zoom(viewport), min(8.0, old * factor))
        k = self.zoom / old
        self.pan_x = mx - (mx - (self.base_off_x + self.pan_x)) * k - self.base_off_x
        self.pan_y = my - (my - (self.base_off_y + self.pan_y)) * k - self.base_off_y
        self.constrain_camera(viewport)

    def world_to_screen(self, wx: float, wy: float, viewport: pygame.Rect) -> tuple[float, float]:
        scale = self.fit_scale * self.zoom
        return (
            viewport.left + self.base_off_x + self.pan_x + wx * scale,
            viewport.top + self.base_off_y + self.pan_y + wy * scale,
        )

    def screen_to_tile(
        self, sx: int, sy: int, viewport: pygame.Rect, state: Any
    ) -> tuple[int, int] | None:
        if state is None or not viewport.collidepoint(sx, sy):
            return None
        scale = self.fit_scale * self.zoom
        wx = (sx - viewport.left - self.base_off_x - self.pan_x) / scale
        wy = (sy - viewport.top - self.base_off_y - self.pan_y) / scale
        approx_row = max(0, min(self._grid_h - 1, int(round(wy / 1.5))))
        best: tuple[int, int] | None = None
        best_dist = 1.2
        for r in range(max(0, approx_row - 2), min(self._grid_h, approx_row + 3)):
            approx_col = int(round(wx / SQRT3 - 0.5 * (r & 1)))
            for c in range(max(0, approx_col - 2), min(self._grid_w, approx_col + 3)):
                coord = (c, r)
                if coord not in state.world.tiles:
                    continue
                tx, ty = hex_center(coord)
                dist = math.hypot(wx - tx, wy - ty)
                if dist < best_dist:
                    best_dist = dist
                    best = coord
        return best

    def _sync_living_movers(self, session: DesktopSession) -> None:
        state = session.state
        if state is None:
            self._living_movers = []
            self._living_key = ""
            return
        total_b = sum(len(c.buildings) for c in state.countries.values())
        key = f"{state.day_index}|{len(state.countries)}|{total_b}"
        if key == self._living_key:
            return
        self._living_key = key
        movers: list[dict[str, Any]] = []
        max_ambient = 24
        for cid, country in state.countries.items():
            color = session.country_color(cid)
            own_built = [
                coord for coord, btype in country.buildings.items() if btype != "ROAD"
            ]
            for city in country.cities:
                if len(movers) >= max_ambient:
                    break
                pop_factor = 1 if city.siege else (2 if city.population >= 15000 else 1)
                targets = [p for p in own_built if hex_distance(p, city.center) <= 6]
                if not targets:
                    targets = [t for t in city.tiles if t != city.center]
                if not targets:
                    continue
                for i in range(pop_factor):
                    if len(movers) >= max_ambient:
                        break
                    dest = targets[(i * 3 + city.center[0] + city.center[1]) % len(targets)]
                    movers.append({
                        "kind": "civilian",
                        "cid": cid,
                        "color": color,
                        "from": city.center,
                        "to": dest,
                        "phase": (i * 0.37 + city.center[0] * 0.13) % 1.0,
                        "speed": 0.045 + ((i + city.center[1]) % 3) * 0.01,
                    })
            for city in country.cities:
                for route in city.logistics_routes:
                    if len(movers) >= max_ambient:
                        break
                    path = route.get("path") or []
                    if len(path) >= 2:
                        has_rail = any(
                            int(country.road_levels.get(tuple(p), 1)) >= 3
                            for p in path
                        )
                        movers.append({
                            "kind": "wagon",
                            "cid": cid,
                            "color": color,
                            "path": [tuple(p) for p in path],
                            "phase": (city.center[0] * 0.19) % 1.0,
                            "speed": 0.075 if has_rail else 0.05,
                        })
        self._living_movers = movers

    @staticmethod
    def _interpolate_route(pts: list[tuple[int, int]], t: float) -> tuple[float, float, int]:
        clamped = max(0.0, min(1.0, t))
        scaled = clamped * (len(pts) - 1)
        idx = min(len(pts) - 2, int(scaled))
        frac = scaled - idx
        ax, ay = hex_center(pts[idx])
        bx, by = hex_center(pts[idx + 1])
        return ax + (bx - ax) * frac, ay + (by - ay) * frac, (1 if bx >= ax else -1)

    def _draw_bean_pawn(
        self, surface: pygame.Surface, sx: float, sy: float, sz: float, color: tuple[int, int, int], facing: int
    ) -> None:
        r = max(2, int(round(sz * 0.48)))
        bh = max(4, int(round(sz * 1.1)))
        bw = max(3, int(round(sz * 0.85)))
        ix, iy = int(round(sx)), int(round(sy))
        pygame.draw.ellipse(surface, (0, 0, 0), (ix - bw // 2 - 1, iy - 1, bw + 2, bh + 2))
        pygame.draw.ellipse(surface, color, (ix - bw // 2, iy, bw, bh))
        head_y = iy - max(2, r // 2)
        pygame.draw.circle(surface, (16, 22, 26), (ix, head_y), r + 1)
        pygame.draw.circle(surface, (242, 226, 200), (ix, head_y), r)
        eye_x = ix + (1 if facing >= 0 else -1)
        pygame.draw.circle(surface, (16, 22, 26), (eye_x, head_y), max(1, r // 3))

    def _draw_wagon(
        self, surface: pygame.Surface, sx: float, sy: float, sz: float, color: tuple[int, int, int]
    ) -> None:
        ix, iy = int(round(sx)), int(round(sy))
        w = max(6, int(round(sz * 1.4)))
        h = max(4, int(round(sz * 0.85)))
        pygame.draw.rect(surface, (16, 22, 26), (ix - w // 2 - 1, iy - h // 2 - 1, w + 2, h + 2), border_radius=2)
        pygame.draw.rect(surface, (238, 228, 210), (ix - w // 2, iy - h // 2, w, h), border_radius=2)
        pygame.draw.rect(surface, color, (ix - w // 2 + 1, iy - h // 2 + 1, max(2, w // 3), h - 2))
        wheel_r = max(2, h // 3)
        pygame.draw.circle(surface, (105, 68, 36), (ix - w // 4, iy + h // 2), wheel_r)
        pygame.draw.circle(surface, (105, 68, 36), (ix + w // 4, iy + h // 2), wheel_r)

    def render(
        self,
        surface: pygame.Surface,
        viewport: pygame.Rect,
        session: DesktopSession,
        map_mode: str = "satellite",
        living_enabled: bool = True,
        living_phase: float = 0.0,
        hover_tile: tuple[int, int] | None = None,
    ) -> None:
        outer = (
            OCEAN_OUTER_POLITICAL
            if map_mode == "political"
            else (OCEAN_OUTER_ROUTES if map_mode == "routes" else OCEAN_OUTER_SATELLITE)
        )
        surface.fill(outer, viewport)
        state = session.state
        if state is None:
            return
        self.ensure_atlas(state)
        if not self.camera_initialized:
            self.fit_map(viewport, session)

        prev_clip = surface.get_clip()
        surface.set_clip(viewport)
        try:
            scale = self.fit_scale * self.zoom
            self._blit_terrain_crop(surface, viewport, scale)
            self._draw_territories(surface, viewport, session, scale, political=(map_mode == "political"))
            self._draw_roads(surface, viewport, state, scale)
            if map_mode == "routes":
                self._draw_trade_links(surface, viewport, state, scale)
            if living_enabled:
                self._draw_living_map(surface, viewport, session, scale, living_phase)
            self._draw_armies(surface, viewport, session, scale)
            self._draw_cities_and_countries(surface, viewport, session, scale)
            if session.selected_tile is not None:
                wx, wy = hex_center(session.selected_tile)
                pts = [self.world_to_screen(px, py, viewport) for px, py in hex_polygon(wx, wy, 1.02)]
                pygame.draw.polygon(surface, (255, 242, 188), pts, max(2, int(round(0.14 * scale))))
            if hover_tile is not None and hover_tile in state.world.tiles:
                self._draw_hover_card(surface, viewport, session, hover_tile)
        finally:
            surface.set_clip(prev_clip)

    def _blit_terrain_crop(self, surface: pygame.Surface, viewport: pygame.Rect, scale: float) -> None:
        if self._atlas is None:
            return
        atlas_w, atlas_h = self._atlas.get_size()
        ratio = scale / ATLAS_RES

        # World coordinates corresponding to viewport top-left & bottom-right
        wx0 = (-self.base_off_x - self.pan_x) / scale
        wy0 = (-self.base_off_y - self.pan_y) / scale
        wx1 = (viewport.width - self.base_off_x - self.pan_x) / scale
        wy1 = (viewport.height - self.base_off_y - self.pan_y) / scale

        ax0 = (wx0 + self._atlas_ox) * ATLAS_RES
        ay0 = (wy0 + self._atlas_oy) * ATLAS_RES
        ax1 = (wx1 + self._atlas_ox) * ATLAS_RES
        ay1 = (wy1 + self._atlas_oy) * ATLAS_RES

        sx0 = max(0, int(math.floor(ax0)))
        sy0 = max(0, int(math.floor(ay0)))
        sx1 = min(atlas_w, int(math.ceil(ax1)))
        sy1 = min(atlas_h, int(math.ceil(ay1)))
        if sx1 <= sx0 or sy1 <= sy0:
            return

        src_rect = pygame.Rect(sx0, sy0, sx1 - sx0, sy1 - sy0)
        dst_x = viewport.left + int(round((sx0 - ax0) * ratio))
        dst_y = viewport.top + int(round((sy0 - ay0) * ratio))
        dst_w = max(1, int(round(src_rect.width * ratio)))
        dst_h = max(1, int(round(src_rect.height * ratio)))

        sub = self._atlas.subsurface(src_rect)
        try:
            scaled = pygame.transform.smoothscale(sub, (dst_w, dst_h))
        except Exception:
            scaled = pygame.transform.scale(sub, (dst_w, dst_h))
        surface.blit(scaled, (dst_x, dst_y))

    def _draw_territories(
        self, surface: pygame.Surface, viewport: pygame.Rect, session: DesktopSession, scale: float, political: bool
    ) -> None:
        state = session.state
        owners: dict[tuple[int, int], str] = {
            coord: cid for cid, c in state.countries.items() for coord in c.tiles
        }
        fill_surf = pygame.Surface(viewport.size, pygame.SRCALPHA) if political else None
        for cid, country in state.countries.items():
            rgb = session.country_color(cid)
            fill_col = (*rgb, 88) if political else (*rgb, 34)
            if fill_surf is None:
                fill_surf = pygame.Surface(viewport.size, pygame.SRCALPHA)
            for coord in country.tiles:
                wx, wy = hex_center(coord)
                sx, sy = self.world_to_screen(wx, wy, viewport)
                if sx < viewport.left - scale * 2 or sx > viewport.right + scale * 2:
                    continue
                if sy < viewport.top - scale * 2 or sy > viewport.bottom + scale * 2:
                    continue
                local_pts = [
                    (sx - viewport.left + dx * scale * 0.96, sy - viewport.top + dy * scale * 0.96)
                    for dx, dy in HEX_UNIT_VERTICES
                ]
                pygame.draw.polygon(fill_surf, fill_col, local_pts)

                dirs = DIR_ODD if coord[1] & 1 else DIR_EVEN
                for side, (dx, dy) in enumerate(dirs):
                    if owners.get((coord[0] + dx, coord[1] + dy)) != cid:
                        v1 = HEX_UNIT_VERTICES[side]
                        v2 = HEX_UNIT_VERTICES[(side + 1) % 6]
                        p1 = (sx + v1[0] * scale, sy + v1[1] * scale)
                        p2 = (sx + v2[0] * scale, sy + v2[1] * scale)
                        pygame.draw.line(surface, rgb, p1, p2, max(2, int(round(0.12 * scale))))
        if fill_surf is not None:
            surface.blit(fill_surf, viewport.topleft)

    def _draw_roads(self, surface: pygame.Surface, viewport: pygame.Rect, state: Any, scale: float) -> None:
        all_roads: set[tuple[int, int]] = set()
        road_levels: dict[tuple[int, int], int] = {}
        for country in state.countries.values():
            for coord in country.roads:
                all_roads.add(coord)
            for coord, lvl in country.road_levels.items():
                road_levels[coord] = max(road_levels.get(coord, 1), int(lvl))
        drawn: set[tuple[tuple[int, int], tuple[int, int]]] = set()
        for coord in all_roads:
            wx, wy = hex_center(coord)
            p1 = self.world_to_screen(wx, wy, viewport)
            for nb in state.world.neighbors(*coord):
                if nb not in all_roads:
                    continue
                edge = (coord, nb) if coord < nb else (nb, coord)
                if edge in drawn:
                    continue
                drawn.add(edge)
                nwx, nwy = hex_center(nb)
                p2 = self.world_to_screen(nwx, nwy, viewport)
                lvl = max(road_levels.get(coord, 1), road_levels.get(nb, 1))
                col = (186, 174, 148) if lvl >= 3 else (206, 172, 114)
                pygame.draw.line(surface, (16, 26, 30), p1, p2, max(3, int(round(0.22 * scale))))
                pygame.draw.line(surface, col, p1, p2, max(1, int(round(0.11 * scale))))

    def _draw_trade_links(self, surface: pygame.Surface, viewport: pygame.Rect, state: Any, scale: float) -> None:
        for cid, country in state.countries.items():
            for pact in state.pacts.values():
                if pact.get("pact") != "TRADE" or pact.get("status") != "ACTIVE" or pact.get("sender") != cid:
                    continue
                partner = state.countries.get(pact.get("target"))
                if partner is None or not country.cities or not partner.cities:
                    continue
                ax, ay = hex_center(country.cities[0].center)
                bx, by = hex_center(partner.cities[0].center)
                p1 = self.world_to_screen(ax, ay, viewport)
                p2 = self.world_to_screen(bx, by, viewport)
                self._draw_dashed_line(surface, (212, 168, 86), p1, p2, max(2, int(round(0.12 * scale))))

    @staticmethod
    def _draw_dashed_line(
        surface: pygame.Surface,
        color: tuple[int, int, int],
        p1: tuple[float, float],
        p2: tuple[float, float],
        width: int,
        dash: float = 10.0,
    ) -> None:
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        dist = math.hypot(dx, dy)
        if dist < 2:
            return
        steps = max(1, int(dist / (dash * 1.6)))
        for i in range(steps):
            t0 = i / steps
            t1 = min(1.0, (i + 0.55) / steps)
            pygame.draw.line(
                surface,
                color,
                (p1[0] + dx * t0, p1[1] + dy * t0),
                (p1[0] + dx * t1, p1[1] + dy * t1),
                width,
            )

    def _draw_living_map(
        self,
        surface: pygame.Surface,
        viewport: pygame.Rect,
        session: DesktopSession,
        scale: float,
        living_phase: float,
    ) -> None:
        self._sync_living_movers(session)
        sz = max(5.0, min(11.0, 0.25 * scale))
        for mover in self._living_movers:
            if mover["kind"] == "civilian" and scale < 9:
                continue
            pts = [mover["from"], mover["to"]] if mover["kind"] == "civilian" else mover["path"]
            if len(pts) < 2:
                continue
            cycle = (living_phase * mover["speed"] + mover["phase"]) % 2.0
            t = cycle if cycle <= 1.0 else (2.0 - cycle)
            wx, wy, facing = self._interpolate_route(pts, t)
            sx, sy = self.world_to_screen(wx, wy, viewport)
            if not viewport.collidepoint(sx, sy):
                continue
            bob = 0.0 if session.paused else abs(math.sin(living_phase * 5.0 + mover["phase"] * 10.0)) * 1.4
            if mover["kind"] == "civilian":
                self._draw_bean_pawn(surface, sx, sy - bob, sz * 0.9, mover["color"], facing)
            else:
                self._draw_wagon(surface, sx, sy - bob, sz, mover["color"])

    def _draw_armies(
        self, surface: pygame.Surface, viewport: pygame.Rect, session: DesktopSession, scale: float
    ) -> None:
        state = session.state
        font = self.fonts.get(11, bold=True)
        for cid, country in state.countries.items():
            rgb = session.country_color(cid)
            for army in country.armies:
                if army.strength <= 0 or army.tile is None:
                    continue
                if army.march and len(army.march.route) >= 2:
                    pts = [self.world_to_screen(*hex_center(p), viewport) for p in army.march.route]
                    pygame.draw.lines(surface, rgb, False, pts, max(2, int(round(0.11 * scale))))
                wx, wy = hex_center(army.tile)
                sx, sy = self.world_to_screen(wx, wy - 0.28, viewport)
                if not viewport.collidepoint(sx, sy):
                    continue
                rad = max(7, min(12, int(round(0.24 * scale))))
                ix, iy = int(round(sx)), int(round(sy))
                pygame.draw.circle(surface, (7, 20, 27), (ix, iy), rad + 1)
                pygame.draw.circle(surface, rgb, (ix, iy), rad + 1, 2)
                txt = font.render(str(army.strength), True, (245, 237, 224))
                surface.blit(txt, (ix - txt.get_width() // 2, iy - txt.get_height() // 2))

    def _draw_cities_and_countries(
        self, surface: pygame.Surface, viewport: pygame.Rect, session: DesktopSession, scale: float
    ) -> None:
        state = session.state
        occupied: list[pygame.Rect] = []
        city_font = self.fonts.get(12, bold=True)
        country_font = self.fonts.get(12, bold=True)
        cnt_font = self.fonts.get(11, bold=True)

        # Draw capitals and city banners
        for cid, country in state.countries.items():
            rgb = session.country_color(cid)
            for city in country.cities:
                wx, wy = hex_center(city.center)
                sx, sy = self.world_to_screen(wx, wy, viewport)
                if not viewport.collidepoint(sx, sy):
                    continue
                is_cap = state.is_capital(country, city)
                if is_cap:
                    palace = self.icons.get_scaled("palace.png", max(14, int(round(0.85 * scale))))
                    if palace is not None:
                        surface.blit(palace, (int(sx - palace.get_width() // 2), int(sy - palace.get_height() // 2)))
                    else:
                        pygame.draw.circle(surface, rgb, (int(sx), int(sy)), max(5, int(round(0.32 * scale))))
                        pygame.draw.circle(surface, (255, 242, 188), (int(sx), int(sy)), max(5, int(round(0.32 * scale))), 2)
                else:
                    cicon = self.icons.get_scaled("city_center.png", max(12, int(round(0.65 * scale))))
                    if cicon is not None:
                        surface.blit(cicon, (int(sx - cicon.get_width() // 2), int(sy - cicon.get_height() // 2)))
                    else:
                        pygame.draw.rect(surface, (232, 221, 196), (int(sx - 4), int(sy - 4), 8, 8))

                prefix = "★ " if is_cap else ""
                pop_k = f"{city.population // 1000}k" if city.population >= 1000 else str(city.population)
                label_s = city_font.render(f"{prefix}{city.name}  {pop_k}", True, TEXT_PRIMARY)
                box = pygame.Rect(
                    int(sx - (label_s.get_width() + 14) // 2),
                    int(sy + max(8, 0.35 * scale)),
                    label_s.get_width() + 14,
                    20,
                )
                if any(box.colliderect(o.inflate(4, 4)) for o in occupied):
                    continue
                occupied.append(box)
                pygame.draw.rect(surface, (10, 26, 35), box, border_radius=4)
                pygame.draw.rect(surface, (91, 115, 116), box, 1, border_radius=4)
                pygame.draw.rect(surface, rgb, (box.left + 2, box.top + 3, 3, box.height - 6))
                surface.blit(label_s, (box.left + 8, box.top + (box.height - label_s.get_height()) // 2))

        # Stellaris-style country label + building summary icon strip underneath
        for cid, country in state.countries.items():
            cap = state.capital_center(cid)
            if cap is None:
                continue
            wx, wy = hex_center(cap)
            sx, sy = self.world_to_screen(wx, wy, viewport)
            rgb = session.country_color(cid)
            title = f"{country.name} · {len(country.tiles)} 格"
            title_surf = country_font.render(title, True, (240, 232, 209))
            name_w = title_surf.get_width() + 14
            summary = session.country_building_summary(cid)

            item_widths: list[int] = []
            for _, cnt in summary:
                cs = cnt_font.render(str(cnt), True, (232, 223, 202))
                item_widths.append(13 + 2 + cs.get_width())
            row_w = (10 + sum(item_widths) + 5 * (len(summary) - 1)) if summary else 0
            box_w = max(name_w, row_w)
            top = int(sy - 36 - min(18, scale * 0.45))
            box = pygame.Rect(int(sx - box_w // 2), top, box_w, 22 + (21 if summary else 0))
            if not viewport.colliderect(box) or any(box.colliderect(o.inflate(4, 4)) for o in occupied):
                continue
            occupied.append(box)

            name_rect = pygame.Rect(int(sx - name_w // 2), top, name_w, 22)
            pygame.draw.rect(surface, (9, 24, 32), name_rect, border_radius=3)
            pygame.draw.rect(surface, rgb, (name_rect.left, name_rect.top, 3, 22))
            surface.blit(title_surf, (name_rect.left + 8, name_rect.top + (22 - title_surf.get_height()) // 2))

            if summary:
                bar_rect = pygame.Rect(int(sx - row_w // 2), top + 24, row_w, 19)
                pygame.draw.rect(surface, (8, 21, 29), bar_rect, border_radius=3)
                pygame.draw.rect(surface, rgb, (bar_rect.left, bar_rect.top, 2, 19))
                cx_cursor = bar_rect.left + 6
                for idx, (btype, cnt) in enumerate(summary):
                    icon = self.icons.get_building(btype, 13)
                    if icon is not None:
                        surface.blit(icon, (cx_cursor, bar_rect.top + 3))
                    else:
                        bcol = BUILD_COLORS.get(btype, (215, 171, 96))
                        pygame.draw.circle(surface, bcol, (cx_cursor + 6, bar_rect.top + 9), 5)
                    cs = cnt_font.render(str(cnt), True, (232, 223, 202))
                    surface.blit(cs, (cx_cursor + 15, bar_rect.top + (19 - cs.get_height()) // 2))
                    cx_cursor += item_widths[idx] + 5

    def _draw_hover_card(
        self, surface: pygame.Surface, viewport: pygame.Rect, session: DesktopSession, coord: tuple[int, int]
    ) -> None:
        from desktop.theme import BIOME_NAMES, BUILD_NAMES

        tile = session.state.world.tiles.get(coord)
        if not tile:
            return
        biome = "lake" if coord in self._lake_tiles else ("river" if coord in self._river_tiles and tile.get("land") else tile.get("biome", ""))
        biome_label = "河流" if biome == "river" else BIOME_NAMES.get(biome, biome)
        owner = next((cid for cid, c in session.state.countries.items() if coord in c.tiles), None)
        owner_label = session.country_name(owner) if owner else "无国家控制"
        btype = session.state.countries[owner].buildings.get(coord) if owner else None
        line1 = f"{biome_label} · {coord[0]},{coord[1]}"
        line2 = owner_label + (f" · {BUILD_NAMES.get(btype, btype)}" if btype else "")

        f1 = self.fonts.get(12, bold=True)
        f2 = self.fonts.get(11)
        s1 = f1.render(line1, True, TEXT_PRIMARY)
        s2 = f2.render(line2, True, (168, 192, 200))
        w = max(s1.get_width(), s2.get_width()) + 20
        box = pygame.Rect(viewport.left + 12, viewport.bottom - 58, w, 46)
        pygame.draw.rect(surface, (10, 26, 35), box, border_radius=6)
        pygame.draw.rect(surface, (58, 86, 97), box, 1, border_radius=6)
        surface.blit(s1, (box.left + 10, box.top + 6))
        surface.blit(s2, (box.left + 10, box.top + 25))
