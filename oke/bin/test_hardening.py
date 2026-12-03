# -*- coding: utf-8 -*-
"""Review findings 4-11 (timeouts, outages during a revive, phase gates, sender,
reviewer verdict and permissions, orchestrator conflict)."""
import json
import os
import unittest

import oke
import runtime_herdr
from test_oke import put_pm, AGENT, SpawnBase
from test_revive import E, ReviveBase


class TestHerdrTimeout(SpawnBase):
    def test_a_hung_herdr_is_an_outage_not_a_hang(self):
        old_argv, old_timeout = os.environ.get("OKE_HERDR"), runtime_herdr.HERDR_TIMEOUT
        os.environ["OKE_HERDR"] = json.dumps(["python", "-c", "import time; time.sleep(30)"])
        runtime_herdr.HERDR_TIMEOUT = 1
        try:
            with self.assertRaises(oke.HerdrError) as e:
                oke.herdr("agent", "list")
            self.assertEqual(e.exception.code, "herdr_unavailable")
            self.assertIn("did not answer", e.exception.message)
        finally:
            runtime_herdr.HERDR_TIMEOUT = old_timeout
            if old_argv is None:
                del os.environ["OKE_HERDR"]
            else:
                os.environ["OKE_HERDR"] = old_argv


class TestOutageDuringRevive(ReviveBase):
    def test_an_outage_does_not_count_as_a_crash(self):
        real = oke.relaunch

        def down(*a, **k):
            raise oke.HerdrError("herdr_unavailable", "down")
        oke.relaunch = down
        try:
            self.fake({"agent list": [{"stdout": json.dumps({"result": {"agents": []}})}]})
            with self.assertRaises(oke.HerdrError):
                oke.revive("pm-toy")
            self.assertEqual(oke.load_state()["pms"]["pm-toy"]["pm"].get("revives", 0), 0)
        finally:
            oke.relaunch = real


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


class TestSender(SpawnBase):
    def test_an_unknown_pane_is_not_the_user(self):
        self.job("fix-a", "working")
        s = oke.load_state()
        put_pm(s, oke.repo_key(self.repo), {"agent": "pm-toy", "pane": "w1:p3"})
        oke.save_state(s)
        os.environ["HERDR_PANE_ID"] = "w9:p9"
        try:
            self.fake({"agent list": [{"stdout": json.dumps({"result": {"agents": []}})}]})
            self.assertEqual(self.cli("send", "pm-toy", "hello"), 0, self.err)
        finally:
            del os.environ["HERDR_PANE_ID"]
        texts = [t for _, t in oke.inbox_messages("pm-toy")]
        self.assertEqual(texts, ["unverified (pane w9:p9): hello"])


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

    def test_a_pass_may_carry_suggest_findings_never_an_important_one(self):
        head = "type: done\nseq: 1\n---\nverdict: pass\n## Summary\nok\n## Findings\n"
        suggest = "- [suggest] calc.py:3: name the constant\n- [pre-existing] io.py:9: leaks a handle\n"
        self.assertEqual(oke.review_verdict(self.report(head + suggest + "## Notes\nnone\n")), "pass")
        for line in ("- [important] calc.py:7: divides by zero on an empty list\n",
                     "1. **[important]** calc.py:7: no test for the empty list\n",
                     "[Important] calc.py:7: the error is swallowed\n"):
            self.assertEqual(oke.review_verdict(self.report(head + suggest + line)), "changes", line)
        # only the Findings section counts: a summary may name the word
        quoted = "type: done\nseq: 1\n---\nverdict: pass\n## Summary\n- [important] ones were fixed\n" \
                 "## Findings\nnone\n"
        self.assertEqual(oke.review_verdict(self.report(quoted)), "pass")
        self.assertEqual(oke.important_findings(["## Findings", "- [important] a", "- [suggest] b",
                                                 "## Notes", "- [important] c"]), ["- [important] a"])

    def test_important_findings_under_subheadings_and_after_their_place_count(self):
        body = ["## Findings", "### a.py", "- [suggest] a.py:3 name it", "### b.py",
                "- b.py:12 [important] divides by zero", "- `c.py:4`: **[important]** swallows the error",
                "- No [important] findings in d.py", "## Notes", "- e.py:1 [important] not a finding"]
        self.assertEqual(oke.important_findings(body), ["- b.py:12 [important] divides by zero",
                                                        "- `c.py:4`: **[important]** swallows the error"])


