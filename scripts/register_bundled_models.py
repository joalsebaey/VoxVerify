#!/usr/bin/env python3
"""Register the models bundled in this v4 package — fully offline.

The v4 zip ships every model under ``var/models/hub/`` plus the
database that already knows them. The only thing that cannot survive
a move to another computer is the absolute snapshot path stored in
that database (``/home/hatch/...`` on the machine that built it).
This script rewrites those paths to the folder the app actually
lives in now, and verifies every snapshot against the fingerprint
recorded at install time — so a damaged or partial copy is caught
here, before the server starts, instead of failing mid-evaluation.

No network is used. Run it with any Python 3.12; the launchers
(``start-voxverify.sh``, ``Start-VoxVerify-v4.cmd``) run it
automatically on every start.
"""
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VX_HOME = Path(os.environ.get("VX_HOME", ROOT / "var")).resolve()
HUB = VX_HOME / "models" / "hub"
DB = VX_HOME / "voxverify.sqlite3"


def fingerprint(directory):
    """Same algorithm as voxverify.models.snapshot_fingerprint."""
    root = Path(directory)
    digest = hashlib.sha256()
    count = 0
    for path in sorted(root.rglob("*"), key=lambda e: e.relative_to(root).as_posix()):
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts) or not path.is_file():
            continue
        count += 1
        name = rel.as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(4, "big"))
        digest.update(name)
        with path.open("rb") as source:
            digest.update(hashlib.file_digest(source, "sha256").digest())
    if not count:
        raise ValueError("Model snapshot is empty")
    return digest.hexdigest()


def kind_of(dest):
    cfg = json.loads((dest / "config.json").read_text(encoding="utf-8"))
    arch = cfg.get("architectures") or []
    if any("Whisper" in a for a in arch):
        return "hf-whisper", "stt"
    if any("Vits" in a for a in arch):
        return "hf-vits", "tts"
    if any("Wav2Vec2" in a for a in arch):
        return "hf-wav2vec2", "stt"
    return None, None


def main():
    if not HUB.is_dir():
        print(f"No bundled models found at {HUB}")
        return 1
    if not DB.is_file():
        print(f"No database found at {DB} — start the app once to create it.")
        return 1
    snapshots = {d.name: d for d in HUB.iterdir() if d.is_dir() and (d / "config.json").is_file()}
    if not snapshots:
        print(f"No model snapshots in {HUB}")
        return 1
    conn = sqlite3.connect(DB)
    fixed, ok, bad = [], [], []
    for project, mid, config in conn.execute("SELECT project, id, config FROM vv_models"):
        cfg = json.loads(config)
        path = Path(cfg.get("path", ""))
        if path.name not in snapshots:
            print(f"  SKIP {mid}: snapshot {path.name} not in this package")
            continue
        dest = snapshots[path.name]
        cfg["path"] = str(dest)
        conn.execute("UPDATE vv_models SET config=? WHERE project=? AND id=?",
                     (json.dumps(cfg, ensure_ascii=False, sort_keys=True), project, mid))
        fixed.append(mid)
        try:
            fp = fingerprint(dest)
            if fp == cfg.get("snapshot_sha256"):
                ok.append((mid, cfg.get("name"), cfg.get("task")))
            else:
                bad.append((mid, cfg.get("name"), "fingerprint mismatch — copy is damaged"))
        except Exception as exc:
            bad.append((mid, cfg.get("name"), str(exc)))
    # vv_model_revisions keeps the same config payload.
    for project, mid, revision, config in conn.execute("SELECT project, id, revision, config FROM vv_model_revisions"):
        cfg = json.loads(config)
        path = Path(cfg.get("path", ""))
        if path.name in snapshots:
            cfg["path"] = str(snapshots[path.name])
            conn.execute("UPDATE vv_model_revisions SET config=? WHERE project=? AND id=? AND revision=?",
                         (json.dumps(cfg, ensure_ascii=False, sort_keys=True), project, mid, revision))
    conn.commit()
    print(f"Bundled models in {HUB}:")
    for mid, name, task in ok:
        kind, _ = kind_of(HUB / mid)
        print(f"  OK   {name} ({task}, {kind})")
    for mid, name, why in bad:
        print(f"  BAD  {name}: {why}")
    if bad:
        print("Some bundled models failed verification. Re-extract the zip; nothing was downloaded.")
        return 1
    print(f"{len(ok)} model(s) registered for this computer, no download needed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
