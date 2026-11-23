#!/usr/bin/env python3
"""Load / concurrency probe for a running VoxVerify API.

Stdlib-only, so it runs in the same venv as the app with no extra
dependencies. It exercises the read path that a tester team actually
hits — /health plus the authenticated datasets / runs listings — and
reports latency, time-to-first-byte (TTFB), throughput and error rate
per phase.

Phases mirror the concurrency plan used for RAG / AI-service testing:
a ramp-up in increments, a short spike, then a recovery phase at the
starting concurrency to show whether error rate and latency come back
down after the spike.

Usage (server already running, e.g. ./start-voxverify.sh):
    VX_LOAD_PASSWORD='...' python scripts/load_test.py \
        --base-url http://127.0.0.1:8080 \
        --username admin --project speech-lab \
        --ramp-seconds 60 --step 10 --max-concurrency 30 \
        --spike-concurrency 10 --spike-seconds 10 \
        --step-seconds 10 --out load-report.json

Exit codes: 0 = error rate at or below --fail-above, 1 = above it,
2 = no successful request at all.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import http.cookiejar
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile, q in [0, 100]. None for empty input."""
    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil(q / 100 * len(ordered))
    return ordered[max(0, min(len(ordered) - 1, rank - 1))]


def phase_plan(ramp_seconds: float, step: int, max_concurrency: int,
               spike_concurrency: int, spike_seconds: float,
               step_seconds: float) -> list[dict]:
    """Build the ramp / spike / recovery phases.

    Ramp: concurrency starts at ``step`` and grows by ``step`` until
    ``max_concurrency``; the total ramp time is split evenly across
    the steps. Spike: ``spike_concurrency`` for ``spike_seconds``.
    Recovery: back to ``step`` for one ``step_seconds`` window.
    """
    if step < 1 or max_concurrency < step:
        raise ValueError("max-concurrency must be >= step and step >= 1")
    levels = list(range(step, max_concurrency + 1, step))
    if levels[-1] != max_concurrency:
        levels.append(max_concurrency)
    per_step = ramp_seconds / len(levels) if levels else 0
    phases = [
        {"name": f"ramp-{level}", "concurrency": level, "seconds": per_step}
        for level in levels
    ]
    phases.append({"name": "spike", "concurrency": spike_concurrency,
                   "seconds": spike_seconds})
    phases.append({"name": "recovery", "concurrency": step,
                   "seconds": step_seconds})
    return phases


def summarize(results: list[dict]) -> dict:
    """Aggregate one phase's (or the whole run's) request records."""
    total = len(results)
    ok = [r for r in results if r.get("status") == 200]
    lat = [r["latency_s"] for r in ok]
    ttfb = [r["ttfb_s"] for r in ok if r.get("ttfb_s") is not None]
    return {
        "requests": total,
        "ok": len(ok),
        "errors": total - len(ok),
        "error_rate": (total - len(ok)) / total if total else 1.0,
        "latency_s": {
            "mean": statistics.mean(lat) if lat else None,
            "p50": percentile(lat, 50),
            "p95": percentile(lat, 95),
            "p99": percentile(lat, 99),
            "max": max(lat) if lat else None,
        },
        "ttfb_s": {
            "mean": statistics.mean(ttfb) if ttfb else None,
            "p50": percentile(ttfb, 50),
            "p95": percentile(ttfb, 95),
        },
    }


