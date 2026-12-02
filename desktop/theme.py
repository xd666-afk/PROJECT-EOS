"""Visual palette, localized labels, CJK font loading, and icon caching for Pygame."""
from __future__ import annotations

from pathlib import Path
import pygame

from desktop.paths import resource_path

BG_DEEP = (7, 19, 25)
OCEAN_OUTER_SATELLITE = (12, 42, 56)
OCEAN_OUTER_POLITICAL = (27, 82, 109)
OCEAN_OUTER_ROUTES = (11, 40, 51)
BATHYMETRY = ((29, 85, 105), (19, 62, 80), (12, 42, 56))
RIVER_BLUE = (43, 129, 163)
LAKE_BLUE = (24, 83, 101)
SHORE_RIM = (176, 232, 242)

PANEL_BG = (10, 26, 35, 238)
PANEL_SOLID = (10, 26, 35)
PANEL_ELEVATED = (16, 40, 50)
PANEL_HOVER = (24, 56, 69)
BORDER_SUBTLE = (43, 74, 87)
BORDER_STRONG = (87, 116, 127)

TEXT_PRIMARY = (238, 244, 242)
TEXT_MUTED = (154, 178, 186)
TEXT_FAINT = (106, 134, 143)
TEXT_DARK = (26, 18, 6)
TEXT_DARK_SUB = (61, 43, 13)

GOLD_TOP = (224, 182, 104)
GOLD_BOT = (191, 141, 62)
GOLD_BORDER = (244, 217, 158)
ACCENT = (224, 182, 104)
DANGER = (225, 138, 124)
OK_GREEN = (133, 201, 164)
WARN_AMBER = (238, 173, 99)

BIOME_RGB = {
    "ocean": (27, 82, 109),
    "lake": (24, 83, 101),
    "alpine": (143, 157, 153),
    "tundra": (155, 167, 143),
    "desert": (209, 180, 117),
    "steppe": (180, 177, 120),
    "savanna": (157, 176, 108),
    "grassland": (120, 159, 112),
    "forest": (61, 122, 97),
    "rainforest": (40, 109, 84),
    "wetland": (90, 149, 132),
}

BIOME_NAMES = {
    "ocean": "海洋",
    "lake": "湖泊",
    "alpine": "高山",
    "tundra": "冻原",
    "desert": "沙漠",
    "steppe": "半干旱草原",
    "savanna": "稀树草原",
    "grassland": "草原",
    "forest": "森林",
    "rainforest": "雨林",
    "wetland": "湿地",
}

BUILD_NAMES = {
    "FARM": "农田",
    "MINE": "矿场",
    "ROAD": "道路",
    "GRANARY": "粮仓",
    "IRRIGATION": "灌溉渠",
    "WORKSHOP": "工坊",
    "LIBRARY": "书库",
    "MARKET": "市场",
    "TEMPLE": "神庙",
    "GREAT_GRANARY": "大粮仓",
    "GREAT_FORGE": "大工坊",
    "GREAT_LIBRARY": "大书库",
    "BARRACKS": "兵营",
    "WALL": "城墙",
    "FOUNDRY": "火炮工坊",
    "TRADE_PORT": "远洋商港",
}

BUILD_ICON_PATHS = {
    "FARM": "farm.png",
    "MINE": "mine.png",
    "ROAD": "road.png",
    "GRANARY": "granary.png",
    "IRRIGATION": "irrigation.png",
    "WORKSHOP": "workshop.png",
    "LIBRARY": "library.png",
    "MARKET": "market.png",
    "TEMPLE": "temple.png",
    "GREAT_GRANARY": "great_granary.png",
    "GREAT_FORGE": "great_forge.png",
    "GREAT_LIBRARY": "great_library.png",
    "BARRACKS": "buildings/barracks.png",
    "WALL": "buildings/palisade_walls.png",
    "FOUNDRY": "buildings/foundry.png",
    "TRADE_PORT": "buildings/trade_port.png",
}

BUILD_COLORS = {
    "FARM": (217, 178, 104),
    "MINE": (183, 161, 138),
    "ROAD": (141, 164, 167),
    "GRANARY": (199, 179, 108),
    "IRRIGATION": (103, 167, 163),
    "WORKSHOP": (184, 154, 122),
    "LIBRARY": (130, 155, 195),
    "MARKET": (193, 160, 90),
    "TEMPLE": (173, 143, 190),
    "GREAT_GRANARY": (245, 214, 125),
    "GREAT_FORGE": (224, 178, 121),
    "GREAT_LIBRARY": (157, 184, 232),
    "BARRACKS": (187, 148, 112),
    "WALL": (165, 170, 165),
    "FOUNDRY": (217, 119, 87),
    "TRADE_PORT": (90, 184, 207),
}

