# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for VoxVerify 0.4.0 — Windows portable folder.

Builds an **onedir** app (a folder, not a single .exe). Onefile is
deliberately NOT used: with torch bundled, a onefile exe would
unpack ~2 GB into a temp folder on every start. Onedir starts fast
and the folder is the portable app: copy it next to the bundled
``var/`` (models + data) and double-click Run-VoxVerify.bat.

What the build contains:
- The whole ``voxverify`` package, uvicorn/FastAPI, torch and
  transformers (CPU torch on CPU-only build PCs, CUDA torch when
  the build PC has an NVIDIA GPU — build-windows.bat picks).
- Runtime data the app reads via ``Path(__file__)``: ``static/``,
  ``assets/dnsmos/`` and ``examples/*.zip``.

What it does NOT contain (they stay in the portable folder):
- ``var/models/hub/`` — the 4.7 GB of models. Bundling them into
  the exe would make the build itself enormous and slow; the
  launcher registers them from ``var/`` at startup instead.
- ``var/voxverify.sqlite3`` + ``var/objects/`` — the database and
  datasets, also in the portable folder.
- FFmpeg — must be on PATH on the PC (the app shells out to it).

Run ``build-windows.bat`` on a Windows PC; it installs the build
dependencies, runs this spec, and assembles the portable folder.
"""
from PyInstaller.utils.hooks import collect_all

# transformers loads Whisper/VITS/Wav2Vec2 classes dynamically, so
# collect the whole package rather than guessing hidden imports.
transformers_datas, transformers_binaries, transformers_hidden = collect_all("transformers")

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("voxverify/static", "voxverify/static"),
        ("voxverify/assets", "voxverify/assets"),
        ("examples", "examples"),
        *transformers_datas,
    ],
    hiddenimports=[
        "uvicorn.lifespan.on",
        "uvicorn.lifespan.off",
        "uvicorn.loops.asyncio",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.http.httptools_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.protocols.websockets.wsproto_impl",
        "uvicorn.protocols.websockets.websockets_impl",
        "onnxruntime",
        "multipart",
        "sentencepiece",
        "uroman",
        *transformers_hidden,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib",
        "tkinter",
        "pandas",
        "sklearn",
        "IPython",
        "notebook",
        "pytest",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VoxVerify",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX on torch DLLs is slow and can break them; skip it.
    console=True,  # the app logs to the console; keep it visible.
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries + transformers_binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="VoxVerify",
)
