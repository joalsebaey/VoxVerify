"""Admission, durable case execution, and immutable input snapshots."""
import json
import random
import threading
import time
from collections import Counter
from . import media, models, scoring, profiles, statistics, perceptual, limits, transport
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_EXCEPTION
from .db import digest, new_id, pack, transaction

TERMINAL = {"COMPLETE", "PARTIAL", "FAILED", "CANCELLED"}


def require_row(c, sql, args):
    row = c.one(sql, args)
    if not row:
        raise LookupError("Resource not found")
    return row


def make_plan(project, actor, dataset, model_id, verifier=None, policy=None, title="", verifier2=None, primary="standard", bootstrap=None, metric_ids=None, normalization=None):
    reg = models.registry(project)
    if model_id not in reg or verifier and verifier not in reg:
        raise ValueError("Unknown model")
    if primary not in profiles.NAMES:
        raise ValueError("Invalid primary normalization profile")
    config = statistics.settings(bootstrap)
    if verifier2 and (not verifier or verifier2 == verifier or verifier2 not in reg):
        raise ValueError("Select two distinct registered ASR verifiers")
    checkers = [k for k in (verifier, verifier2) if k]
    if len(checkers) == 2 and {k: v for k, v in reg[verifier].items() if k != "name"} == {k: v for k, v in reg[verifier2].items() if k != "name"}:
        raise ValueError("Verifier configurations must be distinct")
    m = reg[model_id]
    metric_config = perceptual.selected(metric_ids or [], m["task"])
    for k in checkers:
        if m["task"] != "tts" or reg[k]["task"] != "stt" or reg[k]["kind"] == "transcript":
            raise ValueError("Verifier must transcribe real audio")
    v = reg.get(verifier)
    with transaction(True) as c:
        ds = require_row(c, "SELECT * FROM vv_datasets WHERE project=? AND id=?", (project, dataset))
        decl = json.loads(ds["declaration"])
        rs = [json.loads(x["body"]) for x in c.all("SELECT body FROM vv_cases WHERE dataset=?", (dataset,))]
        if ds["task"] != m["task"] or v and (m["task"] != "tts" or v["task"] != "stt" or v["kind"] == "transcript"):
            raise ValueError("Task or verifier capabilities do not match")
        for k in (model_id, *checkers):
            if k and reg[k]["kind"] == "rest" and k not in decl.get("allowed_models", []):
                raise ValueError("Dataset has not authorized this external model")
        for r in rs:
            if m.get("languages") and (r.get("language") or "ar").split("-")[0] not in m["languages"]:
                raise ValueError(f"Unsupported language on {r['sample_id']}")
            field = {"waveform": "generated_audio_path", "transcript": m.get("field")}.get(m["kind"])
            if field and field not in r or (m["task"] == "stt" and m["kind"] != "transcript" and not r.get("audio_path")):
                raise ValueError(f"Missing adapter input on {r['sample_id']}")
        if policy:
            if not isinstance(policy, dict) or set(policy)-{"max_wer", "block_critical", "min_raters", "min_per_dialect"}:
                raise ValueError("Unknown policy rule")
            if "max_wer" in policy and (m["task"] != "stt" or type(policy["max_wer"]) not in (int, float) or not 0 <= policy["max_wer"] <= 10):
                raise ValueError("max_wer is a fraction for STT")
            if "block_critical" in policy and (m["task"] != "stt" or policy["block_critical"] is not True):
                raise ValueError("Critical-span gate requires STT and true")
            for k in ("min_raters", "min_per_dialect"):
                if k in policy and (type(policy[k]) != int or not 1 <= policy[k] <= 100):
                    raise ValueError("Invalid policy minimum")
            if "min_raters" in policy and m["task"] != "tts":
                raise ValueError("Listener gate requires TTS")
            if "min_per_dialect" in policy and not decl.get("required_dialects"):
                raise ValueError("Declare required_dialects for a coverage gate")
        body = {"dataset": dataset, "dataset_hash": ds["fingerprint"], "dataset_name": ds["name"], "task": m["task"], "title": str(title or ds["name"])[:120],
                "model_id": model_id, "model": models.public(m), "model_hash": digest(m), "verifier": verifier, "verifier_hash": digest(v) if v else None,
                "remote": any(x and reg[x]["kind"] == "rest" for x in (model_id, verifier)), "scorer": scoring.VERSION,
                "policy": policy or {}, "policy_owner": actor if policy else None, "required_dialects": decl.get("required_dialects", []),
                "planned": len(rs), "dialects": dict(Counter(r.get("dialect") or "Unknown" for r in rs))}
        protocol = {"primary": primary, "normalization": profiles.options(normalization), "version": profiles.VERSION, "aliases": profiles.normalize_aliases(decl.get("code_switch_aliases")),
                    "bootstrap": config, "metrics": metric_config, "verifier_hashes": {k: digest(reg[k]) for k in checkers}}
        body.update(protocol=protocol, protocol_hash=digest(protocol), verifiers=checkers, remote=any(reg[k]["kind"] == "rest" for k in (model_id, *checkers)),
                    remote_replay_safe=any(reg[k]["kind"] == "rest" for k in (model_id, *checkers)) and all(reg[k].get("idempotent", False) for k in (model_id, *checkers) if reg[k]["kind"] == "rest"))
        pid = new_id()
        fp = digest(body)
        c.exec("INSERT INTO vv_plans VALUES (?,?,?,?,?,?)",
               (pid, project, actor, pack(body), fp, time.time()))
        c.log(project, actor, "plan.frozen", pid)
    return dict(id=pid, hash=fp, **body)


