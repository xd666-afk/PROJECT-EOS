"""Automated visual & UI polish verification for Era 1-4 icons, themes, and preview endpoints."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

from PIL import Image

from live_server import LiveSession

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")
RULES = json.loads((ROOT / "config" / "rules.json").read_text(encoding="utf-8"))


def test_era4_icons_are_valid_trimmed_transparent_pngs():
    expected = [
        ROOT / "assets" / "icons" / "buildings" / "foundry.png",
        ROOT / "assets" / "icons" / "buildings" / "trade_port.png",
        ROOT / "assets" / "icons" / "units" / "musketeer.png",
        ROOT / "assets" / "icons" / "units" / "cannon.png",
    ]
    for path in expected:
        assert path.exists(), f"missing Era 4 icon: {path}"
        with Image.open(path) as img:
            assert img.mode == "RGBA"
            assert img.width >= 64 and img.height >= 64
            # Corner pixel should be transparent (circular medallion icon)
            assert img.getpixel((0, 0))[3] == 0
            bbox = img.getbbox()
            assert bbox is not None
            assert bbox == (0, 0, img.width, img.height)


def test_dashboard_covers_all_buildings_policies_and_era_themes():
    names_block = DASHBOARD.split("const BUILD_NAMES={", 1)[1].split("};", 1)[0]
    colors_block = DASHBOARD.split("const BUILD_COLORS={", 1)[1].split("};", 1)[0]
    icons_block = DASHBOARD.split("const BUILD_ICON={", 1)[1].split("};", 1)[0]
    policy_block = DASHBOARD.split("const POLICY_LABELS={", 1)[1].split("};", 1)[0]

    for key in RULES["buildings"]:
        assert f"{key}:" in names_block, f"missing BUILD_NAMES entry: {key}"
        assert f"{key}:" in colors_block, f"missing BUILD_COLORS entry: {key}"
        assert f"{key}:" in icons_block, f"missing BUILD_ICON entry: {key}"
    for key in RULES["policies"]:
        assert f"{key}:" in policy_block, f"missing POLICY_LABELS entry: {key}"

    assert "const UNIT_ICON={MUSKETEER:'units/musketeer',CANNON:'units/cannon'}" in DASHBOARD
    for theme in ("era-bronze", "era-classical", "era-medieval", "era-early-modern"):
        assert f'data-era-theme="{theme}"' in DASHBOARD
    assert "function applyEraTheme(era)" in DASHBOARD
    # Verify interactive frontend panels for construction queue, labor pool, AI intent, and diplomatic memory
    for marker in (
        "PRIORITIZE_PROJECT", "PAUSE_PROJECT", "RESUME_PROJECT", "CANCEL_PROJECT",
        "UPGRADE_ROAD", "/api/building_preview", "labor-box", "intent-card", "mem-tags",
        "empire_capacity",
    ):
        assert marker in DASHBOARD, f"missing frontend UI wiring: {marker}"


def test_dashboard_inline_script_has_valid_js_syntax(tmp_path: Path):
    import re
    node = shutil.which("node")
    if not node:
        return
    blocks = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", DASHBOARD, flags=re.S)
    assert blocks
    for idx, block in enumerate(blocks):
        if not block.strip():
            continue
        js_file = tmp_path / f"dashboard_check_{idx}.js"
        js_file.write_text(block, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, f"script block {idx}: {proc.stderr}"


def test_live_session_building_preview_smoke(monkeypatch, tmp_path: Path):
    import live_server
    monkeypatch.setattr(live_server, "SAVE_DIR", tmp_path)
    session = LiveSession(speed=1.0, maximum_day=1, paused=True)
    try:
        cid = sorted(session.simulation.state.countries)[0]
        session.player_country = cid
        coord = session.simulation.state.countries[cid].cities[0].center
        res = session.building_preview(cid, {"col": coord[0], "row": coord[1]}, "FARM")
        assert "quote" in res
        assert "valid" in res["quote"]
    finally:
        session._stop.set()
        session.thread.join(timeout=2)


def test_unified_api_settings_masks_key_and_switches_dual_mode(monkeypatch, tmp_path: Path):
    import os
    import live_server
    from agents.dual_ai import DualLayerAgent
    from agents.heuristic import HeuristicAgent

    monkeypatch.setattr(live_server, "SAVE_DIR", tmp_path / "saves")
    monkeypatch.delenv("EOS_API_KEY", raising=False)
    session = LiveSession(speed=1.0, maximum_day=1, paused=True)
    try:
        saved = session.save_api_settings({
            "provider": "deepseek",
            "api_key": "sk-test-secret-9999",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "ai_mode": "dual",
            "max_calls": 120,
            "max_cost_usd": 1.5,
            "apply_to_all": True,
        })
        assert saved["ok"] is True
        assert saved["configured"] is True
        assert "sk-test-secret-9999" not in json.dumps(saved)
        assert saved["api_key_masked"].startswith("sk-t") and saved["api_key_masked"].endswith("9999")
        assert all(isinstance(agent, DualLayerAgent) for agent in session.scheduler.agents.values())
        assert session.budget.max_calls == 120

        cleared = session.save_api_settings({"clear_key": True, "ai_mode": "mock", "apply_to_all": True})
        assert cleared["configured"] is False
        assert all(isinstance(agent, HeuristicAgent) for agent in session.scheduler.agents.values())
        assert "EOS_API_KEY" not in os.environ
    finally:
        session._stop.set()
        session.thread.join(timeout=2)
