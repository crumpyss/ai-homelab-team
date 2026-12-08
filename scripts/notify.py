#!/usr/bin/env python3
"""Phone notifications for the AI team inbox, via the Home Assistant companion app (stdlib only). Optional.

  notify.py poll     (cron, every 2 min) push when:
                       - a plan is waiting for approval  -> buttons: Approve / Open
                         (risky plans get Open only: firewall, public, deletes, money)
                       - an issue becomes `blocked`, a `todo` is opened, an issue is closed `done`,
                         or an `emergency` fix is logged
  notify.py listen   (cron keeps one copy running) waits for the Approve button on the phone,
                     re-checks the issue, adds `approved` AS THE OWNER, and starts the operator run.
  notify.py test     send one test notification

Secrets in ~/.config/ai-team (mode 600):
  ha-token        Home Assistant long-lived token created by the OWNER's HA user
  approve-token   the OWNER's forge token, scopes write:issue + read:repository only. Agents must never read it.
  forge-token     the operator bot's token (read-only use here)
"""
import base64
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import team_config  # noqa: E402

CFG = team_config.load()
API, REPO, OWNER = CFG["api"], CFG["repo"], CFG["owner"]
WEB = CFG["forge_url"]
HA = CFG["home_assistant"]
STATE = os.path.join(team_config.CFG_DIR, "notify-state.json")
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run-operator.py")
OP, NOC = CFG["operator_bot"], CFG["noc_bot"]
PLAN_MARKERS = ((OP, f"<!-- {OP}:plan -->"), (NOC, "Plan ("))
RISKY = re.compile(r"firewall|opnsense|pfsense|pfctl|iptables|nftables|\bpublic\b|cloudflare|tunnel|"
                   r"port.?forward|\bdelete|destroy|\brm\s+-|purge|drop\s+(table|database)|wipe|mkfs|"
                   r"\bformat\b|zap|paid|subscription|api key|\bcost", re.I)


def log(*a):
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def http(method, url, token, data=None, bearer=False):
    req = urllib.request.Request(url, method=method,
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Authorization": ("Bearer " if bearer else "token ") + token,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        b = r.read()
        return json.loads(b) if b else None


def gj(path):
    return http("GET", API + path, team_config.secret("forge-token"))


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"seen": [], "nonces": {}}


def save_state(st):
    st["seen"] = st["seen"][-500:]
    tmp = STATE + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE)


# ---------- Home Assistant ----------

def ha_target():
    if CFG["notify_target"]:
        return CFG["notify_target"]
    svcs = http("GET", f"http://{HA}/api/services", team_config.secret("ha-token"), bearer=True)
    mobile = [n for d in svcs if d["domain"] == "notify" for n in d["services"] if n.startswith("mobile_app_")]
    if len(mobile) != 1:
        sys.exit(f"set notify_target in config.json (found: {', '.join(mobile) or 'none'})")
    return mobile[0]


def push(title, message, url=None, actions=None, tag=None):
    data = {}
    if url:
        data.update(url=url, clickAction=url)
    if actions:
        data["actions"] = actions
    if tag:
        data["tag"] = tag
    http("POST", f"http://{HA}/api/services/notify/{ha_target()}", team_config.secret("ha-token"),
         {"title": title, "message": message[:300], "data": data}, bearer=True)
    log("pushed:", title, "|", message[:80].replace("\n", " "))


def issue_url(n):
    return f"{WEB}/{REPO}/issues/{n}"


# ---------- forge ----------

def latest_plan(n):
    """(comment, author) of the newest plan comment by an operator bot, or (None, None)."""
    for c in reversed(gj(f"/repos/{REPO}/issues/{n}/comments?limit=100") or []):
        for bot, mark in PLAN_MARKERS:
            if c["user"]["login"] == bot and mark in (c["body"] or ""):
                return c, bot
    return None, None


def summary(text):
    text = re.sub(r"<!--.*?-->", "", text or "")
    lines = [re.sub(r"[*`#>_]", "", l).strip() for l in text.splitlines()]
    lines = [l for l in lines if l and not l.lower().startswith(("plan (", "add the"))]
    return " / ".join(lines)[:220]


def labels(i):
    return {l["name"] for l in i["labels"]}


