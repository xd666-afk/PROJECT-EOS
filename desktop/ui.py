"""Immediate-mode Pygame UI widgets and views for Project EOS desktop."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pygame

from desktop.session import DesktopSession
from desktop.theme import (
    ACCENT,
    BG_DEEP,
    BIOME_NAMES,
    BORDER_STRONG,
    BORDER_SUBTLE,
    BUILD_NAMES,
    DANGER,
    GOLD_BORDER,
    GOLD_BOT,
    GOLD_TOP,
    OK_GREEN,
    PANEL_ELEVATED,
    PANEL_HOVER,
    PANEL_SOLID,
    POLICY_LABELS,
    TEXT_DARK,
    TEXT_DARK_SUB,
    TEXT_FAINT,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARN_AMBER,
    FontBook,
)


@dataclass
class HitButton:
    action: str
    rect: pygame.Rect
    payload: Any = None


def draw_button(
    surface: pygame.Surface,
    fonts: FontBook,
    rect: pygame.Rect,
    label: str,
    *,
    sublabel: str = "",
    primary: bool = False,
    active: bool = False,
    disabled: bool = False,
    hovered: bool = False,
    font_size: int = 13,
) -> None:
    if primary and not disabled:
        bg = GOLD_TOP if hovered else GOLD_BOT
        border = GOLD_BORDER
        fg = TEXT_DARK
        sub_fg = TEXT_DARK_SUB
    elif active and not disabled:
        bg = ACCENT
        border = GOLD_BORDER
        fg = TEXT_DARK
        sub_fg = TEXT_DARK_SUB
    else:
        bg = PANEL_HOVER if (hovered and not disabled) else PANEL_ELEVATED
        border = ACCENT if (hovered and not disabled) else (BORDER_STRONG if not disabled else BORDER_SUBTLE)
        fg = TEXT_PRIMARY if not disabled else TEXT_FAINT
        sub_fg = TEXT_MUTED if not disabled else TEXT_FAINT

    pygame.draw.rect(surface, bg, rect, border_radius=7)
    pygame.draw.rect(surface, border, rect, 1, border_radius=7)

    font = fonts.get(font_size, bold=(primary or active))
    txt = font.render(label, True, fg)
    if sublabel:
        surface.blit(txt, (rect.left + 14, rect.top + (rect.height - txt.get_height()) // 2))
        s_txt = fonts.get(max(10, font_size - 2)).render(sublabel, True, sub_fg)
        surface.blit(s_txt, (rect.right - s_txt.get_width() - 14, rect.top + (rect.height - s_txt.get_height()) // 2))
    else:
        surface.blit(txt, (rect.left + (rect.width - txt.get_width()) // 2, rect.top + (rect.height - txt.get_height()) // 2))


def draw_text_fit(
    surface: pygame.Surface,
    font: pygame.font.Font,
    text: str,
    color: tuple[int, int, int],
    pos: tuple[int, int],
    max_width: int,
) -> int:
    rendered = font.render(text, True, color)
    if rendered.get_width() > max_width and max_width > 20:
        trimmed = text
        while len(trimmed) > 1 and font.size(trimmed + "…")[0] > max_width:
            trimmed = trimmed[:-1]
        rendered = font.render(trimmed + "…", True, color)
    surface.blit(rendered, pos)
    return rendered.get_height()


class MainMenuView:
    """Landing menu screen matching Project EOS dark slate & gold aesthetic."""

    def render(
        self,
        surface: pygame.Surface,
        fonts: FontBook,
        session: DesktopSession,
        mouse_pos: tuple[int, int],
    ) -> list[HitButton]:
        w, h = surface.get_size()
        surface.fill(BG_DEEP)
        # Subtle grid accent lines
        for gx in range(0, w, 64):
            pygame.draw.line(surface, (14, 34, 44), (gx, 0), (gx, h), 1)
        for gy in range(0, h, 64):
            pygame.draw.line(surface, (14, 34, 44), (0, gy), (w, gy), 1)

        hits: list[HitButton] = []
        left = max(60, int(w * 0.08))
        top = max(70, int(h * 0.18))

        kicker = fonts.get(12, bold=True).render("LOCAL DESKTOP EDITION · 文明沙盘", True, ACCENT)
        surface.blit(kicker, (left, top))
        title = fonts.get(48, bold=True).render("PROJECT EOS", True, TEXT_PRIMARY)
        surface.blit(title, (left, top + 24))
        lead = fonts.get(14).render("本地独立客户端 · 观察或介入早期文明的扩张、外交、贸易与帝国分裂演变", True, TEXT_MUTED)
        surface.blit(lead, (left, top + 84))

        saves = session.list_saves()
        latest = saves[0] if saves else None

        btn_w = min(360, w - left * 2)
        btn_y = top + 138
        buttons = [
            ("new_world", "新世界", "随机种子生成大陆", True, False),
            (
                "continue",
                "继续游戏",
                f"{latest['date_label']} · {latest['name']}" if latest else "暂无存档",
                False,
                latest is None,
            ),
            ("open_load", "载入存档", f"共 {len(saves)} 份本地存档", False, len(saves) == 0),
            ("quit", "退出桌面版", "Esc", False, False),
        ]
        for action, label, sub, is_pri, disabled in buttons:
            rect = pygame.Rect(left, btn_y, btn_w, 48)
            draw_button(
                surface,
                fonts,
                rect,
                label,
                sublabel=sub,
                primary=is_pri,
                disabled=disabled,
                hovered=rect.collidepoint(mouse_pos),
                font_size=14,
            )
            if not disabled:
                hits.append(HitButton(action, rect, payload=latest["path"] if action == "continue" and latest else None))
            btn_y += 58

        foot = fonts.get(12).render("Project Eos v0.5 · Pygame-CE Native Desktop", True, TEXT_FAINT)
        surface.blit(foot, (left, h - 34))
        return hits


class LoadSaveView:
    """Save browser screen."""

    def render(
        self,
        surface: pygame.Surface,
        fonts: FontBook,
        session: DesktopSession,
        mouse_pos: tuple[int, int],
    ) -> list[HitButton]:
        w, h = surface.get_size()
        surface.fill(BG_DEEP)
        hits: list[HitButton] = []

        pad_x = max(56, int(w * 0.08))
        title = fonts.get(28, bold=True).render("载入本地存档", True, TEXT_PRIMARY)
        surface.blit(title, (pad_x, 38))
        back_rect = pygame.Rect(w - pad_x - 130, 38, 130, 38)
        draw_button(surface, fonts, back_rect, "返回主菜单", hovered=back_rect.collidepoint(mouse_pos))
        hits.append(HitButton("back_menu", back_rect))
        pygame.draw.line(surface, BORDER_SUBTLE, (pad_x, 92), (w - pad_x, 92), 1)

        saves = session.list_saves()
        y = 112
        if not saves:
            empty = fonts.get(15).render("暂无本地存档，请先返回主菜单开启新世界。", True, TEXT_MUTED)
            surface.blit(empty, (pad_x, y))
            return hits

        card_w = w - pad_x * 2
        for save in saves[:10]:
            card = pygame.Rect(pad_x, y, card_w, 60)
            hovered = card.collidepoint(mouse_pos)
            pygame.draw.rect(surface, PANEL_HOVER if hovered else PANEL_SOLID, card, border_radius=8)
            pygame.draw.rect(surface, ACCENT if hovered else BORDER_SUBTLE, card, 1, border_radius=8)
            name_s = fonts.get(14, bold=True).render(save["name"], True, TEXT_PRIMARY)
            meta_s = fonts.get(12).render(
                f"{save['date_label']} · {save['countries']} 个政权 · 种子 {save['seed']}",
                True,
                TEXT_MUTED,
            )
            surface.blit(name_s, (card.left + 16, card.top + 10))
            surface.blit(meta_s, (card.left + 16, card.top + 34))

            load_btn = pygame.Rect(card.right - 108, card.top + 13, 92, 34)
            draw_button(surface, fonts, load_btn, "载入", primary=True, hovered=load_btn.collidepoint(mouse_pos))
            hits.append(HitButton("load_save", card, payload=save["path"]))
            y += 70
            if y + 70 > h - 30:
                break
        return hits


class HudView:
    """In-game top bar, collapsible sidebars, and toast notifications."""

    TOP_H = 54
    LEFT_W = 248
    RIGHT_W = 306

    def __init__(self) -> None:
        self.show_left = True
        self.show_right = True
        self.layer_menu_open = False

    def map_viewport(self, window_size: tuple[int, int]) -> pygame.Rect:
        w, h = window_size
        left = self.LEFT_W if self.show_left else 0
        right = self.RIGHT_W if self.show_right else 0
        return pygame.Rect(left, self.TOP_H, max(200, w - left - right), max(200, h - self.TOP_H))

    def render(
        self,
        surface: pygame.Surface,
        fonts: FontBook,
        session: DesktopSession,
        map_mode: str,
        living_enabled: bool,
        mouse_pos: tuple[int, int],
    ) -> list[HitButton]:
        w, h = surface.get_size()
        hits: list[HitButton] = []
        state = session.state

        # 1. Top bar
        top_rect = pygame.Rect(0, 0, w, self.TOP_H)
        pygame.draw.rect(surface, PANEL_SOLID, top_rect)
        pygame.draw.line(surface, BORDER_SUBTLE, (0, self.TOP_H - 1), (w, self.TOP_H - 1), 1)

        if state is not None and session.selected_country in state.countries:
            cid = session.selected_country
            country = state.countries[cid]
            rgb = session.country_color(cid)
            pygame.draw.rect(surface, rgb, (12, 12, 6, 30), border_radius=2)
            cname = fonts.get(15, bold=True).render(country.name, True, TEXT_PRIMARY)
            surface.blit(cname, (26, 8))
            mode_txt = "介入执政中" if session.player_country == cid else "上帝视角观战"
            sub = fonts.get(11).render(mode_txt, True, ACCENT if session.player_country == cid else TEXT_MUTED)
            surface.blit(sub, (26, 29))

            # Metrics strip
            mx = max(210, cname.get_width() + 56)
            metrics = [
                ("国库", f"{country.treasury:.0f}"),
                ("粮食", f"{country.food:.0f}"),
                ("人口", f"{country.population:,}"),
                ("稳定度", f"{country.stability:.0f}"),
            ]
            for label, val in metrics:
                if mx + 120 > w - 580:
                    break
                l_s = fonts.get(10).render(label, True, TEXT_FAINT)
                v_s = fonts.get(13, bold=True).render(val, True, TEXT_PRIMARY)
                surface.blit(l_s, (mx, 9))
                surface.blit(v_s, (mx, 24))
                mx += max(66, v_s.get_width() + 26)

        # Right-aligned controls on top bar
        rx = w - 12
        layer_labels = {
            "satellite": "卫星",
            "political": "政治",
            "terrain": "地形",
            "rain": "降水",
            "resources": "资源",
            "routes": "路线",
            "logistics": "物流",
        }
        ctrl_specs = [
            ("pause_menu", "菜单", False, False, 56),
            ("save_game", "保存", False, False, 56),
            ("toggle_living", f"小人:{'开' if living_enabled else '关'}", False, living_enabled, 74),
            ("toggle_layer_menu", f"图层:{layer_labels.get(map_mode, map_mode)} {'▴' if self.layer_menu_open else '▾'}", False, self.layer_menu_open, 100),
            ("step_month", "+1月", False, False, 52),
        ]
        layer_btn_rect: pygame.Rect | None = None
        for action, label, pri, act, bw in ctrl_specs:
            rx -= bw
            rect = pygame.Rect(rx, 11, bw, 32)
            draw_button(surface, fonts, rect, label, primary=pri, active=act, hovered=rect.collidepoint(mouse_pos), font_size=12)
            hits.append(HitButton(action, rect))
            if action == "toggle_layer_menu":
                layer_btn_rect = rect
            rx -= 6

        for sp in (8, 4, 2, 1):
            rx -= 34
            rect = pygame.Rect(rx, 11, 34, 32)
            draw_button(surface, fonts, rect, f"{sp}x", active=(session.speed == sp), hovered=rect.collidepoint(mouse_pos), font_size=12)
            hits.append(HitButton("set_speed", rect, payload=sp))
            rx -= 4

        rx -= 58
        p_rect = pygame.Rect(rx, 11, 58, 32)
        draw_button(
            surface,
            fonts,
            p_rect,
            "继续" if session.paused else "暂停",
            primary=session.paused,
            hovered=p_rect.collidepoint(mouse_pos),
            font_size=12,
        )
        hits.append(HitButton("toggle_pause", p_rect))
        rx -= 12

        date_s = fonts.get(12, bold=True).render(session.date_label(), True, TEXT_PRIMARY)
        if rx - date_s.get_width() > 360:
            surface.blit(date_s, (rx - date_s.get_width(), 19))

        # 2. Left sidebar (countries)
        if self.show_left and state is not None:
            left_rect = pygame.Rect(0, self.TOP_H, self.LEFT_W, h - self.TOP_H)
            pygame.draw.rect(surface, PANEL_SOLID, left_rect)
            pygame.draw.line(surface, BORDER_SUBTLE, (left_rect.right - 1, left_rect.top), (left_rect.right - 1, left_rect.bottom), 1)
            head = fonts.get(13, bold=True).render(f"国家与政权 ({len(state.countries)})", True, TEXT_PRIMARY)
            surface.blit(head, (12, self.TOP_H + 10))

            collapse_l = pygame.Rect(left_rect.right - 52, self.TOP_H + 8, 42, 22)
            draw_button(surface, fonts, collapse_l, "收起", hovered=collapse_l.collidepoint(mouse_pos), font_size=11)
            hits.append(HitButton("toggle_left", collapse_l))

            cy = self.TOP_H + 40
            ordered = sorted(state.countries.items(), key=lambda kv: -len(kv[1].tiles))
            for cid, country in ordered:
                if cy + 54 > h - 10:
                    break
                card = pygame.Rect(10, cy, self.LEFT_W - 20, 48)
                is_sel = cid == session.selected_country
                hovered = card.collidepoint(mouse_pos)
                pygame.draw.rect(surface, PANEL_HOVER if (is_sel or hovered) else PANEL_ELEVATED, card, border_radius=6)
                pygame.draw.rect(surface, ACCENT if is_sel else BORDER_SUBTLE, card, 1, border_radius=6)
                pygame.draw.rect(surface, session.country_color(cid), (card.left + 2, card.top + 6, 4, card.height - 12), border_radius=2)

                max_u = max((float(getattr(city, "unrest", 0.0)) for city in country.cities), default=0.0)
                war_tag = " · 战" if country.at_war_with else ""
                rebel_tag = " · 独立" if country.parent_country_id else ""
                draw_text_fit(surface, fonts.get(13, bold=True), f"{country.name}{war_tag}{rebel_tag}", TEXT_PRIMARY, (card.left + 12, card.top + 6), card.width - 20)
                info = f"{len(country.tiles)}格 · 人口{country.population:,} · 稳{country.stability:.0f}"
                if max_u >= 50:
                    info += f" · 动荡{max_u:.0f}%"
                draw_text_fit(surface, fonts.get(11), info, WARN_AMBER if max_u >= 65 else TEXT_MUTED, (card.left + 12, card.top + 26), card.width - 20)
                hits.append(HitButton("select_country", card, payload=cid))
                cy += 54
        else:
            reopen_l = pygame.Rect(8, self.TOP_H + 10, 52, 26)
            draw_button(surface, fonts, reopen_l, "国家", hovered=reopen_l.collidepoint(mouse_pos), font_size=11)
            hits.append(HitButton("toggle_left", reopen_l))

        # 3. Right sidebar (tile + country + chronicle events)
        if self.show_right and state is not None:
            right_rect = pygame.Rect(w - self.RIGHT_W, self.TOP_H, self.RIGHT_W, h - self.TOP_H)
            pygame.draw.rect(surface, PANEL_SOLID, right_rect)
            pygame.draw.line(surface, BORDER_SUBTLE, (right_rect.left, right_rect.top), (right_rect.left, right_rect.bottom), 1)

            collapse_r = pygame.Rect(right_rect.right - 52, self.TOP_H + 8, 42, 22)
            draw_button(surface, fonts, collapse_r, "收起", hovered=collapse_r.collidepoint(mouse_pos), font_size=11)
            hits.append(HitButton("toggle_right", collapse_r))

            ry = self.TOP_H + 12
            rx_pad = right_rect.left + 12
            rw = self.RIGHT_W - 24

            # Tile inspector
            surface.blit(fonts.get(13, bold=True).render("当前地块", True, ACCENT), (rx_pad, ry))
            ry += 22
            if session.selected_tile and session.selected_tile in state.world.tiles:
                coord = session.selected_tile
                tile = state.world.tiles[coord]
                biome = "河流" if (tile.get("land") and tile.get("river")) else BIOME_NAMES.get(tile.get("biome", ""), tile.get("biome", ""))
                owner = next((cid for cid, c in state.countries.items() if coord in c.tiles), None)
                btype = state.countries[owner].buildings.get(coord) if owner else None
                draw_text_fit(surface, fonts.get(12, bold=True), f"{biome} ({coord[0]}, {coord[1]})", TEXT_PRIMARY, (rx_pad, ry), rw)
                ry += 18
                draw_text_fit(surface, fonts.get(11), f"归属：{session.country_name(owner) if owner else '无主地'}  建筑：{BUILD_NAMES.get(btype, btype) if btype else '无'}", TEXT_MUTED, (rx_pad, ry), rw)
                ry += 24
            else:
                surface.blit(fonts.get(11).render("点击地图地块查看详情", True, TEXT_FAINT), (rx_pad, ry))
                ry += 24

            pygame.draw.line(surface, BORDER_SUBTLE, (rx_pad, ry), (right_rect.right - 12, ry), 1)
            ry += 10

            # Country overview
            cid = session.selected_country
            if cid in state.countries:
                c = state.countries[cid]
                surface.blit(fonts.get(13, bold=True).render(f"{c.name} · 概览", True, TEXT_PRIMARY), (rx_pad, ry))
                ry += 22
                pol = POLICY_LABELS.get(c.policy, c.policy)
                draw_text_fit(surface, fonts.get(11), f"政策：{pol} · 城市 {len(c.cities)} · 军队 {sum(1 for a in c.armies if a.strength > 0)}", TEXT_MUTED, (rx_pad, ry), rw)
                ry += 18
                summary = session.country_building_summary(cid)
                b_txt = " ".join(f"{BUILD_NAMES.get(k, k)}×{v}" for k, v in summary[:5]) or "暂无非道路建筑"
                draw_text_fit(surface, fonts.get(11), f"建筑：{b_txt}", TEXT_MUTED, (rx_pad, ry), rw)
                ry += 22

                inv_btn = pygame.Rect(rx_pad, ry, rw, 30)
                is_player = session.player_country == cid
                draw_button(
                    surface,
                    fonts,
                    inv_btn,
                    "退出介入（切回观战）" if is_player else f"介入治理 {c.name}",
                    primary=not is_player,
                    active=is_player,
                    hovered=inv_btn.collidepoint(mouse_pos),
                    font_size=12,
                )
                hits.append(HitButton("toggle_intervene", inv_btn, payload=cid))
                ry += 40

            pygame.draw.line(surface, BORDER_SUBTLE, (rx_pad, ry), (right_rect.right - 12, ry), 1)
            ry += 10
            surface.blit(fonts.get(13, bold=True).render("世界动态与编年", True, ACCENT), (rx_pad, ry))
            ry += 22
            for line in session.recent_events(limit=12):
                if ry + 18 > h - 12:
                    break
                draw_text_fit(surface, fonts.get(11), line, TEXT_MUTED, (rx_pad, ry), rw)
                ry += 19
        else:
            reopen_r = pygame.Rect(w - 60, self.TOP_H + 10, 52, 26)
            draw_button(surface, fonts, reopen_r, "详情", hovered=reopen_r.collidepoint(mouse_pos), font_size=11)
            hits.append(HitButton("toggle_right", reopen_r))

        # 4. Collapsible dropdown drawer for map layers (anchored under top-bar 图层 button)
        if state is not None and self.layer_menu_open and layer_btn_rect is not None:
            drawer_items = [
                ("set_layer", "卫星图层", "satellite"),
                ("set_layer", "政治版图", "political"),
                ("set_layer", "地形海拔", "terrain"),
                ("set_layer", "年降水量", "rain"),
                ("set_layer", "资源分布", "resources"),
                ("set_layer", "道路与贸易", "routes"),
                ("set_layer", "城市物流", "logistics"),
                ("fit_world", "居中显示全图 (F)", None),
            ]
            menu_w = 152
            row_h = 30
            gap = 4
            menu_h = len(drawer_items) * row_h + (len(drawer_items) - 1) * gap + 18
            menu_x = max(8, min(w - menu_w - 8, layer_btn_rect.right - menu_w))
            menu_y = self.TOP_H + 4
            menu_rect = pygame.Rect(menu_x, menu_y, menu_w, menu_h)
            menu_bg = pygame.Surface(menu_rect.size, pygame.SRCALPHA)
            menu_bg.fill((10, 26, 35, 242))
            surface.blit(menu_bg, menu_rect.topleft)
            pygame.draw.rect(surface, BORDER_STRONG, menu_rect, 1, border_radius=8)
            iy = menu_y + 7
            for idx, (act, lbl, payload) in enumerate(drawer_items):
                if idx == len(drawer_items) - 1:
                    pygame.draw.line(surface, BORDER_SUBTLE, (menu_x + 8, iy), (menu_x + menu_w - 8, iy), 1)
                    iy += 5
                item_rect = pygame.Rect(menu_x + 7, iy, menu_w - 14, row_h)
                draw_button(
                    surface,
                    fonts,
                    item_rect,
                    lbl,
                    active=(payload is not None and map_mode == payload),
                    hovered=item_rect.collidepoint(mouse_pos),
                    font_size=12,
                )
                hits.append(HitButton(act, item_rect, payload=payload))
                iy += row_h + gap

        # 5. Toast banner
        if session.toast_text:
            t_surf = fonts.get(13, bold=True).render(session.toast_text, True, DANGER if session.toast_error else OK_GREEN)
            t_box = pygame.Rect((w - t_surf.get_width() - 28) // 2, h - 46, t_surf.get_width() + 28, 32)
            pygame.draw.rect(surface, PANEL_SOLID, t_box, border_radius=8)
            pygame.draw.rect(surface, DANGER if session.toast_error else ACCENT, t_box, 1, border_radius=8)
            surface.blit(t_surf, (t_box.left + 14, t_box.top + (32 - t_surf.get_height()) // 2))

        return hits


class PauseOverlay:
    """Modal pause menu over the active game world."""

    def render(
        self,
        surface: pygame.Surface,
        fonts: FontBook,
        session: DesktopSession,
        mouse_pos: tuple[int, int],
    ) -> list[HitButton]:
        w, h = surface.get_size()
        dim = pygame.Surface((w, h), pygame.SRCALPHA)
        dim.fill((3, 10, 15, 195))
        surface.blit(dim, (0, 0))

        card_w = min(380, w - 40)
        card_h = 372
        card = pygame.Rect((w - card_w) // 2, (h - card_h) // 2, card_w, card_h)
        pygame.draw.rect(surface, PANEL_SOLID, card, border_radius=10)
        pygame.draw.rect(surface, BORDER_STRONG, card, 1, border_radius=10)

        surface.blit(fonts.get(11, bold=True).render("PROJECT EOS · 系统菜单", True, ACCENT), (card.left + 24, card.top + 18))
        surface.blit(fonts.get(28, bold=True).render("游戏暂停", True, TEXT_PRIMARY), (card.left + 24, card.top + 36))
        surface.blit(fonts.get(12).render(session.date_label(), True, TEXT_MUTED), (card.left + 24, card.top + 74))

        hits: list[HitButton] = []
        by = card.top + 104
        items = [
            ("resume_pause", "继续游戏", "Esc", True),
            ("save_game", "保存游戏", "当前存档", False),
            ("open_load", "载入存档", "切换时间线", False),
            ("back_menu", "返回主菜单", "回到首页", False),
            ("quit", "退出游戏", "关闭窗口", False),
        ]
        for action, label, sub, is_pri in items:
            rect = pygame.Rect(card.left + 24, by, card_w - 48, 42)
            draw_button(
                surface,
                fonts,
                rect,
                label,
                sublabel=sub,
                primary=is_pri,
                hovered=rect.collidepoint(mouse_pos),
                font_size=13,
            )
            hits.append(HitButton(action, rect))
            by += 49
        return hits
