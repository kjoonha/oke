# -*- coding: utf-8 -*-
"""A job is done after a passing review of its latest work; its worktree and branch stay for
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
        return self.report(job + "-rv", seq, body, job=job)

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
        self.logged(job)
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

    def test_work_reported_after_the_review_is_refused(self):
        self.order(self.review(1), self.report("fix-a-w1", 2))
        self.assertEqual(self.done(), 1)
        self.assertIn("reported after the last review", self.err)

    def test_a_commit_the_user_asked_for_after_the_review_is_no_new_work(self):
        report = self.report("fix-a-w1", 2)
        with open(os.path.join(os.path.dirname(report), "assignment.md"), "w") as f:
            f.write("agent: fix-a-w1\nrole: worker\njob: fix-a\nstep: commit\nseq: 2\n---\n## Instruction\ncommit\n")
        self.order(self.review(1), report)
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

    def test_the_wiki_line_is_still_asked_for(self):
        self.reviewed()
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 1)
        self.assertIn("wiki", self.err)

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


class TestCancelledKept(DoneBase):
    def test_a_cancelled_jobs_worktree_is_not_for_merging(self):
        os.environ["OKE_RUNTIME"] = "bg"
        self.worktree()
        self.assertEqual(self.cli("job", "cancel", "fix-a"), 0, self.err)
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertIn("kept_worktree", self.out)
        self.assertNotIn("for the user to merge", self.out)
        self.assertEqual([k["done"] for k in oke.kept_worktrees()], [False])


class TestClean(DoneBase):
    def setUp(self):
        DoneBase.setUp(self)
        os.environ["OKE_RUNTIME"] = "bg"
        self.wt = self.worktree()
        self.reviewed()
        self.assertEqual(self.done(), 0, self.err)

    def has_branch(self):
        return self.git_out(self.repo, "branch", "--list", "oke/fix-a").strip() != ""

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
    """Job fix-b continues the unmerged work of done job fix-a: its own worktree and branch
    oke/fix-b, made at the tip of oke/fix-a."""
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
        self.assertEqual(self.cli("worktree", "fix-b"), 0, self.err)
        out = json.loads(self.out)
        return out["path"]

    def test_the_plan_line_names_its_own_branch_and_where_it_starts(self):
        self.assertTrue(oke.plan_worktree("fix-b"))
        self.assertTrue(oke.plan_own_worktree("fix-b"))
        self.assertEqual(oke.plan_continues("fix-b"), "fix-a")
        self.job("fix", "planning")  # only its plan is read here
        self.set_plan("`true`", job="fix", workspace="## Workspace\nmain checkout, like oke/fix-a did\n")
        self.assertFalse(oke.plan_own_worktree("fix"))  # oke/fix is not in oke/fix-a

    def test_its_own_worktree_and_branch_start_at_the_other_branch(self):
        st = oke.load_state()
        st["jobs"]["fix-a"]["base"] = "the-a-base"  # fix-b goes onto fix-a's base, not main's branch now
        oke.save_state(st)
        self.git(self.repo, "branch", "-q", "the-a-base")
        self.assertEqual(self.cli("worktree", "fix-b"), 0, self.err)
        out = json.loads(self.out)
        self.assertNotEqual(os.path.normcase(out["path"]), os.path.normcase(self.wt))
        self.assertEqual((out["continues"], out["review_base"], out["base"]), ("fix-a", self.a_tip, "the-a-base"))
        self.assertEqual(self.tip("oke/fix-b"), self.a_tip)
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual((info["base"], info["start_commit"]), ("the-a-base", self.a_tip))
        os.environ["OKE_RUNTIME"] = "herdr"  # status under bg looks for claude, which CI lacks
        self.assertEqual(self.cli("status"), 0, self.err)
        self.assertEqual(json.loads(self.out)["jobs"]["fix-b"]["review_base"], self.a_tip)

    def test_it_finishes_on_its_own_branch_and_leaves_the_other_alone(self):
        wt = self.start()
        self.commit_in(wt, "b.txt", "b\n")
        self.order(self.report("fix-b-w1", 1, job="fix-b"), self.review(1, job="fix-b"))
        self.assertEqual(self.done("fix-b"), 0, self.err)
        self.assertEqual(self.tip(), self.a_tip)  # oke/fix-a untouched
        self.assertEqual(self.cli("job", "clean", "fix-b", "--force"), 0, self.err)
        self.assertFalse(os.path.isdir(wt))
        self.assertTrue(os.path.isdir(self.wt))
        self.assertEqual(self.tip(), self.a_tip)

    def test_a_rebase_by_hand_moves_the_review_base(self):
        wt = self.start()
        self.commit_in(wt, "b.txt", "b\n")
        self.commit_main("c.txt", "c\n")
        base_head = self.head()
        self.git(wt, "rebase", "-q", self.base)  # the worker, after a conflict ladder step
        st = oke.load_state()
        st["jobs"]["fix-b"]["base"] = self.base
        oke.save_state(st)
        os.environ["OKE_RUNTIME"] = "herdr"  # status under bg looks for claude, which CI lacks
        self.assertEqual(self.cli("status"), 0, self.err)
        self.assertEqual(json.loads(self.out)["jobs"]["fix-b"]["review_base"], base_head)

    def test_a_second_start_needs_not_the_other_branch(self):
        self.start()
        self.git(self.repo, "update-ref", "-d", "refs/heads/oke/fix-a")  # merged and deleted meanwhile
        info = oke.load_state()["jobs"]["fix-b"]
        self.assertEqual(oke.continue_start("fix-b", info, "fix-a")["commit"], self.a_tip)

    def test_the_plan_line_takes_a_whole_job_name_only(self):
        long = "a" * 25
        self.set_plan("`true`", job="fix-b",
                      workspace="## Workspace\nnew worktree (branch oke/fix-b, from oke/%s)\n" % long)
        self.assertIsNone(oke.plan_continues("fix-b"))
        self.set_plan("`true`", job="fix-b",
                      workspace="## Workspace\nnew worktree (branch oke/fix-b, from `oke/fix-a`)\n")
        self.assertEqual(oke.plan_continues("fix-b"), "fix-a")

    def test_the_other_worktree_may_be_gone_its_branch_not(self):
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.start()
        self.assertEqual(self.tip("oke/fix-b"), self.a_tip)

    def test_a_gone_branch_is_refused(self):
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.git(self.repo, "branch", "-q", "-D", "oke/fix-a")
        self.assertEqual(self.cli("worktree", "fix-b"), 1)
        self.assertIn("gone", self.err)

    def test_an_open_job_is_not_continued(self):
        st = oke.load_state()
        st["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(st)
        self.assertEqual(self.cli("worktree", "fix-b"), 1)
        self.assertIn("new requirements", self.err)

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
