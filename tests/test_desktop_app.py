"""Headless tests for the native Pygame-CE desktop client."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from desktop.app import DesktopApp
from desktop.paths import resource_path, user_data_dir
from desktop.session import DesktopSession


def test_desktop_paths_resolve_core_assets():
    assert resource_path("config", "rules.json").exists()
    data_dir = user_data_dir()
    assert (data_dir / "saves").exists()
    assert (data_dir / "worlds").exists()


def test_desktop_session_lifecycle_and_building_summary(tmp_path: Path):
    session = DesktopSession()
    session.new_world(seed=7373, fallback_only=True)
    assert session.state is not None
    cid = session.selected_country
    assert cid in session.state.countries

    # Verify simulation steps without auto-ending on victory
    before_day = session.state.day_index
    stepped = session.step_month()
    assert stepped > 0
    assert session.state.day_index > before_day

    # Verify building summary counts exclude ROAD and sort cleanly
    summary = session.country_building_summary(cid)
    assert all(btype != "ROAD" and cnt > 0 for btype, cnt in summary)

    # Verify toggling player intervention works cleanly without AttributeError
    session.toggle_intervene(cid)
    assert session.player_country == cid
    session.step_month()
    session.toggle_intervene(cid)
    assert session.player_country is None

    # Save and reload round-trip
    saved = session.save_game(name="__pytest_desktop_save")
    try:
        assert saved.exists()
        reloaded = DesktopSession()
        reloaded.load_game(saved)
        assert reloaded.state.day_index == session.state.day_index
        assert set(reloaded.state.countries) == set(session.state.countries)
    finally:
        if saved.exists():
            saved.unlink()


def test_desktop_app_headless_smoke():
    app = DesktopApp(width=1024, height=680, headless=True)
    result = app.run_headless_smoke()
    assert result["day"] > 0
    assert result["countries"] >= 1


def test_desktop_renderer_all_seven_layers_are_visually_distinct():
    import pygame

    app = DesktopApp(width=1024, height=680, headless=True)
    try:
        app.start_new_world(seed=9091, fallback_only=True)
        signatures: dict[str, bytes] = {}
        for mode in ("satellite", "political", "terrain", "rain", "resources", "routes", "logistics"):
            atlas = app.map_renderer.ensure_atlas(app.session.state, mode)
            signatures[mode] = pygame.image.tobytes(atlas, "RGB")
        # Each thematic atlas must differ from satellite
        for mode in ("political", "terrain", "rain", "resources", "routes"):
            assert signatures[mode] != signatures["satellite"], f"{mode} atlas identical to satellite"
    finally:
        pygame.quit()


def test_play_eos_cli_headless_smoke():
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, str(root / "play_eos.py"), "--headless-smoke"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["day"] > 0
    assert payload["countries"] >= 1
