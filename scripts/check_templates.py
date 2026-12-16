#!/usr/bin/env python3
"""PR checks for the Harness templates repo (Standard Practice sections 6 and 9).

  lint                   naming, version format, scope, plugin/image, variable and pin lint
  classify --base REF    changed files must be a valid bugfix / minor / major
  stable   --base REF    a pipeline template stable move must keep inputs identical
  promotion --base REF --branch B   (account repo) a promote/<team> PR may only touch that team's templates

Templates live at .harness/orgs/<org>/templates/<id>/<id>_vX.Y.yaml; Harness GitX registers them from there.
A copy lives in harness-templates-prod (org InternalOps) and in every team repo; keep them in step.
A team repo carries team.yaml (team, org, prefix, target_org); the account repo carries teams.yaml (who may promote what).
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ORGS = ROOT / ".harness" / "orgs"
TEAM = yaml.safe_load((ROOT / "team.yaml").read_text()) if (ROOT / "team.yaml").exists() else {}
ORG_OF = {"sandbox": TEAM.get("org", "TemplateSandbox"), "production": TEAM.get("target_org", "InternalOps")}
PREFIX = TEAM.get("prefix", "")
VERSION_RE = re.compile(r"^v(\d+)\.(\d+)$")
FILE_RE = re.compile(r"^(?P<id>[a-z0-9_]+)_(?P<ver>v\d+\.\d+)\.yaml$")
TYPE_KEY = {"Step": "step", "Stage": "stage", "StepGroup": "stepgroup", "Pipeline": "pipeline"}
VAR_RE = re.compile(r"<\+variable\.account\.([A-Za-z0-9_]+)>")

errors: list[str] = []


def err(path, msg):
    errors.append(f"{path}: {msg}")


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def git_show(ref, path):
    r = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=ROOT, capture_output=True, text=True)
    return yaml.safe_load(r.stdout) if r.returncode == 0 else None


def vkey(label):
    m = VERSION_RE.match(label)
    return (int(m[1]), int(m[2]))


def walk(node, path=()):
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, path + (i,))


def inputs_sig(doc):
    """Every runtime input (path and exact value). Any difference is an input-contract change."""
    return {"/".join(map(str, p)): n for p, n in walk(doc["template"]["spec"])
            if isinstance(n, str) and "<+input>" in n}


def skeleton(doc):
    """What runs, in what order: (identifier, type) for every stage/step, plus failure strategies."""
    out = []
    for _, n in walk(doc["template"]["spec"]):
        if isinstance(n, dict) and "identifier" in n:
            out.append((n["identifier"], n.get("type")))
    out.append(json.dumps(
        [n for p, n in walk(doc["template"]["spec"]) if p and p[-1] == "failureStrategies"], sort_keys=True))
    return out


def pins(doc):
    return sorted((n["templateRef"], n.get("versionLabel")) for _, n in walk(doc["template"]["spec"])
                  if isinstance(n, dict) and "templateRef" in n)


def without_pin_versions(doc):
    """The template spec with every downstream pin's versionLabel blanked: what must stay identical in a MINOR."""
    def strip(n):
        if isinstance(n, dict):
            return {k: (None if k == "versionLabel" and "templateRef" in n else strip(v)) for k, v in n.items()}
        if isinstance(n, list):
            return [strip(v) for v in n]
        return n
    return strip(doc["template"]["spec"])


def structure(doc):
    """Skeleton plus downstream pins and every non-input value: a bugfix may only change the *how*
    inside a step, so for a bugfix we additionally require the same step/stage skeleton and pins."""
    return skeleton(doc), pins(doc)


def load_templates():
    for f in sorted(ORGS.glob("*/templates/*/*.yaml")):
        yield f, yaml.safe_load(f.read_text())


def template_type(ref):
    ident = ref.split(".", 1)[-1]
    for f, d in load_templates():
        if d["template"]["identifier"] == ident:
            return d["template"]["type"]
    return None


