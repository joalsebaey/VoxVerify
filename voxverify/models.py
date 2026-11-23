"""Model registry is owned by the operator. Clients select IDs and cannot submit endpoint URLs."""
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
import httpx
from . import media, transport
from .db import transaction


Uncertain = transport.Uncertain


def snapshot_fingerprint(directory):
    root = Path(directory)
    if not root.is_dir():
        raise ValueError("Model snapshot directory unavailable")
    digest = hashlib.sha256()
    count = 0
    for path in sorted(root.rglob("*"), key=lambda entry: entry.relative_to(root).as_posix()):
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts) or not path.is_file():
            continue
        count += 1
        name = relative.as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(4, "big"))
        digest.update(name)
        with path.open("rb") as source:
            digest.update(hashlib.file_digest(source, "sha256").digest())
    if not count:
        raise ValueError("Model snapshot is empty")
    return digest.hexdigest()


@functools.lru_cache(maxsize=2)
def engine_version(binary, flag):
    return subprocess.check_output([binary, flag], text=True, timeout=10).splitlines()[0]


def registry(project=None):
    models = {
        "stored-stt": {"name": "Uploaded transcripts", "task": "stt", "kind": "transcript", "field": "prediction", "revision": "1"},
        "candidate-stt": {"name": "Uploaded candidate transcripts", "task": "stt", "kind": "transcript", "field": "candidate_prediction", "revision": "1"},
        "stored-tts": {"name": "Uploaded synthesized audio", "task": "tts", "kind": "waveform", "revision": "1"},
        "flite-en": {"name": "Flite · English CPU", "task": "tts", "kind": "flite", "revision": engine_version("ffmpeg", "-version"), "languages": ["en"]},
    }
    if shutil.which("espeak-ng"):
        models["espeak"] = {"name": "eSpeak NG · Arabic / English", "task": "tts", "kind": "espeak",
                            "revision": engine_version("espeak-ng", "--version"), "languages": ["ar", "en"]}
    source = os.environ.get("VX_MODELS_FILE")
    if source:
        extra = json.loads(Path(source).read_text())
        for key, m in extra.items():
            if key in models or not re.fullmatch(r"[\w.-]{1,80}", key) or m.get("task") not in ("tts", "stt") or not m.get("name") or not m.get("revision"):
                raise ValueError("Invalid model registry configuration")
            if m.get("kind") == "rest":
                transport.validate(m)
                url = httpx.URL(m.get("url", ""))
                if not (url.scheme == "https" or (url.scheme == "http" and url.host in ("127.0.0.1", "localhost", "::1"))) or url.userinfo:
                    raise ValueError("Configure an HTTPS model endpoint or a loopback test endpoint")
            elif m.get("kind") in ("hf-whisper", "hf-vits"):
                if not m.get("path") or not Path(m["path"]).is_dir():
                    raise ValueError("Mount an approved local model snapshot")
                if not re.fullmatch(r"[0-9a-f]{64}", m.get("snapshot_sha256", "")):
                    raise ValueError("Set snapshot_sha256 using the model-digest command")
                if m["task"] != ("stt" if m["kind"] == "hf-whisper" else "tts"):
                    raise ValueError("Checkpoint/task mismatch")
            else:
                raise ValueError("Unsupported adapter kind")
            models[key] = m
    if project:
        with transaction() as c:
            rows=c.all("SELECT id,config FROM vv_models WHERE project=? AND status='active'",(project,))
        for row in rows:
            if row["id"] not in models:
                models[row["id"]]=json.loads(row["config"])
    return models


def public(m):
    return {k: m[k] for k in ("name", "task", "kind", "revision", "languages", "snapshot_sha256","managed") if k in m}


def hf_classes(kind, hub):
    if kind == "hf-vits":
        from transformers import VitsModel
        if hub:
            from transformers import VitsTokenizer as Processor
        else:
            from transformers import AutoTokenizer as Processor
        return Processor, VitsModel
    if kind == "hf-whisper":
        from transformers import WhisperForConditionalGeneration
        if hub:
            from transformers import WhisperProcessor as Processor
        else:
            from transformers import AutoProcessor as Processor
        return Processor, WhisperForConditionalGeneration
    if kind == "hf-wav2vec2":
        from transformers import Wav2Vec2Processor, Wav2Vec2ForCTC
        return Wav2Vec2Processor, Wav2Vec2ForCTC
    raise ValueError("Unknown speech architecture")


