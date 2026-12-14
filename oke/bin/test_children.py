"""A job's worker and reviewer as subagents of its job PM: `job review`, `job verdict`, `job worked` and the
notes their reports leave on the job's card."""
import io
import json
import os
import shutil

from test_job_pms import JobPmBase
import team as oke


class ChildBase(JobPmBase):
    def setUp(self):
        JobPmBase.setUp(self)
        self.advance("fix-a", "working")
        s = oke.load_state()
        s["jobs"]["fix-a"]["path"] = self.repo
        oke.save_state(s)

    def run_cli(self, *args, **kw):
        stdin = kw.get("stdin")
        was = oke.stdin_text
        if stdin is not None:
            oke.stdin_text = lambda: stdin
        try:
            code = self.cli(*self.by(args))
        finally:
            oke.stdin_text = was
        return code, (json.loads(self.out) if self.out.strip() else None)


class TestReview(ChildBase):
    def change(self, text):
        with io.open(os.path.join(self.repo, "README.md"), "a", encoding="utf-8") as f:
            f.write(text)

    def test_a_pass_lets_the_job_finish(self):
        self.change(u"one more line\n")
        code, out = self.run_cli("job", "review", "fix-a", "--files", "README.md")
        self.assertEqual(code, 0, self.err)
        self.assertEqual(out["round"], 1)
        self.assertIn("oke:reviewer", out["next"])
        self.assertEqual(self.rt.started, [])  # a subagent of its job PM: no session
        with io.open(os.path.join(oke.oke_home(), "jobs", "fix-a", "fix-a-rv", "assignment.md"), encoding="utf-8") as f:
            self.assertNotIn("Review critically", f.read())  # the rules live in one place
        code, out = self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"no findings")
        self.assertEqual(code, 0, self.err)
        self.assertIsNone(oke.review_block("fix-a"))

    def test_rounds_of_changes_end_with_the_pm(self):
        self.change(u"x\n")
        for n in range(oke.REVIEW_ROUNDS):  # one verdict per round: each round its own reviewer
            self.run_cli("job", "review", "fix-a", "--files", "README.md")
            code, out = self.run_cli("job", "verdict", "fix-a", "changes", stdin=u"1. README.md:1 wrong")
        self.assertIn("escalate", out)
        self.assertIn("did not pass", oke.review_block("fix-a"))
        self.run_cli("job", "review", "fix-a", "--files", "README.md")
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        self.assertNotIn("review_changes", oke.load_state()["jobs"]["fix-a"])  # a new cycle counts from 0

    def test_a_steps_pass_is_not_the_jobs(self):
        self.change(u"x\n")
        self.assertEqual(self.run_cli("job", "review", "fix-a", "--files", "README.md", "--step", "two")[0], 1)
        self.run_cli("job", "review", "fix-a", "--files", "README.md", "--step", "1/2")
        with io.open(os.path.join(oke.oke_home(), "jobs", "fix-a", "fix-a-rv", "assignment.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("reviews step 1/2 of the plan only", text)
        self.assertNotIn("review pass`", text)  # a step's pass goes to the worker only
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        self.assertIn("covered step 1/2 only", oke.review_block("fix-a"))
        self.run_cli("job", "review", "fix-a", "--files", "README.md")  # the final review
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        self.assertIsNone(oke.review_block("fix-a"))



class TestCancelledMeanwhile(ChildBase):
    """A cancel lands between the command's first look and its lock: the archived job's folder is not made again."""

    def cancel_at_the_lock(self):
        real = oke.locked

        class cancelling(object):
            def __init__(self, *a, **kw):
                self.lock = real(*a, **kw)

            def __enter__(self):
                self.lock.__enter__()
                s = oke.load_state()
                s["jobs"].pop("fix-a", None)
                oke.save_state(s)
                folder = os.path.join(oke.oke_home(), "jobs", "fix-a")
                if os.path.isdir(folder):
                    shutil.rmtree(folder)  # the archive moved it away

            def __exit__(self, *exc):
                return self.lock.__exit__(*exc)

        oke.locked = cancelling
        self.addCleanup(setattr, oke, "locked", real)

    def test_job_work_says_the_job_is_gone(self):
        self.cancel_at_the_lock()
        self.assertEqual(self.run_cli("job", "work", "fix-a")[0], 1)
        self.assertIn("is gone", self.err)
        self.assertFalse(os.path.isdir(os.path.join(oke.oke_home(), "jobs", "fix-a")))

    def test_job_worked_says_the_job_is_gone(self):
        self.cancel_at_the_lock()
        self.assertEqual(self.run_cli("job", "worked", "fix-a", stdin=u"type: done\n---\nfixed\n")[0], 1)
        self.assertIn("is gone", self.err)
        self.assertFalse(os.path.isdir(os.path.join(oke.oke_home(), "jobs", "fix-a")))


class TestWorked(ChildBase):
    def test_a_report_needs_its_type_and_rule(self):
        self.assertEqual(self.run_cli("job", "worked", "fix-a", stdin=u"all good")[0], 1)
        code, out = self.run_cli("job", "worked", "fix-a", stdin=u"type: done\n---\n## Summary\nfixed\n")
        self.assertEqual(code, 0, self.err)
        with io.open(out["report"], encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("type: done"))

    def child_files(self):
        w, rv = oke.child_folder("fix-a", "worker"), oke.child_folder("fix-a", "reviewer")
        for d in (w, rv):
            if not os.path.isdir(d):
                os.makedirs(d)
        with io.open(os.path.join(w, "report.md"), "w", encoding="utf-8") as f:
            f.write(u"type: done\n---\n## Decision needed\nnone\n## Blocked\nnone\n## To check\n- run it on the real simulator: "
                    u"the test is a mock\n")
        with io.open(os.path.join(rv, "assignment.md"), "w", encoding="utf-8") as f:
            f.write(u"seq: 1\n---\n")  # the round its verdict answers
        with io.open(os.path.join(rv, "report.md"), "w", encoding="utf-8") as f:
            f.write(u"agent: fix-a-rv\n---\nverdict: pass\n1. fine\n## To check\n- the timeout on a slow disk\n")

    def test_the_card_shows_the_workers_and_reviewers_notes_and_the_handover_asks_them(self):
        self.child_files()
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        job = [j for repo in oke.board_tree(oke.load_state(), self.rt.agents()) for j in repo["jobs"]
               if j["job"] == "fix-a"][0]
        self.assertNotIn("flow", job)
        self.assertEqual(job["notes"], [["check", "run it on the real simulator: the test is a mock", "worker"],
                                        ["check", "the timeout on a slow disk", "reviewer"]])
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="done", handover="waiting")
        oke.save_state(s)
        job = [j for repo in oke.board_tree(oke.load_state(), self.rt.agents()) for j in repo["jobs"]
               if j["job"] == "fix-a"][0]
        self.assertEqual(len(job["notes"]), 2)  # a job waiting for its handover keeps them
        notes = oke.handover_choices("fix-a", oke.load_state()["jobs"]["fix-a"])["notes"]
        self.assertEqual(notes[0], {"kind": "check", "text": "run it on the real simulator: the test is a mock"})

    def test_the_same_check_shows_once(self):
        # seen live: the handover popup showed the PM's check and the worker's same check twice
        self.child_files()
        board = os.path.join(oke.pm_job_dir("fix-a"), "board.md")
        if not os.path.isdir(os.path.dirname(board)):
            os.makedirs(os.path.dirname(board))
        with io.open(board, "w", encoding="utf-8") as f:
            f.write(u"## To check\n- Run it on the real  simulator: the test is a mock.\n- the timeout on a slow\n"
                    u"- .\n")
        notes = oke.job_notes("fix-a")
        # the same words once (case, spacing and the end's punctuation aside); a line that only resembles another
        # stays: each source writes its own checks (the PM copies none of its workers' or reviewer's)
        self.assertEqual(notes, [["check", "Run it on the real  simulator: the test is a mock.", "pm"],
                                 ["check", "the timeout on a slow", "pm"],
                                 ["check", "the timeout on a slow disk", "reviewer"]])

    def test_short_or_partly_alike_notes_stay_apart(self):
        notes = []
        for text in (u"Rebuild the docs", u"UI", u"Do not run the migration on prod", u"Run the migration", u"."):
            oke.add_note(notes, ["check", text, "pm"])
        self.assertEqual([n[1] for n in notes], [u"Rebuild the docs", u"UI", u"Do not run the migration on prod",
                                                 u"Run the migration"])

    def test_an_earlier_rounds_verdict_shows_nothing(self):
        self.child_files()
        path = os.path.join(oke.child_folder("fix-a", "reviewer"), "assignment.md")
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(u"seq: 2\n---\n")
        later = os.path.getmtime(path) + 5
        os.utime(path, (later, later))  # the next round's assignment
        self.assertEqual([n[2] for n in oke.job_notes("fix-a")], ["worker"])