# ---------------------------------------------------------------- lint
def lint():
    required_vars = set(yaml.safe_load((ROOT / "variables" / "required.yaml").read_text())["account_variables"])
    for f, d in load_templates():
        rel = f.relative_to(ROOT)
        t = d["template"]
        m = FILE_RE.match(f.name)
        if not m:
            err(rel, "file name must be <identifier>_vMAJOR.MINOR.yaml")
            continue
        if not VERSION_RE.match(t.get("versionLabel", "")):
            err(rel, f"versionLabel {t.get('versionLabel')!r} is not vMAJOR.MINOR (no patch versions)")
        if (m["id"], m["ver"]) != (t["identifier"], t["versionLabel"]):
            err(rel, "file name does not match identifier/versionLabel")
        if f.parent.name != t["identifier"]:
            err(rel, f"must live in .harness/orgs/<org>/templates/{t['identifier']}/")
        if t.get("orgIdentifier") != f.parent.parent.parent.name:
            err(rel, f"orgIdentifier {t.get('orgIdentifier')!r} must equal the org folder {f.parent.parent.parent.name!r}")
        if f.parent.parent.parent.name != ORG_OF[REPO_ACCOUNT]:
            err(rel, f"this repo only holds org {ORG_OF[REPO_ACCOUNT]}")
        if REPO_ACCOUNT == "sandbox" and not t["identifier"].startswith(PREFIX):
            err(rel, f"identifier must start with this team's prefix {PREFIX!r} (account-level ids share one namespace)")
        if "projectIdentifier" in t:
            err(rel, "projectIdentifier set: templates must be org scope")
        text = f.read_text()
        for ref in re.findall(r"\b(?:org|project)\.[A-Za-z0-9_]+", text):
            err(rel, f"references {ref}: account templates may only reference account-scope objects")
        for _, n in walk(t["spec"]):
            if isinstance(n, dict) and "image" in n and isinstance(n["image"], str):
                img = n["image"]
                if "<+variable.account." not in img:
                    err(rel, f"image {img!r} is hard-coded: tag must be an account variable")
        for var in VAR_RE.findall(text):
            if var not in required_vars:
                err(rel, f"account variable {var!r} missing from variables/required.yaml")
        for _, n in walk(t["spec"]):
            if isinstance(n, dict) and "templateRef" in n:
                ttype = template_type(n["templateRef"])
                if ttype == "Pipeline" and "versionLabel" in n:
                    err(rel, "pipeline template references must not pin versionLabel")
                if ttype != "Pipeline" and "versionLabel" not in n:
                    err(rel, f"{n['templateRef']} must be pinned with an exact versionLabel")
    # consumer pipelines we control
    for f in sorted((ROOT / "tests" / "pipelines").glob("*.yaml")):
        d = yaml.safe_load(f.read_text())
        for _, n in walk(d):
            if isinstance(n, dict) and "templateRef" in n:
                ttype = template_type(n["templateRef"])
                pinned = "versionLabel" in n
                if ttype == "Pipeline" and pinned:
                    err(f.relative_to(ROOT), f"{n['templateRef']}: pipeline template must follow stable")
                if ttype not in (None, "Pipeline") and not pinned:
                    err(f.relative_to(ROOT), f"{n['templateRef']}: must pin an exact version")
    # stable.yaml must point at versions that exist
    stable = yaml.safe_load((ROOT / "stable.yaml").read_text())
    have = {(d["template"]["identifier"], d["template"]["versionLabel"]) for _, d in load_templates()}
    for acct, scopes in stable.items():
        for ttype, items in scopes["account"].items():
            for ident, ver in items.items():
                if (ident, ver) not in have and acct == REPO_ACCOUNT:
                    err("stable.yaml", f"{acct}.{ttype}.{ident} -> {ver} has no template file")


def relocated(base, path, new):
    """A file added here that already existed at the same name elsewhere in the base with identical content
    (ignoring orgIdentifier) is a layout move, not a new version."""
    names = git("ls-tree", "-r", "--name-only", base, "--", ".harness").splitlines()
    strip = lambda d: {**d, "template": {k: v for k, v in d["template"].items() if k != "orgIdentifier"}}  # noqa: E731
    return any(Path(n).name == Path(path).name and n != path and (old := git_show(base, n))
               and strip(old) == strip(new) for n in names)


