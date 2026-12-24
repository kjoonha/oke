import io
import json
import os
import unittest
from unittest import mock

import adopt
import after
import board
import core
import launch
import watch
import work
from test_launch import LaunchBase
from worktestutil import row


def live(name, sid="s"):
    return row(name, sid, state=None, kind="interactive", status="busy")


class AfterBase(LaunchBase):
    """Repository `repo` on `main` with session a in its worktree, started by the fake runtime."""

    def setUp(self):
        super(AfterBase, self).setUp()
        self.repo = self.git_repo("repo")
        self.git(self.repo, "branch", "-M", "main")
        launch.start("a", "do a", self.repo)
        self.wt = self.record("a")["worktree"]["path"]
        self.seen = {}
        self.fake_agents([live("a")])

    def record(self, name):
        return work.load_work()["sessions"][name]

    def change(self, name="a.txt"):
        with io.open(os.path.join(self.wt, name), "a") as f:
            f.write(u"x")

    def commit(self, name="a.txt"):
        self.change(name)
        self.git(self.wt, "add", "-A")
        self.git(self.wt, "commit", "-qm", name)

    def merge(self):
        self.git(self.repo, "merge", "-q", "oke/a")

    def poll(self):
        return watch.poll(self.seen)

    def orchestrate(self):
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        watch.beat("s-o")

    def on_board(self, name="b"):
        r = next(r for r in board.rows() if r["name"] == name)
        return r["group"], r["state"], r["line"]


class TestMerged(AfterBase):
    def into(self):
        return after.merged_into(self.record("a"))

    def test_only_committed_and_merged_work_counts(self):
        self.assertIsNone(self.into())  # nothing done yet: its branch is in main, but there is nothing in it
        self.change()
        self.assertIsNone(self.into())
        self.commit()
        self.assertIsNone(self.into())
        self.merge()
        self.assertEqual(self.into(), "main")
        self.change()  # a tracked file changed again
        self.assertIsNone(self.into())

    def test_taking_the_base_is_no_work(self):
        self.git(self.repo, "commit", "-q", "--allow-empty", "-m", "main goes on")
        self.git(self.wt, "merge", "-q", "main")
        self.assertIsNone(self.into())

    def test_a_worktree_and_branch_removed_right_after_the_merge(self):
        work_before = after.add("b", "do b", "a", self.repo)
        self.assertTrue(after.of(work_before))
        self.commit()
        self.assertEqual(self.poll(), [])  # the watch notes where the work stands
        self.merge()
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.git(self.repo, "branch", "-D", "oke/a")
        self.assertEqual(self.into(), "main")
        self.assertEqual(self.poll(), ["b: can start: a is merged"])

    def test_a_discarded_branch_is_not_merged(self):
        self.commit()
        self.git(self.repo, "worktree", "remove", "--force", self.wt)
        self.git(self.repo, "branch", "-D", "oke/a")
        self.assertIsNone(self.into())


