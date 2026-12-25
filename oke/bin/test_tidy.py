import io
import os
import unittest
from unittest import mock

import launch
import work
from test_after import AfterBase, live


class TestTidy(AfterBase):
    """`oke close` of a session whose work is merged removes the worktree and the branch OKe made for it."""

    def setUp(self):
        super(TestTidy, self).setUp()
        self.fake_agents([])

    def branches(self):
        code, out, _ = launch.runtime_herdr.git("-C", self.repo, "branch", "--format=%(refname:short)")
        return out.split()

    def kept(self, why):
        said = launch.close("a")
        self.assertIn(why, said)
        self.assertTrue(os.path.isdir(self.wt))
        self.assertIn("oke/a", self.branches())

    def put(self, name, text=u"x"):
        path = os.path.join(self.wt, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with io.open(path, "w") as f:
            f.write(text)

    def test_merged_and_clean_goes(self):
        self.commit()
        self.merge()
        said = launch.close("a")
        self.assertIn("removed its worktree and the branch oke/a: all of it is in main", said)
        self.assertFalse(os.path.exists(self.wt))
        self.assertEqual(self.branches(), ["main"])
        self.assertTrue(self.record("a")["closed"])
        self.assertEqual(self.record("a")["span"] is not None, True)  # its diff still shows
        self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")

    def test_what_is_not_merged_stays_and_the_close_says_so(self):
        self.commit()
        self.kept("not all of its commits are in main")
        self.merge()
        self.commit("later.txt")
        self.kept("not all of its commits are in main")

    def test_a_changed_file_stays(self):
        self.commit()
        self.merge()
        self.change()
        self.kept("a.txt")

    def test_a_session_that_changed_nothing_leaves_nothing(self):
        self.assertIn("removed its worktree and the branch oke/a", launch.close("a"))
        self.assertEqual(self.branches(), ["main"])

    def test_commits_on_no_branch_stay(self):
        self.git(self.wt, "checkout", "-q", "--detach")
        self.commit()
        self.kept("not all of its commits are in main")

    def test_a_base_branch_that_is_gone_keeps_it(self):
        self.commit()
        self.git(self.repo, "branch", "-m", "main", "trunk")
        self.kept("main is no branch any more")

    def test_a_locked_worktree_stays(self):
        self.commit()
        self.merge()
        self.git(self.repo, "worktree", "lock", self.wt)
        self.kept("locked")

    def test_a_file_git_does_not_know_stays(self):
        self.commit()
        self.merge()
        self.put("notes.txt")
        self.kept("notes.txt")

    def test_an_ignored_file_that_is_no_cache_stays(self):
        self.put(".gitignore", u".env\nnode_modules/\n")
        self.commit()
        self.merge()
        self.put("web/node_modules/x/index.js")
        self.put(".env")
        self.kept(".env")
        os.remove(os.path.join(self.wt, ".env"))
        self.assertIn("removed its worktree", launch.close("a"))  # a cache alone is no reason to keep it

    def test_an_ignored_file_in_a_tracked_folder_named_like_a_cache_stays(self):
        self.put(".gitignore", u".env\n")
        self.commit("build.txt")
        self.put("build/tool.sh")
        self.commit("more.txt")
        self.merge()
        self.put("build/.env")
        self.kept("build/.env")

    def test_a_change_git_was_told_to_overlook_stays(self):
        self.commit()
        self.merge()
        self.git(self.wt, "update-index", "--skip-worktree", "a.txt")
        self.change()
        self.kept("a.txt")

    def test_an_ended_session_that_shares_the_folder_keeps_it(self):
        self.commit()
        self.merge()
        launch.start("b", "do b", self.wt, worktree="here")
        self.kept("b works in it")

    def test_what_a_removal_cut_short_leaves_goes_too(self):
        # an ending process held a file: git had dropped the worktree and left a part of the folder
        self.commit()
        self.merge()
        remove = launch.runtime_herdr.git_worktree_remove

        def cut_short(path, main=None):
            remove(path, main)
            self.put("node_modules/x.js")
            self.put(".git")
            raise launch.HerdrError("worktree_failed", "Directory not empty")
        with mock.patch("runtime_herdr.git_worktree_remove", cut_short):
            self.assertIn("removed its worktree and the branch oke/a", launch.close("a"))
        self.assertFalse(os.path.exists(self.wt))

    def test_a_removal_git_refuses_is_not_forced_when_its_list_cannot_be_read(self):
        self.commit()
        self.merge()
        self.git(self.repo, "worktree", "lock", self.wt)
        with mock.patch("runtime_herdr.worktree_list", return_value=[]):
            self.kept("locked")

    def test_a_cache_in_a_tracked_folder_named_like_one_goes(self):
        self.put(".gitignore", u"node_modules/\n")
        self.commit("build.txt")
        self.put("build/tool.py")
        self.commit("more.txt")
        self.merge()
        self.put("build/node_modules/x.js")
        self.assertIn("removed its worktree", launch.close("a"))

    def test_a_queued_session_that_will_work_in_the_folder_keeps_it(self):
        self.commit()
        self.merge()
        data = work.load_work()
        data["sessions"]["q"] = {"name": "q", "path": self.wt, "cwd": None}
        work.save_work(data)
        self.kept("q works in it")

    def test_a_session_started_from_a_commit_says_no_wrong_reason(self):
        data = work.load_work()
        data["sessions"]["a"]["worktree"]["base_branch"] = "0" * 40
        work.save_work(data)
        self.kept("it started from no branch")

    def test_another_session_that_works_in_it_keeps_it(self):
        self.commit()
        self.merge()
        self.fake_agents([dict(live("someone"), cwd=os.path.join(self.wt))])
        self.kept("another session works in it")

    def test_a_worktree_oke_did_not_make_stays(self):
        self.commit()
        self.merge()
        other = os.path.join(self.tmp, "mine")
        self.git(self.repo, "worktree", "move", self.wt, other)
        data = work.load_work()
        data["sessions"]["a"]["worktree"]["path"] = other
        work.save_work(data)
        self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")
        self.assertTrue(os.path.isdir(other))

    def test_a_worktree_removed_already_takes_its_merged_branch(self):
        self.commit()
        self.merge()
        self.git(self.repo, "worktree", "remove", self.wt)
        self.assertIn("removed the branch oke/a: all of it is in main", launch.close("a"))
        self.assertEqual(self.branches(), ["main"])


if __name__ == "__main__":
    unittest.main()