def submit(project, actor, plan, key, fp, parent=None):
    if not key or len(key) > 90:
        raise ValueError("Supply an Idempotency-Key of at most 90 characters")
    with transaction(True) as c:
        p = require_row(c, "SELECT * FROM vv_plans WHERE project=? AND id=?", (project, plan))
        if fp != p["fingerprint"]:
            raise RuntimeError("Frozen plan hash changed")
        old = c.one("SELECT * FROM vv_runs WHERE project=? AND actor=? AND idem=?", (project, actor, key))
        if old:
            if old["plan"] != plan or old["parent"] != parent:
                raise RuntimeError("Idempotency key already used for another request")
            return old["id"]
        cfg = json.loads(p["body"])
        original = {}
        if parent:
            prior = require_row(c, "SELECT * FROM vv_runs WHERE id=? AND project=?", (parent, project))
            if prior["state"] not in TERMINAL or prior["plan"] != plan:
                raise RuntimeError("Resume requires a terminal matching run")
            original = {r["sample"]: r for r in c.all("SELECT * FROM vv_jobs WHERE run_id=?", (parent,))}
        rid = new_id()
        c.exec("INSERT INTO vv_runs VALUES (?,?,?,?,?,?,?,?,?)",
               (rid, project, plan, actor, key, "QUEUED", parent, time.time(), None))
        for s in c.all("SELECT sample FROM vv_cases WHERE dataset=?", (cfg["dataset"],)):
            old = original.get(s["sample"])
            preserve = old and old["state"] in ("SUCCEEDED", "UNKNOWN_REMOTE")
            c.exec("INSERT INTO vv_jobs VALUES (?,?,?,?,?,?)", (rid,
                   s["sample"], old["state"] if preserve else "PENDING", 0, 0, old["result"] if preserve else None))
        finish(c, rid)
        c.log(project, actor, "run.submitted", rid)
    return rid


