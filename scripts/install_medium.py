"""Install openai/whisper-medium via the Hub API (same flow as install_models.py)."""
import json, os, time, urllib.request, urllib.error, http.cookiejar
BASE = "http://127.0.0.1:8080"; PROJECT = "speech-lab"
cj = http.cookiejar.MozillaCookieJar('/tmp/vv-cookies.txt')
try: cj.load(ignore_discard=True, ignore_expires=True)
except FileNotFoundError: pass
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def req(method, path, body=None, headers=None):
    req = urllib.request.Request(BASE+path, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type":"application/json", **(headers or {})}, method=method)
    with opener.open(req, timeout=60) as r: return r.status, json.load(r)
pw = os.environ.get("VX_BOOTSTRAP_PASSWORD")
if not pw:
    raise SystemExit("Set VX_BOOTSTRAP_PASSWORD to your admin password.")
status, login = req("POST", "/api/auth/login", {"username":"admin","password": pw})
csrf = login["csrf"]; cj.save(ignore_discard=True, ignore_expires=True)
print("logged in, csrf", csrf[:6], flush=True)
status, job = req("POST", f"/api/v1/projects/{PROJECT}/model-hub/job",
                  {"task":"stt","repo":"openai/whisper-medium"}, {"X-CSRF-Token": csrf})
print("start:", status, job, flush=True)
deadline = time.time() + 40*60
while time.time() < deadline:
    time.sleep(15)
    status, j = req("GET", f"/api/v1/projects/{PROJECT}/model-hub/job?task=stt")
    print(j.get("stage"), j.get("downloaded"), "/", j.get("total"), j.get("file",""), flush=True)
    if j.get("stage") in ("ready","failed"):
        print(json.dumps(j, ensure_ascii=False, indent=2), flush=True); break
else:
    print("TIMEOUT", flush=True)
