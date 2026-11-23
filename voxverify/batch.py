"""Evaluate a registered STT model using the same API as the web application."""
import json
import os
import secrets
import time
from urllib.parse import quote

import httpx


def arguments(parser):
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--project", default="speech-lab")
    parser.add_argument("--dataset", required=True, help="Dataset version ID")
    parser.add_argument("--model", required=True, help="Registered model ID")
    parser.add_argument("--fail-above", type=float, required=True, help="Maximum corpus WER as a fraction")
    parser.add_argument("--timeout", type=int, default=3600)


def evaluate(client, args):
    base = "/api/v1/projects/"+quote(args.project, safe="")
    p = client.post(base+"/plans", json={"dataset": args.dataset, "model_id": args.model})
    p.raise_for_status()
    plan = p.json()
    if plan["task"] != "stt":
        raise ValueError("WER gate requires an STT dataset")
    r = client.post(
        base+"/runs", json={"plan_id": plan["id"], "plan_hash": plan["hash"]}, headers={"Idempotency-Key": secrets.token_hex(16)})
    r.raise_for_status()
    rid = r.json()["id"]
    deadline = time.monotonic()+args.timeout
    while time.monotonic() < deadline:
        result = client.get(base+"/runs/"+rid, params={"limit": 1})
        result.raise_for_status()
        d = result.json()
        if d["state"] in {"COMPLETE", "PARTIAL", "CANCELLED", "FAILED"}:
            wer = d["summary"]["normalized"]["wer"]
            return (2 if d["state"] != "COMPLETE" or wer is None else int(wer > args.fail_above),
                    {"run": rid, "state": d["state"], "wer": wer, "threshold": args.fail_above, "plan_hash": plan["hash"]})
        time.sleep(1)
    return 2, {"run": rid, "state": "WAIT_TIMEOUT"}


def main(args):
    target = httpx.URL(args.url)
    if target.scheme != "https" and not (target.scheme == "http" and target.host in ("127.0.0.1", "localhost", "::1")):
        raise ValueError("Use HTTPS or local HTTP")
    if not 0 <= args.fail_above <= 10 or args.timeout <= 0:
        raise ValueError("Invalid WER threshold or wait timeout")
    if not os.getenv("VX_CI_USER") or not os.getenv("VX_CI_PASSWORD"):
        raise ValueError("Set VX_CI_USER and VX_CI_PASSWORD")
    with httpx.Client(base_url=args.url, timeout=60, follow_redirects=False) as client:
        login = client.post("/api/auth/login",
                            json={"username": os.environ["VX_CI_USER"], "password": os.environ["VX_CI_PASSWORD"]})
        login.raise_for_status()
        client.headers["X-CSRF-Token"] = login.json()["csrf"]
        try:
            status, summary = evaluate(client, args)
            print(json.dumps(summary))
        finally:
            client.post("/api/auth/logout", json={})
    return status
