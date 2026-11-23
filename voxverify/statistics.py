"""Seeded cluster bootstrap and matched human/automatic evaluation statistics."""
from collections import defaultdict
from itertools import combinations
import json
import numpy as np

DIMS = ("intelligibility", "pronunciation", "naturalness", "dialect_fidelity")
DEFAULT = {"replicates": 1000, "seed": 17, "unit": "auto", "confidence": 0.95}


def settings(values=None):
    if values is not None and not isinstance(values, dict):
        raise ValueError("bootstrap must be an object")
    result = {**DEFAULT, **(values or {})}
    if set(result) != set(DEFAULT) or type(result["replicates"]) is not int or not 100 <= result["replicates"] <= 5000 or type(result["seed"]) is not int or not 0 <= result["seed"] < 2**32 or result["unit"] not in ("auto", "speaker", "case") or result["confidence"] not in (0.90, 0.95, 0.99):
        raise ValueError("Invalid bootstrap settings")
    return result


def intervals(records, cfg, paired=False):
    """Rows are (id,speaker,numerator,denominator[,candidate numerator,denominator])."""
    valid = [r for r in records if r[3] > 0 and (not paired or r[5] > 0)]
    full_speakers = bool(valid) and all(r[1] for r in valid)
    unit = cfg["unit"]
    if unit == "auto":
        unit = "speaker" if full_speakers else "case"
    grouped = defaultdict(list)
    for r in valid:
        grouped[r[1] if unit == "speaker" else r[0]].append(r[2:])
    n = len(grouped)
    out = {**cfg, "unit": unit, "units": n,
           "cases": len(valid), "estimate": None, "low": None, "high": None, "reason": None}
    if not valid:
        out["reason"] = "no_eligible_cases"
        return out
    sums = np.array([np.sum(grouped[k], axis=0) for k in sorted(grouped, key=str)], dtype=float)

    def stat(matrix):
        a = matrix[..., 0]/matrix[..., 1]
        return matrix[..., 2]/matrix[..., 3]-a if paired else a
    out["estimate"] = float(stat(sums.sum(axis=0)))
    if unit == "speaker" and not full_speakers:
        out.update(units=0, reason="missing_speaker_ids")
        return out
    if n < 2:
        out["reason"] = "fewer_than_two_units"
        return out
    rng = np.random.default_rng(cfg["seed"])
    count = cfg["replicates"]
    step = max(1, min(128, 150000//n))
    samples = []
    for start in range(0, count, step):
        ix = rng.integers(0, n, size=(min(step, count-start), n))
        samples.extend(stat(sums[ix].sum(axis=1)).tolist())
    alpha = (1-cfg["confidence"])/2
    out["low"], out["high"] = [float(x) for x in np.quantile(samples, [alpha, 1-alpha])]
    return out


def error_intervals(rows, cfg, candidates=None):
    result = {}
    cache = {}
    eligible = [r for r in rows if r["state"] == "SUCCEEDED"]
    for track in ("raw", "strict", "standard", "lenient", "normalized", "code_switch"):
        for label, num, den in (("wer", "word_errors", "words"), ("cer", "char_errors", "chars")):
            records = []
            for r in eligible:
                sub = r["result"].get(track, {})
                if not sub.get(den):
                    continue
                data = [r["sample"], r["case"].get("speaker_id"), sub[num], sub[den]]
                if candidates is not None:
                    other = candidates.get(r["sample"], {})
                    second = other.get("result", {}).get(track, {})
                    if other.get("state") != "SUCCEEDED" or not second.get(den):
                        continue
                    data.extend((second[num], second[den]))
                records.append(data)
            if records or track == "normalized":
                signature = tuple(tuple(r) for r in records)
                if signature not in cache:
                    cache[signature] = intervals(records, cfg, candidates is not None)
                result[track+"_"+label] = cache[signature]
    return result


def dialect_intervals(rows, groups, cfg):
    for dimension in ("dialect", "subdialect"):
        datasets = defaultdict(list)
        for row in rows:
            counts = row["result"].get("normalized", {})
            if row["state"] == "SUCCEEDED" and counts.get("words"):
                datasets[row["case"].get(dimension) or "Unknown"].append((row, counts))
        for label, group in groups[dimension].items():
            subset = datasets[label]
            group["intervals"] = {
                metric: intervals([(row["sample"], row["case"].get("speaker_id"), c[num], c[den])
                                  for row, c in subset], cfg)
                for metric, num, den in (("wer", "word_errors", "words"), ("cer", "char_errors", "chars"))
            }


def ranks(values):
    a = np.asarray(values, float)
    # Midranks handle ordinal ties, constant predictions and repeated MOS.
    vals, inv, n = np.unique(a, return_inverse=True, return_counts=True)
    return (np.cumsum(n)-0.5*(n-1))[inv]


def association(pairs):
    out = {"n": len(pairs), "spearman": None, "pearson": None, "reason": None}
    if len(pairs) < 3:
        out["reason"] = "fewer_than_three_matched_clips"
        return out
    x, y = np.asarray(pairs, dtype=float).T
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        out["reason"] = "constant_scores"
        return out
    out.update(spearman=float(np.corrcoef(ranks(x), ranks(y))[0, 1]), pearson=float(np.corrcoef(x, y)[0, 1]))
    return out


def kappas(scored):
    pairs = defaultdict(list)
    for by_rater in scored.values():
        for l, r in combinations(sorted(by_rater), 2):
            pairs[l, r].append((by_rater[l], by_rater[r]))
    results = []
    reviewers = sorted({r for values in scored.values() for r in values})
    for left, right in combinations(reviewers, 2):
        values = pairs[left, right]
        value = None
        if len(values) >= 2:
            a, b = np.asarray(values, dtype=float).T
            expected = float(np.var(a)+np.var(b)+(np.mean(a)-np.mean(b))**2)
            if expected > 0:
                value = 1-float(np.mean((a-b)**2))/expected
        results.append({"reviewers": [left, right], "overlap": len(values), "kappa": value,
                        "reason": None if value is not None else "insufficient_overlap_or_constant_marginals"})
    # Only co-rated clips contribute. This is a pairwise descriptive mean, not Fleiss' kappa.
    usable = [p for p in results if p["kappa"] is not None]
    return {"method": "pairwise_quadratic_weighted_cohen", "pairs": results,
            "overlap_weighted_mean": sum(p["kappa"]*p["overlap"] for p in usable)/sum(p["overlap"] for p in usable) if usable else None}


def listening(rows, votes, cfg):
    index = {r["sample"]: r for r in rows}
    rated = {d: defaultdict(dict) for d in DIMS}
    ids = {v: i+1 for i, v in enumerate(sorted({v["actor"] for v in votes}))}
    for v in votes:
        scores = {"intelligibility": v["first_score"], **json.loads(v["ratings"])}
        for d in DIMS:
            if scores.get(d) is not None:
                rated[d][v["sample"]]["R"+str(ids[v["actor"]])] = scores[d]
    dimensions = {}
    meta = {}
    for dim, items in rated.items():
        means = {sid: float(np.mean(list(values.values()))) for sid, values in items.items()}
        ci = intervals([(k, index[k]["case"].get("speaker_id"), v, 1) for k, v in means.items()], cfg)
        dimensions[dim] = {"mos": ci, "ratings": sum(len(v) for v in items.values()), "agreement": kappas(items)}
        scores = defaultdict(list)
        for k, v in means.items():
            row = index[k]["result"]
            for metric, res in row.get("metrics", {}).items():
                scores[metric]
                if res["value"] is not None:
                    scores[metric].append((res["value"], v))
            for family, output in row.get("verifiers", {}).items():
                wer = output.get("synthesized", {}).get("normalized", {}).get("wer")
                if wer is not None:
                    scores["wer/"+family].append((wer, v))
            if "signal" in row:
                for metric in ("clipping_fraction", "silence_fraction"):
                    scores[metric].append((row["signal"][metric], v))
        meta[dim] = {k: association(p) for k, p in scores.items()}
    return {"dimensions": dimensions, "meta_evaluation": meta, "unit_of_association": "clip_mean"}


def stt_association(rows, model_id):
    groups = defaultdict(list)
    for row in rows:
        ratings = row["case"].get("human_stt_ratings", {}).get(model_id, [])
        if row["state"] != "SUCCEEDED" or not ratings:
            continue
        human = float(np.mean(ratings))
        result = row["result"]
        for metric in ("wer", "cer"):
            value = result.get("normalized", {}).get(metric)
            if value is not None:
                groups[metric].append((value, human))
        for metric, item in result.get("metrics", {}).items():
            groups[metric]
            if item["value"] is not None:
                groups[metric].append((item["value"], human))
    return {k: association(p) for k, p in groups.items()}
