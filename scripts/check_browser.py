import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
project = Path(__file__).resolve().parents[1]

with tempfile.TemporaryDirectory() as state:
    lead, seer = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    path = f"http://127.0.0.1:{port}"
    env = {**os.environ, "VX_HOME": state, "VX_BOOTSTRAP_PASSWORD": lead, "VX_REVIEWER_PASSWORD": seer}
    # Seed first and dispatch a real worker and API in this network namespace.
    subprocess.run([sys.executable, "-m", "voxverify", "init", "--demo"],
                   cwd=project, env=env, check=True, stdout=subprocess.DEVNULL)
    worker = subprocess.Popen([sys.executable, "-m", "voxverify", "worker"], cwd=project, env=env)
    log = Path(state, "server.log").open("w")
    server = subprocess.Popen([sys.executable, "-m", "voxverify", "serve", "--port",
                              str(port)], cwd=project, env=env, stdout=log, stderr=log)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(path+"/health", timeout=.3)
                break
            except OSError:
                time.sleep(.15)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("VX_CHROMIUM") or None, headless=True, args=["--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream"])
            page = browser.new_page(viewport={"width": 1440, "height": 980}, accept_downloads=True, permissions=["microphone"])
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(path)

            def login(user, password):
                page.get_by_label("Username", exact=True).fill(user)
                page.get_by_label("Password", exact=True).fill(password)
                page.get_by_role("button", name="Sign in to workspace").click()
            page.get_by_role("button", name="العربية").click()
            expect(page.locator("html")).to_have_attribute("dir","rtl")
            expect(page.get_by_role("heading", name="تسجيل الدخول")).to_be_visible()
            page.get_by_role("button", name="English").click()
            login("admin", lead)
            typing = page.locator("#speech-tts")
            recorder = page.locator("#speech-stt")
            expect(typing.get_by_label("Text to speak")).to_be_visible()
            recorder.get_by_role("button", name="Record", exact=True).click()
            expect(recorder.get_by_role("button", name="Stop", exact=True)).to_be_visible()
            page.wait_for_timeout(1600)
            recorder.get_by_role("button", name="Stop", exact=True).click()
            expect(recorder.locator("audio[src^='blob:']")).to_be_visible()
            typing.get_by_label("Text to speak").fill("The audio preview is ready.")
            typing.locator('select[name="model_id"]').select_option("flite-en")
            typing.locator('input[name="language"]').fill("en")
            typing.locator('input[name="consent"]').check()
            typing.get_by_role("button", name="Generate audio").click()
            expect(typing.locator("audio")).to_be_visible(timeout=30000)
            page.get_by_role("button",name="Overview",exact=True).click()
            expect(page.get_by_role("heading", name="Evaluation overview")).to_be_visible()
            focus = page.get_by_text("EG-002", exact=True)
            expect(focus).to_be_visible(timeout=20000)

            page.get_by_role("button", name="Evaluations", exact=True).click()
            page.get_by_role("button", name="Arabic scoring checks",exact=True).click()
            expect(page.get_by_role("heading", name="Normalization and uncertainty")).to_be_visible()
            page.get_by_role("button", name="MIX-01").click()
            expect(page.get_by_role("heading", name="Code-switch equivalents")).to_be_visible()
            page.get_by_role("button", name="Evaluations", exact=True).click()
            page.get_by_role("button", name="New evaluation").click()
            page.get_by_label("Evaluation name").fill("Browser Arabic regression")
            page.get_by_label("Dataset version").select_option(label="Arabic transcription pilot · STT")
            page.get_by_role("button", name="Validate plan").click()
            page.get_by_role("button", name="Queue evaluation").click()
            expect(page.get_by_role("heading", name="Browser Arabic regression")).to_be_visible()
            expect(page.locator(".tabs").get_by_text("Complete", exact=True)).to_be_visible(timeout=25000)
            page.get_by_role("button", name="EG-002").click()
            expect(page.get_by_role("heading", name="Protected spans")).to_be_visible()
            expect(page.get_by_text("incorrect", exact=True)).to_be_visible()
            with page.expect_download() as dl:
                page.get_by_role("link", name="Download report").click()
            assert dl.value.suggested_filename.endswith(".zip")

            page.get_by_role("button", name="Datasets", exact=True).click()
            page.get_by_role("button", name="Import dataset").click()
            page.get_by_label("Dataset name").fill("Uploaded from browser")
            page.locator('input[type="file"]').set_input_files(project/"examples"/"stt.zip")
            page.get_by_role("button", name="Import version").click()
            expect(page.get_by_text("Uploaded from browser", exact=True)).to_be_visible()
            page.get_by_role("button", name="Compare", exact=True).click()
            op = page.get_by_label("Baseline").locator("option").all_text_contents()
            page.get_by_label("Baseline").select_option(label=next(
                x for x in op if x.startswith("Arabic transcription pilot")))
            page.get_by_label("Candidate").select_option(label=next(
                x for x in op if x.startswith("Arabic transcription candidate")))
            page.get_by_role("button", name="Compare runs").click()
            expect(page.get_by_text("Matched successes")).to_be_visible()
            page.get_by_role("button", name="Listening", exact=True).click()
            page.get_by_label("TTS evaluation").select_option(label="Speech synthesis smoke test")
            page.get_by_role("button", name="Assign clips").click()
            expect(page.get_by_text("3 new clips assigned.")).to_be_visible()
            page.get_by_role("button", name="Sign out").click()
            login("listener", seer)
            page.get_by_role("button", name="Clip 1", exact=True).click()
            expect(page.get_by_label("Intelligibility")).to_be_visible()
            page.get_by_label("Intelligibility").select_option("4")
            page.get_by_role("button", name="Submit ratings").click()
            for name in ("Pronunciation", "Naturalness", "Dialect fidelity"):
                page.get_by_label(name).select_option("4")
            page.get_by_role("button", name="Submit ratings").click()
            expect(page.get_by_text("Review recorded.")).to_be_visible()
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth") and not errors, errors
            print("Browser PASS: sign-in, populated dashboard, run plan, worker refresh, Arabic alignment, export, upload, comparison, blinded two-phase listening, mobile layout; no browser exceptions.")
            browser.close()
    finally:
        server.terminate()
        worker.terminate()
        server.wait(timeout=10)
        worker.wait(timeout=10)
        log.close()
