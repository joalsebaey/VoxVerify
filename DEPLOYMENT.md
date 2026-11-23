# Deployment and acceptance

## Processes and persistence

The React interface and FastAPI API share one origin. The worker claims cases from the same database and writes case results after execution. A frozen plan identifies the dataset fingerprint, adapter configuration digest, verifier digest, scoring revision, approved rules and intended case count. Database leases and generation checks protect case updates when a worker stops. Local work can be recovered. The worker retries eligible transient failures only for endpoints registered as idempotent, with a stable operation key. A remote call whose final outcome is uncertain enters `UNKNOWN_REMOTE` for reconciliation.

| Profile | Metadata | Audio | Startup |
| --- | --- | --- | --- |
| Native local | SQLite in `VX_HOME` | Private project directories in `VX_HOME/objects` | `python -m voxverify start --demo` |
| Docker local | SQLite on the `workbench` volume | Same volume, separate API and worker processes | `docker compose up --build -d` |
| Team infrastructure | Existing SQL Server through ODBC | Existing private S3-compatible bucket | Configure all services below, initialize once, then run `serve` and `worker` |

For a team installation, configure a private HTTPS ingress and restrict direct worker and storage access. Build the supplied image or install `requirements-services.txt` alongside FFmpeg on each process host. Use the same model registry and storage configuration for init, API and workers. A Compose override can set shared environment variables and read-only model mounts on all three services. Init creates the `vv_*` tables in the target database. Use a dedicated database with appropriate DDL and run-time permissions. An empty external database starts a new installation.

| Setting | Purpose |
| --- | --- |
| `VX_SQLSERVER_DSN` | ODBC connection string or configured DSN for a pre-provisioned database. The image includes FreeTDS. Install your preferred ODBC driver if your environment requires another driver. Use your organization's encrypted connection settings and trusted CA. |
| `VX_S3_BUCKET` | Name of a private bucket. Each object's key includes the project ID and content digest. |
| `VX_S3_ENDPOINT` | Optional HTTPS URL for an S3-compatible internal service. The default uses the AWS SDK endpoint selection. |
| AWS credentials and region | Supply the normal boto3 credential chain, preferably a workload role. The application needs object read and write access. |
| `VX_COOKIE_SECURE=1` | Use secure cookies when the app is served behind private HTTPS. Local HTTP uses the default setting. |
| `VX_WORKERS` | Concurrent cases per worker process, 1–32, default 4. Start with 1 for a memory-constrained GPU and set concurrency from observed capacity. |
| `VX_MAX_CASES`, `VX_UPLOAD_MIB`, `VX_MANIFEST_MIB`, `VX_AUDIO_MIB`, `VX_AUDIO_SECONDS` | Defaults are 10,000 cases, 256 MiB, 32 MiB, 64 MiB and 600 s. The supported configuration ceilings are 100,000 cases, 8192 MiB, 256 MiB, 1024 MiB and 3600 s respectively. Align the proxy body limit with the chosen upload limit. |
| `VX_METRICS_FILE` | Absolute path to the optional learned-metric registry. Mount snapshots at the same paths on API and workers. DNSMOS is bundled. |
| `VX_S3_IMPORTS` | JSON map from project ID to a permitted bucket and key prefix for importing a dataset. This can use a different bucket from the artifact store. |
| `VX_MODELS_FILE` | Absolute path of the operator-owned JSON registry for live model adapters. Named bearer credentials are read from the process environment. |
| `VX_OIDC_ISSUER`, `VX_OIDC_CLIENT_ID`, `VX_OIDC_REDIRECT_URI` | Enable sign-in from your OpenID Connect provider. Register the exact HTTPS callback path `/api/auth/oidc/callback`. |
| `VX_OIDC_CLIENT_SECRET` | Supply this if the OIDC client uses a confidential client secret. |

Local commands in a non-container installation

```sh
python -m voxverify init
python -m voxverify serve --host 127.0.0.1 --port 8080
```

Run the worker in a second process with the same configuration

```sh
python -m voxverify worker
```

Provision each SSO account with `python -m voxverify user USERNAME --role tester`. Set the issuer in the same environment and run `python -m voxverify link-oidc USERNAME SUBJECT` to bind the exact provider subject. Linking revokes current sessions and disables password login for that account. Create any retained local recovery account separately. For local backup, stop both API and workers and copy the complete `VX_HOME` directory or Docker volume, including objects and SQLite state, to your private backup system. Restore to a new location and verify an exported report and audio playback before switching an installation over.

## Verification

Run the shipping regression suite from the source root with FFmpeg installed

```sh
python -m unittest discover -s tests -v
```

