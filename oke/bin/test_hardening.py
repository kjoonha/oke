# -*- coding: utf-8 -*-
"""Review findings 4-11 (timeouts, outages during a revive, phase gates, sender,
reviewer verdict and permissions, orchestrator conflict) and the intake interview."""
import io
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

    def test_working_needs_the_plan_approval_step(self):
        self.job("fix-a", "planning")
        self.assertEqual(self.cli("job", "phase", "fix-a", "working"), 1)
        self.advance("fix-a", "working")

    def test_done_needs_the_work_started(self):
        self.job("fix-a", "awaiting_approval")
        self.verified("fix-a")
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 1)

    def test_done_needs_a_passing_review(self):
        # a PM that skipped the review must not tell the user the work is ready
        self.job("fix-a", "reviewing")
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 1)
        self.assertIn("no review report", self.err)
        self.verified("fix-a")
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 0, self.err)

    def test_full_autonomy_still_passes_through_the_awaiting_phases(self):
        self.job("fix-a", "planning")
        self.verified("fix-a")
        self.planned("fix-a")
        for step in ("awaiting_approval", "working", "reviewing", "done"):
            self.assertEqual(self.cli("job", "phase", "fix-a", step), 0, self.err)

    def test_failed_is_always_allowed(self):
        self.job("fix-a", "reviewing")
        self.assertEqual(self.cli("job", "phase", "fix-a", "failed"), 0)


class TestInterview(SpawnBase):
    def setUp(self):
        SpawnBase.setUp(self)
        self.assertEqual(self.cli("job", "new", "fix-a", "--repo", self.repo), 0)

    def round(self, goal, constraints, criteria, *extra):
        code = self.cli("interview", "fix-a", "--goal", goal, "--constraints", constraints,
                        "--criteria", criteria, *extra)
        return code, (json.loads(self.out) if code == 0 else None)

    def test_a_job_name_cannot_reach_outside_the_jobs_folder(self):
        os.makedirs(os.path.join(self.home, "wiki"), exist_ok=True)  # jobs/../wiki exists
        self.assertEqual(self.cli("interview", "../wiki", "--goal", 1, "--constraints", 1, "--criteria", 1), 1)
        self.assertNotIn("interview.json", os.listdir(os.path.join(self.home, "wiki")))

    def test_a_clear_request_ends_at_round_zero(self):
        code, out = self.round(1, 0.8, 0.9)  # 1 - (0.40 + 0.24 + 0.27) = 0.09
        self.assertEqual((code, out["round"], out["done"], out["reason"]), (0, 0, True, "clear"))
        self.assertAlmostEqual(out["ambiguity"], 0.09)
        self.assertEqual(self.cli("job", "phase", "fix-a", "planning"), 0, self.err)

    def test_the_weakest_weighted_dimension_is_asked_next(self):
        _, out = self.round(0.5, 0.4, 0.9)  # gaps: goal 0.20, constraints 0.18, criteria 0.03
        self.assertEqual(out["weakest"], "goal")
        self.assertFalse(out["done"])
        _, out = self.round(0.9, 0.4, 0.9, "--question", "q", "--answer", "a")
        self.assertEqual((out["round"], out["weakest"]), (1, "constraints"))
        with open(oke.interview_path("fix-a")) as f:
            rounds = json.load(f)["rounds"]
        self.assertEqual((rounds[1]["question"], rounds[1]["answer"]), ("q", "a"))

    def test_challenges_and_stall(self):
        outs = [self.round(0.5, 0.5, 0.5)[1] for _ in range(4)]
        self.assertEqual([o["challenge"] for o in outs], [None, None, None, "contrarian"])
        self.assertEqual([o["stalled"] for o in outs], [False, False, True, True])

    def test_the_user_may_stop_and_the_round_cap_stops(self):
        _, out = self.round(0.5, 0.5, 0.5, "--stop")
        self.assertEqual((out["done"], out["reason"]), (True, "user_stop"))
        self.assertEqual(self.round(1, 1, 1)[0], 1)  # done is done
        self.assertEqual(self.cli("job", "new", "fix-b", "--repo", self.repo), 0)
        for _ in range(oke.INTERVIEW_MAX_ROUNDS + 1):
            self.cli("interview", "fix-b", "--goal", 0.1, "--constraints", 0.1, "--criteria", 0.1)
        self.assertEqual(json.loads(self.out)["reason"], "round_cap")

    def test_scores_must_be_between_0_and_1(self):
        self.assertEqual(self.round(1.5, 1, 1)[0], 1)
        self.assertEqual(self.cli("interview", "nope", "--goal", 1, "--constraints", 1, "--criteria", 1), 1)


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
        self.assertEqual(oke.review_verdict(self.report(head + suggest + "## Learned\nnone\n")), "pass")
        for line in ("- [important] calc.py:7: divides by zero on an empty list\n",
                     "1. **[important]** calc.py:7: no test for the empty list\n",
                     "[Important] calc.py:7: the error is swallowed\n"):
            self.assertEqual(oke.review_verdict(self.report(head + suggest + line)), "changes", line)
        # only the Findings section counts: a summary may name the word
        quoted = "type: done\nseq: 1\n---\nverdict: pass\n## Summary\n- [important] ones were fixed\n" \
                 "## Findings\nnone\n"
        self.assertEqual(oke.review_verdict(self.report(quoted)), "pass")
        self.assertEqual(oke.important_findings(["## Findings", "- [important] a", "- [suggest] b",
                                                 "## Learned", "- [important] c"]), ["- [important] a"])

    def test_important_findings_under_subheadings_and_after_their_place_count(self):
        body = ["## Findings", "### a.py", "- [suggest] a.py:3 name it", "### b.py",
                "- b.py:12 [important] divides by zero", "- `c.py:4`: **[important]** swallows the error",
                "- No [important] findings in d.py", "## Learned", "- e.py:1 [important] not a finding"]
        self.assertEqual(oke.important_findings(body), ["- b.py:12 [important] divides by zero",
                                                        "- `c.py:4`: **[important]** swallows the error"])


