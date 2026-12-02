"""Native local desktop launcher for Project EOS (PyWebView + embedded simulation backend)."""
from __future__ import annotations

import argparse
import json
import sys


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Project EOS Native Desktop Client")
    parser.add_argument("--load", type=str, default=None, help="Load an existing save JSON on startup")
    parser.add_argument("--width", type=int, default=1520, help="Window width (default 1520)")
    parser.add_argument("--height", type=int, default=920, help="Window height (default 920)")
    parser.add_argument("--fullscreen", action="store_true", help="Launch in fullscreen mode")
    parser.add_argument("--debug", action="store_true", help="Enable WebView DevTools inspector")
    parser.add_argument("--headless-smoke", action="store_true", help="Run a headless backend/UI smoke check and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from desktop.shell import launch_desktop, run_headless_smoke

    if args.headless_smoke:
        result = run_headless_smoke(load_path=args.load)
        print(json.dumps(result, ensure_ascii=False))
        return 0

    return launch_desktop(
        width=args.width,
        height=args.height,
        fullscreen=args.fullscreen,
        load_path=args.load,
        debug=args.debug,
    )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
