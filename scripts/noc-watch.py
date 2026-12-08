#!/usr/bin/env python3
"""NOC health watcher. Cron runs it every 15 minutes on the NOC agent's machine.

Zero AI usage while healthy: it only POSTs the wake webhook when a target goes down (and once more per
REALERT_MIN while it stays down). Recoveries are silent.

Each target gets a TCP connect to its one known port (retried once after a short pause), or a ping for
ping-only targets. Targets come from noc-targets.txt next to this script (copy noc-targets.example.txt),
or the file in $NOC_TARGETS.

Flags: --dry-run    check and print, never POST or touch state
       --test-fail  check one fake target (192.0.2.1:9) with its own state file; POSTs for real
"""
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import noc_wake as w  # noqa: E402

TARGETS = os.environ.get("NOC_TARGETS") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "noc-targets.txt")
REALERT_MIN = 60
CONNECT_TIMEOUT = 3
RETRY_PAUSE = 5


def load_targets():
    out = []
    with open(TARGETS) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            p = line.split(None, 3)
            out.append({"name": p[0], "ip": p[1], "port": None if p[2] == "-" else int(p[2])})
    return out


def ping(ip):
    wait = ["-t", "2"] if sys.platform == "darwin" else ["-W", "2"]
    r = subprocess.run(["ping", "-c", "1", *wait, ip], capture_output=True)
    return r.returncode == 0


def tcp(ip, port):
    try:
        with socket.create_connection((ip, port), timeout=CONNECT_TIMEOUT):
            return True
    except OSError:
        return False


def probe(t):
    """Error string, or None if healthy. One retry before counting a failure."""
    for attempt in (1, 2):
        if tcp(t["ip"], t["port"]) if t["port"] else ping(t["ip"]):
            return None
        if attempt == 1:
            time.sleep(RETRY_PAUSE)
    if t["port"]:
        return f"tcp {t['port']} failed ({'host answers ping' if ping(t['ip']) else 'no ping reply'})"
    return "no ping reply"


def main(argv):
    dry = "--dry-run" in argv
    test = "--test-fail" in argv
    targets = [{"name": "test-fake", "ip": "192.0.2.1", "port": 9}] if test else load_targets()
    state_name = "health-test.json" if test else ("health-alt.json" if os.environ.get("NOC_TARGETS") else "health.json")

    lk = w.lock("watch.lock")
    if lk is None:
        w.log("watch.log", "skip: previous run still going")
        return 0

    with ThreadPoolExecutor(max_workers=12) as ex:
        results = list(ex.map(probe, targets))
    down = {t["name"]: (t, e) for t, e in zip(targets, results) if e}

    now = int(time.time())
    state = w.load_state(state_name)
    new_state, trigger = {}, []
    for name, (t, err) in down.items():
        prev = state.get(name)
        if prev is None:
            new_state[name] = {"since": now, "last_wake": 0, "error": err}
            trigger.append((name, t, err, "down"))
            continue
        prev["error"] = err
        new_state[name] = prev
        if not prev.get("last_wake"):
            trigger.append((name, t, err, "down"))  # earlier POST failed, retry
        elif now - prev["last_wake"] >= REALERT_MIN * 60:
            trigger.append((name, t, err, "still down"))
    recovered = [n for n in state if n not in down]

    summary = f"checked={len(targets)} down={len(down)} recovered={len(recovered)} trigger={len(trigger)}"
    if dry:
        print(summary)
        for name, (t, err) in down.items():
            print(f"DOWN {name} {t['ip']}:{t['port'] or '-'} {err}")
        return 0

    status = None
    if trigger:
        payload = {
            "kind": "health",
            "failures": [{"check": "ping" if not t["port"] else f"tcp/{t['port']}",
                          "target": f"{name} {t['ip']}" + (f":{t['port']}" if t["port"] else ""),
                          "error": f"{err} [{why}, since "
                                   f"{time.strftime('%H:%M', time.localtime(new_state[name]['since']))}]"}
                         for name, t, err, why in trigger],
            "ts": now,
        }
        if test:
            payload["test"] = True
        status = w.post(payload)
        if 200 <= status < 300:
            for name, *_ in trigger:
                new_state[name]["last_wake"] = now
    w.save_state(state_name, new_state)
    w.log("watch.log", summary + (f" posts=1 http={status}" if trigger else " posts=0")
          + (" down=[" + ",".join(down) + "]" if down else "")
          + (" recovered=[" + ",".join(recovered) + "]" if recovered else ""))
    if test:
        print(f"test POST http={status if trigger else 'none (already woken, deduped)'}")
        return 0 if status and 200 <= status < 300 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
