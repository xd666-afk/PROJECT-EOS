import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")


def test_atlas_precomputes_bathymetry_on_world_load():
    assert "function oceanBathymetry(world)" in DASHBOARD
    assert "const depths=new Map()" in DASHBOARD
    assert "atlas=prepareAtlas(WORLD)" in DASHBOARD
    for color in ("#1d5569", "#133e50", "#0c2a38", "rgba(198, 238, 245, 0.28)"):
        assert color in DASHBOARD


def test_map_reads_road_tiers_and_draws_track_ties():
    assert "function drawRoadNetwork(" in DASHBOARD
    assert "STATE?.countries?.[cell.owner]?.road_levels" in DASHBOARD
    assert "ROAD_TIERS={dirt_road:1,paved_road:2,railroad:3}" in DASHBOARD
    assert "ctx.setLineDash" in DASHBOARD.split("function drawRoadNetwork(", 1)[1].split("function ", 1)[0]


def test_tabular_hud_and_four_era_palettes():
    assert ".topbar,.res,.stat,.split b,.labor-cell b,.rank-score{font-variant-numeric:tabular-nums}" in DASHBOARD
    for era in ("bronze", "classical", "medieval", "early-modern"):
        assert re.search(rf'data-era-theme="era-{era}"\]{{--topbar-glow:.*?--border-glow:', DASHBOARD)


SCRIPTS = re.findall(r"<script\b([^>]*)>([\s\S]*?)</script>", DASHBOARD)


@pytest.mark.parametrize("attributes,script", SCRIPTS, ids=[
    re.search(r'src="([^"]+)"', attributes)[1] if 'src=' in attributes else f"inline-{index}"
    for index, (attributes, _) in enumerate(SCRIPTS)
])
def test_dashboard_scripts_parse(attributes, script):
    source = re.search(r'src="(/[^"]+)"', attributes)
    filename = source[1].lstrip("/") if source else "-"
    result = subprocess.run(
        ["node", "--check", filename],
        input=script.encode("utf-8"),
        cwd=ROOT, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
