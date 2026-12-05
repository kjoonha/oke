# -*- coding: utf-8 -*-
"""Routine steps OKe runs in one command: the orchestrator's hand-off (`job give`), finishing (`job finish`), its plan
check (`job planned`), its review assignment (`job reviewer`), a new job with its intake, mail that
carries the files it names, and the nudges a wait sends itself."""
import io
import json
import os
import re
import unittest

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

    def test_an_answer_needs_its_text(self):
        self.job("fix-b", "intake")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer"]), 1)
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md")))

    def test_a_kind_the_phase_does_not_take_writes_nothing(self):
        # the assignment was written before the send refused it: seq+1 sat there, unsent
        self.job("fix-b", "working")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "design", "--text", "use tabs"]), 1)
        self.assertIn("nothing written", self.err)
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md")))

class TestDesign(FewerTurnsBase):
    def design(self, job):
        return self.put(os.path.join(self.home, "jobs", job, "design.md"), u"## What the user gets\nhello\n")

    def test_the_orchestrator_asks_the_pm_about_the_design_in_intake(self):
        self.job("fix-b", "intake")
        self.design("fix-b")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "design", "--text", "Review design.md"]), 0,
                         self.err)
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual(info["phase"], "intake")
        text = self.assignment_of("fix-b")
        self.assertIn("kind: design", text)
        self.assertIn("design: ", text)
        self.assertTrue(any("Job fix-b: assignment updated (seq 1)" in t for t in self.texts("pm-toy")))
        self.assertEqual(oke.job_step("fix-b", info, {}), "design")
        # the PM's done report comes back as the design reply, never as a finished job
        self.put(os.path.join(oke.pm_job_dir("fix-b"), "report.md"),
                 "agent: pm-toy\nrole: pm\njob: fix-b\nseq: 1\ntype: done\n---\n## Summary\nfine\nsize: small\n")
        item = oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"])
        self.assertEqual(item["kind"], "design_reply")

    def test_a_plan_kind_in_intake_still_needs_planning_first(self):
        self.job("fix-b", "intake")
        self.pm_job("fix-b", 1, sent=False)
        self.put(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md"),
                 "agent: pm-toy\nrole: pm\njob: fix-b\nseq: 1\n---\n## Instruction\nkind: plan\n")
        self.assertEqual(self.cli("send", "pm-toy", "--job", "fix-b", "Job fix-b: assignment updated (seq 1)"), 1)

    def test_design_approval_gives_the_plan_and_remembers_show_plan(self):
        self.job("fix-b", "intake")
        self.assertEqual(self.cli("job", "design", "fix-b"), 1)  # no design.md yet
        self.design("fix-b")
        self.assertEqual(self.cli("job", "design", "fix-b"), 0, self.err)
        item = oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"])
        self.assertEqual(item["kind"], "design")
        self.assertEqual(self.cli("job", "approve", "fix-b", "--later"), 0, self.err)
        self.assertIsNone(oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"]))  # asked when brought up
        given = []
        was = oke.give_job
        self.addCleanup(setattr, oke, "give_job", was)
        oke.give_job = lambda job, kind, text: given.append((job, kind, text)) or 0
        self.assertEqual(self.cli("job", "approve", "fix-b", "--show-plan", "--text", "keep it short"), 0, self.err)
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual((info.get("design_waits"), info.get("design_later"), info.get("show_plan")),
                         (None, None, True))
        self.assertEqual(given[0][:2], ("fix-b", "plan"))
        self.assertIn("approved the design", given[0][2])
        self.assertIn("reviews the plan", given[0][2])
        self.assertIn("keep it short", given[0][2])
        self.assertEqual(self.cli("job", "approve", "fix-b"), 1)  # nothing waits any more

    def test_a_design_sent_back_for_review_waits_no_more_and_its_reply_shows_once(self):
        self.job("fix-b", "intake")
        self.design("fix-b")
        self.assertEqual(self.cli("job", "design", "fix-b"), 0, self.err)
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "design", "--text", "Review it again"]), 0,
                         self.err)
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertIsNone(info.get("design_waits"))
        self.put(os.path.join(oke.pm_job_dir("fix-b"), "report.md"),
                 "agent: pm-toy\nrole: pm\njob: fix-b\nseq: 1\ntype: done\n---\n## Summary\nfine\nsize: normal\n")
        self.assertEqual(oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"])["kind"], "design_reply")
        self.assertEqual(self.cli("pending", "--full"), 0, self.err)
        self.assertIn("design_reply", self.out)
        self.assertIsNone(oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"]))  # shown once
        # the PM may ask a question in intake: the orchestrator answers it
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer", "--text", "the repo is ~/x"]), 0,
                         self.err)

    def test_a_job_from_before_designs_keeps_its_plan_approval(self):
        self.job("fix-b", "planning")
        self.pm_job("fix-b", 1)
        self.put(os.path.join(self.home, "jobs", "fix-b", "plan.md"),
                 "job: fix-b\npath: %s\n---\n## Approach\nsize: normal - x\n## Workspace\nin place\n## Steps\n1. a\n"
                 "## Acceptance criteria\n1. b\n## Questions for the user\nnone\n" % self.repo.replace("\\", "/"))
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        self.assertEqual(json.loads(self.out).get("waits"), "approval")

    def test_a_design_on_auto_note(self):
        self.job("fix-b", "intake")
        self.design("fix-b")
        self.assertEqual(self.cli("job", "design", "fix-b"), 0, self.err)
        self.assertEqual(self.cli("job", "auto", "fix-b"), 0, self.err)
        self.assertIn("design waits", self.out)


class TestFinish(FewerTurnsBase):
    def test_finish_of_a_code_job_waits_for_the_handover(self):
        self.verified("fix-a")
        with io.open(os.path.join(self.repo, "change.txt"), "w", encoding="utf-8") as f:
            f.write(u"the job's change, not committed")
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 0, self.err)
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual((info["phase"], info["handover"]), ("done", "waiting"))
        out = json.loads(self.out.strip().splitlines()[-1])
        keys = [c["key"] for c in out["handover"]["choices"]]
        self.assertEqual(keys, ["revise", "commit", "commit-push", "later"])  # in place
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "later"]), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["handover"], "later")

    def test_a_waiting_handover_stays_in_the_queue(self):
        self.verified("fix-a")
        self.as_orchestrator(["job", "finish", "fix-a"])
        item = oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"])
        self.assertEqual(item["kind"], "handover")
        self.as_orchestrator(["job", "handover", "fix-a", "later"])
        self.assertIsNone(oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"]))

    def test_a_chosen_commit_opens_the_job_for_its_pm_then_finish_archives(self):
        self.verified("fix-a")
        with io.open(os.path.join(self.repo, "change.txt"), "w", encoding="utf-8") as f:
            f.write(u"the job's change")
        self.as_orchestrator(["job", "finish", "fix-a"])
        given = []
        was = oke.give_job
        self.addCleanup(setattr, oke, "give_job", was)
        oke.give_job = lambda job, kind, text: given.append((job, kind, text)) or 0
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "commit"]), 0, self.err)
        self.assertEqual((given[0][0], given[0][1]), ("fix-a", "answer"))
        self.assertIn("commit only the job's files", given[0][2])
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 0, self.err)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])  # delivered: archived

    def test_a_job_outside_git_is_archived_at_once(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["git_key"] = None
        oke.save_state(s)
        self.verified("fix-a")
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 0, self.err)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])

    def test_finish_stops_when_done_is_refused(self):
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 1)  # no passing review
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")


