# -*- coding: utf-8 -*-
"""A job is done after its latest review passed; its worktree and branch stay for
the user until `job clean`; a new job may continue a done job's branch."""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest

import oke
import testutil
from test_oke import SpawnBase


class DoneBase(SpawnBase):
    def setUp(self):
        SpawnBase.setUp(self)
        self.job("fix-a", "reviewing")
        self.base = oke.load_state()["jobs"]["fix-a"]["base"]
        # the job's branch with one commit: a.txt on the repository's first commit
        testutil.add_branch_commit(self, self.repo, "oke/fix-a", {"a.txt": "a\n"}, "a")
        self.jobs = os.path.join(self.home, "jobs", "fix-a")
        self.set_plan("`test -f a.txt` passes")

    def set_plan(self, command, criteria="1. a.txt exists", job="fix-a", workspace=""):
        with io.open(os.path.join(self.home, "jobs", job, "plan.md"), "w", encoding="utf-8") as f:
            f.write(u"job: %s\n---\n%s## Acceptance criteria\n%s\n## Check command\n%s\n"
                    % (job, workspace, criteria, command))

    def report(self, folder, seq, body="", job="fix-a"):
        path = os.path.join(self.home, "jobs", job, folder, "report.md")
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write("type: done\nseq: %d\n---\n%s\n" % (seq, body))
        return path

    def review(self, seq, body="verdict: pass", job="fix-a"):
        """A review of round `seq`: its assignment, OKe's fingerprint of the files as it starts
        (`job review`), then its report."""
        self.assign_review(seq, job)
        return self.report(job + "-rv", seq, body, job=job)

    def assign_review(self, seq, job="fix-a"):
        folder = os.path.join(self.home, "jobs", job, job + "-rv")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "assignment.md"), "w") as f:
            f.write("job: %s\nrole: reviewer\nseq: %d\n---\n" % (job, seq))
        out, why = oke.record_review_tree(job)
        self.assertIsNone(why)
        return out

    def reviewed(self, seq=1, job="fix-a"):
        """Worker reported, then the review passed."""
        self.order(self.report(job + "-w1", seq, job=job), self.review(seq, job=job))

    def tip(self, branch="oke/fix-a"):
        return self.git_out(self.repo, "rev-parse", branch).strip()

    def head(self):
        return self.git_out(self.repo, "rev-parse", "HEAD").strip()

    def order(self, *paths):
        # make the file times strictly increasing in the given order
        now = time.time()
        for i, p in enumerate(paths):
            os.utime(p, (now - 100 + i, now - 100 + i))

    def git_out(self, repo, *args):
        return subprocess.check_output(["git", "-C", repo] + list(args)).decode()

    def worktree(self):
        """Check oke/fix-a out in its own worktree, as `oke worktree fix-a` does."""
        p = self.path("wt-fix-a")
        self.git(self.repo, "worktree", "add", "-q", p, "oke/fix-a")
        st = oke.load_state()
        st["jobs"]["fix-a"]["worktree"] = {"id": p, "path": p}
        oke.save_state(st)
        return p

    def commit_main(self, name, text):
        self.write("toy/" + name, text)
        self.git(self.repo, "add", name)
        self.git(self.repo, "commit", "-q", "-m", "main " + name)

    def commit_in(self, cwd, name, text, msg="w"):
        with io.open(os.path.join(cwd, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        self.git(cwd, "add", name)
        self.git(cwd, "commit", "-q", "-m", msg)

    def done(self, job="fix-a"):
        return self.cli("job", "phase", job, "done")


class TestDone(DoneBase):
    def test_a_passing_review_of_the_latest_work_is_done(self):
        self.reviewed()
        self.assertEqual(self.done(), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "done")

    def test_no_review_is_refused(self):
        self.report("fix-a-w1", 1)
        self.assertEqual(self.done(), 1)
        self.assertIn("no review report", self.err)

    def test_a_review_asking_for_changes_is_refused(self):
        self.order(self.report("fix-a-w1", 1), self.review(1, "verdict: changes"))
        self.assertEqual(self.done(), 1)
        self.assertIn("did not pass", self.err)

    def test_a_criterion_graded_short_of_verified_is_not_a_pass(self):
        self.order(self.report("fix-a-w1", 1),
                   self.review(1, "verdict: pass\n## Acceptance criteria\n- 1: PARTIAL - half of it"))
        self.assertEqual(self.done(), 1)
        self.assertIn("did not pass", self.err)

    def test_a_worker_report_after_the_passing_review_does_not_block_done(self):
        self.order(self.review(1), self.report("fix-a-w1", 2))  # the commit the PM asked for
        self.assertEqual(self.done(), 0, self.err)

    def test_without_a_check_command_every_criterion_is_graded_verified(self):
        self.set_plan("none (a wording change only)", "1. a.txt exists\n2. it says a")
        self.order(self.report("fix-a-w1", 1),
                   self.review(1, "verdict: pass\n## Acceptance criteria\n- 1: VERIFIED - a.txt is there"))
        self.assertEqual(self.done(), 1)
        self.assertIn("criteria 2 are not graded VERIFIED", self.err)
        self.review(1, "verdict: pass\n## Acceptance criteria\n- 1: VERIFIED - a.txt is there\n"
                       "- 2: VERIFIED - it says a")
        self.assertEqual(self.done(), 0, self.err)

    def test_done_asks_for_no_wiki_line(self):
        self.reviewed()
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 0, self.err)

    def test_an_answer_needs_no_review(self):
        self.job("why", "planning")
        self.assertEqual(self.cli("job", "answer", "why"), 0, self.err)
        self.assertEqual(self.done("why"), 0, self.err)

    def test_a_job_not_at_work_is_refused(self):
        self.job("fix-b", "planning")
        self.assertEqual(self.done("fix-b"), 1)

    def test_an_old_state_with_merge_phases_reads_as_reviewing(self):
        st = oke.load_state()
        st["jobs"]["fix-a"]["phase"] = "awaiting_merge"
        oke.write_json_atomic(oke.state_path(), st)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "reviewing")

    def test_job_new_records_the_base_branch(self):
        current = self.git_out(self.repo, "symbolic-ref", "--short", "HEAD").strip()
        self.assertEqual(self.base, current)


