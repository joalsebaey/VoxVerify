import csv
import io
import json
import re
import time
import zipfile
from pathlib import PurePosixPath
from contextlib import contextmanager
from . import media, profiles, limits
from .db import digest, new_id, pack, transaction

LIMIT = limits.UPLOAD
MAX_CASES = limits.CASES


def valid_path(name):
    p = PurePosixPath(name)
    return bool(name) and not p.is_absolute() and ".." not in p.parts and "\\" not in name and ":" not in name


def _manifest(name, raw):
    if len(raw) > limits.MANIFEST:
        raise ValueError("Manifest exceeds configured limit")
    text = raw.decode("utf-8-sig")
    if name.lower().endswith(".csv"):
        rows = list(csv.DictReader(io.StringIO(text)))
    elif name.lower().endswith(".jsonl"):
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        raise ValueError("Choose ZIP, CSV or JSONL")
    if not 1 <= len(rows) <= MAX_CASES:
        raise ValueError(f"Supply 1–{MAX_CASES} cases per dataset version")
    return rows


class ArchiveAssets:
    def __init__(self, archive, names):
        self.archive = archive
        self.names = names

    def __contains__(self, path):
        return path in self.names

    def __getitem__(self, path):
        if path not in self.names:
            raise KeyError(path)
        return self.archive.read(path)


@contextmanager
def source(filename, raw):
    stream = io.BytesIO(raw) if isinstance(raw, (bytes, bytearray)) else raw
    stream.seek(0, 2)
    if stream.tell() > LIMIT:
        raise ValueError("Upload exceeds configured size limit")
    stream.seek(0)
    if not filename.lower().endswith(".zip"):
        yield _manifest(filename, stream.read(limits.MANIFEST+1)), {}, {}
        return
    with zipfile.ZipFile(stream) as archive:
        files = [f for f in archive.infolist() if not f.is_dir()]
        names = {f.filename for f in files}
        if len(names) != len(files) or len(files) > 4*MAX_CASES+5 or sum(f.file_size for f in files) > LIMIT or any(not valid_path(f.filename) for f in files):
            raise ValueError("Invalid or duplicate path, or archive limits exceeded")
        manifests = names & {"manifest.csv", "manifest.jsonl", "cases.csv", "cases.jsonl"}
        if len(manifests) != 1:
            raise ValueError("Include one root manifest")
        name = manifests.pop()
        for f in files:
            cap = limits.MANIFEST if f.filename == name else (
                1024*1024 if f.filename == "dataset.json" else media.MAX_FILE)
            if f.file_size > cap:
                raise ValueError("Archive member exceeds its size limit")
        decl = json.loads(archive.read("dataset.json")) if "dataset.json" in names else {}
        if not isinstance(decl, dict):
            raise ValueError("dataset.json must be an object")
        audio = {p for p in names if p.lower().endswith((".wav", ".flac"))}
        yield _manifest(name, archive.read(name)), ArchiveAssets(archive, audio), decl


def ingest(project, actor, name, task, filename, raw):
    if task not in ("stt", "tts") or not name.strip() or len(name) > 100:
        raise ValueError("Invalid dataset name or task")
    with source(filename, raw) as (rows, assets, decl):
        return ingest_rows(project, actor, name, task, rows, assets, decl)


