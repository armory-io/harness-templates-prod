#!/usr/bin/env python3
"""Checks for Harness worker agent sources and the pipelines that use them (non-template content).

Agents live at .harness/agents/<org>/<project>/<id>.yaml (the file stem is the agent identifier). The header comment
records the deployed version ("Deployed as vX.Y.Z" or "(vX.Y.Z, ...)"). Pipelines pin agents as agentName: <id>@<version>.

  lint   every agent file parses, has the agent: shape, no literal secrets, HARNESS_TOKEN comes from a secret
  usage  every agentName: <id>@<ver> in this repo's pipelines resolves to a source file in the same org/project, and
         the pinned version equals the version recorded in that file's header
"""
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / ".harness" / "agents"
errors = []


def err(where, msg):
    errors.append(f"{where}: {msg}")


def agent_files():
    return sorted(AGENTS.glob("*/*/*.yaml"))


def header_version(text):
    m = re.search(r"^#.*?\b(?:[Dd]eployed as |\()v?(\d+\.\d+\.\d+)", text, re.M)
    return m.group(1) if m else None


def lint():
    for f in AGENTS.rglob("*.yaml"):
        rel = f.relative_to(ROOT).as_posix()
        if f.parent.parent.parent != AGENTS:
            err(rel, "agents must live at .harness/agents/<org>/<project>/<id>.yaml")
            continue
        text = f.read_text()
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as e:
            err(rel, f"not valid YAML: {e}")
            continue
        agent = (doc or {}).get("agent")
        if not isinstance(agent, dict):
            err(rel, "missing top-level 'agent:' mapping")
            continue
        if not re.match(r"^[a-z][a-z0-9_]*$", f.stem):
            err(rel, "file name must be the agent identifier (lowercase, digits, underscores)")
        if not text.lstrip().startswith("# Source for Harness"):
            err(rel, "first line must be the '# Source for Harness ...' header comment")
        if header_version(text) is None:
            err(rel, "header must record the deployed version (e.g. 'Deployed as v1.0.2')")
        if re.search(r"\b(?:pat|sat)\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.", text):
            err(rel, "contains what looks like a literal Harness token; use <+secrets.getValue(...)>")
        with_ = agent.get("with") or {}
        if str(agent.get("uses", "")).startswith("harnessAI@"):
            if not with_.get("connector"):
                err(rel, "harnessAI agents must set with.connector")
            if not with_.get("max_turns"):
                err(rel, "harnessAI agents must set with.max_turns")
            for k, v in (with_.get("env") or {}).items():
                if re.search(r"(TOKEN|KEY|SECRET|PASSWORD|WEBHOOK)", k) and "secrets.getValue" not in str(v):
                    err(rel, f"env {k} must come from <+secrets.getValue(...)>, not a literal")


def pipeline_files():
    pats = [".harness/pipelines/*.yaml", ".harness/orgs/**/pipelines/**/*.yaml"]
    return sorted({p for pat in pats for p in ROOT.glob(pat)})


def usage():
    known = {}
    for f in agent_files():
        org, project = f.parent.parent.name, f.parent.name
        known[(org, project, f.stem)] = header_version(f.read_text())
    for f in pipeline_files():
        rel = f.relative_to(ROOT).as_posix()
        text = f.read_text()
        try:
            doc = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            continue
        pipe = doc.get("pipeline") or {}
        org, project = pipe.get("orgIdentifier"), pipe.get("projectIdentifier")
        for m in re.finditer(r"^\s*agentName:\s*([A-Za-z0-9_]+)@(\S+)\s*$", text, re.M):
            ident, pin = m.groups()
            if ident == "autofixAgent" or "@" not in m.group(0):
                continue
            key = (org, project, ident)
            if key not in known:
                err(rel, f"uses agent {ident}@{pin} but .harness/agents/{org}/{project}/{ident}.yaml does not exist")
            elif known[key] != pin:
                err(rel, f"pins {ident}@{pin} but the source file records v{known[key]}; update one to match the deployed agent")
            else:
                print(f"{rel}: {ident}@{pin} ok")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("lint", "all"):
        lint()
    if cmd in ("usage", "all"):
        usage()
    if errors:
        print("\n".join(f"FAIL {e}" for e in errors), file=sys.stderr)
        sys.exit(1)
    print(f"check_agents {cmd}: ok")
