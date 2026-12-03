# -*- coding: utf-8 -*-
"""Routine steps OKe runs in one command: the orchestrator's hand-off (`job give`), finishing (`job finish`), the PM's waiting report (`job waiting`), its plan
check (`job planned`), its review assignment (`job reviewer`), a new job with its intake, mail that
carries the files it names, and the nudges a wait sends itself."""
import contextlib
import io
import json
import os
import re
import unittest
from unittest import mock

from test_slice3 import InboxBase, REPORT
from test_oke import AG, AGENT, J
import oke


PLAN = u"""path: {path}
---
## Approach
size: small - one line in a.txt
## Check command
`python -m pytest`
## Acceptance criteria
- 1: a.txt says hello
## Impact elsewhere
none
## Questions for the user
{questions}
"""


class FewerTurnsBase(InboxBase):
    def setUp(self):
        InboxBase.setUp(self)
        was = oke.pm_running
        self.addCleanup(setattr, oke, "pm_running", was)
        oke.pm_running = lambda pm: "alive"
        self.fake({})

    def plan(self, job, questions=u"none", path=None):
        return self.put(os.path.join(self.home, "jobs", job, "plan.md"),
                        PLAN.format(path=path or self.repo.replace("\\", "/"), questions=questions))

    def assignment_of(self, job):
        with io.open(os.path.join(oke.pm_job_dir(job), "assignment.md"), encoding="utf-8") as f:
            return f.read()

    def report_of(self, job):
        path = os.path.join(oke.pm_job_dir(job), "report.md")
        return oke.read_header(path), oke.report_body(path)

    def as_orchestrator_mod(self):
        was = oke.whoami
        self.addCleanup(setattr, oke, "whoami", was)
        oke.whoami = lambda state, pane, session=None: (("orchestrator", "o", None, {}), [])


class TestGive(FewerTurnsBase):
    def test_give_plan_moves_the_phase_writes_the_assignment_and_tells_the_pm(self):
        self.job("fix-b", "intake")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["seq"], out["phase"], out["pm"]), (1, "planning", "pm-toy"))
        text = self.assignment_of("fix-b")
        self.assertIn("kind: plan", text)
        self.assertIn("intake: ", text)
        self.assertIn("seq: 1", text)
        self.assertTrue(any("Job fix-b: assignment updated (seq 1)" in t for t in self.texts("pm-toy")))
        # the next hand-off has the next seq
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer", "--text", "use tabs"]), 0, self.err)
        self.assertIn("seq: 2", self.assignment_of("fix-b"))
        self.assertIn("use tabs", self.assignment_of("fix-b"))

    def test_give_is_the_orchestrators_and_an_answer_needs_its_text(self):
        self.job("fix-b", "intake")
        self.assertEqual(self.cli("job", "give", "fix-b", "plan"), 1)
        self.assertIn("only the orchestrator", self.err)
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer"]), 1)
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md")))

    def test_a_kind_the_phase_does_not_take_writes_nothing(self):
        # the assignment was written before the send refused it: seq+1 sat there, unsent
        self.job("fix-b", "intake")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer", "--text", "use tabs"]), 1)
        self.assertIn("nothing written", self.err)
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md")))

    def test_give_execute_keeps_the_user_gate(self):
        self.job("fix-b", "awaiting_approval")
        self.pm_job("fix-b", 1, REPORT("done", 1))  # the plan it was given
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True
            oke.save_state(st)
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "execute"]), 1)
        self.assertIn("AskUserQuestion", self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "awaiting_approval")


class TestBrief(FewerTurnsBase):
    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "awaiting_approval")
        self.pm_job("fix-b", 1, REPORT("done", 1))  # the plan it was given

    def test_the_brief_says_a_direct_job_has_no_undo_and_shows_impact_first(self):
        self.plan("fix-b")
        with io.open(os.path.join(self.home, "jobs", "fix-b", "plan.md"), encoding="utf-8") as f:
            text = f.read().replace(u"## Impact elsewhere\nnone", u"## Impact elsewhere\nthe CLI's --x flag changes")
        self.put(os.path.join(self.home, "jobs", "fix-b", "plan.md"), text)
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-b"].update(direct=True, path=self.repo.replace("\\", "/"))
            oke.save_state(st)
        brief = oke.job_brief("fix-b")
        self.assertIn("no branch and no undo", brief.split("\n\n")[0])  # in the header the popup always shows
        self.assertLess(brief.index("## Impact elsewhere"), brief.index("## Approach"))