def ingest_rows(project, actor, name, task, rows, assets, decl):
    profiles.normalize_aliases(decl.get("code_switch_aliases"))
    for label in ("required_dialects", "allowed_models"):
        v = decl.get(label, [])
        if not isinstance(v, list) or len(v) > 100 or any(not isinstance(s, str) or len(s) > 80 for s in v):
            raise ValueError("Invalid "+label)
    version = new_id()
    records = []
    seen = set()
    staged = {}
    signature = []
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            raise ValueError(f"Row {i}: expected an object")
        sid = r.get("sample_id")
        if not isinstance(sid, str) or not re.fullmatch(r"[\w.-]{1,80}", sid) or sid in seen:
            raise ValueError(f"Row {i}: invalid or duplicate sample_id")
        seen.add(sid)
        typ = r.get("case_type") or ("speech" if task == "stt" else "synthesis")
        if r.get("task", task) != task or typ not in (("speech", "no_speech", "no_reference", "transcript_pair") if task == "stt" else ("synthesis",)):
            raise ValueError(f"{sid}: case_type/task mismatch")
        ref = r.get("reference_text") or ""
        if not isinstance(ref, str) or len(ref) > 5000 or (typ in ("speech", "synthesis", "transcript_pair") and not ref.strip()):
            raise ValueError(f"{sid}: invalid reference_text")
        if typ == "no_speech" and ref.strip():
            raise ValueError(f"{sid}: no_speech must have empty reference")
        obj = {"sample_id": sid, "task": task, "case_type": typ, "reference_text": ref}
        for k in ("speaker_id", "gender", "dialect", "subdialect", "language", "condition", "split", "pair_id", "corpus_id"):
            if r.get(k) is not None:
                if not isinstance(r[k], str) or len(r[k]) > 120:
                    raise ValueError(f"{sid}: invalid {k}")
                obj[k] = r[k]
        if "code_switch" in r and r["code_switch"] not in ("", None):
            value = r["code_switch"]
            if isinstance(value, str) and value.lower() in ("true", "false"):
                value = value.lower() == "true"
            if type(value) is not bool:
                raise ValueError(f"{sid}: invalid code_switch flag")
            obj["code_switch"] = value
        for k in ("prediction", "candidate_prediction"):
            if k in r and r[k] is not None:
                if not isinstance(r[k], str) or len(r[k]) > 5000:
                    raise ValueError(f"{sid}: invalid {k}")
                obj[k] = r[k]
        if typ == "transcript_pair" and "prediction" not in obj:
            raise ValueError(f"{sid}: transcript_pair requires a stored prediction")
        ratings = r.get("human_stt_ratings")
        if ratings:
            if isinstance(ratings, str):
                ratings = json.loads(ratings)
            if task != "stt" or not isinstance(ratings, dict) or any(not isinstance(key, str) or not isinstance(scores, list) or len(scores) > 200 or any(type(v) is not int or not 1 <= v <= 5 for v in scores) for key, scores in ratings.items()):
                raise ValueError(f"{sid}: invalid human STT ratings")
            obj["human_stt_ratings"] = ratings
        risks = r.get("risk_spans") or []
        if isinstance(risks, str):
            risks = json.loads(risks)
        if not isinstance(risks, list):
            raise ValueError(f"{sid}: invalid risk_spans")
        for span in risks:
            if not isinstance(span, dict) or not isinstance(span.get("type"), str) or not all(type(span.get(k)) is int for k in ("start", "end")) or not 0 <= span["start"] < span["end"] <= len(ref):
                raise ValueError(f"{sid}: invalid risk span offsets")
            variants = span.get("allowed", span.get("allowed_variants", []))
            if not isinstance(variants, list) or not all(isinstance(v, str) for v in variants):
                raise ValueError(f"{sid}: invalid risk variants")
            span["allowed"] = variants
        obj["risk_spans"] = risks
        for k in ("audio_path", "generated_audio_path", "reference_audio_path", "speaker_reference_audio_path"):
            path = r.get(k)
            if not path:
                continue
            if not isinstance(path, str) or path not in assets:
                raise ValueError(f"{sid}: missing audio file at {k}")
            if path not in staged:
                content = assets[path]
                media.decode(content)
                staged[path] = media.descriptor(project, content)
            obj[k] = staged[path]["id"]
            obj[k+"_sha"] = staged[path]["sha"]
        if task == "stt" and typ != "transcript_pair" and not obj.get("audio_path"):
            raise ValueError(f"{sid}: audio_path required, or use transcript_pair for stored speech text")
        signature.append({k: v for k, v in obj.items() if k not in (
            "audio_path", "generated_audio_path", "reference_audio_path", "speaker_reference_audio_path")})
        records.append(obj)
    fp = digest({"cases": sorted(signature, key=lambda s: s["sample_id"]), "declaration": decl})
    for path, asset in staged.items():
        media.write_object(asset["object_key"], assets[path])
    with transaction(True) as c:
        c.exec("INSERT INTO vv_datasets VALUES (?,?,?,?,?,?,?)",
               (version, project, name.strip(), task, fp, pack(decl), time.time()))
        for a in staged.values():
            media.record_asset(c, a)
        for obj in records:
            c.exec("INSERT INTO vv_cases VALUES (?,?,?)", (version, obj["sample_id"], pack(obj)))
        c.log(project, actor, "dataset.created", version)
    return version