def finish(c, rid):
    run = c.one("SELECT state FROM vv_runs WHERE id=?", (rid,))
    if c.one("SELECT sample FROM vv_jobs WHERE run_id=? AND state IN ('PENDING','ACTIVE')", (rid,)):
        return
    counts = {r["state"]: r["n"]
              for r in c.all("SELECT state,COUNT(*) AS n FROM vv_jobs WHERE run_id=? GROUP BY state", (rid,))}
    if run["state"] in TERMINAL:
        return
    if run["state"] == "CANCELLING" or counts.get("CANCELLED"):
        end = "CANCELLED"
    elif counts.get("FAILED") or counts.get("UNKNOWN_REMOTE"):
        end = "PARTIAL" if counts.get("SUCCEEDED") else "FAILED"
    else:
        end = "COMPLETE"
    c.exec("UPDATE vv_runs SET state=?,ended=? WHERE id=?", (end, time.time(), rid))


def cancel(project, actor, rid):
    with transaction(True) as c:
        r = require_row(c, "SELECT state FROM vv_runs WHERE id=? AND project=?", (rid, project))
        if r["state"] in TERMINAL:
            return r["state"]
        c.exec("UPDATE vv_runs SET state='CANCELLING' WHERE id=?", (rid,))
        c.exec("UPDATE vv_jobs SET state='CANCELLED' WHERE run_id=? AND state='PENDING'", (rid,))
        finish(c, rid)
        c.log(project, actor, "run.cancelled", rid)
        return c.one("SELECT state FROM vv_runs WHERE id=?", (rid,))["state"]


def claim():
    now = time.time()
    with transaction(True) as c:
        expired = c.all("SELECT j.run_id,j.sample,j.generation,r.state AS run_state,p.body FROM vv_jobs j JOIN vv_runs r ON r.id=j.run_id JOIN vv_plans p ON p.id=r.plan WHERE j.state='ACTIVE' AND j.lease<?", (now,))
        for r in expired:
            policy = json.loads(r["body"])
            uncertain = policy["remote"] and (not policy.get("remote_replay_safe")
                                              or r["generation"] >= 4 or r["run_state"] == "CANCELLING")
            state = "UNKNOWN_REMOTE" if uncertain else (
                "CANCELLED" if r["run_state"] == "CANCELLING" else "PENDING")
            c.exec("UPDATE vv_jobs SET state=?,generation=generation+1 WHERE run_id=? AND sample=?",
                   (state, r["run_id"], r["sample"]))
            finish(c, r["run_id"])
        batch = c.one("""SELECT r.id AS run_id,r.project,p.body FROM vv_runs r JOIN vv_plans p ON p.id=r.plan
            WHERE r.state IN ('QUEUED','RUNNING') AND EXISTS
            (SELECT 1 FROM vv_jobs j WHERE j.run_id=r.id AND j.state='PENDING') ORDER BY r.created,r.id""")
        if not batch:
            return None
        row = c.one(
            "SELECT sample,generation FROM vv_jobs WHERE run_id=? AND state='PENDING' ORDER BY sample", (batch["run_id"],))
        row.update(batch)
        row["generation"] += 1
        row["plan"] = json.loads(row.pop("body"))
        row["case"] = json.loads(c.one("SELECT body FROM vv_cases WHERE dataset=? AND sample=?",
                                 (row["plan"]["dataset"], row["sample"]))["body"])
        c.exec("UPDATE vv_jobs SET state='ACTIVE',generation=?,lease=? WHERE run_id=? AND sample=?",
               (row["generation"], now+90, row["run_id"], row["sample"]))
        c.exec("UPDATE vv_runs SET state='RUNNING' WHERE id=?", (row["run_id"],))
        return row


