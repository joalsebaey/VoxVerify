# VoxVerify 0.4.0 — offline bundle (2026-11-22)

Version bumped 0.3.3 → 0.4.0 (`voxverify/__init__.py`, `api.py`,
README title). The v4 zip ships **everything inside**: all 6 models
(4.7 GB, `var/models/hub/`), the database and all datasets
(`var/voxverify.sqlite3`, `var/objects/`, `real_arabic_dataset/`).

New in v4:
- `scripts/register_bundled_models.py` — rewrites the stored absolute
  model paths to the folder the app lives in now and verifies every
  snapshot fingerprint before startup. Fully offline, plain Python.
  Tested by extracting a copy to a different path and starting it
  with `HF_HUB_OFFLINE=1`: all 6 models listed READY, datasets
  present, Playground STT on a real FLEURS clip worked (WER 0.25).
- Launchers set `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1`, so
  the app can never silently download a model afterwards.
- `Start-VoxVerify-v4.cmd` — Windows launcher with the same
  CPU/CUDA torch selection as the Linux script.
- `V4_README.md` — what is inside, sizes, first-run steps, and the
  honest limit: Python 3.12 + FFmpeg + one `pip install` of the
  packages is still needed on first run (the models are the 5 GB
  part, and they are already here).

## Windows portable build (2026-11-22, see BUILD_WINDOWS.md)

- `voxverify.spec` (PyInstaller onedir), `launcher.py` (frozen shim:
  strips `-m voxverify` so the exe can spawn its worker, runs the
  bundled-model registration from `voxverify/offline_bundle.py`),
  `build-windows.bat` (one-command build on a Windows PC, assembles
  `VoxVerify-Portable/`), `Run-VoxVerify.bat` (double-click launcher).
  Validated here as far as Linux allows: files compile, registration
  is a no-op unfrozen, argv stripping is correct, data paths exist.
  The actual exe build must run on Windows (PyInstaller builds for
  its own OS) and was not run here.

## Real recorded Arabic + Whisper-medium + GPU (2026-11-22, see REAL_ARABIC_REPORT.md)

Run and verified on Python 3.12.3, FFmpeg 8.1.2, CPU-only torch 2.15.0,
FastAPI 0.165.0. The server was started with demo data at
http://127.0.0.1:8080 (admin / listener accounts as in README).

## What was verified before changing anything

- `python -m voxverify check-runtime` — "Speech runtime ready."
- Full test suite: `python -m unittest discover -s tests`
  — 37 tests, OK, 1 skipped (Arabic eSpeak voice test, because
  `espeak-ng` was not installed in that environment).
- Live server, demo seed: 4 datasets
  (Arabic scoring checks, Arabic transcription pilot,
  Speech synthesis smoke test, Arabic synthesis prompts),
  5 runs, all COMPLETE.
  - Arabic transcription pilot: 8 cases, Egyptian 4 / MSA 3 / Unknown 1.
  - Models listed: stored-stt, candidate-stt, stored-tts, Flite English CPU.
  - eSpeak NG Arabic voice was **not** listed, so the Arabic synthesis
    prompts dataset had no live model in that run. Installing
    `espeak-ng` (with Arabic voice data) restores it; an `apt` install
    attempt in the test VM stalled, so that step is documented, not
    claimed as done.

## Capabilities found

- STT evaluation: raw / strict / standard / lenient WER + CER, mixed-script
  (Wi-Fi / واي فاي) track, protected spans (amounts, negation, leading
  zeros), silence / no-speech false-transcription, dialect / condition /
  speaker cohorts, bootstrap intervals (95%, 1000 replicates, seed 17),
  paired baseline-vs-candidate comparison.
- TTS evaluation: Flite English + eSpeak NG Arabic synthesis, DNSMOS
  P.808 (bundled), optional UTMOS / speaker similarity /
  SpeechBERTScore, two ASR verifiers, blind A/B listening with
  two-stage ratings (intelligibility, then pronunciation / naturalness /
  dialect fidelity), weighted kappa and metric correlations.