class TestUserToken(FewerTurnsBase):
    """`answered` records the user's own decisions: it needs the token only the
    orchestrator's mod holds (its tick records the hash); a model's shell has none."""

    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "awaiting_approval")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        self.as_orchestrator_mod()

    def tick(self, token, session, new=False):
        os.environ[oke.USER_TOKEN_ENV] = token
        try:
            oke.take_user_token()
            return oke.register_user_token(session, new=new)
        finally:
            oke._user_token[0] = None

    def test_a_restarted_orchestrator_with_the_same_session_records_its_new_token(self):
        # seen in review: `--resume` keeps the session id, the new mod has a new token, and the old hash stayed:
        # every approval was refused from then on
        self.assertTrue(self.tick(self.MOD_TOKEN, "s1"))
        restarted = "restarted-mod-token-" + "r" * 30
        self.assertFalse(self.tick(restarted, "s1"))  # a token it did not make at its start: kept out
        self.assertTrue(self.tick(restarted, "s1", new=True))
        self.assertEqual(oke.load_state()["orchestrator"]["user_token"]["hash"], oke.token_hash(restarted))
        os.environ[oke.USER_TOKEN_ENV] = restarted  # the restarted mod's own calls
        self.assertEqual(self.cli("answered", "--pane", "w7:p1"), 0, self.err)
        self.assertTrue(self.tick(restarted, "s1"))  # its later ticks: the same token, recorded

    def test_the_tick_tells_the_mod_whether_its_token_is_recorded(self):
        self.tick(self.MOD_TOKEN, "s1")
        was = oke.whoami
        self.addCleanup(setattr, oke, "whoami", was)
        oke.whoami = lambda state, pane, session=None: (("orchestrator", "o", None, {}), [])
        restarted = "restarted-mod-token-" + "r" * 30
        for new, recorded in ((False, False), (True, True)):
            os.environ[oke.USER_TOKEN_ENV] = restarted
            args = ["tick", "--pane", "w7:p1", "--session", "s1"] + (["--new-token"] if new else [])
            self.assertEqual(self.cli(*args), 0, self.err)
            self.assertEqual(json.loads(self.out.strip().splitlines()[-1])["token"], recorded)

    def test_without_the_mods_token_answered_is_refused(self):
        self.tick(self.MOD_TOKEN, "s1")
        # however the command is spelled, a model's shell has no token
        self.assertEqual(self.cli("answered", "--pane", "w7:p1"), 1)
        self.assertNotIn("answers", oke.load_state()["orchestrator"])
        os.environ[oke.USER_TOKEN_ENV] = "a-token-the-model-made-up-" + "x" * 20
        self.assertEqual(self.cli("answered", "--pane", "w7:p1"), 1)
        self.assertEqual(self.mod_cli("answered", "--pane", "w7:p1"), 0, self.err)
        self.assertEqual(oke.load_state()["orchestrator"]["answers"], 1)

    def test_with_no_token_recorded_nothing_is_the_mods(self):
        os.environ[oke.USER_TOKEN_ENV] = self.MOD_TOKEN
        self.assertEqual(self.cli("answered", "--pane", "w7:p1"), 1)

    def test_the_token_leaves_the_environment(self):
        os.environ[oke.USER_TOKEN_ENV] = self.MOD_TOKEN
        self.cli("status")
        self.assertNotIn(oke.USER_TOKEN_ENV, os.environ)  # no process oke.py starts inherits it

    def test_a_session_keeps_its_token_and_a_new_session_records_its_own(self):
        self.tick(self.MOD_TOKEN, "s1")
        first = oke.load_state()["orchestrator"]["user_token"]["hash"]
        self.tick("another-token-" + "y" * 30, "s1")  # the same session: the first token stays
        self.assertEqual(oke.load_state()["orchestrator"]["user_token"]["hash"], first)
        self.tick("another-token-" + "y" * 30, None)
        self.assertEqual(oke.load_state()["orchestrator"]["user_token"]["hash"], first)
        self.tick("new-session-token-" + "z" * 30, "s2")  # the orchestrator started again
        self.assertNotEqual(oke.load_state()["orchestrator"]["user_token"]["hash"], first)


class TestJobAuto(FewerTurnsBase):
    """`job auto` is the orchestrator's judgement of the user's words: no popup, no string matching."""

    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-d", "intake")
        if os.path.exists(oke.interview_path("fix-d")):
            os.remove(oke.interview_path("fix-d"))
        self.put(os.path.join(self.home, "jobs", "fix-d", "intake.md"),
                 u"## User's words\n페이지 좀 예쁘게 해줘\n")
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True
            oke.save_state(st)

    def test_auto_needs_no_popup_answer(self):
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d"]), 0, self.err)
        self.assertTrue(oke.load_state()["jobs"]["fix-d"]["auto"])

    def test_auto_before_triage_skips_the_interview_and_triage_keeps_it_skipped(self):
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d"]), 0, self.err)
        skipped = {"rounds": [], "done": True, "reason": "auto_asked"}
        self.assertEqual(oke.read_json(oke.interview_path("fix-d"), None), skipped)
        self.assertEqual(self.cli("job", "triage", "fix-d"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["interview"], out["auto_asked"]), (False, True))
        self.assertEqual(oke.read_json(oke.interview_path("fix-d"), None), skipped)

    def test_triage_without_auto_runs_the_interview(self):
        self.assertEqual(self.cli("job", "triage", "fix-d"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["interview"], out["auto_asked"]), (True, False))

    def test_auto_off_asks_again(self):
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d"]), 0, self.err)
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d", "--off"]), 0, self.err)
        self.assertEqual(self.cli("job", "triage", "fix-d"), 0, self.err)
        self.assertTrue(json.loads(self.out.strip().splitlines()[-1])["interview"])

    def test_auto_off_without_a_triage_brings_the_interview_back(self):
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d"]), 0, self.err)
        self.assertTrue(os.path.exists(oke.interview_path("fix-d")))
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d", "--off"]), 0, self.err)
        self.assertFalse(os.path.exists(oke.interview_path("fix-d")))

    def test_auto_leaves_an_interview_with_rounds_alone(self):
        data = {"rounds": [{"round": 0, "scores": {}, "ambiguity": 0.5, "question": "q", "answer": None}],
                "done": False}
        oke.write_json_atomic(oke.interview_path("fix-d"), data)
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d"]), 0, self.err)
        self.assertEqual(oke.read_json(oke.interview_path("fix-d"), None), data)
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d", "--off"]), 0, self.err)
        self.assertEqual(oke.read_json(oke.interview_path("fix-d"), None), data)

    def test_a_finished_job_takes_no_auto(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-d"]["phase"] = "done"
            oke.save_state(st)
        self.assertEqual(self.as_orchestrator(["job", "auto", "fix-d"]), 1)
        self.assertIn("finished", self.err)

    def test_a_pm_cannot_turn_auto_on(self):
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "someone-else"}),                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = oke.main(["job", "auto", "fix-d"])
        self.assertEqual(code, 1)
        self.assertIn("only the orchestrator", err.getvalue())
        self.assertNotIn("auto", oke.load_state()["jobs"]["fix-d"])


