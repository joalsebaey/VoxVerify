# VoxVerify 0.4.0

VoxVerify is a private speech QA workbench for Arabic and multilingual models. Upload a versioned dataset, freeze the evaluation plan, run a worker, inspect individual errors, compare candidates and export the evidence. A separate listening workflow collects blind first impressions of synthesized speech.

> **What is in this repository — and what is not.** The code, docs, tests, reports and dataset manifests are here. Speech models (Whisper, MMS, Wav2Vec2) are **not** included: install them from Hugging Face through the Playground, or with `scripts/install_models.py`. The 4.7 GB offline bundle with all six models pre-installed is a separate download. Binary fixtures are also not committed — rebuild them with `python scripts/make_examples.py && python scripts/make_profile_demo.py`, fetch the DNSMOS weights with `python scripts/fetch_dnsmos.py`, and rebuild the real-recorded Arabic audio with `scripts/build_fleurs.py` + `scripts/build_masc.py` (see `real_arabic_dataset/README.md`). Set `VX_BOOTSTRAP_PASSWORD` before first run; there is no default admin password in this repository.

## Interactive evaluation

Sign in as a tester or lead. **Playground** (جرّب الآن) opens first, with **Type text and listen** and **Record your voice** on the same page. The microphone records locally and offers playback before you send it to a model. STT accepts a microphone recording or a WAV/FLAC upload. TTS accepts a prompt, voice, language and dialect. An English Flite voice runs locally with FFmpeg. For Arabic TTS, choose a downloadable Arabic voice or the installed eSpeak NG voice. Microphone transcription requires an audio-capable STT model. The demo's stored transcripts are evaluation fixtures.

A lead can add a project model under **Models → Add model**. The dataset editor creates versioned datasets and can append cases to a previous version. The blind listening page collects A/B/tie preferences from the assigned account. See [v0.3 setup, examples and validation](STUDIO.md).

## Download a model from the Playground

Sign in as a project lead (the demo account is `admin`). Open **Download a model** beside the model selector in either speech panel. Pick a suggestion, search the public Hugging Face catalog, or paste an `owner/model` ID. Check its model card and license, then choose **Download and use**. Start with `openai/whisper-tiny` for transcription or `facebook/mms-tts-ara` for Arabic synthesis.

The API downloads the checkpoint once onto the server, checks a real transcription or synthesis call and automatically selects the ready model in that panel. The text and recording stay in place. Testers can then select it in the project. Subsequent trials use the installed files. Download status reports completed file bytes and the current filename. An interrupted installation can be started again after restarting the API.

The installer supports public, ungated Transformers Whisper, fine-tuned Wav2Vec2 CTC and single-speaker VITS/MMS checkpoints with root-level safetensors weights and a compatible processor or tokenizer. It runs on CPU. A successful probe confirms that inference runs. Use your Arabic test set to measure accuracy or pronunciation. Checkpoint downloads require server access to Hugging Face and its file delivery hosts. The default per-model limit is 4096 MiB, adjustable with `VX_HUB_MAX_MIB`. All API and worker processes must share `VX_HOME/models/hub` or the directory configured in `VX_HUB_DIR`. Docker Compose shares the default volume and includes the CPU inference runtime. Upgrading a native installation requires running the dependency installation below once.

## Start the pilot

**Docker Desktop or Docker Engine with Compose.** Extract the ZIP, open a terminal in the `VoxVerify` folder and run

```sh
docker compose up --build -d
docker compose logs init
```

Open **http://127.0.0.1:8080**. Sign in as `admin` using the generated first-run password in the init output. The same output includes a separate `listener` login for review. Initial credentials print only when those accounts are created. To supply your own, set `VX_BOOTSTRAP_PASSWORD` and `VX_REVIEWER_PASSWORD` to distinct values of at least 12 characters before the first launch. The app, media utilities and JavaScript assets are bundled inside the image. The first image build needs internet access. Use `docker compose stop` to stop the services and keep your data. Use `docker compose up -d` to restart them.