class TestReviewedFiles(DoneBase):
    """Done needs the files the passing review saw: OKe's fingerprint of the job's folder (a git tree
    of tracked, changed and untracked files, ignored ones left out) as the review started."""

    def setUp(self):
        DoneBase.setUp(self)
        self.wt = self.worktree()

    def put(self, name, text):
        with io.open(os.path.join(self.wt, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_a_commit_after_the_review_keeps_the_fingerprint(self):
        self.put("b.txt", "b\n")  # the job's uncommitted work, reviewed
        self.reviewed()
        self.commit_in(self.wt, "b.txt", "b\n", "the commit the user asked for")
        self.assertEqual(self.done(), 0, self.err)

    def test_an_edit_after_the_review_is_refused(self):
        self.reviewed()
        self.put("a.txt", "changed\n")
        self.assertEqual(self.done(), 1)
        self.assertIn("changed after the review", self.err)
        self.assertIn("ask for a new review", self.err)
        self.reviewed(2)  # a new review of what is there now
        self.assertEqual(self.done(), 0, self.err)

    def test_a_new_untracked_file_after_the_review_is_refused(self):
        self.reviewed()
        self.put("new.txt", "n\n")
        self.assertEqual(self.done(), 1)
        self.assertIn("changed after the review", self.err)

    def test_an_ignored_file_does_not_count(self):
        self.put(".gitignore", "*.log\n")
        self.reviewed()
        self.put("run.log", "output of the check\n")
        self.assertEqual(self.done(), 0, self.err)

    def test_a_cache_the_check_left_does_not_count(self):
        self.reviewed()
        os.makedirs(os.path.join(self.wt, "pkg", "__pycache__"))
        self.put("pkg/__pycache__/x.pyc", "cache\n")
        self.put("y.pyc", "cache\n")
        os.makedirs(os.path.join(self.wt, ".pytest_cache"))
        self.put(".pytest_cache/v", "cache\n")
        self.assertEqual(self.done(), 0, self.err)

    def test_a_new_real_file_next_to_a_cache_still_counts(self):
        self.reviewed()
        os.makedirs(os.path.join(self.wt, "__pycache__"))
        self.put("__pycache__/x.pyc", "cache\n")
        self.put("real.py", "x = 1\n")
        self.assertEqual(self.done(), 1)
        self.assertIn("changed after the review", self.err)

    def test_a_tracked_cache_file_still_counts(self):
        self.commit_in(self.wt, "z.pyc", "tracked\n")
        self.reviewed()
        self.put("z.pyc", "changed\n")
        self.assertEqual(self.done(), 1)
        self.assertIn("changed after the review", self.err)

    def test_the_real_index_is_never_touched(self):
        self.put("b.txt", "b\n")
        index = self.git_out(self.wt, "rev-parse", "--path-format=absolute", "--git-path", "index").strip()
        with open(index, "rb") as f:
            before = f.read()
        status = self.git_out(self.wt, "status", "--porcelain")
        tree, why = oke.tree_fingerprint(self.wt)
        self.assertIsNone(why)
        self.assertRegex(tree, r"^[0-9a-f]{40,64}$")
        with open(index, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.git_out(self.wt, "status", "--porcelain"), status)
        self.assertIn("?? b.txt", status)
        self.assertEqual(oke.tree_fingerprint(self.wt), (tree, None))  # the same files, the same tree

    def test_an_untracked_file_gone_after_the_listing_is_left_out(self):
        self.put("b.txt", "b\n")
        tree = oke.tree_fingerprint(self.wt)
        self.put("tmp.log", "a check's temporary file\n")
        real, gone = oke.run_timed, []

        def vanish(argv, **kw):
            if "--pathspec-from-file=-" in argv and not gone:
                gone.append(os.path.join(self.wt, "tmp.log"))
                os.remove(gone[0])  # between `ls-files` and `add`
            return real(argv, **kw)
        oke.run_timed = vanish
        try:
            self.assertEqual(oke.tree_fingerprint(self.wt), tree)
        finally:
            oke.run_timed = real
        self.assertTrue(gone)

    def test_a_review_with_no_fingerprint_is_refused(self):
        self.order(self.report("fix-a-w1", 1), self.report("fix-a-rv", 1, "verdict: pass"))
        self.assertEqual(self.done(), 1)
        self.assertIn("`$OKE job review fix-a`", self.err)

    def test_job_review_records_the_round_and_the_tree(self):
        self.assign_review(3)
        self.assertEqual(self.cli("job", "review", "fix-a"), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["review"], "fix-a-rv#3")
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["review_trees"]["fix-a-rv#3"], out["tree"])

    def test_a_folder_job_needs_only_the_passing_review(self):
        st = oke.load_state()
        st["jobs"]["fix-a"]["direct"] = True
        oke.save_state(st)
        self.order(self.report("fix-a-w1", 1), self.report("fix-a-rv", 1, "verdict: pass"))
        self.put("a.txt", "changed\n")
        self.assertEqual(self.done(), 0, self.err)


class TestReviewedInPlace(DoneBase):
    """In place (the user's checkout), the whole folder counts too: any edit after the review, the
    user's own included, asks for a new review; a commit does not."""

    def put(self, name, text):
        with io.open(os.path.join(self.repo, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_the_review_records_the_folders_tree(self):
        self.put("b.txt", "b\n")
        out = self.assign_review(1)
        self.assertTrue(out["tree"])

    def test_any_edit_in_the_folder_after_the_review_blocks_done(self):
        self.put("b.txt", "b\n")  # the job's change
        self.reviewed()
        self.put("user.txt", "the user's own note\n")
        self.assertEqual(self.done(), 1)
        self.assertIn("changed after the review", self.err)

    def test_an_edit_to_a_reviewed_file_blocks_done(self):
        self.put("b.txt", "b\n")
        self.reviewed()
        self.put("b.txt", "b, changed after the review\n")
        self.assertEqual(self.done(), 1)
        self.assertIn("changed after the review", self.err)

    def test_the_users_own_uncommitted_lines_must_still_be_there(self):
        # seen live: the review read the user's NOTE line as the job's change, and the job took it out
        self.commit_in(self.repo, "notes.md", "# Notes\nteh typo\n", "notes")
        self.put("notes.md", "# Notes\nteh typo\nNOTE(user): rename this later.\n")  # the user's, uncommitted
        self.job("fix-u", "working")
        base = oke.load_state()["jobs"]["fix-u"]["user_base"]
        self.assertEqual(self.git_out(self.repo, "status", "--short").strip(), "M notes.md")  # left as it was
        self.put("notes.md", "# Notes\nthe typo\n")  # the job's fix, and the user's line gone
        self.set_plan("`true` passes", job="fix-u")
        self.reviewed(job="fix-u")
        self.assertEqual(self.done("fix-u"), 1)
        self.assertIn("took out lines the user had in notes.md", self.err)
        self.assertIn("NOTE(user): rename this later.", self.err)
        self.assertIn("git diff %s -- notes.md" % base, self.err)
        self.put("notes.md", "# Notes\nthe typo\nNOTE(user): rename this later.\n")
        self.reviewed(2, job="fix-u")
        self.assertEqual(self.done("fix-u"), 0, self.err)

    def test_a_deleted_file_blocks_done(self):
        self.put("b.txt", "b\n")
        self.reviewed()
        os.remove(os.path.join(self.repo, "b.txt"))
        self.assertEqual(self.done(), 1)

    def test_another_open_job_in_place_is_named_where_done_refuses(self):
        self.job("fix-b", "working")  # the same checkout, in place too
        self.put("b.txt", "b\n")
        self.reviewed()
        self.put("c.txt", "fix-b's edit\n")
        self.assertEqual(self.done(), 1)
        self.assertIn("changed after the review", self.err)
        self.assertIn("Job fix-b also works in place in this folder: its edits count too", self.err)
        self.assertIn("own worktree", self.err)

    def test_the_brief_names_the_other_open_jobs_in_place(self):
        self.assertNotIn("also open in place", oke.job_brief("fix-a"))
        self.job("fix-b", "working")
        self.job("fix-c", "planning")
        self.assertIn("also open in place in this folder: job fix-b (working), fix-c (planning)",
                      oke.job_brief("fix-a"))
        self.assertEqual(self.cli("job", "brief", "fix-a"), 0, self.err)
        self.assertIn("also open in place in this folder", self.out)
        st = oke.load_state()
        st["jobs"]["fix-b"]["phase"] = "done"
        st["jobs"]["fix-c"]["worktree"] = {"path": self.path("wt-c")}  # its own worktree: apart
        oke.save_state(st)
        self.assertNotIn("also open in place", oke.job_brief("fix-a"))

    def test_a_commit_of_the_reviewed_files_does_not_block_done(self):
        self.put("b.txt", "b\n")
        self.reviewed()
        self.commit_in(self.repo, "b.txt", "b\n", "the commit the user asked for")
        self.assertEqual(self.git_out(self.repo, "status", "--porcelain").strip(), "")
        self.assertEqual(self.done(), 0, self.err)


class TestReviewerCheck(DoneBase):
    def reviewer_args(self):
        return oke.launch_args("reviewer", oke.load_config(), self.home, "/p", header={"job": "fix-a"})

    def test_the_reviewer_may_run_the_plans_check_command_and_no_other(self):
        self.assertEqual(oke.reviewer_check("fix-a"), "test -f a.txt")
        self.assertIn("Bash(test -f a.txt)", self.reviewer_args())
        self.set_plan("none (a document: nothing runs it)")
        self.assertIsNone(oke.reviewer_check("fix-a"))
        self.assertFalse([a for a in self.reviewer_args() if a.startswith("Bash(test")])
        self.set_plan("`python -c 'print(1)'` passes")  # a rule cannot hold parentheses
        self.assertIsNone(oke.reviewer_check("fix-a"))
        self.assertIsNone(oke.reviewer_check(None))

    def test_a_check_command_with_parentheses_or_a_line_break_is_refused_with_advice(self):
        self.assertIsNone(oke.check_unfit("fix-a"))
        self.assertEqual(self.cli("job", "plan", "fix-a"), 0, self.err)
        for command, why in (("`python -c 'print(1)'` passes", "parentheses"),
                             ("`test -f a.txt &&\ntest -f b.txt` passes", "a line break")):
            self.set_plan(command)
            self.assertIn(why, oke.check_unfit("fix-a"))
            self.assertEqual(self.cli("job", "plan", "fix-a"), 1)
            self.assertIn("one-line command without parentheses", self.err)
            self.assertIn("script file", self.err)
        self.job("fix-b", "planning")
        self.set_plan("`python -c 'print(1)'` passes", job="fix-b")
        self.assertEqual(self.cli("job", "phase", "fix-b", "awaiting_approval"), 1)
        self.assertIn("script file", self.err)
        self.assertIn("kind: plan", self.err)
        self.set_plan("`python check.py` passes", job="fix-b")
        self.assertEqual(self.cli("job", "phase", "fix-b", "awaiting_approval"), 0, self.err)


class TestCancelledKept(DoneBase):
    def test_a_cancelled_jobs_worktree_is_not_for_merging(self):
        os.environ["OKE_RUNTIME"] = "bg"
        self.worktree()
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertIn("kept_worktree", self.out)
        self.assertNotIn("for the user to merge", self.out)
        self.assertEqual([k["done"] for k in oke.kept_worktrees()], [False])
        self.assertFalse([j for r in oke.board_tree(oke.load_state(), []) for j in r["jobs"]])  # no done card


class TestClean(DoneBase):
    def setUp(self):
        DoneBase.setUp(self)
        os.environ["OKE_RUNTIME"] = "bg"
        self.wt = self.worktree()
        self.reviewed()
        self.assertEqual(self.done(), 0, self.err)

    def has_branch(self):
        return self.git_out(self.repo, "branch", "--list", "oke/fix-a").strip() != ""

    def test_a_done_job_stays_on_the_board_until_the_user_clears_it(self):
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        key = json.loads(open(os.path.join(self.home, "board-done.json")).read())["fix-a"]["pm"]
        card = [j for r in oke.board_tree(oke.load_state(), []) for j in r["jobs"] if j["job"] == "fix-a"]
        self.assertEqual(len(card), 1)
        self.assertEqual((card[0]["phase"], card[0]["archived"]), ("done", True))
        self.assertEqual((card[0]["steps"], card[0]["at"]), (["plan", "approve", "work", "review", "done"], 4))
        lines = [t for _, t in oke.board_lines(oke.board_tree(oke.load_state(), []))]
        self.assertIn("PM %s" % key, lines)
        self.assertIn("job fix-a: done", lines)
        self.assertIn(u"plan › approve › work › review › [done]", lines)
        self.assertEqual(self.cli("job", "dismiss", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out), {"dismissed": "fix-a"})
        self.assertFalse([j for r in oke.board_tree(oke.load_state(), []) for j in r["jobs"]])
        self.assertTrue(oke.archived_dir("fix-a"))  # the archive stays
        self.assertEqual(self.cli("job", "dismiss", "fix-a"), 1)  # cleared already

    def test_archive_keeps_the_worktree_and_branch(self):
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertIn("kept_worktree", self.out)
        self.assertTrue(os.path.isdir(self.wt))
        self.assertTrue(self.has_branch())

    def test_an_unmerged_branch_goes_only_with_force(self):
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertEqual(self.cli("job", "clean", "fix-a"), 1)
        self.assertIn("not merged", self.err)
        self.assertTrue(os.path.isdir(self.wt))
        self.assertEqual(self.cli("job", "clean", "fix-a", "--force"), 0, self.err)
        self.assertEqual(json.loads(self.out)["result"], "removed")
        self.assertFalse(os.path.isdir(self.wt))
        self.assertFalse(self.has_branch())
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out)["result"], "already clean")

    def test_a_merged_branch_goes_without_force(self):
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)  # done, not archived yet
        self.assertFalse(os.path.isdir(self.wt))
        self.assertFalse(self.has_branch())

    def test_what_the_user_removed_already_is_clean(self):
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.git(self.repo, "branch", "-q", "-D", "oke/fix-a")
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out)["result"], "already clean")

    def test_uncommitted_files_in_the_worktree_go_only_with_force(self):
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        with open(os.path.join(self.wt, "notes.txt"), "w") as f:
            f.write("the user's\n")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 1)
        self.assertIn("uncommitted", self.err)
        self.assertEqual(self.cli("job", "clean", "fix-a", "--force"), 0, self.err)

    def test_an_open_job_is_not_cleaned(self):
        self.job("fix-b", "working")
        self.assertEqual(self.cli("job", "clean", "fix-b"), 1)
        self.assertIn("finished", self.err)


