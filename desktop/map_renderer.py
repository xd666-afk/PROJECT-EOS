"""Native Pygame hexagonal map renderer matching the web dashboard's 7 layers, hex borders, pure water tiles, Living Map figurines, and Stellaris-style country bars."""
from __future__ import annotations

from collections import deque
import math
from typing import Any

import pygame

from desktop.session import DesktopSession
from desktop.theme import (
    BATHYMETRY,
    BIOME_NAMES,
    BIOME_RGB,
    BUILD_COLORS,
    BUILD_NAMES,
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
ATLAS_RES = 16
HEX_UNIT_VERTICES = [
    (math.cos(math.radians(60 * i - 30)), math.sin(math.radians(60 * i - 30)))
    for i in range(6)
]

MAP_LAYERS: tuple[tuple[str, str], ...] = (
    ("satellite", "卫星"),
    ("political", "政治"),
    ("terrain", "地形"),
    ("rain", "降水"),
    ("resources", "资源"),
    ("routes", "路线"),
    ("logistics", "物流"),
)

OCEAN_OUTER_BY_MODE: dict[str, tuple[int, int, int]] = {
    "satellite": OCEAN_OUTER_SATELLITE,
    "terrain": OCEAN_OUTER_SATELLITE,
    "political": OCEAN_OUTER_POLITICAL,
    "rain": (20, 60, 77),
    "resources": OCEAN_OUTER_ROUTES,
    "routes": OCEAN_OUTER_ROUTES,
    "logistics": OCEAN_OUTER_ROUTES,
}

RESOURCE_COLORS: dict[str, tuple[int, int, int]] = {
    "grain": (216, 193, 101),
    "metal": (185, 197, 206),
    "timber": (86, 162, 118),
    "stone": (182, 169, 157),
    "pasture": (182, 183, 124),
}


def hex_center(coord: tuple[int, int] | list[int]) -> tuple[float, float]:
    col, row = int(coord[0]), int(coord[1])
    return SQRT3 * (col + 0.5 * (row & 1)), 1.5 * row


def hex_polygon(x: float, y: float, radius: float = 1.0) -> list[tuple[float, float]]:
    return [(x + dx * radius, y + dy * radius) for dx, dy in HEX_UNIT_VERTICES]


def hex_edge_vertices(side: int) -> tuple[tuple[float, float], tuple[float, float]]:
    """Return the exact pair of unit hex vertices bordering neighbor `side` in DIR_EVEN/DIR_ODD."""
    start = (6 - side) % 6
    end = (start + 1) % 6
    return HEX_UNIT_VERTICES[start], HEX_UNIT_VERTICES[end]


def _mix_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(a[0] + (b[0] - a[0]) * t)),
        int(round(a[1] + (b[1] - a[1]) * t)),
        int(round(a[2] + (b[2] - a[2]) * t)),
    )


def elevation_color(elev: float) -> tuple[int, int, int]:
    stops = (
        (0.0, (184, 205, 168)),
        (250.0, (151, 182, 133)),
        (650.0, (190, 185, 132)),
        (1200.0, (176, 151, 109)),
        (1900.0, (153, 135, 117)),
        (2600.0, (178, 172, 160)),
        (3400.0, (232, 232, 220)),
    )
    z = max(0.0, float(elev))
    for idx in range(1, len(stops)):
        if z <= stops[idx][0]:
            span = stops[idx][0] - stops[idx - 1][0]
            t = (z - stops[idx - 1][0]) / span if span > 0 else 0.0
            return _mix_rgb(stops[idx - 1][1], stops[idx][1], t)
    return (238, 238, 230)


def rain_color(precip: float) -> tuple[int, int, int]:
    return _mix_rgb((206, 190, 147), (31, 93, 127), min(1.0, max(0.0, float(precip)) / 1500.0))


def _tile_elev(tile: dict[str, Any] | None) -> float:
    if not tile:
        return 0.0
    return float(tile.get("elevation_m", tile.get("elevation", 0.0)) or 0.0)


def _tile_precip(tile: dict[str, Any] | None) -> float:
    if not tile:
        return 500.0
    return float(tile.get("annual_precip_mm", tile.get("precipitation", 500.0)) or 0.0)


