"""Rebuild original, synthetic walk-through fixtures without a hosted model."""
import io
import json
import subprocess
import sys
import tempfile
import wave
import zipfile
from pathlib import Path
root = Path(__file__).resolve().parents[1]
examples = root/"examples"
examples.mkdir(exist_ok=True)


def save(name, rows, declaration, files):
    with zipfile.ZipFile(examples/(name+".zip"), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)+"\n")
        z.writestr("dataset.json", json.dumps(declaration, ensure_ascii=False))
        for file, data in files.items():
            z.writestr(file, data)


def fixtures():
    values = [
        ("EG-001", "Egyptian", "clean", "التذكرة بخمستاشر جنيه",
         "التذكرة بخمستاشر جنيه", "التذكرة بخمستاشر جنيه", None),
        ("EG-002", "Egyptian", "telephone", "الأجرة ١٥ جنيه",
         "الأجرة ٥٠ جنيه", "الأجرة 15 جنيه", ("amount", "١٥")),
        ("EG-003", "Egyptian", "echo", "أنا مش موافق", "أنا موافق", "أنا مش موافق", ("negation", "مش")),
        ("EG-004", "Egyptian", "code-switch", "ابعتي report النهارده",
            "ابعتي ريبورت النهارده", "ابعتي report النهارده", None),
        ("MSA-001", "MSA", "clean", "وصل القطار اليوم", "وصل القطار اليوم", "وصل القطار اليوم", None),
        ("MSA-002", "MSA", "repetition", "نعم نعم سمعتك", "نعم سمعتك", "نعم نعم سمعتك", None),
        ("MSA-003", "MSA", "noise", "رقم الطلب ٠٠١٢", "رقم الطلب ١٢", "رقم الطلب 0012", ("identifier", "٠٠١٢"))]
    rows = []
    for sid, dialect, cond, ref, hyp, can, risk in values:
        r = dict(sample_id=sid, task="stt", case_type="transcript_pair", reference_text=ref,
                 prediction=hyp, candidate_prediction=can, language="ar", dialect=dialect, condition=cond)
        if risk:
            t, part = risk
            start = ref.index(part)
            r["risk_spans"] = [dict(type=t, start=start, end=start+len(part))]
        rows.append(r)
    sound = io.BytesIO()
    with wave.open(sound, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(32000))
    rows.append(dict(sample_id="NS-001", task="stt", case_type="no_speech", reference_text="", prediction="شكرا",
                candidate_prediction="", condition="silence", dialect="Unknown", language="ar", audio_path="audio/silence.wav"))
    save("stt", rows, {"required_dialects": ["Egyptian", "MSA"], "source": "Original authored text pairs, simulated model outputs and one second of digital silence. Acoustic condition labels are illustrative."}, {
         "audio/silence.wav": sound.getvalue()})
    words = ["Your booking is confirmed.", "The train arrives at ten.", "Please check the reference number."]
    rows = []
    audio = {}
    for i, word in enumerate(words, 1):
        with tempfile.TemporaryDirectory() as work:
            Path(work, "prompt.txt").write_text(word)
            data = subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                                           "flite=textfile=prompt.txt:voice=slt", "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"], cwd=work)
        path = "audio/synthesis-"+str(i)+".wav"
        audio[path] = data
        rows.append(dict(sample_id="TTS-"+str(i), task="tts", case_type="synthesis", reference_text=word,
                    language="en", dialect="English", condition="clean", generated_audio_path=path))
    save("tts", rows, {
         "source": "Original English prompts synthesized with FFmpeg Flite. Engineering smoke fixture."}, audio)
    ar = [("رَفَعَ الطِّفْلُ عَلَمَ مِصْرَ", "MSA"),
          ("السعر خمستاشر جنيه", "Egyptian"), ("أَدْرُسُ عِلْمَ الفَلَكِ", "MSA")]
    save("arabic-tts", [dict(sample_id=f"AR-TTS-{i}", task="tts", case_type="synthesis", reference_text=s, language="ar", dialect=d, condition="clean")
         for i, (s, d) in enumerate(ar, 1)], {"required_dialects": ["Egyptian", "MSA"], "source": "Authored Arabic prompts for a live Arabic-capable model."}, {})


if __name__ == "__main__":
    fixtures()
