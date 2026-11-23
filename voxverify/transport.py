"""Declarative, operator-configured speech provider contracts."""
import base64
import contextvars
import copy
import json
import os
import re
import time
from email.utils import parsedate_to_datetime
import httpx
from . import media

trace = contextvars.ContextVar("voxverify_provider_trace", default=None)
HEADER = re.compile(r"^[a-zA-Z0-9!#$%&'*+.^_\x60|~-]+$")
FIELD = re.compile(r"^[\w-]+(?:\.[\w-]+)*$")
TRANSIENT = {408, 425, 429, 500, 502, 503, 504}


class Uncertain(RuntimeError):
    """The provider may have executed this request."""


def validate(m):
    req = m.get("request", {})
    resp = m.get("response", {})
    retry = m.get("retry", {})
    if any(not isinstance(x, dict) for x in (req, resp, retry)):
        raise ValueError("Invalid adapter mapping")
    kind = req.get("format", "raw" if m["task"] == "stt" else "json")
    output = resp.get("format", "json" if m["task"] == "stt" else "audio")
    if kind not in (("raw", "json", "multipart") if m["task"] == "stt" else ("json", "multipart")) or output not in (("json", "text", "sse", "ndjson") if m["task"] == "stt" else ("audio", "json", "sse", "ndjson")):
        raise ValueError("Incompatible provider wire format")
    for k in ("audio_field", "text_field", "language_field"):
        if k in req and (not isinstance(req[k], str) or not FIELD.fullmatch(req[k])):
            raise ValueError("Invalid request field path")
    if "path" in resp and (not isinstance(resp["path"], str) or not FIELD.fullmatch(resp["path"])):
        raise ValueError("Invalid response field path")
    if resp.get("mode", "delta") not in ("delta", "last") or not isinstance(resp.get("require_done", False), bool) or not isinstance(req.get("extra", {}), dict):
        raise ValueError("Invalid stream or request mapping")
    timeout = m.get("timeout_s", 35)
    attempts = retry.get("attempts", 1)
    if type(timeout) not in (int, float) or not 0 < timeout <= 900 or type(attempts) is not int or not 1 <= attempts <= 8:
        raise ValueError("Invalid timeout or retry count")
    if not isinstance(m.get("idempotent", False), bool) or attempts > 1 and not m.get("idempotent"):
        raise ValueError("Retries require an idempotent provider contract")
    if not isinstance(retry.get("statuses", []), list) or any(s not in TRANSIENT for s in retry.get("statuses", [])):
        raise ValueError("Unsupported retry status")
    for name in ("backoff_s", "max_backoff_s"):
        if type(retry.get(name, 1)) not in (int, float) or not 0 <= retry.get(name, 1) <= 120:
            raise ValueError("Invalid retry backoff")
    idem = m.get("idempotency_header", "Idempotency-Key")
    reserved = {"host", "content-length", "transfer-encoding", "connection", "cookie", "content-type"}
    if not isinstance(idem, str) or not HEADER.fullmatch(idem) or idem.lower() in reserved | {"authorization"}:
        raise ValueError("Invalid idempotency header")
    reserved.add(idem.lower())
    exists = set()
    for conf in ("headers", "header_env"):
        headers = m.get(conf, {})
        if not isinstance(headers, dict):
            raise ValueError("Invalid header mapping")
        for k, v in headers.items():
            if not HEADER.fullmatch(k) or k.lower() in reserved | exists or not isinstance(v, str) or "\n" in v or "\r" in v:
                raise ValueError("Invalid custom header")
            if conf == "header_env" and not re.fullmatch(r"[A-Za-z_]\w*", v):
                raise ValueError("Invalid credential environment name")
            exists.add(k.lower())


def put(data, path, value):
    parts = path.split(".")
    for k in parts[:-1]:
        data = data.setdefault(k, {})
    data[parts[-1]] = value


def get(data, path):
    for k in path.split("."):
        data = data[int(k)] if isinstance(data, list) else data[k]
    return data


def request_body(m, row, raw):
    req = m.get("request", {})
    stt = m["task"] == "stt"
    mode = req.get("format", "raw" if stt else "json")
    lang = (row.get("language") or "ar").split("-")[0]
    audio = media.clean_wav(raw) if stt else None
    if mode == "raw":
        return {"content": audio}, {"Content-Type": "audio/wav"}
    values = copy.deepcopy(req.get("extra", {}))
    lang_path = req.get("language_field", "language")
    if not stt or "language_field" in req:
        if mode == "json":
            put(values, lang_path, lang)
        else:
            values[lang_path] = lang
    if mode == "multipart":
        files = {k: (None, str(v)) for k, v in values.items()}
        if stt:
            files[req.get("audio_field", "file")] = ("input.wav", audio, "audio/wav")
        else:
            files[req.get("text_field", "text")] = (None, row["reference_text"])
        return {"files": files}, {}
    if stt:
        put(values, req.get("audio_field", "audio"), base64.b64encode(audio).decode())
    else:
        put(values, req.get("text_field", "text"), row["reference_text"])
    return {"json": values}, {}


