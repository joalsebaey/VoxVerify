import argparse
import getpass
import os
import secrets
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from . import datasets, runs
from .db import create_user, home, init_db, new_id, password_hash, transaction


def seed():
    with transaction() as c:
        admin = c.one("SELECT id FROM vv_users WHERE operator=1")
        if not admin:
            raise ValueError("Create a lead account first")
        actor = admin["id"]
    arabic_voice = "espeak" if shutil.which("espeak-ng") else None
    for name, task, fixture, model in (("Arabic scoring checks", "stt", "profile-checks", "stored-stt"), ("Arabic transcription pilot", "stt", "stt", "stored-stt"), ("Speech synthesis smoke test", "tts", "tts", "stored-tts"), ("Arabic synthesis prompts", "tts", "arabic-tts", arabic_voice)):
        with transaction() as c:
            old = c.one("SELECT id FROM vv_datasets WHERE project=? AND name=?", ("speech-lab", name))
        if old:
            continue
        data = (Path(__file__).parent.parent/"examples"/(fixture+".zip")).read_bytes()
        did = datasets.ingest("speech-lab", actor, name, task, fixture+".zip", data)
        if model:
            p = runs.make_plan("speech-lab", actor, did, model, title=name, metric_ids=["dnsmos-p808"] if fixture=="tts" else [])
            runs.submit("speech-lab", actor, p["id"], "seed-"+fixture, p["hash"])
            if task == "stt":
                p = runs.make_plan("speech-lab", actor, did, "candidate-stt",
                                   title="Arabic transcription candidate" if fixture=="stt" else "Arabic scoring checks candidate")
                runs.submit("speech-lab", actor, p["id"], "seed-candidate" if fixture=="stt" else "seed-profile-candidate", p["hash"])


def main():
    parser = argparse.ArgumentParser(prog="python -m voxverify")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "start", "serve", "worker", "seed-demo", "user", "project", "reset-password", "link-oidc"):
        sp = sub.add_parser(name)
        if name in ("init", "start"):
            sp.add_argument("--demo", action="store_true")
        if name in ("start", "serve"):
            sp.add_argument("--host", default="127.0.0.1")
            sp.add_argument("--port", default=8080, type=int)
        if name in ("user", "reset-password", "link-oidc"):
            sp.add_argument("username")
        if name == "user":
            sp.add_argument("--role", choices=["lead", "tester", "reviewer", "viewer"], default="tester")
            sp.add_argument("--project", default="speech-lab")
        if name == "link-oidc":
            sp.add_argument("subject")
        if name == "project":
            sp.add_argument("name")
    sub.add_parser("check-runtime")
    sub.add_parser("model-digest").add_argument("directory")
    from . import batch
    batch.arguments(sub.add_parser("run"))
    a = parser.parse_args()
    if a.command == "check-runtime":
        from .hub import RuntimeUnavailable, check_runtime
        try:
            for kind in ("vits", "whisper", "wav2vec2"):
                check_runtime(kind, {"is_uroman": True})
        except RuntimeUnavailable as exc:
            print(exc, file=sys.stderr)
            raise SystemExit(1)
        print("Speech runtime ready.")
        from .models import resolve_device
        import torch
        dev = resolve_device()
        if dev == "cuda":
            print(f"GPU ready: {torch.cuda.get_device_name(0)} "
                  f"({torch.cuda.get_device_capability(0)[0]}.{torch.cuda.get_device_capability(0)[1]}, "
                  f"{torch.cuda.get_device_properties(0).total_memory // 1024**3} GB). "
                  f"Models will run on CUDA (Whisper in fp16).")
        else:
            print("No GPU detected (torch.cuda.is_available() is False) — "
                  "models will run on CPU. On a PC with an NVIDIA GPU, "
                  "install the CUDA torch build (start-voxverify.sh does "
                  "this automatically) and models switch to CUDA by themselves.")
        return
    if a.command=="run":
        try: status=batch.main(a)
        except (ValueError, batch.httpx.HTTPError) as exc:
            print(str(exc), file=sys.stderr);status=2
        raise SystemExit(status)
    if a.command == "model-digest":
        from .models import snapshot_fingerprint
        print(snapshot_fingerprint(a.directory))
        return
    init_db()
    if a.command in ("init", "start"):
        with transaction() as c:
            existing = c.one("SELECT id FROM vv_users WHERE operator=1")
        if not existing:
            password = os.environ.get("VX_BOOTSTRAP_PASSWORD") or secrets.token_urlsafe(18)
            create_user("admin", password, operator=True)
            print("Initial lead username: admin", flush=True)
            if not os.environ.get("VX_BOOTSTRAP_PASSWORD"):
                print("Initial lead password:", password, flush=True)
        if a.demo:
            with transaction() as c:
                review = c.one("SELECT id FROM vv_users WHERE username=?", ("listener",))
            if not review:
                pw = os.environ.get("VX_REVIEWER_PASSWORD") or secrets.token_urlsafe(18)
                create_user("listener", pw, "reviewer")
                if not os.environ.get("VX_REVIEWER_PASSWORD"):
                    print("Initial reviewer login: listener /", pw, flush=True)
            seed()
        if a.command == "init":
            return
    if a.command == "seed-demo":
        seed()
        return
    if a.command == "user":
        create_user(a.username, getpass.getpass("Password (12 characters minimum): "), a.role, a.project)
        return
    if a.command == "project":
        pid = new_id()
        with transaction(True) as c:
            leader = c.one("SELECT id FROM vv_users WHERE operator=1")
            if not leader:
                raise ValueError("Initialize a lead first")
            c.exec("INSERT INTO vv_projects VALUES (?,?)", (pid, a.name))
            c.exec("INSERT INTO vv_members VALUES (?,?,?)", (pid, leader["id"], "lead"))
        print(pid)
        return
    if a.command == "link-oidc":
        from .db import digest
        issuer = os.environ["VX_OIDC_ISSUER"].rstrip("/")
        with transaction(True) as c:
            u = c.one("SELECT id FROM vv_users WHERE username=?", (a.username,))
            if not u:
                raise ValueError("Create the account first")
            c.exec("INSERT INTO vv_federated VALUES (?,?)", (digest([issuer, a.subject]), u["id"]))
            c.exec("UPDATE vv_users SET passhash=NULL WHERE id=?", (u["id"],))
            c.exec("DELETE FROM vv_sessions WHERE actor=?", (u["id"],))
        return
    if a.command == "reset-password":
        pw = getpass.getpass("New password (12 characters minimum): ")
        if len(pw) < 12:
            raise ValueError("Password too short")
        with transaction(True) as c:
            u = c.one("SELECT id FROM vv_users WHERE username=?", (a.username,))
            if not u:
                raise ValueError("Unknown user")
            c.exec("UPDATE vv_users SET passhash=? WHERE id=?", (password_hash(pw), u["id"]))
            c.exec("DELETE FROM vv_sessions WHERE actor=?", (u["id"],))
        return
    if a.command == "worker":
        runs.worker()
        return
    child = None
    if a.command == "start":
        child = subprocess.Popen([sys.executable, "-m", "voxverify", "worker"])
    try:
        import uvicorn
        uvicorn.run("voxverify.api:app", host=a.host, port=a.port, access_log=False)
    finally:
        if child:
            child.terminate()
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
