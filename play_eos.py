"""Native Pygame-CE desktop launcher for Project EOS."""
from __future__ import annotations

import argparse
import json
import os
import sys


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Project EOS Native Desktop Client")
    parser.add_argument("--seed", type=int, default=None, help="Start immediately with a new world using this seed")
    parser.add_argument("--load", type=str, default=None, help="Load an existing save JSON on startup")
    parser.add_argument("--width", type=int, default=1440, help="Window width (default 1440)")
    parser.add_argument("--height", type=int, default=900, help="Window height (default 900)")
    parser.add_argument("--fullscreen", action="store_true", help="Launch in fullscreen mode")
    parser.add_argument("--headless-smoke", action="store_true", help="Run a headless smoke check and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.headless_smoke:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

    from desktop.app import DesktopApp

    app = DesktopApp(
        width=args.width,
        height=args.height,
        fullscreen=args.fullscreen,
        headless=args.headless_smoke,
    )
    if args.headless_smoke:
        result = app.run_headless_smoke()
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.load:
        app.load_save(args.load)
    elif args.seed is not None:
        app.start_new_world(seed=args.seed)
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
