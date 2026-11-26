"""Operator-pinned optional metrics. Missing evidence never receives a synthetic score."""
import functools
import json
import os
import re
import threading
from pathlib import Path
import numpy as np
from . import dnsmos, media, models, profiles
from .db import digest

FAMILIES = {"sentence-transformer": "semantic_cosine", "word-vectors": "semantic_cosine", "wavlm-xvector": "speaker_cosine",
            "utmos-script": "predicted_mos", "dnsmos-p808": "predicted_mos", "ssl-frames": "speechbertscore_precision"}
TASK = {"semantic_cosine": "stt", "speaker_cosine": "tts",
        "predicted_mos": "tts", "speechbertscore_precision": "tts"}
LOAD_LOCK = threading.RLock()


class Unavailable(ValueError):
    pass


def registry():
    builtin = {"dnsmos-p808": {"kind": "dnsmos-p808", "path": "builtin:dnsmos-p808", "revision": "Microsoft/model_v8 · frontend-v1",
                               "snapshot_sha256": dnsmos.ONNX_SHA, "numpy_sha256": dnsmos.NUMPY_SHA, "max_seconds": 45}}
    path = os.environ.get("VX_METRICS_FILE")
    if not path:
        return builtin
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid metric registry")
    for key, c in data.items():
        if key in builtin or not isinstance(c, dict) or c.get("kind") == "dnsmos-p808" or not re.fullmatch(r"[\w.-]{1,64}", key) or c.get("kind") not in FAMILIES or not all(isinstance(c.get(f), str) and c[f] for f in ("path", "revision")) or not re.fullmatch(r"[0-9a-f]{64}", c.get("snapshot_sha256", "")):
            raise ValueError("Metric requires an ID, kind, revision, path and SHA-256")
        if type(c.get("max_seconds", 45)) not in (int, float) or not 0 < c.get("max_seconds", 45) <= 3600 or type(c.get("layer", 9)) is not int:
            raise ValueError("Invalid metric model limits")
    return {**builtin, **data}


def selected(keys, task):
    regs = registry()
    if not isinstance(keys, list) or len(keys) > 8 or any(not isinstance(k, str) or k not in regs for k in keys) or len(keys) != len(set(keys)):
        raise ValueError("Choose registered, unique metric IDs")
    out = {}
    for key in sorted(keys):
        c = regs[key]
        family = FAMILIES[c["kind"]]
        if TASK[family] != task:
            raise ValueError("Metric does not support this task")
        out[key] = {"kind": c["kind"], "family": family, "revision": c["revision"],
                    "snapshot_sha256": c["snapshot_sha256"], "config_hash": digest(c)}
    return out


