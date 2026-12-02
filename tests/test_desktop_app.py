"""Tests for the PyWebView native desktop shell and embedded local backend."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from desktop.paths import resource_path, user_data_dir
from desktop.shell import EmbeddedServer, run_headless_smoke


def test_desktop_paths_resolve_core_assets():
    assert resource_path("dashboard.html").exists()
    assert resource_path("config", "rules.json").exists()
    assert resource_path("assets", "icons").exists()
    data_dir = user_data_dir()
    assert (data_dir / "saves").exists()
    assert (data_dir / "worlds").exists()


def test_embedded_server_starts_serves_and_stops():
    server = EmbeddedServer(paused=True)
    try:
        url = server.start()
        assert url.startswith("http://127.0.0.1:")
        assert server.port > 0
    finally:
        server.stop()


def test_desktop_headless_smoke_exercises_full_endpoints():
    result = run_headless_smoke()
    assert result["ok"] is True
    assert result["countries"] >= 1
    assert result["day_after"] > result["day_before"]
    assert result["situations_ok"] is True
    assert result["chronicle_ok"] is True
    assert result["step_ok"] is True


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
    assert payload["ok"] is True
    assert payload["day_after"] > payload["day_before"]
    assert payload["countries"] >= 1
