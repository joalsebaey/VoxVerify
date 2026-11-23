import base64
import hashlib
import json
import os
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from voxverify import api, db, oidc


class IdentityFlow(unittest.TestCase):
    def test_oidc_session_with_bound_state_and_signed_token(self):
        issuer = "https://id.example.invalid"
        app_url = "https://workspace.example.invalid"
        callback = app_url + "/api/auth/oidc/callback"
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "VX_HOME": tmp, "VX_SQLSERVER_DSN": "", "VX_OIDC_ISSUER": issuer,
            "VX_OIDC_CLIENT_ID": "workbench", "VX_OIDC_REDIRECT_URI": callback,
            "VX_OIDC_CLIENT_SECRET": ""
        }):
            db.init_db()
            actor = db.create_user("reviewer-sso", secrets.token_urlsafe(), "reviewer")
            subject = "oidc-user-id"
            with db.transaction(True) as conn:
                conn.exec("INSERT INTO vv_federated VALUES (?,?)", (db.digest([issuer, subject]), actor))
            private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
            jwk.update(kid="test-key", alg="RS256", use="sig")
            captured = {}

            def respond(request):
                path = request.url.path
                if path.endswith("openid-configuration"):
                    return httpx.Response(200, json={
                        "issuer": issuer, "authorization_endpoint": issuer + "/authorize",
                        "token_endpoint": issuer + "/token", "jwks_uri": issuer + "/keys"})
                if path == "/keys":
                    return httpx.Response(200, json={"keys": [jwk]})
                self.assertEqual(path, "/token")
                body = parse_qs(request.read().decode())
                challenge = base64.urlsafe_b64encode(hashlib.sha256(
                    body["code_verifier"][0].encode()).digest()).decode().rstrip("=")
                self.assertEqual(challenge, captured["code_challenge"][0])
                now = int(time.time())
                token = jwt.encode({"sub": subject, "exp": now+120, "iat": now, "aud": "workbench",
                                    "iss": issuer, "nonce": captured["nonce"][0]}, private, algorithm="RS256",
                                   headers={"kid": "test-key"})
                return httpx.Response(200, json={"id_token": token})

            original_client = httpx.Client

            def provider_client(**kwargs):
                return original_client(transport=httpx.MockTransport(respond), **kwargs)

            with TestClient(api.app, base_url=app_url, follow_redirects=False) as browser, TestClient(api.app, base_url=app_url, follow_redirects=False) as other, patch.object(oidc.httpx, "Client", side_effect=provider_client):
                start = browser.get("/api/auth/oidc/start")
                self.assertEqual(start.status_code, 307)
                captured.update(parse_qs(urlsplit(start.headers["location"]).query))
                self.assertEqual(captured["code_challenge_method"], ["S256"])
                params = {"state": captured["state"][0], "code": "qa-code"}
                self.assertEqual(other.get("/api/auth/oidc/callback", params=params).status_code, 401)
                self.assertEqual(browser.get("/api/auth/oidc/callback", params=params).status_code, 307)
                me = browser.get("/api/auth/me").json()
                self.assertEqual((me["username"], me["projects"][0]["role"]), ("reviewer-sso", "reviewer"))
                self.assertEqual(browser.get("/api/auth/oidc/callback", params=params).status_code, 401)