# ---------- poll ----------

def cmd_poll():
    st = load_state()
    seen = set(st["seen"])
    first_run = not st["seen"]

    for i in gj(f"/repos/{REPO}/issues?state=open&type=issues&limit=50") or []:
        n, ls = i["number"], labels(i)
        if "needs-approval" in ls and "approved" not in ls:
            plan, bot = latest_plan(n)
            if plan and f"plan:{plan['id']}" not in seen:
                seen.add(f"plan:{plan['id']}")
                who = CFG["noc_name"] if bot == NOC else "Operator"
                body = plan["body"] or ""
                if RISKY.search(body):
                    push(f"⚠️ Review #{n}: {i['title']}",
                         f"{who}'s plan touches something risky (firewall/public/delete/cost). "
                         "Open it and add `approved` yourself if it looks right.",
                         url=issue_url(n), tag=f"ai-team-{n}")
                else:
                    nonce = secrets.token_hex(8)
                    st["nonces"][nonce] = {"issue": n, "plan": plan["id"], "t": time.time()}
                    push(f"📋 Approve #{n}? {i['title']}", f"{who}: {summary(body)}", url=issue_url(n),
                         tag=f"ai-team-{n}",
                         actions=[{"action": f"AITEAM_APPROVE_{n}_{nonce}", "title": "Approve",
                                   "authenticationRequired": True},
                                  {"action": "URI", "title": "Open", "uri": issue_url(n)}])
        if "todo" in ls and f"todo:{n}" not in seen:
            seen.add(f"todo:{n}")
            push(f"📝 To-do #{n}: {i['title']}", f"From {i['user']['login']}: {summary(i['body'])}",
                 url=issue_url(n), tag=f"ai-team-{n}")
        if "blocked" in ls:
            cs = gj(f"/repos/{REPO}/issues/{n}/comments?limit=100") or []
            key = f"blocked:{n}:{cs[-1]['id'] if cs else 0}"
            if key not in seen:
                seen.add(key)
                why = summary(cs[-1]["body"]) if cs else ""
                push(f"⛔ Blocked #{n}: {i['title']}", why or "An agent needs you.", url=issue_url(n),
                     tag=f"ai-team-{n}")

    for i in gj(f"/repos/{REPO}/issues?state=closed&type=issues&labels=done&limit=20&sort=recentupdate") or []:
        key = f"done:{i['number']}"
        if key in seen:
            continue
        seen.add(key)
        if first_run:  # don't replay history the first time
            continue
        if "emergency" in labels(i):
            push(f"🚨 {i['title']}", summary(i["body"]) or "Emergency fix done without approval.",
                 url=issue_url(i["number"]), tag=f"ai-team-{i['number']}")
        else:
            push(f"✅ Done #{i['number']}: {i['title']}", "Finished. Tap for what changed and the backups.",
                 url=issue_url(i["number"]), tag=f"ai-team-{i['number']}")

    week = time.time() - 7 * 86400
    st["nonces"] = {k: v for k, v in st["nonces"].items() if v["t"] > week}
    st["seen"] = list(seen) or ["init"]
    save_state(st)


# ---------- approve (from the phone button) ----------

def approve(n, nonce):
    st = load_state()
    rec = st["nonces"].pop(nonce, None)  # single use
    save_state(st)
    if not rec or rec["issue"] != n:
        return log(f"#{n}: unknown or used approve button, ignored")
    i = gj(f"/repos/{REPO}/issues/{n}")
    ls = labels(i)
    plan, bot = latest_plan(n)
    problem = (i["state"] != "open" and "issue is closed") or \
              ("needs-approval" not in ls and "no longer waiting for approval") or \
              ("approved" in ls and "already approved") or \
              ((not plan or plan["id"] != rec["plan"]) and "the plan changed since the notification") or \
              (RISKY.search(plan["body"] or "") and "plan is risky, approve it in the inbox")
    if problem:
        push(f"Not approved #{n}", f"{problem}.", url=issue_url(n), tag=f"ai-team-{n}")
        return log(f"#{n}: refused ({problem})")
    tok = team_config.secret("approve-token")
    ids = {l["name"]: l["id"] for l in http("GET", f"{API}/repos/{REPO}/labels?limit=50", tok)}
    http("POST", f"{API}/repos/{REPO}/issues/{n}/labels", tok, {"labels": [ids["approved"]]})
    log(f"#{n}: approved by owner from phone")
    if "ops" in ls and bot == OP:
        lock = os.path.join(team_config.CFG_DIR, "operator.lock")
        logf = open(os.path.join(team_config.CFG_DIR, "operator.log"), "a")
        subprocess.Popen(["flock", "-n", lock, sys.executable, RUNNER], stdout=logf, stderr=subprocess.STDOUT,
                         start_new_session=True)
        push(f"👍 Approved #{n}", "The operator is running it now. You'll get a ✅ when it's done.",
             url=issue_url(n), tag=f"ai-team-{n}")
    else:
        push(f"👍 Approved #{n}", f"{CFG['noc_name']} will run it on its next inbox check.",
             url=issue_url(n), tag=f"ai-team-{n}")


