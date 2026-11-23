"""Upload the real-recorded FLEURS+MASC dataset and run STT models on it."""
import json, io, zipfile, sys
sys.path.insert(0, ".")
from evaluate_models import Client, BASE, PROJECT  # reuse client + login helpers
import pathlib
WORK = pathlib.Path("fleurs_audio")
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
    z.write(WORK/"manifest.jsonl", "manifest.jsonl")
    z.write(WORK/"dataset.json", "dataset.json")
    for w in sorted(WORK.glob("*.wav")):
        z.write(w, f"audio/{w.name}")
c = Client()
ds = c.upload_dataset("FLEURS + MASC — real recorded Arabic", "stt", buf.getvalue())
print("dataset:", ds)
models = c.models()
by_repo = {m["name"]: mid for mid, m in models.items() if mid.startswith("hub-")}
out = {}
for label, repo in [("whisper-small","openai/whisper-small"), ("whisper-base","openai/whisper-base")]:
    mid = by_repo.get(repo)
    if not mid: print("MISSING", repo); continue
    rid = c.plan_and_run(ds, mid, f"RealAR-{label}")
    run = c.wait_run(rid)
    out[label] = run
    s = run.get("summary", {})
    print(f"\n== {label} state={run.get('state')} WER={s.get('standard',{}).get('wer')} CER={s.get('standard',{}).get('cer')} exact={s.get('exact_match')}", flush=True)
json.dump(out, open("eval_real_report.json","w"), ensure_ascii=False, indent=2)
print("saved eval_real_report.json")
