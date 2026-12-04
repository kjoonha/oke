"""One job flow: a PM's waits, questions ask the user in a fixed form,
a request may end as an answer, a plan may have no Check command, reviews grade each criterion,
and the board speaks the user's words."""
import contextlib
import io
import json
import os
import re
import time
import unittest
from contextlib import redirect_stdout

from test_oke import AGENT
from test_slice3 import InboxBase, REPORT, S3Base, NL, take_nudge
from test_done import DoneBase
import oke


def WAITING(seq, on=None):
    return "type: waiting%sseq: %d%s%s---%s" % (NL, seq, NL, ("on: %s%s" % (on, NL)) if on is not None else "", NL)


def QUESTION(seq, body):
    return "type: question%sseq: %d%s---%s## Questions%s%s%s" % (NL, seq, NL, NL, NL, body, NL)


GOOD_Q = NL.join(["job: add a subtract button", "decide: which sign the button shows", "options:",
                  "- minus: the button shows -", "- word: the button shows sub"])


class FlowWait(InboxBase):
    def setUp(self):
        InboxBase.setUp(self)
        self.look = oke.look_at

    def tearDown(self):
        oke.look_at = self.look
        InboxBase.tearDown(self)

    def wait(self, polls=5):
        return oke.wait_loop("pm-toy", None, None, poll=0, max_polls=polls, jobs_key="pm-toy")

    def subagent(self, sid, type_="oke:worker", ended=False, at=1):
        s = oke.load_state()
        rec = {"type": type_, "at": at}
        if ended:
            rec["ended"] = at + 1
        s["jobs"]["fix-a"].setdefault("subagents", {})[sid] = rec
        oke.save_state(s)


