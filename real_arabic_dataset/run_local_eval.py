#!/usr/bin/env python3
"""Run the real-recorded Arabic dataset against a Whisper model in a
local VoxVerify server (CPU or GPU) and print per-case + overall WER.

Usage (from this folder, server running on http://127.0.0.1:8080):
    python run_local_eval.py --model openai/whisper-medium
    python run_local_eval.py --model openai/whisper-small --base-url http://127.0.0.1:8080
The model must already be installed in the server (Playground -> Hub,
or scripts/install_models.py). Login defaults to the demo admin;
override with --username / --password (or VX_PASSWORD env var).
"""
import argparse, http.cookiejar, io, json, sys, time, urllib.error, urllib.request, zipfile
from pathlib import Path

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="openai/whisper-medium")
    ap.add_argument("--base-url", default="http://127.0.0.1:8080")
    ap.add_argument("--project", default="speech-lab")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default=None)
    ap.add_argument("--title", default=None)
    a = ap.parse_args()
    import os
    pw = a.password or os.environ.get("VX_PASSWORD")
    if not pw:
        raise SystemExit("Pass --password or set VX_PASSWORD to your admin password.")
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    def req(method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(a.base_url + path, data=data,
            headers={"Content-Type": "application/json", **(headers or {})}, method=method)
        with op.open(r, timeout=120) as resp:
            return resp.status, json.load(resp)
    _, login = req("POST", "/api/auth/login", {"username": a.username, "password": pw})
    csrf = login["csrf"]
    print("logged in as", a.username)
    _, models = req("GET", f"/api/v1/projects/{a.project}/models")
    mid = next((m["id"] for m in models if m["name"] == a.model), None)
    if not mid:
        print("model not installed:", a.model, "| installed:", [m["name"] for m in models])
        return 1
    # upload dataset
    here = Path(__file__).parent
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(here/"dataset"/"manifest.jsonl", "manifest.jsonl")
        z.write(here/"dataset"/"dataset.json", "dataset.json")
        for w in sorted((here/"dataset").glob("*.wav")):
            z.write(w, f"audio/{w.name}")
    boundary = "----dataset"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\nReal-recorded Arabic (FLEURS + MASC)\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"task\"\r\n\r\nstt\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"dataset.zip\"\r\n"
            f"Content-Type: application/zip\r\n\r\n").encode() + buf.getvalue() + f"\r\n--{boundary}--\r\n".encode()
    r = urllib.request.Request(a.base_url + f"/api/v1/projects/{a.project}/datasets",
        data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "X-CSRF-Token": csrf}, method="POST")
    try:
        with op.open(r, timeout=120) as resp: ds = json.load(resp)
    except urllib.error.HTTPError as e:
        print("dataset upload failed:", e.code, e.read().decode()[:300]); return 1
    print("dataset:", ds.get("id"), ds.get("name"))
    _, plan = req("POST", f"/api/v1/projects/{a.project}/plans",
                  {"dataset": ds["id"], "model_id": mid, "verifier": None,
                   "title": a.title or f"Real Arabic — {a.model}"},
                  {"X-CSRF-Token": csrf})
    _, run = req("POST", f"/api/v1/projects/{a.project}/runs",
                 {"plan_id": plan["id"], "plan_hash": plan["hash"]},
                 {"X-CSRF-Token": csrf, "Idempotency-Key": f"local-{int(time.time())}"})
    rid = run["id"]
    print("run:", rid, "- waiting (Whisper-medium on CPU takes ~10-15 min for 18 clips; on GPU ~2 min)...")
    while True:
        time.sleep(10)
        _, run = req("GET", f"/api/v1/projects/{a.project}/runs/{rid}?limit=20")
        if run.get("state") in ("COMPLETE", "FAILED", "PARTIAL"):
            break
    print("state:", run.get("state"))
    s = run.get("summary", {})
    print(f"overall standard WER: {s.get('standard', {}).get('wer')}  CER: {s.get('standard', {}).get('cer')}  "
          f"exact match: {s.get('exact_match')}  ({s.get('succeeded')}/{s.get('planned')} cases)")
    for row in run.get("rows", []):
        res = row.get("result") or {}
        print(f"  {row['sample']}: WER={(res.get('normalized') or {}).get('wer')}  "
              f"pred={res.get('prediction','').strip()[:80]!r}  {res.get('elapsed_s'):.1f}s")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
