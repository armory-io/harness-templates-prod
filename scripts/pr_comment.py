#!/usr/bin/env python3
"""Create or update the single validation comment on a pull request, one section per CI stage.

Authenticates as the GitHub App (JWT signed with openssl, exchanged for an installation token), so no personal
token is needed. Env: APP_ID, INSTALLATION_ID, APP_KEY (PEM), REPO (owner/name), PR_NUMBER, SECTION (validate|plan|review|gate),
STATUS (SUCCEEDED|FAILED|...), BODY_FILE (optional text), EXEC_URL (optional link back to the Harness run).
"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

API = "https://api.github.com"
MARK = "<!-- harness-pr-validate -->"
ORDER = [("validate", "Validate"), ("plan", "Terraform plan"), ("review", "AI review"), ("gate", "Gate")]
MAX_BODY = 6000


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=")


def app_jwt(app_id, key):
    now = int(time.time())
    head = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = b64(json.dumps({"iat": now - 60, "exp": now + 540, "iss": app_id}).encode())
    signing = head + b"." + claims
    with tempfile.NamedTemporaryFile("w", suffix=".pem") as f:
        f.write(key if key.endswith("\n") else key + "\n")
        f.flush()
        sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", f.name], input=signing,
                             capture_output=True, check=True).stdout
    return (signing + b"." + b64(sig)).decode()


def call(method, url, token, body=None):
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or "null")


def sections(body):
    return {m[1]: m[2] for m in re.finditer(r"<!-- section:(\w+) -->\n(.*?)\n<!-- /section:\1 -->", body or "", re.S)}


def trim(text):
    if len(text) <= MAX_BODY:
        return text
    return text[:MAX_BODY // 2] + "\n... (trimmed, see the Harness run for the full output) ...\n" + text[-MAX_BODY // 2:]


def main():
    e = os.environ
    app_id, inst, key, repo, pr = e["APP_ID"], e["INSTALLATION_ID"], e["APP_KEY"], e["REPO"], e["PR_NUMBER"]
    section, status = e["SECTION"], e.get("STATUS", "")
    text = ""
    if e.get("BODY_FILE") and os.path.exists(e["BODY_FILE"]):
        text = open(e["BODY_FILE"], errors="replace").read().strip()
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)

    token = call("POST", f"{API}/app/installations/{inst}/access_tokens", app_jwt(app_id, key))["token"]
    ok = status in ("SUCCEEDED", "SUCCESS")

    comments = call("GET", f"{API}/repos/{repo}/issues/{pr}/comments?per_page=100", token)
    mine = next((c for c in comments if MARK in c["body"]), None)
    parts = sections(mine["body"]) if mine else {}

    # The AI review is a soft requirement, so the gate passes. Surface a negative verdict here so a green gate
    # never hides it.
    warn = section == "gate" and parts.get("review", "").startswith("\u274c")
    if warn:
        text += "\nWARNING AI review requested changes. Not blocking (soft requirement); see the AI review section."
    icon = "\u2705" if ok else "\u274c"
    block = f"{icon} **{dict(ORDER)[section]}**: {'passed' if ok else 'FAILED'}"
    if warn:
        block += " (with an AI review warning)"
    if text:
        block += f"\n\n<details{'' if ok and not warn else ' open'}><summary>Output</summary>\n\n```\n{trim(text)}\n```\n\n</details>"
    parts[section] = block

    body = f"{MARK}\n## Template validation\n\n"
    for key_, _ in ORDER:
        if key_ in parts:
            body += f"<!-- section:{key_} -->\n{parts[key_]}\n<!-- /section:{key_} -->\n\n"
    if e.get("EXEC_URL"):
        body += f"[Harness run]({e['EXEC_URL']}) · updated on every push\n"
    if mine:
        call("PATCH", f"{API}/repos/{repo}/issues/comments/{mine['id']}", token, {"body": body})
    else:
        call("POST", f"{API}/repos/{repo}/issues/{pr}/comments", token, {"body": body})


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:  # a comment failure must never fail the validation itself
        print(f"pr_comment: could not post comment: {ex}", file=sys.stderr)
