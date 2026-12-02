"""Path resolution for source runs and frozen PyInstaller builds."""
from __future__ import annotations

import os
from pathlib import Path
import sys


def is_frozen() -> bool:
    """Return True when running from a PyInstaller frozen bundle."""
    return bool(getattr(sys, "frozen", False))


def base_dir() -> Path:
    """Return the root directory containing read-only bundled assets and config."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    """Resolve a bundled read-only asset or config path."""
    return base_dir().joinpath(*parts)


def user_data_dir() -> Path:
    """Return the writable directory for saves and generated worlds."""
    if is_frozen():
        root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ProjectEos"
    else:
        root = Path(__file__).resolve().parent.parent / "runs"
    (root / "saves").mkdir(parents=True, exist_ok=True)
    (root / "worlds").mkdir(parents=True, exist_ok=True)
    return root
