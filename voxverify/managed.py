"""Operator boundaries for project-managed model registrations."""
import ipaddress
import json
import os
import re
import socket
from pathlib import Path

import httpx


def endpoint(url):
    try:
        target = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise ValueError("Invalid endpoint URL") from exc
    authority = target.netloc.decode().lower()
    allowed = {x.strip().lower() for x in os.getenv("VX_MODEL_HOSTS", "").split(",") if x.strip()}
    if not target.host or target.userinfo or target.fragment or target.query or authority not in allowed:
        raise ValueError("Choose an endpoint from the operator allowlist")
    local = target.host in {"localhost", "127.0.0.1", "::1"}
    if target.scheme != "https" and not (local and target.scheme == "http"):
        raise ValueError("HTTPS is required")
    try:
        answers = socket.getaddrinfo(target.host, target.port or (
            443 if target.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Endpoint name could not be resolved") from exc
    ips = [ipaddress.ip_address(x[4][0]) for x in answers]

    def permitted(ip):
        if local:
            return ip.is_loopback
        return ip.is_global and not ip.is_multicast and not ip.is_reserved and not getattr(ip, "ipv4_mapped", None) and not getattr(ip, "sixtofour", None) and not getattr(ip, "teredo", None) and ip not in ipaddress.ip_network("64:ff9b::/96")
    if not ips or not all(permitted(ip) for ip in ips):
        raise ValueError("Endpoint resolved outside permitted networks")
    return target, str(ips[0])


class PinnedTransport(httpx.HTTPTransport):
    def handle_request(self, request):
        original, ip = endpoint(str(request.url))
        pinned = httpx.Request(request.method, original.copy_with(host=ip), headers=request.headers,
                               stream=request.stream, extensions={**request.extensions, "sni_hostname": original.host})
        return super().handle_request(pinned)


def snapshot(relative):
    root = os.getenv("VX_MODELS_DIR")
    if not root or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("Choose a snapshot within VX_MODELS_DIR")
    base = Path(root).resolve()
    path = (base/relative).resolve()
    if path == base or not path.is_relative_to(base) or not path.is_dir() or any(f.is_symlink() for f in path.rglob("*")):
        raise ValueError("Invalid snapshot directory or symbolic link")
    return path


def credential(url, name):
    if name:
        allowed = json.loads(os.getenv("VX_MODEL_TOKEN_ENVS") or "{}")
        names = allowed.get(httpx.URL(url).netloc.decode().lower(), []) if isinstance(allowed, dict) else []
        if not isinstance(names, list) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name not in names:
            raise ValueError("Credential is not approved for this endpoint")
