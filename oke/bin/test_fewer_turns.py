# -*- coding: utf-8 -*-
"""Routine steps OKe runs in one command: the orchestrator's hand-off (`job give`), finishing (`job finish`), its plan
check (`job planned`), its review assignment (`job review`), a new job with its intake, mail that
carries the files it names, and the nudges a wait sends itself."""
import argparse
import contextlib
import io
import json
import os
import unittest

from test_pm_jobs import PmJobBase, REPORT
import team as oke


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


class FewerTurnsBase(PmJobBase):
    def setUp(self):
        PmJobBase.setUp(self)
        was = oke.job_pm_running
        self.addCleanup(setattr, oke, "job_pm_running", was)
        oke.job_pm_running = lambda job, fresh=False, task=None: "alive"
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
        self.assertTrue(any("Job fix-b: assignment updated (seq 1)" in t for t in self.texts("fix-b")))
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
        self.assertTrue(any("Job fix-b: assignment updated (seq 1)" in t for t in self.texts("fix-b")))
        self.assertEqual(oke.job_step("fix-b", info), "design")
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

    def test_design_approval_gives_the_plan_the_user_reviews_next(self):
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
        self.assertEqual(self.cli("job", "approve", "fix-b", "--text", "keep it short"), 0, self.err)
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual((info.get("design_waits"), info.get("design_later")), (None, None))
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
        self.assertEqual(keys, ["revise", "commit", "commit-push", "close", "later"])  # in place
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
        self.assertIn("`Job fix-a: handover: commit`", given[0][2])  # passed on as it is: the worker knows how
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 0, self.err)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])  # delivered: archived

    def test_a_delivery_in_the_users_words_goes_to_the_pm_without_a_reopen(self):
        # seen live: "push it and open a PR" for a job put off, in a repository with no pull requests: the
        # orchestrator reopened the job and it went back to intake
        self.verified("fix-a")
        with io.open(os.path.join(self.repo, "change.txt"), "w", encoding="utf-8") as f:
            f.write(u"the job's change")
        self.as_orchestrator(["job", "finish", "fix-a"])
        self.as_orchestrator(["job", "handover", "fix-a", "later"])
        given = []
        was = oke.give_job
        self.addCleanup(setattr, oke, "give_job", was)
        oke.give_job = lambda job, kind, text: given.append((job, kind, text)) or 0
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "other"]), 1)  # needs the words
        self.assertEqual(given, [])
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "other", "--text", "push the branch"]), 0,
                         self.err)
        self.assertIn("`Job fix-a: handover: other`", given[0][2])
        self.assertIn("The user's words: push the branch", given[0][2])
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "working")  # not back to intake
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "pushit"]), 1)
        # delivered: its PM reports done, and finish archives it (it does not ask the handover again)
        self.assertEqual(self.as_orchestrator(["job", "finish", "fix-a"]), 0, self.err)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])

    def test_close_archives_the_job_and_delivers_nothing(self):
        self.verified("fix-a")
        with io.open(os.path.join(self.repo, "change.txt"), "w", encoding="utf-8") as f:
            f.write(u"the job's change, the user tags and commits it")
        self.as_orchestrator(["job", "finish", "fix-a"])
        given = []
        was = oke.give_job
        self.addCleanup(setattr, oke, "give_job", was)
        oke.give_job = lambda job, kind, text: given.append((job, kind, text)) or 0
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "close"]), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["handover"], out["archived"]), ("close", True))
        self.assertEqual(given, [])  # no worker, nothing delivered
        self.assertNotIn("fix-a", oke.load_state()["jobs"])
        self.assertTrue(os.path.exists(os.path.join(self.repo, "change.txt")))  # the change stays where it is

    def test_a_refused_close_says_why_once(self):
        self.verified("fix-a")
        self.as_orchestrator(["job", "finish", "fix-a"])
        was = oke.archive_job
        self.addCleanup(setattr, oke, "archive_job", was)
        oke.archive_job = lambda job: {"job": job, "error": "the folder is in use"}
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "close"]), 1)
        self.assertEqual(self.err.count("the folder is in use"), 1)
        self.assertEqual(self.err.count("not archived"), 1)
        self.assertIn("fix-a", oke.load_state()["jobs"])

    def test_a_close_that_waits_for_its_pm_asks_nothing_again(self):
        self.verified("fix-a")
        self.as_orchestrator(["job", "finish", "fix-a"])
        was = oke.archive_job
        self.addCleanup(setattr, oke, "archive_job", was)
        oke.archive_job = lambda job: {"job": job, "deferred": True}
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "close"]), 0, self.err)
        self.assertTrue(json.loads(self.out.strip().splitlines()[-1])["archive_deferred"])
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual(info["handover"], "close")
        self.assertFalse([i for i in oke.pending_items("fix-a", info) if i.get("kind") == "handover"])

    def test_close_after_later(self):
        self.verified("fix-a")
        self.as_orchestrator(["job", "finish", "fix-a"])
        self.as_orchestrator(["job", "handover", "fix-a", "later"])
        self.assertEqual(self.as_orchestrator(["job", "handover", "fix-a", "close"]), 0, self.err)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])

    def test_in_place_line_names_what_is_not_the_jobs(self):
        st = {"in_place": True, "uncommitted": False, "changed": [], "others": ["Cellar/paseo/", "bin/paseo"]}
        line = oke.handover_line(st)
        self.assertIn("no job files left to commit", line)
        self.assertIn("not this job's: Cellar/paseo/, bin/paseo", line)
        self.assertNotIn("nothing left", oke.handover_line(dict(st, others=[])))

    def test_status_names_every_name_as_it_is(self):
        odd = u"x -> y.txt" if os.name != "nt" else u"x - y.txt"  # Windows has no ">" in a name
        for name in (u"a b.txt", odd, u"한글.txt"):
            with io.open(os.path.join(self.repo, name), "w", encoding="utf-8") as f:
                f.write(u"x")
        oke.git_out(self.repo, "add", "-A")
        oke.git_out(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "names")
        oke.git_out(self.repo, "mv", "a b.txt", "c d.txt")
        for name in (odd, u"한글.txt"):
            with io.open(os.path.join(self.repo, name), "a", encoding="utf-8") as f:
                f.write(u"y")
        code, names = oke.status_names(self.repo)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(names), sorted([u"c d.txt", odd, u"한글.txt"]))

    def test_a_new_folder_of_the_job_is_not_called_someone_elses(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["review_files"] = ["newdir/a.py"]
        oke.save_state(s)
        os.makedirs(os.path.join(self.repo, "newdir"))
        with io.open(os.path.join(self.repo, "newdir", "a.py"), "w", encoding="utf-8") as f:
            f.write(u"x = 1")
        st = oke.branch_state("fix-a", oke.load_state()["jobs"]["fix-a"])
        self.assertEqual((st["changed"], st["others"]), (["newdir/a.py"], []))

    def test_an_untracked_folder_not_the_jobs_is_named_once(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["review_files"] = ["newdir/a.py"]
        oke.save_state(s)
        for d, n in (("newdir", "a.py"), ("Cellar", "1.txt"), ("Cellar", "2.txt")):
            if not os.path.isdir(os.path.join(self.repo, d)):
                os.makedirs(os.path.join(self.repo, d))
            with io.open(os.path.join(self.repo, d, n), "w", encoding="utf-8") as f:
                f.write(u"x")
        st = oke.branch_state("fix-a", oke.load_state()["jobs"]["fix-a"])
        self.assertEqual(st["others"], ["Cellar/"])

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

    def test_a_plan_on_auto_goes_to_work(self):
        self.assertEqual(self.cli("job", "auto", "fix-b"), 0, self.err)
        self.put(os.path.join(self.home, "jobs", "fix-b", "design.md"), u"## What the user gets\nhello\n")
        self.plan("fix-b")
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual(out["phase"], "working")
        self.assertNotIn("plan_waits", oke.load_state()["jobs"]["fix-b"])

    def test_a_plan_off_auto_waits_for_the_users_approval_then_goes_to_work(self):
        self.put(os.path.join(self.home, "jobs", "fix-b", "design.md"), u"## What the user gets\nhello\n")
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
        self.assertEqual(oke.job_notes("fix-b"), [["decided", u"tabs or spaces? → spaces", "orchestrator"]])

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

    def test_an_intake_given_as_a_path_says_it_takes_the_text(self):
        path = self.put(os.path.join(self.home, "intake.md"), u"## User's words\nhi\n")
        self.assertEqual(self.cli("job", "new", "fix-c", "--repo", self.repo, "--intake", path), 1)
        self.assertIn("not a path", self.err)
        self.assertNotIn("fix-c", oke.load_state()["jobs"])


class TestReopen(FewerTurnsBase):
    """Issue #4: a done job continues through reopen; a done job takes no assignment."""

    def done(self, job, **extra):
        self.job(job, "done")
        s = oke.load_state()
        s["jobs"][job].update(extra)
        oke.save_state(s)

    def test_a_done_job_takes_no_assignment_and_names_reopen(self):
        self.done("fix-b")
        for kind in ("design", "plan", "answer"):
            self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", kind, "--text", "more"]), 1)
            self.assertIn("job reopen fix-b", self.err)
        self.assertFalse(os.path.exists(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md")))
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "done")

    def test_reopen_sends_a_done_job_back_to_intake_and_its_design_reaches_pending(self):
        # its last round's review too: the reopened work is reviewed again
        self.done("fix-b", handover="waiting", approved=True, seen="done:1", plan_waits=1.0, review_round=2,
                  reviewer_prompt="Job fix-b r2: ...", review_seal={"x": "1"}, reviewed={"round": 2, "verdict": "pass"},
                  review_files=["a.py"])
        self.assertEqual(self.cli("job", "reopen", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["phase"], out["dropped_handover"]), ("intake", "waiting"))
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual(info["phase"], "intake")
        self.assertEqual(info["review_files"], ["a.py"])  # an in-place job's, too
        for gone in ("handover", "approved", "plan_waits", "review_round", "reviewer_prompt", "review_seal", "reviewed"):
            self.assertNotIn(gone, info)
        self.put(os.path.join(self.home, "jobs", "fix-b", "design.md"), u"## What the user gets\nmore\n")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "design", "--text", "Review it"]), 0, self.err)
        seq = oke.pm_job_report("fix-b")[0]
        self.put(os.path.join(oke.pm_job_dir("fix-b"), "report.md"),
                 "agent: pm-toy\nrole: pm\njob: fix-b\nseq: %d\ntype: done\n---\n## Summary\nfine\n" % seq)
        item = oke.pending_item("fix-b", oke.load_state()["jobs"]["fix-b"])
        self.assertEqual(item["kind"], "design_reply")

    def test_the_report_from_before_the_reopen_is_not_shown_again_nor_owed(self):
        # review: the old done report came back as report_done; for an answer job OKe finished it again
        self.done("fix-b", answer=True)
        self.pm_job("fix-b", 1, "agent: pm-toy\nrole: pm\njob: fix-b\nseq: 1\ntype: done\n---\n## Summary\nold\n")
        self.plan("fix-b")
        s = oke.load_state()
        s["jobs"]["fix-b"]["seen"] = "done:1"
        oke.save_state(s)
        self.assertEqual(self.cli("job", "reopen", "fix-b"), 0, self.err)
        state = oke.load_state()
        self.assertIsNone(oke.pending_item("fix-b", state["jobs"]["fix-b"]))
        self.assertFalse(oke.owes(state, "fix-b"))
        self.assertEqual(oke.fresh_reports(state, "pm-toy"), [])
        self.assertFalse(oke.is_answer(state["jobs"]["fix-b"]))  # a reopened answer may change things now

    def test_a_job_being_delivered_does_not_reopen(self):
        self.done("fix-b", handover="pr")
        self.assertEqual(self.cli("job", "reopen", "fix-b"), 1)
        self.assertIn("being delivered", self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["handover"], "pr")

    def test_only_a_done_job_reopens(self):
        self.job("fix-b", "working")
        self.assertEqual(self.cli("job", "reopen", "fix-b"), 1)
        self.assertIn("not done", self.err)
        self.job("fix-c", "failed")
        self.assertEqual(self.cli("job", "reopen", "fix-c"), 1)
        self.assertIn("new job", self.err)
        self.assertEqual(self.cli("job", "reopen", "nope"), 1)