class TestClaudeDevFixes(unittest.TestCase):
    config = {"models": {}, "wiki_path": "/w", "autonomy": "balanced", "lean_launch": False}

    def denied(self, role, folder=None):
        args = oke.launch_args(role, self.config, "/h", "/p", folder=folder)
        return args[args.index("--disallowedTools") + 1:]

    def test_a_pm_gets_the_git_deny_rules(self):
        for role in ("pm",):
            self.assertIn("Bash(git push --force:*)", self.denied(role))
            self.assertIn("Bash(git push * --delete*)", self.denied(role))
            self.assertIn("Bash(git push * +*)", self.denied(role))
            # a rule ending in `:*` is a prefix rule: `* :*` would never match; the mod denies `:ref`
            self.assertFalse([r for r in self.denied(role) if r.startswith("Bash(") and "*" in r[5:-3]
                              and r.endswith(":*)")])
            self.assertNotIn("Bash(git push:*)", self.denied(role))  # a plain push is allowed
            self.assertIn("Bash(git reset --hard:*)", self.denied(role))
            self.assertIn("Bash(git branch --delete --force:*)", self.denied(role))
        for mode in ("conservative", "balanced"):
            args = oke.launch_args("pm", dict(self.config, autonomy=mode), "/h", "/p")
            self.assertIn("Bash(git push --force:*)", args[args.index("--disallowedTools") + 1:])

    def test_the_pm_keeps_its_own_whole_tree_calls(self):
        # the PM cleans its own worktrees: whole-tree checkout and stash stay its own call
        self.assertNotIn("Bash(git stash:*)", self.denied("pm"))
        self.assertNotIn("Bash(git checkout -- .)", self.denied("pm"))

    def test_effort_per_role_is_the_effort_flag(self):
        # the flag takes max too (effortLevel in settings does not), and works without lean
        c = dict(self.config, effort={"pm": "max"})
        r = oke.launch_args("pm", c, "/h", "/p")
        self.assertEqual(r[r.index("--effort") + 1], "max")
        self.assertNotIn("--effort", oke.launch_args("pm", dict(self.config, effort={"orchestrator": "max"}), "/h", "/p"))
        self.assertNotIn("--effort", oke.launch_args("pm", dict(c, effort={"pm": "huge"}), "/h", "/p"))


if __name__ == "__main__":
    unittest.main()