class TestContinue(DoneBase):
    """Job fix-b continues the unmerged work of done job fix-a: the PM makes its own worktree and
    branch oke/fix-b with `--from oke/fix-a`, at the tip of oke/fix-a."""
    def setUp(self):
        DoneBase.setUp(self)
        os.environ["OKE_RUNTIME"] = "bg"
        self.wt = self.worktree()
        self.reviewed()
        self.a_tip = self.tip()
        self.assertEqual(self.done(), 0, self.err)
        self.job("fix-b", "working")
        self.set_plan("`test -f b.txt` passes", "1. b.txt exists", job="fix-b",
                      workspace="## Workspace\nnew worktree (branch oke/fix-b, from oke/fix-a)\n")

    def start(self):
        self.assertEqual(self.cli("worktree", "fix-b", "--from", "oke/fix-a"), 0, self.err)
        return json.loads(self.out)

    def test_its_own_worktree_and_branch_start_at_the_other_branch(self):
        out = self.start()
        self.assertNotEqual(os.path.normcase(out["path"]), os.path.normcase(self.wt))
        self.assertEqual(out["start"], self.a_tip)  # the review diff of its own work starts there
        self.assertEqual(self.tip("oke/fix-b"), self.a_tip)

    def test_without_from_the_branch_starts_at_the_checkouts_head(self):
        self.assertEqual(self.cli("worktree", "fix-b"), 0, self.err)
        self.assertNotIn("start", json.loads(self.out))
        self.assertEqual(self.tip("oke/fix-b"), self.head())

    def test_it_finishes_on_its_own_branch_and_leaves_the_other_alone(self):
        wt = self.start()["path"]
        self.commit_in(wt, "b.txt", "b\n")
        self.order(self.report("fix-b-w1", 1, job="fix-b"), self.review(1, job="fix-b"))
        self.assertEqual(self.done("fix-b"), 0, self.err)
        self.assertEqual(self.tip(), self.a_tip)  # oke/fix-a untouched
        self.assertEqual(self.cli("job", "clean", "fix-b", "--force"), 0, self.err)
        self.assertFalse(os.path.isdir(wt))
        self.assertTrue(os.path.isdir(self.wt))
        self.assertEqual(self.tip(), self.a_tip)

    def test_the_other_worktree_may_be_gone_its_branch_not(self):
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.start()
        self.assertEqual(self.tip("oke/fix-b"), self.a_tip)

    def test_a_gone_branch_is_refused(self):
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.git(self.repo, "branch", "-q", "-D", "oke/fix-a")
        self.assertEqual(self.cli("worktree", "fix-b", "--from", "oke/fix-a"), 1)
        self.assertIn("no commit", self.err)

    def test_an_archived_job_is_continued_and_listed_while_its_branch_is_there(self):
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertIn("for the user to merge", self.out)
        kept = oke.kept_worktrees()
        self.assertEqual([(k["job"], k["branch"], k["done"]) for k in kept], [("fix-a", "oke/fix-a", True)])
        self.start()
        self.assertEqual(self.tip("oke/fix-b"), self.a_tip)
        self.git(self.repo, "update-ref", "-d", "refs/heads/oke/fix-a")  # merged and deleted by the user
        self.assertEqual(oke.kept_worktrees()[0]["branch"], None)