# ---------- minimal websocket client for the HA event stream ----------

class WS:
    def __init__(self, hostport, path):
        host, port = hostport.split(":")
        self.s = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            c = self.s.recv(4096)
            if not c:
                raise ConnectionError("handshake closed")
            buf += c
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head[:120])
        self.s.settimeout(120)

    def _read(self, n):
        while len(self.buf) < n:
            c = self.s.recv(65536)
            if not c:
                raise ConnectionError("closed")
            self.buf += c
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def send(self, obj, op=1):
        data = json.dumps(obj).encode() if op == 1 else obj
        n = len(data)
        hdr = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else
                                     bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else
                                     bytes([0x80 | 127]) + struct.pack(">Q", n))
        m = os.urandom(4)
        self.s.sendall(hdr + m + bytes(b ^ m[k % 4] for k, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            m = self._read(4) if b2 & 0x80 else None
            data = self._read(n)
            if m:
                data = bytes(b ^ m[k % 4] for k, b in enumerate(data))
            op = b1 & 0x0F
            if op == 9:
                self.send(data, 10)
                continue
            if op == 8:
                raise ConnectionError("server closed")
            if op == 10:
                continue
            msg += data
            if b1 & 0x80:
                return json.loads(msg)


def listen_once():
    ws = WS(HA, "/api/websocket")
    ws.recv()  # auth_required
    ws.send({"type": "auth", "access_token": team_config.secret("ha-token")})
    if ws.recv().get("type") != "auth_ok":
        sys.exit("Home Assistant rejected the token")
    ws.send({"id": 1, "type": "auth/current_user"})
    me = ws.recv()["result"]["id"]
    ws.send({"id": 2, "type": "subscribe_events", "event_type": "mobile_app_notification_action"})
    ws.recv()
    log("listening for Approve taps")
    pings, nid = 0, 10
    while True:
        try:
            msg = ws.recv()
        except socket.timeout:
            pings += 1
            if pings > 2:
                raise ConnectionError("no pong")
            nid += 1
            ws.send({"id": nid, "type": "ping"})
            continue
        pings = 0
        if msg.get("type") != "event":
            continue
        ev = msg["event"]
        m = re.fullmatch(r"AITEAM_APPROVE_(\d+)_([0-9a-f]{16})", ev["data"].get("action", ""))
        if not m:
            continue
        if ev.get("context", {}).get("user_id") != me:  # only the owner's own HA user may approve
            log("approve tap from another HA user ignored")
            continue
        try:
            approve(int(m.group(1)), m.group(2))
        except Exception as e:  # noqa: BLE001  keep listening
            log("approve error:", e)


def cmd_listen():
    while True:
        try:
            listen_once()
        except (OSError, ConnectionError, ValueError, KeyError) as e:
            log("reconnecting after:", e)
            time.sleep(15)


if __name__ == "__main__":
    if not HA:
        sys.exit("set home_assistant in config.json to use notify.py")
    c = sys.argv[1] if len(sys.argv) > 1 else ""
    if c == "poll":
        cmd_poll()
    elif c == "listen":
        cmd_listen()
    elif c == "test":
        push("🔔 AI team test", "Notifications from the inbox work.", url=f"{WEB}/{REPO}/issues")
    else:
        sys.exit(__doc__)