class TestUserAnswers(SpawnBase):
    def test_a_user_only_decision_needs_a_popup_answer_once_a_mod_counts_them(self):
        # seen live: an orchestrator approved a plan the user had not seen
        self.job("fix-a", "awaiting_approval")
        self.job("fix-b", "awaiting_approval")
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True  # the mod's tick turns it on
            oke.save_state(st)
        self.assertEqual(self.cli("job", "phase", "fix-a", "working"), 1)
        self.assertIn("AskUserQuestion", self.err)
        was = oke.whoami
        self.addCleanup(setattr, oke, "whoami", was)
        oke.whoami = lambda state, pane, session=None: (("orchestrator", "o", None, {}), [])
        self.assertEqual(self.mod_cli("answered", "--pane", "w1:p1", "--session", "s1", "--plans", "fix-a"), 0, self.err)
        self.assertEqual(self.cli("job", "phase", "fix-a", "working"), 0, self.err)
        # one answer: the next job's approval needs its own
        self.assertEqual(self.cli("job", "phase", "fix-b", "working"), 1)
        self.assertEqual(self.mod_cli("answered", "--pane", "w1:p1"), 0, self.err)
        self.assertEqual(self.cli("job", "auto", "fix-b"), 0, self.err)
        self.assertEqual(self.cli("job", "phase", "fix-b", "working"), 0, self.err)  # auto: no popup
        oke.whoami = lambda state, pane, session=None: (("pm", "p", "k", {}), [])
        self.assertEqual(self.mod_cli("answered", "--pane", "w2:p1"), 0)
        self.assertEqual(oke.load_state()["orchestrator"]["answers"], 2)  # a PM's popup is not the user's

    def test_the_orchestrator_cancels_a_job_only_on_a_popup_answer(self):
        # seen live: an orchestrator that could not finish a job cancelled it by itself
        self.job("fix-a", "working")
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True
            oke.save_state(st)
        was = oke.whoami
        self.addCleanup(setattr, oke, "whoami", was)
        oke.whoami = lambda state, pane, session=None: (("orchestrator", "o", None, {}), [])
        self.assertEqual(self.as_orchestrator(["job", "cancel", "fix-a"]), 1)
        self.assertIn("AskUserQuestion", self.err)
        self.assertEqual(self.mod_cli("answered", "--pane", "w1:p1"), 0, self.err)
        self.assertEqual(self.as_orchestrator(["job", "cancel", "fix-a"]), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "failed")

    def test_auto_needs_no_popup_when_the_users_words_asked_for_it(self):
        # seen live: "don't ask, go ahead" in the request, and `job auto` was refused for want of a popup
        self.job("fix-a", "intake")
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True
            oke.save_state(st)
        self.assertEqual(self.cli("job", "auto", "fix-a"), 1)  # nothing in the words: a popup first
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["auto_asked"] = True  # `job triage` read it in the user's words
            oke.save_state(st)
        self.assertEqual(self.cli("job", "auto", "fix-a"), 0, self.err)

    def test_setting_failed_is_giving_up_and_needs_a_popup_answer_too(self):
        # seen live: refused a cancel, an orchestrator ran `job phase failed` and archived the job
        self.job("fix-a", "working")
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True
            oke.save_state(st)
        self.assertEqual(self.cli("job", "phase", "fix-a", "failed"), 1)
        self.assertIn("AskUserQuestion", self.err)


class TestUserAnswersNameTheirDecision(SpawnBase):
    """Review round 3: an answer counts only for what the popup asked, and only the orchestrator's user
    raises a review cap or gives a job up."""

    def setUp(self):
        SpawnBase.setUp(self)
        was = oke.whoami
        self.addCleanup(setattr, oke, "whoami", was)

    def gate(self):
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True
            oke.save_state(st)

    def as_mod_of_orchestrator(self):
        oke.whoami = lambda state, pane, session=None: (("orchestrator", "o", None, {}), [])

    def test_an_answer_to_another_question_approves_no_plan(self):
        self.job("fix-a", "awaiting_approval")
        self.job("fix-b", "awaiting_approval")
        self.gate()
        self.as_mod_of_orchestrator()
        self.assertEqual(self.mod_cli("answered", "--pane", "w1:p1"), 0, self.err)  # "which PM?"
        self.assertEqual(self.cli("job", "phase", "fix-a", "working"), 1)
        self.assertIn("job fix-a", self.err)
        self.assertEqual(self.mod_cli("answered", "--pane", "w1:p1", "--plans", "fix-a"), 0, self.err)
        self.assertEqual(self.cli("job", "phase", "fix-b", "working"), 1)  # its plan was not in the popup
        self.assertEqual(self.cli("job", "phase", "fix-a", "working"), 0, self.err)
        # the plan the popup showed changed before the approval: it is another plan
        self.assertEqual(self.mod_cli("answered", "--pane", "w1:p1", "--plans", "fix-b"), 0, self.err)
        with io.open(os.path.join(self.home, "jobs", "fix-b", "plan.md"), "a", encoding="utf-8") as f:
            f.write(u"one more step" + chr(10))
        self.assertEqual(self.cli("job", "phase", "fix-b", "working"), 1)

    def test_raising_the_review_round_limit_needs_the_users_answer(self):
        self.job("fix-a", "working")
        self.job("fix-b", "working")
        self.gate()
        self.assertEqual(self.as_orchestrator(["job", "rounds", "fix-a", "8"]), 1)  # the limit is 5
        self.assertIn("AskUserQuestion", self.err)
        self.assertEqual(self.as_orchestrator(["job", "rounds", "fix-a", "3"]), 0, self.err)  # fewer: no popup
        self.as_mod_of_orchestrator()
        self.assertEqual(self.mod_cli("answered", "--pane", "w1:p1"), 0, self.err)
        self.assertEqual(self.as_orchestrator(["job", "rounds", "fix-a", "8"]), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["review_rounds"], 8)
        self.assertEqual(self.as_orchestrator(["job", "rounds", "fix-b", "8"]), 1)  # that answer was fix-a's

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