class TestWaitingOn(FlowWait):
    def test_a_wait_is_a_fine_report_whatever_it_waits_on(self):
        self.fake({"agent get": [AGENT("idle")]})
        for on in (None, "planner subagent a1", "the user to pick a colour", "job fix-z"):
            self.pm_job("fix-a", 2, WAITING(2, on))
            self.assertIsNone(self.wait(), on)

    def test_a_done_before_its_review_is_a_report_the_orchestrator_hears(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        self.pm_job("fix-a", 2, "type: done\nseq: 2\n---\n## Summary\nfixed\n")
        self.fake({"agent get": [AGENT("idle")]})
        self.assertEqual(self.wait(), "report done fix-a")  # `job finish` refuses it and says why

    def test_the_pm_sends_its_own_report_and_the_orchestrators_wait_leaves_it(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        self.pm_job("fix-a", 2, "type: done\nseq: 2\n---\n## Summary\nfixed\n")
        self.fake({"agent get": [AGENT("idle")] * 5})
        # the orchestrator's own wait looks only for what the PM cannot say
        self.assertIsNone(oke.wait_loop("pm-toy", None, None, poll=0, max_polls=3, jobs_key="pm-toy",
                                        with_reports=False))
        self.assertNotIn("seen", oke.load_state()["jobs"]["fix-a"])
        # the PM's session sends it, once
        self.assertEqual(oke.report_out("pm-toy", "pm-toy"), ["report done fix-a"])
        self.assertEqual(oke.report_out("pm-toy", "pm-toy"), [])
        mail = oke.take_orch_mail()
        self.assertEqual([(m["from"], m["text"]) for m in mail], [("pm-toy", "report done fix-a")])
        self.assertEqual(oke.take_orch_mail(), [])  # handed out once
        self.assertIsNone(self.wait())  # and nobody hears it twice

    def no_reports_wait(self):
        return oke.wait_loop("pm-toy", None, None, poll=0, max_polls=3, jobs_key="pm-toy", with_reports=False)

    def test_a_report_the_pm_could_not_send_goes_on_from_okes_wait(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        report = os.path.join(self.home, "jobs", "fix-a", "pm", "report.md")
        self.pm_job("fix-a", 2, "type: done\nseq: 2\n---\n## Summary\nfixed\n")
        self.fake({"agent get": [AGENT("idle")] * 5})
        self.assertIsNone(self.no_reports_wait())  # its own session has a moment to send it
        old = time.time() - oke.REPORT_SEND_GRACE - 5
        os.utime(report, (old, old))
        self.assertEqual(self.no_reports_wait(), "report done fix-a")

    def test_a_pm_that_died_right_after_its_report_has_it_passed_on(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        self.pm_job("fix-a", 2, "type: done\nseq: 2\n---\n## Summary\nfixed\n")
        look = oke.look_at
        oke.look_at = lambda agent, folder: "gone"
        try:
            self.assertEqual(self.no_reports_wait(), "report done fix-a")
        finally:
            oke.look_at = look

    def tell(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = oke.main(["job", "tell"] + list(args))
        return code, (json.loads(out.getvalue()) if out.getvalue().strip() else None), err.getvalue()

    def test_a_pm_tells_the_orchestrator_its_report_itself_by_name(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        s["orchestrator"]["session"] = "sid-orch"
        oke.save_state(s)
        self.pm_job("fix-a", 2, "type: done\nseq: 2\n---\n## Summary\nfixed\n")
        rows = oke.runtime_bg.BgRuntime.rows
        oke.runtime_bg.BgRuntime.rows = lambda self: [{"sessionId": "sid-orch", "name": "main wren"}]
        try:
            code, out, _ = self.tell("fix-a")
            self.assertEqual(code, 0)
            self.assertEqual(out, {"to": "main wren", "text": "[fix-a #2] report done fix-a"})
            code, out, _ = self.tell("fix-a")  # once per report
            self.assertEqual(out["text"], None)
        finally:
            oke.runtime_bg.BgRuntime.rows = rows
        self.assertEqual(oke.take_orch_mail(), [])  # told directly: no mail
        self.assertEqual(oke.report_out("pm-toy", "pm-toy"), [])  # and the turn's end sends nothing

    def test_an_orchestrator_with_no_name_gets_the_report_as_mail(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        self.pm_job("fix-a", 2, "type: blocked\nseq: 2\n---\n## Summary\nno access\n")
        code, out, _ = self.tell("fix-a")
        self.assertEqual((code, out), (0, {"sent": "mail"}))
        self.assertEqual([m["text"] for m in oke.take_orch_mail()], ["report blocked fix-a"])

    def test_a_question_the_user_could_not_read_is_not_told(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        self.pm_job("fix-a", 2, "type: question\nseq: 2\n---\n## Summary\nwhich?\n")
        code, out, err = self.tell("fix-a")
        self.assertEqual((code, out), (1, None))
        self.assertIn("cannot go to the user", err)
        self.assertEqual(oke.take_orch_mail(), [])

    def told_line(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        s["orchestrator"]["session"] = "sid-orch"
        oke.save_state(s)
        self.pm_job("fix-a", 2, "type: done\nseq: 2\n---\n## Summary\nfixed\n")
        rows = oke.runtime_bg.BgRuntime.rows
        oke.runtime_bg.BgRuntime.rows = lambda self: [{"sessionId": "sid-orch", "name": "main wren"}]
        try:
            return self.tell("fix-a")
        finally:
            oke.runtime_bg.BgRuntime.rows = rows

    def test_a_sent_line_is_never_mailed(self):
        self.told_line()
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["told"]["seq"], 2)
        self.tell("fix-a", "--sent", "2")
        self.assertNotIn("told", oke.load_state()["jobs"]["fix-a"])
        self.assertEqual(oke.flush_told("pm-toy", "its turn ended"), 0)
        self.assertEqual(oke.take_orch_mail(), [])

    def test_a_line_never_sent_is_mailed_and_logged(self):
        self.told_line()
        self.assertEqual(oke.flush_told("pm-toy", "it died"), 1)
        self.assertEqual([m["text"] for m in oke.take_orch_mail()], ["[fix-a #2] report done fix-a"])
        self.assertIn("noack", [e["kind"] for e in oke.read_feedback()])
        self.assertEqual(oke.flush_told("pm-toy", "it died"), 0)  # once

    def test_a_line_the_pm_never_sent_goes_as_mail(self):
        code, out, _ = self.tell("fix-a", "--mail-text", "[fix-a #2] report done fix-a")
        self.assertEqual(out, {"sent": "mail"})
        self.assertEqual([m["text"] for m in oke.take_orch_mail()], ["[fix-a #2] report done fix-a"])

    def test_tell_needs_a_final_report_of_the_current_seq(self):
        self.pm_job("fix-a", 2, WAITING(2, None))
        code, out, err = self.tell("fix-a")
        self.assertEqual(code, 1)
        self.assertIn("no final report", err)

    def test_the_board_shows_a_jobs_subagents_running_and_the_newest_one_ended(self):
        # seen live: a crash-killed worker kept its job red on the board while a newer one worked
        self.subagent("old111111", ended=True, at=1)
        self.subagent("new222222", ended=True, at=2)
        self.subagent("rev444444", "oke:reviewer", at=4)
        nodes = oke.board_tree(oke.load_state(), [])[0]["jobs"][0]["agents"]
        self.assertEqual(dict((n["agent"], (n["role"], n["status"])) for n in nodes), {
            "fix-a-worker-new222": ("worker", "off"), "fix-a-reviewer-rev444": ("reviewer", "working")})
        self.subagent("live33333", at=3)  # a newer one runs: the ended ones are history
        nodes = oke.board_tree(oke.load_state(), [])[0]["jobs"][0]["agents"]
        self.assertEqual(dict((n["agent"], n["status"]) for n in nodes),
                         {"fix-a-worker-live33": "working", "fix-a-reviewer-rev444": "working"})
        oke.end_subagents("pm-toy")
        nodes = oke.board_tree(oke.load_state(), [])[0]["jobs"][0]["agents"]
        self.assertEqual(dict((n["agent"], n["status"]) for n in nodes),
                         {"fix-a-worker-live33": "off", "fix-a-reviewer-rev444": "off"})

class TestQuestionForm(FlowWait):
    def q(self, body):
        return self.put(os.path.join(self.path("q"), "report.md"), QUESTION(1, body))

    def test_the_form_is_job_decide_and_options_with_what_happens(self):
        self.assertIsNone(oke.question_problem(self.q(GOOD_Q)))
        two = GOOD_Q + NL + NL + NL.join(["job: and a times button", "decide: where it goes", "options:",
                                         "- left: next to plus", "- right: next to minus"])
        self.assertIsNone(oke.question_problem(self.q(two)))
        self.assertEqual(len(oke.parse_questions(oke.text_section(oke.report_body(self.q(two)), "Questions"))), 2)

    def test_each_gap_is_named(self):
        self.assertIn("holds no question", oke.question_problem(self.q("which sign do you want?")))
        no_decide = NL.join(["job: add a subtract button", "options:", "- minus: -", "- word: sub"])
        self.assertIn("question 1 lacks a `decide:` line", oke.question_problem(self.q(no_decide)))
        one = NL.join(["job: add a subtract button", "decide: which sign", "options:", "- minus: shows -"])
        self.assertIn("lacks 2 or more options", oke.question_problem(self.q(one)))
        no_effect = NL.join(["job: x", "decide: which sign", "options:", "- minus", "- word"])
        self.assertIn("2 or more options", oke.question_problem(self.q(no_effect)))  # what happens is part of it
        five = NL.join(["job: x", "decide: y", "options:"] + ["- o%d: e%d" % (i, i) for i in range(5)])
        self.assertIn("more than 4 options", oke.question_problem(self.q(five)))
        no_job = NL.join(["job:", "decide: y", "options:", "- a: b", "- c: d"])
        self.assertIn("the user's words after `job:`", oke.question_problem(self.q(no_job)))

    def test_a_question_out_of_form_goes_back_to_the_pm_not_to_the_user(self):
        self.pm_job("fix-a", 2, QUESTION(2, "blue or red?"))
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())  # OKe sends it back to the PM itself
        out = [t for t in self.texts("pm-toy") if "rewrite" in t][-1]
        self.assertIn("its Questions section holds no question", out)
        self.assertIsNone(oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"]))
        self.pm_job("fix-a", 2, QUESTION(2, GOOD_Q))
        self.assertEqual(self.wait(), "report question fix-a")
        self.assertEqual(oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"])["kind"], "question")


class TestAnswerPending(S3Base):
    def test_a_done_report_of_an_answered_job_is_an_answer_item(self):
        self.job("look", "planning")
        self.assertEqual(self.cli("job", "answer", "look"), 0, self.err)
        self.pm_job("look", 1, REPORT("done", 1))
        item = oke.pending_item("look", oke.load_state()["jobs"]["look"])
        self.assertEqual(item["kind"], "answer")
        self.assertIn("nothing changes", item["text"])
        self.assertIn("`job finish look`", item["text"])
        self.assertEqual(oke.PENDING_RANKS["answer"], oke.PENDING_RANKS["report_done"])

    def test_a_plan_report_of_a_job_still_planning_is_no_answer(self):
        self.job("fix", "planning")
        self.pm_job("fix", 1, REPORT("done", 1))
        s = oke.load_state()
        s["jobs"]['fix']["seen"] = "done:1"  # the wait looked at it and could not move it on
        oke.save_state(s)
        self.assertEqual(oke.pending_item("fix", oke.load_state()["jobs"]["fix"])["kind"], "report_done")


class TestBoardWords(S3Base):
    def intake(self, job, words):
        self.put(os.path.join(self.home, "jobs", job, "intake.md"),
                 u"job: %s\n---\n## Desired result\nx\n## User's words\n%s\n" % (job, words))

    def test_job_step_names_where_a_job_is_and_its_steps(self):
        self.job("fix-a", "planning")
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual(oke.job_step("fix-a", info, {}), "planning")
        self.assertEqual(oke.job_steps("planning"), (["plan", "work", "review", "done"], 0))
        self.assertEqual(oke.job_steps("done"), (["plan", "work", "review", "done"], 3))
        self.assertEqual(oke.job_steps("done", answer=True), (["plan", "answer", "done"], 2))
        info = dict(info, phase="working")
        self.assertEqual(oke.job_step("fix-a", info, {"type": "waiting", "on": "fix-a-rv"}), "reviewing")
        self.assertEqual(oke.job_steps("reviewing")[1], 2)
        self.assertEqual(oke.job_step("fix-a", info, {"type": "waiting", "on": "fix-a-w1"}), "working")
        self.assertEqual(oke.job_step("fix-a", dict(info, answer=True), {}), "answering")
        self.assertEqual(oke.job_steps("answering"), (["plan", "answer", "done"], 1))
        self.intake("fix-a", "x y")
        self.assertEqual(oke.job_summary(os.path.join(self.home, "jobs", "fix-a")), "x")

    def test_the_board_leads_with_what_waits_then_a_card_per_job(self):
        self.job("fix-a", "working")
        self.intake("fix-a", u"add a subtract button to the calculator " + u"and more " * 20)
        tree = [{"name": "toy", "key": "toy", "pm": None, "jobs": [
            {"job": "fix-a", "phase": "working", "agents": [], "pending": "question",
             "words": oke.users_words(os.path.join(self.home, "jobs", "fix-a")), "step": "working",
             "summary": "a subtract button", "steps": ["plan", "work", "review"], "at": 1,
             "path": "c:/x"}]}]
        lines = [t for _, t in oke.board_lines(tree)]
        self.assertEqual(lines[0], u"To do for you: 1 question")
        self.assertEqual(lines[1], "PM toy")
        self.assertEqual(lines[2], "job fix-a: working, waiting for your answer to a question")
        self.assertEqual(lines[3], "a subtract button")
        self.assertTrue(lines[4].startswith(oke.SAID + "add a subtract button"), lines[4])
        self.assertTrue(lines[4].endswith(u"…"), lines[4])
        self.assertLessEqual(len(lines[4][len(oke.SAID):].split(u"…")[0]), oke.WORDS_SHORT)
        self.assertEqual(lines[5], u"plan › [work] › review")
        self.assertEqual(lines[6:], [oke.FULL_HINT])  # something was cut: one hint names --full
        full = [t for _, t in oke.board_lines(tree, full=True)]
        self.assertIn("at c:/x", full)
        self.assertTrue(any(t.startswith(oke.SAID + "add a subtract button") and u"\u2026" not in t for t in full))
        self.assertNotIn(oke.FULL_HINT, full)
        nothing_cut = [t for _, t in oke.board_lines([])]
        self.assertNotIn(oke.FULL_HINT, nothing_cut)


class TestPlanned(S3Base):
    def test_planned_on_auto_moves_planning_to_working_and_writes_no_report(self):
        self.job("fix-a", "planning")
        self.pm_job("fix-a", 1)
        self.assertEqual(self.cli("job", "auto", "fix-a"), 0, self.err)
        lines = [u"path: " + self.repo.replace("\\", "/"), "---", "## Approach", "size: normal - one change",
                 "## Check command", "`true`", "## Acceptance criteria", "1. it works",
                 "## Questions for the user", "none", ""]
        self.put(os.path.join(self.home, "jobs", "fix-a", "plan.md"), "\n".join(lines))
        self.assertEqual(self.cli("job", "planned", "fix-a"), 0, self.err)
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual((info["phase"], info["size"]), ("working", "normal"))
        self.assertEqual(json.loads(self.out.strip().splitlines()[-1]),
                         {"job": "fix-a", "phase": "working", "size": "normal"})
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-a"), "report.md")))

    def test_the_approval_phase_is_gone(self):
        self.assertNotIn("awaiting_approval", oke.PHASES)
        self.assertEqual(oke.OLD_PHASES["awaiting_approval"], "planning")

    def test_peer_hold_unhold_and_split_are_unknown(self):
        self.job("fix-a", "working")
        self.assertNotEqual(self.cli("peer", "ask", "fix-a", "x"), 0)
        for action in ("hold", "unhold"):
            self.assertNotEqual(self.cli("job", action, "fix-a"), 0, action)
        self.assertNotEqual(self.cli("job", "split", "fix-a", "fix-b", "--path", self.repo), 0)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")

    def test_the_orchestrator_cancels_a_working_job(self):
        self.job("fix-a", "working")
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "failed")


class TestReviewRound1(S3Base):
    def plan(self, job, check):
        self.put(os.path.join(self.home, "jobs", job, "plan.md"),
                 u"job: %s\n---\n## Acceptance criteria\n1. x\n## Check command\n%s\n" % (job, check))

    def test_no_worktree_before_the_plan_or_for_an_answer(self):
        self.job("fix-a", "planning")
        self.assertEqual(self.cli("worktree", "fix-a"), 1)
        self.assertIn("no plan yet", self.err)
        self.job("look", "planning")
        self.assertEqual(self.cli("job", "answer", "look"), 0, self.err)
        self.assertEqual(self.cli("worktree", "look"), 1)
        self.assertIn("is an answer", self.err)

    def test_the_orchestrator_writes_the_shared_wiki_and_a_job_writes_its_lessons(self):
        self.assertEqual(self.cli("wiki", "memory", "add", "--wiki", "shared", "--target", "user",
                                  "--text", "answers in Korean, code comments in English"), 0, self.err)
        self.job("tidy", "planning")
        add = ("wiki", "memory", "add", "--wiki", "shared", "--target", "memory", "--job", "tidy",
               "--text", "deploys go through the release pipeline only")
        self.assertEqual(self.cli("job", "answer", "tidy"), 0, self.err)
        self.assertEqual(self.cli(*add), 0, self.err)
        self.assertEqual(self.cli("job", "phase", "tidy", "done"), 0, self.err)  # no wiki line asked for

    def test_an_answer_goes_back_to_a_plan_while_it_plans(self):
        self.job("look", "planning")
        self.assertEqual(self.cli("job", "answer", "look"), 0, self.err)
        self.assertEqual(self.cli("job", "answer", "look", "--undo"), 0, self.err)
        self.assertEqual(json.loads(self.out), {"job": "look", "answer": False})
        self.assertFalse(oke.is_answer(oke.load_state()["jobs"]["look"]))
        self.assertEqual(self.cli("job", "answer", "look", "--undo"), 0, self.err)  # again: no change
        self.assertTrue(json.loads(self.out)["unchanged"])
        self.planned("look")
        self.assertEqual(self.cli("job", "phase", "look", "working"), 0, self.err)
        st = oke.load_state()
        st["jobs"]["look"]["answer"] = True  # past planning an answer stays one
        oke.save_state(st)
        self.assertEqual(self.cli("job", "answer", "look", "--undo"), 1)


class TestOlderInstructions(S3Base):
    def test_research_on_job_new_is_ignored_and_working_says_what_to_do(self):
        self.job("fix-a", "working")
        pm = oke.load_state()["jobs"]["fix-a"]["pm"]
        self.assertEqual(self.cli("job", "new", "look", "--pm", pm, "--research"), 0, self.err)
        self.assertIn("job answer", json.loads(self.out)["note"])
        self.assertFalse(oke.is_answer(oke.load_state()["jobs"]["look"]))
        self.assertEqual(self.cli("job", "phase", "look", "working"), 1)  # the older flow's next step
        self.assertIn("allowed only from planning", self.err)
        with redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(oke.main(["job", "new", "--help"]), 0)
        self.assertNotIn("--research", shown.getvalue())  # hidden from help


class TestLenientForms(S3Base):
    def q(self, body):
        return self.put(os.path.join(self.path("q"), "report.md"), QUESTION(1, body))

    def test_questions_may_be_marked_up(self):
        for body in (NL.join(["- job: add a button", "- decide: which sign", "- options:", "  - minus: shows -",
                              "  - word: shows sub"]),
                     NL.join(["**job:** add a button", "**decide:** which sign", "**options:**",
                              "- **minus**: shows -", "- **word**: shows sub"]),
                     NL.join(["1. job: add a button", "   decide: which sign", "   options:", "   1. minus: shows -",
                              "   2. word: shows sub"]),
                     NL.join(["`job:` add a button", "`decide:` which sign", "`options:`", "* minus: shows -",
                              "* word: shows sub"])):
            self.assertIsNone(oke.question_problem(self.q(body)), body)
            q = oke.parse_questions(oke.text_section(oke.report_body(self.q(body)), "Questions"))
            self.assertEqual((q[0]["job"], q[0]["decide"], q[0]["options"][0]),
                             ("add a button", "which sign", ("minus", "shows -")), body)

    def test_the_hint_shows_the_form(self):
        why = oke.question_problem(self.q("blue?"))
        self.assertIn("`job: <the user's own words for the job, short>` / `decide:", why)
        self.assertIn("`- <option>: <what happens if the user picks it>`", why)

class TestWarnings(FlowWait):
    def rewrite(self, text):
        report = self.put(os.path.join(self.home, "jobs", "fix-a", "pm", "report.md"), text)
        os.utime(report, (time.time() + 5, time.time() + 5))

    def test_a_valid_wait_after_two_warnings_is_not_silent(self):
        self.pm_job("fix-a", 2, WAITING(1, "work subagent a1"))  # no report for seq 2
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())  # OKe nudged the PM itself
        take_nudge(self)
        self.assertEqual(self.wait(), "idle_no_report again fix-a")
        self.assertEqual(oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"])["kind"], "silent")
        self.rewrite(WAITING(2, "work subagent a1"))  # the PM wrote a right report at last
        self.assertIsNone(oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"]))
        self.assertIsNone(self.wait())

    def test_a_bad_report_rewritten_bad_stays_counted(self):
        self.pm_job("fix-a", 2, "type: oops\nseq: 2\n---\n")
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())  # OKe told the PM what to rewrite
        take_nudge(self)
        self.rewrite("type: what\nseq: 2\n---\n")
        self.assertTrue(self.wait().startswith("bad_report again fix-a"))


class TestNoteThenReport(FlowWait):
    """A note makes the PM's next report at the same seq count as new (the orchestrator waits on it)."""

    def noted(self, answer=False):
        self.pm_job("fix-a", 2, "type: done\nseq: 2\n---\nSummary: ok\n")
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="planning" if answer else "working", size="small", seen="done:2", answer=bool(answer))
        oke.save_state(s)
        report = os.path.join(self.home, "jobs", "fix-a", "pm", "report.md")
        os.utime(report, (time.time() - 100, time.time() - 100))
        self.assertEqual(self.cli("job", "note", "fix-a", "--text", "also the docs"), 0, self.err)
        self.fake({"agent get": [AGENT("idle")]})
        return report

    def check(self, answer):
        report = self.noted(answer)
        self.assertNotIn("seen", oke.load_state()["jobs"]["fix-a"])
        self.assertIsNone(self.wait())  # the old report is not the answer to the user's words
        self.put(report, "type: done\nseq: 2\n---\nSummary: ok and docs\n")
        got = self.wait()
        self.assertTrue(got.startswith("finished fix-a") if answer else got == "report done fix-a", got)

    def test_a_done_report_rewritten_at_the_same_seq_after_a_note_comes_through(self):
        self.check(False)

    def test_an_answer_job_finishes_on_its_new_report_after_a_note(self):
        self.check(True)

    def test_the_pending_key_of_a_done_report_changes_with_a_note(self):
        report = self.noted()
        self.put(report, "type: done\nseq: 2\n---\nSummary: ok and docs\n")
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertIn(":n", oke.pending_item("fix-a", info)["key"])


class TestReviewRound2(S3Base):
    def plan(self, job, check, criteria=u"1. x\n"):
        self.put(os.path.join(self.home, "jobs", job, "plan.md"),
                 u"job: %s\n---\n## Acceptance criteria\n%s## Check command\n%s\n" % (job, criteria, check))

    def test_question_options_count_only_under_options(self):
        body = NL.join(["job: add a button", "- context: the old one is gone", "- note: users asked",
                        "decide: which sign", "options:", "- minus: shows -"])
        why = oke.question_problem(self.put(self.path("q/report.md"), QUESTION(1, body)))
        self.assertIn("question 1 lacks 2 or more options", why)
        q = oke.parse_questions(NL.join([body, "- word: shows sub", "job: second", "- aside: x"]))
        self.assertEqual([len(x["options"]) for x in q], [2, 0])


class TestNote(S3Base):
    def intake_text(self, job):
        with io.open(os.path.join(self.home, "jobs", job, "intake.md"), encoding="utf-8") as f:
            return f.read()

    def test_a_note_is_appended_to_the_intake(self):
        self.job("fix-a", "working")
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"), "## User's words\nfix it\n")
        self.assertEqual(self.cli("job", "note", "fix-a", "--text", "also the docs"), 0, self.err)
        text = self.intake_text("fix-a")
        self.assertRegex(text, r"## User's words \(direct, \d{4}-\d\d-\d\d \d\d:\d\d\)\nalso the docs")
        self.assertEqual(oke.users_words(os.path.join(self.home, "jobs", "fix-a")), "fix it")
        self.assertTrue(oke.load_state()["jobs"]["fix-a"]["note_at"])

    def test_a_note_without_words_is_refused(self):
        self.job("fix-a", "working")
        self.assertNotEqual(self.cli("job", "note", "fix-a", "--text", "  "), 0)
        self.assertNotIn("note_at", oke.load_state()["jobs"]["fix-a"])

    def test_a_note_adds_the_next_acceptance_criterion(self):
        self.job("fix-a", "working")
        plan = os.path.join(self.home, "jobs", "fix-a", "plan.md")
        self.put(plan, "## Approach\nsize: normal\n## Acceptance criteria\n1. a\n2. b\n## Questions\nnone\n")
        self.assertEqual(self.cli("job", "note", "fix-a", "--text", "keep the old flag\nmore"), 0, self.err)
        with io.open(plan, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("2. b\n3. keep the old flag\n\n## Questions", text)
        self.assertEqual(oke.plan_criteria("fix-a"), [1, 2, 3])

    def test_a_note_reopens_a_done_job_and_refuses_a_failed_one(self):
        self.job("fix-a", "working")
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "done"
        oke.save_state(s)
        self.assertEqual(self.cli("job", "note", "fix-a", "--text", "one more thing"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "failed"
        oke.save_state(s)
        self.assertNotEqual(self.cli("job", "note", "fix-a", "--text", "again"), 0)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "failed")

    def test_a_note_shows_once_as_a_pending_item(self):
        self.job("fix-a", "working")
        self.pm_job("fix-a", 1)
        self.assertEqual(self.cli("job", "note", "fix-a", "--text", "hello"), 0, self.err)
        item = oke.pending_items("fix-a", oke.load_state()["jobs"]["fix-a"])[0]
        self.assertEqual((item["kind"], item["rank"]), ("note", 1))
        self.assertIn("intake.md", item["text"])
        self.assertEqual(self.cli("pending", "--full"), 0)
        self.assertEqual(oke.pending_items("fix-a", oke.load_state()["jobs"]["fix-a"]), [])
        self.assertEqual(self.cli("job", "note", "fix-a", "--text", "again"), 0, self.err)
        self.assertEqual(oke.pending_items("fix-a", oke.load_state()["jobs"]["fix-a"])[0]["kind"], "note")

    def noted_after_done_report(self, review=True):
        self.job("fix-a", "reviewing")
        folder = self.pm_job("fix-a", 1, "type: done\nseq: 1\n---\nSummary: ok\n")
        if review:
            self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"),
                     "type: done\nseq: 1\n---\nverdict: pass\n")
        past = time.time() - 100
        for path in (os.path.join(folder, "report.md"),
                     os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md")):
            if os.path.exists(path):
                os.utime(path, (past, past))
        self.assertEqual(self.cli("job", "note", "fix-a", "--text", "also the docs"), 0, self.err)
        return folder

    def test_a_note_after_the_done_report_keeps_the_job_from_finishing(self):
        folder = self.noted_after_done_report()
        self.assertNotEqual(self.cli("job", "finish", "fix-a"), 0)
        self.assertIn("added words", self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "reviewing")
        # the old report is not a pending done: the PM writes a new one
        kinds = [i["kind"] for i in oke.pending_items("fix-a", oke.load_state()["jobs"]["fix-a"])]
        self.assertEqual(kinds, ["note"])
        self.put(os.path.join(folder, "report.md"), "type: done\nseq: 1\n---\nSummary: ok and docs\n")
        kinds = [i["kind"] for i in oke.pending_items("fix-a", oke.load_state()["jobs"]["fix-a"])]
        self.assertEqual(kinds, ["note", "report_done"])  # together, the note hides nothing

    def test_a_review_that_passed_before_the_note_does_not_count(self):
        self.noted_after_done_report()
        self.assertIn("after its last review passed", oke.review_block("fix-a"))
        rv = os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md")
        self.put(rv, "type: done\nseq: 2\n---\nverdict: pass\n")
        self.assertIsNone(oke.review_block("fix-a"))


if __name__ == "__main__":
    unittest.main()
