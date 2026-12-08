"""Tests for the safety-critical logic: only the owner can approve or cancel, and only after the plan.

Run: python3 -m unittest discover -s tests
No network: the forge API is replaced with canned data.
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")


def load_operator(tmp):
    cfg_dir = os.path.join(tmp, "cfg")
    os.makedirs(cfg_dir)
    with open(os.path.join(cfg_dir, "config.json"), "w") as f:
        json.dump({"forge_url": "https://git.example.lan", "owner": "alice", "operator_bot": "claude-ops",
                   "workdir": tmp}, f)
    with open(os.path.join(cfg_dir, "forge-token"), "w") as f:
        f.write("fake")
    os.environ["AI_TEAM_CONFIG_DIR"] = cfg_dir
    sys.path.insert(0, SCRIPTS)
    for mod in ("team_config", "run_operator"):
        sys.modules.pop(mod, None)
    spec = importlib.util.spec_from_file_location("run_operator", os.path.join(SCRIPTS, "run-operator.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def label_event(name, user, at, added=True):
    return {"type": "label", "label": {"name": name}, "user": {"login": user}, "created_at": at,
            "body": "1" if added else "0"}


PLAN = {"user": {"login": "claude-ops"}, "created_at": "2026-01-01T10:00:00Z",
        "body": "<!-- claude-ops:plan -->\n**Plan (claude-ops).** do the thing"}


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.op = load_operator(self.tmp.name)
        self.events = []
        self.comments = [PLAN]

        def fake_api(method, path, data=None):
            if path.endswith("/timeline?limit=200"):
                return self.events
            if "/comments" in path:
                return self.comments
            raise AssertionError(path)

        self.op.api = fake_api

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("AI_TEAM_CONFIG_DIR", None)

    def issue(self):
        return {"number": 1}

    def test_owner_after_plan_is_approved(self):
        self.events = [label_event("approved", "alice", "2026-01-01T10:05:00Z")]
        self.assertTrue(self.op.approved_by_owner(self.issue()))

    def test_bot_cannot_approve(self):
        self.events = [label_event("approved", "noc-bot", "2026-01-01T10:05:00Z")]
        self.assertFalse(self.op.approved_by_owner(self.issue()))

    def test_approval_before_plan_does_not_count(self):
        self.events = [label_event("approved", "alice", "2026-01-01T09:00:00Z")]
        self.assertFalse(self.op.approved_by_owner(self.issue()))

    def test_removed_approval_does_not_count(self):
        self.events = [label_event("approved", "alice", "2026-01-01T10:05:00Z"),
                       label_event("approved", "alice", "2026-01-01T10:06:00Z", added=False)]
        self.assertFalse(self.op.approved_by_owner(self.issue()))

    def test_no_plan_no_approval(self):
        self.comments = [{"user": {"login": "alice"}, "created_at": "2026-01-01T10:00:00Z", "body": "please"}]
        self.events = [label_event("approved", "alice", "2026-01-01T10:05:00Z")]
        self.assertFalse(self.op.approved_by_owner(self.issue()))

    def test_only_owner_cancels(self):
        self.events = [label_event("canceled", "noc-bot", "2026-01-01T10:05:00Z")]
        self.assertFalse(self.op.canceled_by_owner(self.issue()))
        self.events = [label_event("canceled", "alice", "2026-01-01T10:05:00Z")]
        self.assertTrue(self.op.canceled_by_owner(self.issue()))


class PickTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.op = load_operator(self.tmp.name)
        self.op.approved_by_owner = lambda issue: issue["number"] == 4

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("AI_TEAM_CONFIG_DIR", None)

    def mk(self, n, labels, user="alice"):
        return {"number": n, "labels": [{"name": l} for l in labels], "user": {"login": user}}

    def test_order_and_skips(self):
        issues = [self.mk(1, ["todo"]), self.mk(2, [], user="stranger"), self.mk(3, ["ops", "needs-approval"]),
                  self.mk(5, ["ops"]), self.mk(4, ["ops", "needs-approval", "approved"])]
        action, issue = self.op.pick(issues)
        self.assertEqual((action, issue["number"]), ("execute", 4))

    def test_owner_issue_gets_triaged(self):
        action, issue = self.op.pick([self.mk(7, [])])
        self.assertEqual((action, issue["number"]), ("triage", 7))

    def test_strangers_are_ignored(self):
        self.assertEqual(self.op.pick([self.mk(7, [], user="stranger")]), (None, None))

    def test_usage_limit_detection(self):
        self.assertTrue(self.op.is_usage_limited("You've hit your usage limit", 0))
        self.assertTrue(self.op.is_usage_limited("", 1))
        self.assertFalse(self.op.is_usage_limited("A long real plan... " * 50, 0))


if __name__ == "__main__":
    unittest.main()