**Windows shortcut.** With Python 3.12 and FFmpeg on your PATH, open `Start-VoxVerify.cmd` in the extracted application folder. It prepares the local environment, checks the speech runtime, and starts the API and worker. To upgrade an existing native setup, keep its `var` directory or point `VX_HOME` at the existing data directory. Stop the old process before starting the new one.

**Linux / macOS shortcut.** With Python 3.12 and FFmpeg on your PATH, run

```sh
./start-voxverify.sh
```

It is the Linux/macOS counterpart of `Start-VoxVerify.cmd`: it creates `.venv`, installs the CPU-only torch build first (so pip does not pull the large CUDA wheel on a CPU-only machine), installs `requirements-services.txt`, runs `check-runtime`, and starts the API and worker with demo data. It warns if `espeak-ng` is missing, in which case the Arabic eSpeak voice is unavailable. Pass extra arguments through to `voxverify start`, e.g. `./start-voxverify.sh --port 8081`.

**Load / concurrency probe.** With the server running, probe the read path with the stdlib-only script in `scripts/load_test.py`. It ramps concurrency in increments, runs a short spike, then a recovery phase, and reports latency, TTFB, throughput and error rate per phase, with a JSON report:

```sh
VX_LOAD_PASSWORD='<admin-password>' python scripts/load_test.py \
  --base-url http://127.0.0.1:8080 --username admin --project speech-lab \
  --ramp-seconds 60 --step 10 --max-concurrency 30 \
  --spike-concurrency 10 --spike-seconds 10 --step-seconds 10 \
  --out load-report.json
```

Exit 0 means the overall error rate was at or below `--fail-above` (default 5%); exit 1 means it exceeded it, and exit 2 means no request succeeded.

**Native Python.** Use Python 3.12 and FFmpeg with the Flite filter on your PATH. To synthesize the Arabic prompts with the built-in voice, also install eSpeak NG with Arabic voice data. Start in the extracted `VoxVerify` folder.

```sh
python -m venv .venv
```

Activate with `.venv\Scripts\activate.bat` on Windows Command Prompt, `.\.venv\Scripts\Activate.ps1` in PowerShell, or `source .venv/bin/activate` in Bash. Then run

```sh
python -m pip install -r requirements.txt
python -m voxverify check-runtime
python -m voxverify start --demo
```

The terminal prints the credentials and starts both the API and worker. Open the same local address. SQLite metadata and private audio live under `var/`. Set `VX_HOME` to choose another directory. For an empty workspace, omit `--demo` on a fresh data directory. To recover an operator login, use `python -m voxverify reset-password admin` or `docker compose exec api python -m voxverify reset-password admin`.

## Reproduce the Arabic scoring checks

Choose **العربية** at sign-in or in the workspace header for Arabic labels and right-to-left navigation. Open **Evaluations → Arabic scoring checks → MIX-01**. The case shows the original text, WER for each normalization profile and the approved Wi-Fi equivalents. **VALUE-01**, **NEG-01** and **ID-01** show real content errors under the same profiles. Compare the run with **Arabic scoring checks candidate** to see paired intervals. **Speech synthesis smoke test → Automatic metrics** shows bundled DNSMOS predictions on the three supplied clips. The listening panel fills when reviewers submit judgments.

When upgrading an existing local installation, keep the same `VX_HOME`. The startup command initializes the added indexes. `python -m voxverify seed-demo` adds missing examples. Old runs keep their original scoring protocol. Create fresh plans to compare two engines under v0.2 rules.

## A first QA session