class TestFinish(FewerTurnsBase):
    def test_finish_sets_done_and_archives(self):
        self.verified("fix-a")
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 0, self.err)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])

    def test_finish_stops_when_done_is_refused(self):
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 1)  # no passing review
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")


class TestWaiting(FewerTurnsBase):
    PM_HERE = ("--pane", "w1:p3", "--session", "s-pm")

    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.fake({"agent list": [J({"agents": []})] * 5})

    def test_only_the_jobs_own_pm_waits_on_it(self):
        # seen in review: another PM's Explore named the asking job, and its mod overwrote that job's report
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["pm"] = "pm-other"
            oke.save_state(st)
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "explore subagent e1", *self.PM_HERE), 1)
        self.assertIn("not this PM's", self.err)
        self.assertNotIn("explore", self.report_of("fix-a")[1])

    def test_the_mod_writes_the_waiting_report(self):
        self.pm_job("fix-a", 2)
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "work subagent abc1", *self.PM_HERE), 0, self.err)
        header, body = self.report_of("fix-a")
        self.assertEqual((header["type"], header["seq"], header["on"]), ("waiting", 2, "work subagent abc1"))
        self.assertIn("Waiting for the work subagent abc1.", body)
        self.assertIsNone(oke.report_problem(os.path.join(oke.pm_job_dir("fix-a"), "report.md"), header))

    def test_a_final_report_stays(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "review subagent r1", *self.PM_HERE), 0, self.err)
        self.assertEqual(self.report_of("fix-a")[0]["type"], "done")

    def test_a_report_with_no_wiki_section_is_replaced(self):
        # a PM's own waiting report has no `## wiki`: OKe's write raised on it
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "work subagent w1", *self.PM_HERE), 0, self.err)
        self.assertEqual(self.report_of("fix-a")[0]["on"], "work subagent w1")

    def test_a_final_report_written_meanwhile_stays(self):
        # the PM's done landed between OKe's look at the report and its write: it was overwritten, a stall
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        report = os.path.join(oke.pm_job_dir("fix-a"), "report.md")
        was = oke.report_body
        self.addCleanup(setattr, oke, "report_body", was)

        def pm_writes_done(path):
            body = was(path)
            self.put(report, REPORT("done", 2))
            return body
        oke.report_body = pm_writes_done
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "review subagent r1", *self.PM_HERE), 0, self.err)
        self.assertFalse(json.loads(self.out.strip().splitlines()[-1])["written"])
        self.assertEqual(self.report_of("fix-a")[0]["type"], "done")
        self.assertFalse(os.path.exists(report + ".tmp"))

    def test_on_names_a_known_kind(self):
        self.pm_job("fix-a", 2)
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "lunch", *self.PM_HERE), 1)


class TestPlanned(FewerTurnsBase):
    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "planning")
        self.pm_job("fix-b", 1)

    def test_a_good_plan_records_path_and_size_and_reports_done(self):
        self.plan("fix-b")
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertTrue(out["reported"])
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["size"], "small")
        header, body = self.report_of("fix-b")
        self.assertEqual((header["type"], header["seq"]), ("done", 1))
        self.assertIn("Plan: size: small - one line in a.txt", body)

    def test_open_questions_are_reported_by_the_pm(self):
        self.plan("fix-b", questions=u"- tabs or spaces?")
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        self.assertFalse(json.loads(self.out.strip().splitlines()[-1])["reported"])
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "report.md")))

    def test_a_job_past_planning_is_refused(self):
        # a done report for the work's seq would read as the work done
        self.plan("fix-b")
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-b"]["phase"] = "working"
            oke.save_state(st)
        self.assertEqual(self.cli("job", "planned", "fix-b"), 1)
        self.assertIn("planning", self.err)
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "report.md")))

    def test_a_plan_without_a_check_command_is_refused(self):
        path = self.plan("fix-b")
        with io.open(path, encoding="utf-8") as f:
            text = f.read().replace(u"`python -m pytest`", u"we will see")
        self.put(path, text)
        self.assertEqual(self.cli("job", "planned", "fix-b"), 1)
        self.assertIn("Check command", self.err)


