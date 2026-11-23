"""Prepare a pinned Hugging Face speech split for the Datasets import screen."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile
from . import limits, media


def build(rows, destination, source, audio_col, text_col, language, dialect, count):
    if not 1 <= count <= limits.CASES:
        raise ValueError("Count exceeds dataset limit")
    manifest = []
    size = 0
    destination = Path(destination)
    with tempfile.TemporaryDirectory(dir=destination.resolve().parent) as tmp:
        temp = Path(tmp)/"data.zip"
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as z:
            for index, row in enumerate(rows):
                audio = row[audio_col]
                text = row[text_col]
                if not isinstance(text, str) or not text.strip():
                    continue
                data = audio.get("bytes") if isinstance(audio, dict) else None
                if not data:
                    raise ValueError("Audio bytes are required. Use a packaged audio split.")
                if len(data) > limits.AUDIO:
                    raise ValueError("Audio file too large")
                if data.startswith((b"RIFF", b"fLaC")):
                    wav = media.clean_wav(data)
                else:
                    out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "pipe", "-i", "pipe:0", "-t", str(
                        limits.SECONDS+1), "-ar", "16000", "-ac", "1", "-f", "wav", "pipe:1"], input=data, capture_output=True, timeout=90, check=True)
                    wav = media.clean_wav(out.stdout)
                size += len(wav)
                if size > limits.UPLOAD:
                    raise ValueError("Choose a smaller split")
                name = f"audio/{index}.wav"
                z.writestr(name, wav)
                rec = dict(sample_id=f"hf-{index}", case_type="speech", reference_text=text,
                           language=language, dialect=dialect, audio_path=name)
                for src, dst in (("gender", "gender"), ("client_id", "speaker_id"), ("speaker_id", "speaker_id")):
                    if isinstance(row.get(src), str) and row[src]:
                        rec[dst] = hashlib.sha256(row[src].encode()).hexdigest()[
                            :24] if dst == "speaker_id" else row[src]
                manifest.append(json.dumps(rec, ensure_ascii=False))
                if len(manifest) == count:
                    break
            if not manifest:
                raise ValueError("No eligible speech rows")
            doc = "\n".join(manifest).encode()
            meta = json.dumps({"source": source}).encode()
            if len(doc) > limits.MANIFEST or size+len(doc)+len(meta) > limits.UPLOAD:
                raise ValueError("Bundle exceeds import limits")
            z.writestr("manifest.jsonl", doc)
            z.writestr("dataset.json", meta)
        if temp.stat().st_size > limits.UPLOAD:
            raise ValueError("Bundle exceeds upload limit")
        os.replace(temp, destination)
    return len(manifest)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("repo")
    p.add_argument("output", type=Path)
    p.add_argument("--config")
    p.add_argument("--revision", default="main")
    p.add_argument("--split", default="test")
    p.add_argument("--audio", default="audio")
    p.add_argument("--text", default="sentence")
    p.add_argument("--language", default="ar")
    p.add_argument("--dialect", default="Unknown")
    p.add_argument("--count", type=int, default=100)
    a = p.parse_args()
    from datasets import Audio, load_dataset
    from huggingface_hub import HfApi
    revision = HfApi().dataset_info(a.repo, revision=a.revision).sha
    rows = load_dataset(a.repo, a.config, revision=revision, split=a.split, streaming=True)
    rows = rows.cast_column(a.audio, Audio(decode=False))
    source = {"repo": a.repo, "revision": revision, "config": a.config,
              "split": a.split, "audio_column": a.audio, "text_column": a.text}
    print("Exported cases", build(rows, a.output, source, a.audio, a.text, a.language, a.dialect, a.count))


if __name__ == "__main__":
    main()