def dominant_resource(tile: dict[str, Any]) -> str | None:
    if not tile.get("land"):
        return None
    biome = tile.get("biome", "grassland")
    elev = _tile_elev(tile)
    precip = _tile_precip(tile)
    has_river = bool(tile.get("river"))
    scores = {
        "grain": (0.55 if biome in ("grassland", "wetland", "savanna") else 0.15)
        + min(1.0, precip / 1100.0) * 0.3
        + (0.25 if has_river else 0.0),
        "metal": max(0.0, elev - 280.0) / 2100.0 + (0.15 if biome in ("steppe", "alpine") else 0.0),
        "timber": (0.75 if biome in ("forest", "rainforest") else 0.0) + (0.1 if has_river else 0.0),
        "stone": min(0.9, (elev - 800.0) / 1800.0) if elev > 1050.0 else 0.0,
        "pasture": 0.58 if biome in ("steppe", "savanna") else 0.0,
    }
    best_kind, best_val = max(scores.items(), key=lambda kv: kv[1])
    return best_kind if best_val > 0.24 else None


def satellite_land_color(tile: dict[str, Any], tiles: dict[tuple[int, int], dict[str, Any]]) -> tuple[int, int, int]:
    biome = tile.get("biome", "grassland")
    elev = max(0.0, _tile_elev(tile))
    precip = _tile_precip(tile)
    base_map = {
        "desert": (192, 162, 108),
        "alpine": (112, 120, 116),
        "tundra": (135, 148, 127),
        "forest": (50, 105, 70),
        "rainforest": (36, 92, 64),
        "wetland": (76, 130, 115),
        "steppe": (150, 140, 92),
        "savanna": (140, 152, 82),
    }
    base = base_map.get(biome, (104, 145, 86))
    dry = 1.0 - min(1.0, max(0.0, precip) / 1200.0)
    base = _mix_rgb(base, (125, 100, 70), dry * 0.35)
    base = _mix_rgb(base, (180, 184, 172), min(1.0, elev / 3000.0) * 0.28)
    col, row = int(tile["col"]), int(tile["row"])
    west = tiles.get((col - 1, row))
    north = tiles.get((col, row - 1))
    east = tiles.get((col + 1, row))
    south = tiles.get((col, row + 1))
    relief = (
        (_tile_elev(west) - elev if west else 0.0)
        + (_tile_elev(north) - elev if north else 0.0)
        + (elev - _tile_elev(east) if east else 0.0)
        + (elev - _tile_elev(south) if south else 0.0)
    ) * 0.00022
    shade = max(-0.2, min(0.2, relief))
    raw_noise = math.sin(col * 12.9898 + row * 78.233) * 43758.5453
    noise = (raw_noise - math.floor(raw_noise)) * 7.0
    return (
        max(0, min(255, int(round(base[0] * (1.0 + shade) + noise)))),
        max(0, min(255, int(round(base[1] * (1.0 + shade) + noise)))),
        max(0, min(255, int(round(base[2] * (1.0 + shade) + noise)))),
    )


