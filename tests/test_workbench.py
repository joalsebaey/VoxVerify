import hashlib
import io
import json
import os
import random
import secrets
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from voxverify import api, datasets, db, media, reports, runs, scoring

ROOT = Path(__file__).resolve().parents[1]
P = "/api/v1/projects/speech-lab"


class Workbench(unittest.TestCase):
    def test_local_checkpoint_pin_detects_modified_files(self):
        from voxverify.models import load_hf, snapshot_fingerprint
        model_dir = Path(self.temp.name)/"snapshot"
        model_dir.mkdir()
        weights = model_dir/"model.safetensors"
        weights.write_bytes(b"contract fixture")
        first = snapshot_fingerprint(model_dir)
        (model_dir/"tokenizer.json").write_text("{}")
        revised = snapshot_fingerprint(model_dir)
        self.assertNotEqual(first, revised)
        weights.write_bytes(b"new contract fixture")
        with self.assertRaisesRegex(ValueError, "approved fingerprint"):
            load_hf("hf-whisper", str(model_dir), "v1", "cpu", revised)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {"VX_HOME": self.temp.name, "VX_MODELS_FILE": "",
                         "VX_SQLSERVER_DSN": "", "VX_S3_BUCKET": "", "VX_COOKIE_SECURE": "0", "VX_OIDC_ISSUER": ""})
        env.start()
        self.addCleanup(env.stop)
        db.init_db()
        self.pw = secrets.token_urlsafe(16)
        self.admin = db.create_user("tester-lead", self.pw, operator=True)
        self.uid = db.create_user("listener", self.pw, "reviewer")
        self.viewer = db.create_user("reader", self.pw, "viewer")
        with api.login_lock:
            api.login_attempts.clear()
        self.c = self.login("tester-lead")

    def login(self, name):
        c = TestClient(api.app)
        self.addCleanup(c.close)
        r = c.post("/api/auth/login", json={"username": name, "password": self.pw})
        self.assertEqual(200, r.status_code, r.text)
        c.headers.update({"X-CSRF-Token": r.json()["csrf"]})
        return c

    def upload(self, task):
        file = ROOT/"examples"/(task+".zip")
        r = self.c.post(P+"/datasets", data={"name": task, "task": task},
                        files={"file": (file.name, file.read_bytes(), "application/zip")})
        self.assertEqual(201, r.status_code, r.text)
        return r.json()["id"]

    def queue(self, ds, model, policy=None, verifier=None):
        p = self.c.post(P+"/plans", json={"dataset": ds, "model_id": model,
                        "policy": policy, "verifier": verifier})
        self.assertEqual(201, p.status_code, p.text)
        p = p.json()
        key = db.new_id()
        body = {"plan_id": p["id"], "plan_hash": p["hash"]}
        r = self.c.post(P+"/runs", json=body, headers={"Idempotency-Key": key})
        self.assertEqual(202, r.status_code, r.text)
        return r.json()["id"], p, key

    def drain(self, rid):
        while runs.step():
            pass
        d = self.c.get(P+"/runs/"+rid)
        self.assertEqual(200, d.status_code, d.text)
        return d.json()

    def test_arabic_metrics_and_bitdistance(self):
        self.assertEqual(scoring.norm("عَـلَم ٠١٥"), "علم 015")

        def simple(a, b):
            p = list(range(len(b)+1))
            for i, x in enumerate(a, 1):
                q = [i]
                for j, y in enumerate(b, 1):
                    q.append(min(p[j-1]+(x != y), p[j]+1, q[-1]+1))
                p = q
            return p[-1]
        rand = random.Random(12)
        for i in range(100):
            a = "".join(rand.choices("ابa", k=rand.randrange(9)))
            b = "".join(rand.choices("ابa", k=rand.randrange(9)))
            self.assertEqual(simple(a, b), scoring.distance(a, b))
        rs = [{"state": "SUCCEEDED", "result": scoring.lexical({"case_type": "speech", "reference_text": r}, h)} for r, h in [
            ("a b c d", "a x c d"), ("a b", "a")]]
        self.assertAlmostEqual(scoring.aggregate(rs)["normalized"]["wer"], 2/6)
        self.assertGreater(scoring.track("a", "b c d")["wer"], 1)

    def test_full_stt_comparison_and_exports(self):
        ds = self.upload("stt")
        first, p, key = self.queue(ds, "stored-stt", {"block_critical": True})
        d = self.drain(first)
        self.assertEqual((d["state"], d["policy"], d["summary"]["critical_errors"]), ("COMPLETE", "FAIL", 3))
        self.assertEqual(d["summary"]["false_speech_rate"], 1)
        second, _, _ = self.queue(ds, "candidate-stt", {"max_wer": 0})
        d2 = self.drain(second)
        self.assertEqual(d2["policy"], "PASS")
        out = self.c.post(P+"/comparisons", json={"baseline": first, "candidate": second}).json()
        self.assertEqual(out["paired"], 8)
        self.assertLess(out["wer_delta"], 0)
        dup = self.c.post(P+"/runs", json={"plan_id": p["id"],
                          "plan_hash": p["hash"]}, headers={"Idempotency-Key": key})
        self.assertEqual(dup.json()["id"], first)
        resp = self.c.get(P+"/runs/"+first+"/export")
        self.assertEqual(resp.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            checks = json.loads(z.read("checksums.json"))
            for n, h in checks.items():
                self.assertEqual(hashlib.sha256(z.read(n)).hexdigest(), h)
            book = load_workbook(io.BytesIO(z.read("evaluation_report.xlsx")))
            self.assertEqual(book["Cases"].max_row, 9)
            self.assertEqual(len(json.loads(z.read("case_evidence.json"))), 8)
        red = self.c.get(P+"/runs/"+first+"/export?profile=redacted").json()
        self.assertNotIn("reference", str(red))
        self.assertNotIn("EG-002", str(red))
        decision = self.c.post(
            P+"/decisions", json={"run_id": first, "snapshot": d["snapshot_id"], "disposition": "approve", "reason": "Approved engineering fixture exception"})
        self.assertEqual(decision.status_code, 201)
        viewer = self.login("reader")
        self.assertEqual(viewer.get(P+"/runs/"+first).status_code, 403)
        self.assertEqual(viewer.get(P+"/publications").json()[0]["policy"], "FAIL")

    def test_blind_review_and_audio(self):
        ds = self.upload("tts")
        rid, _, _ = self.queue(ds, "stored-tts", {"min_raters": 1})
        d = self.drain(rid)
        self.assertEqual(d["state"], "COMPLETE")
        self.assertEqual(d["policy"], "INCONCLUSIVE")
        self.assertEqual(self.c.post(
            P+"/panels", json={"run_id": rid, "reviewer_id": self.uid}).json()["assigned"], 3)
        listener = self.login("listener")
        self.assertEqual(listener.get(P+"/runs").status_code, 403)
        for x in listener.get(P+"/assignments").json():
            url = P+"/assignments/"+x["id"]
            item = listener.get(url).json()
            self.assertNotIn("reference_text", item)
            self.assertNotIn("model", str(item))
            response = listener.get(item["media"], headers={"Range": "bytes=0-43"})
            self.assertEqual((response.status_code, len(response.content)), (206, 44))
            self.assertEqual(response.content[:4], b"RIFF")
            self.assertEqual(listener.post(url+"/ratings", json={"intelligibility": 4}).status_code, 200)
            self.assertIn("reference_text", listener.get(url).json())
            self.assertEqual(listener.post(
                url+"/ratings", json={"naturalness": 3, "pronunciation": 4, "dialect_fidelity": 5}).status_code, 200)
            self.assertEqual(listener.post(url+"/ratings", json={"intelligibility": 4}).status_code, 409)
        after = self.c.get(P+"/runs/"+rid).json()
        self.assertEqual(after["reviews"]["means"]["naturalness"], 3)
        self.assertEqual(after["policy"], "PASS")
        self.assertNotEqual(after["snapshot_id"], d["snapshot_id"])

    def test_unjudgeable_clips_do_not_satisfy_listener_gate(self):
        ds = self.upload("tts")
        rid, _, _ = self.queue(ds, "stored-tts", {"min_raters": 1})
        self.drain(rid)
        self.c.post(P+"/panels", json={"run_id": rid, "reviewer_id": self.uid}).raise_for_status()
        listener = self.login("listener")
        for item in listener.get(P+"/assignments").json():
            url = P+"/assignments/"+item["id"]+"/ratings"
            listener.post(url, json={"intelligibility": None}).raise_for_status()
            listener.post(url, json={"naturalness": 4, "pronunciation": None,
                          "dialect_fidelity": None}).raise_for_status()
        detail = self.c.get(P+"/runs/"+rid).json()
        self.assertEqual(detail["reviews"]["complete"], 3)
        self.assertEqual(detail["reviews"]["means"]["naturalness"], 4)
        self.assertIsNone(detail["reviews"]["means"]["intelligibility"])
        self.assertEqual(detail["policy"], "INCONCLUSIVE")

    def test_live_cpu_tts(self):
        ds = self.upload("tts")
        rid, _, _ = self.queue(ds, "flite-en")
        data = self.drain(rid)
        self.assertEqual(data["state"], "COMPLETE")
        self.assertGreater(data["summary"]["output_seconds"], 1)
        self.assertTrue(all(x["result"]["rtf"] > 0 for x in data["rows"]))
        stored, _, _ = self.queue(ds, "stored-tts")
        self.drain(stored)
        comparison = self.c.post(P+"/comparisons", json={"baseline": stored, "candidate": rid}).json()
        self.assertEqual((comparison["task"], comparison["paired"]), ("tts", 3))
        self.assertAlmostEqual(comparison["baseline_paired"]["tts"]["mean_duration_s"],
                               comparison["candidate_paired"]["tts"]["mean_duration_s"], places=3)

    def test_cancel_resume_and_race(self):
        ds = self.upload("stt")
        rid, p, key = self.queue(ds, "stored-stt")
        runs.step()
        self.assertEqual(self.c.post(P+"/runs/"+rid+"/cancel").json()["state"], "CANCELLED")
        with ThreadPoolExecutor(2) as pool:
            calls = list(pool.map(lambda i: runs.submit(
                "speech-lab", self.admin, p["id"], "same", p["hash"], rid), range(2)))
        self.assertEqual(calls[0], calls[1])
        d = self.drain(calls[0])
        self.assertEqual(d["summary"]["succeeded"], 8)
        self.assertEqual(d["parent"], rid)
        with db.transaction() as c:
            r = c.one("SELECT COUNT(*) AS n FROM vv_jobs WHERE run_id=? AND generation=0", (calls[0],))
        self.assertEqual(r["n"], 1)

    def test_invalid_inputs_isolation_and_csrf(self):
        self.assertEqual(TestClient(api.app).get(P+"/runs").status_code, 401)
        self.assertEqual(self.c.get("/api/v1/projects/other/runs").status_code, 404)
        f = ROOT/"examples/stt.zip"
        r = self.c.post(P+"/datasets", data={"name": "bad", "task": "stt"},
                        files={"file": ("x.jsonl", b'{"sample_id":"x","reference_text":"ok"}')})
        self.assertEqual(r.status_code, 422)
        del self.c.headers["X-CSRF-Token"]
        self.assertEqual(self.c.post(P+"/plans", json={"dataset": "x", "model_id": "x"}).status_code, 403)

    def test_registered_rest_and_control(self):
        fixture = zipfile.ZipFile(ROOT/"examples"/"tts.zip")
        audio = fixture.read("audio/synthesis-1.wav")
        fixture.close()

        class Endpoint(BaseHTTPRequestHandler):
            def do_POST(s):
                payload = s.rfile.read(int(s.headers["Content-Length"]))
                s.send_response(200)
                voice = s.path == "/synth"
                s.send_header("Content-Type", "audio/wav" if voice else "application/json")
                s.end_headers()
                s.wfile.write(audio if voice else json.dumps({"text": "صوت"}).encode())

            def log_message(s, *args): pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        cfg = Path(self.temp.name)/"models.json"
        url = "http://127.0.0.1:"+str(server.server_port)
        cfg.write_text(json.dumps({k: {"name": k, "kind": "rest", "revision": "1", "task": task, "url": url+path}
                       for k, task, path in [("api-speech", "stt", "/stt"), ("api-voice", "tts", "/synth")]}))
        os.environ["VX_MODELS_FILE"] = str(cfg)
        ds = self.upload("tts")
        self.assertEqual(self.c.post(
            P+"/plans", json={"dataset": ds, "model_id": "api-voice"}).status_code, 422)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("dataset.json", json.dumps({"allowed_models": ["api-voice", "api-speech"]}))
            z.writestr("manifest.jsonl", json.dumps(
                {"sample_id": "one", "task": "tts", "reference_text": "صوت", "reference_audio_path": "test.wav"}))
            z.writestr("test.wav", audio)
        ds = datasets.ingest("speech-lab", self.admin, "REST transport fixture",
                             "tts", "in.zip", buf.getvalue())
        rid, _, _ = self.queue(ds, "api-voice", verifier="api-speech")
        d = self.drain(rid)
        self.assertEqual(d["state"], "COMPLETE")
        self.assertEqual(d["rows"][0]["result"]["human_control"]["normalized"]["wer"], 0)

    def test_stale_lease_and_unknown_provider(self):
        ds = self.upload("stt")
        rid, _, _ = self.queue(ds, "stored-stt")
        old = runs.claim()
        with db.transaction(True) as c:
            c.exec("UPDATE vv_jobs SET lease=0 WHERE run_id=? AND sample=?", (rid, old["sample"]))
        next_job = runs.claim()
        self.assertEqual(next_job["sample"], old["sample"])
        self.assertGreater(next_job["generation"], old["generation"])
        with db.transaction(True) as c:
            cfg = c.one("SELECT p.body,p.id FROM vv_plans p JOIN vv_runs r ON r.plan=p.id WHERE r.id=?", (rid,))
            p = json.loads(cfg["body"])
            p["remote"] = True
            c.exec("UPDATE vv_plans SET body=? WHERE id=?", (db.pack(p), cfg["id"]))
            c.exec("UPDATE vv_jobs SET lease=0 WHERE run_id=? AND sample=?", (rid, next_job["sample"]))
        runs.claim()
        with db.transaction() as c:
            self.assertEqual(c.one("SELECT state FROM vv_jobs WHERE run_id=? AND sample=?",
                             (rid, next_job["sample"]))["state"], "UNKNOWN_REMOTE")


if __name__ == "__main__":
    unittest.main()