POLICY_LABELS = {
    "BALANCED": "均衡施政",
    "AGRICULTURE": "农业优先",
    "INDUSTRY": "工业优先",
    "RESEARCH": "学术优先",
    "TRADE": "贸易优先",
    "AUSTERITY": "紧缩政策",
    "CENTRALIZATION": "中央集权",
    "MERCANTILISM": "重商主义",
}

DEFAULT_COUNTRY_HEX = {
    "A": "#e7b45f",
    "B": "#63b1c9",
    "C": "#d97f75",
    "D": "#b98bcb",
    "E": "#77c496",
    "F": "#d6a36f",
    "ELAR": "#e7b45f",
    "MARIS": "#63b1c9",
    "VAYR": "#d97f75",
    "SAHAR": "#b98bcb",
}


def hex_to_rgb(value: str | None, fallback: tuple[int, int, int] = (214, 170, 93)) -> tuple[int, int, int]:
    """Convert `#rrggbb` or `#rgb` hex color strings into `(r, g, b)` tuples."""
    if not value or not isinstance(value, str):
        return fallback
    raw = value.strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return fallback
    try:
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    except ValueError:
        return fallback


class FontBook:
    """Cached CJK-friendly font loader with graceful headless fallback."""

    CANDIDATES = (
        "microsoftyahei",
        "microsoftyaheiui",
        "simhei",
        "dengxian",
        "pingfangsc",
        "notosanscjksc",
        "wenquanyimicrohei",
        "arialunicodems",
    )

    def __init__(self) -> None:
        self._cache: dict[tuple[int, bool], pygame.font.Font] = {}
        self._font_path = self._resolve_font_path()

    def _resolve_font_path(self) -> str | None:
        win_fonts = [
            Path("C:/Windows/Fonts/msyh.ttc"),
            Path("C:/Windows/Fonts/msyh.ttf"),
            Path("C:/Windows/Fonts/simhei.ttf"),
        ]
        for path in win_fonts:
            if path.exists():
                return str(path)
        for name in self.CANDIDATES:
            matched = pygame.font.match_font(name)
            if matched:
                return matched
        return None

    def get(self, size: int, bold: bool = False) -> pygame.font.Font:
        key = (size, bold)
        font = self._cache.get(key)
        if font is not None:
            return font
        try:
            if self._font_path:
                font = pygame.font.Font(self._font_path, size)
            else:
                font = pygame.font.SysFont(",".join(self.CANDIDATES), size, bold=bold)
        except Exception:
            font = pygame.font.Font(None, size)
        try:
            font.set_bold(bold)
        except Exception:
            pass
        self._cache[key] = font
        return font


class IconCache:
    """Loads and scales PNG icons under `assets/icons` cleanly."""

    def __init__(self) -> None:
        self._raw: dict[str, pygame.Surface | None] = {}
        self._scaled: dict[tuple[str, int], pygame.Surface | None] = {}

    def _load_raw(self, rel_path: str) -> pygame.Surface | None:
        if rel_path in self._raw:
            return self._raw[rel_path]
        path = resource_path("assets", "icons", rel_path)
        surface = None
        if path.exists():
            try:
                loaded = pygame.image.load(str(path))
                surface = loaded.convert_alpha() if pygame.display.get_surface() else loaded
            except Exception:
                surface = None
        self._raw[rel_path] = surface
        return surface

    def get_building(self, building_type: str, size: int) -> pygame.Surface | None:
        rel = BUILD_ICON_PATHS.get(building_type)
        if not rel:
            return None
        return self.get_scaled(rel, size)

    def get_scaled(self, rel_path: str, size: int) -> pygame.Surface | None:
        size = max(8, int(size))
        key = (rel_path, size)
        if key in self._scaled:
            return self._scaled[key]
        raw = self._load_raw(rel_path)
        if raw is None:
            self._scaled[key] = None
            return None
        try:
            scaled = pygame.transform.smoothscale(raw, (size, size))
        except Exception:
            scaled = pygame.transform.scale(raw, (size, size))
        self._scaled[key] = scaled
        return scaled