class TestPlanToApproval(FewerTurnsBase):
    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "planning")
        self.fake({"agent get": [AGENT("working")]})

    def test_a_done_plan_goes_to_the_user(self):
        self.plan("fix-b")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertIn("waits for the user's approval", said)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "awaiting_approval")

    def test_a_move_that_raises_still_reaches_the_orchestrator(self):
        # the report is marked seen before the move: a raise there left the job in planning with no word
        self.plan("fix-b")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        was = oke.job_locked
        self.addCleanup(setattr, oke, "job_locked", was)

        def held(args):
            raise oke.StateError("lock records is held by another OKe process")
        oke.job_locked = held
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertIn("report done fix-b (OKe could not move its plan to awaiting_approval", said)
        self.assertIn("lock records is held", said)

    def test_a_plan_sent_back_that_raises_still_reaches_the_orchestrator(self):
        path = self.plan("fix-b")
        with io.open(path, encoding="utf-8") as f:
            text = f.read().replace(u"- 1: a.txt says hello", u"")
        self.put(path, text)
        self.pm_job("fix-b", 1, REPORT("done", 1))
        was = oke.give_job_locked
        self.addCleanup(setattr, oke, "give_job_locked", was)

        def held(*a, **kw):
            raise OSError("assignment.md is held by another process")
        oke.give_job_locked = held
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertIn("OKe could not move its plan to awaiting_approval: assignment.md is held", said)

    def test_a_plan_that_cannot_go_comes_back_to_the_pm(self):
        path = self.plan("fix-b")
        with io.open(path, encoding="utf-8") as f:
            text = f.read().replace(u"- 1: a.txt says hello", u"")
        self.put(path, text)
        self.pm_job("fix-b", 1, REPORT("done", 1))
        self.assertIsNone(oke.check_pm_once("pm-toy", "pm-toy"))
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "planning")
        asg = self.assignment_of("fix-b")
        self.assertIn("seq: 2", asg)
        self.assertIn("Acceptance criteria", asg)


