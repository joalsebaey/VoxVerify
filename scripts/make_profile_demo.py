"""Reproduce the authored Arabic normalization acceptance set."""
import json
import zipfile
from pathlib import Path


def build(path):
    examples = [
        ("ORTH-01", "أحمد راح إلى البيت", "احمد راح الى البيت", "alef"),
        ("ORTH-02", "مدرسة جميلة", "مدرسه جميله", "taa"),
        ("ORTH-03", "مش عارف", "مش عارف.", "punctuation"),
        ("MIX-01", "افتح الـ Wi-Fi", "افتح الواي فاي", "code-switch"),
        ("VALUE-01", "الأجرة ١٥ جنيه", "الأجرة ٥٠ جنيه", "amount"),
        ("NEG-01", "أنا مش موافق", "أنا موافق", "negation"),
        ("ID-01", "رقم الطلب ٠٠١٢", "رقم الطلب ١٢", "identifier")]
    rows = []
    for i, (sample, reference, prediction, condition) in enumerate(examples):
        row = dict(sample_id=sample, case_type="transcript_pair", reference_text=reference, prediction=prediction,
                   candidate_prediction=reference, language="ar", dialect="Egyptian", condition=condition, code_switch=condition == "code-switch")
        for kind, term in (("amount", "١٥"), ("negation", "مش"), ("identifier", "٠٠١٢")):
            if kind == condition:
                start = reference.index(term)
                row["risk_spans"] = [dict(start=start, end=start+len(term), type=kind)]
        rows.append(row)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
        z.writestr("dataset.json", json.dumps(
            {"source": "Authored QA examples with controlled hypotheses. No recorded speakers or listener ratings.", "required_dialects": ["Egyptian"]}))


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[1]/"examples"/"profile-checks.zip")