def cosine(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    n = np.linalg.norm(a)*np.linalg.norm(b)
    if a.ndim != 1 or a.shape != b.shape or not n or not np.isfinite(n):
        raise Unavailable("invalid_embedding")
    return float(np.clip(np.dot(a, b)/n, -1, 1))


def precision(generated, reference):
    a, b = np.asarray(generated, dtype=float), np.asarray(reference, dtype=float)
    if a.ndim != 2 or b.ndim != 2 or not len(a) or not len(b) or a.shape[1] != b.shape[1]:
        raise Unavailable("invalid_speech_frames")
    a = a/np.maximum(np.linalg.norm(a, axis=1, keepdims=True), 1e-12)
    b = b/np.maximum(np.linalg.norm(b, axis=1, keepdims=True), 1e-12)
    scores = [(a[i:i+128]@b.T).max(axis=1) for i in range(0, len(a), 128)]
    return float(np.clip(np.concatenate(scores).mean(), -1, 1))


@functools.lru_cache(maxsize=8)
def _load(kind, path, pin, device):
    if not Path(path).is_dir() or models.snapshot_fingerprint(path) != pin:
        raise Unavailable("snapshot_missing_or_changed")
    if kind == "word-vectors":
        vectors = json.loads((Path(path)/"vectors.json").read_text(encoding="utf-8"))
        return {word: np.asarray(vector, dtype=float) for word, vector in vectors.items()}
    if kind == "sentence-transformer":
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(path, device=device, local_files_only=True, trust_remote_code=False)
    import torch
    if kind == "utmos-script":
        return torch.jit.load(str(Path(path)/"utmos.pt"), map_location=device).eval()
    from transformers import AutoFeatureExtractor, AutoModel, WavLMForXVector
    net = WavLMForXVector if kind == "wavlm-xvector" else AutoModel
    return (AutoFeatureExtractor.from_pretrained(path, local_files_only=True, trust_remote_code=False),
            net.from_pretrained(path, local_files_only=True, use_safetensors=True, trust_remote_code=False).to(device).eval())


def measure(c, row, pred, sound, reference, speaker):
    from .models import resolve_device
    kind = c["kind"]
    family = FAMILIES[kind]
    if family == "semantic_cosine" and (row.get("case_type") not in ("speech", "transcript_pair") or not row["reference_text"].strip() or not pred or not pred.strip()):
        raise Unavailable("missing_text_pair")
    if family == "speaker_cosine" and speaker is None:
        raise Unavailable("missing_speaker_reference")
    if family == "speechbertscore_precision" and reference is None:
        raise Unavailable("missing_matched_reference_audio")
    if kind == "dnsmos-p808":
        signal = media.decode(sound)
        if len(signal) > c["max_seconds"]*media.RATE:
            raise Unavailable("audio_exceeds_metric_context")
        return dnsmos.score(signal)
    device = "cpu" if kind == "word-vectors" else resolve_device(c.get("device"))
    with LOAD_LOCK:
        net = _load(kind, c["path"], c["snapshot_sha256"], device)
    if family == "semantic_cosine":
        texts = [row["reference_text"], pred]
        if kind == "word-vectors":
            grouped = []
            for text in texts:
                tokens = profiles.normalize(text, "standard").split()
                if not tokens or any(t not in net for t in tokens):
                    raise Unavailable("out_of_vocabulary")
                grouped.append(np.stack([net[t] for t in tokens]).mean(axis=0))
            return cosine(*grouped)
        if any(len(net.tokenizer.encode(t, truncation=False)) > net.max_seq_length for t in texts):
            raise Unavailable("text_exceeds_encoder_context")
        return cosine(*net.encode(texts, convert_to_numpy=True, show_progress_bar=False))
    import torch

    def audio(data):
        x = media.decode(data)
        if len(x) > c.get("max_seconds", 45)*media.RATE:
            raise Unavailable("audio_exceeds_metric_context")
        return x
    with torch.inference_mode():
        if kind == "utmos-script":
            out = float(net(torch.from_numpy(audio(sound))[None, :].to(device)).reshape(-1).item())
            if not 1 <= out <= 5:
                raise Unavailable("mos_out_of_range")
            return out
        prep, model = net

        def features(data):
            ins = prep(audio(data), sampling_rate=media.RATE, return_tensors="pt").to(device)
            if kind == "wavlm-xvector":
                return model(**ins).embeddings[0].cpu().numpy()
            return model(**ins, output_hidden_states=True).hidden_states[c.get("layer", 9)][0].cpu().numpy()
        if kind == "wavlm-xvector":
            return cosine(features(sound), features(speaker))
        return precision(features(sound), features(reference))


def calculate(frozen, row, prediction=None, audio=None, reference=None, speaker=None):
    if not frozen:
        return {}
    try:
        regs = registry()
    except (OSError, ValueError):
        regs = {}
    values = {}
    for key, descriptor in frozen.items():
        c = regs.get(key)
        item = {"family": descriptor["family"], "value": None, "reason": None}
        try:
            if not c or digest(c) != descriptor["config_hash"]:
                raise Unavailable("metric_configuration_changed")
            value = measure(c, row, prediction, audio, reference, speaker)
            if not np.isfinite(value):
                raise Unavailable("nonfinite_model_output")
            item["value"] = value
        except Unavailable as exc:
            item["reason"] = str(exc)
        except (ImportError, ModuleNotFoundError):
            item["reason"] = "metric_dependency_unavailable"
        except (OSError, RuntimeError, ValueError, IndexError, KeyError, TypeError):
            item["reason"] = "metric_inference_failed"
        values[key] = item
    return values