class TestNewWithIntake(FewerTurnsBase):
    def test_the_job_its_intake_and_its_triage_in_one_call(self):
        words = u"## User's words\nfix the typo in README.md\n## Desired result\nno typo\n"
        self.assertEqual(self.cli("job", "new", "fix-c", "--repo", self.repo, "--intake", words), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertIn("size_hint", out)
        with io.open(os.path.join(self.home, "jobs", "fix-c", "intake.md"), encoding="utf-8") as f:
            self.assertIn("fix the typo", f.read())

    def test_a_triage_that_fails_after_the_job_is_made_says_to_run_triage(self):
        # a retry of `job new` failed for good with "job already exists"
        was = oke.cmd_triage
        self.addCleanup(setattr, oke, "cmd_triage", was)
        oke.cmd_triage = lambda job: oke.fail("triage broke")
        words = u"## User's words\nfix the typo in README.md\n"
        self.assertEqual(self.cli("job", "new", "fix-c", "--repo", self.repo, "--intake", words), 1)
        self.assertIn("`$OKE job triage fix-c`", self.err)
        self.assertIn("never `job new` again", self.err)
        oke.cmd_triage = was
        self.assertEqual(self.cli("job", "triage", "fix-c"), 0, self.err)

    def test_an_intake_without_the_users_words_is_refused(self):
        self.assertEqual(self.cli("job", "new", "fix-c", "--repo", self.repo, "--intake", "## Goal\nx\n"), 1)
        self.assertNotIn("fix-c", oke.load_state()["jobs"])


class TestReviewer(FewerTurnsBase):
    def test_the_review_assignment_has_the_round_the_diff_and_the_earlier_findings(self):
        args = ["job", "reviewer", "fix-a", "--files", "a.txt", "--earlier", "- 1: a.txt:2 says helo"]
        self.assertEqual(self.cli(*args), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual(out["seq"], 1)
        self.assertTrue(out["prompt"].startswith("Review: "))
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("role: reviewer", text)
        self.assertIn("diff", text)
        self.assertIn("says helo", text)
        self.assertEqual(oke.read_header(oke.native_path(out["assignment"]))["seq"], 1)

    def new_files_of(self, *files):
        self.assertEqual(self.cli("job", "reviewer", "fix-a", *(("--files",) + files if files else ())), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            text = f.read()
        return text.split(u"New files", 1)[1] if u"New files" in text else u""

    def review_text(self, *args):
        self.assertEqual(self.cli("job", "reviewer", "fix-a", *args), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            return f.read()

    def test_the_assignment_holds_the_diff_the_new_files_and_the_check_output(self):
        # what the reviewer reads is in the assignment
        self.put(os.path.join(self.repo, "a.txt"), u"a\n")
        self.git(self.repo, "add", "a.txt")
        self.git(self.repo, "commit", "-q", "-m", "a")
        self.put(os.path.join(self.repo, "a.txt"), u"a changed line\n")
        self.put(os.path.join(self.repo, "n.py"), u"## not a section\nx = 1\n")
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"),
                 u"type: done\nseq: 1\n---\n## Summary\ndone\n## Check output\n5 tests ok\nexit code: 0\n## wiki\nnone\n")
        text = self.review_text("--files", "a.txt", "n.py")
        diff = text.split(u"\n## Diff\n", 1)[1].split(u"\n## ", 1)[0]
        self.assertIn(u"+a changed line", diff)
        self.assertIn(u"diff HEAD -- a.txt n.py`", text)  # the command stays, for humans
        new = text.split(u"\n## New files\n", 1)[1].split(u"\n## ", 1)[0]
        self.assertIn(u"### n.py\n    ## not a section\n    x = 1", new)
        self.assertIn(u"## Check output (the work subagent's)\n5 tests ok\nexit code: 0", text)
        self.assertNotIn(u"cut:", text)

    def test_a_part_over_its_cap_is_cut_with_a_note_to_read_the_rest(self):
        self.put(os.path.join(self.repo, "a.txt"), u"a\n")
        self.git(self.repo, "add", "a.txt")
        self.git(self.repo, "commit", "-q", "-m", "a")
        for name, cap in (("ASSIGN_DIFF_CAP", 40), ("ASSIGN_FILE_CAP", 30), ("ASSIGN_CHECK_CAP", 20)):
            self.addCleanup(setattr, oke, name, getattr(oke, name))
            setattr(oke, name, cap)
        self.put(os.path.join(self.repo, "a.txt"), u"x" * 100 + u"\n")
        self.put(os.path.join(self.repo, "n.py"), u"y" * 100 + u"\n")
        work = os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md")
        self.put(work, u"type: done\nseq: 1\n---\n## Check output\n" + u"z" * 100 + u"\n")
        text = self.review_text("--files", "a.txt", "n.py")
        patch = os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "diff.patch").replace("\\", "/")
        self.assertIn(u"read %s with Read)" % patch, text)
        with io.open(patch, encoding="utf-8") as f:
            self.assertIn(u"x" * 100, f.read())  # the whole diff is there
        self.assertRegex(text, r"\(cut: 71 more bytes; read \S*n\.py with Read\)")
        self.assertIn(u"read %s with Read)" % work.replace("\\", "/"), text)

    def test_the_reviewer_gets_review_md_as_it_is_at_the_base_not_the_checkouts(self):
        self.put(os.path.join(self.repo, "REVIEW.md"), u"## rules\nOWNER-RULE\n")
        self.put(os.path.join(self.repo, "a.txt"), u"a\n")
        self.git(self.repo, "add", "a.txt", "REVIEW.md")
        self.git(self.repo, "commit", "-q", "-m", "a")
        self.put(os.path.join(self.repo, "REVIEW.md"), u"WORKER-REWRITE\n")
        text = u"\n".join(oke.assignment_evidence("fix-a", self.repo, ["HEAD", "--", "a.txt"], [], self.home, "HEAD"))
        self.assertIn(u"## Review rules (REVIEW.md at HEAD)\n    ## rules\n    OWNER-RULE", text)
        self.assertNotIn(u"WORKER-REWRITE", text)

    def test_review_md_is_read_where_the_work_began_and_round_one_stays(self):
        self.put(os.path.join(self.repo, "REVIEW.md"), u"## rules\nOWNER-RULE\n")
        self.put(os.path.join(self.repo, "a.txt"), u"a\n")
        self.git(self.repo, "add", "a.txt", "REVIEW.md")
        self.git(self.repo, "commit", "-q", "-m", "a")
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w1", "--type", "oke:worker"), 0, self.err)
        self.put(os.path.join(self.repo, "REVIEW.md"), u"WORKER-REWRITE\n")
        self.put(os.path.join(self.repo, "a.txt"), u"b\n")
        self.git(self.repo, "commit", "-q", "-am", "work")
        text = self.review_text("--files", "a.txt")
        self.assertIn(u"OWNER-RULE", text)
        self.assertNotIn(u"WORKER-REWRITE", text)
        rv = os.path.join(self.home, "jobs", "fix-a", "fix-a-rv")
        self.put(os.path.join(rv, "report.md"), u"type: done\nseq: 1\n---\nverdict: pass\n")
        self.review_text("--files", "a.txt")
        self.assertEqual(oke.read_header(os.path.join(rv, "assignment.md"))["seq"], 2)
        self.assertEqual(oke.read_header(os.path.join(rv, "assignment-1.md"))["seq"], 1)

    def test_the_whole_assignment_is_capped_and_a_link_is_not_followed(self):
        for name, cap in (("ASSIGN_TOTAL_CAP", 100), ("ASSIGN_FILE_CAP", 80), ("ASSIGN_NEW_BUDGET", 500)):
            self.addCleanup(setattr, oke, name, getattr(oke, name))
            setattr(oke, name, cap)
        self.put(os.path.join(self.repo, "n1.py"), u"a" * 200 + u"\n")
        self.put(os.path.join(self.repo, "n2.py"), u"b" * 200 + u"\n")
        link = os.path.join(self.repo, "n3.py")
        try:
            os.symlink(os.path.join(self.repo, "n1.py"), link)
        except (OSError, NotImplementedError, AttributeError):
            link = None
        files = ["n1.py", "n2.py"] + (["n3.py"] if link else [])
        text = u"\n".join(oke.assignment_evidence("fix-a", self.repo, None, files, self.home))
        self.assertIn(u"a" * 80 + u"\n    (cut", text.replace(u"\n(cut", u"\n    (cut"))  # n1 stops at its cap
        self.assertIn(u"b" * 20, text)  # n2 gets the 20 bytes the total leaves
        self.assertNotIn(u"b" * 21, text)
        if link:
            self.assertIn(u"### n3.py\n(over the new files' budget", text)
            self.assertNotIn(u"(a link", text)

    def test_a_link_among_the_new_files_is_listed_not_followed(self):
        self.put(os.path.join(self.repo, "n1.py"), u"SECRET-TARGET\n")
        try:
            os.symlink(os.path.join(self.repo, "n1.py"), os.path.join(self.repo, "n3.py"))
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("no symlinks here")
        text = u"\n".join(oke.assignment_evidence("fix-a", self.repo, None, ["n3.py"], self.home))
        self.assertIn(u"### n3.py\n(a link: not embedded", text)
        self.assertNotIn(u"SECRET-TARGET", text)

    def test_a_failed_git_diff_is_not_shown_as_no_changes(self):
        text = u"\n".join(oke.assignment_evidence("fix-a", self.repo, ["no-such-ref", "--"], [], self.home))
        self.assertIn(u"(git diff failed: exit ", text)
        self.assertNotIn(u"no changes", text)

    def test_new_files_stop_at_a_total_budget_and_are_read_only_to_their_cap(self):
        self.addCleanup(setattr, oke, "ASSIGN_NEW_BUDGET", oke.ASSIGN_NEW_BUDGET)
        self.addCleanup(setattr, oke, "ASSIGN_FILE_CAP", oke.ASSIGN_FILE_CAP)
        oke.ASSIGN_NEW_BUDGET = 50
        oke.ASSIGN_FILE_CAP = 30
        self.put(os.path.join(self.repo, "n1.py"), u"a" * 100 + u"\n")
        self.put(os.path.join(self.repo, "n2.py"), u"b" * 100 + u"\n")
        self.put(os.path.join(self.repo, "n3.py"), u"c" * 100 + u"\n")
        text = u"\n".join(oke.assignment_evidence("fix-a", self.repo, None, ["n1.py", "n2.py", "n3.py"], self.home))
        self.assertIn(u"cut: 71 more bytes", text)
        self.assertIn(u"### n3.py\n(over the new files' budget", text)
        self.assertNotIn(u"c" * 10, text)

    def test_a_new_dotfile_in_place_is_listed(self):
        os.makedirs(os.path.join(self.repo, ".github"))
        self.put(os.path.join(self.repo, ".github", "ci.yml"), u"on: push\n")
        self.assertIn(u"- .github/ci.yml", self.new_files_of("./.github/ci.yml"))

    def test_a_new_file_with_a_non_ascii_name_is_listed_as_it_is(self):
        self.put(os.path.join(self.repo, u"한글.txt"), u"x\n")
        self.assertIn(u"- 한글.txt", self.new_files_of(u"한글.txt"))

    def test_a_subfolder_jobs_new_files_are_listed_relative_to_its_path(self):
        sub = os.path.join(self.repo, "pkg")
        os.makedirs(sub)
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["path"] = sub.replace("\\", "/")
            oke.save_state(st)
        self.put(os.path.join(sub, "n.py"), u"x = 1\n")
        self.put(os.path.join(self.repo, "outside.py"), u"y = 1\n")
        listed = self.new_files_of("n.py")
        self.assertIn(u"- n.py", listed)
        self.assertNotIn(u"outside.py", listed)

    def test_a_worktree_jobs_new_files_are_all_listed(self):
        wt = self.path("wt-fix-a")
        self.git(self.repo, "worktree", "add", "-q", "-b", "oke/fix-a", wt)
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["worktree"] = {"id": wt, "path": wt}
            oke.save_state(st)
        self.put(os.path.join(wt, ".env.example"), u"A=1\n")
        self.assertIn(u"- .env.example", self.new_files_of())

    def test_in_place_other_changed_files_are_named_for_the_reviewer(self):
        # a file the job changed and the PM left out of --files went unreviewed, and done passed
        self.put(os.path.join(self.repo, "b.txt"), u"b\n")
        self.git(self.repo, "add", "b.txt")
        self.git(self.repo, "commit", "-q", "-m", "b")
        self.put(os.path.join(self.repo, "b.txt"), u"b changed\n")
        self.put(os.path.join(self.repo, "a.txt"), u"a\n")
        self.put(os.path.join(self.repo, "c.txt"), u"c\n")
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual(sorted(out["other_changes"]), ["b.txt", "c.txt"])
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            text = f.read()
        others = text.split(u"Other files changed", 1)[1]
        self.assertIn(u"- b.txt", others)
        self.assertIn(u"- c.txt", others)
        self.assertNotIn(u"- a.txt", others)

    def test_a_review_that_never_reported_keeps_its_round(self):
        # its Agent call refused, or the PM ran `job reviewer` again: no round was spent
        for _ in range(2):
            self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 0, self.err)
            self.assertEqual(json.loads(self.out.strip().splitlines()[-1])["seq"], 1)
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"),
                 u"type: done\nseq: 1\n---\nverdict: changes\n")
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 0, self.err)
        self.assertEqual(json.loads(self.out.strip().splitlines()[-1])["seq"], 2)

    def test_in_place_file_names_with_spaces_are_quoted(self):
        self.put(os.path.join(self.repo, "my notes.txt"), u"x\n")
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "my notes.txt", "a.txt"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            self.assertIn(u"diff HEAD -- 'my notes.txt' a.txt`", f.read())

    def test_a_round_past_the_limit_is_refused(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["review_rounds"] = 1
            oke.save_state(st)
        self.verified("fix-a")  # round 1 has a report
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 1)
        self.assertIn("asks: review_cap", self.err)


