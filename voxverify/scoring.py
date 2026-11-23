"""Deterministic Arabic-aware scoring. Rates are fractions with explicit denominators."""
import re
import unicodedata
from collections import Counter, defaultdict

from . import profiles

VERSION = profiles.VERSION
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def norm(text):
    text = unicodedata.normalize("NFC", text).translate(DIGITS)
    return " ".join(re.sub("[\u0640\u064b-\u0652]", "", text).split())


def words(ref, hyp):
    a, b = ref.split(), hyp.split()
    paths = [bytearray([3]*(len(b)+1))]
    prev = list(range(len(b)+1))
    for i, wa in enumerate(a, 1):
        row = [i]
        path = bytearray([2])
        for j, wb in enumerate(b, 1):
            diag = prev[j-1]+(wa != wb)
            delete = prev[j]+1
            insert = row[-1]+1
            best = min(diag, delete, insert)
            row.append(best)
            path.append((0 if wa == wb else 1) if diag == best else (2 if delete == best else 3))
        paths.append(path)
        prev = row
    edits = []
    i, j = len(a), len(b)
    while i or j:
        op = paths[i][j]
        ai = i-1 if op != 3 else None
        bj = j-1 if op != 2 else None
        edits.append({"op": ("equal", "sub", "del", "ins")[op], "ref": a[ai] if ai is not None else None,
                      "hyp": b[bj] if bj is not None else None, "index": ai})
        i -= op != 3
        j -= op != 2
    edits.reverse()
    counts = Counter(x["op"] for x in edits)
    return {"words": len(a), "sub": counts["sub"], "del": counts["del"], "ins": counts["ins"],
            "word_errors": prev[-1], "alignment": edits}


def distance(a, b):
    # Myers' bit-vector algorithm, using arbitrary-precision integers.
    if not a:
        return len(b)
    masks = {}
    for i, ch in enumerate(a):
        masks[ch] = masks.get(ch, 0) | (1 << i)
    pos, neg, score = -1, 0, len(a)
    high = 1 << (len(a)-1)
    for ch in b:
        match = masks.get(ch, 0)
        x = match | neg
        d = (((match & pos)+pos) ^ pos) | match
        plus = neg | ~(d | pos)
        minus = pos & d
        score += bool(plus & high)-bool(minus & high)
        plus = (plus << 1) | 1
        pos = (minus << 1) | ~(x | plus)
        neg = plus & x
    return score


def track(ref, hyp):
    d = words(ref, hyp)
    a = "".join(ref.split())
    b = "".join(hyp.split())
    errors = distance(a, b)
    d.update(chars=len(a), char_errors=errors, wer=d["word_errors"]/d["words"] if d["words"] else None,
             cer=errors/len(a) if a else None)
    return d


def lexical(row, prediction, protocol=None):
    if not isinstance(prediction, str) or len(prediction) > 5000:
        raise ValueError("Missing transcript or output exceeds 5000 characters")
    ref = row["reference_text"]
    output = {"prediction": prediction, "normalized_prediction": norm(prediction), "normalized_reference": norm(ref),
              "flags": [], "critical": [], "empty": not bool(prediction.strip())}
    if row["case_type"] == "no_speech":
        output["false_speech"] = any(ch.isalnum() for ch in prediction)
        if output["false_speech"]:
            output["flags"].append("False transcription")
        return output
    if row["case_type"] == "no_reference":
        return output
    output["raw"] = track(ref, prediction)
    if protocol is None:
        output["normalized"] = track(norm(ref), norm(prediction))
    else:
        cache = {(ref, prediction): output["raw"]}
        primary = protocol["primary"]
        for name in profiles.NAMES:
            rules = protocol.get("normalization", profiles.DEFAULTS)[name]
            a, b = profiles.normalize(ref, name, rules), profiles.normalize(prediction, name, rules)
            if (a, b) not in cache:
                cache[a, b] = track(a, b)
            value = cache[a, b]
            output[name] = {k: v for k, v in value.items() if k != "alignment"}
            if name == primary:
                output.update(normalized=value, normalized_reference=a, normalized_prediction=b)
        a, ar = profiles.rewrite(ref, protocol["aliases"])
        b, br = profiles.rewrite(prediction, protocol["aliases"])
        if row.get("code_switch") or profiles.script(ref) == "Arabic+Latin" or ar:
            mixed = track(a, b)
            output["code_switch"] = {k: v for k, v in mixed.items() if k != "alignment"}
            output["code_switch"].update(reference=a, hypothesis=b, reference_matches=ar, hypothesis_matches=br)
        output["primary_profile"] = primary
    if output["normalized"]["word_errors"]:
        output["flags"].append("Word edits")
    if output["empty"]:
        output["flags"].append("Empty transcript")
    spans = list(re.finditer(r"\S+", ref))
    aligned = output["raw"]["alignment"]
    for risk in row.get("risk_spans", []):
        lo, hi = risk["start"], risk["end"]
        indices = [i for i, t in enumerate(spans) if t.start() < hi and t.end() > lo]
        status = "unresolved"
        observed = ""
        if indices and spans[indices[0]].start() == lo and spans[indices[-1]].end() == hi:
            match = [j for j, x in enumerate(aligned) if x["index"] in indices]
            if match:
                observed = " ".join(x["hyp"] for x in aligned[match[0]:match[-1]+1] if x["hyp"] is not None)
                accepted = [ref[lo:hi]]+risk.get("allowed", [])
                def canonical(s): return unicodedata.normalize("NFC", s).translate(DIGITS)
                status = "correct" if canonical(observed) in [canonical(x) for x in accepted] else "incorrect"
        output["critical"].append(dict(expected=ref[lo:hi], observed=observed,
                                  status=status, type=risk["type"]))
        if status != "correct":
            output["flags"].append("Critical span "+status)
    return output


