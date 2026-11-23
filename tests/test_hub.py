import hashlib
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from voxverify import api, db, hub, media, models

BASE = "/api/v1/projects/speech-lab"


class HubTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"VX_HOME": tmp.name, "VX_MODELS_FILE": "", "VX_MODELS_DIR": "",
                                      "VX_SQLSERVER_DSN": "", "VX_HUB_MAX_MIB": "4096"})
        env.start()
        self.addCleanup(env.stop)
        db.init_db()
        self.clients = {}
        for role in ("lead", "tester"):
            password = secrets.token_urlsafe(16)
            db.create_user("hub-"+role, password, role)
            client = TestClient(api.app)
            self.addCleanup(client.close)
            with api.login_lock:
                api.login_attempts.clear()
            login = client.post("/api/auth/login", json={"username": "hub-"+role, "password": password})
            client.headers["X-CSRF-Token"] = login.json()["csrf"]
            self.clients[role] = client
        self.lead = self.clients["lead"]
        self.files = {"config.json": b'{"model_type":"vits"}', "model.safetensors": b"fixture"}
        self.sha = "a"*40
        self.info = {"sha": self.sha, "cardData": {"language": "en"},
                     "siblings": [{"rfilename": k, "size": len(v),
                                   "lfs": {"sha256": hashlib.sha256(v).hexdigest()}}
                                  for k, v in self.files.items()] +
                                 [{"rfilename": "unused.bin", "size": 900000000}]}
        self.repo = "example/english-voice"
        def download(repo, name, *, revision, token, endpoint, local_dir):
            self.assertEqual((repo, revision, token, endpoint), (self.repo, self.sha, False, hub.HUB))
            path = Path(local_dir)/name
            path.write_bytes(self.files[name])
            return str(path)
        self.downloader = Mock(side_effect=download)
        for mocker in (patch.object(hub, "request_json", return_value=self.info),
                       patch.object(hub, "check_runtime"),
                       patch.dict(sys.modules, {"huggingface_hub": types.SimpleNamespace(hf_hub_download=self.downloader)})):
            mocker.start()
            self.addCleanup(mocker.stop)
        self.url = BASE+"/model-hub/job"

    def submit(self, **change):
        return self.lead.post(self.url, json={"task": "tts", "repo": self.repo, **change})

    def finish(self):
        deadline = time.monotonic()+8
        while time.monotonic() < deadline:
            data = self.lead.get(self.url+"?task=tts").json()
            if data["stage"] not in hub.ACTIVE:
                return data
            time.sleep(.02)
        self.fail("Installation did not finish")

    def test_runtime_repair_state_allows_retry(self):
        with patch.object(hub, "check_runtime", side_effect=hub.RuntimeUnavailable("Could not load torch.")):
            self.submit().raise_for_status()
            self.assertTrue(self.finish()["runtime_missing"])
            self.downloader.assert_not_called()
        with patch.object(hub, "probe"):
            self.submit().raise_for_status()
            ready = self.finish()
            self.assertEqual(ready["stage"], "ready")
            self.assertNotIn("runtime_missing", ready)

    def test_roles_catalog_and_repository_validation(self):
        self.assertIn("facebook/mms-tts-ara", self.lead.get(BASE+"/model-hub/catalog?task=tts").json())
        for route in ("/model-hub/catalog?task=tts", "/model-hub/job?task=tts"):
            self.assertEqual(self.clients["tester"].get(BASE+route).status_code, 403)
        self.assertEqual(self.clients["tester"].post(self.url, json={"repo": self.repo, "task":"tts"}).status_code, 403)
        for repo in ("../files", "https://somewhere/model", "name/bad.git", "a/b/c"):
            self.assertEqual(self.submit(repo=repo).status_code, 422)
        with patch.object(hub, "request_json", return_value=[{"id":self.repo,"tags":["vits"]}, {"id":"g/private","gated":True}]):
            self.assertEqual(self.lead.get(BASE+"/model-hub/catalog?task=tts&q=voice").json(), [self.repo])

    def test_install_probe_publish_play_and_reuse(self):
        # Exercise the full HTTP flow using fixture files and a real local Flite synthesis.
        original = models.call
        entered, go = threading.Event(), threading.Event()
        def synth(config, row, project, key, audio=None):
            self.assertEqual(config["hub_repo"], self.repo)
            self.assertTrue(Path(config["path"], "config.json").exists())
            entered.set()
            self.assertTrue(go.wait(3))
            return original({"kind":"flite"}, row, project, key, audio)
        with patch.object(models, "call", side_effect=synth):
            self.submit().raise_for_status()
            self.assertTrue(entered.wait(3))
            try:
                self.assertEqual(self.submit().json()["stage"], "testing")
                self.assertEqual(self.submit(repo="other/voice").status_code, 409)
                self.assertFalse(any(m.get("hub_repo") for m in models.registry("speech-lab").values()))
            finally:
                go.set()
            ready = self.finish()
            self.assertEqual(ready["stage"], "ready", ready)
            mid = ready["model_id"]
            self.assertIn(mid, [m["id"] for m in self.clients["tester"].get(BASE+"/models").json()])
            self.assertNotIn(mid, models.registry("another"))
            out = self.clients["tester"].post(BASE+"/playground/tts", json={"model_id":mid, "text":"Hello",
                                                   "language":"en", "consent":True})
            out.raise_for_status()
            wav = self.clients["tester"].get(BASE+"/playground/audio/"+out.json()["clip"]).content
            self.assertGreater(len(media.decode(wav)), 0)
            self.submit().raise_for_status()
            self.assertEqual(self.finish()["model_id"], mid)
            self.assertEqual(self.downloader.call_count, 2)

    def test_failures_never_publish_and_allow_retry(self):
        for failure in ("wrong_task", "bad_weight", "failed_probe"):
            with self.subTest(failure=failure):
                if failure == "bad_weight":
                    self.info["siblings"][1]["lfs"]["sha256"] = "0"*64
                else:
                    self.info["siblings"][1]["lfs"]["sha256"] = hashlib.sha256(b"fixture").hexdigest()
                with patch.object(hub, "probe", side_effect=ValueError("fixture failure")):
                    self.submit(task="stt" if failure=="wrong_task" else "tts").raise_for_status()
                    task = "stt" if failure=="wrong_task" else "tts"
                    for _ in range(300):
                        state = self.lead.get(self.url+"?task="+task).json()
                        if state["stage"] not in hub.ACTIVE:
                            break
                        time.sleep(.01)
                    self.assertEqual(state["stage"], "failed")
                    self.assertFalse(any(m.get("hub_repo") for m in models.registry("speech-lab").values()))

    def test_missing_weights_and_resource_limits(self):
        self.info["siblings"][1]["size"] = 10**12
        with self.assertRaisesRegex(ValueError, "size limit"):
            hub.manifest(self.repo)
        self.info["siblings"].pop(1)
        with self.assertRaisesRegex(ValueError, "safetensors"):
            hub.manifest(self.repo)


class RuntimeDiagnostics(unittest.TestCase):
    def test_arabic_vits_does_not_import_asr_or_unused_romanizer(self):
        with patch.object(hub.importlib, "import_module") as load, patch.object(models, "hf_classes") as classes:
            hub.check_runtime("vits", {"is_uroman": False})
            self.assertEqual([call.args[0] for call in load.call_args_list],
                             ["torch", "safetensors.torch", "huggingface_hub", "scipy.signal"])
            classes.assert_called_once_with("hf-vits", hub=True)
            load.reset_mock()
            hub.check_runtime("vits", {"is_uroman": True})
            self.assertIn("uroman", [call.args[0] for call in load.call_args_list])

    def test_failed_import_points_to_component_and_underlying_cause(self):
        def broken(kind, hub):
            try:
                raise OSError("missing binary dependency")
            except OSError as exc:
                raise ImportError("lazy loader failed") from exc
        with patch.object(hub.importlib, "import_module"), patch.object(models, "hf_classes", side_effect=broken):
            with self.assertRaisesRegex(hub.RuntimeUnavailable, r"transformers \(vits\).*missing binary dependency"):
                hub.check_runtime("vits")
