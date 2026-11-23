# Real-recorded Arabic test set — FLEURS + MASC

18 clips of **real recorded Arabic speech** (not synthesis), 16 kHz mono
WAV, with reference transcripts. Use it to score any Whisper model in
VoxVerify and see its real Arabic accuracy.

| Cohort | Cases | Source | What it is |
|---|---|---|---|
| FL-01…12 | 12 | google/fleurs, config `ar_eg`, test split | One female Egyptian speaker reading MSA sentences (FLEURS is CC-BY-4.0) |
| MA-01…06 | 6 | MohamedRashad/MASC-Arabic, test split | Multi-speaker conversational Arabic, mixed dialects |

FLEURS `ar_eg` has only one speaker in the test split — that is a
limitation of the source, not of this set; the MASC half adds speaker
variety. All transcripts are the datasets' own references.

## Scores measured on 2026-11-22 (CPU, this VM)

| Model | Overall WER | FLEURS | MASC |
|---|---|---|---|
| Whisper-small | 34.4% | ~33% | ~46% |
| Whisper-base | 53.8% | ~55% | ~62% |
| Whisper-medium | 24.6% | ~24% | ~24% |

For comparison, the same models scored 45–59% WER on MMS-synthesised
Arabic — real speech is noticeably easier for Whisper than the
synthetic MSA voice.

## Run it locally (your PC, GPU)

1. Extract the VoxVerify app and start it — `start-voxverify.sh`
   detects your NVIDIA GPU and installs the CUDA torch build, so
   models run on the GPU automatically (`VX_DEVICE=auto`).
2. In the Playground, install `openai/whisper-medium` from the Hub
   (about 3 GB download, one-time).
3. From this folder, with the server running:
   `python run_local_eval.py --model openai/whisper-medium`
   (needs the demo admin password; change `--password` if yours differs).
   It uploads this dataset, runs the evaluation and prints per-case
   WER. On a GPU the 18 clips take ~2 minutes; on CPU, 10–15 minutes.

You can also upload `dataset/manifest.jsonl` + the WAVs through the
VoxVerify UI (Datasets → Upload) and run a plan from there.