- Workbench: versioned datasets (CSV / JSONL / ZIP, up to 10,000 cases),
  frozen plans, worker execution, lead decisions with policy gates,
  report export (Excel / CSV / JSON + checksums), Hugging Face model
  download (Whisper / Wav2Vec2 / VITS-MMS, CPU), REST STT/TTS adapters
  with streaming, retries and SSRF guards, OIDC, SQL Server / S3 profiles.

## Enhancements in this build

1. `start-voxverify.sh` (new) — Linux/macOS counterpart of
   `Start-VoxVerify.cmd`. Creates `.venv`, installs CPU-only torch
   first (so pip does not pull the CUDA wheel), installs
   `requirements-services.txt`, runs `check-runtime`, warns if
   `espeak-ng` is missing, and starts the API + worker with demo data.
   Verified end-to-end on port 8081: `/health` returned
   `{"status":"ready"}` and the app HTML served.
2. `scripts/load_test.py` (new) — stdlib-only load / concurrency probe
   for a running API. Phases: ramp-up in increments, spike, recovery.
   Reports latency, TTFB, throughput and error rate per phase, plus a
   JSON report. Exit 0 if the overall error rate is at or below
   `--fail-above` (default 5%), 1 if above, 2 if nothing succeeded.
   Defaults match the 60 s ramp / increments of 10 / spike 10 plan.
3. `tests/test_load_test.py` (new) — unit tests for the probe's
   percentile, phase-plan and summary functions.
4. `README.md` — documents the Linux shortcut and the load test.

## Verification after the changes

- `python -m unittest discover -s tests` — 41 tests, OK, 1 skipped
  (the same eSpeak Arabic voice test).
- Load probe against the live server (short run: ramp 6 s, step 2,
  max 6, spike 4, recovery 2 s):
  2,579 requests, 0.0% errors, overall p95 latency 0.039 s,
  ~246–276 req/s, and latency recovered to p50 0.007 s in the
  recovery phase. This was the read path only
  (`/health`, datasets, runs) — model inference was not load-tested.

## Known limits / next work (not done here)

- Arabic eSpeak voice needs `espeak-ng` installed on the host.
- No gRPC adapter yet (DEPLOYMENT.md lists gRPC adapters, GPU
  scheduling, phoneme diagnostics and pairwise listening studies as
  separate work); the load probe covers the HTTP API only.
- Docker build, SQL Server / S3, institutional SSO and real neural
  checkpoints still need acceptance on deployment infrastructure,
  as noted in DEPLOYMENT.md.

## Real-model install (2026-11-22, see MODEL_REPORT.md)

All five Hub models installed and probed: MMS TTS Arabic + English,
Whisper-base + Whisper-small, Wav2Vec2-base English. Fixes:
`hub.py` cleans bracketed-IPv6 `NO_PROXY` entries (httpx could not
parse them) and sets `HF_HUB_DISABLE_XET=1` (proxy drops the Xet
token refresh); `start-voxverify.sh` exports both plus
`VX_WORKERS=1` (parallel worker threads made TTS runs fail with
`NotImplementedError`; single worker completes them). Evaluation:
English STT near-perfect (Wav2Vec2 normalised WER 0%), Arabic
Whisper WER 45–59% on MMS-synthesised dialect prompts — MSA demos
only, not production-grade for Egyptian dialect yet.

## Real recorded Arabic + Whisper-medium + GPU (2026-11-22, see REAL_ARABIC_REPORT.md)

- Whisper-medium installed (3.06 GB, `hub-fecb0e23…`) and run on a
  new real-recorded test set: 12 FLEURS `ar_eg` clips + 6 MASC
  multi-speaker clips (18 cases, in `real_arabic_dataset/` with a
  `run_local_eval.py` script for the user's own PC).
- Real-speech WER: base 53.8%, small 34.4%, **medium 24.6%** — real
  speech is much easier for Whisper than MMS synthesis was.
- GPU support: `models.resolve_device()` (`device="auto"` → CUDA
  when present, CPU otherwise, Whisper fp16 on CUDA),
  `start-voxverify.sh` installs CUDA torch when `nvidia-smi` finds
  a GPU, `check-runtime` reports the GPU. Not run on a GPU here —
  this VM has none — so the CUDA path is verified by code/tests
  only; on a GPU PC the same models switch to CUDA by themselves.
