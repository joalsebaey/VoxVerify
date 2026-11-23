import hashlib
import io
import os
import subprocess
import time
import wave
from pathlib import Path
import numpy as np
from .db import home, new_id

from . import limits

MAX_FILE = limits.AUDIO
MAX_SECONDS = limits.SECONDS
RATE = 16000


def decode(data):
    if len(data) > MAX_FILE or not (data.startswith(b"fLaC") or (data[:4] == b"RIFF" and data[8:12] == b"WAVE")):
        raise ValueError("Expected a WAV or FLAC file within the size limit")
    # Restrict ffmpeg to local pipe data. Bound duration and output size on decode.
    result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "pipe", "-i", "pipe:0", "-map", "0:a:0",
                            "-t", str(MAX_SECONDS+1), "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"], input=data, capture_output=True, timeout=max(20, MAX_SECONDS//5))
    if result.returncode or not result.stdout or len(result.stdout) > 2*RATE*MAX_SECONDS:
        raise ValueError(f"Audio is empty, corrupt or longer than {MAX_SECONDS} seconds")
    return np.frombuffer(result.stdout, dtype="<i2").astype(np.float32)/32768


def wav(samples):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.int16(np.clip(samples, -1, 32767/32768)*32768).tobytes())
    return stream.getvalue()


def clean_wav(data):
    return wav(decode(data))


def signals(data):
    x = decode(data)
    size = 320
    y = np.pad(x, (0, (-len(x)) % size)).reshape(-1, size)
    voiced = np.sqrt(np.mean(y*y, axis=1)) > 0.01
    last = np.flatnonzero(voiced)
    return {"duration_s": round(len(x)/RATE, 5), "silence_fraction": float((~voiced).mean()),
            "trailing_silence_s": float((len(voiced)-1-last[-1])*0.02) if len(last) else len(x)/RATE,
            "clipping_fraction": float((np.abs(x) >= 0.999).mean()), "peak": float(np.abs(x).max())}


def _s3():
    import boto3
    return boto3.client("s3", endpoint_url=os.environ.get("VX_S3_ENDPOINT") or None)


def write_object(key, data):
    bucket = os.environ.get("VX_S3_BUCKET")
    if bucket:
        _s3().put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/octet-stream")
    else:
        target = home()/"objects"/key
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not target.exists():
            temp = target.with_name(target.name+"."+new_id()+".part")
            try:
                temp.write_bytes(data)
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)


def read_object(key):
    bucket = os.environ.get("VX_S3_BUCKET")
    if bucket:
        obj = _s3().get_object(Bucket=bucket, Key=key)["Body"]
        try:
            return obj.read(MAX_FILE+1)
        finally:
            obj.close()
    return (home()/"objects"/key).read_bytes()


def descriptor(project, data):
    sha = hashlib.sha256(data).hexdigest()
    key = f"{project}/{sha}"
    return {"id": new_id(), "project": project, "object_key": key, "sha": sha, "size": len(data), "created": time.time()}


def stage(project, data):
    asset = descriptor(project, data)
    write_object(asset["object_key"], data)
    return asset


def record_asset(c, a):
    c.exec("INSERT INTO vv_assets VALUES (?,?,?,?,?,?)", tuple(
        a[k] for k in ("id", "project", "object_key", "sha", "size", "created")))


def body(c, project, asset):
    row = c.one("SELECT object_key,sha FROM vv_assets WHERE id=? AND project=?", (asset, project))
    if not row:
        raise ValueError("Audio asset unavailable")
    content = read_object(row["object_key"])
    if hashlib.sha256(content).hexdigest() != row["sha"]:
        raise ValueError("Audio checksum mismatch")
    return content
