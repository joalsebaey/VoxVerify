"""Interactive speech trials, project model administration and blind preferences."""
import base64
import json
import re
import secrets
import threading
import time
from typing import Literal

import numpy as np
from fastapi import Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from . import datasets, dnsmos, managed, media, models, profiles, scoring
from .db import digest, new_id, pack, transaction

TTL = 86400
AUDIO_KEYS = ("audio_path", "generated_audio_path", "reference_audio_path", "speaker_reference_audio_path")
cleanup_lock = threading.Lock()
last_cleanup = 0


def cleanup():
    global last_cleanup
    with cleanup_lock:
        if time.monotonic()-last_cleanup < 60 and last_cleanup:
            return
        with transaction(True) as c:
            for table in ("vv_clips", "vv_ab"):
                c.exec(f"DELETE FROM {table} WHERE expires<=?", (time.time(),))
        last_cleanup = time.monotonic()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelInput(Input):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=100)
    task: Literal["stt", "tts"]
    kind: Literal["rest", "hf-whisper", "hf-vits"]
    languages: list[str] = Field(min_length=1, max_length=30)
    url: str = Field(default="", max_length=2000)
    token_env: str = Field(default="", max_length=100)
    relative: str = Field(default="", max_length=400)
    previous: str | None = None


def configuration(item):
    if any(not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*", x) for x in item.languages):
        raise ValueError("Invalid language code")
    cfg = dict(name=item.name, task=item.task, kind=item.kind, languages=item.languages, managed=True)
    if item.kind == "rest":
        managed.endpoint(item.url)
        managed.credential(item.url, item.token_env)
        cfg.update(url=item.url)
        if item.token_env:
            cfg["token_env"] = item.token_env
    else:
        if (item.kind == "hf-whisper") != (item.task == "stt"):
            raise ValueError("Snapshot task mismatch")
        path = managed.snapshot(item.relative)
        cfg.update(path=str(path), relative=item.relative, snapshot_sha256=models.snapshot_fingerprint(path))
    return cfg


class Prompt(Input):
    model_id: str
    text: str = Field(min_length=1, max_length=2000)
    language: str = Field(default="ar", max_length=32)
    dialect: str = Field(default="", max_length=100)
    consent: bool


class Blind(Prompt):
    second: str
    assignee: str = Field(default="", max_length=90)


class Case(Input):
    sample_id: str = Field(pattern=r"^[\w.-]{1,80}$")
    reference_text: str = Field(min_length=1, max_length=2000)
    dialect: str = Field(default="", max_length=100)
    language: str = Field(default="ar", max_length=32)
    clip: str | None = None


class Save(Input):
    name: str = Field(min_length=1, max_length=100)
    task: Literal["stt", "tts"]
    parent: str | None = None
    allowed_models: list[str] = Field(default_factory=list, max_length=100)
    cases: list[Case] = Field(min_length=1, max_length=200)


def live(project, mid, task, lang):
    m = models.registry(project).get(mid)
    if not m or m["task"] != task or m["kind"] in ("transcript", "waveform"):
        raise ValueError("Select a live model for this task")
    if m.get("languages") and lang not in m["languages"] and lang.split("-")[0] not in m["languages"]:
        raise ValueError("Unsupported language")
    return m


def timed(model, row, project, audio=None):
    start = time.monotonic()
    out = models.call(model, row, project, new_id(), audio)
    return out, time.monotonic()-start


def store(project, actor, body, wav):
    key = new_id()
    with transaction(True) as c:
        c.exec("INSERT INTO vv_clips VALUES (?,?,?,?,?,?)", (key, project, actor,
               time.time()+TTL, pack(body), base64.b64encode(wav).decode()))
    return key


def clip(c, project, actor, key):
    x = c.one("SELECT body,audio FROM vv_clips WHERE id=? AND project=? AND actor=? AND expires>?",
              (key, project, actor, time.time()))
    if not x:
        raise HTTPException(404, "Trial unavailable")
    return json.loads(x["body"]), base64.b64decode(x["audio"])


def risks(ref):
    if len(ref) > 2000:
        raise ValueError("Reference too long")
    spans = [dict(start=m.start(), end=m.end(), type="number" if any(ch.isdigit() for ch in m[0]) else "negation")
             for m in re.finditer(r"(?<!\S)(?:[+−-]?\d+(?:[.,٫٬]\d+)*[%٪]?|مش|مو|ليس|لا|لن|لم|ما)(?!\S)", ref)]
    return spans


def compare_text(ref, hyp, manual=None):
    spans = risks(ref) if manual is None else manual
    if not isinstance(spans, list) or len(spans) > 128:
        raise ValueError("Invalid protected spans")
    for r in spans:
        if not isinstance(r, dict) or not isinstance(r.get("type"), str) or type(r.get("start")) is not int or type(r.get("end")) is not int or not 0 <= r["start"] < r["end"] <= len(ref) or not isinstance(r.get("allowed", []), list) or not all(isinstance(v, str) for v in r.get("allowed", [])):
            raise ValueError("Invalid protected span")
    return scoring.lexical(dict(case_type="speech", reference_text=ref, risk_spans=spans), hyp,
                           {"primary": "standard", "aliases": profiles.normalize_aliases()})


def synthesis(project, actor, item, mid):
    if not item.consent or not item.text.strip():
        raise ValueError("Prompt and consent required")
    m = live(project, mid, "tts", item.language)
    row = dict(task="tts", reference_text=item.text, language=item.language,
               dialect=item.dialect, model_id=mid, revision=m["revision"])
    data, elapsed = timed(m, row, project)
    wav = media.clean_wav(data)
    sig = media.signals(wav)
    if sig["duration_s"] > 60:
        raise ValueError("Trials allow up to 60 seconds")
    score = None
    reason = None
    if sig["duration_s"] > 45:
        reason = "audio_exceeds_metric_context"
    else:
        signal = media.decode(wav)
        try:
            score = dnsmos.score(signal)
        except FileNotFoundError:
            reason = "metric_weights_missing"
    result = dict(signal=sig, elapsed_s=elapsed, rtf=elapsed / sig["duration_s"],
                  dnsmos=score, dnsmos_reason=reason)
    result["clip"] = store(project, actor, row, wav)
    return result


def install(app, base, analysis, lead, voters):
    @app.post(base+"/models/probe")
    def probe(project: str, item: ModelInput, a=Depends(lead)):
        m = configuration(item)
        m["revision"] = "probe"
        lang = item.languages[0]
        row = {"language": lang, "reference_text": "اختبار الصوت" if lang.startswith("ar") else "Speech test"}
        with transaction(True) as c:
            c.log(project, a["id"], "model.probe", item.id)
        out, t = timed(m, row, project, media.wav(np.zeros(16000)) if item.task == "stt" else None)
        return {"elapsed_s": t, "result": out[:500] if item.task == "stt" else media.signals(out)}

    @app.post(base+"/models/manage", status_code=201)
    def register(project: str, item: ModelInput, a=Depends(lead)):
        cfg = configuration(item)
        reserved = models.registry()
        if item.id in reserved or item.id.startswith("hub-") and not models.registry(project).get(item.id, {}).get("managed"):
            raise ValueError("Reserved model ID")
        with transaction(True) as c:
            old = c.one("SELECT config FROM vv_models WHERE project=? AND id=?", (project, item.id))
            revision = json.loads(old["config"])["revision"] if old else None
            if revision != item.previous:
                raise HTTPException(409, "Model revision changed. Refresh before editing.")
            cfg["revision"] = str(int(revision or 0)+1)
            if old:
                c.exec("UPDATE vv_models SET config=? WHERE project=? AND id=?", (pack(cfg), project, item.id))
            else:
                c.exec("INSERT INTO vv_models VALUES (?,?,?,?,?)",
                       (project, item.id, pack(cfg), a["id"], "active"))
            c.exec("INSERT INTO vv_model_revisions VALUES (?,?,?,?,?,?)",
                   (project, item.id, cfg["revision"], pack(cfg), a["id"], time.time()))
            c.log(project, a["id"], "model.revision."+cfg["revision"], item.id)
        return {"id": item.id, "revision": cfg["revision"]}

    @app.get(base+"/models/manage/{mid}")
    def edit(project: str, mid: str, a=Depends(lead)):
        with transaction() as c:
            x = c.one("SELECT config FROM vv_models WHERE project=? AND id=?", (project, mid))
        if not x:
            raise HTTPException(404, "Model unavailable")
        cfg = json.loads(x["config"])
        return {k: cfg[k] for k in ("name", "kind", "task", "languages", "url", "token_env", "relative", "revision") if k in cfg}

    @app.post(base+"/studio/recording")
    def recording(project: str, file: UploadFile = File(), consent: bool = Form(), a=Depends(analysis)):
        if not consent:
            raise ValueError("Recording consent required")
        data = file.file.read(4*1024*1024+1)
        if len(data) > 4*1024*1024:
            raise ValueError("Maximum recording size is 4 MiB")
        wav = media.clean_wav(data)
        if len(media.decode(wav)) > 60*16000:
            raise ValueError("Trials allow up to 60 seconds")
        return {"clip": store(project, a["id"], {"task": "stt"}, wav)}

    @app.post(base+"/playground/stt")
    def recognize(project: str, file: UploadFile = File(), model_id: str = Form(), consent: bool = Form(), reference_text: str = Form(""),
                  language: str = Form("ar"), dialect: str = Form(""), risk_spans: str = Form(""), a=Depends(analysis)):
        if not consent:
            raise ValueError("Recording consent required")
        raw = file.file.read(4*1024*1024+1)
        if len(raw) > 4*1024*1024 or len(reference_text) > 2000 or len(dialect) > 100 or len(language) > 32:
            raise ValueError("Trial input exceeds limit")
        wav = media.clean_wav(raw)
        duration = len(media.decode(wav))/16000
        if duration > 60:
            raise ValueError("Trials allow up to 60 seconds")
        m = live(project, model_id, "stt", language)
        row = dict(task="stt", language=language, dialect=dialect,
                   reference_text=reference_text, model_id=model_id, revision=m["revision"])
        manual = json.loads(risk_spans) if risk_spans else None
        if manual is not None:
            compare_text(reference_text, "", manual)
        row["risk_spans"] = risks(reference_text) if manual is None else manual
        text, t = timed(m, row, project, wav)
        evidence = compare_text(reference_text, text, manual) if reference_text.strip() else None
        return dict(text=text, elapsed_s=t, rtf=t/duration, scores=evidence, clip=store(project, a["id"], dict(row, prediction=text), wav))

    @app.post(base+"/playground/tts")
    def speak(project: str, item: Prompt, a=Depends(analysis)
              ): return synthesis(project, a["id"], item, item.model_id)

    @app.get(base+"/playground/audio/{key}")
    def playback(project: str, key: str, a=Depends(analysis)):
        with transaction() as c:
            _, wav = clip(c, project, a["id"], key)
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.post(base+"/playground/{key}/verify")
    def verify(project: str, key: str, model_id: str, a=Depends(analysis)):
        with transaction() as c:
            row, wav = clip(c, project, a["id"], key)
        if row["task"] != "tts":
            raise ValueError("Select a synthesis trial")
        text, t = timed(live(project, model_id, "stt", row["language"]), row, project, wav)
        return dict(text=text, elapsed_s=t, scores=compare_text(row["reference_text"], text))

    @app.post(base+"/studio/datasets", status_code=201)
    def save(project: str, item: Save, a=Depends(analysis)):
        records = {}
        decl = {}
        assets = []
        version = new_id()
        registry = models.registry(project)
        if any(registry.get(mid, {}).get("kind") != "rest" for mid in item.allowed_models):
            raise ValueError("Choose registered REST model IDs")
        with transaction(True) as c:
            if item.parent:
                parent = c.one("SELECT declaration,task FROM vv_datasets WHERE project=? AND id=?",
                               (project, item.parent))
                if not parent or parent["task"] != item.task:
                    raise ValueError("Choose a matching parent version")
                decl = json.loads(parent["declaration"])
                records = {r["sample"]: json.loads(r["body"]) for r in c.all(
                    "SELECT sample,body FROM vv_cases WHERE dataset=?", (item.parent,))}
            if item.allowed_models:
                decl["allowed_models"] = sorted(set(decl.get("allowed_models", [])) | set(item.allowed_models))
            for entry in item.cases:
                if entry.sample_id in records or not entry.reference_text.strip():
                    raise ValueError("A unique case ID and reference are required")
                row = entry.model_dump(exclude={"clip"})
                row.update(task=item.task, case_type="speech" if item.task ==
                           "stt" else "synthesis", risk_spans=[])
                if entry.clip:
                    orig, wav = clip(c, project, a["id"], entry.clip)
                    if orig["task"] != item.task:
                        raise ValueError("Trial task mismatch")
                    if item.task == "tts" and orig["reference_text"] != entry.reference_text:
                        raise ValueError("Prompt differs from recorded synthesis")
                    asset = media.stage(project, wav)
                    assets.append(asset)
                    k = "audio_path" if item.task == "stt" else "generated_audio_path"
                    row[k] = asset["id"]
                    row[k+"_sha"] = asset["sha"]
                    if item.task == "stt":
                        row["risk_spans"] = orig.get("risk_spans", risks(entry.reference_text)) if orig.get(
                            "reference_text") == entry.reference_text else risks(entry.reference_text)
                    if "prediction" in orig:
                        row["prediction"] = orig["prediction"]
                elif item.task == "stt":
                    raise ValueError("Attach an STT recording to each row")
                records[entry.sample_id] = row
            if len(records) > datasets.MAX_CASES:
                raise ValueError("Dataset case limit exceeded")
            sign = [{k: v for k, v in records[s].items() if k not in AUDIO_KEYS} for s in sorted(records)]
            fp = digest({"cases": sign, "declaration": decl})
            c.exec("INSERT INTO vv_datasets VALUES (?,?,?,?,?,?,?)",
                   (version, project, item.name, item.task, fp, pack(decl), time.time()))
            for asset in assets:
                media.record_asset(c, asset)
            for sid, row in records.items():
                c.exec("INSERT INTO vv_cases VALUES (?,?,?)", (version, sid, pack(row)))
            c.log(project, a["id"], "studio.dataset.created", version)
        return {"id": version, "cases": len(records)}

    @app.post(base+"/blind")
    def blind(project: str, item: Blind, a=Depends(analysis)):
        if item.second == item.model_id:
            raise ValueError("Choose two different voices")
        voter = a["id"]
        if item.assignee:
            if a["role"] != "lead":
                raise HTTPException(403, "Lead access required")
            with transaction() as c:
                u = c.one(
                    "SELECT u.id FROM vv_users u JOIN vv_members m ON u.id=m.actor WHERE m.project=? AND m.role='reviewer' AND u.username=?", (project, item.assignee))
            if not u:
                raise ValueError("Reviewer unavailable")
            voter = u["id"]
        expiry = time.time()+TTL
        order = [item.model_id, item.second]
        secrets.SystemRandom().shuffle(order)
        choices = []
        for mid in order:
            key = synthesis(project, a["id"], item, mid)["clip"]
            with transaction() as c:
                meta, _ = clip(c, project, a["id"], key)
                expiry = min(expiry, c.one("SELECT expires FROM vv_clips WHERE id=?", (key,))["expires"])
            choices.append([mid, key, meta["revision"]])
        key = new_id()
        with transaction(True) as c:
            c.exec("INSERT INTO vv_ab VALUES (?,?,?,?,?,?)", (key, project, voter,
                   expiry, pack({"owner": a["id"], "items": choices}), None))
        return {"id": key}

    @app.get(base+"/blind")
    def inbox(project: str, a=Depends(voters)):
        with transaction() as c:
            return c.all("SELECT id,vote FROM vv_ab WHERE project=? AND actor=? AND expires>?", (project, a["id"], time.time()))

    def ballot(c, project, actor, key):
        b = c.one("SELECT * FROM vv_ab WHERE project=? AND actor=? AND id=? AND expires>?",
                  (project, actor, key, time.time()))
        if not b:
            raise HTTPException(404, "Ballot unavailable")
        return json.loads(b["choices"]), b["vote"]

    @app.get(base+"/blind/{key}/audio/{side}")
    def side_audio(project: str, key: str, side: Literal["A", "B"], a=Depends(voters)):
        with transaction() as c:
            b, _ = ballot(c, project, a["id"], key)
            _, wav = clip(c, project, b["owner"], b["items"][int(side == "B")][1])
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.post(base+"/blind/{key}/vote")
    def vote(project: str, key: str, choice: Literal["A", "B", "tie"], a=Depends(voters)):
        with transaction(True) as c:
            b, old = ballot(c, project, a["id"], key)
            if old:
                raise HTTPException(409, "Preference already recorded")
            c.exec("UPDATE vv_ab SET vote=? WHERE id=?", (choice, key))
            labels = [{"id": x[0], "revision": x[2]} for x in b["items"]]
            c.log(project, a["id"], "blind.preference", key)
            c.exec("INSERT INTO vv_preferences VALUES (?,?,?,?)", (key, project, choice, pack(labels)))
        return {"choice": choice, "voices": labels}

    @app.get(base+"/blind-results")
    def preferences(project: str, a=Depends(analysis)):
        with transaction() as c:
            rows = c.all("SELECT id,vote,voices FROM vv_preferences WHERE project=?", (project,))
        return [dict(id=r["id"], vote=r["vote"], voices=json.loads(r["voices"])) for r in rows]