# ---------------------------------------------------------------- classify
def classify(base):
    required = {}
    for line in git("diff", "--name-status", "--no-renames", f"{base}...HEAD", "--", ".harness/orgs").splitlines():
        status, path = line.split("\t")
        m = FILE_RE.match(Path(path).name)
        if not m:
            continue
        if status == "D":
            # Retirement: only the sandbox repo may delete, and only a version that never reached production
            # (not pinned in the base stable.yaml production section). The prod repo never deletes versions.
            ident, ver = m["id"], m["ver"]
            gone = git_show(base, path) or {}
            tkey = TYPE_KEY.get(gone.get("template", {}).get("type"))
            pinned = ((git_show(base, "stable.yaml") or {}).get("production", {}).get("account", {})
                      .get(tkey, {}).get(ident)) == ver
            if REPO_ACCOUNT == "sandbox" and not pinned:
                print(f"{path}: retire (never reached production)")
            elif REPO_ACCOUNT == "sandbox":
                err(path, "pinned in production stable.yaml: a version that reached production is never deleted "
                          "before end of life")
            else:
                err(path, "versions are never deleted from the production repo before end of life")
            continue
        new = yaml.safe_load((ROOT / path).read_text())
        ttype, ident, ver = new["template"]["type"], m["id"], m["ver"]
        if status == "A" and relocated(base, path, new):
            print(f"{path}: relocation (same content as before the layout move)")
            continue
        if status == "M":
            old = git_show(base, path)
            kind = "bugfix"
            if inputs_sig(old) != inputs_sig(new):
                err(path, "bugfix changed inputs: this is a MAJOR (new version file)")
            if structure(old) != structure(new):
                err(path, "bugfix changed step/stage structure or downstream pins: this is a MINOR/MAJOR")
        elif status == "A":
            siblings = [p for p in (ROOT / path).parent.glob(f"{ident}_v*.yaml") if p.name != Path(path).name]
            prev = max(siblings, key=lambda p: vkey(FILE_RE.match(p.name)["ver"]), default=None) \
                if siblings else None
            prev = None if prev is None or vkey(FILE_RE.match(prev.name)["ver"]) >= vkey(ver) else prev
            if prev is None:
                kind = "major"
            elif vkey(ver)[0] == vkey(FILE_RE.match(prev.name)["ver"])[0]:
                kind = "minor"
                old = yaml.safe_load(prev.read_text())
                if inputs_sig(old) != inputs_sig(new):
                    err(path, "minor changed inputs: inputs may only change in a MAJOR")
                if skeleton(old) != skeleton(new):
                    err(path, "minor changed step/stage structure: that is a MAJOR")
                if pins(old) == pins(new):
                    err(path, "a MINOR is only a downstream pin bump and no pin changed: a content change is a "
                              "bugfix, edit the existing version file in place")
                elif without_pin_versions(old) != without_pin_versions(new):
                    err(path, "minor changed more than downstream pin versions: that is a bugfix or a MAJOR")
            else:
                kind = "major"
                if ttype == "Pipeline":
                    old = yaml.safe_load(prev.read_text())
                    if inputs_sig(old) != inputs_sig(new):
                        err(path, f"pipeline template MAJOR must ship as a new identifier ({ident}_2 v1.0), "
                                  "never as a stable move")
            if kind == "major" and not (ROOT / "docs" / "migrations" / f"{ident}_{ver}.md").exists():
                err(path, f"MAJOR requires migration notes at docs/migrations/{ident}_{ver}.md")
        else:
            continue
        required[path] = kind
        print(f"{path}: {kind}")
    return required


