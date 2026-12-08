"""Shared settings for the AI homelab team scripts (stdlib only, Python 3.8+).

Settings live in ~/.config/ai-team/config.json (or the folder in $AI_TEAM_CONFIG_DIR).
Secrets live next to it, one per file, mode 600:
  forge-token     this machine's bot token (Forgejo/Gitea), or the file named by $AI_TEAM_TOKEN_FILE
  approve-token   the OWNER's token, used only by notify.py's Approve button (optional)
  ha-token        Home Assistant long-lived token (optional, notify.py)
  webhook.key     HMAC key for wake webhooks (optional, noc-watch.py / noc-inbox.py)
No script ever prints a secret.
"""
import json
import os
import sys

CFG_DIR = os.path.expanduser(os.environ.get("AI_TEAM_CONFIG_DIR", "~/.config/ai-team"))

DEFAULTS = {
    "forge_url": "",                 # e.g. https://git.example.lan  (Forgejo or Gitea)
    "repo": "homelab/homelab",       # owner/name of the inbox repo
    "owner": "",                     # the human owner's forge username: only they can approve
    "operator_bot": "claude-ops",    # forge account of the main operator (Claude Code)
    "noc_bot": "noc-bot",            # forge account of the backup operator / NOC agent
    "noc_name": "NOC",               # what you call the NOC agent in messages
    "requesters": [],                # extra accounts whose new issues get triaged (never approved)
    "workdir": "~/homelab",          # local clone of the inbox repo (has AGENTS.md)
    "claude_bin": "~/.local/bin/claude",
    "home_assistant": "",            # e.g. homeassistant.local:8123 (notify.py)
    "notify_target": "",             # e.g. mobile_app_my_phone (auto-detected if there is only one)
    "wake_webhook_url": "",          # where noc-watch / noc-inbox POST when the NOC agent should wake
    "wake_host": "noc",              # name sent in wake payloads
}


def load():
    path = os.path.join(CFG_DIR, "config.json")
    try:
        with open(path) as f:
            user = json.load(f)
    except FileNotFoundError:
        sys.exit(f"missing {path}: copy config.example.json there and fill it in")
    except ValueError as e:
        sys.exit(f"{path} is not valid JSON: {e}")
    cfg = dict(DEFAULTS)
    cfg.update(user)
    for k in ("workdir", "claude_bin"):
        cfg[k] = os.path.expanduser(cfg[k])
    cfg["forge_url"] = cfg["forge_url"].rstrip("/")
    cfg["api"] = cfg["forge_url"] + "/api/v1"
    return cfg


def secret(name, required=True):
    """Contents of a secret file in the config folder ('' if optional and missing)."""
    if name == "forge-token" and os.environ.get("AI_TEAM_TOKEN_FILE"):
        path = os.path.expanduser(os.environ["AI_TEAM_TOKEN_FILE"])
    else:
        path = os.path.join(CFG_DIR, name)
    try:
        with open(path) as f:
            return f.read().strip()
    except FileNotFoundError:
        if required:
            sys.exit(f"missing secret file {path} (mode 600)")
        return ""
