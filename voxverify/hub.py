"""Install public speech checkpoints and publish only models that pass live inference."""
import hashlib
import importlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Literal

import httpx
import numpy as np
from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from . import db, media, models

# Xet-accelerated downloads refresh a token via /xet-read-token through
# the proxy; in proxied environments that request is repeatedly dropped
# (ProxyError: RemoteDisconnected), failing every Hub install. Plain
# HTTP downloads work through the same proxy, so disable Xet here.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

HUB = "https://huggingface.co"
PRESETS = {"stt": ["openai/whisper-tiny", "openai/whisper-base", "openai/whisper-small", "openai/whisper-medium", "facebook/wav2vec2-base-960h"],
           "tts": ["facebook/mms-tts-ara", "facebook/mms-tts-eng"]}
FAMILIES = {"stt": {"whisper", "wav2vec2"}, "tts": {"vits"}}
REPO = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,95}/[A-Za-z0-9_][A-Za-z0-9._-]{0,95}")
FILES = {"config.json", "tokenizer.json", "tokenizer_config.json", "vocab.json",
         "merges.txt", "special_tokens_map.json", "added_tokens.json", "normalizer.json",
         "preprocessor_config.json", "generation_config.json", "model.safetensors.index.json"}
SHARD = re.compile(r"model-\d{5}-of-\d{5}\.safetensors")
lock = threading.Lock()
jobs = {}  # Latest task per project in this single API process. Ready models live in the DB.
ACTIVE = {"checking", "downloading", "testing"}


class InstallError(ValueError):
    """A message suitable for display in the installer."""


class InstallInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: Literal["stt", "tts"]
    repo: str = Field(min_length=3, max_length=193)


def valid_repo(repo):
    return bool(REPO.fullmatch(repo) and ".." not in repo and "--" not in repo and
                not any(p.endswith((".", ".git")) for p in repo.split("/")))


def clean_no_proxy():
    """Drop bracketed / bare IPv6 entries from NO_PROXY.
    Some proxied environments export NO_PROXY entries such as ``[::1]``
    or ``fd8b:...::1``. httpx parses every NO_PROXY entry as a URL
    pattern and fails with ``InvalidURL: Invalid port: ':1]'`` on those,
    which made every Hub download fail at the manifest check even
    though Hugging Face itself was reachable through the proxy.
    Loopback / IPv4 entries are kept; the proxy itself is untouched.
    """
    for key in ("no_proxy", "NO_PROXY"):
        raw = os.environ.get(key)
        if not raw:
            continue
        kept = [e.strip() for e in raw.split(",")
                if e.strip() and "[" not in e and e.strip().count(":") <= 1]
        os.environ[key] = ",".join(kept)


# Apply at import time so hf_hub_download and any other HTTP client in
# this process see the cleaned value too.
clean_no_proxy()


def request_json(path, params):
    clean_no_proxy()
    try:
        response = httpx.get(HUB + path, params=params, timeout=15)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403, 404):
            raise InstallError("Public model not found or access is restricted.") from exc
        raise InstallError("Hugging Face is unavailable. Try again later.") from exc
    except (httpx.RequestError, ValueError) as exc:
        raise InstallError("Could not reach Hugging Face. Check the server connection and retry.") from exc


def discover(task, query):
    if not query.strip():
        return PRESETS[task]
    results = request_json("/api/models", {"search": query.strip(), "filter": "safetensors", "pipeline_tag": "automatic-speech-recognition" if task == "stt" else "text-to-speech",
                                           "sort": "downloads", "limit": 30})
    return [m["id"] for m in results if valid_repo(m.get("id", "")) and not m.get("gated")
            and m.get("library_name") in (None, "transformers")
            and FAMILIES[task].intersection(m.get("tags") or [])]


