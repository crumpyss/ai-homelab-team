#!/usr/bin/env python3
"""Small CLI for the AI team's Forgejo/Gitea inbox (stdlib only, Python 3.8+).

Acts as whichever bot owns the token in ~/.config/ai-team/forge-token (or the file in $AI_TEAM_TOKEN_FILE,
so two bots can share one computer account).

  inbox.py queue research noc        open issues with any of these labels that are ready to work
  inbox.py stale-ops [MINUTES]       unplanned `ops` issues the operator hasn't commented on for MINUTES (default 60)
  inbox.py show N                    issue text, labels and all comments
  inbox.py comment N "text"          add a comment (use - to read the text from stdin)
  inbox.py relabel N --add a,b --remove c
  inbox.py approved N                exit 0 only if the owner added `approved` after my latest plan
  inbox.py close N
  inbox.py log "title" "text"        record a finished live change: new issue labeled done, closed (- = stdin)
  inbox.py emergency "what" -        record an emergency fix done without approval (notify.py pushes 🚨)
  inbox.py todo "title" "details"    open a to-do for the owner (label `todo`, assigned to them; - = stdin)
  inbox.py todos                     list the owner's open to-dos
  inbox.py todo-replies              open to-dos where the owner replied after the ticket's opener last did
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import team_config  # noqa: E402

CFG = team_config.load()
API, REPO, OWNER = CFG["api"], CFG["repo"], CFG["owner"]
SKIP = {"blocked", "done", "needs-approval", "canceled"}


def token():
    return team_config.secret("forge-token")


def api(method, path, data=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Authorization": "token " + token(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            b = r.read()
            return json.loads(b) if b else None
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} -> {e.code} {e.read().decode()[:200]}")


def me():
    """This token's username (tokens without read:user can't ask, so fall back)."""
    req = urllib.request.Request(API + "/user", headers={"Authorization": "token " + token()})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())["login"]
    except urllib.error.HTTPError:
        return "a bot"


def labels(issue):
    return {l["name"] for l in issue["labels"]}


def label_ids():
    return {l["name"]: l["id"] for l in api("GET", f"/repos/{REPO}/labels?limit=50")}


def open_issues():
    out = api("GET", f"/repos/{REPO}/issues?state=open&type=issues&limit=50&sort=oldest") or []
    return sorted(out, key=lambda i: i["number"])


def comments(n):
    return api("GET", f"/repos/{REPO}/issues/{n}/comments?limit=100") or []


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def read_text(text):
    return sys.stdin.read() if text == "-" else text


def cmd_queue(wanted):
    wanted = set(wanted)
    for i in open_issues():
        ls = labels(i)
        if ls & wanted and not ls & SKIP:
            print(f"#{i['number']} [{', '.join(sorted(ls))}] {i['title']}")
        elif ls & wanted and "needs-approval" in ls and "approved" in ls:
            print(f"#{i['number']} [{', '.join(sorted(ls))}] {i['title']}  <- approved, check with `approved {i['number']}`")


def cmd_stale(minutes=60):
    now = datetime.now(timezone.utc)
    for i in open_issues():
        ls = labels(i)
        if "ops" not in ls or ls & SKIP or ls & {"approved", "needs-approval"}:
            continue  # planned issues are waiting on the owner, not stale
        last = [ts(c["created_at"]) for c in comments(i["number"]) if c["user"]["login"] == CFG["operator_bot"]]
        since = max(last) if last else ts(i["created_at"])
        age = (now - since).total_seconds() / 60
        if age >= minutes:
            print(f"#{i['number']} quiet for {int(age)} min: {i['title']}")


def cmd_show(n):
    i = api("GET", f"/repos/{REPO}/issues/{n}")
    print(f"#{n} {i['title']}  (state: {i['state']}, by {i['user']['login']}, labels: {', '.join(sorted(labels(i)))})\n")
    print(i["body"] or "")
    for c in comments(n):
        print(f"\n--- {c['user']['login']} at {c['created_at']}\n{c['body']}")


def cmd_comment(n, text):
    api("POST", f"/repos/{REPO}/issues/{n}/comments", {"body": read_text(text)})
    print("commented")


def cmd_relabel(n, add, remove):
    if "approved" in add:
        sys.exit("refused: only the owner adds `approved`")
    ids = label_ids()
    if add:
        api("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": [ids[a] for a in add]})
    for r in remove:
        req = urllib.request.Request(f"{API}/repos/{REPO}/issues/{n}/labels/{ids[r]}", method="DELETE",
                                     headers={"Authorization": "token " + token()})
        try:
            urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError:
            pass
    print("labels now:", ", ".join(sorted(labels(api("GET", f"/repos/{REPO}/issues/{n}")))))


def cmd_approved(n):
    bot = me()
    plans = [c for c in comments(n) if c["user"]["login"] == bot and "Plan (" in (c["body"] or "")]
    if not plans:
        sys.exit(f"no plan comment from {bot} yet")
    plan_time = plans[-1]["created_at"]
    for e in reversed(api("GET", f"/repos/{REPO}/issues/{n}/timeline?limit=200") or []):
        if e.get("type") == "label" and (e.get("label") or {}).get("name") == "approved":
            if str(e.get("body", "1")) == "1" and e["user"]["login"] == OWNER and e["created_at"] > plan_time:
                print("APPROVED by owner after your latest plan")
                return
            break
    sys.exit("NOT approved (approved must be added by the owner after your latest plan)")


def cmd_close(n):
    api("PATCH", f"/repos/{REPO}/issues/{n}", {"state": "closed"})
    print("closed")


def new_closed_issue(title, body, label_names):
    ids = label_ids()
    i = api("POST", f"/repos/{REPO}/issues", {"title": title, "body": body, "labels": [ids[l] for l in label_names]})
    api("PATCH", f"/repos/{REPO}/issues/{i['number']}", {"state": "closed"})
    return i["number"]


def cmd_log(title, text):
    print(f"logged as #{new_closed_issue(title, read_text(text), ['done'])} (closed)")


def cmd_emergency(title, text):
    n = new_closed_issue(f"Emergency ({me()}): {title}", read_text(text), ["emergency", "done"])
    print(f"emergency logged as #{n} (closed); the owner gets a push on the next notify.py poll")


def cmd_todo(title, text):
    title = title.strip()
    if not title:
        sys.exit("todo needs a title")
    body = read_text(text).strip() + f"\n\n_To-do for {OWNER}, opened by {me()}._"
    i = api("POST", f"/repos/{REPO}/issues", {"title": title[:200], "body": body,
                                              "labels": [label_ids()["todo"]], "assignees": [OWNER]})
    print(f"to-do #{i['number']} opened for {OWNER}")


def todo_issues():
    return api("GET", f"/repos/{REPO}/issues?state=open&type=issues&labels=todo&limit=50") or []


def cmd_todos():
    for i in todo_issues():
        print(f"#{i['number']}  {i['title']}  ({i['user']['login']}, {i['created_at'][:10]})")


def cmd_todo_replies():
    """The owner's comments on open to-dos that the ticket's opener hasn't answered yet."""
    found = 0
    for i in todo_issues():
        opener = i["user"]["login"]
        cs = comments(i["number"])
        mine = [c for c in cs if c["user"]["login"] == opener]
        since = mine[-1]["created_at"] if mine else i["created_at"]
        new = [c for c in cs if c["user"]["login"] == OWNER and c["created_at"] > since]
        if not new:
            continue
        found += 1
        print(f"=== #{i['number']}: {i['title']}  (opened by {opener})")
        for c in new:
            print(f"--- {OWNER} at {c['created_at'][:16].replace('T', ' ')} UTC")
            print((c["body"] or "").strip())
        print()
    if not found:
        print("No new replies from the owner.")


