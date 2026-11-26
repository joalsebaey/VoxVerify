import io
import json
import os
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
import numpy as np
from fastapi.testclient import TestClient
from voxverify import api, db, managed, media, models, runs, studio

P = "/api/v1/projects/speech-lab"


class Studio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        env = patch.dict(os.environ, {"VX_HOME": tmp.name, "VX_MODELS_FILE": "", "VX_METRICS_FILE": "",
                         "VX_S3_BUCKET": "", "VX_SQLSERVER_DSN": "", "VX_MODEL_HOSTS": "", "VX_MODELS_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        db.init_db()
        pw = secrets.token_urlsafe(16)
        self.users = {}
        with api.login_lock:
            api.login_attempts.clear()
        for name, role in (("admin", "lead"), ("qa", "tester"), ("ear", "reviewer")):
            self.users[name] = db.create_user(name, pw, role=role, operator=name == "admin")
            client = TestClient(api.app)
            self.addCleanup(client.close)
            r = client.post("/api/auth/login", json={"username": name, "password": pw})
            r.raise_for_status()
            client.headers["X-CSRF-Token"] = r.json()["csrf"]
            setattr(self, name, client)
        self.wav = media.wav(np.tile(np.array([.2, 0, -.2, 0], np.float32), 4000))
        wav = self.wav

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(h):
                h.rfile.read(int(h.headers["Content-Length"]))
                h.send_response(200)
                h.end_headers()
                h.wfile.write(wav if h.path ==
                              "/tts" else json.dumps({"text": "الأجرة ٥٠ جنيه"}, ensure_ascii=False).encode())
        server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.host = "127.0.0.1:"+str(server.server_port)
        os.environ["VX_MODEL_HOSTS"] = self.host

    def cfg(self, mid="asr", task="stt"):
        return dict(id=mid, name=mid, kind="rest", task=task, languages=["ar", "en"], url="http://"+self.host+"/"+task)

    def register(self, mid="asr", task="stt"):
        r = self.admin.post(P+"/models/manage", json=self.cfg(mid, task))
        r.raise_for_status()
        return r.json()

    def test_model_registration_freezing_probe_and_isolation(self):
        cfg = self.cfg()
        self.assertEqual(self.qa.post(P+"/models/manage", json=cfg).status_code, 403)
        self.admin.post(P+"/models/probe", json=cfg).raise_for_status()
        self.assertEqual(self.register()["revision"], "1")
        self.assertEqual(self.admin.post(P+"/models/manage", json=cfg).status_code, 409)
        self.assertEqual(self.admin.post(P+"/models/manage",
                         json={**cfg, "previous": "1"}).json()["revision"], "2")
        self.assertNotIn("asr", models.registry("another"))
        self.assertEqual(self.qa.get(P+"/models/manage/asr").status_code, 403)
        self.assertNotIn("url", next(m for m in self.qa.get(P+"/models").json() if m["id"] == "asr"))
        self.assertEqual(self.admin.post(P+"/models/manage",
                         json={**self.cfg("x"), "token_env": "OTHER"}).status_code, 422)

    def test_destination_and_snapshot_boundaries(self):
        os.environ["VX_MODEL_HOSTS"] = "voice.test"
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.2", 443))]):
            with self.assertRaises(ValueError):
                managed.endpoint("https://voice.test/a")
        with self.assertRaises(ValueError):
            managed.endpoint("https://absent.test/a")
        root = self.path/"snap"
        root.mkdir()
        (root/"config.json").write_text("{}")
        cfg = dict(id="local", kind="hf-whisper", task="stt", name="ASR", relative="snap", languages=["ar"])
        self.admin.post(P+"/models/manage", json=cfg).raise_for_status()
        self.assertEqual(models.registry("speech-lab")["local"]
                         ["snapshot_sha256"], models.snapshot_fingerprint(root))
        with self.assertRaises(ValueError):
            managed.snapshot("../outside")
        (root/"linked").symlink_to(self.path/"x")
        with self.assertRaises(ValueError):
            managed.snapshot("snap")

    def test_transport_preserves_tls_identity_and_revalidates(self):
        os.environ["VX_MODEL_HOSTS"] = "voice.test"
        request = httpx.Request("POST", "https://voice.test/asr", content=b"")
        transport = managed.PinnedTransport()
        self.addCleanup(transport.close)
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("8.8.8.8", 443))]), patch.object(httpx.HTTPTransport, "handle_request", return_value=httpx.Response(200)) as send:
            transport.handle_request(request)
            pinned = send.call_args.args[0]
            self.assertEqual(pinned.url.host, "8.8.8.8")
            self.assertEqual(pinned.headers["Host"], "voice.test")
            self.assertEqual(pinned.extensions["sni_hostname"], "voice.test")
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]), patch.object(httpx.HTTPTransport, "handle_request") as send:
            with self.assertRaises(ValueError):
                transport.handle_request(request)
            send.assert_not_called()

    def test_stt_scores_save_expiry_and_batch(self):
        self.register()
        def call(consent): return self.qa.post(P+"/playground/stt", files={"file": ("x.wav", self.wav)}, data={
            "consent": consent, "model_id": "asr", "reference_text": "الأجرة ١٥ جنيه"})
        self.assertEqual(call("false").status_code, 422)
        r = call("true")
        r.raise_for_status()
        v = r.json()
        self.assertEqual(v["scores"]["critical"][0]["status"], "incorrect")
        self.assertGreater(v["rtf"], 0)
        self.assertEqual(self.admin.get(P+"/playground/audio/"+v["clip"]).status_code, 404)
        case = dict(sample_id="s1", clip=v["clip"], reference_text="الأجرة ١٥ جنيه")
        payload = dict(name="Trial", task="stt", cases=[case], allowed_models=["asr"])
        parent = self.qa.post(P+"/studio/datasets", json=payload).json()["id"]
        newer = self.qa.post(P+"/studio/datasets",
                             json={**payload, "parent": parent, "cases": [{**case, "sample_id": "s2"}]}).json()
        self.assertEqual(newer["cases"], 2)
        plan = self.qa.post(P+"/plans", json={"dataset": parent, "model_id": "asr"})
        plan.raise_for_status()
        with db.transaction(True) as c:
            c.exec("UPDATE vv_clips SET expires=0")
        self.assertEqual(self.qa.get(P+"/playground/audio/"+v["clip"]).status_code, 404)
        studio.last_cleanup = 0
        studio.cleanup()
        with db.transaction() as c:
            self.assertIsNone(c.one("SELECT id FROM vv_clips"))
            self.assertEqual(c.one("SELECT COUNT(*) AS n FROM vv_cases WHERE dataset=?", (parent,))["n"], 1)
        d = plan.json()
        rid = runs.submit("speech-lab", self.users["qa"], d["id"], "batch", d["hash"])
        runs.step()
        with db.transaction() as c:
            self.assertEqual(runs.details(c, "speech-lab", rid)["state"], "COMPLETE")

    def test_tts_returns_playable_clip_when_dnsmos_weights_are_missing(self):
        self.register("a", "tts")
        payload = dict(model_id="a", text="مرحبا", language="ar", dialect="Egyptian", consent=True)
        with patch.object(studio.dnsmos, "score", side_effect=FileNotFoundError("weights.npz")):
            response = self.qa.post(P+"/playground/tts", json=payload)
        response.raise_for_status()
        trial = response.json()
        self.assertIsNone(trial["dnsmos"])
        self.assertEqual(trial["dnsmos_reason"], "metric_weights_missing")
        audio = self.qa.get(P+"/playground/audio/"+trial["clip"])
        self.assertEqual(audio.status_code, 200)
        self.assertEqual(audio.content[:4], b"RIFF")

    def test_synthesis_verification_blind_vote_and_review(self):
        self.register("a", "tts")
        self.register("b", "tts")
        self.register()
        p = dict(model_id="a", text="الأجرة ١٥ جنيه", language="ar", dialect="Egyptian", consent=True)
        v = self.qa.post(P+"/playground/tts", json=p)
        v.raise_for_status()
        v = v.json()
        self.assertIsInstance(v["dnsmos"], float)
        self.assertEqual(self.qa.get(P+"/playground/audio/"+v["clip"]).content[:4], b"RIFF")
        self.assertEqual(self.qa.post(P+"/playground/" +
                         v["clip"]+"/verify?model_id=asr").json()["scores"]["critical"][0]["status"], "incorrect")
        b = self.admin.post(P+"/blind", json={**p, "second": "b", "assignee": "ear"})
        b.raise_for_status()
        key = b.json()["id"]
        self.assertEqual(set(self.ear.get(P+"/blind").json()[0]), {"id", "vote"})
        self.assertEqual(self.qa.get(P+"/blind/"+key+"/audio/A").status_code, 404)
        for side in "AB":
            self.assertEqual(self.ear.get(P+"/blind/"+key+"/audio/"+side).content[:4], b"RIFF")
        x = self.ear.post(P+"/blind/"+key+"/vote?choice=A")
        x.raise_for_status()
        self.assertEqual({v["id"] for v in x.json()["voices"]}, {"a", "b"})
        self.assertEqual(self.ear.post(P+"/blind/"+key+"/vote?choice=B").status_code, 409)
        self.assertEqual(len(self.qa.get(P+"/blind-results").json()), 1)

    def test_import_tool_tags_and_ci_gate(self):
        from voxverify import hf_import, diagnostics, batch
        from types import SimpleNamespace
        import zipfile
        f = self.path/"import.zip"
        self.assertEqual(hf_import.build([{"audio": {"bytes": self.wav}, "sentence": "الأجرة ١٥ جنيه", "client_id": "person-1",
                         "gender": "female"}], f, {"revision": "fixture"}, "audio", "sentence", "ar", "Egyptian", 1), 1)
        with zipfile.ZipFile(f) as z:
            row = json.loads(z.read("manifest.jsonl"))
            self.assertNotEqual(row["speaker_id"], "person-1")
        value = studio.compare_text("الأجرة ١٥ جنيه", "الأجرة ٥٠ جنيه")
        self.assertEqual(diagnostics.counts(
            [{"state": "SUCCEEDED", "case": row, "result": value}]), {"Numbers": 1})
        data = self.qa.post(P+"/datasets", data={"name": "ci", "task": "stt"}, files={"file": (
            "ci.csv", "sample_id,case_type,reference_text,prediction\nx,transcript_pair,أحمد,كتاب\n".encode())})
        data.raise_for_status()
        from threading import Event, Thread
        stop = Event()
        worker = Thread(target=runs.worker, args=(stop,))
        worker.start()
        try:
            status, out = batch.evaluate(self.qa, SimpleNamespace(
                project="speech-lab", dataset=data.json()["id"], model="stored-stt", fail_above=.15, timeout=15))
        finally:
            stop.set()
            worker.join()
        self.assertEqual((status, out["wer"]), (1, 1))