def execute(job):
    p = job["plan"]
    row = job["case"]
    project = job["project"]
    reg = models.registry(project)
    m = reg.get(p["model_id"])
    if not m or digest(m) != p["model_hash"]:
        raise ValueError("Registered model changed after preflight")
    v = reg.get(p["verifier"])
    if p["verifier"] and (not v or digest(v) != p["verifier_hash"]):
        raise ValueError("Verifier changed after preflight")
    protocol = p.get("protocol")
    checkers = p.get("verifiers", [p["verifier"]] if p["verifier"] else [])
    for checker in checkers:
        expected = protocol["verifier_hashes"][checker] if protocol else p["verifier_hash"]
        if checker not in reg or digest(reg[checker]) != expected:
            raise ValueError("Frozen verifier changed")
    key = job["run_id"]+":"+row["sample_id"]
    raw = None
    if row.get("audio_path") and m["kind"] != "transcript":
        with transaction() as c:
            raw = media.body(c, project, row["audio_path"])
    start = time.monotonic()
    out = models.call(m, row, project, key, raw)
    elapsed = time.monotonic()-start
    asset = None
    if p["task"] == "stt":
        result = scoring.lexical(row, out, protocol)
        if protocol:
            result["metrics"] = perceptual.calculate(protocol["metrics"], row, prediction=out)
        if raw is not None:
            result["rtf"] = elapsed/(len(media.decode(raw))/media.RATE)
    else:
        sig = media.signals(out)
        clean = media.clean_wav(out)
        asset = media.stage(project, clean)
        flags = []
        if sig["silence_fraction"] >= .98:
            flags.append("Silent synthesis")
        if sig["clipping_fraction"] > .01:
            flags.append("Clipping heuristic")
        if sig["trailing_silence_s"] >= 1:
            flags.append("Trailing silence")
        result = {"signal": sig, "audio_id": asset["id"], "flags": flags, "critical": []}
        if m["kind"] != "waveform":
            result["rtf"] = elapsed/sig["duration_s"]
        refrow = dict(row, case_type="speech")

        def optional_audio(field):
            if row.get(field):
                with transaction() as c:
                    return media.body(c, project, row[field])
            return None
        reference = optional_audio("reference_audio_path")
        if protocol:
            result["metrics"] = perceptual.calculate(
                protocol["metrics"], row, audio=clean, reference=reference, speaker=optional_audio("speaker_reference_audio_path"))
        if checkers:
            checks = {}
            for index, checker in enumerate(checkers):
                suffix = ":verifier" if index == 0 else ":verifier2"
                control_suffix = ":control" if index == 0 else ":control2"
                evidence = {}
                for channel, content, ending in (("synthesized", clean, suffix), ("human_control", reference, control_suffix)):
                    if content is None:
                        continue
                    try:
                        transcript = models.call(reg[checker], row, project, key+ending, content)
                        evidence[channel] = scoring.lexical(refrow, transcript, protocol)
                    except models.Uncertain:
                        raise
                    except (ValueError, RuntimeError, OSError, ImportError) as exc:
                        if not protocol:
                            raise
                        evidence[channel] = {"reason": "verifier_unavailable", "error_type": type(exc).__name__}
                        if "Verifier evidence incomplete" not in flags:
                            flags.append("Verifier evidence incomplete")
                if index == 0 and "normalized" in evidence["synthesized"]:
                    result["verifier"] = evidence["synthesized"]
                if index == 0 and "normalized" in evidence.get("human_control", {}):
                    result["human_control"] = evidence["human_control"]
                checks[checker] = evidence
            generated = [ch["synthesized"] for ch in checks.values() if "normalized" in ch["synthesized"]]
            if any(ch["normalized"]["word_errors"] for ch in generated):
                flags.append("Verifier mismatch")
            if protocol:
                result["verifiers"] = checks
                if len(checks) > 1:
                    result["verifier_disagreement"] = len({ch["normalized_prediction"] for ch in generated}) > 1 if len(
                        generated) == len(checks) else None
    result["elapsed_s"] = elapsed
    return result, asset