class TestClaudeDevFixes(unittest.TestCase):
    config = {"models": {}, "wiki_path": "/w", "lean_launch": False}

    def denied(self, role, folder=None):
        args = oke.launch_args(role, self.config, "/h", "/p", folder=folder)
        return args[args.index("--disallowedTools") + 1:] if "--disallowedTools" in args else []

    def test_a_pm_gets_no_launch_deny_rules_for_its_subagents_would_get_them(self):
        # a deny rule given at launch reaches the PM's work subagent too: the mod refuses the PM itself
        self.assertNotIn("--disallowedTools", oke.launch_args("pm", self.config, "/h", "/p"))
        self.assertEqual(self.denied("pm"), [])
        self.assertNotIn("--disallowedTools", oke.launch_args("pm", dict(self.config, lean_launch=True), "/h", "/p"))

    def test_the_orchestrator_gets_the_git_deny_rules(self):
        for role in ("orchestrator",):
            self.assertIn("Bash(git push --force:*)", self.denied(role))
            self.assertIn("Bash(git push * --delete*)", self.denied(role))
            self.assertIn("Bash(git push * +*)", self.denied(role))
            # a rule ending in `:*` is a prefix rule: `* :*` would never match; the mod denies `:ref`
            self.assertFalse([r for r in self.denied(role) if r.startswith("Bash(") and "*" in r[5:-3]
                              and r.endswith(":*)")])
            self.assertNotIn("Bash(git push:*)", self.denied(role))  # a plain push is allowed
            self.assertIn("Bash(git reset --hard:*)", self.denied(role))
            self.assertIn("Bash(git branch --delete --force:*)", self.denied(role))
        args = oke.launch_args("orchestrator", self.config, "/h", "/p")
        self.assertIn("Bash(git push --force:*)", args[args.index("--disallowedTools") + 1:])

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


class TestRoundsAndCancel(SpawnBase):
    """Only the orchestrator raises a review cap; a PM never gives a job up."""

    def test_only_the_orchestrator_raises_the_review_round_limit(self):
        self.job("fix-a", "working")
        self.assertEqual(self.cli("job", "rounds", "fix-a", "8"), 1)  # not the orchestrator: refused
        self.assertIn("only the orchestrator", self.err)
        self.assertEqual(self.as_orchestrator(["job", "rounds", "fix-a", "8"]), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["review_rounds"], 8)

    def test_a_pm_never_cancels_a_job(self):
        self.job("fix-a", "working")
        st = oke.load_state()
        put_pm(st, oke.repo_key(self.repo), {"agent": "pm-toy", "pane": "w2:p1", "session": "s-pm"})
        oke.save_state(st)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-pm"
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 1)
        self.assertIn("only the user gives a job up", self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")
        del os.environ["CLAUDE_CODE_SESSION_ID"]  # the user's own terminal
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "failed")


class TestInPlaceStaysInPlace(SpawnBase):
    def test_a_job_that_worked_in_place_gets_no_worktree(self):
        # seen live: a PM made one, and the change it reviewed was not there: it sat in the user's checkout
        self.job("fix-a", "working")
        self.write("home/jobs/fix-a/fix-a-w/report.md", "type: done" + chr(10) + "seq: 1" + chr(10) + "---" + chr(10))
        self.assertEqual(self.cli("worktree", "fix-a"), 1)
        self.assertIn("works in place", self.err)