def aggregate(rows):
    totals = Counter()
    optional = (*profiles.NAMES, "code_switch")
    observed = {k for row in rows for k in optional if k in row["result"]}
    fields = {k: Counter() for k in ("raw", "normalized", *sorted(observed))}
    measured = defaultdict(list)
    verifiers = defaultdict(lambda: defaultdict(Counter))
    joint = defaultdict(Counter)
    states = Counter()
    for row in rows:
        states[row["state"]] += 1
        if row["state"] != "SUCCEEDED":
            continue
        r = row["result"]
        for metric, item in r.get("metrics", {}).items():
            measured[metric].append(item)
        checks = r.get("verifiers", {})
        for vid, check in checks.items():
            verifiers[vid]
            for evidence, result in check.items():
                counts = result.get("normalized", {})
                if counts.get("words"):
                    verifiers[vid][evidence].update(words=counts["words"], errors=counts["word_errors"], cases=1)
        for evidence in ("synthesized", "human_control"):
            counts = [v.get(evidence, {}).get("normalized", {}) for v in checks.values()]
            if counts and all(c.get("words") for c in counts):
                joint[evidence].update(words=sum(c["words"] for c in counts),
                                       errors=sum(c["word_errors"] for c in counts), cases=1)
        for k in fields:
            if k in r and r[k]["words"]:
                for name in ("words", "word_errors", "chars", "char_errors", "sub", "del", "ins"):
                    fields[k][name] += r[k][name]
        if "normalized" in r and r["normalized"]["words"]:
            totals["speech_scored"] += 1
            totals["exact"] += r["normalized"]["word_errors"] == 0
            totals["empty"] += r["empty"]
        if "false_speech" in r:
            totals["no_speech"] += 1
            totals["false_speech"] += r["false_speech"]
        for span in r.get("critical", []):
            totals["critical_"+span["status"]] += 1
        totals["flagged"] += bool(r.get("flags"))
        if "signal" in r:
            totals["generated"] += 1
            totals["duration_ms"] += round(1000*r["signal"]["duration_s"])
            for label, key in (("Silent synthesis", "silent_clips"), ("Clipping heuristic", "clipped_clips"), ("Trailing silence", "trailing_silence_clips")):
                totals[key] += label in r["flags"]
            for key in ("verifier", "human_control"):
                track = r.get(key, {}).get("normalized", {})
                if track.get("words"):
                    totals[key+"_words"] += track["words"]
                    totals[key+"_word_errors"] += track["word_errors"]
    ret = {"planned": len(rows), "states": dict(states), "succeeded": states["SUCCEEDED"], "flagged": totals["flagged"],
           "no_speech_n": totals["no_speech"], "false_speech_n": totals["false_speech"],
           "false_speech_rate": totals["false_speech"]/totals["no_speech"] if totals["no_speech"] else None,
           "critical_errors": totals["critical_incorrect"], "critical_unresolved": totals["critical_unresolved"],
           "exact_match": totals["exact"]/totals["speech_scored"] if totals["speech_scored"] else None,
           "empty_rate": totals["empty"]/totals["speech_scored"] if totals["speech_scored"] else None,
           "generated": totals["generated"], "output_seconds": totals["duration_ms"]/1000}
    for k, c in fields.items():
        ret[k] = {**c, "wer": c["word_errors"]/c["words"] if c["words"] else None,
                  "cer": c["char_errors"]/c["chars"] if c["chars"] else None}
    if totals["generated"]:
        ret["tts"] = {key: totals[key] for key in ("silent_clips", "clipped_clips", "trailing_silence_clips")}
        ret["tts"]["mean_duration_s"] = ret["output_seconds"]/totals["generated"]
        for key in ("verifier", "human_control"):
            n = totals[key+"_words"]
            ret["tts"][key] = {"words": n, "word_errors": totals[key+"_word_errors"],
                               "wer": totals[key+"_word_errors"]/n if n else None}
    if measured:
        ret["metrics"] = {}
        for key, items in measured.items():
            values = [x["value"] for x in items if x["value"] is not None]
            ret["metrics"][key] = {"family": items[0]["family"], "mean": sum(values)/len(values) if values else None,
                                   "scored": len(values), "attempted": len(items), "unavailable": dict(Counter(x["reason"] for x in items if x["value"] is None))}
    if verifiers:
        def rates(values):
            return {k: {**v, "wer": v["errors"]/v["words"]} for k, v in values.items() if v["words"]}
        ret["verifiers"] = {name: rates(v) for name, v in verifiers.items()}
        ret["verifier_ensemble"] = rates(joint)
    return ret


def groups(rows, declared=()):
    res = {}
    for key in ("dialect", "subdialect", "condition", "language", "script","speaker_id","gender"):
        buckets = defaultdict(list)
        if key == "dialect":
            for label in declared:
                buckets[label] = []
        for row in rows:
            label = profiles.script(row["case"]["reference_text"]) if key == "script" else row["case"].get(key)
            buckets[label or "Unknown"].append(row)
        res[key] = {k: aggregate(v) for k, v in sorted(buckets.items())}
    return res
