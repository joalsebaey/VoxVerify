#!/usr/bin/env python3
"""Install VoxVerify Hub models one at a time via the running API.

Usage:
    VX_BOOTSTRAP_PASSWORD='...' python install_models.py
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error

BASE = os.environ.get("VX_BASE_URL", "http://127.0.0.1:8080")
PROJECT = "speech-lab"
USERNAME = "admin"
PASSWORD = os.environ.get("VX_BOOTSTRAP_PASSWORD")
if not PASSWORD:
    raise SystemExit("Set VX_BOOTSTRAP_PASSWORD to the admin password printed on first run (see README).")

MODELS = [
    ("tts", "facebook/mms-tts-ara"),
    ("tts", "facebook/mms-tts-eng"),
    ("stt", "openai/whisper-base"),
    ("stt", "facebook/wav2vec2-base-960h"),
    ("stt", "openai/whisper-small"),
]


class Client:
    def __init__(self):
        self.cookies = {}
        self.csrf = ""
        self.login()

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        r = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                self._store_cookies(resp)
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def _store_cookies(self, resp):
        for h in resp.headers.get_all("Set-Cookie") or []:
            kv = h.split(";")[0]
            if "=" in kv:
                k, v = kv.split("=", 1)
                self.cookies[k.strip()] = v.strip()

    def login(self):
        status, data = self.req("POST", "/api/auth/login",
                                {"username": USERNAME, "password": PASSWORD})
        if status != 200:
            raise SystemExit(f"login failed {status}: {data}")
        self.csrf = data.get("csrf", "")
        print(f"logged in as {USERNAME}, csrf={self.csrf[:8]}...", flush=True)


def install(client, task, repo):
    print(f"\n=== {repo} ({task}) ===", flush=True)
    status, data = client.req("POST", f"/api/v1/projects/{PROJECT}/model-hub/job",
                              {"task": task, "repo": repo})
    print(f"start: {status} {data}", flush=True)
    if status not in (200, 202):
        return False
    deadline = time.time() + 25 * 60
    last = ""
    while time.time() < deadline:
        time.sleep(10)
        status, data = client.req("GET", f"/api/v1/projects/{PROJECT}/model-hub/job?task={task}")
        stage = data.get("stage", "?")
        prog = f"{stage} {data.get('downloaded', 0)}/{data.get('total', 0)} bytes file={data.get('file','')}"
        if prog != last:
            print(prog, flush=True)
            last = prog
        if stage == "ready":
            print(f"READY model_id={data.get('model_id')}", flush=True)
            return True
        if stage == "failed":
            print(f"FAILED error={data.get('error')}", flush=True)
            return False
    print("TIMEOUT", flush=True)
    return False


def main():
    client = Client()
    results = {}
    for task, repo in MODELS:
        results[repo] = install(client, task, repo)
    print("\n=== SUMMARY ===", flush=True)
    for repo, ok in results.items():
        print(f"{'OK  ' if ok else 'FAIL'} {repo}", flush=True)
    status, models = client.req("GET", f"/api/v1/projects/{PROJECT}/models")
    print("models now:", [(m["id"], m.get("name"), m.get("task"), m.get("languages")) for m in models], flush=True)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
