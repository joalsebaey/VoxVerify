"""Build a real-recorded Arabic STT dataset from FLEURS ar_eg (test split).

Source: google/fleurs, config ar_eg (Egyptian Arabic speakers reading
MSA sentences), test split. Audio is 16 kHz WAV, served by the HF
datasets-server with signed URLs. Picks 12 clips, 3-9 s, mixed gender.
"""
import json, urllib.request, urllib.parse, subprocess, pathlib, re

OUT = pathlib.Path("fleurs_audio"); OUT.mkdir(exist_ok=True)
def rows(offset, length):
    q = urllib.parse.urlencode({"dataset":"google/fleurs","config":"ar_eg","split":"test","offset":offset,"length":length})
    with urllib.request.urlopen(f"https://datasets-server.huggingface.co/rows?{q}", timeout=60) as r:
        return json.load(r)["rows"]
all_rows = []
for off in (0, 100, 200):
    all_rows += rows(off, 100)
print("rows fetched:", len(all_rows))
picked = []
seen_gender = {"male":0,"female":0,"other":0}
for r in all_rows:
    row = r["row"]
    dur = row["num_samples"]/16000
    g = row["gender"] if isinstance(row["gender"], str) else ["male","female","other"][row["gender"]]
    txt = row["transcription"].strip()
    if not (3.0 <= dur <= 9.0): continue
    if len(txt.split()) < 4 or len(txt.split()) > 18: continue
    if seen_gender[g] >= 12: continue
    picked.append((row, g, dur))
    seen_gender[g] += 1
    if len(picked) >= 12: break
print("picked:", len(picked), seen_gender)
manifest = []
for i, (row, g, dur) in enumerate(picked, 1):
    sid = f"FL-{i:02d}"
    url = row["audio"][0]["src"]
    wav = OUT / f"{sid}.wav"
    if not wav.exists() or wav.stat().st_size < 1000:
        subprocess.run(["curl","-sL","-o",str(wav),url], check=True, timeout=120)
    info = subprocess.run(["ffprobe","-v","error","-show_entries","stream=sample_rate,channels,codec_name",
                           "-of","json",str(wav)], capture_output=True, text=True, check=True)
    st = json.loads(info.stdout)["streams"][0]
    print(sid, f"{dur:.1f}s", g, st, row["transcription"][:60], flush=True)
    manifest.append({"sample_id": sid, "task":"stt", "case_type":"speech",
                     "reference_text": row["transcription"], "language":"ar",
                     "dialect":"Egyptian", "condition":"clean",
                     "audio_path": f"audio/{sid}.wav",
                     "gender": g, "speaker_id": f"fleurs-{row['id']}",
                     "source": "google/fleurs ar_eg train"})
(OUT/"manifest.jsonl").write_text("\n".join(json.dumps(m, ensure_ascii=False) for m in manifest), encoding="utf-8")
(OUT/"dataset.json").write_text(json.dumps({"source":"google/fleurs ar_eg test split (real recorded Egyptian Arabic speech)",
    "license":"CC-BY-4.0 (FLEURS)", "cases": len(manifest)}, ensure_ascii=False, indent=2), encoding="utf-8")
print("manifest written:", len(manifest))