class TestReviewer(FewerTurnsBase):
    def reviewer(self, slug, *argv):
        """`job review`'s first half: the round's review assignment (cmd_reviewer)."""
        ap = argparse.ArgumentParser()
        ap.add_argument("--files", nargs="+")
        ns = ap.parse_args(list(argv))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = oke.cmd_reviewer(argparse.Namespace(slug=slug, files=ns.files))
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def test_the_review_assignment_has_the_round_and_the_diff(self):
        self.assertEqual(self.reviewer("fix-a", "--files", "a.txt"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual(out["seq"], 1)
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("role: reviewer", text)
        self.assertIn("diff", text)
        self.assertEqual(oke.read_header(oke.native_path(out["assignment"]))["seq"], 1)

    def new_files_of(self, *files):
        self.assertEqual(self.reviewer("fix-a", *(("--files",) + files if files else ())), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            text = f.read()
        return text.split(u"New files", 1)[1] if u"New files" in text else u""

    def review_text(self, *args):
        self.assertEqual(self.reviewer("fix-a", *args), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            return f.read()

    def test_the_assignment_points_at_the_change_and_copies_none_of_it(self):
        self.put(os.path.join(self.repo, "a.txt"), u"a\n")
        self.git(self.repo, "add", "a.txt")
        self.git(self.repo, "commit", "-q", "-m", "a")
        self.put(os.path.join(self.repo, "a.txt"), u"a changed line\n")
        self.put(os.path.join(self.repo, "n.py"), u"NEW-FILE-BODY = 1\n")
        work = os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md")
        self.put(work, u"type: done\nseq: 1\n---\n## Test output\nTEST-OUTPUT-BODY\nexit code: 0\n")
        text = self.review_text("--files", "a.txt", "n.py")
        self.assertIn(u"diff HEAD -- a.txt n.py` (the job works in place", text)  # the command it runs itself
        self.assertIn(u"- n.py", text)  # a new file, by name
        self.assertIn(work.replace("\\", "/"), text)  # where the worker's Test output is
        for copied in (u"+a changed line", u"NEW-FILE-BODY", u"TEST-OUTPUT-BODY", u"## Diff", u"## New files\n"):
            self.assertNotIn(copied, text)

    def test_the_review_rules_are_read_at_the_base_never_from_the_checkout(self):
        text = u"\n".join(oke.review_pointers("fix-a", self.repo, ["HEAD"], "abc123"))
        self.assertIn(u"show abc123:<file>` for REVIEW.md", text)
        self.assertIn(u"Never read the checkout's own REVIEW.md", text)
        self.assertNotIn(u"Review rules", u"\n".join(oke.review_pointers("fix-a", self.repo, None, "abc123")))

    def test_review_md_is_read_where_the_work_began(self):
        self.put(os.path.join(self.repo, "REVIEW.md"), u"## rules\nOWNER-RULE\n")
        self.put(os.path.join(self.repo, "a.txt"), u"a\n")
        self.git(self.repo, "add", "a.txt", "REVIEW.md")
        self.git(self.repo, "commit", "-q", "-m", "a")
        import subprocess
        began = subprocess.check_output(["git", "-C", self.repo, "rev-parse", "HEAD"]).decode().strip()
        self.assertEqual(self.cli("job", "work", "fix-a"), 0, self.err)  # the work begins: REVIEW.md pinned
        self.put(os.path.join(self.repo, "a.txt"), u"b\n")
        self.git(self.repo, "commit", "-q", "-am", "work")
        text = self.review_text("--files", "a.txt")
        self.assertIn(u"show %s:<file>" % began, text)
        rv = os.path.join(self.home, "jobs", "fix-a", "fix-a-rv")
        self.put(os.path.join(rv, "report.md"), u"type: done\nseq: 1\n---\nverdict: pass\n")
        self.review_text("--files", "a.txt")
        self.assertEqual(oke.read_header(os.path.join(rv, "assignment.md"))["seq"], 2)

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
        self.assertEqual(self.reviewer("fix-a", "--files", "a.txt"), 0, self.err)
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
            self.assertEqual(self.reviewer("fix-a", "--files", "a.txt"), 0, self.err)
            self.assertEqual(json.loads(self.out.strip().splitlines()[-1])["seq"], 1)
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"),
                 u"type: done\nseq: 1\n---\nverdict: changes\n")
        self.assertEqual(self.reviewer("fix-a", "--files", "a.txt"), 0, self.err)
        self.assertEqual(json.loads(self.out.strip().splitlines()[-1])["seq"], 2)

    def test_in_place_file_names_with_spaces_are_quoted(self):
        self.put(os.path.join(self.repo, "my notes.txt"), u"x\n")
        self.assertEqual(self.reviewer("fix-a", "--files", "my notes.txt", "a.txt"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        with io.open(oke.native_path(out["assignment"]), encoding="utf-8") as f:
            self.assertIn(u"diff HEAD -- 'my notes.txt' a.txt`", f.read())

class TestPendingFull(FewerTurnsBase):
    def test_a_question_carries_its_report(self):
        self.job("fix-b", "planning")
        self.pm_job("fix-b", 1, REPORT("question", 1))
        self.assertEqual(self.cli("pending", "--full"), 0, self.err)
        items = json.loads(self.out)["items"]
        item = [i for i in items if i["job"] == "fix-b"][0]
        self.assertIn("## Questions", item["report"])


class TestHandOffMessage(FewerTurnsBase):
    def test_a_short_instruction_rides_in_the_message(self):
        # seen live: typed in by a wait (no files below it), the PM read the assignment again only for its Instruction
        self.job("fix-b", "working")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer", "--text", "Use tabs."]), 0, self.err)
        mail = [t for t in self.texts("fix-b") if "assignment updated" in t][-1]
        self.assertIn("Re-read ", mail)
        self.assertIn("Its Instruction: kind: answer; Use tabs.", mail)
        self.assertTrue(mail.endswith("Use tabs."), mail)

    def test_a_long_instruction_stays_in_the_file(self):
        self.job("fix-b", "working")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        long = u"use tabs " * 80
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "answer", "--text", long]), 0, self.err)
        mail = [t for t in self.texts("fix-b") if "assignment updated" in t][-1]
        self.assertNotIn("Its Instruction", mail)
        self.assertTrue(mail.endswith("assignment.md."), mail)


class TestDoneCard(FewerTurnsBase):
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
        pm = {"todos": [{"content": "write the tests", "status": "in_progress"},
                        {"content": "plan it", "status": "pending"}],
              "board": u"agent: pm\n---\n## Now\n- fix-b: waits on the user's answer\n## Done\nnone\n"}
        self.assertEqual(oke.job_now("fix-a", pm), "write the tests")  # a job PM has one job: its own task
        board = {"board": pm["board"]}
        self.assertEqual(oke.job_now("fix-b", board), u"waits on the user's answer")
        self.assertEqual(oke.job_now("fix-c", None), "")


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
