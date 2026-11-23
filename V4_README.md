# VoxVerify 0.4.0 — offline bundle

Everything needed to work is inside this folder. Extract it, run the
launcher for your system, open http://127.0.0.1:8080 and log in as
**admin** with the first-run password printed on startup (or `VX_BOOTSTRAP_PASSWORD`) — demo project `speech-lab`.

## What's inside

| Contents | Size | Notes |
|---|---|---|
| 6 speech models, ready to use | 4.7 GB | MMS TTS Arabic + English, Whisper-base, Whisper-small, **Whisper-medium**, Wav2Vec2-base English — under `var/models/hub/` |
| Data | ~13 MB | Demo datasets, the real-recorded Arabic test set (FLEURS + MASC, 18 clips), previous runs and reports, in `var/` and `real_arabic_dataset/` |
| App code + scripts | ~1 MB | Version 0.4.0, GPU auto-detect, offline model registration |

No model, dataset or Hugging Face download happens at any point:
the launchers set `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1`,
and `scripts/register_bundled_models.py` rewrites the stored model
paths to the folder you extracted to, then verifies every model
against its recorded fingerprint before the server starts.

## First run

- **Linux / macOS:** `./start-voxverify.sh`
- **Windows:** double-click `Start-VoxVerify-v4.cmd`

## What you still need on the computer (one time)

- **Python 3.12** and **FFmpeg** on PATH.
- **Python packages, installed once by the launcher** (`pip install`,
  CPU torch on CPU-only machines, CUDA torch when an NVIDIA GPU is
  found). The models themselves are never downloaded — that was the
  5 GB part, and it is already here.

That is the one honest limit of this package: a single-file program
that needs no Python at all would have to be built on a Windows
machine (PyInstaller). If you want that, the next step is a
`voxverify.spec` + one build command on your PC — ask and I'll
prepare it. On a Linux PC with Python 3.12, the launcher path above
is already download-free for models and data.

## Check it worked

After startup, Playground → Models should list all 6 models as
READY. Then try the real Arabic set on your machine:

```
cd real_arabic_dataset
python run_local_eval.py --model openai/whisper-medium
```

On a GPU this takes ~2 minutes for the 18 clips; on CPU, ~15.
Our measured scores on this set: Whisper-base 53.8% WER,
Whisper-small 34.4%, Whisper-medium 24.6% (see `REAL_ARABIC_REPORT.md`).