class TestOrchestratorActions(SpawnBase):
    def test_only_the_recorded_orchestrator_runs_its_job_actions(self):
        self.job("q", "working")
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        for argv in (["job", "auto", "q"], ["job", "phase", "q", "reviewing"]):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = oke.main(argv)  # no runtime place and no recorded session: refused
            self.assertEqual(code, 1, argv)
            self.assertIn("only the orchestrator", err.getvalue())
        os.environ["CLAUDE_CODE_SESSION_ID"] = "someone-else"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(oke.main(["job", "auto", "q"]), 1)
        self.assertFalse(oke.load_state()["jobs"]["q"].get("auto"))


class TestRunTimed(unittest.TestCase):
    def test_a_process_left_holding_the_output_does_not_stall(self):
        # the child starts a grandchild that keeps its stdout open, then exits at once
        child = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
                 "print('child done')")
        start = time.time()
        r = oke.run_timed([sys.executable, "-c", child], 10, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertLess(time.time() - start, 15)
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"child done", r.stdout)

    def test_a_command_over_its_time_is_stopped(self):
        start = time.time()
        r = oke.run_timed([sys.executable, "-c", "import time; print('a', flush=True); time.sleep(30)"], 2,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.assertLess(time.time() - start, 15)
        self.assertEqual(r.returncode, oke.TIMED_OUT)
        self.assertIn(b"OKe stopped it", r.stdout)

    def test_input_and_output(self):
        r = oke.run_timed([sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"],
                          input=b"abc", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"ABC", b""))


if __name__ == "__main__":
    unittest.main()
