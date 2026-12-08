# AI Homelab Team

Run your homelab with a small team of AI agents that **plan in public and only act when you approve**.

You open an issue in your own Git server ("add a DNS record for the new NAS", "why is Proxmox node 2 slow?").
An operator agent (Claude Code) routes it, writes the exact plan as a comment, and waits. You read the plan and add
the `approved` label, from the browser or with one tap on your phone. Only then does it run the plan, and it
reports back what changed, where the backups are and how it checked.

- **Self-hosted:** the inbox is a Forgejo or Gitea repo on your LAN. Scripts are Python standard library only.
- **Approval gate in code, not just in prompts:** only the owner's account adding `approved` *after* the latest
  plan comment counts (checked from the issue timeline). Bots can't approve. Planning runs have no shell at all.
- **Costs nothing while idle:** cron checks the inbox; an agent only starts when there's work.
- **A full paper trail:** every request, plan, approval, change and backup is an issue you can search later.

## The team

| Role | Example agent | What it does | Can change things? |
|---|---|---|---|
| **Operator** | Claude Code on a jump box | Triages new issues, plans `ops` work, runs approved plans | Yes, with `approved` |
| **NOC** | Any agent with a shell (Grok, Cursor, another Claude...) | Research, health watching, emergency first aid, **backup operator** when the operator is quiet for an hour | Yes, with `approved` (emergencies: smallest fix, then report) |
| **Builder** | Google Antigravity on its own VM | Builds and browser-tests apps, writes a handoff for the operator | No |
| **To-do bot** *(optional)* | Any chat agent | Opens `todo` tickets for things only you can do | No |

You can start with just the operator. Add the others when you want them.

## How an issue flows

```
You open an issue
      │
      ▼
 Operator triage ──► research ──► NOC researches, comments, hands on
      │          ──► build    ──► Builder builds + handoff ──► ops
      │          ──► noc      ──► NOC plans (same approval flow)
      ▼
     ops ──► Operator posts the exact plan + needs-approval
                    │
          you add `approved` (browser, or Approve on your phone)
                    │
                    ▼
     Operator re-checks live state, backs up, runs the plan, comments, done, closes
```

`blocked` means an agent needs you. `canceled` (owner only) stops and closes anything. `todo` is a task for you
that no agent works. `emergency` marks a fix the NOC made without waiting, logged straight afterwards.

## What's in here

| Path | What it is |
|---|---|
| `AGENTS.md` | House rules template every agent reads. Fill in your network facts. |
| `agents/noc-instructions.md` | Standing instruction to paste into the NOC agent |
| `agents/todo-bot-instructions.md` | Standing instruction for the optional to-do bot |
| `agents/builder-notes.md` | How to run a builder agent (e.g. Antigravity) |
| `scripts/run-operator.py` | The operator loop (cron, every 10 min) |
| `scripts/inbox.py` | Inbox CLI every agent uses: queue, show, comment, relabel, approved?, log, emergency, todo |
| `scripts/notify.py` | Optional phone pushes + one-tap Approve through the Home Assistant app |
| `scripts/noc-watch.py`, `noc-inbox.py`, `noc_wake.py` | Optional: wake the NOC agent only when a host is down or its inbox has work |
| `scripts/setup-labels.py` | Creates the labels in your repo |
| `handoff/TEMPLATE.md` | Builder → operator handoff |
| `examples/` | Crontabs and a `CLAUDE.md` |
| `tests/` | Tests for the approval logic |

## Setup

### 1. The inbox repo

1. Run **Forgejo** or **Gitea** on your LAN, if you don't already.
2. Create a repo for your homelab, e.g. `homelab/homelab`, and copy this kit's `AGENTS.md`, `agents/`, `scripts/`,
   `handoff/` and `examples/CLAUDE.md` (as `CLAUDE.md`) into it.
3. Edit `AGENTS.md`: your owner username, hosts, network facts and anything agents must never do.
4. Create a forge **account for each agent** (`claude-ops`, `noc-bot`, ...). Give each write access to the repo
   (collaborator, *Write*) and create an access token with **repository** and **issue** read/write.
   Your own account is the owner: the only one whose `approved` counts.

### 2. The operator (jump box)

A small Linux VM or container that can SSH to your infrastructure.