class TestQueue(AfterBase):
    def test_waits_then_can_start_from_the_merged_branch(self):
        self.orchestrate()
        self.assertEqual(self.cli("start", "b", "--request", "do b", "--path", self.repo, "--after", "a",
                                  "--answer", "on"), 0, self.err)
        self.assertIn("b waits", self.out)
        self.assertEqual(len([c for c in self.rt.calls if c[0] == "start"]), 1)
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.on_board(), ("queued", "queued", "starts once a is merged"))
        self.assertIn("not started, starts once a is merged", watch.look("b"))
        self.commit()
        self.merge()
        self.git(self.repo, "checkout", "-q", "-b", "elsewhere", "main~1")  # b still starts from main
        self.assertEqual(self.poll(), ["b: can start: a is merged"])
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.on_board(), ("orchestrator", "queued", "can start: a is merged"))
        work.set_memo("b", "mine")
        self.assertEqual(self.cli("start", "b", "--now"), 0, self.err)
        b = self.record("b")
        self.assertIsNone(b["queued"])
        self.assertEqual((b["answer"], b["ship"], b["memo"], b["request"]), (True, False, "mine", "do b"))
        self.assertEqual(b["worktree"]["base_branch"], "main")
        self.assertTrue(os.path.exists(os.path.join(b["worktree"]["path"], "a.txt")))
        self.assertEqual(self.poll(), [])  # not listed yet: it did not exit
        self.assertEqual(self.cli("start", "b", "--now"), 1)
        self.assertIn("does not wait", self.err)

    def test_started_at_once_when_it_is_merged_already(self):
        self.commit()
        self.merge()
        self.assertEqual(self.cli("start", "b", "--request", "x", "--path", self.repo, "--after", "a"), 0, self.err)
        self.assertIn("started b", self.out)

    def test_now_does_not_wait(self):
        after.add("b", "do b", "a", self.repo)
        after.start("b")
        self.assertIsNone(self.record("b")["queued"])

    def test_a_failed_start_waits_again(self):
        after.add("b", "do b", "a", self.repo)
        before = self.record("b")

        def broken(*a, **k):
            work.set_switch("b", "ship", True)
            raise launch.HerdrError("x", "no")
        self.rt.start = broken
        with self.assertRaises(work.WorkError):
            after.start("b")
        self.assertEqual(self.record("b"), dict(before, ship=True, queued=dict(before["queued"], failed=True)))

    def test_a_failed_start_is_not_announced_again(self):
        self.orchestrate()
        after.add("b", "do b", "a", self.repo)
        self.commit()
        self.merge()
        self.assertEqual(self.poll(), ["b: can start: a is merged"])
        real = self.rt.start

        def broken(*a, **k):
            self.assertEqual(self.poll(), [])  # the watch looks on while it starts
            raise launch.HerdrError("x", "no")
        self.rt.start = broken
        with self.assertRaises(work.WorkError):
            after.start("b")
        self.assertEqual(self.poll(), [])  # else the orchestrator would try, and fail, for ever
        self.assertEqual(self.on_board(), ("needs_you", "queued", "its start failed: oke start b --now tries again"))
        self.rt.start = real
        after.start("b")
        self.assertIsNone(self.record("b")["queued"])

    def test_a_chain(self):
        after.add("b", "do b", "a", self.repo)
        after.add("c", "do c", "b", self.repo)
        self.commit()
        self.merge()
        self.assertEqual(self.poll(), ["b: can start: a is merged"])  # not c

    def test_the_one_before_ends_or_is_released(self):
        self.orchestrate()
        after.add("b", "do b", "a", self.repo)
        self.fake_agents([])
        self.assertEqual(self.poll(), ["b: a ended before its work was merged"])
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.on_board()[0], "needs_you")
        self.assertIn("a ended", watch.look("b"))
        self.fake_agents([live("a")])
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.on_board()[0], "queued")
        adopt.release_session("a")
        self.assertEqual(self.poll(), ["b: a was released before its work was merged"])

    def test_merged_then_released(self):
        after.add("b", "do b", "a", self.repo)
        self.commit()
        self.merge()
        self.poll()
        adopt.release_session("a")
        self.assertEqual(self.poll(), [])
        after.start("b")
        self.assertEqual(self.record("b")["worktree"]["base_branch"], "main")

    def test_merged_and_released_before_a_look(self):
        after.add("b", "do b", "a", self.repo)
        self.commit()
        self.merge()
        adopt.release_session("a")
        self.assertEqual(self.poll(), ["b: can start: a is merged"])
        after.start("b")
        self.assertEqual(self.record("b")["worktree"]["base_branch"], "main")

    def test_a_later_session_of_the_name_is_not_waited_for(self):
        after.add("b", "do b", "a", self.repo)
        adopt.release_session("a")
        self.fake_agents([])
        after.add("a", "another", "b", self.repo)
        self.assertEqual(self.poll(), ["b: a was released before its work was merged"])

    def test_a_start_that_was_cut_off_waits_again(self):
        after.add("b", "do b", "a", self.repo)

        class Killed(BaseException):
            pass

        def killed(*a, **k):
            with self.assertRaises(work.WorkError):  # it runs: a second start is refused
                after.start("b")
            self.assertEqual(self.poll(), [])
            raise Killed()
        real, self.rt.start = self.rt.start, killed
        with self.assertRaises(Killed):
            after.start("b")
        self.rt.start = real
        there = os.path.join(self.repo, ".claude", "worktrees", "oke-b")  # what it had made is taken, as each runtime does
        self.rt.worktree_create = lambda *a, **k: {"id": "wt-b", "path": there, "place": "pane-wt"}
        with mock.patch.object(core, "pid_alive", lambda pid: False):
            self.assertEqual(self.on_board()[0], "needs_you")
            self.assertIn("--now tries again", self.on_board()[2])
            self.assertEqual(self.cli("start", "b", "--now"), 0, self.err)
        b = self.record("b")
        self.assertEqual((b["request"], b["queued"], "start" in b, "waiting" in b), ("do b", None, False, False))

    def test_a_failed_look_is_no_news(self):
        after.add("b", "do b", "a", self.repo)
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        self.assertEqual(self.poll(), [])
        self.assertNotIn("ended", watch.look("b"))
        self.commit()
        self.merge()
        self.assertEqual(self.poll(), ["b: can start: a is merged"])

    def test_without_a_watch_the_board_says_so(self):
        after.add("b", "do b", "a", self.repo)
        group, _, line = self.on_board()
        self.assertEqual(group, "needs_you")
        self.assertIn("no orchestrator watches", line)
        self.assertIn("starts once a is merged", board.text(board.board()))

    def test_what_is_refused(self):
        os.makedirs(self.path("plain"))
        launch.start("plain", "x", self.path("plain"))
        for name, first in (("b", "nobody"), ("b", "plain"), ("a", "plain"), ("a", "a"), ("B!", "a")):
            with self.assertRaises(work.WorkError):
                after.add(name, "x", first, self.repo)
        after.add("b", "x", "a", self.repo)
        with self.assertRaises(work.WorkError):
            after.add("b", "x", "a", self.repo)
        self.assertEqual(self.cli("start", "b", "--now", "--after", "a"), 1)
        self.assertEqual(self.cli("attach", "b"), 1)
        self.assertIn("has not started", self.err)
        self.assertEqual(self.cli("close", "b"), 0)
        self.assertIn("nothing was closed", self.out)
        self.assertEqual(self.cli("sessions"), 0)
        self.assertIn("waits for a", self.out)
        self.assertEqual(self.cli("release", "b"), 0, self.err)
        self.assertNotIn("b", work.load_work()["sessions"])
        self.assertFalse(work.has_history("b"))

    def test_another_repository_starts_from_its_own_branch(self):
        other = self.git_repo("other")
        self.git(other, "branch", "-M", "dev")
        after.add("b", "x", "a", other)
        self.commit()
        self.merge()
        self.poll()
        after.start("b")
        self.assertEqual(self.record("b")["worktree"]["base_branch"], "dev")


if __name__ == "__main__":
    unittest.main()
