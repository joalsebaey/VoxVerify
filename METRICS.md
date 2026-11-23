# Arabic STT and TTS scoring

## Recognition

Each reference contributes its word count to the corpus WER denominator and its non-whitespace Unicode character count to CER. For each track the numerator is the sum of its substitutions, insertions and deletions. A silence clip has a separate false-transcription count. A clip with an unknown reference contributes no lexical denominator. Raw and named profiles are visible side by side in the dashboard, the case inspector and the report.

| Input | Strict WER | Standard WER | Lenient WER | Mixed-script WER |
| --- | ---: | ---: | ---: | ---: |
| أحمد راح إلى البيت → احمد راح الى البيت | 50% | 0% | 0% | — |
| مدرسة جميلة → مدرسه جميله | 100% | 100% | 0% | — |
| مش عارف → مش عارف. | 50% | 0% | 0% | — |
| افتح الـ Wi-Fi → افتح الواي فاي | 66.7% | 75% | 75% | 0% |
| الأجرة ١٥ جنيه → الأجرة ٥٠ جنيه | 33.3% | 33.3% | 33.3% | — |

Strict provides the v0.1 scoring default, including NFC, digit folding, tatweel removal, the basic Arabic vowel marks and whitespace normalization. Standard also folds common alef forms, ى to ي and Latin case, treats ordinary punctuation as a token boundary, and removes Arabic combining marks. Lenient also accepts word-final ة/ه. Decimal points, digit group separators, signed numbers and percent signs are preserved when used with digits. A reviewer can change the eight switches per named profile before freezing a plan. Literal raw scores and protected spans retain the original evidence. A 15→50 substitution, deleted negation or trimmed identifier cannot be cleared by a high semantic score. A critical gate requires annotated character spans.

The cohort table includes counts and primary WER and CER by dialect, subdialect, condition, language and writing system. Dialect and subdialect rows also have bootstrap intervals when coverage permits.

The separate mixed-script track applies longest approved phrase matches using the built-in standard tokenizer. It scores reference-mixed cases, cases with a known reference alias, and cases marked `"code_switch": true`. Its percentages can have a different denominator. The hyphen in Wi-Fi splits a standard token, while the mixed-script dictionary maps both spellings to one token. Add project-reviewed equivalents to `dataset.json`, for example `{"code_switch_aliases":{"bluetooth":["بلو توث","بلوتوث","blue tooth"]}}`. The export records matched phrases. This implementation uses explicit lexical equivalents and does not implement the published PolyWER algorithm or unrestricted transliteration.

## Learned scores

| Score in the app | Input and interpretation | Availability |
| --- | --- | --- |
| DNSMOS P.808 | One synthesized clip. Predicts perceptual signal quality. The bundled scorer accepts up to 45 seconds per clip and follows Microsoft's segmentation for short recordings. Compare against the local panel for each dialect. | Included CPU weights with NumPy inference and optional ONNX Runtime acceleration |
| Semantic cosine | Cosine between the reference and hypothesis sentence embeddings. Choose a multilingual or Arabic encoder validated for the target varieties. Missing text and inputs over the encoder's context have explicit reasons. | Operator-pinned Sentence Transformer. A word-vector mean backend is also available for existing local embeddings |
| Speaker cosine | WavLM x-vector cosine against an independently supplied recording of the intended speaker. The field is `speaker_reference_audio_path`. A clip can contain different content. | Operator-pinned speaker-verification checkpoint |
| UTMOS22-strong | Predicted MOS from synthesis audio. Use listener MOS and its interval alongside the predictor. | Optional, operator-exported TorchScript |
| SpeechBERTScore precision | For each generated frame, take its largest cosine similarity to any reference frame, then average across generated frames. Use matching-text `reference_audio_path` and pin the encoder and feature layer. | Operator-pinned self-supervised speech encoder |

Scores are averaged only across available measurements. The report lists scored/planned, abstention reasons and per-case values. Comparing models restricts learned means to the same jointly scored cases. A missing reference or inaccessible checkpoint produces an unavailable value. The bundled three-clip English demo supplies real model predictions. Arabic human scores must come from submitted ratings.

### Enable additional checkpoints

Install the optional dependencies in API and worker environments. Run the following on a provisioned machine, then mount the resulting directory and registry at the same paths in both services. Each Hub command resolves a commit, prepares a local snapshot and records its SHA-256. After setup, workers perform inference offline.

