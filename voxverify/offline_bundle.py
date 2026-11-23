"""Offline bundled-model registration, importable by the frozen app.

Same job as scripts/register_bundled_models.py, but as a library so
the PyInstaller build can run it at startup without a Python
interpreter on the user's machine. Only acts when the app is frozen
(PyInstaller) and a bundled ``var/models/hub`` folder sits next to
the executable; otherwise it is a no-op.
"""
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path


def _fingerprint(directory):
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


def ensure_bundled_models():
    """Rewrite stored model paths to this computer and verify them.

    Returns a list of (name, task, ok, note). Empty when there is
    nothing bundled to register (normal Python runs).
    """
    if not getattr(sys, "frozen", False):
        return []
    # In a PyInstaller onedir build the exe lives in the portable
    # folder itself (dist/VoxVerify/VoxVerify.exe), and var/ sits next
    # to it. VX_HOME is set by Run-VoxVerify.bat to <portable>/var,
    # so prefer it; fall back to exe-relative lookup.
    vx_home = Path(os.environ.get("VX_HOME", "")).expanduser()
    if not vx_home:
        vx_home = Path(sys.executable).resolve().parent / "var"
    vx_home = vx_home.resolve()
    hub = vx_home / "models" / "hub"
    db = vx_home / "voxverify.sqlite3"
    if not hub.is_dir() or not db.is_file():
        return []
    snapshots = {d.name: d for d in hub.iterdir() if d.is_dir() and (d / "config.json").is_file()}
    conn = sqlite3.connect(db)
    results = []
    for project, mid, config in conn.execute("SELECT project, id, config FROM vv_models"):
        cfg = json.loads(config)
        path = Path(cfg.get("path", ""))
        if path.name not in snapshots:
            continue
        dest = snapshots[path.name]
        cfg["path"] = str(dest)
        conn.execute("UPDATE vv_models SET config=? WHERE project=? AND id=?",
                     (json.dumps(cfg, ensure_ascii=False, sort_keys=True), project, mid))
        try:
            ok = _fingerprint(dest) == cfg.get("snapshot_sha256")
            note = "" if ok else "fingerprint mismatch — copy is damaged"
        except Exception as exc:  # noqa: BLE001 - report, don't crash startup
            ok, note = False, str(exc)
        results.append((cfg.get("name"), cfg.get("task"), ok, note))
    for project, mid, revision, config in conn.execute(
            "SELECT project, id, revision, config FROM vv_model_revisions"):
        cfg = json.loads(config)
        path = Path(cfg.get("path", ""))
        if path.name in snapshots:
            cfg["path"] = str(snapshots[path.name])
            conn.execute("UPDATE vv_model_revisions SET config=? WHERE project=? AND id=? AND revision=?",
                         (json.dumps(cfg, ensure_ascii=False, sort_keys=True), project, mid, revision))
    conn.commit()
    conn.close()
    return results
