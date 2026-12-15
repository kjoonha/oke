# -*- coding: utf-8 -*-
"""A job is done after its latest review passed; its worktree and branch stay for
the user until `job clean`; a new job may continue a done job's branch."""
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

import team as oke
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
        """A review of round `seq`: its assignment, then its report."""
        self.assign_review(seq, job)
        return self.report(job + "-rv", seq, body, job=job)

    def assign_review(self, seq, job="fix-a"):
        folder = os.path.join(self.home, "jobs", job, job + "-rv")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "assignment.md"), "w") as f:
            f.write("job: %s\nrole: reviewer\nseq: %d\n---\n" % (job, seq))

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

    def test_a_small_job_finishes_with_no_review(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["size"] = "small"
            oke.save_state(st)
        self.assertIsNone(oke.review_block("fix-a"))
        self.assertEqual(self.cli("job", "finish", "fix-a"), 0, self.err)

    def test_a_normal_job_needs_a_newest_review_that_passes(self):
        self.order(self.report("fix-a-w1", 1), self.review(1))
        self.assertEqual(self.done(), 0, self.err)

    def test_an_important_finding_does_not_override_a_pass(self):
        self.order(self.report("fix-a-w1", 1), self.review(1, "verdict: pass\n## Findings\n- [important] a.txt:1 x"))
        self.assertEqual(self.done(), 0, self.err)

    def test_a_criterion_grade_line_is_not_read(self):
        self.order(self.report("fix-a-w1", 1), self.review(1, "verdict: pass\n## Acceptance criteria\n- 1: PARTIAL - half"))
        self.assertEqual(self.done(), 0, self.err)

    def test_a_worker_report_after_the_passing_review_does_not_block_done(self):
        self.order(self.review(1), self.report("fix-a-w1", 2))  # the commit the PM asked for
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

    def test_job_new_records_the_base_branch(self):
        current = self.git_out(self.repo, "symbolic-ref", "--short", "HEAD").strip()
        self.assertEqual(self.base, current)


class TestReviewedFiles(DoneBase):
    """A passing review is enough for done: the files are not compared with what the review saw."""

    def test_an_edit_after_the_review_does_not_refuse_done(self):
        wt = self.worktree()
        self.reviewed()
        with io.open(os.path.join(wt, "a.txt"), "w", encoding="utf-8") as fh:
            fh.write(u"changed")
        self.assertEqual(self.done(), 0, self.err)


class TestReviewedInPlace(DoneBase):
    """In place (the user's checkout), the whole folder counts too: any edit after the review, the
    user's own included, asks for a new review; a commit does not."""

    def put(self, name, text):
        with io.open(os.path.join(self.repo, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_a_job_may_take_out_lines_that_were_uncommitted_before_it(self):
        # seen live: a job that replaced an earlier job's uncommitted option could never be done
        self.commit_in(self.repo, "run.toml", "[run]\n", "run")
        self.put("run.toml", "[run]\nenv = {FSDB_DUMP_LEVEL = \"INDAGO\"}\n")  # uncommitted before the job
        self.job("fix-u", "working")
        self.assertNotIn("user_base", oke.load_state()["jobs"]["fix-u"])  # OKe records no snapshot
        self.put("run.toml", "[run]\nenv = {DUMP = \"indago\"}\n")
        self.set_plan("`true` passes", job="fix-u")
        self.reviewed(job="fix-u")
        self.assertEqual(self.done("fix-u"), 0, self.err)

    def test_a_commit_of_the_reviewed_files_does_not_block_done(self):
        self.put("b.txt", "b\n")
        self.reviewed()
        self.commit_in(self.repo, "b.txt", "b\n", "the commit the user asked for")
        self.assertEqual(self.git_out(self.repo, "status", "--porcelain").strip(), "")
        self.assertEqual(self.done(), 0, self.err)


class TestCancelledKept(DoneBase):
    def test_a_cancelled_jobs_worktree_with_work_stays_and_is_not_for_merging(self):
        os.environ["OKE_RUNTIME"] = "bg"
        self.git(self.repo, "branch", "-f", "oke/fix-a", self.git_out(self.repo, "rev-parse", "HEAD").strip())
        wt = self.worktree()
        with io.open(os.path.join(wt, "half.py"), "w", encoding="utf-8") as f:
            f.write(u"x = 1\n")  # work nobody committed
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)  # it archives the job too
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertIn("kept_worktree", out)
        self.assertIn("half.py", out["kept_worktree"])
        self.assertNotIn("for the user to merge", self.out)
        self.assertEqual([k["done"] for k in oke.kept_worktrees()], [False])
        self.assertFalse([j for r in oke.board_tree(oke.load_state(), []) for j in r["jobs"]])  # no done card
        oke.clean_later()
        self.assertTrue(os.path.isdir(wt))

    def test_a_cancelled_jobs_commits_keep_its_worktree(self):
        os.environ["OKE_RUNTIME"] = "bg"
        wt = self.worktree()
        self.commit_in(wt, "half.py", "x = 1\n", "half of it")
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertIn("commits are not in", out["kept_worktree"])
        self.assertNotIn("cleans", oke.load_state())

    def test_a_cancelled_jobs_worktree_that_holds_no_work_goes(self):
        # seen live: a cancelled job left its worktree, clean at its base's commit, and its branch
        os.environ["OKE_RUNTIME"] = "bg"
        base = self.git_out(self.repo, "rev-parse", "HEAD").strip()
        self.git(self.repo, "branch", "-f", "oke/fix-a", base)  # nothing done on it yet
        wt = self.worktree()
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertNotIn("kept_worktree", out)
        self.assertIn("left no work", out["worktree_closing"])
        self.assertEqual(oke.kept_worktrees(), [])
        oke.clean_later()
        self.assertFalse(os.path.isdir(wt))
        self.assertEqual(self.git_out(self.repo, "branch", "--list", "oke/fix-a").strip(), "")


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
        key = json.loads(testutil.read_text(os.path.join(self.home, "board-done.json")))["fix-a"]["pm"]
        card = [j for r in oke.board_tree(oke.load_state(), []) for j in r["jobs"] if j["job"] == "fix-a"]
        self.assertEqual(len(card), 1)
        self.assertEqual((card[0]["phase"], card[0]["archived"]), ("done", True))
        self.assertEqual((card[0]["steps"], card[0]["at"]), (["plan", "work", "review", "handover", "done"], 4))
        lines = [t for _, t in oke.board_lines(oke.board_tree(oke.load_state(), []))]
        self.assertIn("PM %s" % key, lines)
        self.assertIn("job fix-a: done", lines)
        self.assertIn(u"plan › work › review › handover › [done]", lines)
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
        self.assertIn("not fully merged", self.err)  # git's own refusal
        self.assertTrue(self.has_branch())
        self.assertEqual(self.cli("job", "clean", "fix-a", "--force"), 0, self.err)
        self.assertEqual(json.loads(self.out)["result"], "removed")
        self.assertFalse(os.path.isdir(self.wt))
        self.assertFalse(self.has_branch())
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)
        self.assertEqual(json.loads(self.out)["result"], "already clean")

    def test_a_squash_merged_branch_goes_without_force(self):
        self.git(self.repo, "merge", "-q", "--squash", "oke/fix-a")
        self.git(self.repo, "commit", "-q", "-m", "squash")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)
        self.assertFalse(os.path.isdir(self.wt))
        self.assertFalse(self.has_branch())

    def test_merged_means_the_same_to_clean_and_to_the_handover(self):
        base = oke.job_base(oke.load_state()["jobs"]["fix-a"], self.repo)
        self.assertFalse(oke.branch_merged(self.repo, base, "oke/fix-a"))
        self.git(self.repo, "merge", "-q", "--squash", "oke/fix-a")
        self.git(self.repo, "commit", "-q", "-m", "squash")
        self.assertTrue(oke.branch_merged(self.repo, base, "oke/fix-a"))  # git still counts it unmerged
        self.assertGreater(oke.commits_ahead(self.repo, base, "oke/fix-a"), 0)

    def test_a_worktrees_files_are_named_as_they_are(self):
        # -z: a space, a rename or a Korean letter comes back as the name, never quoted or "old -> new"
        with io.open(os.path.join(self.wt, u"a b 한.txt"), "w", encoding="utf-8") as f:
            f.write(u"x")
        self.git(self.wt, "add", "-A")
        self.git(self.wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
        self.git(self.wt, "mv", u"a b 한.txt", u"c d.txt")
        self.assertEqual(oke.worktree_files(self.wt), [u"c d.txt"])

    def test_the_pm_cleans_while_the_job_delivers_a_merge(self):
        st = oke.load_state()
        st["jobs"]["fix-a"].update(phase="working", handover="merge")  # opened again for the merge
        oke.save_state(st)
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)
        self.assertFalse(os.path.isdir(self.wt))
        st = oke.load_state()
        st["jobs"]["fix-a"].update(handover=None)
        oke.save_state(st)
        self.assertEqual(self.cli("job", "clean", "fix-a"), 1)  # an open job not delivering: refused
        self.assertIn("clean only a finished job", self.err)

    def test_a_merged_branch_is_not_left_for_the_user_at_archive(self):
        # seen live: after a handover merge `job finish` told the user to merge the branch and clean it
        st = oke.load_state()
        st["jobs"]["fix-a"].update(handover="merge", worked=True)
        oke.save_state(st)
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        self.assertEqual(self.cli("job", "finish", "fix-a"), 0, self.err)
        self.assertIn("worktree_closing: ", self.out)
        self.assertNotIn("kept_worktree", self.out)
        self.assertNotIn("for the user to merge", self.out)
        self.assertEqual([c["job"] for c in oke.load_state()["cleans"]], ["fix-a"])  # the next tick removes it
        oke.clean_later()
        self.assertFalse(os.path.isdir(self.wt))

    def test_close_of_a_merged_worktree_job_says_oke_removes_it_and_never_lists_it(self):
        # the user merged the branch themselves and said so: `close`
        st = oke.load_state()
        st["jobs"]["fix-a"].update(phase="done", handover="waiting", worked=True)
        oke.save_state(st)
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        self.assertEqual(self.cli("job", "handover", "fix-a", "close"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertTrue(out["archived"])
        self.assertIn("worktree_closing", out)
        self.assertNotIn("kept_worktree", out)
        self.assertEqual(oke.kept_worktrees(), [])  # queued for removal: no branch to continue from

    def test_close_of_an_unmerged_worktree_job_keeps_it(self):
        st = oke.load_state()
        st["jobs"]["fix-a"].update(phase="done", handover="later", worked=True)
        oke.save_state(st)
        self.assertEqual(self.cli("job", "handover", "fix-a", "close"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertIn("kept_worktree", out)
        self.assertEqual([k["job"] for k in oke.kept_worktrees()], ["fix-a"])

    def test_a_merged_branch_with_ignored_files_or_another_head_stays_for_the_user(self):
        st = oke.load_state()
        st["jobs"]["fix-a"].update(worked=True)
        oke.save_state(st)
        self.commit_in(self.wt, ".gitignore", u".env\n", "ignore")
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        with io.open(os.path.join(self.wt, ".env"), "w") as f:
            f.write(u"TOKEN=x\n")  # `git worktree remove` would delete it
        state = oke.load_state()
        self.assertIn(".env", oke.goes_with_pm("fix-a", state["jobs"]["fix-a"], dict(state)))  # why it stays
        os.remove(os.path.join(self.wt, ".env"))
        self.assertIsNone(oke.goes_with_pm("fix-a", state["jobs"]["fix-a"], dict(state)))
        self.git(self.wt, "checkout", "-q", "--detach", "HEAD~1")  # the worktree holds another commit
        self.assertIn("another commit", oke.goes_with_pm("fix-a", state["jobs"]["fix-a"], dict(state)))

    def test_a_removed_worktree_asks_the_main_checkout_for_a_remote(self):
        self.git(self.repo, "remote", "add", "origin", "https://example.com/x/nowhere.git")
        self.assertEqual(self.cli("job", "clean", "fix-a", "--force"), 0, self.err)
        self.assertFalse(os.path.isdir(self.wt))
        keys = lambda: [c["key"] for c in oke.handover_choices("fix-a", oke.load_state()["jobs"]["fix-a"])["choices"]]
        asked = []

        def gh(argv, cwd=None, **kw):  # gh knows the repository while it has its remote
            asked.append(cwd)
            return subprocess.CompletedProcess(argv, 0 if oke.git_out(cwd, "remote")[1].strip() else 1)
        with mock.patch.object(oke.shutil, "which", return_value="gh"),                 mock.patch.object(oke.subprocess, "run", side_effect=gh):
            self.assertIn("pr", keys())
            self.assertEqual(os.path.normcase(asked[-1]), os.path.normcase(self.repo))  # the main checkout
            self.git(self.repo, "remote", "remove", "origin")
            self.assertNotIn("pr", keys())

    def test_an_unmerged_branch_stays_for_the_user_at_archive(self):
        st = oke.load_state()
        st["jobs"]["fix-a"].update(handover="pr", worked=True)
        oke.save_state(st)
        self.assertEqual(self.cli("job", "finish", "fix-a"), 0, self.err)
        self.assertIn("kept_worktree: ", self.out)
        self.assertNotIn("cleans", oke.load_state())

    def test_a_pull_request_is_offered_only_where_gh_can_open_one(self):
        # seen live: a pull request offered for a repository with no remote, then for a local bare origin
        st = oke.load_state()
        st["jobs"]["fix-a"]["worked"] = True
        oke.save_state(st)
        keys = lambda: [c["key"] for c in oke.handover_choices("fix-a", oke.load_state()["jobs"]["fix-a"])["choices"]]
        asked = []

        def gh(argv, cwd=None, **kw):  # gh knows the repository when its remote is "up"
            asked.append((argv[:3], cwd))
            code = 0 if "up" in oke.git_out(cwd, "remote")[1].split() else 1
            return subprocess.CompletedProcess(argv, code)
        with mock.patch.object(oke.shutil, "which", return_value="gh"), \
                mock.patch.object(oke.subprocess, "run", side_effect=gh):
            self.assertEqual(keys(), ["revise", "merge", "close", "later"])
            self.git(self.repo, "remote", "add", "origin", self.path("nowhere.git"))
            self.assertEqual(keys(), ["revise", "merge", "close", "later"])
            self.git(self.repo, "remote", "add", "up", "git@github.example.com:x/nowhere.git")
            self.assertEqual(keys(), ["revise", "merge", "pr", "close", "later"])
        self.assertEqual(asked[0][0], ["gh", "repo", "view"])
        with mock.patch.object(oke.shutil, "which", return_value=None):  # no gh: no pull request
            self.assertEqual(keys(), ["revise", "merge", "close", "later"])

    def test_a_merged_branch_goes_without_force(self):
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)  # done, not archived yet
        self.assertFalse(os.path.isdir(self.wt))
        self.assertFalse(self.has_branch())

    def test_an_empty_folder_an_earlier_removal_left_goes_too(self):
        # seen live: git deleted the checkout but Windows kept the folder; the next clean said git cannot read it
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        os.makedirs(self.wt)
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)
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
        self.assertIn("in no commit", self.err)
        self.assertIn("notes.txt", self.err)  # the user decides on each file it names
        self.assertTrue(os.path.isdir(self.wt))
        self.assertEqual(self.cli("job", "clean", "fix-a", "--force"), 0, self.err)

    def test_a_cache_counts_unless_the_repository_ignores_it(self):
        # OKe keeps no list of caches: one git shows is in no commit like any file; .gitignore decides
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        os.makedirs(os.path.join(self.wt, "__pycache__"))
        with open(os.path.join(self.wt, "__pycache__", "m.cpython-312.pyc"), "w") as f:
            f.write("x")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 1)
        self.assertIn("__pycache__/m.cpython-312.pyc", self.err)
        self.assertTrue(os.path.isdir(self.wt))
        with open(os.path.join(self.wt, ".git", "info", "exclude") if os.path.isdir(
                os.path.join(self.wt, ".git")) else os.path.join(self.repo, ".git", "info", "exclude"), "a") as f:
            f.write("__pycache__/\n")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 0, self.err)
        self.assertFalse(os.path.isdir(self.wt))

    def test_a_file_written_while_the_tabs_close_keeps_the_worktree_and_is_named(self):
        # the check found it clean; a closing process wrote a file before git removed it
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        real = oke.close_worktree_places

        def closing(*a, **k):
            with open(os.path.join(self.wt, "late.log"), "w") as f:
                f.write("x")
            return []
        oke.close_worktree_places = closing
        try:
            self.assertEqual(self.cli("job", "clean", "fix-a"), 1)
        finally:
            oke.close_worktree_places = real
        self.assertIn("late.log", self.err)
        self.assertTrue(os.path.isdir(self.wt))

    def test_a_non_ascii_file_is_named_as_it_is(self):
        self.git(self.repo, "merge", "-q", "--ff-only", "oke/fix-a")
        with io.open(os.path.join(self.wt, u"메모.txt"), "w", encoding="utf-8") as f:
            f.write(u"x")
        self.assertEqual(self.cli("job", "clean", "fix-a"), 1)
        self.assertIn(u"메모.txt", self.err)
        self.assertEqual(oke.worktree_files(self.wt), [u"메모.txt"])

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

    def test_its_base_branch_is_recorded(self):
        here = self.git_out(self.repo, "symbolic-ref", "--short", "HEAD").strip()
        self.assertEqual(self.cli("worktree", "fix-b"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["worktree"]["base_branch"], here)

    def test_from_another_branch_that_branch_is_its_base(self):
        self.start()
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["worktree"]["base_branch"], "oke/fix-a")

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

    def test_a_removed_worktree_whose_folder_came_back_is_not_listed(self):
        # seen live: listed, and offered to continue from, after the user removed the worktree and branch;
        # something then made the folder again (a session left in it), with no .git
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.git(self.repo, "branch", "-q", "-D", "oke/fix-a")
        os.makedirs(os.path.join(self.wt, ".claude"))
        self.assertEqual(oke.kept_worktrees(), [])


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
        self.assertTrue(oke.timed_out(r))
        self.assertEqual(r.stdout.strip(), b"a")  # what it printed, as it printed it
        # a command's own exit 124 is no timeout
        own = oke.run_timed([sys.executable, "-c", "raise SystemExit(124)"], 30)
        self.assertEqual((own.returncode, oke.timed_out(own)), (124, False))

    def test_a_stopped_git_says_why(self):
        import core
        import runtime_herdr
        stopped = subprocess.CompletedProcess(["git"], oke.TIMED_OUT, b"", b"")
        stopped.timed_out = True
        real = core.run_timed  # git lives in core; runtime_herdr.git is the same function
        core.run_timed = lambda *a, **k: stopped
        try:
            code, out, err = runtime_herdr.git("branch", "-d", "oke/x")
        finally:
            core.run_timed = real
        self.assertEqual(code, oke.TIMED_OUT)
        self.assertIn("git branch -d did not answer", err)

    def test_cancelling_a_job_archived_meanwhile_is_refused_not_a_traceback(self):
        with oke.locked():
            self.assertEqual(oke.cancel_locked(oke.load_state(), "no-such-job"), "no open job no-such-job")

    def test_input_and_output(self):
        r = oke.run_timed([sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"],
                          input=b"abc", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"ABC", b""))

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_command_runs_in_its_own_session(self):
        p = oke.run_timed([sys.executable, "-c", "import os; print(os.getsid(0))"], stdout=subprocess.PIPE)
        self.assertNotEqual(int(p.stdout.decode().strip()), os.getsid(0))


if __name__ == "__main__":
    unittest.main()