def step():
    job = claim()
    if not job:
        return False
    stopped = threading.Event()

    def heartbeat():
        while not stopped.wait(25):
            with transaction(True) as c:
                c.exec("UPDATE vv_jobs SET lease=? WHERE run_id=? AND sample=? AND generation=? AND state='ACTIVE'",
                       (time.time()+90, job["run_id"], job["sample"], job["generation"]))
    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    asset = None
    provider_calls = []
    context_token = transport.trace.set(provider_calls)
    try:
        result, asset = execute(job)
        state = "SUCCEEDED"
    except models.Uncertain:
        result = {"error": "Provider completion is uncertain. Reconcile manually."}
        state = "UNKNOWN_REMOTE"
    except Exception as exc:
        result = {"error": "Evaluation failed", "type": type(exc).__name__}
        state = "FAILED"
    finally:
        transport.trace.reset(context_token)
        stopped.set()
        thread.join()
    if provider_calls:
        result["provider_calls"] = provider_calls
    with transaction(True) as c:
        cur = c.one("SELECT generation,state FROM vv_jobs WHERE run_id=? AND sample=?",
                    (job["run_id"], job["sample"]))
        if cur["generation"] != job["generation"] or cur["state"] != "ACTIVE":
            return True
        if asset:
            media.record_asset(c, asset)
        c.exec("UPDATE vv_jobs SET state=?,result=?,lease=0 WHERE run_id=? AND sample=?",
               (state, pack(result), job["run_id"], job["sample"]))
        finish(c, job["run_id"])
    return True


def worker(stop=None):
    count = limits.integer("VX_WORKERS", 4, 1, 32)
    stop = stop if stop is not None else threading.Event()

    def consume():
        try:
            from .studio import cleanup
            while not stop.is_set():
                cleanup()
                if not step():
                    stop.wait(.6)
        except BaseException:
            stop.set()
            raise
    with ThreadPoolExecutor(max_workers=count, thread_name_prefix="voxverify") as pool:
        futures = [pool.submit(consume) for _ in range(count)]
        try:
            finished, _ = wait(futures, return_when=FIRST_EXCEPTION)
            for future in finished:
                future.result()
        finally:
            stop.set()


def details(c, project, rid):
    r = require_row(
        c, "SELECT r.*,p.body AS cfg FROM vv_runs r JOIN vv_plans p ON p.id=r.plan WHERE r.id=? AND r.project=?", (rid, project))
    p = json.loads(r.pop("cfg"))
    rows = c.all(
        "SELECT j.sample,j.state,j.result,c.body FROM vv_jobs j JOIN vv_cases c ON c.sample=j.sample AND c.dataset=? WHERE j.run_id=? ORDER BY j.sample", (p["dataset"], rid))
    for x in rows:
        x["case"] = json.loads(x.pop("body"))
        x["result"] = json.loads(x["result"]) if x["result"] else {}
    s = scoring.aggregate(rows)
    if p["task"]=="stt" and p.get("protocol"):
        from .diagnostics import counts
        s["arabic_word_edits"]=counts(rows)
    g = scoring.groups(rows, p["required_dialects"])
    review = c.all("SELECT actor,sample,phase,first_score,ratings FROM vv_reviews WHERE run_id=?", (rid,))
    votes = [x for x in review if x["phase"] == "DONE"]
    rc = Counter()
    for vote in votes:
        dimensions = json.loads(vote["ratings"])
        if vote["first_score"] is not None and all(dimensions.get(k) is not None for k in ("naturalness", "pronunciation", "dialect_fidelity")):
            rc[vote["sample"]] += 1
    why = []
    fail = []
    pol = p["policy"]
    if "max_wer" in pol:
        v = s["normalized"]["wer"]
        if v is None:
            why.append("No eligible speech")
        elif v > pol["max_wer"] and r["state"] == "COMPLETE":
            fail.append("Normalized WER exceeds approved bound")
    if pol.get("block_critical") and s["critical_errors"]:
        fail.append("Protected span mismatch in annotated STT reference")
    if pol.get("block_critical") and s["critical_unresolved"]:
        why.append("Unresolved protected spans")
    if pol.get("block_critical") and not any(x["result"].get("critical") for x in rows):
        why.append("No annotated critical spans scored")
    if "min_raters" in pol and any(rc[x["sample"]] < pol["min_raters"] for x in rows):
        why.append("Required listener coverage incomplete")
    if "min_per_dialect" in pol and any(g["dialect"][k]["succeeded"] < pol["min_per_dialect"] for k in p["required_dialects"]):
        why.append("Required dialect coverage incomplete")
    if r["state"] != "COMPLETE":
        why.append("Execution incomplete")
    outcome = "FAIL" if fail else "UNRATED" if not pol else "INCONCLUSIVE" if why else "PASS"
    dimensions = default_ratings(votes)
    review_info = {"assigned": len(review), "complete": len(votes), "means": dimensions}
    if p.get("protocol") and r["state"] in TERMINAL:
        cfg = p["protocol"]["bootstrap"]
        if p["task"] == "stt":
            s["confidence_intervals"] = statistics.error_intervals(rows, cfg)
            statistics.dialect_intervals(rows, g, cfg)
            s["human_association"] = statistics.stt_association(rows, p["model_id"])
        else:
            review_info.update(statistics.listening(rows, votes, cfg))
    decisions = c.all(
        "SELECT disposition,reason,snapshot,created FROM vv_decisions WHERE project=? AND run_id=? ORDER BY created DESC", (project, rid))
    return {"id": rid, "state": r["state"], "created": r["created"], "ended": r["ended"], "parent": r["parent"], "plan_id": r["plan"], "plan": p, "rows": rows, "summary": s, "groups": g, "policy": outcome,
            "reasons": fail+why, "reviews": review_info, "decisions": [{**x, "snapshot": json.loads(x["snapshot"])} for x in decisions]}


