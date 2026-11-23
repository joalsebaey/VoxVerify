"""Small transactional repository shared by the local and SQL Server profiles."""
import base64
import contextlib
import hashlib
import json
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path


def home():
    return Path(os.environ.get("VX_HOME", "./var")).resolve()


def new_id():
    return str(uuid.uuid4())


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(value):
    return hashlib.sha256(pack(value).encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1)
    return salt + "." + base64.b64encode(key).decode()


def password_ok(password, stored):
    return secrets.compare_digest(stored, password_hash(password, stored.split(".")[0]))


def sqlserver():
    return bool(os.environ.get("VX_SQLSERVER_DSN"))


# K = indexed short string, T = long Unicode text, R = seconds, I = integer.
TABLES = {
    "model_revisions":"project K NOT NULL,id K NOT NULL,revision K NOT NULL,config T NOT NULL,actor K NOT NULL,created R NOT NULL,PRIMARY KEY(project,id,revision)",
    "models":"project K NOT NULL,id K NOT NULL,config T NOT NULL,created_by K NOT NULL,status K NOT NULL, PRIMARY KEY(project,id)",
    "preferences":"id K PRIMARY KEY,project K NOT NULL,vote K NOT NULL,voices T NOT NULL",
    "clips":"id K PRIMARY KEY,project K NOT NULL,actor K NOT NULL,expires R NOT NULL,body T NOT NULL,audio T NOT NULL",
    "ab":"id K PRIMARY KEY,project K NOT NULL,actor K NOT NULL,expires R NOT NULL,choices T NOT NULL,vote K",
    "federated": "identity_key K PRIMARY KEY, actor K NOT NULL",
    "oidc_state": "id K PRIMARY KEY, browser K NOT NULL, nonce K NOT NULL, verifier T NOT NULL, expires R NOT NULL",
    "users": "id K PRIMARY KEY, username K UNIQUE NOT NULL, passhash T, operator I NOT NULL",
    "members": "project K NOT NULL, actor K NOT NULL, role K NOT NULL, PRIMARY KEY(project,actor)",
    "projects": "id K PRIMARY KEY, name T NOT NULL",
    "sessions": "token K PRIMARY KEY, actor K NOT NULL, csrf K NOT NULL, expires R NOT NULL",
    "datasets": "id K PRIMARY KEY, project K NOT NULL, name T NOT NULL, task K NOT NULL, fingerprint K NOT NULL, declaration T NOT NULL, created R NOT NULL",
    "cases": "dataset K NOT NULL, sample K NOT NULL, body T NOT NULL, PRIMARY KEY(dataset,sample)",
    "assets": "id K PRIMARY KEY, project K NOT NULL, object_key K NOT NULL, sha K NOT NULL, size I NOT NULL, created R NOT NULL",
    "plans": "id K PRIMARY KEY, project K NOT NULL, actor K NOT NULL, body T NOT NULL, fingerprint K NOT NULL, created R NOT NULL",
    "runs": "id K PRIMARY KEY, project K NOT NULL, plan K NOT NULL, actor K NOT NULL, idem K NOT NULL, state K NOT NULL, parent K, created R NOT NULL, ended R, UNIQUE(project,actor,idem)",
    "jobs": "run_id K NOT NULL, sample K NOT NULL, state K NOT NULL, generation I NOT NULL, lease R NOT NULL, result T, PRIMARY KEY(run_id,sample)",
    "reviews": "id K PRIMARY KEY, project K NOT NULL, run_id K NOT NULL, sample K NOT NULL, actor K NOT NULL, phase K NOT NULL, first_score I, ratings T, UNIQUE(run_id,sample,actor)",
    "decisions": "id K PRIMARY KEY, project K NOT NULL, run_id K NOT NULL, actor K NOT NULL, disposition K NOT NULL, reason T NOT NULL, snapshot T NOT NULL, created R NOT NULL",
    "audit": "id K PRIMARY KEY, project K, actor K, action K NOT NULL, resource K, created R NOT NULL"
}


