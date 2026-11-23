"""Append 6 real-recorded MASC-Arabic cases (multi-speaker, mixed dialects)."""
import json, urllib.request, urllib.parse, subprocess, pathlib
OUT = pathlib.Path("fleurs_audio")
def rows(offset, length):
    q = urllib.parse.urlencode({"dataset":"MohamedRashad/MASC-Arabic","config":"default","split":"test","offset":offset,"length":length})
    with urllib.request.urlopen(f"https://datasets-server.huggingface.co/rows?{q}", timeout=60) as r:
        return json.load(r)["rows"]
all_rows=[]
for off in (0, 200, 400, 600, 800, 1000):
    try: all_rows += rows(off, 100)
    except Exception as e: print("skip", off, e)
print("rows:", len(all_rows))
picked=[]
for r in all_rows:
    row=r["row"]; dur=row["duration"]; txt=row["text"].strip()
    if not (3.0 <= dur <= 9.0): continue
    if len(txt.split()) < 4 or len(txt.split()) > 16: continue
    if any(c in txt for c in "[](){}<>|"): continue
    picked.append(row)
    if len(picked)>=6: break
print("picked:", len(picked))
manifest=[json.loads(l) for l in (OUT/"manifest.jsonl").read_text(encoding="utf-8").splitlines()]
for i, row in enumerate(picked, 1):
    sid=f"MA-{i:02d}"
    wav=OUT/f"{sid}.wav"
    if not wav.exists() or wav.stat().st_size<1000:
        subprocess.run(["curl","-sL","-o",str(wav),row["audio"][0]["src"]], check=True, timeout=120)
    info=subprocess.run(["ffprobe","-v","error","-show_entries","stream=sample_rate,channels,codec_name",
                         "-of","json",str(wav)], capture_output=True, text=True, check=True)
    print(sid, f"{row['duration']:.1f}s", json.loads(info.stdout)["streams"][0], row["text"][:60], flush=True)
    manifest.append({"sample_id": sid, "task":"stt", "case_type":"speech",
                     "reference_text": row["text"], "language":"ar",
                     "dialect":"Mixed Arabic", "condition":"clean",
                     "audio_path": f"audio/{sid}.wav",
                     "gender": "Unknown", "speaker_id": f"masc-{row['video_id']}",
                     "source": "MohamedRashad/MASC-Arabic test"})
(OUT/"manifest.jsonl").write_text("\n".join(json.dumps(m, ensure_ascii=False) for m in manifest), encoding="utf-8")
ds=json.loads((OUT/"dataset.json").read_text(encoding="utf-8"))
ds["cases"]=len(manifest); ds["source"]+=" + MohamedRashad/MASC-Arabic test (multi-speaker, mixed dialects)"
(OUT/"dataset.json").write_text(json.dumps(ds, ensure_ascii=False, indent=2), encoding="utf-8")
print("total cases:", len(manifest))
