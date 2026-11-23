# VoxVerify 0.3 operator guide

## Try speech

From the project sidebar choose **Playground**. For STT, select a live model and language, enter the expected words if available, and grant consent. Record up to 60 seconds or upload a WAV/FLAC file up to 4 MiB. The microphone control shows elapsed time, waveform and input level. It converts recordings to mono 16 kHz PCM WAV in the browser. Microphone access requires a secure context such as localhost or HTTPS and a supported browser. [Browser requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)

The STT result includes the transcript, service elapsed seconds and real-time factor (service seconds divided by audio duration). A reference enables strict, standard and lenient WER/CER, mixed-script scoring when applicable, and protected values. The trial detects standalone numbers and common Arabic negators. For an exact annotated reference, enter a JSON array of spans using zero-based Unicode character offsets and an exclusive end, for example `[{"start":6,"end":8,"type":"amount"}]` for `السعر ١٥ جنيه`. A saved clip carries its corrected reference into the new dataset version.

For TTS, enter the exact vowelized prompt, select a voice and specify its language. Inspect the WAV, silence and clipping fractions and DNSMOS P.808 on clips up to 45 seconds. **Verify pronunciation** submits the generated audio to a selected STT verifier and aligns what it heard with the prompt. Selecting a second voice gives two players. For blind comparison select **Create blind ballot**, choose both voices and optionally assign the ballot to a reviewer as lead. The assigned user opens **Blind listening**, hears A and B in server-randomized order, and submits A, B or tie. Identity and revision are revealed after voting. The analysis page lists recorded preferences.

Trial audio is private to its owner. Reviewers access only their assigned A/B slots. The SQLite or SQL Server database holds temporary clip bytes. Access expires after 24 hours. A continuously running worker deletes expired clips and ballots on its next housekeeping pass (about one minute at idle). Cleanup resumes when workers restart. Saved cases copy the audio into project object storage. Votes retain model IDs, revisions and preference without the recording. Database backups follow the operator's retention policy.

## Download and use a public checkpoint

In **Playground**, open **Download a model** within the recognition or synthesis panel. A lead can pick a suggested checkpoint, search or enter a public repository ID. The app downloads a fixed commit, verifies weight sizes and published LFS digests, tests inference and adds a usable model to the project. Selecting a downloaded model for later trials works offline. Start a new download only with internet access. API and worker services must see the same model directory. The writable download location is `VX_HOME/models/hub` by default and can be changed with `VX_HUB_DIR`.

Release checks downloaded `facebook/mms-tts-ara`, `openai/whisper-tiny` and `facebook/wav2vec2-base-960h` on CPU. The Arabic synthesis route returned a playable WAV and the Whisper route transcribed it. The Wav2Vec2 English checkpoint also loaded and returned a transcript. These checks verify integration. Use your project's reference recordings to measure model quality.

## Register a model

A lead can register or revise REST STT/TTS, local Whisper and local VITS models. **Test connection** sends one second of silence to STT or a short synthesis prompt to TTS and returns the result and elapsed time. Testing and registration are separate actions. Edits require the current revision, increment the revision, preserve historical configurations and create an audit entry. A queued run with a changed model fingerprint fails preflight at execution. Create a fresh plan to evaluate the new revision. Existing operator registry files continue to work.

| Setting | Example | Purpose |
| --- | --- | --- |
| VX_MODEL_HOSTS | speech.example.org,voice.example.org:8443 | Exact permitted host authorities for UI-managed providers. Use the hostname alone for default HTTPS port. |
| VX_MODEL_TOKEN_ENVS | {"speech.example.org":["SPEECH_QA_TOKEN"]} | Maps an approved authority to permitted bearer credential environment names. Supply the actual token separately to API and workers. |
| VX_MODELS_DIR | /srv/speech/snapshots | Read-only root of operator-provisioned safetensors snapshots. Enter a relative subdirectory in the form. |

The registry starts with an empty UI endpoint allowlist. Public DNS answers must all pass the destination check. The client resolves again for every outgoing request, connects to a validated IP and retains the original Host and TLS server name. Redirects and environment proxies are disabled for these registrations. HTTPS is required for external hosts. An explicitly listed literal loopback authority or localhost can use HTTP for development. Metadata, private and link-local destinations are rejected for external hosts. Keep infrastructure egress controls in place. [SSRF prevention guidance](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)

The UI handles the default REST wire contracts. The operator JSON registry also supports custom mapping, headers and streaming responses. Mount identical snapshot directories and supply the same configuration to the API and workers. Compose passes through the three settings above. Add secret environment variables and read-only snapshot mounts in a local Compose override.

## Dataset editor and public imports

Choose **Dataset editor** to author prompts or attach a recording per STT row. Egyptian, Gulf and Levantine templates are editable starting points. Select a parent dataset to append rows to a fresh version. Duplicate IDs are rejected. Selecting an allowed REST endpoint authorizes the entire resulting dataset for that endpoint. Testers still select a model and freeze a plan before submitting a batch run.

A separate operator importer prepares a ZIP from a Hugging Face audio split with embedded audio bytes. It pins the resolved upstream revision and preserves column and split provenance. Run it on a machine with access to the dataset and upload its output under **Datasets**. Choose authorized datasets and verify the actual config and column names. A Common Voice release with Hub access and packaged audio can use its sentence column and locale config. Gated or externally distributed releases require access from their distributor.

```sh
python -m pip install -r requirements-imports.txt
python -m voxverify.hf_import google/fleurs fleurs-eg.zip --config ar_eg --text transcription --language ar --count 25
```

## Batch QA

Set VX_CI_USER and VX_CI_PASSWORD on the CI worker. The command authenticates against the running API, freezes a plan, submits it and waits for scoring.

```sh
python -m voxverify run --dataset DATASET_VERSION_ID --model MODEL_ID --fail-above 0.15
```

Exit 0 means the completed corpus WER is at or below the bound. Exit 1 means it exceeded the bound. Exit 2 indicates an incomplete run, missing denominator or execution error. The JSON result identifies the run. A wait timeout leaves the server job running.

STT details include a word-edit count chart computed on raw alignments. The primary categories are numbers, negation, hamza spellings, Latin-script words, other spelling differences and remaining edits. The dialect category means that the clip carries a dialect label. Determining linguistic causality requires review. Cohorts now include supplied speaker ID and gender. Rows lacking metadata appear under Unknown.

## Acceptance

Run `python -m unittest discover -s tests -v` from the source root. The studio tests exercise role boundaries, approved loopback REST provisioning and revision conflicts, local snapshot confinement, recording consent and expiry, STT protected values, real audio decoding and DNSMOS, verifier alignment, versioned dataset creation, isolated blind audio, one-time votes, fixture conversion for Hub imports and CI threshold exit behavior. Source tests use a controlled speech endpoint. Native microphone hardware and production provider deployments require separate validation.