class Conn:
    def __init__(self, raw):
        self.raw = raw

    def exec(self, sql, args=()):
        if sqlserver():
            import re
            sql = re.sub(r"\b(plan|role|operator|size)\b", r"[\1]", sql)
        return self.raw.cursor().execute(sql, tuple(args))

    def all(self, sql, args=()):
        cur = self.exec(sql, args)
        fields = [x[0] for x in cur.description]
        return [dict(zip(fields, r)) for r in cur.fetchall()]

    def one(self, sql, args=()):
        cur = self.exec(sql, args)
        fields = [x[0] for x in cur.description]
        row = cur.fetchone()
        return dict(zip(fields, row)) if row else None

    def log(self, project, actor, action, resource):
        self.exec("INSERT INTO vv_audit VALUES (?,?,?,?,?,?)",
                  (new_id(), project, actor, action, resource, time.time()))


@contextlib.contextmanager
def transaction(write=False):
    if sqlserver():
        import pyodbc
        raw = pyodbc.connect(os.environ["VX_SQLSERVER_DSN"], autocommit=False, timeout=15)
    else:
        home().mkdir(mode=0o700, parents=True, exist_ok=True)
        raw = sqlite3.connect(home()/"voxverify.sqlite3", timeout=20, isolation_level=None)
        raw.execute("PRAGMA busy_timeout=20000")
    c = Conn(raw)
    try:
        if sqlserver():
            if write:
                c.exec("IF @@TRANCOUNT=0 BEGIN TRANSACTION")
                c.exec("""DECLARE @r int; EXEC @r=sp_getapplock @Resource='VoxVerify.write',
                @LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=20000;
                IF @r<0 THROW 51000,'Workspace busy',1;""")
        else:
            raw.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c
        raw.commit()
    except BaseException:
        raw.rollback()
        raise
    finally:
        raw.close()


def init_db():
    import re
    with transaction(True) as c:
        for name, columns in TABLES.items():
            types = {"K": "NVARCHAR(100)", "T": "NVARCHAR(MAX)", "R": "FLOAT", "I": "INT"} if sqlserver() else {
                "K": "TEXT", "T": "TEXT", "R": "REAL", "I": "INTEGER"}
            columns = re.sub(r"\b(K|T|R|I)\b", lambda m: types[m.group()], columns)
            table = "vv_"+name
            stmt = (f"IF OBJECT_ID('{table}','U') IS NULL CREATE TABLE {table} " if sqlserver(
            ) else f"CREATE TABLE IF NOT EXISTS {table} ")
            c.exec(stmt+"("+columns+")")
        for index, table, columns in (("vv_jobs_queue", "vv_jobs", "run_id,state,sample"), ("vv_jobs_leases", "vv_jobs", "state,lease")):
            if sqlserver():
                c.exec(
                    f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name=? AND object_id=OBJECT_ID(?)) CREATE INDEX {index} ON {table} ({columns})", (index, table))
            else:
                c.exec(f"CREATE INDEX IF NOT EXISTS {index} ON {table} ({columns})")
        if not c.one("SELECT id FROM vv_projects WHERE id=?", ("speech-lab",)):
            c.exec("INSERT INTO vv_projects VALUES (?,?)", ("speech-lab", "Speech QA Lab"))
    if not sqlserver():
        with contextlib.closing(sqlite3.connect(home()/"voxverify.sqlite3")) as c:
            c.execute("PRAGMA journal_mode=WAL")


def create_user(username, password, role="lead", project="speech-lab", operator=False):
    if role not in {"lead", "tester", "reviewer", "viewer"} or not 1 <= len(username) <= 90 or len(password) < 12:
        raise ValueError("Choose a valid role, a username and a password of at least 12 characters.")
    with transaction(True) as c:
        if not c.one("SELECT id FROM vv_projects WHERE id=?", (project,)):
            raise ValueError("Unknown project")
        if c.one("SELECT id FROM vv_users WHERE username=?", (username,)):
            raise ValueError("Username already exists")
        uid = new_id()
        c.exec("INSERT INTO vv_users VALUES (?,?,?,?)", (uid, username, password_hash(password), int(operator)))
        c.exec("INSERT INTO vv_members VALUES (?,?,?)", (project, uid, role))
    return uid
