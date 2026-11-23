#!/usr/bin/env python3
"""End-to-end evaluation of the installed Whisper / MMS models.

Steps:
  1. Playground TTS: synthesise Arabic (MSA + Egyptian) and English
     prompts with MMS, saving the WAVs locally.
  2. Build a real-audio STT dataset from those WAVs and upload it.
  3. Run Whisper-small and Whisper-base on it (frozen plans, worker).
  4. Run MMS TTS evaluations on the demo Arabic + English TTS datasets,
     verified by Whisper-base.
  5. Print WER / scores and save the full report JSON.

Usage: VX_BOOTSTRAP_PASSWORD='...' python evaluate_models.py
"""
import io
import json
import os
import time
import urllib.request
import urllib.error
import zipfile
from pathlib import Path

BASE = os.environ.get("VX_BASE_URL", "http://127.0.0.1:8080")
PROJECT = "speech-lab"
PASSWORD = os.environ.get("VX_BOOTSTRAP_PASSWORD")
if not PASSWORD:
    raise SystemExit("Set VX_BOOTSTRAP_PASSWORD to the admin password printed on first run (see README).")
WORK = Path(__file__).parent / "eval_audio"
WORK.mkdir(exist_ok=True)

# Prompt, language, dialect
PROMPTS = [
    ("AR-MSA-1", "وصل القطار اليوم", "ar", "MSA"),
    ("AR-MSA-2", "نعم نعم سمعتك", "ar", "MSA"),
    ("AR-EG-1", "التذكرة بخمستاشر جنيه", "ar", "Egyptian"),
    ("AR-EG-2", "أنا مش موافق", "ar", "Egyptian"),
    ("AR-EG-3", "السعر خمستاشر جنيه", "ar", "Egyptian"),
    ("EN-1", "Your booking is confirmed.", "en", "English"),
    ("EN-2", "The train arrives at ten.", "en", "English"),
    ("EN-3", "Please check the reference number.", "en", "English"),
]

ARABIC_TTS_DATASET = "ae1994bd-df97-488c-ae93-0b0eae000b56"  # Arabic synthesis prompts
ENGLISH_TTS_DATASET = "ac4e1604-0b08-4db1-9c9a-5fc729a443be"  # Speech synthesis smoke test