class TestPlanned(FewerTurnsBase):
    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "planning")
        self.pm_job("fix-b", 1)

    def test_a_good_plan_records_path_and_size_and_starts_the_work_on_auto(self):
        self.assertEqual(self.cli("job", "auto", "fix-b"), 0, self.err)
        self.plan("fix-b")
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["job"], out["phase"], out["size"]), ("fix-b", "working", "small"))
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual((info["phase"], info["size"]), ("working", "small"))
        self.assertTrue(info["worked"])
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "report.md")))  # no PM report

    def test_a_plan_goes_to_work_unless_the_user_asked_to_see_it(self):
        self.put(os.path.join(self.home, "jobs", "fix-b", "design.md"), u"## What the user gets\nhello\n")
        self.plan("fix-b")
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual(out["phase"], "working")
        self.assertNotIn("plan_waits", oke.load_state()["jobs"]["fix-b"])

    def test_a_plan_the_user_asked_to_see_waits_for_the_users_approval_then_goes_to_work(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-b"]["show_plan"] = True
            oke.save_state(st)
        self.plan("fix-b")
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["phase"], out["waits"]), ("planning", "approval"))
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual(info["phase"], "planning")
        self.assertNotEqual((oke.pending_item("fix-b", info) or {}).get("kind"), "plan")  # not before the PM's report
        self.assertEqual(self.cli("job", "work", "fix-b"), 1)  # no worker before the approval
        self.assertIn("approval", self.err)
        self.put(os.path.join(oke.pm_job_dir("fix-b"), "report.md"),
                 "agent: pm-toy\nrole: pm\njob: fix-b\nseq: 1\ntype: done\n---\n## Summary\nthe plan\n")
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-b"]["sent_seq"] = 1
            oke.save_state(st)
        item = oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"])
        self.assertEqual(item["kind"], "plan")
        self.assertEqual(self.cli("job", "approve", "fix-b", "--later"), 0, self.err)
        self.assertIsNone(oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"]))  # asked when brought up
        given = []
        was = oke.give_job
        self.addCleanup(setattr, oke, "give_job", was)
        oke.give_job = lambda job, kind, text: given.append((job, kind, text)) or 0
        self.assertEqual(self.cli("job", "approve", "fix-b", "--text", "keep it short"), 0, self.err)
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual((info["phase"], info.get("plan_waits")), ("working", None))
        self.assertEqual(given[0][:2], ("fix-b", "answer"))
        self.assertIn("approved the plan", given[0][2])
        self.assertIn("keep it short", given[0][2])
        self.assertNotEqual((oke.pending_item("fix-b", info) or {}).get("kind"), "plan")
        self.assertEqual(self.cli("job", "approve", "fix-b"), 1)  # nothing waits any more

    def test_what_the_orchestrator_chose_on_auto_shows_with_the_jobs_notes(self):
        self.assertEqual(self.cli("job", "decided", "fix-b", "--text", "tabs or spaces? → spaces"), 0, self.err)
        self.assertEqual(oke.job_flow("fix-b", "working")[1], [["decided", u"tabs or spaces? → spaces", "orchestrator"]])

    def test_open_questions_are_reported_by_the_pm(self):
        self.plan("fix-b", questions=u"- tabs or spaces?")
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        self.assertFalse(json.loads(self.out.strip().splitlines()[-1])["reported"])
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "planning")  # the PM reports the question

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

class TestNewWithIntake(FewerTurnsBase):
    def test_the_job_and_its_intake_in_one_call(self):
        words = u"## User's words\nfix the typo in README.md\n## Desired result\nno typo\n"
        self.assertEqual(self.cli("job", "new", "fix-c", "--repo", self.repo, "--intake", words), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertIn("job_dir", out)
        for gone in ("size_hint", "anchors", "interview", "why"):
            self.assertNotIn(gone, out)
        self.assertNotIn("size_hint", oke.load_state()["jobs"]["fix-c"])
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
        self.assertIn(u"## Test output (the worker's)\n5 tests ok\nexit code: 0", text)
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
        self.job("fix-b", "working")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer", "--text", "Use tabs."]), 0, self.err)
        mail = [t for t in self.texts("pm-toy") if "assignment updated" in t][-1]
        self.assertIn("Re-read ", mail)
        self.assertIn("Its Instruction: kind: answer; Use tabs.", mail)
        self.assertTrue(mail.endswith("Use tabs."), mail)
        self.assertIn("kind: answer", oke.with_files(mail.split(": ", 1)[1]))  # the file still rides too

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