class TestMailCarriesFiles(FewerTurnsBase):
    def test_a_file_in_a_folder_beside_oke_home_stays_out(self):
        # `<home>-other` starts with the home's path: a bare prefix test let it in
        other = self.put(self.home + "-other/jobs/x/assignment.md", u"job: x\nseq: 1\n---\nsecret\n")
        mail = u"Job x: assignment updated (seq 1). Re-read %s." % other.replace("\\", "/")
        self.assertEqual(oke.with_files(mail), mail)

    def test_a_reread_assignment_comes_with_the_mail(self):
        self.job("fix-b", "intake")
        self.put(os.path.join(self.home, "jobs", "fix-b", "intake.md"), u"## User's words\nfix it\n")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        mail = [t for t in self.texts("pm-toy") if "Re-read" in t][-1]
        full = oke.with_files(mail)
        self.assertIn("kind: plan", full)
        self.assertIn("fix it", full)  # the intake of a plan
        self.assertIn("Its path: ", full)  # the plan's mail carries path and size itself

    def test_an_intake_that_is_no_utf8_leaves_the_mail_as_it_is(self):
        # the mail is marked read before it is built: an error here would lose it
        self.job("fix-b", "intake")
        self.put(os.path.join(self.home, "jobs", "fix-b", "intake.md"), u"## User's words\nfix it\n")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        with open(os.path.join(self.home, "jobs", "fix-b", "intake.md"), "wb") as f:
            f.write(b"## User's words\n\xff\xfe broken\n")
        mail = [t for t in self.texts("pm-toy") if "Re-read" in t][-1]
        full = oke.with_files(mail)
        self.assertTrue(full.startswith(mail))
        self.assertIn("kind: plan", full)

    def test_a_file_outside_okes_home_or_too_long_stays_out(self):
        self.assertEqual(oke.with_files(u"Job x: Re-read C:/elsewhere/assignment.md."),
                         u"Job x: Re-read C:/elsewhere/assignment.md.")
        self.pm_job("fix-a", 1)
        path = os.path.join(oke.pm_job_dir("fix-a"), "assignment.md")
        self.put(path, u"agent: pm-toy\nrole: pm\njob: fix-a\nseq: 1\n---\n" + u"x" * (oke.MAIL_CHARS + 10))
        text = u"Job fix-a: assignment updated (seq 1). Re-read %s." % path.replace("\\", "/")
        self.assertEqual(oke.with_files(text), text)