def resolve_device(explicit=None):
    """Pick the inference device for a model.

    ``explicit`` is the device recorded in the model config, or None.
    ``"auto"`` (the default for Hub-installed models) and an empty value
    mean: CUDA when a GPU is present, otherwise CPU. ``VX_DEVICE`` can
    force it (``cpu`` / ``cuda`` / ``auto``). A config that pins ``cpu``
    or ``cuda`` is honoured, except that a pinned ``cuda`` on a machine
    without a GPU falls back to CPU instead of crashing.
    """
    import os
    import torch
    want = (explicit or os.environ.get("VX_DEVICE") or "auto").strip().lower()
    if want in ("cuda", "gpu"):
        return "cuda" if torch.cuda.is_available() else "cpu"
    if want == "cpu":
        return "cpu"
    return "cuda" if torch.cuda.is_available() else "cpu"


@functools.lru_cache(maxsize=2)
def load_hf(kind, path, revision, device, expected_hash, hub=False):
    if snapshot_fingerprint(path) != expected_hash:
        raise ValueError("Model snapshot differs from the approved fingerprint")
    processor_type, model_type = hf_classes(kind, hub)
    options = {"trust_remote_code": False} if not hub or kind == "hf-wav2vec2" else {}
    processor = processor_type.from_pretrained(path, local_files_only=True, **options)
    # On CUDA, Whisper runs ~2x faster and uses half the memory in fp16;
    # MMS/Wav2Vec2 stay in fp32 (fp16 is unstable for VITS synthesis).
    import torch
    dtype = torch.float16 if device == "cuda" and kind == "hf-whisper" else None
    model = model_type.from_pretrained(path, local_files_only=True, use_safetensors=True,
                                       **({"torch_dtype": dtype} if dtype else {}))
    return processor, model.to(device).eval()


def call(m, row, project, key, audio=None):
    if m.get("managed"):
        from .managed import snapshot, credential
        if m["kind"]=="rest":
            credential(m["url"],m.get("token_env"))
        elif str(snapshot(m["relative"]))!=m["path"]:
            raise ValueError("Snapshot path changed")
    kind = m["kind"]
    lang = (row.get("language") or "ar").split("-")[0]
    if kind == "transcript":
        return row[m["field"]]
    if kind == "waveform":
        with transaction() as c:
            return media.body(c, project, row["generated_audio_path"])
    if kind == "espeak":
        if lang not in m["languages"]:
            raise ValueError("Unsupported synthesis language")
        return subprocess.run(["espeak-ng", "-v", lang, "--stdout", "--stdin"], input=row["reference_text"].encode(),
                              capture_output=True, timeout=30, check=True).stdout
    if kind == "flite":
        if lang != "en":
            raise ValueError("Flite adapter supports English")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"prompt.txt"
            path.write_text(row["reference_text"], encoding="utf-8")
            return subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "flite=textfile=prompt.txt:voice=slt",
                                   "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"], cwd=tmp, capture_output=True, check=True, timeout=30).stdout
    if kind.startswith("hf-"):
        import torch
        device = resolve_device(m.get("device"))
        proc, model = load_hf(kind, m["path"], m["revision"], device, m["snapshot_sha256"], bool(m.get("hub_repo")))
        with torch.inference_mode():
            if kind == "hf-whisper":
                samples = media.decode(audio)
                long_form = len(samples) > 30*media.RATE
                features = proc(samples, sampling_rate=media.RATE, return_tensors="pt",
                                return_attention_mask=True, truncation=False,
                                padding="longest" if long_form else "max_length").to(device)
                options = {} if getattr(model.generation_config, "is_multilingual", None) is False else {"language": lang, "task": "transcribe"}
                ids = model.generate(**features, **options, return_timestamps=long_form)
                return proc.batch_decode(ids, skip_special_tokens=True)[0]
            if kind == "hf-wav2vec2":
                inputs = proc(media.decode(audio), sampling_rate=media.RATE, return_tensors="pt").to(device)
                ids = model(**inputs).logits.argmax(dim=-1)
                return proc.batch_decode(ids)[0]
            inputs = proc(row["reference_text"], return_tensors="pt").to(device)
            samples = model(**inputs).waveform[0].cpu().numpy()
            from scipy.signal import resample_poly
            from math import gcd
            rate = model.config.sampling_rate
            g = gcd(rate, media.RATE)
            return media.wav(resample_poly(samples, media.RATE//g, rate//g))
    return transport.call(m, row, key, audio)
