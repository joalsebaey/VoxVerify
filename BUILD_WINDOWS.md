# Build VoxVerify 0.4.0 as a portable Windows app (no Python needed to run it)

## What you get

After the build, a folder `VoxVerify-Portable/` that you can copy to
any Windows PC and run by double-clicking `Run-VoxVerify.bat` — no
Python, no pip, no downloads at run time. It contains:

- `VoxVerify/` — the app as an `.exe` folder (Python, torch,
  transformers and all libraries frozen inside)
- `var/` — all 6 models (4.7 GB) + the database and datasets
- `Run-VoxVerify.bat` — the launcher (sets the offline flags and
  starts the server on http://127.0.0.1:8080)

Login is still **admin** with your first-run password, demo project
`speech-lab`. FFmpeg must be on PATH on the PC that runs it
(the app shells out to it for audio).

## How to build (once, on a Windows PC)

1. Extract the full v4 zip (`VoxVerify_v0_4_0_offline.zip`) so that
   `var\models\hub` with the 6 models is present.
2. Install **Python 3.12** (python.org, tick "Add python.exe to
   PATH") and **FFmpeg** (add it to PATH). Check with:
   `py -3.12 --version` and `ffmpeg -version`.
3. Double-click **`build-windows.bat`** (or run it from a terminal).
   It creates a build venv, installs torch (CUDA torch if the build
   PC has an NVIDIA GPU, CPU torch otherwise), installs the app's
   requirements + PyInstaller, builds the exe, and copies the models
   into `VoxVerify-Portable/`.
4. Open `VoxVerify-Portable/` and double-click
   **`Run-VoxVerify.bat`**.

Expect 10–20 minutes and ~15 GB free disk during the build (torch
is big, and the models are copied). The finished portable folder is
about 6–7 GB (exe folder ~1–2 GB + models 4.7 GB).

## How it works (for the curious)

- `voxverify.spec` is the PyInstaller spec. It builds **onedir**
  (a folder), not onefile: with torch bundled, a single .exe would
  unpack ~2 GB into a temp folder on every start. The models stay
  outside the exe in `var/`, where the app already expects them.
- `launcher.py` is the exe's entry point. It strips a leading
  `-m voxverify` from argv (the app spawns its worker that way,
  and a frozen exe doesn't understand `-m`), then runs the bundled
  model registration from `voxverify/offline_bundle.py`, which
  rewrites the stored model paths to the portable folder and
  verifies every snapshot fingerprint — the same job as
  `scripts/register_bundled_models.py`, but runnable without Python.
- `voxverify/static/`, `voxverify/assets/dnsmos/` and `examples/`
  are bundled as data files because the app reads them via
  `Path(__file__)`.

## If the build fails

- **"torch … not found" / DLL errors at runtime:** rebuild on the
  same kind of PC you will run it on; a CUDA build needs NVIDIA
  drivers on the target PC, a CPU build runs anywhere.
- **PyInstaller warnings about missing modules:** the spec already
  collects `transformers` wholesale and lists the uvicorn/onnxruntime
  hidden imports. If a new warning names a module the app imports
  lazily, add it to `hiddenimports` in `voxverify.spec` and rebuild.
- **Windows Defender SmartScreen on first run:** it is an unsigned
  exe you built yourself — click "More info" → "Run anyway".
- **First start is slow:** torch + Whisper-medium load takes a
  minute or two on first use; that is model loading, not a hang.
- **Port 8080 busy:** close the other VoxVerify (or anything on
  8080) first, or edit `Run-VoxVerify.bat` to add `--port 8081`.

## What this does not do

- It does not put the 4.7 GB of models *inside* the .exe — that
  would make the build enormous and every start slow. The models
  live in `var/` next to the exe, which is also how the zip already
  ships them.
- It does not remove the FFmpeg requirement.
- It cannot be built on Linux/macOS for Windows: PyInstaller builds
  for the OS it runs on, so the build step needs a Windows PC.