class TestWaitNudges(FewerTurnsBase):
    def wait(self, polls=8):
        return oke.wait_loop("pm-toy", None, None, poll=0, max_polls=polls, jobs_key="pm-toy")

    def test_an_idle_pm_is_told_to_continue_once_by_oke(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        self.wait()
        self.assertIn("oke: Job fix-a: continue", self.texts("pm-toy"))

    def test_a_bad_report_gets_the_rewrite_line(self):
        self.pm_job("fix-a", 2, "garbage")
        self.fake({"agent get": [AGENT("idle")]})
        self.wait()
        self.assertTrue(any(t.startswith("oke: Job fix-a: rewrite ") for t in self.texts("pm-toy")))


class TestPendingFull(FewerTurnsBase):
    def test_a_question_carries_its_report(self):
        self.job("fix-b", "planning")
        self.pm_job("fix-b", 1, REPORT("question", 1))
        self.assertEqual(self.cli("pending", "--full"), 0, self.err)
        items = json.loads(self.out)["items"]
        item = [i for i in items if i["job"] == "fix-b"][0]
        self.assertIn("## Questions", item["report"])


class TestAutoApproval(FewerTurnsBase):
    """A job the user said not to ask about goes from its plan to its work in code, with no orchestrator turn."""

    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "planning")
        self.fake({"agent get": [AGENT("working")]})
        self.plan("fix-b")
        self.pm_job("fix-b", 1, REPORT("done", 1))

    def auto(self, on=True):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-b"]["auto"] = on
            oke.save_state(st)

    def test_an_auto_jobs_plan_goes_to_work_with_the_users_approval_line(self):
        self.auto()
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertTrue(said.startswith("auto_approved fix-b"), said)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "working")
        text = self.assignment_of("fix-b")
        self.assertIn("kind: execute", text)
        self.assertIn("The user approved the plan", text)
        self.assertIn("seq: 2", text)
        self.assertTrue(any("Job fix-b: assignment updated (seq 2)" in t for t in self.texts("pm-toy")))
        self.assertIsNone(oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"]))

    def test_a_job_the_user_decides_still_waits_for_the_approval(self):
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertIn("waits for the user's approval", said)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "awaiting_approval")

    def test_a_held_auto_job_is_not_handed_over(self):
        self.auto()
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-b"]["held"] = True
            oke.save_state(st)
        oke.check_pm_once("pm-toy", "pm-toy")
        self.assertNotIn("kind: execute", self.assignment_of("fix-b"))

    def test_a_hand_off_that_fails_leaves_the_plan_to_the_orchestrator(self):
        self.auto()

        def down(pm):
            raise oke.StateError("the PM cannot start")
        oke.pm_running = down
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertTrue(said.startswith("report done fix-b"), said)
        self.assertIn("could not give its PM the work", said)
        self.assertIn("the PM cannot start", said)


class TestSender(FewerTurnsBase):
    """The orchestrator's mail is its own, also where herdr knows no Claude session (a clean config)."""

    def setUp(self):
        FewerTurnsBase.setUp(self)
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"].update(session="s-orch")
            oke.save_state(st)
        os.environ["HERDR_PANE_ID"] = "w7:p1"
        # herdr knows an agent in the orchestrator's pane, with no name and no session
        self.fake({"agent list": [J({"agents": [AG(None, pane="w7:p1", session=None)]})]})

    def test_the_orchestrators_bash_sends_as_the_orchestrator(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-orch"
        self.assertEqual(self.cli("send", "pm-toy", "hi"), 0, self.err)
        self.assertEqual(self.texts("pm-toy"), ["orchestrator: hi"])

    def test_the_orchestrators_pane_without_a_session_sends_as_the_orchestrator(self):
        # the mod's own runs (a wait) carry no CLAUDE_CODE_SESSION_ID
        self.assertEqual(self.cli("send", "pm-toy", "hi"), 0, self.err)
        self.assertEqual(self.texts("pm-toy"), ["orchestrator: hi"])

    def test_another_pane_is_still_unverified(self):
        os.environ["HERDR_PANE_ID"] = "w1:p9"
        self.fake({"agent list": [J({"agents": []})]})
        self.cli("send", "pm-toy", "hi")
        self.assertEqual(self.texts("pm-toy"), ["unverified (pane w1:p9): hi"])


class TestHandOffMessage(FewerTurnsBase):
    def test_a_short_instruction_rides_in_the_message(self):
        # seen live: typed in by a wait (no files below it), the PM read the assignment again only for its Instruction
        self.job("fix-b", "awaiting_approval")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "execute"]), 0, self.err)
        mail = [t for t in self.texts("pm-toy") if "assignment updated" in t][-1]
        self.assertIn("Re-read ", mail)
        self.assertIn("Its Instruction: kind: execute; size: ", mail)
        self.assertTrue(mail.endswith("The user approved the plan."), mail)
        self.assertIn("kind: execute", oke.with_files(mail.split(": ", 1)[1]))  # the file still rides too

    def test_a_long_instruction_stays_in_the_file(self):
        self.job("fix-b", "working")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        long = u"use tabs " * 80
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer", "--text", long]), 0, self.err)
        mail = [t for t in self.texts("pm-toy") if "assignment updated" in t][-1]
        self.assertNotIn("Its Instruction", mail)
        self.assertTrue(mail.endswith("assignment.md."), mail)