The suite exercises public HTTP routes, case execution, scoring and role boundaries using isolated data. Coverage includes Arabic digit normalization and protected values, reference denominators, silence, matched STT and TTS comparisons, real Flite audio synthesis, a blind two-stage review, an abstaining reviewer, report checksums, workbook contents, signed-in access isolation, conflicting submissions, interrupted workers and a local HTTP fixture for both remote model contracts. A fixture also exercises generated audio and a reference-control WAV through the same STT verifier.

The packaged profiles target Python 3.12. The native pilot was exercised with Python 3.12, FFmpeg, SQLite and local files. The production React bundle was exercised against a running local server and worker using a scripted DOM interaction check. Visual layout in a full desktop browser, Docker image startup, actual SQL Server and S3 infrastructure, an organization identity provider, GPU checkpoints and a real customer's model endpoint still require deployment acceptance. Additional model weights, provider credentials and evaluation speech corpora are supplied by the operator.

The identity-flow regression uses a locally signed RS256 token and a simulated OIDC provider to verify state binding, PKCE and session creation. The native Arabic voice test runs automatically wherever eSpeak NG is installed. On a machine with a full browser, you can exercise the browser acceptance script against its own temporary project and fresh credentials

```sh
python -m pip install playwright
python -m playwright install chromium
python scripts/check_browser.py
```

## Verified workflows

The v0.2 regression tests cover the four reported Arabic examples, protected amounts, negation and leading zeros, seeded speaker-level and paired intervals, agreement, semantic score coverage, frozen protocol incompatibility, concurrent claiming, mapped multipart and JSON, SSE and NDJSON, stable retry keys, and project-scoped S3 import against a test double. The browser automation script covers both languages. A separate DOM integration exercised the actual React bundle and a running API, including Arabic direction switching, case evidence, plan creation, report download and the two-stage blind review.

A local SQLite run imported and evaluated **10,000 authored transcript pairs across 100 synthetic speakers**. All 10,000 finished. The strict track recorded 10,000 word substitutions over 30,000 reference words, and standard recorded zero on these intentional spelling variants. This is a text-path capacity check. Audio corpora require separate measurements for decoding, storage, model throughput and memory use.

On the three included synthetic English clips DNSMOS P.808 returned **3.381708**, **3.349560** and **3.496897**. The first floating-point window of the first clip agreed with the original ONNX graph in the native ONNX Runtime to within 0.000001. These validate the implementation. Arabic naturalness calibration requires judgments from Arabic-speaking listeners.

The optional Arabic eSpeak synthesis test requires `espeak-ng` with Arabic voice data. Full-browser visual acceptance, a Docker build, live SQL Server, live S3, institutional SSO and production neural checkpoints need verification on deployment infrastructure. A private model endpoint and human Arabic ratings were not supplied for this release.

## Private dataset import from S3

Set `VX_S3_IMPORTS` on the API as a JSON value, for example

```json
{"speech-lab":{"bucket":"speech-qa-private","prefix":"egyptian/test-packs"}}
```

In **Datasets → Import from S3**, enter `november/stt.zip` as the key and optionally an object version. The API imports `egyptian/test-packs/november/stt.zip` using the service identity. Grant read access to that prefix and, for versioned requests, the requested versions. Install `requirements-services.txt` for boto3. A local object store remains usable for the resulting evaluation unless `VX_S3_BUCKET` is configured.

## Speech provider mapping and retries

`models.example.json` contains both the original REST contracts and a mapped streaming STT provider. `request.format` accepts `raw` (STT), `json` or `multipart`. Use `audio_field`, `text_field`, `language_field` and optional `extra` for the request body. Dotted JSON paths can address nested fields. For multipart forms, names are literal field names. `response.format` supports STT JSON or UTF-8 text, TTS binary audio or base64 in JSON, and either task with SSE or NDJSON. Response paths can traverse array indexes, such as `choices.0.delta.text`. Use `mode: delta` to concatenate chunks or `mode: last` for cumulative hypotheses. With `require_done`, an SSE/NDJSON [DONE] sentinel is required. TTS chunks must each be valid base64 and concatenate to one WAV or FLAC. The application exposes the completed clip or transcript with per-attempt timing and time to first body bytes.

`headers` sends static values. `header_env` maps a header name to a credential environment variable. `token_env` sets a bearer token. `timeout_s` is the HTTPX connect/read/write/pool inactivity timeout, configurable up to 900 seconds. Use `idempotent: true` only for a provider that honors the configured idempotency header. The runner can retry 1–8 total attempts with selected transient status codes and bounded backoff. A verifier processes generated and human reference audio under separate stable keys. Profiles and released plans include a digest of the provider mapping. The API allows provider IDs authorized in the imported dataset's `allowed_models` declaration.

The pilot leaves production GPU scheduling, gRPC adapters, operational capacity thresholds, load generation, phoneme diagnostics and pairwise listening preference studies for separate work. Set release thresholds using representative data and listening judgments for the intended dialect and use case.
