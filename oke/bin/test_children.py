"""A job's worker and reviewer as subagents of its job PM: `job review`, `job verdict`, `job worked` and the
notes their reports leave on the job's card."""
import io
import json
import os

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

    def test_a_pass_holds_only_for_the_change_it_saw(self):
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
        self.change(u"a change after the pass\n")
        self.assertIn("changed after its review passed", oke.review_block("fix-a"))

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

    def test_the_users_own_edit_keeps_an_in_place_pass(self):
        self.change(u"x\n")
        self.run_cli("job", "review", "fix-a", "--files", "README.md")
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        with io.open(os.path.join(self.repo, "notes.txt"), "w", encoding="utf-8") as f:
            f.write(u"the user's own file")
        self.assertIsNone(oke.review_block("fix-a"))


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


class TestDiffAfterBaseMerge(ChildBase):
    """What the review saw, against the commit it saw: a merge, of or into the base branch, or a rebase onto it,
    changes nothing it saw; an edit does."""

    def reviewed_job(self):
        g = lambda *a: self.git(self.repo, *a)
        g("checkout", "-q", "-b", "dev")
        start = oke.git_out(self.repo, "rev-parse", "HEAD")[1].strip()
        wt = self.path("wt-a")
        g("worktree", "add", "-q", "-b", "oke/fix-a", wt, "dev")
        with io.open(os.path.join(wt, "a.py"), "w", encoding="utf-8") as f:
            f.write(u"a = 1\n")
        self.git(wt, "add", "-A")
        self.git(wt, "commit", "-q", "-m", "a")
        info = {"path": self.repo, "base": "dev", "git_key": os.path.join(self.repo, ".git"),
                "worktree": {"path": wt, "start": start, "base_branch": "dev"}}
        files = oke.job_diff_files(info)
        reviewed = {"head": oke.git_out(wt, "rev-parse", "HEAD")[1].strip(), "files": files,
                    "blobs": oke.blobs_now(wt, sorted(files))}
        self.assertEqual(sorted(reviewed["files"]), ["a.py"])
        return g, wt, info, reviewed

    def another_jobs_readme(self, g):
        with io.open(os.path.join(self.repo, "README.md"), "a", encoding="utf-8") as f:
            f.write(u"another job's line\n")
        g("add", "-A")
        g("commit", "-q", "-m", "b")

    def test_the_base_branchs_files_merged_in_are_not_the_jobs_change(self):
        # e2e: job B merged into dev first; job A then merged dev in, and B's README counted as A's change
        g, wt, info, reviewed = self.reviewed_job()
        self.another_jobs_readme(g)
        self.git(wt, "merge", "-q", "--no-edit", "dev")
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), [])
        g("merge", "-q", "--ff-only", "oke/fix-a")  # then dev takes the job as it is
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), [])

    def test_a_job_merged_into_its_base_branch_is_as_reviewed(self):
        # e2e: after the handover merged the job into dev, its reviewed files looked gone ("changed after review")
        g, wt, info, reviewed = self.reviewed_job()
        g("merge", "-q", "--no-ff", "--no-edit", "oke/fix-a")  # the handover merge, in the main checkout
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), [])

    def test_a_rebase_onto_the_base_branch_is_as_reviewed(self):
        g, wt, info, reviewed = self.reviewed_job()
        self.another_jobs_readme(g)
        self.git(wt, "rebase", "-q", "dev")
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), [])

    def test_an_edit_after_the_review_is_named(self):
        g, wt, info, reviewed = self.reviewed_job()
        self.another_jobs_readme(g)
        self.git(wt, "merge", "-q", "--no-edit", "dev")
        with io.open(os.path.join(wt, "a.py"), "w", encoding="utf-8") as f:
            f.write(u"a = 2\n")
        with io.open(os.path.join(wt, "new.py"), "w", encoding="utf-8") as f:
            f.write(u"b = 1\n")
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), ["a.py", "new.py"])

    def test_a_review_of_no_change_stamps_without_a_crash(self):
        g, wt, info, reviewed = self.reviewed_job()
        info["worktree"]["start"] = oke.git_out(wt, "rev-parse", "HEAD")[1].strip()  # nothing since its start
        files, head, blobs = oke.review_stamp(info)
        self.assertFalse(files)
        self.assertEqual(blobs, {})

    def test_a_base_file_merged_in_before_the_review_follows_the_base_branch(self):
        # the worker merged dev (another job's README) in before the review; dev's README moves on after it
        g, wt, info, reviewed = self.reviewed_job()
        self.another_jobs_readme(g)
        self.git(wt, "merge", "-q", "--no-edit", "dev")
        files, head, blobs = oke.review_stamp(info)
        self.assertEqual(sorted(files), ["a.py"])
        reviewed = {"head": head, "files": files, "blobs": blobs}
        self.another_jobs_readme(g)
        self.git(wt, "merge", "-q", "--no-edit", "dev")
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), [])

    def test_a_reviewed_file_deleted_after_the_review_is_a_change(self):
        g, wt, info, reviewed = self.reviewed_job()
        os.remove(os.path.join(wt, "a.py"))
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), ["a.py"])

    def test_a_worktree_removed_after_its_merge_is_read_in_the_main_checkout(self):
        # the handover merged it into dev, then `job clean` removed the worktree and the merged branch
        g, wt, info, reviewed = self.reviewed_job()
        g("merge", "-q", "--no-ff", "--no-edit", "oke/fix-a")
        g("worktree", "remove", wt)
        g("branch", "-q", "-d", "oke/fix-a")
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), [])
        # a commit on the base branch after the review that changes the reviewed file: a change
        with io.open(os.path.join(self.repo, "a.py"), "w", encoding="utf-8") as f:
            f.write(u"a = 3\n")
        g("commit", "-q", "-am", "edit after review")
        self.assertEqual(oke.changed_after_review(info, reviewed, "fix-a"), ["a.py"])
