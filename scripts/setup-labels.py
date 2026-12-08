#!/usr/bin/env python3
"""Create the inbox labels in the repo from config.json (skips ones that exist). Run once, with a token
that can write the repo (the owner's or the operator's): setup-labels.py"""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import team_config  # noqa: E402

LABELS = {
    "research": ("#1d76db", "Needs current info or comparisons (research/NOC agent)"),
    "build": ("#0e8a16", "Build or test an app/UI (builder agent)"),
    "ops": ("#5319e7", "Infrastructure work (operator)"),
    "noc": ("#b60205", "NOC agent / backup operator"),
    "needs-approval": ("#fbca04", "A plan is waiting for the owner"),
    "approved": ("#0b6e0b", "OWNER ONLY: run the latest plan"),
    "blocked": ("#d93f0b", "Waiting on something only the owner can do"),
    "canceled": ("#555555", "OWNER ONLY: stop and close"),
    "done": ("#c2e0c6", "Finished"),
    "todo": ("#c5def5", "A task for the owner; no agent works it"),
    "emergency": ("#e11d21", "Fixed without approval because it couldn't wait"),
}

cfg = team_config.load()
tok = team_config.secret("forge-token")


def call(method, path, data=None):
    req = urllib.request.Request(cfg["api"] + path, method=method,
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Authorization": "token " + tok, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        b = r.read()
        return json.loads(b) if b else None


have = {l["name"] for l in call("GET", f"/repos/{cfg['repo']}/labels?limit=100")}
for name, (color, desc) in LABELS.items():
    if name in have:
        print(f"exists: {name}")
        continue
    call("POST", f"/repos/{cfg['repo']}/labels", {"name": name, "color": color, "description": desc})
    print(f"created: {name}")
