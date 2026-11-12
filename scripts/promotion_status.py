#!/usr/bin/env python3
"""Report the state of a promotion back on the sandbox PR that started it (GitOps-style feedback).

  opened    run by the sandbox promote pipeline after it opens the prod PR: "promotion PR is <link>, awaiting review"
  released  run by the prod publish pipeline after a promotion PR merges: "released to production" (or failed)

A promotion is identified by its sandbox commit SHA (the prod PR/commit title is `promote: templates at <sha>`).
Each state is one comment per sandbox PR, updated in place on re-runs. Authenticates as the GitHub App.
Env: APP_ID, INSTALLATION_ID, APP_KEY (PEM), SANDBOX_REPO, PROD_REPO (owner/name), EXEC_URL (optional link to the
Harness run). opened: SHA (sandbox commit). released: PROD_SHA (prod merge commit), STATUS (SUCCEEDED|FAILED).
Identical copy lives in both repos. Never fails the pipeline: a comment problem must not block a release.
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
TITLE_RE = re.compile(r"promote: templates at ([0-9a-f]{40})")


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


def call(method, path, token, body=None):
    url = path if path.startswith("http") else f"{API}{path}"
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or "null")


def upsert(token, repo, pr, marker, text):
    body = f"{marker}\n{text}"
    comments = call("GET", f"/repos/{repo}/issues/{pr}/comments?per_page=100", token)
    mine = next((c for c in comments if marker in c["body"]), None)
    if mine:
        call("PATCH", f"/repos/{repo}/issues/comments/{mine['id']}", token, {"body": body})
    else:
        call("POST", f"/repos/{repo}/issues/{pr}/comments", token, {"body": body})


def sandbox_prs(token, repo, sha):
    return [p["number"] for p in call("GET", f"/repos/{repo}/commits/{sha}/pulls", token)]


def main():
    e = os.environ
    mode = sys.argv[1]
    sandbox, prod = e["SANDBOX_REPO"], e["PROD_REPO"]
    token = call("POST", f"/app/installations/{e['INSTALLATION_ID']}/access_tokens", app_jwt(e["APP_ID"], e["APP_KEY"]))["token"]
    run = f"\n\n[Harness run]({e['EXEC_URL']})" if e.get("EXEC_URL") else ""

    if mode == "opened":
        sha = e["SHA"]
        prod_pr = next((p for p in call("GET", f"/repos/{prod}/pulls?state=open&per_page=100", token)
                        if p["title"] == f"promote: templates at {sha}"), None)
        text = (f"### Production promotion\n\U0001F680 Promotion PR opened: {prod_pr['html_url']}\n\n"
                f"Waiting for review and merge in production. Merging it releases `{sha[:7]}` to production."
                if prod_pr else
                f"### Production promotion\nNo promotion PR was opened for `{sha[:7]}` (nothing differs from production).")
        marker = "<!-- harness-promotion:opened -->"
    else:
        prod_sha = e["PROD_SHA"]
        msg = call("GET", f"/repos/{prod}/commits/{prod_sha}", token)["commit"]["message"]
        m = TITLE_RE.search(msg)
        if not m:
            print("not a promotion commit, nothing to report")
            return
        sha = m[1]
        ok = e.get("STATUS", "") in ("SUCCEEDED", "SUCCESS")
        text = (f"### Production release\n✅ Released to production at [`{prod_sha[:7]}`]"
                f"(https://github.com/{prod}/commit/{prod_sha}) (sandbox `{sha[:7]}`)."
                if ok else
                f"### Production release\n❌ The promotion merged at [`{prod_sha[:7]}`]"
                f"(https://github.com/{prod}/commit/{prod_sha}) but publishing did not succeed. "
                "Production may be partly updated: check the run, then fix forward or revert the promotion PR.")
        marker = "<!-- harness-promotion:released -->"

    prs = sandbox_prs(token, sandbox, sha)
    if not prs:
        print(f"no sandbox PR found for {sha}")
    for pr in prs:
        upsert(token, sandbox, pr, marker, text + run)
        print(f"commented on {sandbox}#{pr}")


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:
        print(f"promotion_status: could not report: {ex}", file=sys.stderr)
