# -*- coding: utf-8 -*-
"""Review findings 4-11 (timeouts, phase gates, sender,
reviewer verdict and permissions, orchestrator conflict)."""
import json
import os
import unittest
from unittest import mock

import team as oke
import runtime_herdr
from test_oke import SpawnBase


class TestHerdrTimeout(SpawnBase):
    def test_a_hung_herdr_is_an_outage_not_a_hang(self):
        old_argv, old_timeout = os.environ.get("OKE_HERDR"), runtime_herdr.HERDR_TIMEOUT
        os.environ["OKE_HERDR"] = json.dumps(["python", "-c", "import time; time.sleep(30)"])
        runtime_herdr.HERDR_TIMEOUT = 1
        try:
            with self.assertRaises(oke.HerdrError) as e:
                runtime_herdr.herdr("agent", "list")
            self.assertEqual(e.exception.code, "herdr_unavailable")
            self.assertIn("did not answer", e.exception.message)
        finally:
            runtime_herdr.HERDR_TIMEOUT = old_timeout
            if old_argv is None:
                del os.environ["OKE_HERDR"]
            else:
                os.environ["OKE_HERDR"] = old_argv


class TestPhaseGates(SpawnBase):
    def test_the_merge_phases_are_gone(self):
        self.job("fix-a", "working")
        self.assertEqual(self.cli("job", "phase", "fix-a", "merging"), 1)
        self.assertIn("bad phase", self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")

    def test_done_needs_the_work_started(self):
        self.job("fix-a", "planning")
        self.verified("fix-a")
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 1)

    def test_done_needs_a_passing_review(self):
        # a PM that skipped the review must not tell the user the work is ready
        self.job("fix-a", "reviewing")
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 1)
        self.assertIn("no review report", self.err)
        self.verified("fix-a")
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 0, self.err)

    def test_a_job_passes_through_the_phases_in_order(self):
        self.job("fix-a", "planning")
        self.verified("fix-a")
        self.planned("fix-a")
        for step in ("working", "reviewing", "done"):
            self.assertEqual(self.cli("job", "phase", "fix-a", step), 0, self.err)

    def test_failed_is_always_allowed(self):
        self.job("fix-a", "reviewing")
        self.assertEqual(self.cli("job", "phase", "fix-a", "failed"), 0)


class TestVerdict(SpawnBase):
    def report(self, text):
        return self.write("rv/report.md", text)

    def test_only_the_line_after_the_header_counts(self):
        self.assertEqual(oke.review_verdict(self.report("type: done\nseq: 1\n---\n\nverdict: pass\n")), "pass")
        quoted = "type: done\nseq: 1\n---\nverdict: changes\n## Findings\nverdict: pass was wrong\n"
        self.assertEqual(oke.review_verdict(self.report(quoted)), "changes")
        body_only = "type: done\nseq: 1\n---\n## Summary\nverdict: pass\n"
        self.assertIsNone(oke.review_verdict(self.report(body_only)))
        self.assertIsNone(oke.review_verdict(self.report("verdict: pass\n")))
        self.assertEqual(oke.review_verdict(self.report("seq: 1\n---\nverdict: pass (no findings)\n")), "pass")
        self.assertIsNone(oke.review_verdict(self.report("seq: 1\n---\nverdict: passed\n")))

    def test_the_verdict_line_is_trusted_whatever_the_findings_say(self):
        head = "type: done\nseq: 1\n---\nverdict: %s\n## Findings\n- [important] calc.py:7: divides by zero\n"
        self.assertEqual(oke.review_verdict(self.report(head % "pass")), "pass")
        self.assertEqual(oke.review_verdict(self.report(head % "changes")), "changes")


