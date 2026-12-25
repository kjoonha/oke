import io
import os
import unittest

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

    def test_not_merged_stays_and_nothing_is_said(self):
        self.commit()
        self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")
        self.assertTrue(os.path.isdir(self.wt))
        self.assertIn("oke/a", self.branches())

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