def main(a):
    if not a:
        sys.exit(__doc__)
    c, rest = a[0], a[1:]
    try:
        if c == "queue":
            cmd_queue(rest)
        elif c == "stale-ops":
            cmd_stale(int(rest[0]) if rest else 60)
        elif c == "show":
            cmd_show(int(rest[0]))
        elif c == "comment":
            cmd_comment(int(rest[0]), rest[1])
        elif c == "relabel":
            n = int(rest[0])
            add = [x for x in rest[rest.index("--add") + 1].split(",") if x] if "--add" in rest else []
            remove = [x for x in rest[rest.index("--remove") + 1].split(",") if x] if "--remove" in rest else []
            cmd_relabel(n, add, remove)
        elif c == "approved":
            cmd_approved(int(rest[0]))
        elif c == "close":
            cmd_close(int(rest[0]))
        elif c == "log":
            cmd_log(rest[0], rest[1])
        elif c == "emergency":
            cmd_emergency(rest[0], rest[1])
        elif c == "todo":
            cmd_todo(rest[0], rest[1] if len(rest) > 1 else "")
        elif c == "todos":
            cmd_todos()
        elif c == "todo-replies":
            cmd_todo_replies()
        else:
            sys.exit(__doc__)
    except (IndexError, ValueError):
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