class Client:
    """Cookie-based client for the VoxVerify API."""

    def __init__(self, base_url: str, username: str, password: str, project: str):
        self.base = base_url.rstrip("/")
        self.project = project
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = ""
        if username and password:
            self.login(username, password)

    def login(self, username: str, password: str) -> None:
        req = urllib.request.Request(
            f"{self.base}/api/auth/login",
            data=json.dumps({"username": username, "password": password}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with self.opener.open(req, timeout=30) as resp:
            self.csrf = json.loads(resp.read()).get("csrf", "")

    def get(self, path: str) -> dict:
        """One GET, returning status, latency and TTFB."""
        start = time.monotonic()
        req = urllib.request.Request(
            f"{self.base}{path}",
            headers={"X-CSRF-Token": self.csrf} if self.csrf else {})
        try:
            with self.opener.open(req, timeout=30) as resp:
                ttfb = time.monotonic() - start
                resp.read()
                return {"status": resp.status, "latency_s": time.monotonic() - start,
                        "ttfb_s": ttfb, "path": path}
        except urllib.error.HTTPError as exc:
            return {"status": exc.code, "latency_s": time.monotonic() - start,
                    "ttfb_s": None, "path": path}
        except Exception as exc:  # timeout / connection error
            return {"status": 0, "latency_s": time.monotonic() - start,
                    "ttfb_s": None, "path": path, "error": str(exc)}


def run_phase(client: Client, phase: dict, paths: list[str]) -> list[dict]:
    """Fire requests for ``phase['seconds']`` at ``phase['concurrency']`` workers."""
    deadline = time.monotonic() + phase["seconds"]
    results: list[dict] = []
    counter = 0
    with concurrent.futures.ThreadPoolExecutor(
            max_workers=phase["concurrency"]) as pool:
        futures = set()
        while time.monotonic() < deadline or futures:
            while len(futures) < phase["concurrency"] and time.monotonic() < deadline:
                path = paths[counter % len(paths)]
                counter += 1
                futures.add(pool.submit(client.get, path))
            done, futures = concurrent.futures.wait(
                futures, timeout=0.1,
                return_when=concurrent.futures.FIRST_COMPLETED)
            results.extend(f.result() for f in done)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default=os.environ.get("VX_LOAD_PASSWORD", ""))
    parser.add_argument("--project", default="speech-lab")
    parser.add_argument("--ramp-seconds", type=float, default=60)
    parser.add_argument("--step", type=int, default=10)
    parser.add_argument("--max-concurrency", type=int, default=30)
    parser.add_argument("--spike-concurrency", type=int, default=10)
    parser.add_argument("--spike-seconds", type=float, default=10)
    parser.add_argument("--step-seconds", type=float, default=10)
    parser.add_argument("--fail-above", type=float, default=0.05,
                        help="max tolerated error rate (default 0.05)")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    try:
        phases = phase_plan(args.ramp_seconds, args.step, args.max_concurrency,
                            args.spike_concurrency, args.spike_seconds,
                            args.step_seconds)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    client = Client(args.base_url, args.username, args.password, args.project)
    paths = ["/health",
             f"/api/v1/projects/{args.project}/datasets",
             f"/api/v1/projects/{args.project}/runs"]
    report: dict = {"base_url": args.base_url, "project": args.project,
                    "phases": []}
    all_results: list[dict] = []
    for phase in phases:
        started = time.monotonic()
        results = run_phase(client, phase, paths)
        elapsed = time.monotonic() - started
        summary = summarize(results)
        summary["name"] = phase["name"]
        summary["concurrency"] = phase["concurrency"]
        summary["duration_s"] = round(elapsed, 2)
        summary["throughput_req_s"] = round(len(results) / elapsed, 2) if elapsed else 0
        report["phases"].append(summary)
        all_results.extend(results)
        lat = summary["latency_s"]
        print(f"{phase['name']:>12} conc={phase['concurrency']:>3} "
              f"req={summary['requests']:>4} err={summary['error_rate']:.1%} "
              f"p50={lat['p50']:.3f}s p95={lat['p95']:.3f}s "
              f"throughput={summary['throughput_req_s']}/s", flush=True)

    report["overall"] = summarize(all_results)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"report written to {args.out}")
    overall = report["overall"]
    print(f"overall: {overall['requests']} requests, "
          f"error rate {overall['error_rate']:.1%}, "
          f"p95 latency {overall['latency_s']['p95']}s")
    if not overall["ok"]:
        return 2
    return 0 if overall["error_rate"] <= args.fail_above else 1


if __name__ == "__main__":
    raise SystemExit(main())