class TestDoneCard(FewerTurnsBase):
    def test_a_done_card_shows_the_jobs_work_and_review_subagents(self):
        folder = os.path.join(self.home, "archive", "fix-b-20261202-020731")
        self.put(os.path.join(folder, "fix-b-w", "report.md"), u"type: done\n---\n## Summary\nfixed\n")
        self.put(os.path.join(folder, "fix-b-rv", "report.md"), u"type: done\nseq: 1\n---\nverdict: pass\n")
        # as `job archive` writes it: the state's record, the reviewer's target still in jobs/
        oke.write_json_atomic(os.path.join(folder, "job.json"), {
            "pm": "k", "phase": "done", "path": self.repo, "subagents": {
                "a4fca8ba99486ecac": {"job": "fix-b", "type": "oke:worker", "at": 1, "ended": True},
                "a4c096ed8f941cf36": {"job": "fix-b", "type": "oke:reviewer", "at": 2, "ended": True,
                                      "target": os.path.join(self.home, "jobs", "fix-b", "fix-b-rv",
                                                             "assignment.md").replace("\\", "/")}}})
        cards = oke.board_done_jobs("k", set(), {"fix-b": {"pm": "k", "folder": folder}})
        nodes = dict((n["agent"], (n["role"], n["status"], n["report"])) for n in cards[0]["agents"])
        self.assertEqual(nodes, {"fix-b-worker-a4fca8": ("worker", "off", "done"),
                                 "fix-b-reviewer-a4c096": ("reviewer", "off", "done")})

    def test_a_done_card_shows_the_pms_summary_as_its_result(self):
        folder = os.path.join(self.home, "archive", "fix-b-20261202-020731")
        self.put(os.path.join(folder, "pm", "report.md"),
                 u"type: done\nseq: 2\n---\n## Summary\n\nthe button subtracts\ntests pass\n## Check output\nok\n")
        oke.write_json_atomic(os.path.join(folder, "job.json"), {"pm": "k", "phase": "done", "path": self.repo})
        cards = oke.board_done_jobs("k", set(), {"fix-b": {"pm": "k", "folder": folder}})
        self.assertEqual((cards[0]["result"], cards[0]["now"]), (u"the button subtracts\ntests pass", ""))
        self.assertEqual(oke.job_result(os.path.join(self.home, "nothing")), "")


class TestJobNow(FewerTurnsBase):
    def test_an_open_job_shows_what_its_pm_does_now(self):
        pm = {"todos": [{"content": "fix-a: write the tests", "status": "in_progress"},
                        {"content": "plan fix-b", "status": "pending"}],
              "board": u"agent: pm\n---\n## Now\n- fix-b: waits on the user's answer\n## Done\nnone\n"}
        self.assertEqual(oke.job_now("fix-a", pm, {}, False), "fix-a: write the tests")
        # a task naming another job is not this one's; fix-ab is not fix-a
        self.assertEqual(oke.job_now("fix-ab", pm, {}, False), "")
        self.assertEqual(oke.job_now("fix-b", pm, {}, False), u"waits on the user's answer")
        self.assertEqual(oke.job_now("fix-b", pm, {"type": "waiting", "on": "`work subagent`"}, False),
                         "waits on work subagent")
        # its PM's only open job: a task naming no job is its own
        self.assertEqual(oke.job_now("fix-c", {"todos": [{"content": "run the check", "status": "in_progress"}]},
                                     {}, True), "run the check")
        self.assertEqual(oke.job_now("fix-c", None, {}, True), "")


class TestCost(FewerTurnsBase):
    def test_a_jobs_cost_counts_its_subagents_turns_archived_too(self):
        # the PM's mod writes a job subagent's turn into the job's folder (archived with it)
        head = "time,model,input,output,cache_read,cache_write\n"
        self.put(os.path.join(self.home, "jobs", "fix-b", "usage.csv"), head + "t,sonnet,1,2,3,4\n")
        self.put(os.path.join(self.home, "archive", "fix-c-20261202-020731", "usage.csv"), head + "t,opus,5,5,5,5\n")
        self.assertEqual(self.cli("cost", "fix-b"), 0, self.err)
        self.assertEqual(json.loads(self.out)["jobs/fix-b"]["input"], 1)
        self.assertEqual(self.cli("cost", "fix-c"), 0, self.err)
        self.assertEqual(json.loads(self.out)["archive/fix-c-20261202-020731"]["turns"], 1)


if __name__ == "__main__":
    unittest.main()
