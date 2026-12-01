import json
from pathlib import Path
import re
import subprocess

import pytest

from core.flags import FLAG_PATTERNS, MIN_CONTRAST, catalog_payload, contrast_ratio, generate_flag, validate_flag
from core.replay import replay_saved_actions
from core.state import GameState
from live_server import LiveSession
from mapgen import DEFAULT_COUNTRIES, generate_fair_world


ROOT = Path(__file__).resolve().parents[1]
FLAG = {
    "base_color": "#234b78",
    "layers": [
        {"pattern": "stripe_center_h", "color": "#e4b956"},
        {"pattern": "charge_star", "color": "#f2ede1"},
    ],
}


@pytest.mark.parametrize("layers", range(7))
def test_validate_custom_hex_and_supported_layer_counts(layers):
    raw = {"base_color": "#ABC001", "layers": [FLAG["layers"][0]] * layers}
    clean = validate_flag(raw)
    assert clean["base_color"] == "#abc001"
    assert len(clean["layers"]) == layers
    if layers:
        clean["layers"][0]["color"] = "#000000"
        assert raw["layers"][0]["color"] == "#e4b956"


@pytest.mark.parametrize("flag", [
    None,
    {"base_color": "#abc", "layers": []},
    {"base_color": "#abcd00\n", "layers": []},
    {"base_color": "#234b78", "layers": [{}] * 7},
    {"base_color": "#234b78", "layers": None},
    {"base_color": "#234b78", "layers": [{"pattern": "unlisted", "color": "#eeeeee"}]},
    {"base_color": "#234b78", "layers": [{"pattern": [], "color": "#eeeeee"}]},
    {"base_color": "#234b78", "layers": [{"pattern": "charge_star", "color": "red"}]},
])
def test_validate_rejects_malformed_flags(flag):
    with pytest.raises(ValueError, match="旗帜|颜色"):
        validate_flag(flag)


def test_flag_generator_is_stable_with_contrasting_layers_and_charges():
    catalog = catalog_payload()
    assert len(catalog["palette"]) == 16
    assert len(catalog["patterns"]) == 26
    assert catalog["max_layers"] == 6
    results = []
    for seed in range(48):
        for color in ("#123456", "#767676", "#fedcba", None):
            flag = generate_flag(seed, "TEST", color, "maritime")
            assert generate_flag(seed, "TEST", color, "maritime") == flag == validate_flag(flag)
            assert len(flag["layers"]) in (2, 3)
            if color:
                assert flag["base_color"] == color
            colors = [flag["base_color"], *(layer["color"] for layer in flag["layers"])]
            assert all(contrast_ratio(a, b) >= MIN_CONTRAST for a, b in zip(colors, colors[1:]))
            top = flag["layers"][-1]
            if top["pattern"].startswith("charge_"):
                assert top["pattern"] in ("charge_anchor", "charge_star")
                assert contrast_ratio(colors[0], colors[-1]) >= MIN_CONTRAST
            results.append(json.dumps(flag))
    assert len(set(results)) > 48
    assert generate_flag(1, "A") != generate_flag(1, "B")


def test_live_flag_update_preserves_fingerprint_and_saves_active_slot(tmp_path, monkeypatch):
    monkeypatch.setattr("live_server.SAVE_DIR", tmp_path)
    session = LiveSession(paused=True)
    try:
        state = session.simulation.state
        country_id = next(iter(state.countries))
        fingerprint = state.fingerprint()
        slot = session.save_current("旗帜验收")
        assert session.set_country_flag(country_id, FLAG) == {"ok": True, "country_id": country_id, "flag": FLAG}
        assert state.fingerprint() == fingerprint
        save = tmp_path / f"{slot['id']}.json"
        assert GameState.load(save).countries[country_id].flag == FLAG
        assert GameState.load(save).summary()["countries"][country_id]["flag"] == FLAG
        random_flag = session.set_country_flag(country_id, None, randomize=True)["flag"]
        assert validate_flag(random_flag) == random_flag
        assert state.fingerprint() == fingerprint
        with pytest.raises(ValueError):
            session.set_country_flag(country_id, {"base_color": "bad"})
        assert state.countries[country_id].flag == random_flag
        assert session.set_country_flag(country_id, None)["flag"] is None
        restored = GameState.load(save)
        assert "flag" not in restored.countries[country_id].to_dict()
        assert restored.summary()["countries"][country_id]["flag"] == generate_flag(state.seed, country_id)
    finally:
        session._stop.set()
        session.thread.join(timeout=2)


def test_legacy_replay_fingerprint_ignores_cosmetic_changes(tmp_path):
    save = ROOT / "examples" / "civil_networks" / "save.json"
    state = GameState.load(save)
    assert all(country.flag is None for country in state.countries.values())
    before = state.fingerprint()
    replay_before = replay_saved_actions(save).fingerprint()
    next(iter(state.countries.values())).flag = FLAG
    assert state.fingerprint() == before
    changed = tmp_path / "legacy_with_flag.json"
    payload = json.loads(save.read_text(encoding="utf-8"))
    next(iter(payload["countries"].values()))["flag"] = FLAG
    changed.write_text(json.dumps(payload), encoding="utf-8")
    assert replay_saved_actions(changed).fingerprint() == replay_before


def test_map_generation_preserves_custom_flag_and_seeds_untouched_flags(tmp_path):
    countries = [{**DEFAULT_COUNTRIES[0], "flag": FLAG}, *DEFAULT_COUNTRIES[1:]]
    world, path = generate_fair_world(countries, base_seed=50002, attempts=1, generation_version="v3",
                                      output_dir=tmp_path, map_size="small")
    seed = world["metadata"]["seed"]
    assert world["polities"][0]["flag"] == FLAG
    for polity in world["polities"][1:]:
        assert polity["flag"] == generate_flag(seed, polity["id"], polity["color"], polity["type"])
    state = GameState.new(path)
    assert state.countries[world["polities"][0]["id"]].flag == FLAG


def test_dashboard_flag_editor_and_vector_paths_are_complete():
    html = (ROOT / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="flagEditorModal"' in html
    assert "function renderFlagSVG(" in html
    assert "function flagCanvas(" in html
    assert "/api/country/flag" in html
    shapes = html.split("const FLAG_PATHS={", 1)[1].split("};", 1)[0]
    assert set(re.findall(r"^\s*([a-z_]+):", shapes, re.M)) == {pattern["id"] for pattern in FLAG_PATTERNS}
    for attributes, script in re.findall(r"<script\b([^>]*)>([\s\S]*?)</script>", html):
        source = re.search(r'src="(/[^"]+)"', attributes)
        result = subprocess.run(["node", "--check", source[1].lstrip("/") if source else "-"],
                                cwd=ROOT, input=script.encode(), capture_output=True)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