1. In **Overview**, open **Arabic transcription pilot**. The eight cases contain seven authored Arabic transcript pairs and one recorded file of digital silence. The baseline changes the fare in `EG-002` from **١٥** to **٥٠**, drops a negation and loses leading zeros on an identifier. Open a case to see the alignment and protected value.
2. In **Compare**, choose **Arabic transcription pilot** and **Arabic transcription candidate**. They share the same case manifest. All eight cases match. The supplied candidate fixes all normalized word edits and gives an empty transcript on the silence case. The predicted texts are controlled fixtures. The noise, echo and telephone labels illustrate grouping and do not establish model robustness.
3. In **Datasets**, import a CSV, JSONL or ZIP. In **New evaluation**, choose its version and a compatible model, validate the plan and queue it. The worker updates each case as it finishes. The **Download report** action on a run produces Excel, CSV, JSON, a case execution log and checksums.
4. To try live synthesis, evaluate **Speech synthesis smoke test** with **Flite · English CPU**. For Arabic, select **Arabic synthesis prompts** and **eSpeak NG · Arabic / English** in the Docker profile, or choose a registered Arabic voice. The three prompts cover MSA and Egyptian text. Listeners can judge the actual dialect produced.
5. In **Listening** as the lead, assign completed TTS clips to `listener`. Sign in as that reviewer. The first screen plays the audio and collects intelligibility with the prompt and model hidden. After submission, the prompt appears for pronunciation, naturalness and dialect fidelity. Missing ratings stay missing in the report. When a minimum rater count is set, incomplete judgments leave coverage open.

## Bring your own dataset

Use one task per dataset version and stable, unique sample IDs. A ZIP contains a root `manifest.jsonl` or `manifest.csv`, an optional `dataset.json` and WAV/FLAC files at the relative paths named in each row. A standalone manifest works for stored transcript pairs and live TTS prompts. All text uses UTF-8. Default limits are 10,000 cases, 256 MiB per uploaded bundle and its uncompressed contents, 32 MiB per manifest, 64 MiB per audio file and 600 seconds per clip. Operators can tune each limit. S3 import accepts the same formats.

| Case type | Required inputs | Evaluation |
| --- | --- | --- |
| STT `speech` | `sample_id`, `reference_text`, `audio_path` | Score actual audio with a registered STT model, or include `prediction` for stored output. |
| STT `transcript_pair` | `sample_id`, `reference_text`, `prediction` | Score existing model transcripts. Add `candidate_prediction` for a second stored model. |
| STT `no_speech` | `sample_id`, empty reference, `audio_path` | Count clips producing words or digits on expected silence. |
| STT `no_reference` | `sample_id`, `audio_path` | Keep the hypothesis for inspection without a WER denominator. |
| TTS `synthesis` | `sample_id`, `reference_text` | Generate with the selected voice. For existing outputs supply `generated_audio_path`. A `reference_audio_path` is a same-text human recording for verifier control and frame comparison. `speaker_reference_audio_path` is a sample from the intended speaker and can contain different words. |

Example JSONL row for a stored comparison

```json
{"sample_id":"fare-eg-1","case_type":"transcript_pair","language":"ar","dialect":"Egyptian","condition":"clean","reference_text":"الأجرة ١٥ جنيه","prediction":"الأجرة ٥٠ جنيه","candidate_prediction":"الأجرة 15 جنيه","risk_spans":[{"start":7,"end":9,"type":"amount"}]}
```

Offsets count Unicode code points in the original reference, from zero, with an exclusive end. Annotate whole words when possible. Partial-token spans are displayed as unresolved. Optional fields include `speaker_id`, `subdialect`, `language`, `condition`, `corpus_id`, `pair_id` and `split`. Use explicit `language` codes such as `ar` and `en`. The default is Arabic. Open the archives under `examples/` for complete fixtures.

## Connect live models

Copy `models.example.json` to `models.local.json`, replace the example URLs and revisions with your QA provider's values, and set `VX_MODELS_FILE` to its absolute path on the API and workers. Supply any bearer credential in the environment variable named in `token_env`. Select a new `revision` for each tested model build. To authorize a specific external model on a dataset, include the operator's model IDs in the bundle's `dataset.json`

```json
{"required_dialects":["Egyptian","MSA"],"allowed_models":["qa-asr","qa-voice"]}
```

