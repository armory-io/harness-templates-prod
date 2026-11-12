"""GitHub App helpers shared by the promotion scripts (JWT signed with openssl, installation token, REST calls).
Identical copy lives in harness-templates-sandbox."""
import base64
import json
import subprocess
import tempfile
import time
import urllib.request

API = "https://api.github.com"


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=")


def app_jwt(app_id, key):
    now = int(time.time())
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iat": now - 60, "exp": now + 540, "iss": app_id}).encode())
    signing = head + b"." + claims
    with tempfile.NamedTemporaryFile("w", suffix=".pem") as f:
        f.write(key if key.endswith("\n") else key + "\n")
        f.flush()
        sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", f.name], input=signing,
                             capture_output=True, check=True).stdout
    return (signing + b"." + _b64(sig)).decode()


def call(method, path, token, body=None):
    url = path if path.startswith("http") else f"{API}{path}"
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or "null")


def installation_token(env):
    return call("POST", f"/app/installations/{env['INSTALLATION_ID']}/access_tokens",
                app_jwt(env["APP_ID"], env["APP_KEY"]))["token"]
