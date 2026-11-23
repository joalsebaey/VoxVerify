# Real-recorded Arabic evaluation — Whisper-medium (2026-11-22)

Server: http://127.0.0.1:8080, project `speech-lab`. Full JSON:
`eval_real_report.json` (base/small), `eval_medium_report.json` (medium).

## The dataset — real speech, not synthesis

18 clips, 16 kHz mono WAV, with the datasets' own reference
transcripts. Built by `scripts/build_fleurs.py` + `scripts/build_masc.py`;
a ready-to-run copy is in `real_arabic_dataset/` (dataset + README +
`run_local_eval.py`).

| Cohort | Cases | Source | What it is |
|---|---|---|---|
| FL-01…12 | 12 | google/fleurs, config `ar_eg`, test split | One female Egyptian speaker reading MSA sentences (CC-BY-4.0) |
| MA-01…06 | 6 | MohamedRashad/MASC-Arabic, test split | Multi-speaker conversational Arabic, mixed dialects |

Limits: FLEURS `ar_eg` test has a single speaker (one female voice);
the MASC half adds speaker variety but its dialect labels are mixed.
Common Voice Arabic could not be used — it is gated on the Hub now.

## Results — standard WER (18 cases, 195 words)

| Model | WER | CER | Exact match | Time per clip (CPU here) |
|---|---|---|---|---|
| Whisper-base | 53.8% | 16.0% | 0% (0/18) | ~5 s |
| Whisper-small | 34.4% | 9.6% | 5.6% (1/18) | ~15 s |
| **Whisper-medium** | **24.6%** | **9.8%** | **16.7% (3/18)** | ~48 s |

Both cohorts score about the same for medium (~24% FLEURS, ~24% MASC).
Medium gets 3 clips exactly right (FL-02, MA-03, MA-04) and its errors
are mostly single-word substitutions ("اليوم عاشر" → "اليوم 10",
"الدار البيضاء" → "دار البيضاء"). It still struggles with names and
numbers, and with the MASC conversational clip MA-02 (WER 0.67).

Key comparison: on MMS-*synthesised* Arabic the same models scored
45–59% WER. Real recorded speech is noticeably easier for Whisper
than the synthetic MSA voice — the earlier Arabic numbers were
pessimistic because of the synthesis, not only because of Whisper.

## GPU support (new in this round)

- `voxverify/models.py`: `resolve_device()` — a model with
  `device="auto"` (the default for Hub installs) uses CUDA when a GPU
  is present, CPU otherwise; `VX_DEVICE` can force `cpu`/`cuda`/`auto`.
  Whisper loads in fp16 on CUDA (about half the memory, ~2x faster);
  MMS/Wav2Vec2 stay fp32.
- `start-voxverify.sh`: detects an NVIDIA GPU (`nvidia-smi`) and
  installs the CUDA torch build (cu124) instead of the CPU build.
- `voxverify/__main__.py` `check-runtime` now prints the GPU it
  found, or says plainly that there is none.
- `voxverify/hub.py`: Whisper-medium added to the STT presets, and
  Hub-installed models now record `device="auto"`.

**Important:** this VM has no GPU (`nvidia-smi` absent, CPU torch
2.15), so the CUDA path could not be run here — it was verified by
code inspection, the `resolve_device()` unit checks (auto→cpu,
forced cuda→cpu fallback with no GPU) and the full test suite
(40 passed, 1 skipped). On a PC with an NVIDIA GPU, run
`start-voxverify.sh` and the same installed models switch to CUDA
by themselves; Whisper-medium needs ~1.6 GB VRAM in fp16 and
evaluates these 18 clips in roughly 2 minutes instead of ~15.

## Whisper-medium

- `openai/whisper-medium`, Hub ID `hub-fecb0e23cca30551fafc45662084f980`,
  3.06 GB on disk under `var/models/hub/`, installed and probed ready
  through the Hub (download took ~20 min at the proxy's speed; the
  job's progress counter only moves when a file finishes, so a 3 GB
  single file looks stuck at 4 MB until it completes — check the
  staging directory size instead).
- On CPU here it is slow (~48 s per short clip, RTF ~8) — usable for
  evaluation, not for interactive use. On a GPU it is the
  recommended Arabic model of the three.

## Production verdict, updated

English: ready (Wav2Vec2 normalised WER 0%, Whisper near-perfect).
Arabic: **Whisper-medium at 24.6% WER on real recorded speech is a
big step up from base (53.8%)**, but it is still not
production-grade for exact transcription of Egyptian dialect —
expect roughly 1 word in 4 wrong, more on names/numbers and
conversational speech. For a production Arabic product the next
steps are Whisper-large (needs a GPU with 6+ GB VRAM) or a
fine-tuned Arabic STT model, plus a larger, multi-speaker test set
covering the dialects your users actually speak.
