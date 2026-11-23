"""Optional pre-provisioned OIDC authorization-code sign-in for a private deployment."""
import base64
import hashlib
import json
import os
import secrets
import time
from urllib.parse import urlencode, urlsplit
import httpx
import jwt
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from .db import digest, transaction


def config():
    issuer = os.environ.get("VX_OIDC_ISSUER", "").rstrip("/")
    return issuer, os.environ.get("VX_OIDC_CLIENT_ID", ""), os.environ.get("VX_OIDC_REDIRECT_URI", "")


def https(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.netloc or p.username:
        raise ValueError("OIDC endpoints must use HTTPS")
    return url


def discover():
    issuer, client, redirect = config()
    if not all((issuer, client, redirect)):
        raise HTTPException(404, "SSO unavailable")
    https(redirect)
    https(issuer)
    with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as c:
        r = c.get(issuer+"/.well-known/openid-configuration")
        r.raise_for_status()
        info = r.json()
    if info.get("issuer") != issuer:
        raise ValueError("Unexpected identity provider issuer")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        https(info[key])
    return info


def install(app, session_cookie, open_session):
    @app.get("/api/auth/options")
    def options(): return {"oidc": all(config())}

    @app.get("/api/auth/oidc/start")
    def start():
        info = discover()
        issuer, client, redirect = config()
        state = secrets.token_urlsafe(32)
        browser = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(28)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        with transaction(True) as c:
            c.exec("DELETE FROM vv_oidc_state WHERE expires<?", (time.time(),))
            c.exec("INSERT INTO vv_oidc_state VALUES (?,?,?,?,?)",
                   (digest(state), digest(browser), nonce, verifier, time.time()+300))
        q = urlencode(dict(client_id=client, redirect_uri=redirect, response_type="code", scope="openid",
                      state=state, nonce=nonce, code_challenge=challenge, code_challenge_method="S256"))
        res = RedirectResponse(info["authorization_endpoint"]+"?"+q)
        res.set_cookie("vx_oidc_binding", browser, max_age=300, httponly=True, secure=True, samesite="lax")
        return res

    @app.get("/api/auth/oidc/callback")
    def callback(req: Request, state: str, code: str):
        with transaction(True) as c:
            old = c.one("SELECT * FROM vv_oidc_state WHERE id=? AND expires>?", (digest(state), time.time()))
            if not old or not secrets.compare_digest(old["browser"], digest(req.cookies.get("vx_oidc_binding", ""))):
                raise HTTPException(401, "Invalid sign-in state")
            c.exec("DELETE FROM vv_oidc_state WHERE id=?", (digest(state),))
        try:
            info = discover()
            issuer, client, redirect = config()
            auth = (client, os.environ["VX_OIDC_CLIENT_SECRET"]
                    ) if os.environ.get("VX_OIDC_CLIENT_SECRET") else None
            with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as h:
                r = h.post(info["token_endpoint"], data=dict(grant_type="authorization_code", code=code,
                           client_id=client, redirect_uri=redirect, code_verifier=old["verifier"]), auth=auth)
                r.raise_for_status()
                token = r.json()["id_token"]
                header = jwt.get_unverified_header(token)
                if header.get("alg") != "RS256":
                    raise ValueError("Unsupported signing algorithm")
                jr = h.get(info["jwks_uri"])
                jr.raise_for_status()
                keys = [k for k in jr.json()["keys"] if k.get("kid") == header.get(
                    "kid") and k.get("kty") == "RSA" and k.get("use", "sig") == "sig"]
                if len(keys) != 1:
                    raise ValueError("Unknown identity key")
                claims = jwt.decode(token, jwt.PyJWK.from_dict(keys[0]).key, algorithms=[
                                    "RS256"], audience=client, issuer=issuer, options={"require": ["exp", "iat", "sub", "aud", "iss", "nonce"]})
                if claims["nonce"] != old["nonce"] or ("azp" in claims and claims["azp"] != client) or (isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and claims.get("azp") != client):
                    raise ValueError("Unexpected identity claims")
        except (ValueError, KeyError, httpx.HTTPError, jwt.PyJWTError) as e:
            raise HTTPException(401, "Identity provider sign-in failed") from e
        with transaction() as c:
            link = c.one("SELECT actor FROM vv_federated WHERE identity_key=?",
                         (digest([issuer, claims["sub"]]),))
        if not link:
            raise HTTPException(403, "Ask your operator to provision this identity")
        token, _ = open_session(link["actor"])
        res = RedirectResponse("/")
        res.delete_cookie("vx_oidc_binding")
        res.set_cookie(session_cookie, token, max_age=28800, httponly=True, secure=True, samesite="strict")
        return res
