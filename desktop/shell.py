"""PyWebView native desktop window shell backed by an embedded local Project EOS server."""
from __future__ import annotations

import ctypes
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib import request

import live_server


def enable_windows_hidpi() -> None:
    """Enable Windows Per-Monitor HiDPI awareness for crisp WebView2 rendering."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class EmbeddedServer:
    """Runs LiveSession and ThreadingHTTPServer on an ephemeral loopback port."""

    def __init__(
        self,
        *,
        speed: float = 2.0,
        months: int = 12,
        paused: bool = True,
        load_path: str | Path | None = None,
    ) -> None:
        resolved_load = Path(load_path) if load_path else None
        self.session = live_server.LiveSession(
            speed=speed,
            maximum_day=round(months * 365 / 12),
            paused=paused,
            load_path=resolved_load,
        )
        if resolved_load is not None:
            self.session.save_current(name=resolved_load.stem)

        session_ref = self.session

        class DesktopHandler(live_server.Handler):
            session = session_ref

            def log_message(self, format: str, *args: Any) -> None:
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), DesktopHandler)
        self.httpd.daemon_threads = True
        self.port = int(self.httpd.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}/"
        self._thread = threading.Thread(
            target=self.httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            daemon=True,
            name="project-eos-embedded-http",
        )
        self._stopped = False

    def start(self, wait_timeout: float = 10.0) -> str:
        self._thread.start()
        deadline = time.monotonic() + wait_timeout
        health_url = f"{self.url}api/state"
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            try:
                with request.urlopen(health_url, timeout=1.5) as resp:
                    if resp.status == 200:
                        return self.url
            except Exception as exc:
                last_err = exc
                time.sleep(0.05)
        raise RuntimeError(f"Embedded server failed to respond at {health_url}: {last_err}")

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        try:
            self.httpd.server_close()
        except Exception:
            pass
        try:
            self.session.stop()
        except Exception:
            pass


def run_headless_smoke(load_path: str | Path | None = None) -> dict[str, Any]:
    """Start the embedded backend, verify all core dashboard endpoints, step 1 month, and shut down."""
    server = EmbeddedServer(paused=True, load_path=load_path)
    try:
        base_url = server.start()
        with request.urlopen(base_url, timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert resp.status == 200 and "PROJECT EOS" in html

        def get_json(endpoint: str) -> dict[str, Any]:
            with request.urlopen(f"{base_url}{endpoint.lstrip('/')}", timeout=5) as resp:
                assert resp.status == 200
                return json.loads(resp.read().decode("utf-8"))

        def post_json(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
            body = json.dumps(payload).encode("utf-8")
            req = request.Request(
                f"{base_url}{endpoint.lstrip('/')}",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with request.urlopen(req, timeout=10) as resp:
                assert resp.status == 200
                return json.loads(resp.read().decode("utf-8"))

        world = get_json("/api/world")
        state_before = get_json("/api/state")
        situations = get_json("/api/situations")
        chronicle_resp = get_json("/api/chronicle")
        step_resp = post_json("/api/control", {"action": "step_month"})
        state_after = get_json("/api/state")

        return {
            "ok": True,
            "port": server.port,
            "grid": [world["metadata"]["grid_width"], world["metadata"]["grid_height"]],
            "day_before": state_before["day"],
            "day_after": state_after["day"],
            "countries": len(state_after["countries"]),
            "situations_ok": bool(situations.get("ok")),
            "chronicle_ok": bool(chronicle_resp.get("ok")),
            "step_ok": bool(step_resp.get("ok", True)),
        }
    finally:
        server.stop()


def launch_desktop(
    *,
    width: int = 1520,
    height: int = 920,
    fullscreen: bool = False,
    load_path: str | Path | None = None,
    debug: bool = False,
) -> int:
    """Open the native PyWebView desktop game window and clean up on close."""
    enable_windows_hidpi()
    import webview

    server = EmbeddedServer(paused=True, load_path=load_path)
    try:
        url = server.start()
        window = webview.create_window(
            title="Project Eos · 文明沙盘",
            url=url,
            width=width,
            height=height,
            min_size=(1024, 680),
            resizable=True,
            fullscreen=fullscreen,
            background_color="#071319",
        )
        webview.start(debug=debug, private_mode=False)
        _ = window
        return 0
    finally:
        server.stop()