def default_ratings(votes):
    dimensions = {}
    for key in ("intelligibility", "pronunciation", "naturalness", "dialect_fidelity"):
        by_clip = {}
        for v in votes:
            score = v["first_score"] if key == "intelligibility" else json.loads(v["ratings"]).get(key)
            if score is not None:
                by_clip.setdefault(v["sample"], []).append(score)
        dimensions[key] = (sum(sum(x)/len(x) for x in by_clip.values())/len(by_clip)) if by_clip else None
    return dimensions


def compare(a, b):
    if a["plan"]["dataset_hash"] != b["plan"]["dataset_hash"] or a["plan"]["task"] != b["plan"]["task"] or a["plan"]["scorer"] != b["plan"]["scorer"] or a["plan"]["verifier_hash"] != b["plan"]["verifier_hash"]:
        raise ValueError("Inputs or scoring protocols are incompatible")
    if a["plan"].get("protocol_hash") != b["plan"].get("protocol_hash"):
        raise ValueError("Frozen normalization, verifier, metric or bootstrap protocols differ")
    ix = {r["sample"]: r for r in a["rows"]}
    iy = {r["sample"]: r for r in b["rows"]}
    both = sorted(k for k in ix.keys() & iy.keys() if ix[k]["state"] == iy[k]["state"] == "SUCCEEDED")
    x = scoring.aggregate([ix[k] for k in both])
    y = scoring.aggregate([iy[k] for k in both])
    w1, w2 = x["normalized"]["wer"], y["normalized"]["wer"]
    measured = {}
    for name in a["plan"].get("protocol", {}).get("metrics", {}):
        pairs = [(ix[k]["result"].get("metrics", {}).get(name, {}).get("value"), iy[k]
                  ["result"].get("metrics", {}).get(name, {}).get("value")) for k in both]
        pairs = [(v, w) for v, w in pairs if v is not None and w is not None]
        measured[name] = {"n": len(pairs), "baseline": sum(v for v, w in pairs)/len(pairs)
                          if pairs else None, "candidate": sum(w for v, w in pairs)/len(pairs) if pairs else None}
    delta = statistics.error_intervals([ix[k] for k in both], a["plan"]["protocol"]["bootstrap"], iy) if a["plan"].get(
        "protocol") and a["plan"]["task"] == "stt" else {}
    return {"metric_pairs": measured, "paired_intervals": delta, "task": a["plan"]["task"], "baseline": a["summary"], "candidate": b["summary"], "paired": len(both), "unmatched": sorted((ix.keys() | iy.keys())-set(both)),
            "baseline_paired": x, "candidate_paired": y, "wer_delta": w2-w1 if w1 is not None and w2 is not None else None}
