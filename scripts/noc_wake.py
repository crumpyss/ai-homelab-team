"""Shared helpers for the NOC watcher: state files, logging, and the wake webhook POST.

The wake webhook is whatever starts your NOC agent (an automation in your agent tool, an n8n flow, ...),
set as `wake_webhook_url` in config.json. If ~/.config/ai-team/webhook.key exists, every POST carries
`X-Noc-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "<t>." + body>` so the receiver can verify it.
The key is never printed, logged or put on a command line.
"""
import fcntl
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import team_config  # noqa: E402

CFG = team_config.load()
STATE_DIR = os.path.expanduser(os.environ.get("AI_TEAM_STATE_DIR", "~/.local/state/ai-team"))
LOG_MAX = 1_000_000


def ensure_dir():
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)


def log(name, msg):
    ensure_dir()
    path = os.path.join(STATE_DIR, name)
    if os.path.exists(path) and os.path.getsize(path) > LOG_MAX:
        os.replace(path, path + ".1")
    with open(path, "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S %Z") + " " + msg + "\n")


def lock(name):
    """Single-instance lock. Returns the open file (keep it referenced) or None if busy."""
    ensure_dir()
    f = open(os.path.join(STATE_DIR, name), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return f


def load_state(name):
    try:
        with open(os.path.join(STATE_DIR, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(name, data):
    ensure_dir()
    path = os.path.join(STATE_DIR, name)
    with open(path + ".tmp", "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(path + ".tmp", path)


def sign(t, body):
    key = team_config.secret("webhook.key", required=False)
    if not key:
        return ""
    return hmac.new(key.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()


def post(payload):
    """POST a JSON payload to the wake webhook. Returns the HTTP status (0 on transport failure)."""
    url = CFG["wake_webhook_url"]
    if not url:
        sys.exit("set wake_webhook_url in config.json")
    payload.setdefault("host", CFG["wake_host"])
    body = json.dumps(payload, separators=(",", ":")).encode()
    headers = {"Content-Type": "application/json"}
    t = int(time.time())
    sig = sign(t, body)
    if sig:
        headers["X-Noc-Signature"] = f"t={t},v1={sig}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError):
        return 0
