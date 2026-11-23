import csv
import hashlib
import io
import json
import zipfile
from openpyxl import Workbook
from .db import digest


def neutral(v):
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
        return "'"+v
    return v


def csv_bytes(columns, rows):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([neutral(x) for x in row])
    return ("\ufeff"+buf.getvalue()).encode()


def redacted(d):
    s = d["summary"]
    # Small cohorts show only the execution state and the policy outcome.
    out = {"execution": d["state"], "policy": d["policy"], "task": d["plan"]["task"]}
    if s["planned"] >= 3:
        out.update(planned=s["planned"], succeeded=s["succeeded"], flagged=s["flagged"])
        if s["succeeded"] >= 3:
            out.update(normalized_wer=s["normalized"]["wer"], normalized_cer=s["normalized"]["cer"])
    return out


def bundle(d):
    rows = d["rows"]
    summary = d["summary"]
    if len(rows) != sum(summary["states"].values()):
        raise ValueError("Case counts do not reconcile")
    cases = []
    defects = []
    cohorts = []
    for r in rows:
        case, out = r["case"], r["result"]
        n = out.get("normalized", {})
        cases.append([r["sample"], r["state"], case.get("dialect"), case.get("condition"), case["reference_text"], out.get("prediction"),
                      out.get("normalized_reference"), out.get("normalized_prediction"), out.get(
                          "raw", {}).get("wer"), n.get("wer"), n.get("cer"),
                      out.get("signal", {}).get("duration_s"), out.get("elapsed_s"), out.get("rtf"), out.get("audio_id"), out.get("error")])
        defects.extend([r["sample"], label, json.dumps(out.get("critical", []), ensure_ascii=False)]
                       for label in out.get("flags", []))
    for key, groups in d["groups"].items():
        for group, v in groups.items():
            w_interval = v.get("intervals", {}).get("wer", {})
            c_interval = v.get("intervals", {}).get("cer", {})
            cohorts.append([key, group, v["planned"], v["succeeded"], v["normalized"]
                           ["wer"], v["normalized"]["cer"], v["flagged"], w_interval.get("low"), w_interval.get("high"), c_interval.get("low"), c_interval.get("high"), w_interval.get("unit"), w_interval.get("units")])
    tables = {"Cases": (["sample_id", "execution", "dialect", "condition", "reference", "hypothesis", "normalized_reference", "normalized_hypothesis", "raw_wer", "normalized_wer", "normalized_cer", "output_seconds", "adapter_seconds", "rtf", "audio_id", "error"], cases),
              "Errors": (["sample_id", "flag", "critical_evidence"], defects),
              "Conditions": (["dimension", "value", "planned", "scored_success", "wer", "cer", "flagged", "wer_ci_low", "wer_ci_high", "cer_ci_low", "cer_ci_high", "resampling_unit", "unit_count"], cohorts)}
    tracks = []
    learned = []
    verifiers = []
    intervals = []
    agreement = []
    association = []
    for row in rows:
        out = row["result"]
        for name in ("raw", "strict", "standard", "lenient", "code_switch"):
            if name in out:
                v = out[name]
                tracks.append([row["sample"], name, v["words"], v["word_errors"],
                              v["wer"], v["chars"], v["char_errors"], v["cer"]])
        for key, v in out.get("metrics", {}).items():
            learned.append([row["sample"], key, v["family"], v["value"], v["reason"]])
        for key, v in out.get("verifiers", {}).items():
            for channel, result in v.items():
                n = result.get("normalized", {})
                verifiers.append([row["sample"], key, channel, result.get("prediction"), n.get(
                    "word_errors"), n.get("words"), n.get("wer"), result.get("reason")])

    def ci(name, v):
        intervals.append([name, v["estimate"], v["low"], v["high"], v["confidence"], v["unit"],
                         v["units"], v["cases"], v["replicates"], v["seed"], v["reason"]])
    for name, v in summary.get("confidence_intervals", {}).items():
        ci(name, v)
    for dim, v in d["reviews"].get("dimensions", {}).items():
        ci(dim+"_mos", v["mos"])
        agreement.extend([dim, *x["reviewers"], x["overlap"], x["kappa"], x["reason"]]
                         for x in v["agreement"]["pairs"])
    for dim, values in dict(d["reviews"].get("meta_evaluation", {}), **{"stt_adequacy": summary.get("human_association", {})}).items():
        for key, v in values.items():
            association.append([dim, key, v["n"], v["spearman"], v["pearson"], v["reason"]])
    tables.update({
        "Profiles": (["case", "profile", "reference_words", "word_errors", "wer", "reference_chars", "char_errors", "cer"], tracks),
        "Automatic metrics": (["case", "provider", "family", "score", "unavailable_reason"], learned),
        "Verifiers": (["case", "verifier", "channel", "transcript", "word_errors", "reference_words", "wer", "unavailable_reason"], verifiers),
        "Intervals": (["metric", "estimate", "low", "high", "confidence", "unit", "units", "cases", "replicates", "seed", "reason"], intervals),
        "Agreement": (["dimension", "reviewer_a", "reviewer_b", "shared_clips", "quadratic_weighted_kappa", "reason"], agreement),
        "Human association": (["dimension", "automatic_metric", "matched_clips", "spearman", "pearson", "reason"], association)})
    report = Workbook()
    ws = report.active
    ws.title = "Summary"
    ws.append(["VoxVerify", "Evaluation report"])
    ws.append(["Run", d["id"]])
    ws.append(["Execution", d["state"]])
    ws.append(["Policy", d["policy"]])
    for k, v in summary.items():
        ws.append([k, neutral(v)])
    for title, (columns, values) in tables.items():
        ws = report.create_sheet(title)
        ws.append(columns)
        for line in values:
            ws.append([neutral(v) for v in line])
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(42, max(13, len(str(col[0].value))+2))
    for title, record in (("Policy", {"outcome": d["policy"], "rules": d["plan"]["policy"], "reasons": d["reasons"]}), ("Run", d["plan"]), ("Review", d["reviews"])):
        ws = report.create_sheet(title)
        ws.append(["Field", "Value"])
        for k, v in record.items():
            ws.append([k, neutral(v)])
    xlsx = io.BytesIO()
    report.save(xlsx)
    def as_json(obj): return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False).encode()
    records = {"evaluation_report.xlsx": xlsx.getvalue(), "sample_results.csv": csv_bytes(*tables["Cases"]),
               "condition_breakdown.csv": csv_bytes(*tables["Conditions"]), "error_analysis.csv": csv_bytes(*tables["Errors"]),
               "run_metadata.json": as_json({k: v for k, v in d.items() if k not in ("rows", "groups", "summary")}),
               "aggregate_metrics.json": as_json(summary), "case_evidence.json": as_json(rows),
               "execution.log": ("\n".join(f"{r['sample']}\t{r['state']}" for r in rows)+"\n").encode()}
    for title in ("Profiles", "Automatic metrics", "Verifiers", "Intervals", "Agreement", "Human association"):
        records[title.lower().replace(" ", "_")+".csv"] = csv_bytes(*tables[title])
    records["checksums.json"] = as_json({n: hashlib.sha256(b).hexdigest() for n, b in records.items()})
    dest = io.BytesIO()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in records.items():
            z.writestr(name, data)
    return dest.getvalue()


def snapshot(d):
    return {"id": digest({"run": d["id"], "summary": d["summary"], "reviews": d["reviews"], "policy": d["policy"], "reasons": d["reasons"], "plan": d["plan"]}),
            "policy": d["policy"], "summary": d["summary"], "reviews": d["reviews"], "redacted": redacted(d)}
