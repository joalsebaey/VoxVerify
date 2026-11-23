from .oidc import install as install_oidc
import hashlib
import json
import os
import random
import secrets
import threading
import time
import zipfile
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict
from . import datasets, imports, media, models, reports, runs, perceptual
from .db import create_user, digest, new_id, pack, password_hash, password_ok, transaction

app = FastAPI(title="VoxVerify", version="0.4.0")
STATIC = Path(__file__).parent/"static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")
BASE = "/api/v1/projects/{project}"
COOKIE = "voxverify_session"
DUMMY = password_hash(secrets.token_urlsafe(24))
login_attempts = defaultdict(deque)
login_lock = threading.Lock()
def secure(): return os.environ.get("VX_COOKIE_SECURE", "0") == "1"


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Data):
    username: str = Field(max_length=90)
    password: str = Field(max_length=512)


class Plan(Data):
    dataset: str
    model_id: str
    verifier: str | None = None
    verifier2: str | None = None
    primary: Literal["strict", "standard", "lenient"] = "standard"
    bootstrap: dict | None = None
    normalization: dict | None = None
    metric_ids: list[str] = Field(default_factory=list, max_length=8)
    title: str = Field(default="", max_length=120)
    policy: dict | None = None


class SourceObject(Data):
    name: str = Field(min_length=1, max_length=100)
    task: Literal["stt", "tts"]
    key: str = Field(min_length=1, max_length=1024)
    version_id: str | None = Field(default=None, max_length=512)


class Submit(Data):
    plan_id: str
    plan_hash: str


class Compare(Data):
    baseline: str
    candidate: str


class Panel(Data):
    run_id: str
    reviewer_id: str
    limit: int = Field(default=10, ge=1, le=100)
    seed: int = 17


class Ratings(Data):
    intelligibility: int | None = Field(default=None, ge=1, le=5)
    pronunciation: int | None = Field(default=None, ge=1, le=5)
    naturalness: int | None = Field(default=None, ge=1, le=5)
    dialect_fidelity: int | None = Field(default=None, ge=1, le=5)


class Decision(Data):
    run_id: str
    disposition: Literal["approve", "hold", "reject"]
    reason: str = Field(min_length=1, max_length=800)
    snapshot: str


class Member(Data):
    username: str = Field(min_length=1, max_length=90)
    role: Literal["lead", "tester", "reviewer", "viewer"]


