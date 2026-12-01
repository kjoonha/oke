# -*- coding: utf-8 -*-
"""Routine steps OKe runs in one command: the orchestrator's hand-off (`job give`), the user's approval from
the panel (`job approve`), finishing (`job finish`), the PM's waiting report (`job waiting`), its plan
check (`job planned`), its review assignment (`job reviewer`), a new job with its intake, mail that
carries the files it names, and the nudges a wait sends itself."""
import io
import json
import os
import unittest

from test_slice3 import InboxBase, REPORT
from test_oke import AGENT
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

    def as_user_in_panel(self):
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


class TestApprove(FewerTurnsBase):
    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "awaiting_approval")
        self.pm_job("fix-b", 1, REPORT("done", 1))  # the plan it was given
        with oke.locked():
            st = oke.load_state()
            st["orchestrator"]["ask_gate"] = True  # a model's approval needs the user's popup answer
            oke.save_state(st)

    def test_the_panel_approves_once_and_the_job_works(self):
        self.as_user_in_panel()
        self.assertEqual(self.cli("job", "approve", "fix-b", "--pane", "w7:p1", "--session", "s1"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "working")
        self.assertIn("kind: execute", self.assignment_of("fix-b"))
        self.assertIn("The user approved the plan.", self.assignment_of("fix-b"))
        # approved already: neither the panel nor the orchestrator hands it over again
        self.assertEqual(self.cli("job", "approve", "fix-b", "--pane", "w7:p1"), 1)
        self.assertIn("approved already", self.err)
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "execute"]), 1)
        self.assertIn("approved already", self.err)

    def test_only_the_orchestrators_panel_approves(self):
        was = oke.whoami
        self.addCleanup(setattr, oke, "whoami", was)
        oke.whoami = lambda state, pane, session=None: (("pm", "pm-toy", "k", {}), [])
        self.assertEqual(self.cli("job", "approve", "fix-b", "--pane", "w1:p3"), 1)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "awaiting_approval")

    def test_the_panel_offers_plans_the_user_decides(self):
        config = oke.load_config()
        self.assertEqual([p["job"] for p in oke.panel_plans(oke.load_state(), config)], ["fix-b"])
        self.assertIn("job: fix-b", oke.panel_plans(oke.load_state(), config)[0]["brief"])
        self.as_user_in_panel()
        self.assertEqual(self.cli("answered", "--pane", "w7:p1"), 0, self.err)  # the user said: no need to ask
        self.assertEqual(self.cli("job", "auto", "fix-b"), 0, self.err)
        self.assertEqual(oke.panel_plans(oke.load_state(), config), [])  # job auto: never asked
        config["autonomy"] = "full"
        self.assertEqual(oke.panel_plans(oke.load_state(), config), [])


class TestFinish(FewerTurnsBase):
    def test_finish_sets_done_and_archives(self):
        self.verified("fix-a")
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 0, self.err)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])

    def test_finish_stops_when_done_is_refused(self):
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 1)  # no passing review
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")


class TestWaiting(FewerTurnsBase):
    def test_the_mod_writes_the_waiting_report(self):
        self.pm_job("fix-a", 2)
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "work subagent abc1"), 0, self.err)
        header, body = self.report_of("fix-a")
        self.assertEqual((header["type"], header["seq"], header["on"]), ("waiting", 2, "work subagent abc1"))
        self.assertIn("Waiting for the work subagent abc1.", body)
        self.assertIsNone(oke.report_problem(os.path.join(oke.pm_job_dir("fix-a"), "report.md"), header))

    def test_a_final_report_stays(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "review subagent r1"), 0, self.err)
        self.assertEqual(self.report_of("fix-a")[0]["type"], "done")

    def test_on_names_a_known_kind(self):
        self.pm_job("fix-a", 2)
        self.assertEqual(self.cli("job", "waiting", "fix-a", "--on", "lunch"), 1)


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

    def test_a_round_past_the_limit_is_refused(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["review_rounds"] = 1
            oke.save_state(st)
        self.verified("fix-a")  # round 1 has a report
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 1)
        self.assertIn("asks: review_cap", self.err)


class TestMailCarriesFiles(FewerTurnsBase):
    def test_a_reread_assignment_comes_with_the_mail(self):
        self.job("fix-b", "intake")
        self.put(os.path.join(self.home, "jobs", "fix-b", "intake.md"), u"## User's words\nfix it\n")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        mail = [t for t in self.texts("pm-toy") if "Re-read" in t][-1]
        full = oke.with_files(mail)
        self.assertIn("kind: plan", full)
        self.assertIn("fix it", full)  # the intake of a plan
        self.assertIn("job fix-b in `$OKE status`", full)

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


if __name__ == "__main__":
    unittest.main()