class HexMapRenderer:
    """Interactive pan/zoom hex map renderer matching Project EOS web dashboard layers."""

    def __init__(self, fonts: FontBook, icons: IconCache) -> None:
        self.fonts = fonts
        self.icons = icons
        self._world_sha: str | None = None
        self._grid_w: int = 72
        self._grid_h: int = 54
        self._atlases: dict[str, pygame.Surface] = {}
        self._depths: dict[tuple[int, int], int] = {}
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

    def _prepare_world_cache(self, state: Any) -> None:
        world = state.world
        if world.sha256 == self._world_sha and self._depths:
            return
        self._world_sha = world.sha256
        self._atlases.clear()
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
        self._depths = depths
        self.camera_initialized = False

    def ensure_atlas(self, state: Any, map_mode: str = "satellite") -> pygame.Surface:
        self._prepare_world_cache(state)
        mode_key = map_mode if map_mode in OCEAN_OUTER_BY_MODE else "satellite"
        if mode_key in self._atlases:
            return self._atlases[mode_key]

        world = state.world
        world_w = SQRT3 * (self._grid_w + 0.5) + 2.0
        world_h = 1.5 * (self._grid_h - 1) + 2.0
        surf_w = max(64, int(math.ceil(world_w * ATLAS_RES)))
        surf_h = max(64, int(math.ceil(world_h * ATLAS_RES)))
        atlas = pygame.Surface((surf_w, surf_h))
        outer_bg = OCEAN_OUTER_BY_MODE.get(mode_key, OCEAN_OUTER_SATELLITE)
        atlas.fill(outer_bg)

        ox, oy = self._atlas_ox, self._atlas_oy
        grid_dark = (8, 26, 34)
        grid_muted = (38, 62, 68)

        for coord, tile in world.tiles.items():
            x, y = hex_center(coord)
            is_land = bool(tile.get("land"))
            is_lake = coord in self._lake_tiles
            is_river = is_land and coord in self._river_tiles and not is_lake

            if mode_key == "satellite":
                if is_lake:
                    color = LAKE_BLUE
                elif is_river:
                    color = RIVER_BLUE
                elif is_land:
                    color = satellite_land_color(tile, world.tiles)
                else:
                    color = BATHYMETRY[self._depths.get(coord, 2)]
                edge_col = _mix_rgb(color, grid_dark, 0.24) if is_land else _mix_rgb(color, (6, 22, 30), 0.16)
            elif mode_key == "political":
                if is_lake:
                    color = LAKE_BLUE
                elif is_river:
                    color = RIVER_BLUE
                elif is_land:
                    color = BIOME_RGB.get(tile.get("biome", "grassland"), (113, 133, 123))
                else:
                    color = OCEAN_OUTER_POLITICAL
                edge_col = _mix_rgb(color, grid_dark, 0.30)
            elif mode_key == "terrain":
                if is_lake:
                    color = LAKE_BLUE
                elif is_river:
                    color = RIVER_BLUE
                elif is_land:
                    color = elevation_color(_tile_elev(tile))
                else:
                    color = BATHYMETRY[self._depths.get(coord, 2)]
                edge_col = _mix_rgb(color, grid_dark, 0.26)
            elif mode_key == "rain":
                if is_lake:
                    color = LAKE_BLUE
                elif is_river:
                    color = RIVER_BLUE
                elif is_land:
                    color = rain_color(_tile_precip(tile))
                else:
                    color = (20, 60, 77)
                edge_col = _mix_rgb(color, grid_dark, 0.26)
            elif mode_key == "resources":
                if not is_land or is_lake or is_river:
                    color = LAKE_BLUE if is_lake else (RIVER_BLUE if is_river else (11, 40, 51))
                else:
                    color = (19, 38, 44)
                edge_col = grid_muted
            else:  # routes / logistics
                if is_lake:
                    color = LAKE_BLUE
                elif is_river:
                    color = RIVER_BLUE
                elif is_land:
                    color = (35, 58, 56)
                else:
                    color = (11, 40, 51)
                edge_col = grid_muted

            pts = [((px + ox) * ATLAS_RES, (py + oy) * ATLAS_RES) for px, py in hex_polygon(x, y, 1.01)]
            pygame.draw.polygon(atlas, color, pts)
            pygame.draw.polygon(atlas, edge_col, pts, 1)

            # Resource stripes in resources mode
            if mode_key == "resources" and is_land and not is_lake and not is_river:
                res_kind = dominant_resource(tile)
                if res_kind and res_kind in RESOURCE_COLORS:
                    rcol = RESOURCE_COLORS[res_kind]
                    cx_px = (x + ox) * ATLAS_RES
                    cy_px = (y + oy) * ATLAS_RES
                    rad_px = ATLAS_RES * 0.52
                    for offset in (-rad_px * 0.55, 0.0, rad_px * 0.55):
                        if res_kind in ("grain", "pasture"):
                            pygame.draw.line(atlas, rcol, (cx_px - rad_px, cy_px + offset), (cx_px + rad_px, cy_px + offset), 2)
                        elif res_kind == "timber":
                            pygame.draw.line(atlas, rcol, (cx_px + offset, cy_px - rad_px), (cx_px + offset, cy_px + rad_px), 2)
                        elif res_kind == "metal":
                            pygame.draw.line(atlas, rcol, (cx_px - rad_px * 0.7, cy_px + offset + rad_px * 0.5), (cx_px + rad_px * 0.7, cy_px + offset - rad_px * 0.5), 2)
                        else:
                            pygame.draw.line(atlas, rcol, (cx_px - rad_px * 0.7, cy_px + offset - rad_px * 0.5), (cx_px + rad_px * 0.7, cy_px + offset + rad_px * 0.5), 2)

            # Coastal shoreline rim and river/lake bank rim
            if is_land:
                dirs = DIR_ODD if coord[1] & 1 else DIR_EVEN
                for side, (dx, dy) in enumerate(dirs):
                    nb = (coord[0] + dx, coord[1] + dy)
                    v1, v2 = hex_edge_vertices(side)
                    p1 = ((x + v1[0] + ox) * ATLAS_RES, (y + v1[1] + oy) * ATLAS_RES)
                    p2 = ((x + v2[0] + ox) * ATLAS_RES, (y + v2[1] + oy) * ATLAS_RES)
                    if self._depths.get(nb) == 0 and mode_key in ("satellite", "terrain"):
                        pygame.draw.line(atlas, SHORE_RIM, p1, p2, 1)
                    elif is_river and nb not in self._river_tiles:
                        pygame.draw.line(atlas, (132, 198, 214), p1, p2, 1)
                    elif is_lake and nb not in self._lake_tiles:
                        pygame.draw.line(atlas, (132, 198, 214), p1, p2, 1)

        self._atlases[mode_key] = atlas
        return atlas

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

    def legend_items(self, map_mode: str, session: DesktopSession) -> list[tuple[str, tuple[int, int, int]]]:
        if map_mode == "political":
            if session.state is None:
                return []
            return [(c.name, session.country_color(cid)) for cid, c in session.state.countries.items()]
        if map_mode == "terrain":
            return [
                ("低地", (184, 205, 168)),
                ("丘陵", (190, 185, 132)),
                ("高地", (153, 116, 97)),
                ("山脊", (232, 232, 220)),
                ("河流", RIVER_BLUE),
                ("湖泊", LAKE_BLUE),
            ]
        if map_mode == "rain":
            return [
                ("少雨", (206, 190, 147)),
                ("中等", (110, 158, 145)),
                ("多雨", (31, 93, 127)),
                ("湖泊", LAKE_BLUE),
            ]
        if map_mode == "resources":
            return [
                ("粮食", RESOURCE_COLORS["grain"]),
                ("金属", RESOURCE_COLORS["metal"]),
                ("木材", RESOURCE_COLORS["timber"]),
                ("石料", RESOURCE_COLORS["stone"]),
                ("牧草", RESOURCE_COLORS["pasture"]),
            ]
        if map_mode == "routes":
            return [
                ("道路", (206, 172, 114)),
                ("河流", RIVER_BLUE),
                ("贸易联系", (212, 168, 86)),
            ]
        if map_mode == "logistics":
            return [
                ("可运输", (133, 201, 164)),
                ("运输中断", (225, 138, 124)),
                ("缺粮预警", (238, 173, 99)),
                ("贸易联系", (212, 168, 86)),
            ]
        return [
            ("森林", (72, 119, 84)),
            ("草原", (124, 158, 105)),
            ("干旱", (164, 145, 105)),
            ("高山", (176, 180, 168)),
            ("河流", RIVER_BLUE),
            ("海洋", BATHYMETRY[1]),
        ]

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
        outer = OCEAN_OUTER_BY_MODE.get(map_mode, OCEAN_OUTER_SATELLITE)
        surface.fill(outer, viewport)
        state = session.state
        if state is None:
            return
        atlas = self.ensure_atlas(state, map_mode)
        if not self.camera_initialized:
            self.fit_map(viewport, session)

        prev_clip = surface.get_clip()
        surface.set_clip(viewport)
        try:
            scale = self.fit_scale * self.zoom
            self._blit_terrain_crop(surface, atlas, viewport, scale)
            if scale >= 14.0:
                self._draw_high_zoom_grid(surface, viewport, state, scale, map_mode)
            if map_mode in ("satellite", "political", "routes", "logistics"):
                self._draw_territories(
                    surface,
                    viewport,
                    session,
                    scale,
                    fill_alpha=(96 if map_mode == "political" else (34 if map_mode == "satellite" else 16)),
                )
            if map_mode != "resources":
                self._draw_roads(surface, viewport, state, scale, strong=(map_mode in ("routes", "satellite")))
            if map_mode in ("routes", "logistics"):
                self._draw_trade_links(surface, viewport, state, scale)
            if map_mode == "logistics":
                self._draw_logistics_network(surface, viewport, session, scale)
            if living_enabled and map_mode != "resources":
                self._draw_living_map(surface, viewport, session, scale, living_phase)
            self._draw_armies(surface, viewport, session, scale)
            self._draw_cities_and_countries(surface, viewport, session, scale)
            if session.selected_tile is not None:
                wx, wy = hex_center(session.selected_tile)
                pts = [self.world_to_screen(px, py, viewport) for px, py in hex_polygon(wx, wy, 1.02)]
                pygame.draw.polygon(surface, (255, 242, 188), pts, max(2, int(round(0.14 * scale))))
            self._draw_legend(surface, viewport, map_mode, session)
            if hover_tile is not None and hover_tile in state.world.tiles:
                self._draw_hover_card(surface, viewport, session, hover_tile)
        finally:
            surface.set_clip(prev_clip)

    def _draw_high_zoom_grid(
        self, surface: pygame.Surface, viewport: pygame.Rect, state: Any, scale: float, map_mode: str
    ) -> None:
        """Draw crisp 1px hex boundaries directly on screen when zoomed in."""
        wx0 = (-self.base_off_x - self.pan_x) / scale
        wy0 = (-self.base_off_y - self.pan_y) / scale
        wx1 = (viewport.width - self.base_off_x - self.pan_x) / scale
        wy1 = (viewport.height - self.base_off_y - self.pan_y) / scale
        first_row = max(0, int(math.floor((wy0 - 1.2) / 1.5)))
        last_row = min(self._grid_h - 1, int(math.ceil((wy1 + 1.2) / 1.5)))
        grid_surf = pygame.Surface(viewport.size, pygame.SRCALPHA)
        line_col = (120, 160, 160, 42) if map_mode in ("resources", "routes", "logistics") else (5, 24, 31, 56)
        for row in range(first_row, last_row + 1):
            first_col = max(0, int(math.floor((wx0 - 1.5) / SQRT3 - 0.5 * (row & 1))))
            last_col = min(self._grid_w - 1, int(math.ceil((wx1 + 1.5) / SQRT3 - 0.5 * (row & 1))))
            for col in range(first_col, last_col + 1):
                if (col, row) not in state.world.tiles:
                    continue
                wx, wy = hex_center((col, row))
                sx, sy = self.world_to_screen(wx, wy, viewport)
                pts = [(sx - viewport.left + dx * scale, sy - viewport.top + dy * scale) for dx, dy in HEX_UNIT_VERTICES]
                pygame.draw.polygon(grid_surf, line_col, pts, 1)
        surface.blit(grid_surf, viewport.topleft)

    def _blit_terrain_crop(
        self, surface: pygame.Surface, atlas: pygame.Surface, viewport: pygame.Rect, scale: float
    ) -> None:
        atlas_w, atlas_h = atlas.get_size()
        ratio = scale / ATLAS_RES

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

        sub = atlas.subsurface(src_rect)
        try:
            scaled = pygame.transform.smoothscale(sub, (dst_w, dst_h))
        except Exception:
            scaled = pygame.transform.scale(sub, (dst_w, dst_h))
        surface.blit(scaled, (dst_x, dst_y))

    def _draw_territories(
        self,
        surface: pygame.Surface,
        viewport: pygame.Rect,
        session: DesktopSession,
        scale: float,
        fill_alpha: int = 34,
    ) -> None:
        state = session.state
        owners: dict[tuple[int, int], str] = {
            coord: cid for cid, c in state.countries.items() for coord in c.tiles
        }
        fill_surf = pygame.Surface(viewport.size, pygame.SRCALPHA)
        for cid, country in state.countries.items():
            rgb = session.country_color(cid)
            fill_col = (*rgb, fill_alpha)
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
                        v1, v2 = hex_edge_vertices(side)
                        p1 = (sx + v1[0] * scale, sy + v1[1] * scale)
                        p2 = (sx + v2[0] * scale, sy + v2[1] * scale)
                        pygame.draw.line(surface, rgb, p1, p2, max(2, int(round(0.13 * scale))))
        surface.blit(fill_surf, viewport.topleft)

    def _draw_roads(
        self, surface: pygame.Surface, viewport: pygame.Rect, state: Any, scale: float, strong: bool = False
    ) -> None:
        all_roads: set[tuple[int, int]] = set()
        road_levels: dict[tuple[int, int], int] = {}
        for country in state.countries.values():
            for coord in country.roads:
                all_roads.add(coord)
            for coord, lvl in country.road_levels.items():
                road_levels[coord] = max(road_levels.get(coord, 1), int(lvl))
        drawn: set[tuple[tuple[int, int], tuple[int, int]]] = set()
        boost = 1.2 if strong else 1.0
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
                pygame.draw.line(surface, (16, 26, 30), p1, p2, max(3, int(round(0.22 * scale * boost))))
                pygame.draw.line(surface, col, p1, p2, max(1, int(round(0.11 * scale * boost))))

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
                self._draw_dashed_line(surface, (212, 168, 86), p1, p2, max(2, int(round(0.13 * scale))))

    def _draw_logistics_network(
        self, surface: pygame.Surface, viewport: pygame.Rect, session: DesktopSession, scale: float
    ) -> None:
        state = session.state
        cid = session.selected_country
        if not cid or cid not in state.countries:
            return
        country = state.countries[cid]
        warn_font = self.fonts.get(13, bold=True)
        for city in country.cities:
            for route in city.logistics_routes:
                path = route.get("path") or []
                if len(path) < 2:
                    continue
                connected = route.get("status", "connected") == "connected"
                color = (133, 201, 164) if connected else (225, 138, 124)
                pts = [self.world_to_screen(*hex_center(p), viewport) for p in path]
                if connected:
                    pygame.draw.lines(surface, color, False, pts, max(2, int(round(0.14 * scale))))
                else:
                    for i in range(len(pts) - 1):
                        self._draw_dashed_line(surface, color, pts[i], pts[i + 1], max(2, int(round(0.12 * scale))))
            if city.food_unmet > 0:
                wx, wy = hex_center(city.center)
                sx, sy = self.world_to_screen(wx + 0.55, wy - 0.55, viewport)
                if viewport.collidepoint(sx, sy):
                    mark = warn_font.render("!", True, (238, 173, 99))
                    surface.blit(mark, (int(sx), int(sy)))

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

    def _draw_legend(
        self, surface: pygame.Surface, viewport: pygame.Rect, map_mode: str, session: DesktopSession
    ) -> None:
        items = self.legend_items(map_mode, session)
        if not items:
            return
        font = self.fonts.get(11)
        rendered = [(font.render(label, True, (206, 222, 226)), col) for label, col in items]
        total_w = 16 + sum(s.get_width() + 20 for s, _ in rendered)
        box = pygame.Rect(viewport.left + 12, viewport.bottom - 34, min(viewport.width - 24, total_w), 24)
        bg = pygame.Surface(box.size, pygame.SRCALPHA)
        bg.fill((10, 26, 35, 215))
        surface.blit(bg, box.topleft)
        pygame.draw.rect(surface, (48, 76, 86), box, 1, border_radius=5)
        cx_pos = box.left + 10
        for txt_s, col in rendered:
            if cx_pos + 14 + txt_s.get_width() > box.right - 6:
                break
            pygame.draw.circle(surface, col, (cx_pos + 4, box.centery), 4)
            surface.blit(txt_s, (cx_pos + 12, box.top + (box.height - txt_s.get_height()) // 2))
            cx_pos += txt_s.get_width() + 20

    def _draw_hover_card(
        self, surface: pygame.Surface, viewport: pygame.Rect, session: DesktopSession, coord: tuple[int, int]
    ) -> None:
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
        box = pygame.Rect(viewport.left + 12, viewport.bottom - 86, w, 46)
        pygame.draw.rect(surface, (10, 26, 35), box, border_radius=6)
        pygame.draw.rect(surface, (58, 86, 97), box, 1, border_radius=6)
        surface.blit(s1, (box.left + 10, box.top + 6))
        surface.blit(s2, (box.left + 10, box.top + 25))