| Adapter | Request | Expected response |
| --- | --- | --- |
| REST STT default | POST binary mono PCM WAV at 16 kHz with `Content-Type: audio/wav` | JSON object with a string `text` field |
| REST TTS default | POST JSON with `text` and `language` | WAV or FLAC bytes |
| Local Whisper | Registry `kind` of `hf-whisper`, `task` of `stt`, `path` to an installed safetensors snapshot and a pinned `revision` | Text |
| Local VITS | Registry `kind` of `hf-vits`, `task` of `tts`, `path` to an installed safetensors snapshot and a pinned `revision` | Audio |

For local neural inference, install `requirements-models.txt` into the worker environment, mount a compatible model snapshot and set its registry `device` to `cpu` or `cuda`. Every service reading the model registry must see the configured paths. Select up to two distinct audio-capable STT verifiers. The workbench displays each verifier and a pooled WER on jointly scored clips. VoxVerify records its transcription of the generated clip and, when provided, of the corresponding human recording. Verifier disagreements are diagnostic evidence for a reviewer. Use the dataset allowlist for a remote verifier too.

Pin local snapshots by running `python -m voxverify model-digest /path/to/snapshot` and adding the resulting `snapshot_sha256` to the registry entry. The digest covers visible files and their relative names, including tokenizer and model configuration. Mount the finished directory read-only. Each worker verifies it before loading the weights.

## Scores and decisions

- STT exposes raw, strict, standard and lenient WER and CER together. The default primary profile is standard. The mixed-script track applies a frozen dictionary of accepted phrase equivalents. A signed amount, missing negation or lost leading zero can still fail a protected-span check.
- Frozen plans record scoring switches, verifier revisions, metric weights, bootstrap parameters, dataset identity and model identity. Corpus error intervals and paired candidate-minus-baseline intervals use the same sampled speakers or cases. The report states the denominator and coverage.
- TTS includes signal diagnostics, offline DNSMOS P.808, optional UTMOS, speaker similarity, SpeechBERTScore precision and independent ASR controls. Listening results include clip-mean MOS intervals, pairwise weighted kappa and correlations with automatic metrics. The semantic STT encoder and optional TTS models are registered from operator-selected weights. See [metric setup and definitions](METRICS.md).
- A plan may have a lead-approved WER ceiling, critical-span gate, dialect minimum or listener minimum. The worker's execution state, computed policy result and human disposition are separate fields. Unconfigured policies remain `UNRATED`. A lead decision records its reason and current evidence fingerprint. A change in ratings changes that fingerprint.
- The report ZIP includes unredacted case text for testers and leads. Viewer accounts see only lead-published summaries with small-cohort suppression.

## Research behind the scoring choices

The speech recognition workbench preserves both word- and character-level error counts and the normalization profile that produced them. Arabic was one of the languages in the human-evaluation study motivating the CER track. [Advocating Character Error Rate for Multilingual ASR Evaluation](https://arxiv.org/abs/2410.07400)

The dataset stores dialect, subdialect and recording condition. The results expose counts beside each dialect score so testers can inspect uneven coverage. [Arab Voices](https://arxiv.org/abs/2601.13319)

The synthesis workflow preserves vowelized prompts, plays generated speech and collects separate listening judgments. The shipped Arabic prompts cover MSA and Egyptian text. SawtArabi provides a reference for extending the pilot to recorded Egyptian–English code-switching and vowelization studies. [SawtArabi](https://www.isca-archive.org/interspeech_2025/lodagala25_interspeech.html)

## Team configuration and verification

The local profile binds to loopback. The project lead can manage existing accounts in **Access**. Operators can create projects and accounts from the command line

```sh
python -m voxverify user reviewer2 --role reviewer --project speech-lab
python -m voxverify project "Egyptian voice QA"
python -m unittest discover -s tests -v
```

See [deployment and verification](DEPLOYMENT.md) for SQL Server, object storage, SSO, validation coverage and pilot limits. The browser assets run locally and ship their third-party licenses under `voxverify/static/vendor/`.