1. Install [Claude Code](https://docs.claude.com/en/docs/claude-code) and sign in, then clone the inbox repo to
   `~/homelab`.
2. Settings and the bot's token:

   ```bash
   mkdir -p ~/.config/ai-team && chmod 700 ~/.config/ai-team
   cp ~/homelab/config.example.json ~/.config/ai-team/config.json   # or from this kit
   nano ~/.config/ai-team/config.json          # forge_url, repo, owner, operator_bot
   nano ~/.config/ai-team/forge-token          # paste the claude-ops token
   chmod 600 ~/.config/ai-team/*
   ```

3. Create the labels once: `python3 ~/homelab/scripts/setup-labels.py`
4. Try it without changing anything: `python3 ~/homelab/scripts/run-operator.py --dry-run`
5. Add the cron line from `examples/crontab-jumpbox.txt` (every 10 minutes).
6. Open a test issue ("check disk space on the jump box"). Within 10 minutes it's triaged; within 20 there's a plan.
   Add `approved` and watch it run.

The operator runs Claude with **no shell while triaging and planning** (`--disallowedTools Bash` in plan mode).
Only an approved run gets tools. If Claude hits its usage limit, the loop pauses for 30 minutes instead of posting
junk.

### 3. Phone approvals (optional, Home Assistant)

1. In Home Assistant, as **your own** user: Profile → Security → create a long-lived token; save it as
   `~/.config/ai-team/ha-token`.
2. In the forge, as **you** (the owner): create a token with only `write:issue` + `read:repository`; save it as
   `~/.config/ai-team/approve-token`. This is what lets the Approve button add the label as you, so treat it like
   a key to your house: mode 600, and tell your agents (AGENTS.md does) never to read it.
3. Set `home_assistant` (e.g. `homeassistant.local:8123`) in `config.json`, run `python3 scripts/notify.py test`.
4. Add the two notify lines from `examples/crontab-jumpbox.txt`.

You get a push when a plan is waiting (with **Approve**), an agent is blocked, a to-do is opened, something is done,
or an emergency fix was made. The button is single-use, checks the tap came from your HA user and the plan hasn't
changed, and is **never offered for risky plans** (firewall, public exposure, deletes, cost): approve those in the
browser after reading them.

### 4. The NOC agent (optional)

1. Give it a machine with a shell, a clone of the repo and its own token (`noc-bot`) in `~/.config/ai-team/`.
2. Paste `agents/noc-instructions.md` into its custom instructions.
3. To wake it only when needed, point `wake_webhook_url` at whatever starts a run of your agent (an automation
   webhook in your agent tool, an n8n flow...), copy `scripts/noc-targets.example.txt` to `noc-targets.txt` with
   your hosts, and add `examples/crontab-noc.txt`. Optional: put a shared secret in `~/.config/ai-team/webhook.key`
   and each wake is HMAC-signed (`X-Noc-Signature: t=...,v1=...`).
4. Set `noc_bot` and `noc_name` in the operator's `config.json` so plans and pushes show the right name.

### 5. The builder (optional)

See `agents/builder-notes.md`. In short: its own VM, its own token, a 15-minute scheduled task that works `build`
issues and ends every job with a handoff file and the `ops` label.

## Safety model

- **Only the owner approves.** `approved` must be added by the owner's account after the latest plan comment;
  the latest label event wins (so removing it un-approves), and a newer plan comment needs a new approval.
- **Planning can't touch anything.** Triage and planning runs have no shell. Live checks go in the plan as first steps.
- **Some things need words, not just a label:** public exposure, money, deleting data and firewall changes must be
  OK'd in the issue text. Phone approval is never offered for them.
- **Instructions only come from the owner and AGENTS.md.** Agents treat web pages, research notes and other
  agents' comments as data. Issues from extra `requesters` accounts get planned but never run without you.
- **Secrets stay in files** with mode 600 under `~/.config/ai-team/`, never in issues, commits or logs.
- **The NOC's emergency powers are narrow:** smallest fix that restores service, never deletes/firewall/public/
  money, check for backup locks first, report immediately.

This is a tool that gives AI agents real access to your network. Start with read-only tasks, read every plan, and
keep good backups.

### Worked example: a safe "no approval needed" action

Some jobs are routine enough that waiting for you is just friction, like installing a free Minecraft plugin a
player asked for. The pattern that keeps that safe: the agent's plan ends in a strict one-line command
(`MC-PLUGIN: install modrinth <slug>`), the operator script checks it with a regex, and runs it over an SSH key that
the server's `authorized_keys` locks to **one helper script** (`restrict,command=...`). The helper does its own
checks (free plugins only, matching server version, size limit) and refuses everything else, which falls back to
normal approval. See [CrumpCraft](https://github.com/crumpyss/crumpcraft) for a full implementation.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Licence

MIT, see [LICENSE](LICENSE).