def receive(response, m, event):
    stt = m["task"] == "stt"
    cfg = m.get("response", {})
    mode = cfg.get("format", "json" if stt else "audio")
    path = cfg.get("path", "text" if stt else "audio")
    limit = media.MAX_FILE*2

    def chunks():
        n = 0
        for c in response.iter_bytes():
            if c and "first_body_ms" not in event:
                event["first_body_ms"] = round((time.monotonic()-event["_start"])*1000, 2)
            n += len(c)
            if n > limit:
                raise ValueError("Provider response is too large")
            yield c
    if mode in ("json", "text", "audio"):
        data = b"".join(chunks())
        if mode == "audio":
            return data
        if mode == "text":
            return data.decode("utf-8")
        value = get(json.loads(data), path)
        return value if stt else base64.b64decode(value, validate=True)

    def records():
        pending = b""
        parts = []
        for chunk in chunks():
            lines = (pending+chunk).split(b"\n")
            pending = lines.pop()
            for line in lines:
                line = line.rstrip(b"\r")
                if mode == "ndjson":
                    if line.strip():
                        yield line
                elif not line:
                    if parts:
                        yield b"\n".join(parts)
                        parts = []
                elif line.startswith(b"data:"):
                    parts.append(line[5:].lstrip(b" "))
        if mode == "ndjson":
            if pending.strip():
                yield pending
        else:
            if pending.startswith(b"data:"):
                parts.append(pending[5:].lstrip(b" "))
            if parts:
                yield b"\n".join(parts)
    values = []
    done = False
    for frame in records():
        if frame.strip() == b"[DONE]":
            done = True
            break
        payload = json.loads(frame)
        try:
            value = get(payload, path)
        except (KeyError, IndexError):
            if cfg.get("skip_unmapped", False):
                continue
            raise ValueError("Unmapped stream event")
        if not isinstance(value, str):
            raise ValueError("Expected a string stream field")
        value = value if stt else base64.b64decode(value, validate=True)
        if cfg.get("mode", "delta") == "last":
            values = [value]
        else:
            values.append(value)
    if cfg.get("require_done", False) and not done:
        raise Uncertain("Stream ended before completion")
    if not values:
        raise ValueError("No mapped stream events")
    return ("" if stt else b"").join(values)


def call(m, row, key, raw):
    kwargs, extra = request_body(m, row, raw)
    headers = {**m.get("headers", {}), **extra, m.get("idempotency_header", "Idempotency-Key"): key}
    for k, v in m.get("header_env", {}).items():
        if not os.environ.get(v):
            raise ValueError("Provider header credential unavailable")
        headers[k] = os.environ[v]
    if m.get("token_env"):
        token = os.environ.get(m["token_env"])
        if not token:
            raise ValueError("Provider credential unavailable")
        headers["Authorization"] = "Bearer "+token
    retry = m.get("retry", {})
    attempts = retry.get("attempts", 1)
    statuses = set(retry.get("statuses", TRANSIENT))
    from .managed import PinnedTransport
    wire=PinnedTransport(trust_env=False) if m.get("managed") else None
    with httpx.Client(transport=wire,timeout=m.get("timeout_s", 35), trust_env=False, follow_redirects=False) as client:
        for attempt in range(1, attempts+1):
            start = time.monotonic()
            event = {"attempt": attempt, "_start": start, "operation": key.split(":")[-1]}
            wait = min(retry.get("max_backoff_s", 5), retry.get("backoff_s", 0.25)*2**(attempt-1))
            try:
                with client.stream("POST", m["url"], headers=headers, **kwargs) as res:
                    event["status"] = res.status_code
                    if 200 <= res.status_code < 300:
                        return receive(res, m, event)
                    should_retry = res.status_code in statuses and attempt < attempts and m.get("idempotent")
                    if not should_retry:
                        if res.status_code >= 500 or res.status_code == 408:
                            raise Uncertain("Provider completion unknown")
                        raise ValueError("Provider rejected request")
                    delay = res.headers.get("Retry-After")
                    if delay:
                        try:
                            wait = max(wait, float(delay))
                        except ValueError:
                            try:
                                wait = max(wait, parsedate_to_datetime(delay).timestamp()-time.time())
                            except (TypeError, ValueError, OverflowError):
                                pass
                        wait = min(wait, retry.get("max_backoff_s", 5))
            except (httpx.TransportError, Uncertain) as exc:
                if not m.get("idempotent") or attempt == attempts:
                    raise Uncertain("Provider completion unknown") from exc
                if "status" in event and event["status"] not in statuses and event["status"] >= 400:
                    raise
            finally:
                event.pop("_start")
                event["elapsed_ms"] = round((time.monotonic()-start)*1000, 2)
                if trace.get() is not None:
                    trace.get().append(event)
            time.sleep(wait)
