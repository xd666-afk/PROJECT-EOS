# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building Project Eos native Pygame desktop client (--onedir)."""
import os
from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [
    (os.path.join(ROOT, "config", "rules.json"), "config"),
    (os.path.join(ROOT, "assets", "icons"), os.path.join("assets", "icons")),
]
default_world = os.path.join(ROOT, "output", "world_2000BCE.json")
if os.path.exists(default_world):
    datas.append((default_world, "output"))

hiddenimports = (
    collect_submodules("core")
    + collect_submodules("agents")
    + collect_submodules("desktop")
    + ["mapgen", "mapgen_v2", "mapgen_v3", "mapgen_custom", "map_sizes", "worldgen"]
)

a = Analysis(
    [os.path.join(ROOT, "play_eos.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ProjectEos",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="ProjectEos",
)