def manifest(repo):
    info = request_json("/api/models/" + repo, {"blobs": "true"})
    sha = info.get("sha", "")
    if info.get("gated") or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise InstallError("Select a public, ungated model with a published revision.")
    siblings = {f["rfilename"]: f for f in info.get("siblings", [])}
    single = "model.safetensors" in siblings
    names = {name for name in FILES if name in siblings}
    if single:
        names.discard("model.safetensors.index.json")
        names.add("model.safetensors")
    elif "model.safetensors.index.json" in names:
        names.update(name for name in siblings if SHARD.fullmatch(name))
    else:
        raise InstallError("This model needs Transformers safetensors weights in its repository root.")
    if "config.json" not in names or len(names) > 128:
        raise InstallError("Incompatible checkpoint layout.")
    files = [siblings[name] for name in sorted(names, key=lambda n: (n != "config.json", n.endswith(".safetensors"), n))]
    if any(type(f.get("size")) is not int or f["size"] <= 0 for f in files):
        raise InstallError("The Hub did not report valid file sizes.")
    if any(f["size"] > 64 * 1024**2 for f in files if not f["rfilename"].endswith(".safetensors")):
        raise InstallError("Model configuration exceeds the supported size.")
    total = sum(f["size"] for f in files)
    if total > int(os.getenv("VX_HUB_MAX_MIB", "4096")) * 1024**2:
        raise InstallError("Model exceeds the server download size limit.")
    languages = (info.get("cardData") or {}).get("language", [])
    if isinstance(languages, str):
        languages = [languages]
    languages = [v for v in languages if isinstance(v, str) and re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]+)*", v)]
    return sha, files, total, languages


def family(config_path, task):
    config = json.loads(config_path.read_text(encoding="utf-8"))
    kind = config.get("model_type")
    if kind not in FAMILIES[task]:
        raise InstallError("This checkpoint does not use a supported architecture for the selected task.")
    if kind == "wav2vec2" and "Wav2Vec2ForCTC" not in (config.get("architectures") or []):
        raise InstallError("Select a Wav2Vec2 checkpoint fine-tuned for CTC transcription.")
    return kind


def download(repo, revision, files, stage, task, update):
    from huggingface_hub import hf_hub_download
    done = 0
    for item in files:
        name = item["rfilename"]
        update(stage="downloading", file=name, downloaded=done)
        path = Path(hf_hub_download(repo, name, revision=revision, token=False, endpoint=HUB, local_dir=stage))
        if path.resolve() != (stage / name).resolve() or path.is_symlink() or path.stat().st_size != item["size"]:
            raise InstallError("Downloaded file failed verification.")
        expected = (item.get("lfs") or {}).get("sha256")
        if expected:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise InstallError("Downloaded weights failed integrity verification.")
        if name == "config.json":
            check_runtime(family(path, task))
        elif name == "tokenizer_config.json" and task == "tts":
            check_runtime("vits", json.loads(path.read_text(encoding="utf-8")))
        if name == "model.safetensors.index.json":
            shards = set(json.loads(path.read_text())["weight_map"].values())
            available = {f["rfilename"] for f in files if SHARD.fullmatch(f["rfilename"])}
            if not shards or shards != available:
                raise InstallError("Unsupported checkpoint shard index.")
        done += item["size"]
    shutil.rmtree(stage / ".cache", ignore_errors=True)
    update(downloaded=done, file="")


class RuntimeUnavailable(InstallError):
    """The running API needs a dependency installed or repaired."""


def check_runtime(kind=None, tokenizer_config=None):
    modules = ["torch", "safetensors.torch", "huggingface_hub"]
    if kind == "vits":
        modules.append("scipy.signal")
        if tokenizer_config and tokenizer_config.get("is_uroman"):
            modules.append("uroman")
    component = ""
    try:
        for component in modules:
            importlib.import_module(component)
        if kind:
            component = "transformers (" + kind + ")"
            models.hf_classes("hf-" + kind, hub=True)
    except Exception as exc:
        # Transformers' lazy imports can wrap the failing binary or Python module.
        cause = exc
        while cause.__cause__ is not None:
            cause = cause.__cause__
        detail = " ".join(str(cause).split())[:260] or type(cause).__name__
        raise RuntimeUnavailable(f"Could not load {component}. {detail}") from exc


def store_root():
    return Path(os.environ.get("VX_HUB_DIR") or db.home() / "models" / "hub").resolve()


def probe(cfg, project):
    lang = (cfg.get("languages") or ["ar"])[0]
    prompt = "اختبار الصوت" if lang == "ar" else "Speech test"
    result = models.call(cfg, {"language": lang, "reference_text": prompt}, project,
                         db.new_id(), media.wav(np.zeros(16000, dtype=np.float32)))
    if cfg["task"] == "tts":
        samples = media.decode(result)
        if not len(samples) or not np.isfinite(samples).all() or not np.any(samples):
            raise InstallError("Synthesis did not return valid audio.")
    elif not isinstance(result, str):
        raise InstallError("Recognition did not return text.")