```sh
python -m pip install -r requirements-metrics.txt
python -m voxverify.metric_setup ar-semantic sentence-transformer --hub sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
python -m voxverify.metric_setup speaker-sv wavlm-xvector --hub microsoft/wavlm-base-plus-sv
python -m voxverify.metric_setup speech-frames ssl-frames --hub facebook/hubert-base-ls960 --layer 9
```

Set `VX_METRICS_FILE` to the printed absolute path, then start or restart the services. Select the desired scores in **New evaluation → Scoring protocol**. The supplied encoder names demonstrate supported interfaces. Choose model variants, threshold calibration and feature layers for the Arabic deployment. To use a previously reviewed local model, replace `--hub REPO` with `--local PATH --revision BUILD`. For UTMOS, provision the SpeechMOS project dependencies and approved upstream weights, then run

```sh
python scripts/export_utmos.py /path/to/SpeechMOS /path/to/utmos-snapshot
python -m voxverify.metric_setup utmos-ar-panel utmos-script --local /path/to/utmos-snapshot --revision utmos22-strong-reviewed
```

The exporter compares traced and eager scores on different input durations before saving. For `word-vectors` the snapshot contains `vectors.json` mapping normalized tokens to fixed-length floating-point vectors. A sequence with unknown words abstains. Qualified semantic scores require an appropriate pretrained model.

## Uncertainty and human listening

The default is a 95% percentile bootstrap with 1,000 replicates and seed 17. Select 90%, 95% or 99%, 100–5,000 replicates, and speaker, case or automatic resampling. Automatic uses speaker clusters when every eligible clip has an ID and falls back to case resampling otherwise. Explicit speaker sampling reports missing IDs. A single unit yields a point estimate and an unavailable interval.

A paired comparison resamples identical speakers or cases in baseline and candidate and calculates the difference of corpus rates on every draw. A negative WER delta favors the candidate. An interval crossing zero leaves the direction unresolved at the chosen confidence level. Check the matched count and coverage before drawing conclusions. Plans with different scoring, weights, verifier configurations, bootstrap settings or dataset fingerprints cannot be compared.

The blind first pass collects intelligibility. After the prompt is revealed, listeners rate pronunciation, naturalness and dialect fidelity. Each dimension's MOS gives each clip equal weight after averaging its available ratings. The bootstrap resamples clips or speakers and holds observed panel ratings fixed. It measures utterance/speaker sampling uncertainty conditional on the observed listener panel. Pairwise quadratic-weighted Cohen's kappa uses only co-rated clips and shows overlap. The descriptive average weights each eligible reviewer pair by overlap. Use coverage and individual pairs when panels are sparse.

TTS meta-evaluation pairs each clip's automatic score with each available listener dimension. Tied ranks receive midranks for Spearman. Pearson is also reported. STT users can attach human adequacy ratings keyed by the evaluated model ID, such as `"human_stt_ratings":{"stored-stt":[5,4]}`. Constant scores or fewer than three matched clips yield an explicit reason. No fabricated listening scores are preloaded.

Register two distinct ASR verifiers for TTS. Each reads the generated clip and, when provided, a human recording of the same prompt. The ensemble is pooled word edits divided by pooled reference words on clips scored by both verifiers for that channel. The per-verifier text, WER, control WER and disagreement remain visible. A missing human recording leaves the control denominator empty.

## Exports

Each restricted ZIP contains `evaluation_report.xlsx`, `profiles.csv`, `intervals.csv`, `automatic_metrics.csv`, `verifiers.csv`, `agreement.csv` and `human_association.csv` alongside the original evidence, metadata and checksums. The comparison screen exports its matched counts, deltas and intervals as JSON. The Excel and CSV tables use fractions for WER/CER. Multiply by 100 for percent, and by 100 for percentage-point differences.

## Method and model references

- [Code-switching ASR evaluation and PolyWER](https://aclanthology.org/2024.findings-emnlp.356/)
- [SpeechBERTScore method](https://github.com/Takaaki-Saeki/DiscreteSpeechMetrics)
- [DNSMOS reference implementation and weights](https://github.com/microsoft/DNS-Challenge/tree/master/DNSMOS)
- [SpeechMOS and UTMOS22-strong](https://github.com/tarepan/SpeechMOS)
- [Multilingual sentence encoder](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2)
- [Speaker-verification checkpoint](https://huggingface.co/microsoft/wavlm-base-plus-sv)
