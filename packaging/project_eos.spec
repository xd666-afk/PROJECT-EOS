# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building Project Eos native PyWebView desktop client (--onedir)."""
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [
    (os.path.join(ROOT, "dashboard.html"), "."),
    (os.path.join(ROOT, "config", "rules.json"), "config"),
    (os.path.join(ROOT, "assets"), "assets"),
]
default_world = os.path.join(ROOT, "output", "world_2000BCE.json")
if os.path.exists(default_world):
    datas.append((default_world, "output"))
examples_dir = os.path.join(ROOT, "examples")
if os.path.exists(examples_dir):
    datas.append((examples_dir, "examples"))

binaries = []
hiddenimports = (
    collect_submodules("core")
    + collect_submodules("agents")
    + collect_submodules("desktop")
    + ["live_server", "mapgen", "mapgen_v2", "mapgen_v3", "mapgen_custom", "map_sizes", "worldgen"]
)

for pkg in ("webview", "clr_loader", "pythonnet"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass

a = Analysis(
    [os.path.join(ROOT, "play_eos.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pygame"],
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
