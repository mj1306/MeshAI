# -*- mode: python ; coding: utf-8 -*-
"""Freeze the Mesh backend into a sidecar the Tauri app spawns.

onedir, not onefile: the payload is ~300 MB and onefile re-extracts all of it
to a temp directory on every launch.

Build from the repo root:
    uv run --group build pyinstaller packaging/mesh.spec --noconfirm
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

REPO_ROOT = Path(SPECPATH).parent

datas = []
binaries = []
hiddenimports = []

# --- Mesh's own MCP servers ------------------------------------------------
# mcp_manager/client.py resolves these with importlib.import_module() off the
# script path in config/mcp_servers.yaml, so PyInstaller's static analysis
# never sees them. Without this the app starts and every server fails.
hiddenimports += collect_submodules("mcp_servers")

# Read at startup to decide which servers to run; a hard failure if missing.
# resource_dir() resolves to _MEIPASS when frozen, so keep the same layout.
datas += [(str(REPO_ROOT / "config" / "mcp_servers.yaml"), "config")]

# --- Packages that load data relative to their own __file__ ----------------
# None of these have community hooks, and each fails at runtime rather than
# at build time, so they are easy to miss.

# espeak-ng voice data + the dylib. get_data_path() raises outright if the
# data is absent; see build/hooks/rthook_espeak.py for the path-length trap.
datas += collect_data_files("espeakng_loader")
binaries += collect_dynamic_libs("espeakng_loader")

# kokoro_onnx/config.json, opened relative to its own __file__.
datas += collect_data_files("kokoro_onnx")

# openwakeword ships its 9 ONNX models inside the wheel.
datas += collect_data_files("openwakeword")

# phonemizer, plus language_tags - which reads its own data/json/index.json at
# import time. Missing it breaks the whole kokoro import chain, not just tags.
datas += collect_data_files("phonemizer")
datas += collect_data_files("language_tags")

# ctranslate2's C++ extension (faster-whisper's backend) pulls oneDNN/OpenMP.
binaries += collect_dynamic_libs("ctranslate2")
hiddenimports += ["ctranslate2"]

# onnxruntime, av, sounddevice, soundfile and sklearn are covered by
# pyinstaller-hooks-contrib and need nothing here.

a = Analysis(
    [str(REPO_ROOT / "src" / "mesh" / "__main__.py")],
    pathex=[str(REPO_ROOT / "src"), str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[str(REPO_ROOT / "packaging" / "hooks" / "rthook_espeak.py")],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="mesh-backend",
    debug=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="mesh-backend",
)