# ---------------------------------------------------------------- stable
def stable(base):
    new = yaml.safe_load((ROOT / "stable.yaml").read_text())
    old = git_show(base, "stable.yaml") or {}
    for acct, scopes in new.items():
        for ident, ver in scopes["account"].get("pipeline", {}).items():
            prev = old.get(acct, {}).get("account", {}).get("pipeline", {}).get(ident)
            if prev in (None, ver):
                continue
            rel = lambda v: f".harness/orgs/{ORG_OF[REPO_ACCOUNT]}/templates/{ident}/{ident}_{v}.yaml"  # noqa: E731
            # the previous version is read from the base: it may have been retired in this PR
            old_doc = yaml.safe_load((ROOT / rel(prev)).read_text()) if (ROOT / rel(prev)).exists() \
                else git_show(base, rel(prev))
            if old_doc is None:
                err("stable.yaml", f"{acct}: {ident} {prev} -> {ver}: cannot find the previous version to compare")
            elif inputs_sig(old_doc) != inputs_sig(yaml.safe_load((ROOT / rel(ver)).read_text())):
                err("stable.yaml", f"{acct}: {ident} {prev} -> {ver} changes inputs; stable may only move to "
                                   "identical inputs")
            else:
                print(f"stable.yaml: {acct} {ident} {prev} -> {ver} inputs identical")


# ---------------------------------------------------------------- promotion (account repo)
NOTES_RE = re.compile(r"^docs/migrations/(?P<id>[a-z0-9_]+)_v\d+\.\d+\.md$")
BRANCH_RE = re.compile(r"^(?:revert-\d+-)?promote/(?P<team>[a-z0-9][a-z0-9-]*)$")


def promotion(base, branch):
    """A PR that touches templates must come from promote/<team> (or a revert of one) and touch only that team's
    prefix, under the account org, plus that team's docs/migrations notes. Nothing else (stable.yaml, teams.yaml,
    scripts) may change in it."""
    changed = git("diff", "--name-only", "--no-renames", f"{base}...HEAD").splitlines()
    tpl_root = f".harness/orgs/{ORG_OF['production']}/templates/"
    touched = [c for c in changed if c.startswith(".harness/orgs/")]
    if not touched:
        print("no template changes, not a promotion")
        return
    teams = (yaml.safe_load((ROOT / "teams.yaml").read_text()) or {}).get("teams", {})
    m = BRANCH_RE.match(branch or "")
    if not m:
        err(branch, "template changes must come from a promote/<team> branch (or a revert of one)")
        return
    team = teams.get(m["team"])
    if team is None:
        err("teams.yaml", f"team {m['team']!r} is not registered")
        return
    prefix = team.get("prefix", "")
    others = [t["prefix"] for k, t in teams.items() if k != m["team"] and t.get("prefix")]
    for c in changed:
        note = NOTES_RE.match(c)
        if not c.startswith(tpl_root) and not note:
            err(c, f"a promotion from {m['team']} may only change files under {tpl_root} "
                   "or its migration notes at docs/migrations/<id>_vX.Y.md")
            continue
        # a MAJOR's migration notes travel in the same PR and follow the same ownership rule as the template
        ident = note["id"] if note else c[len(tpl_root):].split("/", 1)[0]
        if prefix and not ident.startswith(prefix):
            err(c, f"{m['team']} may only promote identifiers starting with {prefix!r}")
        elif not prefix and any(ident.startswith(o) for o in others):
            err(c, f"identifier {ident!r} is inside another team's prefix")
        else:
            print(f"{c}: owned by {m['team']}")


REPO_ACCOUNT = (ROOT / ".repo-account").read_text().strip() if (ROOT / ".repo-account").exists() else "sandbox"

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["lint", "classify", "stable", "promotion"])
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--branch", default="")
    a = ap.parse_args()
    {"lint": lint, "classify": lambda: classify(a.base), "stable": lambda: stable(a.base),
     "promotion": lambda: promotion(a.base, a.branch)}[a.cmd]()
    if errors:
        print("\n".join(f"FAIL {e}" for e in errors), file=sys.stderr)
        sys.exit(1)
    print(f"{a.cmd}: ok")