class TestClaudeDevFixes(unittest.TestCase):
    config = {"models": {}, "wiki_path": "/w", "lean_launch": False}

    def denied(self, role, folder=None):
        from test_oke import rules
        return rules(oke.launch_args(role, self.config, "/h", "/p", folder=folder), "deny")

    def test_no_role_gets_git_deny_rules_from_oke(self):
        # the model judges its git; the user's own deny rules are the safety net
        from test_oke import rules
        for role in ("orchestrator", "pm", "worker", "reviewer"):
            self.assertEqual(self.denied(role), [], role)
            self.assertEqual(rules(oke.launch_args(role, dict(self.config, lean_launch=True), "/h", "/p"), "deny"),
                             [], role)

    def test_the_orchestrator_keeps_whole_tree_calls(self):
        self.assertNotIn("Bash(git stash:*)", self.denied("orchestrator"))
        self.assertNotIn("Bash(git checkout -- .)", self.denied("orchestrator"))

    def test_effort_per_role_is_the_effort_flag(self):
        # the flag takes max too (effortLevel in settings does not), and works without lean
        c = dict(self.config, effort={"pm": "max"})
        r = oke.launch_args("pm", c, "/h", "/p")
        self.assertEqual(r[r.index("--effort") + 1], "max")
        self.assertNotIn("--effort", oke.launch_args("pm", dict(self.config, effort={"orchestrator": "max"}), "/h", "/p"))
        self.assertNotIn("--effort", oke.launch_args("pm", dict(c, effort={"pm": "huge"}), "/h", "/p"))


if __name__ == "__main__":
    unittest.main()


class TestCancel(SpawnBase):
    """A PM never gives a job up."""

    def test_a_pm_never_cancels_a_job(self):
        self.job("fix-a", "working")
        st = oke.load_state()
        st["jobs"]["fix-a"]["session"] = {"agent": "fix-a", "pane": "w2:p1", "session": "s-pm", "runtime": "herdr"}
        oke.save_state(st)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-pm"
        self.fake({})
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 1)
        self.assertIn("only the user gives a job up", self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")
        del os.environ["CLAUDE_CODE_SESSION_ID"]  # the user's own terminal
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)
        self.assertTrue(oke.load_state()["jobs"]["fix-a"]["cancelled"])  # archived once its PM is gone


class TestArchiveHeld(SpawnBase):
    def test_a_job_folder_still_held_waits_for_the_next_look(self):
        # seen live: `job finish` crashed with a traceback while the job PM's turn still held its folder
        self.job("fix-a", "done")
        self.fake({})
        real = os.rename

        def held(src, dst):
            raise PermissionError(5, "access denied")
        with mock.patch.object(os, "rename", held):
            self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertIn("archive_deferred: fix-a", self.out)
        self.assertIn("fix-a", oke.load_state()["jobs"])  # not archived yet
        self.assertEqual([a["job"] for a in oke.load_state()["archives"]], ["fix-a"])
        self.assertIs(os.rename, real)
        oke.archive_later()  # the orchestrator's next look: nothing holds it now
        self.assertNotIn("fix-a", oke.load_state()["jobs"])
        self.assertNotIn("archives", oke.load_state())

    def test_a_job_pm_archiving_its_own_job_is_archived_once_it_is_gone(self):
        # its own command: its session, still in its turn, may hold the folder: the folder moves after it
        self.job("fix-a", "done")
        self.fake({})
        with mock.patch.object(oke, "own_pm_calls", return_value=True), \
                mock.patch.object(oke, "close_job_pm", return_value=None):
            self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertIn("archive_deferred", self.out)
        self.assertIn("fix-a", oke.load_state()["jobs"])
        with mock.patch.object(oke, "pm_liveness", return_value=True):
            oke.archive_later()  # still running: it waits
        self.assertIn("fix-a", oke.load_state()["jobs"])
        with mock.patch.object(oke, "pm_liveness", return_value=False):
            oke.archive_later()
        self.assertNotIn("fix-a", oke.load_state()["jobs"])


class TestInPlaceStaysInPlace(SpawnBase):
    def test_a_job_that_worked_in_place_gets_no_worktree(self):
        # seen live: a PM made one, and the change it reviewed was not there: it sat in the user's checkout
        self.job("fix-a", "working")
        self.write("home/jobs/fix-a/fix-a-w/report.md", "type: done" + chr(10) + "seq: 1" + chr(10) + "---" + chr(10))
        self.assertEqual(self.cli("worktree", "fix-a"), 1)
        self.assertIn("works in place", self.err)


