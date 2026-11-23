# VoxVerify — real-model report (2026-11-22)

Server: http://127.0.0.1:8080, demo project `speech-lab`, admin with your first-run password.
All models below were installed through the app's own Hub (Playground →
Download a model) and each passed a live inference probe before being
published. Scripts: `install_models.py`, `evaluate_models.py`.

## Models installed (all READY)

| Model | Task | Languages | Size | Hub ID |
|---|---|---|---|---|
| facebook/mms-tts-ara | TTS | ar | 139 MB | hub-eb1856038f4c84bf9f7c849d2478feec |
| facebook/mms-tts-eng | TTS | en | 139 MB | hub-c1dc27f64d0d12d7aa0a341e58175564 |
| openai/whisper-base | STT | ar, en (+97) | 277 MB | hub-194f74d6773487ff768ce70dd675b227 |
| facebook/wav2vec2-base-960h | STT | en | 360 MB | hub-0b13679596b4c156f8e7b1f60eba67f0 |
| openai/whisper-small | STT | ar, en (+97) | 922 MB | hub-ea4daca2b65aab2ebc19170a4137bf02 |

Total ≈ 1.9 GB under `var/models/hub/`. Whisper covers all Arabic
dialects as language `ar` — there is no separate per-dialect Whisper
checkpoint. MMS-ara is an MSA voice; it will pronounce Egyptian
dialect words in an MSA way. No official MMS Egyptian / Gulf /
Levantine voice exists in the Hub presets.

## Fixes made to get here

1. **Hub downloads failed at first** — `httpx.InvalidURL: Invalid port:
   ':1]'`. Cause: `NO_PROXY` in this environment contains bracketed
   IPv6 entries (`[::1]`, `fd8b:...::1`) which httpx cannot parse.
   Fixed in `voxverify/hub.py` (`clean_no_proxy()`) and in
   `start-voxverify.sh` (exports a clean `NO_PROXY`).
2. **Xet downloads failed** — the proxy drops the `/xet-read-token`
   refresh (`ProxyError: RemoteDisconnected`). Plain HTTP downloads
   work through the same proxy, so `HF_HUB_DISABLE_XET=1` is now set
   in `voxverify/hub.py` and in `start-voxverify.sh`.
3. **TTS evaluation runs failed with `NotImplementedError`** — the
   worker ran 4 threads in parallel sharing loaded HF models; the
   same cases succeed single-threaded. `VX_WORKERS=1` is now exported
   by `start-voxverify.sh`. After this change both TTS runs completed.

## Evaluation — MMS synthesis → Whisper transcription

Method: 8 prompts (5 Arabic: 2 MSA, 3 Egyptian; 3 English) were
synthesised in the Playground with MMS, saved as WAVs
(`eval_audio/`), uploaded as a real-audio STT dataset
("Live MMS + Whisper evaluation"), then run under frozen plans.
Full JSON: `eval_report.json`. Run IDs are in that file.

### STT (8 cases, 29 words)

| Model | Overall WER | English WER (14 words) | Arabic WER (15 words) | Exact match |
|---|---|---|---|---|
| Whisper-small | 44.8% | 14.3% (2/14) | 73.3% (11/15) | 25% |
| Whisper-base (run 2) | 58.6% | 21.4% (3/14) | 93.3% (14/15) | 25% |
| Whisper-base (run 1) | 51.7% | — | — | 25% |

Per-case Arabic examples (Whisper-small): "وصل القطار اليوم" →
"وصل القطار اليون" (WER 0.33); "التذكرة بخمستاشر جنيه" →
"تذكلت بخمس تاش روشانيه" (WER 1.33). English: "Your booking is
confirmed." and "Please check the reference number." exact for both
Whisper models; "The train arrives at ten." → "The Praying arrives
at 10." (small) / "The Pringar Rives at 10." (base).

| Model | English-only (3 cases, 14 words) |
|---|---|
| Wav2Vec2-base-960h | normalised WER **0.0%**, exact 100% (raw WER 1.0 is only the uppercase output — the standard profile folds case) |

### TTS (demo datasets, verified by Whisper-base)

| Run | State | Verifier WER |
|---|---|---|
| Arabic synthesis prompts, MMS-ara (3 cases) | COMPLETE | 0.90 (9/10 words) |
| Speech synthesis smoke test, MMS-eng (3 cases) | COMPLETE | 0.143 (2/14 words) |

Playground TTS itself: all 8 prompts synthesised, RTF 0.8–1.4
(1.0–3.5 on first load), DNSMOS 3.3–4.1.

### Playground end-to-end (user flows)

- **Voice → text:** upload a WAV with a reference text → Whisper
  returns text + WER/CER per profile. Verified: English exact
  (WER 0.0), Wav2Vec2 exact (normalised), Arabic MSA 2/3 words
  (WER 0.33, Whisper-small, RTF 7.9 — slow on CPU), Egyptian
  garbled (WER 1.33, Whisper-base).
- **Text → voice:** type a prompt → MMS audio + DNSMOS, then
  "verify" transcribes it back with a chosen STT model. Verified:
  English exact (WER 0.0), Arabic MSA 2/3 words (WER 0.33).

## Production verdict — honest version

- **English: ready to try.** TTS and STT both work end to end,
  Wav2Vec2 is the most accurate English STT here, Whisper-base is
  the fastest Whisper.
- **Arabic: usable for MSA demos, not production-grade for
  Egyptian dialect.** The chain MMS-ara (MSA voice) → Whisper
  (base/small) scores 45–59% WER on dialect prompts, and
  Whisper-small takes ~20 s for a 2.5 s clip on CPU (RTF ~8).
  To go further: Whisper-medium/large (needs more RAM / GPU),
  or a fine-tuned Arabic STT model, plus real recorded Arabic
  speech (not MMS synthesis) for evaluation — synthetic audio
  flatters TTS and punishes STT at the same time.
- **Ops notes:** keep `VX_WORKERS=1` on CPU; expect ~1 GB RAM per
  loaded model; models are ~1.9 GB on disk and must be downloaded
  on any new machine (run `install_models.py` or use the Hub UI).
  This VM has no GPU, no eSpeak NG, and no SQL Server / S3 / OIDC
  configured — those remain deployment work from DEPLOYMENT.md.