class Client:
    def __init__(self):
        self.cookies = {}
        self.csrf = ""
        self.login()

    def req(self, method, path, body=None, headers=None, raw=False):
        data = body if raw else (json.dumps(body).encode() if body is not None else None)
        h = dict(headers or {})
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if self.csrf:
            h["X-CSRF-Token"] = self.csrf
        if body is not None and not raw and "Content-Type" not in h:
            h["Content-Type"] = "application/json"
        r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=120) as resp:
                self._store(resp)
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def _store(self, resp):
        for h in resp.headers.get_all("Set-Cookie") or []:
            kv = h.split(";")[0]
            if "=" in kv:
                k, v = kv.split("=", 1)
                self.cookies[k.strip()] = v.strip()

    def json(self, method, path, body=None):
        status, data = self.req(method, path, body)
        try:
            return status, json.loads(data or b"{}")
        except ValueError:
            return status, {"_raw": data[:500].decode(errors="replace")}

    def login(self):
        status, data = self.json("POST", "/api/auth/login", {"username": "admin", "password": PASSWORD})
        assert status == 200, f"login {status}: {data}"
        self.csrf = data["csrf"]
        print("logged in", flush=True)

    def models(self):
        status, data = self.json("GET", f"/api/v1/projects/{PROJECT}/models")
        assert status == 200, data
        return {m["id"]: m for m in data}

    def tts_trial(self, model_id, text, lang, dialect):
        status, data = self.json("POST", f"/api/v1/projects/{PROJECT}/playground/tts",
                                 {"model_id": model_id, "text": text, "language": lang,
                                  "dialect": dialect, "consent": True})
        if status != 200:
            raise RuntimeError(f"TTS trial {model_id} {text[:20]!r}: {status} {data}")
        print(f"  TTS {model_id} {lang}/{dialect}: {data.get('signal', {}).get('duration_s')}s "
              f"elapsed={data.get('elapsed_s'):.2f}s rtf={data.get('rtf'):.2f} "
              f"dnsmos={data.get('dnsmos')}", flush=True)
        status, wav = self.req("GET", f"/api/v1/projects/{PROJECT}/playground/audio/{data['clip']}")
        assert status == 200, f"audio fetch {status}"
        return wav

    def upload_dataset(self, name, task, zip_bytes):
        boundary = "----voxverify-eval"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\n{name}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"task\"\r\n\r\n{task}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"dataset.zip\"\r\n"
                f"Content-Type: application/zip\r\n\r\n").encode() + zip_bytes + f"\r\n--{boundary}--\r\n".encode()
        status, raw = self.req("POST", f"/api/v1/projects/{PROJECT}/datasets", body, raw=True,
                               headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        out = json.loads(raw or b"{}")
        assert status in (200, 201), f"dataset upload {status}: {out}"
        print(f"dataset uploaded: {name} id={out.get('id')}", flush=True)
        return out["id"]

    def plan_and_run(self, dataset, model_id, title, verifier=None):
        status, plan = self.json("POST", f"/api/v1/projects/{PROJECT}/plans",
                                 {"dataset": dataset, "model_id": model_id, "verifier": verifier,
                                  "title": title})
        assert status in (200, 201), f"plan {title}: {status} {plan}"
        status, raw = self.req("POST", f"/api/v1/projects/{PROJECT}/runs",
                               json.dumps({"plan_id": plan["id"], "plan_hash": plan["hash"]}).encode(),
                               raw=True, headers={"Content-Type": "application/json",
                                                  "Idempotency-Key": f"eval-{title}-{int(time.time())}"})
        run = json.loads(raw or b"{}")
        assert status in (200, 202), f"run {title}: {status} {run}"
        rid = run.get("id") or run.get("run_id")
        print(f"run queued: {title} id={rid}", flush=True)
        return rid

    def wait_run(self, rid, timeout=600):
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(5)
            status, run = self.json("GET", f"/api/v1/projects/{PROJECT}/runs/{rid}")
            state = run.get("state") or run.get("status")
            if state in ("COMPLETE", "PARTIAL", "FAILED", "CANCELLED"):
                print(f"run {rid} -> {state}", flush=True)
                return run
        raise RuntimeError(f"run {rid} did not finish in {timeout}s")


def main():
    c = Client()
    models = c.models()
    print("models:", [(k, v["name"], v["task"], v.get("languages")) for k, v in models.items()], flush=True)
    hub = {k: v for k, v in models.items() if k.startswith("hub-")}
    by_repo = {}
    for mid, m in hub.items():
        by_repo[m.get("hub_repo", m["name"])] = mid
    print("hub models:", by_repo, flush=True)
    need = {"facebook/mms-tts-ara", "facebook/mms-tts-eng", "openai/whisper-base"}
    missing = need - set(by_repo)
    if missing:
        print("MISSING models, cannot evaluate:", missing, flush=True)
        return 1
    mms_ar, mms_en = by_repo["facebook/mms-tts-ara"], by_repo["facebook/mms-tts-eng"]
    whisper_base, whisper_small = by_repo["openai/whisper-base"], by_repo.get("openai/whisper-small")
    if not whisper_small:
        print("NOTE: whisper-small not installed yet — its run will be skipped; re-run later.", flush=True)

    # 1. Synthesise prompts -> WAVs
    print("\n== Playground TTS trials ==", flush=True)
    cases = []
    for sid, text, lang, dialect in PROMPTS:
        mid = mms_ar if lang == "ar" else mms_en
        wav = c.tts_trial(mid, text, lang, dialect)
        p = WORK / f"{sid}.wav"
        p.write_bytes(wav)
        cases.append((sid, text, lang, dialect, f"audio/{sid}.wav"))
        print(f"  saved {p} ({len(wav)} bytes)", flush=True)

    # 2. Build + upload STT dataset from those WAVs
    print("\n== STT dataset from synthesised audio ==", flush=True)
    manifest = []
    for sid, text, lang, dialect, path in cases:
        manifest.append({"sample_id": sid, "task": "stt", "case_type": "speech",
                         "reference_text": text, "language": lang, "dialect": dialect,
                         "condition": "clean", "audio_path": path})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in manifest))
        z.writestr("dataset.json", json.dumps({"required_dialects": ["Egyptian", "MSA", "English"],
                                               "source": "MMS TTS synthesis, evaluated by Whisper"}))
        for sid, *_ in cases:
            z.write(WORK / f"{sid}.wav", f"audio/{sid}.wav")
    stt_dataset = c.upload_dataset("Live MMS + Whisper evaluation", "stt", buf.getvalue())

    # English-only dataset for Wav2Vec2 (English-only model)
    en_cases = [cs for cs in cases if cs[2] == "en"]
    en_manifest = [{"sample_id": sid, "task": "stt", "case_type": "speech",
                    "reference_text": text, "language": lang, "dialect": dialect,
                    "condition": "clean", "audio_path": path}
                   for sid, text, lang, dialect, path in en_cases]
    en_buf = io.BytesIO()
    with zipfile.ZipFile(en_buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in en_manifest))
        z.writestr("dataset.json", json.dumps({"source": "MMS-English synthesis, evaluated by Wav2Vec2"}))
        for sid, *_ in en_cases:
            z.write(WORK / f"{sid}.wav", f"audio/{sid}.wav")
    en_dataset = c.upload_dataset("Live MMS English + Wav2Vec2 evaluation", "stt", en_buf.getvalue())

    report = {"prompts": PROMPTS, "runs": {}}

    # 3. STT runs
    stt_models = [("whisper-base", whisper_base)]
    if whisper_small:
        stt_models.insert(0, ("whisper-small", whisper_small))
    for label, mid in stt_models:
        rid = c.plan_and_run(stt_dataset, mid, f"STT-{label}")
        run = c.wait_run(rid)
        report["runs"][f"stt-{label}"] = run
        print(json.dumps({k: run.get(k) for k in ("state", "summary", "metrics", "aggregate") if k in run},
                         ensure_ascii=False, indent=2), flush=True)

    # 3b. Wav2Vec2 on English-only audio
    wav2vec = by_repo.get("facebook/wav2vec2-base-960h")
    if wav2vec:
        rid = c.plan_and_run(en_dataset, wav2vec, "STT-wav2vec2-en")
        run = c.wait_run(rid)
        report["runs"]["stt-wav2vec2-en"] = run
        print(json.dumps({k: run.get(k) for k in ("state", "summary", "metrics", "aggregate") if k in run},
                         ensure_ascii=False, indent=2), flush=True)

    # 4. TTS runs on demo datasets, verified by Whisper-base
    for label, ds, mid in [("tts-ar-mms", ARABIC_TTS_DATASET, mms_ar),
                            ("tts-en-mms", ENGLISH_TTS_DATASET, mms_en)]:
        rid = c.plan_and_run(ds, mid, f"TTS-{label}", verifier=whisper_base)
        run = c.wait_run(rid)
        report["runs"][f"tts-{label}"] = run
        print(json.dumps({k: run.get(k) for k in ("state", "summary", "metrics", "aggregate") if k in run},
                         ensure_ascii=False, indent=2), flush=True)

    out = Path(__file__).parent / "eval_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nreport saved to {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
