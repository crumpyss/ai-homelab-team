# Builder agent (e.g. Google Antigravity)

The builder makes and tests apps and UIs (web dashboards, scripts, prototypes) and **hands them off**; it never
changes live infrastructure and never SSHes to the jump box or LAN hosts. Give it a VM of its own.

## Its loop

Schedule it (Antigravity can run a recurring task; any agent with a scheduler works) every 15 minutes:

1. `cd ~/homelab && git pull -q --ff-only`
2. `python3 scripts/inbox.py queue build`; take the oldest, read it with `inbox.py show N`.
3. Build and test it on its own VM (a browser test for UIs). Code goes in the repo, e.g. `apps/<name>/`.
4. Write `handoff/YYYY-MM-DD-<name>.md` from `handoff/TEMPLATE.md`: goal, the exact deploy steps, and whether
   anything needs the owner's explicit OK (public, paid, deletes).
5. Commit and push, comment a short summary, then `inbox.py relabel N --add ops --remove build`.

The operator then plans the deploy from the handoff, and the owner approves it like any other `ops` issue.

## Keeping a desktop agent running on a VM

Desktop agents (Antigravity is an Electron app) only run inside a logged-in desktop session. On a Linux VM with
xrdp, a root cron job can start a session at boot if none exists, and an autostart entry in that session can
relaunch the app if it closes. Keep the VM's login password in a root-only file (mode 600) if your xrdp version
needs it, and never in the repo.