@app.middleware("http")
async def headers(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("sec-fetch-site") == "cross-site":
        return JSONResponse({"detail": "Cross-site mutation denied"}, 403)
    if request.headers.get("content-length", "").isdigit() and int(request.headers["content-length"]) > datasets.LIMIT+1000000:
        return JSONResponse({"detail": "Request exceeds upload limit"}, 413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ValueError)
async def bad(req, e): return JSONResponse({"detail": str(e)}, 422)
@app.exception_handler(LookupError)
async def absent(req, e): return JSONResponse({"detail": "Resource unavailable"}, 404)
@app.exception_handler(RuntimeError)
async def conflict(req, e): return JSONResponse({"detail": str(e)}, 409)


@app.get("/", include_in_schema=False)
def index(): return FileResponse(STATIC/"index.html")


@app.get("/health")
def health():
    with transaction() as c:
        c.one("SELECT 1 AS ok")
    return {"status": "ready"}


def token_hash(v): return hashlib.sha256(v.encode()).hexdigest()


def open_session(uid):
    token = secrets.token_urlsafe(36)
    csrf = secrets.token_urlsafe(24)
    with transaction(True) as c:
        c.exec("DELETE FROM vv_sessions WHERE expires<?", (time.time(),))
        c.exec("INSERT INTO vv_sessions VALUES (?,?,?,?)", (token_hash(token), uid, csrf, time.time()+8*3600))
    return token, csrf


@app.post("/api/auth/login")
def login(item: Login, req: Request, res: Response):
    origin = req.client.host if req.client else "local"
    with login_lock:
        tries = login_attempts[origin]
        now = time.monotonic()
        while tries and now-tries[0] > 300:
            tries.popleft()
        if len(tries) >= 15:
            raise HTTPException(429, "Too many sign-in attempts. Try again later.")
        tries.append(now)
    with transaction() as c:
        user = c.one("SELECT * FROM vv_users WHERE username=?", (item.username,))
    ok = password_ok(item.password, user["passhash"] if user and user["passhash"] else DUMMY)
    if not ok or not user or not user["passhash"]:
        raise HTTPException(401, "Invalid username or password")
    token, csrf = open_session(user["id"])
    res.set_cookie(COOKIE, token, max_age=28800, httponly=True, secure=secure(), samesite="strict")
    return {"csrf": csrf}


def actor(req: Request):
    token = req.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Sign in to continue")
    with transaction() as c:
        a = c.one("SELECT u.id,u.username,s.csrf FROM vv_sessions s JOIN vv_users u ON u.id=s.actor WHERE s.token=? AND s.expires>?",
                  (token_hash(token), time.time()))
    if not a:
        raise HTTPException(401, "Session expired")
    if req.method not in ("GET", "HEAD", "OPTIONS") and not secrets.compare_digest(req.headers.get("X-CSRF-Token", ""), a["csrf"]):
        raise HTTPException(403, "Refresh the page and retry")
    return a


@app.get("/api/auth/me")
def me(a=Depends(actor)):
    with transaction() as c:
        projects = c.all(
            "SELECT p.id,p.name,m.role FROM vv_projects p JOIN vv_members m ON m.project=p.id WHERE m.actor=? ORDER BY p.name", (a["id"],))
    return {**a, "projects": projects}


@app.post("/api/auth/logout")
def logout(req: Request, res: Response, a=Depends(actor)):
    with transaction(True) as c:
        c.exec("DELETE FROM vv_sessions WHERE token=?", (token_hash(req.cookies[COOKIE]),))
    res.delete_cookie(COOKIE)
    return {"ok": True}


def scope(*allowed):
    def check(project: str, a=Depends(actor)):
        with transaction() as c:
            m = c.one("SELECT role FROM vv_members WHERE project=? AND actor=?", (project, a["id"]))
        if not m:
            raise HTTPException(404, "Project unavailable")
        if m["role"] not in allowed:
            raise HTTPException(403, "Your project role does not allow this action")
        return dict(a, role=m["role"])
    return check


analysis_role = scope("lead", "tester")
lead = scope("lead")
reviewer = scope("reviewer")
anyrole = scope("lead", "tester", "viewer", "reviewer")


@app.get(BASE+"/models")
def get_models(project: str, a=Depends(analysis_role)):
    return [{"id": k, **models.public(m)} for k, m in models.registry(project).items()]


@app.get(BASE+"/datasets")
def get_datasets(project: str, a=Depends(analysis_role)):
    with transaction() as c:
        rows = c.all("SELECT d.id,d.name,d.task,d.created,d.fingerprint,d.declaration,(SELECT COUNT(*) FROM vv_cases k WHERE k.dataset=d.id) AS total FROM vv_datasets d WHERE d.project=? ORDER BY d.created DESC", (project,))
        for row in rows:
            row["required_dialects"] = json.loads(row.pop("declaration")).get("required_dialects", [])
        return rows


@app.post(BASE+"/datasets", status_code=201)
def upload(project: str, name: str = Form(), task: Literal["stt", "tts"] = Form(), file: UploadFile = File(), a=Depends(analysis_role)):
    try:
        sid = datasets.ingest(project, a["id"], name, task, file.filename or "", file.file)
    except (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid archive or UTF-8 manifest") from exc
    return {"id": sid}


@app.get(BASE+"/options")
def options(project: str, a=Depends(analysis_role)):
    return {"normalization_defaults": runs.profiles.DEFAULTS, "limits": {"cases": datasets.MAX_CASES, "upload_bytes": datasets.LIMIT, "audio_bytes": media.MAX_FILE, "audio_seconds": media.MAX_SECONDS},
            "s3_import": bool(imports.location(project)), "metrics": [{"id": k, "kind": v["kind"], "revision": v["revision"], "family": perceptual.FAMILIES[v["kind"]], "task": perceptual.TASK[perceptual.FAMILIES[v["kind"]]]} for k, v in perceptual.registry().items()]}


@app.post(BASE+"/imports/s3", status_code=201)
def import_object(project: str, item: SourceObject, a=Depends(analysis_role)):
    try:
        version = imports.from_s3(project, a["id"], item.name, item.task, item.key, item.version_id)
    except (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid S3 dataset bundle") from exc
    return {"id": version}


@app.get(BASE+"/examples/{task}")
def example(project: str, task: Literal["stt", "tts", "arabic-tts", "profile-checks"], a=Depends(analysis_role)):
    return FileResponse(Path(__file__).parent.parent/"examples"/(task+".zip"), filename=task+"-example.zip")


@app.post(BASE+"/plans", status_code=201)
def plan(project: str, item: Plan, a=Depends(analysis_role)):
    if item.policy and a["role"] != "lead":
        raise HTTPException(403, "A lead must approve quality rules")
    return runs.make_plan(project, a["id"], item.dataset, item.model_id, item.verifier, item.policy, item.title, item.verifier2, item.primary, item.bootstrap, item.metric_ids, item.normalization)


@app.post(BASE+"/runs", status_code=202)
def submit(project: str, item: Submit, res: Response, idempotency_key: str = Header(alias="Idempotency-Key"), a=Depends(analysis_role)):
    rid = runs.submit(project, a["id"], item.plan_id, idempotency_key, item.plan_hash)
    res.headers["Location"] = f"/api/v1/projects/{project}/runs/{rid}"
    return {"id": rid}


@app.get(BASE+"/runs")
def list_runs(project: str, a=Depends(analysis_role)):
    with transaction() as c:
        out = c.all("SELECT r.id,r.state,r.created,r.ended,p.body FROM vv_runs r JOIN vv_plans p ON p.id=r.plan WHERE r.project=? ORDER BY r.created DESC", (project,))
        for r in out:
            p = json.loads(r.pop("body"))
            r.update(title=p["title"], task=p["task"], model=p["model"]["name"], planned=p["planned"])
    return out


@app.get(BASE+"/runs/{rid}")
def run(project: str, rid: str, limit: int | None = Query(None, ge=1, le=250), offset: int = Query(0, ge=0),
        q: str = Query("", max_length=200), flagged: bool = False, a=Depends(analysis_role)):
    with transaction() as c:
        d = runs.details(c, project, rid)
    d["snapshot_id"] = reports.snapshot(d)["id"]
    if limit is not None:
        needle = q.casefold()
        filtered = [row for row in d["rows"] if (not flagged or row["result"].get("flags") or row["state"] in ("FAILED", "UNKNOWN_REMOTE"))
                    and (not needle or needle in " ".join([row["sample"], row["case"].get("dialect", ""), row["case"]["reference_text"]]).casefold())]
        d["page"] = {"offset": offset, "limit": limit, "total": len(filtered)}
        d["rows"] = filtered[offset:offset+limit]
    return d


@app.post(BASE+"/runs/{rid}/cancel")
def cancel(project: str, rid: str, a=Depends(analysis_role)): return {
    "state": runs.cancel(project, a["id"], rid)}


@app.post(BASE+"/runs/{rid}/resume", status_code=202)
def resume(project: str, rid: str, idempotency_key: str = Header(alias="Idempotency-Key"), a=Depends(analysis_role)):
    with transaction() as c:
        r = runs.require_row(
            c, "SELECT r.plan,p.fingerprint FROM vv_runs r JOIN vv_plans p ON p.id=r.plan WHERE r.id=? AND r.project=?", (rid, project))
    return {"id": runs.submit(project, a["id"], r["plan"], idempotency_key, r["fingerprint"], rid)}


@app.post(BASE+"/comparisons")
def compare(project: str, item: Compare, a=Depends(analysis_role)):
    with transaction() as c:
        return runs.compare(runs.details(c, project, item.baseline), runs.details(c, project, item.candidate))


@app.get(BASE+"/runs/{rid}/export")
def export(project: str, rid: str, profile: Literal["restricted", "redacted"] = "restricted", a=Depends(analysis_role)):
    with transaction(True) as c:
        d = runs.details(c, project, rid)
        c.log(project, a["id"], "report."+profile, rid)
    if profile == "redacted":
        return JSONResponse(reports.redacted(d), headers={"Content-Disposition": "attachment; filename=redacted-summary.json"})
    return Response(reports.bundle(d), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="voxverify-{rid[:8]}.zip"'})


@app.post(BASE+"/decisions", status_code=201)
def decide(project: str, item: Decision, a=Depends(lead)):
    with transaction(True) as c:
        d = runs.details(c, project, item.run_id)
        if d["state"] not in runs.TERMINAL:
            raise RuntimeError("Wait for execution to finish")
        s = reports.snapshot(d)
        if item.snapshot != s["id"]:
            raise RuntimeError("Evidence changed. Refresh before signing.")
        did = new_id()
        c.exec("INSERT INTO vv_decisions VALUES (?,?,?,?,?,?,?,?)", (did, project,
               item.run_id, a["id"], item.disposition, item.reason, pack(s), time.time()))
        c.log(project, a["id"], "decision."+item.disposition, did)
    return {"id": did}


@app.get(BASE+"/publications")
def published(project: str, a=Depends(scope("viewer", "lead", "tester"))):
    with transaction() as c:
        all_rows = c.all(
            "SELECT snapshot,created,run_id,disposition FROM vv_decisions WHERE project=? ORDER BY created DESC", (project,))
    seen = set()
    out = []
    for r in all_rows:
        if r["run_id"] in seen:
            continue
        seen.add(r["run_id"])
        if r["disposition"] == "approve":
            out.append({"created": r["created"], **json.loads(r["snapshot"])["redacted"]})
    return out


@app.get(BASE+"/members")
def members(project: str, a=Depends(lead)):
    with transaction() as c:
        return c.all("SELECT u.id,u.username,m.role FROM vv_members m JOIN vv_users u ON u.id=m.actor WHERE m.project=? ORDER BY u.username", (project,))


@app.post(BASE+"/members")
def member(project: str, item: Member, a=Depends(lead)):
    with transaction(True) as c:
        u = runs.require_row(c, "SELECT id FROM vv_users WHERE username=?", (item.username,))
        if u["id"] == a["id"] and item.role != "lead":
            raise ValueError("Use another lead to change your own role")
        prior = c.one("SELECT role FROM vv_members WHERE project=? AND actor=?", (project, u["id"]))
        if prior:
            c.exec("UPDATE vv_members SET role=? WHERE project=? AND actor=?", (item.role, project, u["id"]))
        else:
            c.exec("INSERT INTO vv_members VALUES (?,?,?)", (project, u["id"], item.role))
        c.log(project, a["id"], "member."+item.role, u["id"])
    return {"ok": True}


@app.post(BASE+"/panels", status_code=201)
def panel(project: str, item: Panel, a=Depends(lead)):
    with transaction(True) as c:
        r = runs.details(c, project, item.run_id)
        if r["plan"]["task"] != "tts" or r["state"] not in runs.TERMINAL:
            raise ValueError("Choose a completed TTS run")
        m = runs.require_row(c, "SELECT role FROM vv_members WHERE project=? AND actor=?",
                             (project, item.reviewer_id))
        if m["role"] != "reviewer":
            raise ValueError("Choose a project reviewer")
        choices = [x for x in r["rows"] if x["state"] == "SUCCEEDED" and x["result"].get("audio_id")]
        rng = random.Random(str(item.seed)+item.reviewer_id)
        rng.shuffle(choices)
        added = 0
        for x in choices[:item.limit]:
            if c.one("SELECT id FROM vv_reviews WHERE run_id=? AND sample=? AND actor=?", (item.run_id, x["sample"], item.reviewer_id)):
                continue
            c.exec("INSERT INTO vv_reviews VALUES (?,?,?,?,?,?,?,?)", (new_id(), project,
                   item.run_id, x["sample"], item.reviewer_id, "FIRST", None, None))
            added += 1
        c.log(project, a["id"], "panel.assigned", item.run_id)
    return {"assigned": added}


def assigned(c, project, uid, aid):
    row = runs.require_row(c, "SELECT v.*,j.result,p.body AS cfg FROM vv_reviews v JOIN vv_jobs j ON j.run_id=v.run_id AND j.sample=v.sample JOIN vv_runs r ON r.id=j.run_id JOIN vv_plans p ON p.id=r.plan WHERE v.id=? AND v.project=? AND v.actor=?", (aid, project, uid))
    ds = json.loads(row.pop("cfg"))["dataset"]
    row["body"] = runs.require_row(
        c, "SELECT body FROM vv_cases WHERE dataset=? AND sample=?", (ds, row["sample"]))["body"]
    return row


@app.get(BASE+"/assignments")
def inbox(project: str, a=Depends(reviewer)):
    with transaction() as c:
        return c.all("SELECT id,phase FROM vv_reviews WHERE project=? AND actor=? ORDER BY id", (project, a["id"]))


@app.get(BASE+"/assignments/{aid}")
def task(project: str, aid: str, a=Depends(reviewer)):
    with transaction() as c:
        r = assigned(c, project, a["id"], aid)
    row = json.loads(r["body"])
    out = {"id": aid, "phase": r["phase"], "media": f"/api/v1/projects/{project}/assignments/{aid}/media"}
    if r["phase"] != "FIRST":
        out.update(reference_text=row["reference_text"], dialect=row.get("dialect", "Unknown"))
    return out


def audio_response(data, req):
    import re
    info = {"Accept-Ranges": "bytes"}
    size = len(data)
    rang = req.headers.get("range")
    if not rang:
        return Response(data, media_type="audio/wav", headers=info)
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", rang)
    if not m or not any(m.groups()):
        raise HTTPException(416, "Invalid range")
    lo, hi = m.groups()
    start = int(lo) if lo else max(0, size-int(hi))
    end = min(int(hi), size-1) if lo and hi else size-1
    if start > end or start >= size:
        raise HTTPException(416, "Invalid range", headers={"Content-Range": f"bytes */{size}"})
    info["Content-Range"] = f"bytes {start}-{end}/{size}"
    return Response(data[start:end+1], 206, media_type="audio/wav", headers=info)


@app.get(BASE+"/assignments/{aid}/media")
def blind_audio(project: str, aid: str, req: Request, a=Depends(reviewer)):
    with transaction(True) as c:
        r = assigned(c, project, a["id"], aid)
        data = media.body(c, project, json.loads(r["result"])["audio_id"])
        c.log(project, a["id"], "blind.play", aid)
    return audio_response(data, req)


@app.get(BASE+"/assets/{asset}/media")
def listen(project: str, asset: str, req: Request, a=Depends(analysis_role)):
    with transaction(True) as c:
        runs.require_row(c, "SELECT id FROM vv_assets WHERE project=? AND id=?", (project, asset))
        data = media.body(c, project, asset)
        c.log(project, a["id"], "audio.play", asset)
    return audio_response(media.clean_wav(data), req)


@app.post(BASE+"/assignments/{aid}/ratings")
def rate(project: str, aid: str, item: Ratings, a=Depends(reviewer)):
    data = item.model_dump(exclude_unset=True)
    with transaction(True) as c:
        r = assigned(c, project, a["id"], aid)
        if r["phase"] == "FIRST" and set(data) == {"intelligibility"}:
            c.exec("UPDATE vv_reviews SET phase='DIMENSIONS',first_score=? WHERE id=?", (item.intelligibility, aid))
        elif r["phase"] == "DIMENSIONS" and set(data) == {"naturalness", "pronunciation", "dialect_fidelity"}:
            c.exec("UPDATE vv_reviews SET phase='DONE',ratings=? WHERE id=?", (pack(data), aid))
        else:
            raise RuntimeError("Wrong phase or duplicate rating")
        c.log(project, a["id"], "rating.submitted", aid)
    return {"ok": True}


install_oidc(app, COOKIE, open_session)

from . import studio
studio.install(app,BASE,analysis_role,lead,scope("lead","tester","reviewer"))

from . import hub
hub.install(app, BASE, lead)
