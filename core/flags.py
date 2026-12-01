"""Cosmetic flag definitions and deterministic heraldic combinations."""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import random
import re
from typing import Any

MAX_FLAG_LAYERS = 6
MIN_CONTRAST = 2.6
COLOR = re.compile(r"#[0-9a-fA-F]{6}")

FLAG_PALETTE = [
    {"id": key, "label": label, "color": color, "group": group}
    for group, entries in (
        ("light", (
            ("ivory", "象牙白", "#f2ede1"), ("gold", "纹章金", "#e4b956"),
            ("sky", "天青", "#6bc0d9"), ("silver", "银灰", "#c6ced4"),
            ("lime", "嫩绿", "#8bc47a"), ("peach", "蜜桃", "#e6a97a"),
        )),
        ("dark", (
            ("crimson", "绯红", "#a83834"), ("royal_blue", "王室蓝", "#234b78"),
            ("forest", "森林绿", "#25593f"), ("imperial_purple", "帝王紫", "#5b336b"),
            ("obsidian", "黑曜", "#182026"), ("rust", "铁锈", "#994d2c"),
            ("teal", "湖蓝", "#1b5e68"), ("burgundy", "勃艮第红", "#6b2030"),
            ("slate", "板岩灰", "#3b4b59"), ("bronze", "古铜", "#785630"),
        )),
    )
    for key, label, color in entries
]

FLAG_PATTERNS = [
    {"id": key, "label": label, "group": group}
    for group, entries in (
        ("division", (
            ("half_vertical", "垂直对分"), ("half_horizontal", "水平对分"),
            ("half_diagonal", "对角分割"), ("stripe_center_v", "中央竖带"),
            ("stripe_center_h", "中央横带"), ("stripe_small_v", "窄竖条"),
            ("bend_dexter", "右斜带"), ("bend_sinister", "左斜带"),
        )),
        ("geometric", (
            ("cross", "十字"), ("saltire", "斜十字"),
            ("chevron_bottom", "下方尖角"), ("chevron_top", "上方尖角"),
            ("canton_tl", "左上角旗"), ("lozenge", "菱形"),
        )),
        ("border", (
            ("border", "平边框"), ("border_indented", "锯齿边框"),
            ("sawtooth_top", "上沿锯齿"), ("sawtooth_bottom", "下沿锯齿"),
        )),
        ("charge", (
            ("charge_circle", "圆章"), ("charge_sun", "太阳"),
            ("charge_star", "星辰"), ("charge_crescent", "新月"),
            ("charge_eagle", "展翼鹰"), ("charge_crown", "王冠"),
            ("charge_anchor", "海锚"), ("charge_crossed_swords", "交叉双剑"),
        )),
    )
    for key, label in entries
]
PATTERN_IDS = frozenset(item["id"] for item in FLAG_PATTERNS)
CHARGES = {
    "maritime": ("charge_anchor", "charge_star"),
    "river_valley": ("charge_sun", "charge_circle"),
    "highland": ("charge_eagle", "charge_crown"),
    "semiarid": ("charge_crescent", "charge_star"),
}
# Keep the central field clear when adding a charge on top of two decorative layers.
CENTER_CLEAR = {"stripe_small_v", "canton_tl", "border", "border_indented", "sawtooth_top", "sawtooth_bottom"}


def validate_flag(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("旗帜必须是包含底色和图层的对象。")
    base = raw.get("base_color")
    if not isinstance(base, str) or not COLOR.fullmatch(base):
        raise ValueError("旗帜底色必须是 #RRGGBB 格式。")
    layers = raw.get("layers")
    if not isinstance(layers, list) or len(layers) > MAX_FLAG_LAYERS:
        raise ValueError(f"旗帜必须提供图层列表，最多 {MAX_FLAG_LAYERS} 层。")
    result = []
    for index, layer in enumerate(layers, 1):
        if not isinstance(layer, dict):
            raise ValueError(f"第 {index} 层必须是图案和颜色组成的对象。")
        pattern, color = layer.get("pattern"), layer.get("color")
        if not isinstance(pattern, str) or pattern not in PATTERN_IDS:
            raise ValueError(f"第 {index} 层的旗帜图案不存在。")
        if not isinstance(color, str) or not COLOR.fullmatch(color):
            raise ValueError(f"第 {index} 层的颜色必须是 #RRGGBB 格式。")
        result.append({"pattern": pattern, "color": color.lower()})
    return {"base_color": base.lower(), "layers": result}


@lru_cache(maxsize=512)
def relative_luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [
        value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
        for value in channels
    ]
    return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))


def contrast_ratio(c1: str, c2: str) -> float:
    a, b = sorted((relative_luminance(c1), relative_luminance(c2)))
    return (b + .05) / (a + .05)


def generate_flag(seed: int, country_id: str, primary_color: str | None = None,
                  archetype: str | None = None) -> dict[str, Any]:
    digest = hashlib.sha256(f"{seed}:{country_id}".encode()).digest()
    rng = random.Random(int.from_bytes(digest, "big"))
    palette = [entry["color"] for entry in FLAG_PALETTE]
    base = primary_color.lower() if isinstance(primary_color, str) and COLOR.fullmatch(primary_color) else rng.choice(palette)

    def contrasting(*colors):
        return [
            candidate for candidate in palette
            if all(contrast_ratio(candidate, color) >= MIN_CONTRAST for color in colors)
        ]

    divisions = [item["id"] for item in FLAG_PATTERNS if item["group"] in ("division", "geometric")]
    accents = [item["id"] for item in FLAG_PATTERNS if item["group"] in ("border", "geometric")]
    first = rng.choice(contrasting(base))
    want_charge = rng.random() < .8
    pattern = rng.choice(divisions)
    layers = [{"pattern": pattern, "color": first}]
    accent = rng.random() < .5 or not want_charge
    charge_colors = contrasting(first, base)
    if want_charge and not charge_colors:
        accent = True
    if accent:
        # The accent leaves the field clear. It still contrasts with the division below it.
        if want_charge:
            pattern = rng.choice([value for value in divisions if value in CENTER_CLEAR])
            layers[0]["pattern"] = pattern
        accents = [value for value in accents if value != pattern and (not want_charge or value in CENTER_CLEAR)]
        accent_color = rng.choice(contrasting(first)) if not want_charge else base
        layers.append({"pattern": rng.choice(accents), "color": accent_color})
        charge_colors = contrasting(base)
    if want_charge:
        choices = CHARGES.get(archetype, tuple(item["id"] for item in FLAG_PATTERNS if item["group"] == "charge"))
        layers.append({"pattern": rng.choice(choices), "color": rng.choice(charge_colors)})
    return {"base_color": base, "layers": layers}


def catalog_payload() -> dict[str, Any]:
    return {"palette": deepcopy(FLAG_PALETTE), "patterns": deepcopy(FLAG_PATTERNS), "max_layers": MAX_FLAG_LAYERS}
