import base64
import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from voxverify import api, datasets, db, imports, media, models, perceptual, profiles, runs, scoring, statistics, transport

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "speech-lab"
P = "/api/v1/projects/"+PROJECT


class Methods(unittest.TestCase):
    def test_four_reported_arabic_examples_and_protected_numbers(self):
        cfg = {"primary": "standard", "aliases": profiles.normalize_aliases()}
        pairs = [("أحمد راح إلى البيت", "احمد راح الى البيت"), ("مدرسة جميلة", "مدرسه جميله"),
                 ("مش عارف", "مش عارف."), ("افتح الـ Wi-Fi", "افتح الواي فاي")]
        expected = [(.5, 0, 0), (1, 1, 0), (.5, 0, 0)]
        for i, (a, b) in enumerate(pairs):
            out = scoring.lexical({"reference_text": a, "case_type": "transcript_pair"}, b, cfg)
            if i < 3:
                self.assertEqual(tuple(out[n]["wer"] for n in profiles.NAMES), expected[i])
            else:
                self.assertGreater(out["standard"]["wer"], 0)
                self.assertEqual(out["code_switch"]["wer"], 0)
        ref = "الأجرة ١٥ جنيه"
        shift = scoring.lexical({"case_type": "speech", "reference_text": ref, "risk_spans": [{"type": "amount", "start": 7, "end": 9}]},
                                "الأجرة ٥٠ جنيه", dict(cfg, primary="lenient"))
        self.assertEqual(shift["critical"][0]["status"], "incorrect")
        for mode in profiles.NAMES:
            for a, b in (("١٫٥", "١٥"), ("-١٥", "١٥"), ("٠٠١٢", "١٢"), ("مش موافق", "موافق")):
                self.assertNotEqual(profiles.normalize(a, mode), profiles.normalize(b, mode))
        opts = profiles.options({"standard": {"fold_ta_marbuta": True}})
        self.assertEqual(profiles.normalize("مدرسة", "standard", opts["standard"]), "مدرسه")
        with self.assertRaises(ValueError):
            profiles.normalize_aliases({"x": ["واي فاي"]})

    def test_bootstrap_clusters_and_matched_draws(self):
        cfg = statistics.settings({"seed": 3, "replicates": 1000})
        raw = [("a", "s1", 1, 1, 0, 1), ("b", "s1", 0, 3, 0, 3), ("c", "s2", 0, 2, 1, 2)]
        x = statistics.intervals(raw, cfg, True)
        self.assertEqual((x["estimate"], x["units"], x["cases"], x["unit"]), (0, 2, 3, "speaker"))
        self.assertEqual((x["low"], x["high"]), (-.25, .5))
        self.assertEqual(x, statistics.intervals(raw, cfg, True))
        self.assertIsNone(statistics.intervals(raw[:2], cfg, True)["low"])
        self.assertEqual(statistics.intervals([("x", None, 1, 2)], dict(
            cfg, unit="speaker"))["reason"], "missing_speaker_ids")
        self.assertEqual(statistics.intervals([], cfg)["reason"], "no_eligible_cases")

    def test_agreement_correlation_and_absent_ratings(self):
        tally = statistics.kappas({"a": {"x": 1, "y": 1}, "b": {"x": 3, "y": 3},
                                  "c": {"x": 5, "y": 5}, "d": {"x": 2}})
        self.assertEqual((tally["pairs"][0]["overlap"], tally["pairs"][0]["kappa"]), (3, 1))
        opposite = statistics.kappas({"a": {"x": 1, "y": 5}, "b": {"x": 5, "y": 1}})
        self.assertEqual(opposite["pairs"][0]["kappa"], -1)
        self.assertIsNone(statistics.kappas({"a": {"x": 1, "y": 1}, "b": {"x": 1, "y": 1}})["pairs"][0]["kappa"])
        separate = statistics.kappas({"a": {"a": 2}, "b": {"b": 4}})["pairs"][0]
        self.assertEqual((separate["overlap"], separate["kappa"]), (0, None))
        corr = statistics.association([(5, 1), (3, 2), (1, 5), (3, 2)])
        self.assertAlmostEqual(corr["spearman"], -1)
        self.assertEqual(statistics.association([(0, 1), (0, 2), (0, 3)])["reason"], "constant_scores")

    def test_embedding_and_speech_frame_formulas(self):
        self.assertAlmostEqual(perceptual.cosine([1, 1], [2, 2]), 1)
        self.assertAlmostEqual(perceptual.cosine([1, 0], [0, 1]), 0)
        self.assertAlmostEqual(perceptual.precision([[1, 0], [0, 1]], [[1, 0]]), .5)
        with self.assertRaises(perceptual.Unavailable):
            perceptual.cosine([0, 0], [1, 1])


class ReleaseFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = patch.dict(os.environ, {"VX_HOME": str(self.root), "VX_MODELS_FILE": "", "VX_METRICS_FILE": "",
                         "VX_S3_BUCKET": "", "VX_SQLSERVER_DSN": "", "VX_S3_IMPORTS": "{}", "VX_COOKIE_SECURE": "0", "VX_OIDC_ISSUER": ""})
        env.start()
        self.addCleanup(env.stop)
        db.init_db()
        self.pw = secrets.token_urlsafe(20)
        self.lead = db.create_user("lead", self.pw, operator=True)
        with api.login_lock:
            api.login_attempts.clear()
        self.c = self.client("lead")

    def client(self, name):
        c = TestClient(api.app)
        self.addCleanup(c.close)
        r = c.post("/api/auth/login", json={"username": name, "password": self.pw})
        r.raise_for_status()
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
        return c

    def upload(self, rows, task="stt", files=None, decl=None):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("manifest.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
            z.writestr("dataset.json", json.dumps(decl or {}))
            for k, v in (files or {}).items():
                z.writestr(k, v)
        r = self.c.post(P+"/datasets", data={"name": "QA", "task": task},
                        files={"file": ("set.zip", buf.getvalue())})
        r.raise_for_status()
        return r.json()["id"]

    def plan(self, d, model, **kw):
        r = self.c.post(P+"/plans", json={"dataset": d, "model_id": model, **kw})
        r.raise_for_status()
        return r.json()

    def start(self, p):
        r = self.c.post(P+"/runs", json={"plan_id": p["id"],
                        "plan_hash": p["hash"]}, headers={"Idempotency-Key": db.new_id()})
        r.raise_for_status()
        return r.json()["id"]

    def finish(self, rid):
        while runs.step():
            pass
        r = self.c.get(P+"/runs/"+rid)
        r.raise_for_status()
        return r.json()

    def test_semantic_metric_api_exports_and_frozen_comparison(self):
        path = self.root/"wordvec"
        path.mkdir()
        (path/"vectors.json").write_text(json.dumps({"سياره": [1, 0], "سيارة": [
            1, 0], "عربية": [.98, .02], "دراجة": [.2, .8], "كتاب": [0, 1]}, ensure_ascii=False), encoding="utf8")
        registry = self.root/"metrics.json"
        subprocess.run([sys.executable, "-m", "voxverify.metric_setup", "fixture", "word-vectors", "--local", str(path),
                        "--revision", "fixture-1", "--registry", str(registry)], cwd=ROOT, check=True, capture_output=True)
        cfg = json.loads(registry.read_text())
        self.assertEqual(cfg["fixture"]["snapshot_sha256"], models.snapshot_fingerprint(path))
        os.environ["VX_METRICS_FILE"] = str(registry)
        rows = [{"sample_id": str(i), "case_type": "transcript_pair", "reference_text": "سيارة", "prediction": hyp, "candidate_prediction": "سيارة", "speaker_id": "s"+str(i), "subdialect": "Cairene", "human_stt_ratings": {"stored-stt": [rating]}}
                for i, (hyp, rating) in enumerate([("عربية", 5), ("دراجة", 3), ("كتاب", 1), ("غائب", 2)])]
        d = self.upload(rows)
        options = dict(primary="standard", bootstrap={"replicates": 200}, metric_ids=["fixture"])
        with patch("voxverify.models.resolve_device", side_effect=AssertionError("CPU word vectors must not probe accelerators")):
            a = self.finish(self.start(self.plan(d, "stored-stt", **options)))
        b = self.finish(self.start(self.plan(d, "candidate-stt", **options)))
        self.assertEqual(a["state"], "COMPLETE")
        metric = a["summary"]["metrics"]["fixture"]
        self.assertEqual((metric["scored"], metric["attempted"]), (3, 4))
        self.assertEqual(metric["unavailable"], {"out_of_vocabulary": 1})
        self.assertAlmostEqual(a["summary"]["human_association"]["fixture"]["spearman"], 1)
        self.assertEqual(a["groups"]["subdialect"]["Cairene"]["planned"], 4)
        comp = self.c.post(P+"/comparisons", json={"baseline": a["id"], "candidate": b["id"]})
        comp.raise_for_status()
        self.assertEqual(comp.json()["paired_intervals"]["standard_wer"]["high"], -1)
        self.assertEqual(comp.json()["metric_pairs"]["fixture"]["n"], 3)
        other = self.finish(self.start(self.plan(d, "candidate-stt", **
                            dict(options, normalization={"standard": {"fold_ya": False}}))))
        self.assertEqual(self.c.post(P+"/comparisons",
                         json={"baseline": a["id"], "candidate": other["id"]}).status_code, 422)
        exported = self.c.get(P+"/runs/"+a["id"]+"/export")
        with zipfile.ZipFile(io.BytesIO(exported.content)) as z:
            self.assertIn("profiles.csv", z.namelist())
            self.assertIn("human_association.csv", z.namelist())
            wb = load_workbook(io.BytesIO(z.read("evaluation_report.xlsx")), read_only=True)
            self.assertIn("Intervals", wb.sheetnames)
            self.assertEqual(wb["Automatic metrics"].max_row, 5)
            self.assertIn("out_of_vocabulary", z.read("automatic_metrics.csv").decode())
        changed = self.plan(d, "stored-stt", **options)
        cfg["fixture"]["revision"] = "fixture-2"
        registry.write_text(json.dumps(cfg))
        failed = self.finish(self.start(changed))
        self.assertEqual(failed["summary"]["metrics"]["fixture"]
                         ["unavailable"], {"metric_configuration_changed": 4})

    def test_two_verifiers_stream_mapping_retry_same_key_and_panels(self):
        wav = media.wav(np.sin(np.arange(7000)*.04)*.1)
        seen = []
        counts = Counter()

        class Service(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(h):
                n = int(h.headers["Content-Length"])
                body = h.rfile.read(n)
                key = h.headers.get("Idempotency-Key")
                counts[key] += 1
                seen.append((h.path, key, h.headers.get("X-QA"), body))
                if h.path == "/asrA" and counts[key] == 1:
                    h.send_response(503)
                    h.end_headers()
                    return
                if h.path == "/voice":
                    text = json.dumps({"output": {"data": base64.b64encode(wav).decode()}}).encode()
                elif h.path == "/asrA":
                    text = ('data: '+json.dumps({"v": [{"t": "صباح "}]}, ensure_ascii=False)+'\n\n'+'data: '+json.dumps(
                        {"v": [{"t": "الخير"}]}, ensure_ascii=False)+'\n\ndata: [DONE]\n\n').encode()
                else:
                    text = (json.dumps({"out": "صباح"}, ensure_ascii=False)+'\n').encode()
                h.send_response(200)
                h.end_headers()
                h.wfile.write(text)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        reg = {
            "voice": {"task": "tts", "request": {"format": "json", "text_field": "input.prompt", "language_field": "input.lang"}, "response": {"format": "json", "path": "output.data"}},
            "asrA": {"task": "stt", "request": {"format": "json", "audio_field": "input.wav"}, "response": {"format": "sse", "path": "v.0.t", "require_done": True}, "idempotent": True, "retry": {"attempts": 2, "backoff_s": 0}, "header_env": {"X-QA": "VX_LOCAL_QA"}},
            "asrB": {"task": "stt", "request": {"format": "multipart", "audio_field": "recording"}, "response": {"format": "ndjson", "path": "out", "mode": "last"}}}
        for k, v in reg.items():
            v.update(kind="rest", name=k, revision="test-1", url=base+"/"+k, timeout_s=2)
        f = self.root/"registry.json"
        f.write_text(json.dumps(reg))
        os.environ.update(VX_MODELS_FILE=str(f), VX_LOCAL_QA="local-fixture")
        rows = [{"sample_id": "clip"+str(i), "reference_text": "صباح الخير", "reference_audio_path": "c.wav",
                 "speaker_reference_audio_path": "c.wav", "language": "ar"} for i in range(3)]
        d = self.upload(rows, "tts", {"c.wav": wav}, {"allowed_models": list(reg)})
        self.assertEqual(self.c.post(
            P+"/plans", json={"dataset": d, "model_id": "voice", "verifier": "asrA", "verifier2": "asrA"}).status_code, 422)
        rid = self.start(self.plan(d, "voice", verifier="asrA", verifier2="asrB", bootstrap={"replicates": 150}))
        detail = self.finish(rid)
        self.assertEqual(detail["state"], "COMPLETE", detail["rows"])
        self.assertEqual(detail["summary"]["verifiers"]["asrA"]["human_control"]["wer"], 0)
        self.assertEqual(detail["summary"]["verifiers"]["asrB"]["synthesized"]["wer"], .5)
        self.assertEqual(detail["summary"]["verifier_ensemble"]["synthesized"]["wer"], .25)
        self.assertTrue(detail["rows"][0]["result"]["verifier_disagreement"])
        self.assertTrue(all(x[2] == "local-fixture" for x in seen if x[0] == "/asrA"))
        self.assertTrue(all(counts[key] == 2 for route, key, _, _ in seen if route == "/asrA"))
        self.assertTrue(all(b'name="recording"' in body for route, _, _, body in seen if route == "/asrB"))
        self.assertTrue(all(json.loads(body)["input"]["prompt"] ==
                        "صباح الخير" for route, _, _, body in seen if route == "/voice"))
        for name in ("a", "b"):
            uid = db.create_user(name, self.pw, "reviewer")
            reviewer = self.client(name)
            self.c.post(P+"/panels", json={"run_id": rid, "reviewer_id": uid}).raise_for_status()
            for assignment in reviewer.get(P+"/assignments").json():
                path = P+"/assignments/"+assignment["id"]
                with db.transaction() as c:
                    sample = c.one("SELECT sample FROM vv_reviews WHERE id=?", (assignment["id"],))["sample"]
                rating = 1+2*int(sample[-1])
                self.assertNotIn("reference_text", reviewer.get(path).json())
                reviewer.post(path+"/ratings", json={"intelligibility": rating}).raise_for_status()
                reviewer.post(path+"/ratings", json={k: rating for k in ("naturalness",
                              "dialect_fidelity", "pronunciation")}).raise_for_status()
        final = self.c.get(P+"/runs/"+rid).json()
        dim = final["reviews"]["dimensions"]["naturalness"]
        self.assertEqual((dim["mos"]["estimate"], dim["ratings"],
                         dim["agreement"]["pairs"][0]["kappa"]), (3, 6, 1))
        self.assertIsNotNone(dim["mos"]["low"])
        self.assertEqual(final["reviews"]["meta_evaluation"]["naturalness"]
                         ["wer/asrA"]["reason"], "constant_scores")

    def test_error_from_one_verifier_keeps_other_evidence_and_coverage(self):
        with zipfile.ZipFile(ROOT/"examples"/"tts.zip") as demo:
            wav = demo.read("audio/synthesis-1.wav")
        rows = [dict(sample_id="clip", reference_text="صباح الخير", generated_audio_path="out.wav")]
        ids = ["asr1", "asr2"]
        d = self.upload(rows, "tts", {"out.wav": wav}, {"allowed_models": ids})
        reg = {k: dict(name=k, kind="rest", task="stt", revision="1",
                       url="https://"+k+".example.invalid/") for k in ids}
        file = self.root/"models.json"
        file.write_text(json.dumps(reg))
        os.environ["VX_MODELS_FILE"] = str(file)
        old = models.call

        def call(model, *args):
            if model["name"] == "asr1":
                return "صباح الخير"
            if model["name"] == "asr2":
                raise ValueError("Provider rejected request")
            return old(model, *args)
        rid = self.start(self.plan(d, "stored-tts", verifier=ids[0], verifier2=ids[1]))
        with patch.object(models, "call", side_effect=call):
            result = self.finish(rid)
        self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(result["summary"]["verifiers"]["asr1"]["synthesized"]["wer"], 0)
        self.assertNotIn("synthesized", result["summary"]["verifier_ensemble"])
        out = result["rows"][0]["result"]
        self.assertEqual(out["verifiers"]["asr2"]["synthesized"]["reason"], "verifier_unavailable")
        self.assertIsNone(out["verifier_disagreement"])
        self.assertIn("Verifier evidence incomplete", out["flags"])
        self.assertEqual(self.c.get(P+"/runs/"+rid+"/export").status_code, 200)

    def test_case_pages_keep_corpus_statistics(self):
        rows = [dict(sample_id=f"s{i:02}", case_type="transcript_pair",
                     reference_text="أحمد", prediction="صوت" if i % 2 else "احمد") for i in range(9)]
        rid = self.start(self.plan(self.upload(rows), "stored-stt"))
        full = self.finish(rid)
        page = self.c.get(P+"/runs/"+rid, params={"q": "أحمد", "flagged": "true", "offset": 2, "limit": 2}).json()
        self.assertEqual(page["page"], {"offset": 2, "limit": 2, "total": 4})
        self.assertEqual([r["sample"] for r in page["rows"]], ["s05", "s07"])
        self.assertEqual(page["groups"]["dialect"]["Unknown"]["intervals"]["wer"],
                         full["summary"]["confidence_intervals"]["normalized_wer"])
        self.assertEqual(page["summary"], full["summary"])
        self.assertEqual(page["snapshot_id"], full["snapshot_id"])

    def test_s3_scoped_stream_and_increased_limits(self):
        raw = "sample_id,case_type,reference_text,prediction\n" + \
            "".join(f"{i},transcript_pair,صوت,صوت\n" for i in range(601))

        class ObjectStore:
            def get_object(self, **params):
                self.params = params
                self.stream = io.BytesIO(raw.encode())
                return {"Body": self.stream, "ContentLength": len(raw.encode())}
        store = ObjectStore()
        os.environ["VX_S3_IMPORTS"] = json.dumps({PROJECT: {"bucket": "qa", "prefix": "qa-team/datasets/"}})
        with patch.object(media, "_s3", return_value=store):
            response = self.c.post(
                P+"/imports/s3", json={"name": "bulk", "task": "stt", "key": "cases.csv", "version_id": "revision-x"})
            response.raise_for_status()
            self.assertTrue(store.stream.closed)
            self.assertEqual(store.params, {"Bucket": "qa",
                             "Key": "qa-team/datasets/cases.csv", "VersionId": "revision-x"})
            self.assertEqual(self.c.post(
                P+"/imports/s3", json={"name": "no", "task": "stt", "key": "../other.csv"}).status_code, 422)
        sets = self.c.get(P+"/datasets").json()
        self.assertEqual(sets[0]["total"], 601)
        x = media.wav(np.zeros(121*media.RATE, dtype=np.float32))
        self.assertEqual(len(media.decode(x)), 121*media.RATE)
        self.assertGreater(datasets.LIMIT, 48*1024*1024)

    def test_bundled_dnsmos_through_worker_and_report(self):
        with zipfile.ZipFile(ROOT/"examples"/"tts.zip") as demo:
            wav = demo.read("audio/synthesis-1.wav")
        rows = [dict(sample_id="voice", reference_text="Morning", generated_audio_path="voice.wav")]
        d = self.upload(rows, task="tts", files={"voice.wav": wav})
        rid = self.start(self.plan(d, "stored-tts", metric_ids=["dnsmos-p808"]))
        result = self.finish(rid)
        score = result["rows"][0]["result"]["metrics"]["dnsmos-p808"]["value"]
        self.assertAlmostEqual(score, 3.381708, places=4)
        self.assertEqual(result["summary"]["metrics"]["dnsmos-p808"]["scored"], 1)
        self.assertIsNone(result["reviews"]["dimensions"]["naturalness"]["mos"]["estimate"])
        with zipfile.ZipFile(io.BytesIO(self.c.get(P+"/runs/"+rid+"/export").content)) as report:
            self.assertIn("dnsmos-p808", report.read("automatic_metrics.csv").decode())

    def test_workers_overlap_without_duplicate_execution(self):
        rows = [dict(sample_id=str(i), case_type="transcript_pair",
                     reference_text="حجز", prediction="حجز") for i in range(6)]
        rid = self.start(self.plan(self.upload(rows), "stored-stt"))
        calls = []
        barrier = threading.Barrier(3, timeout=8)
        stop = threading.Event()
        orig = models.call

        def call(*args, **kwargs):
            calls.append(args[1]["sample_id"])
            barrier.wait()
            return orig(*args, **kwargs)
        with patch.dict(os.environ, {"VX_WORKERS": "3"}), patch.object(models, "call", side_effect=call):
            thread = threading.Thread(target=runs.worker, args=(stop,), daemon=True)
            thread.start()
            try:
                for _ in range(120):
                    with db.transaction() as c:
                        state = c.one("SELECT state FROM vv_runs WHERE id=?", (rid,))["state"]
                    if state in runs.TERMINAL:
                        break
                    time.sleep(.05)
            finally:
                stop.set()
                thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(state, "COMPLETE")
        self.assertEqual(sorted(calls), list("012345"))

    def test_legacy_queued_plan_keeps_v1_scores(self):
        d = self.upload([dict(sample_id="x", case_type="transcript_pair",
                        reference_text="مش عارف", prediction="مش عارف.")])
        p = self.plan(d, "stored-stt")
        old = {k: v for k, v in p.items() if k not in ("id", "hash", "protocol",
                                                       "protocol_hash", "verifiers", "remote_replay_safe")}
        old["scorer"] = profiles.LEGACY
        with db.transaction(True) as c:
            c.exec("UPDATE vv_plans SET body=?,fingerprint=? WHERE id=?", (db.pack(old), db.digest(old), p["id"]))
        data = self.finish(self.start(dict(id=p["id"], hash=db.digest(old))))
        self.assertEqual(data["summary"]["normalized"]["wer"], .5)
        self.assertNotIn("standard", data["rows"][0]["result"])
