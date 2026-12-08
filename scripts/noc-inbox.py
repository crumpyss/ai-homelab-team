#!/usr/bin/env python3
"""Inbox wake for the NOC agent. Cron runs it every 15 minutes on the NOC agent's machine.

Runs `inbox.py queue research noc` and `inbox.py stale-ops 60`. If either lists issues, it POSTs
{"kind": "inbox", "issues": [...]} to the wake webhook, at most once per 60 minutes for the same set of
issue numbers (a changed set wakes it again at once). Empty queue: no POST, state cleared.

Flags: --dry-run (print what would be sent, never POST or touch state)
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import noc_wake as w  # noqa: E402

REPEAT_MIN = 60
STATE = "inbox.json"


def run(*args):
    r = subprocess.run([sys.executable, os.path.join(HERE, "inbox.py"), *args],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"inbox.py {' '.join(args)} rc={r.returncode}: {r.stderr.strip()[:200]}")
    return [l.strip() for l in r.stdout.splitlines() if re.match(r"#\d+\b", l.strip())]


def main(argv):
    dry = "--dry-run" in argv
    lk = w.lock("inbox.lock")
    if lk is None:
        w.log("inbox.log", "skip: previous run still going")
        return 0
    try:
        lines = run("queue", "research", "noc") + run("stale-ops", "60")
    except (RuntimeError, subprocess.SubprocessError) as e:
        w.log("inbox.log", f"error: {e} posts=0")  # never wake on our own error
        return 1

    nums = sorted({int(re.match(r"#(\d+)", l).group(1)) for l in lines})
    if dry:
        print(f"issues={nums}")
        for l in lines:
            print(l)
        return 0

    now = int(time.time())
    state = w.load_state(STATE)
    if not nums:
        if state:
            w.save_state(STATE, {})
        w.log("inbox.log", "empty posts=0")
        return 0
    if state.get("nums") == nums and now - state.get("last_wake", 0) < REPEAT_MIN * 60:
        w.log("inbox.log", f"unchanged issues={nums} posts=0")
        return 0

    status = w.post({"kind": "inbox", "issues": lines, "ts": now})
    ok = 200 <= status < 300
    if ok:
        w.save_state(STATE, {"nums": nums, "last_wake": now})
    w.log("inbox.log", f"issues={nums} posts=1 http={status}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
