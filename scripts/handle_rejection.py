#!/usr/bin/env python3
"""A promotion PR was closed without merging: open a revert PR in the sandbox repo for each sandbox change that
was in it, so sandbox main does not keep (and re-promote) a change production rejected.

A promotion PR is a snapshot of sandbox main at a SHA (title `promote: templates at <sha>`). The changes in it are
the first-parent commits on sandbox main after the previous merged promotion up to that SHA. For each one
(newest first) this opens a `rejected-promotion-revert` PR (or an issue when the revert conflicts) and comments on the
original sandbox PR. A promotion PR labelled `superseded` is being closed to tidy up, not rejected, and is ignored.
While any such PR/issue is open the promote pipeline refuses to open a new promotion
(scripts/promotion_hold.py in the sandbox repo); closing it without merging is the override.

Env: APP_ID, INSTALLATION_ID, APP_KEY, SANDBOX_REPO, PROD_REPO (owner/name), PR_NUMBER (the closed promotion PR),
EXEC_URL (optional). DRY_RUN=1 prints instead of pushing/opening; SANDBOX_CLONE_URL overrides the clone URL (tests).
"""
import os
import re
import subprocess
import sys
import tempfile

import gh_app

LABEL = "rejected-promotion-revert"
TITLE_RE = re.compile(r"^promote: templates at ([0-9a-f]{40})$")


def git(cwd, *args, check=True):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r


def promos(token, prod):
    """Closed promotion PRs in prod, newest first: (number, sha, merged)."""
    out = []
    for p in gh_app.call("GET", f"/repos/{prod}/pulls?state=closed&per_page=100&sort=created&direction=desc", token):
        m = TITLE_RE.match(p["title"])
        if m:
            out.append((p["number"], m[1], bool(p["merged_at"])))
    return out


def changes(clone, base, head):
    """First-parent commits base..head, newest first. Without a base, only the promoted commit itself."""
    if not base:
        return [head]
    return git(clone, "rev-list", "--first-parent", f"{base}..{head}").stdout.split()


def skip_reason(clone, c):
    subj = git(clone, "log", "-1", "--format=%s", c).stdout.strip()
    if subj.startswith("Revert ") or "/revert/" in subj:
        return "is itself a revert"
    if git(clone, "log", "origin/main", "-1", "--format=%h", f"--grep=This reverts commit {c}").stdout.strip():
        return "is already reverted on main"
    return None


def main():
    e = os.environ
    sandbox, prod, number = e["SANDBOX_REPO"], e["PROD_REPO"], int(e["PR_NUMBER"])
    dry = e.get("DRY_RUN") == "1"
    token = gh_app.installation_token(e)
    pr = gh_app.call("GET", f"/repos/{prod}/pulls/{number}", token)
    m = TITLE_RE.match(pr["title"])
    if pr["merged_at"] or pr["state"] != "closed" or not m:
        print("not a rejected promotion PR, nothing to do")
        return
    if any(l["name"] == "superseded" for l in pr.get("labels", [])):
        print("labelled superseded: closed to tidy up, not a rejection")
        return
    sha = m[1]
    history = promos(token, prod)
    later = [n for n, _, merged in history if n > number and merged]
    if later:
        print(f"superseded by merged promotion #{later[0]}: its snapshot already contains these changes in production")
        return
    base = next((s for n, s, merged in history if n < number and merged), None)

    clone = tempfile.mkdtemp(prefix="sandbox-")
    url = e.get("SANDBOX_CLONE_URL") or f"https://x-access-token:{token}@github.com/{sandbox}.git"
    subprocess.run(["git", "clone", "-q", url, clone], check=True)
    git(clone, "config", "user.name", "harness-template-promotion")
    git(clone, "config", "user.email", "noreply@harness.io")
    run = f"\n\n[Harness run]({e['EXEC_URL']})" if e.get("EXEC_URL") else ""
    prod_url = pr["html_url"]
    gh_app.call("POST", f"/repos/{sandbox}/labels", token, {"name": LABEL, "color": "b60205",
                "description": "Reverts a change production rejected; blocks new promotions while open"}) if not dry else None

    opened = []
    for c in changes(clone, base, sha):
        why = skip_reason(clone, c)
        short = c[:7]
        if why:
            print(f"{short}: skipped ({why})")
            continue
        subj = git(clone, "log", "-1", "--format=%s", c).stdout.strip()
        orig = [p for p in gh_app.call("GET", f"/repos/{sandbox}/commits/{c}/pulls", token) if p.get("merged_at")] if not dry else []
        orig_pr = orig[0] if orig else None
        what = f"{orig_pr['title']} (#{orig_pr['number']})" if orig_pr else subj
        branch = f"revert/rejected-{short}"
        git(clone, "checkout", "-q", "-B", branch, "origin/main")
        parents = len(git(clone, "log", "-1", "--format=%P", c).stdout.split())
        rv = git(clone, "revert", "--no-edit", *(["-m", "1"] if parents > 1 else []), c, check=False)
        title = f"fix: revert {what} (rejected in production)"[:200]
        body = (f"Production rejected promotion {prod_url} (`promote: templates at {sha}`), which contained {what}.\n\n"
                f"Merging this restores sandbox main to the state before that change so it is not promoted again. "
                f"While this stays open, new promotions are blocked (`scripts/promotion_hold.py`). To keep the change "
                f"instead, close this without merging.{run}")
        if rv.returncode:
            git(clone, "revert", "--abort", check=False)
            title = f"fix: manual revert needed: {what} (rejected in production)"[:200]
            body = (f"{body}\n\nAutomatic revert of `{c}` conflicted with later changes on main; revert it by hand and "
                    f"close this when done.")
            kind = "issue"
        else:
            kind = "pr"
        print(f"{short}: {kind}: {title}")
        if dry:
            continue
        if kind == "pr":
            git(clone, "push", "-q", "-f", "origin", branch)
            item = gh_app.call("POST", f"/repos/{sandbox}/pulls", token,
                               {"title": title, "head": branch, "base": "main", "body": body})
        else:
            item = gh_app.call("POST", f"/repos/{sandbox}/issues", token, {"title": title, "body": body})
        gh_app.call("POST", f"/repos/{sandbox}/issues/{item['number']}/labels", token, {"labels": [LABEL]})
        opened.append(item["html_url"])
        if orig_pr:
            gh_app.call("POST", f"/repos/{sandbox}/issues/{orig_pr['number']}/comments", token, {"body": (
                f"### Production release\n❌ Production rejected this change: {prod_url} was closed without merging.\n\n"
                f"Revert opened: {item['html_url']}. New promotions are blocked until it is merged or closed.{run}")})
    if opened:
        gh_app.call("POST", f"/repos/{prod}/issues/{number}/comments", token, {"body": (
            "### Rejected promotion\nSandbox revert(s) opened so sandbox main does not keep this change:\n"
            + "\n".join(f"- {u}" for u in opened) + run)})


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:
        print(f"handle_rejection: {ex}", file=sys.stderr)
        sys.exit(1)