def prepare(repo, task, project, actor, update):
    check_runtime()
    revision, files, total, languages = manifest(repo)
    mid = "hub-" + hashlib.sha256((repo + "@" + revision + "/" + task).encode()).hexdigest()[:32]
    root = store_root()
    root.mkdir(parents=True, exist_ok=True)
    dest = root / mid
    update(total=total)
    # Each path is content/revision-specific; publish it with one directory rename.
    if not dest.is_dir():
        if shutil.disk_usage(root).free < total + 128 * 1024**2:
            raise InstallError("Not enough free disk space for this model.")
        with tempfile.TemporaryDirectory(dir=root, prefix=".install-") as tmp:
            stage = Path(tmp) / "snapshot"
            stage.mkdir()
            download(repo, revision, files, stage, task, update)
            try:
                stage.rename(dest)
            except OSError:
                if not dest.is_dir():
                    raise
    update(stage="testing", file="", downloaded=total)
    kind = family(dest / "config.json", task)
    tokenizer = dest / "tokenizer_config.json"
    check_runtime(kind, json.loads(tokenizer.read_text(encoding="utf-8")) if kind == "vits" and tokenizer.is_file() else None)
    cfg = dict(name=repo, task=task, kind="hf-" + kind, path=str(dest),
               revision=revision, snapshot_sha256=models.snapshot_fingerprint(dest), hub_repo=repo,
               # "auto" = CUDA when a GPU is present, CPU otherwise (see
               # models.resolve_device). The same install therefore runs
               # on a CPU-only VM and on a GPU PC without re-downloading.
               device="auto")
    if languages:
        cfg["languages"] = sorted(set(languages), key=lambda v: (v != "ar", v != "en", v))
    if repo.startswith("openai/whisper-") and repo.endswith(".en"):
        cfg["languages"] = ["en"]
    elif repo == "facebook/mms-tts-ara":
        cfg["languages"] = ["ar"]
    elif repo == "facebook/mms-tts-eng":
        cfg["languages"] = ["en"]
    # Load only installed classes; execute a real forward/generate call before publication.
    probe(cfg, project)
    if mid in models.registry():
        raise InstallError("Generated model ID is reserved.")
    with db.transaction(True) as c:
        existing = c.one("SELECT config FROM vv_models WHERE project=? AND id=?", (project, mid))
        if existing:
            if json.loads(existing["config"]) != cfg:
                raise InstallError("Installed model identity conflict.")
        else:
            c.exec("INSERT INTO vv_models VALUES (?,?,?,?,?)", (project, mid, db.pack(cfg), actor, "active"))
            c.exec("INSERT INTO vv_model_revisions VALUES (?,?,?,?,?,?)",
                   (project, mid, revision, db.pack(cfg), actor, time.time()))
            c.log(project, actor, "model.hub.ready", mid)
    return mid


def run_job(key, actor, repo):
    def update(**fields):
        with lock:
            jobs[key].update(fields)
    try:
        mid = prepare(repo, key[1], key[0], actor, update)
        update(stage="ready", model_id=mid)
    except Exception as exc:
        logging.getLogger(__name__).exception("Failed to prepare speech model %s", repo)
        message = str(exc) if isinstance(exc, InstallError) else ""
        update(stage="failed", runtime_missing=isinstance(exc, RuntimeUnavailable), error=message or "Download or inference failed. Check the model format, server connection, memory and server log.")


def install(app, base, lead):
    @app.get(base + "/model-hub/catalog")
    def catalog(project: str, task: Literal["stt", "tts"], q: str = Query("", max_length=100), a=Depends(lead)):
        return discover(task, q)

    @app.get(base + "/model-hub/job")
    def status(project: str, task: Literal["stt", "tts"], a=Depends(lead)):
        with lock:
            return dict(jobs.get((project, task), {"stage": "idle"}))

    @app.post(base + "/model-hub/job", status_code=202)
    def start(project: str, item: InstallInput, a=Depends(lead)):
        repo = item.repo.strip()
        if not valid_repo(repo):
            raise InstallError("Use a Hugging Face model ID in owner/model format.")
        key = (project, item.task)
        with lock:
            current = jobs.get(key, {})
            if current.get("stage") in ACTIVE and current["repo"] == repo:
                return dict(current)
            if any(j["stage"] in ACTIVE for j in jobs.values()):
                raise HTTPException(409, "Another model is being prepared. Retry when it finishes.")
            with db.transaction(True) as c:
                c.log(project, a["id"], "model.hub.requested", repo[:100])
            jobs[key] = {"repo": repo, "stage": "checking", "total": 0, "downloaded": 0, "file": ""}
            threading.Thread(target=run_job, args=(key, a["id"], repo), daemon=True).start()
            return dict(jobs[key])
