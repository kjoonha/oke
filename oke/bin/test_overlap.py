import io
import os
import unittest
from unittest import mock

import board
import overlap
import watch
import work
from test_board import BoardBase


class TestOverlap(BoardBase):
    def setUp(self):
        super(TestOverlap, self).setUp()
        self.repo = self.git_repo("repo")
        self.git(self.repo, "branch", "-M", "main")
        for f in ("a.txt", "b.txt"):
            self.put(self.repo, f, "one\n")
        self.commit(self.repo)
        for patch in (mock.patch.object(overlap, "FRESH", 0),):
            patch.start()
            self.addCleanup(patch.stop)
        self.a, self.b = self.tree("a"), self.tree("b")

    def tree(self, name, status="idle"):
        folder = self.path("wt-" + name)
        self.git(self.repo, "worktree", "add", "-b", "oke/" + name, folder, "main")
        self.session(name, status, path=self.repo, repo=self.repo, cwd=folder,
                     worktree={"path": folder, "branch": "oke/" + name, "base_branch": "main"})
        return folder

    def put(self, folder, name, text):
        with io.open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, folder):
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-qm", "x")

    def found(self):
        return overlap.of(work.load_work())

    def test_committed_uncommitted_and_new_files(self):
        self.assertEqual(self.found(), {})
        self.put(self.a, "a.txt", "two\n")
        self.commit(self.a)
        self.put(self.a, "new.txt", "x")
        self.put(self.b, "b.txt", "two\n")
        self.assertEqual(self.found(), {})
        self.put(self.b, "a.txt", "three\n")
        self.put(self.b, "new.txt", "y")
        both = ["a.txt", "new.txt"]
        self.assertEqual(self.found(), {"a": [{"name": "b", "files": both}], "b": [{"name": "a", "files": both}]})

    def test_merged_work_overlaps_no_more_once_the_other_has_it(self):
        self.put(self.a, "a.txt", "two\n")
        self.commit(self.a)
        self.git(self.repo, "merge", "-q", "oke/a")
        self.put(self.b, "a.txt", "three\n")
        self.assertEqual(self.found(), {})  # a has nothing left to merge

    def test_what_both_took_from_the_base_is_no_overlap(self):
        self.put(self.repo, "a.txt", "main\n")
        self.commit(self.repo)
        for folder in (self.a, self.b):
            self.git(folder, "merge", "-q", "main")
            self.put(folder, os.path.basename(folder), "x")
        self.assertEqual(self.found(), {})

    def test_sessions_in_one_folder_are_left_out(self):
        for name in ("c", "d"):
            self.session(name, repo=self.repo, cwd=self.repo, adopted=True, start_commit="HEAD~1")
        self.put(self.repo, "z.txt", "x")
        self.assertEqual(self.found(), {})
        self.put(self.a, "z.txt", "y")
        self.assertEqual([o["name"] for o in self.found()["a"]], ["c", "d"])

    def test_a_missing_folder_or_a_broken_repository_is_no_failure(self):
        self.put(self.a, "a.txt", "2")
        self.session("gone", repo=self.path("nowhere"), start_commit="x")
        self.session("lost", repo=self.repo, worktree={"path": self.path("no"), "branch": "no", "base_branch": "main"})
        self.assertEqual(self.found(), {})

    def test_the_list_is_kept_a_while(self):
        with mock.patch.object(overlap, "FRESH", 30):
            self.assertEqual(self.found(), {})
            self.put(self.a, "a.txt", "2")
            self.put(self.b, "a.txt", "3")
            self.assertEqual(self.found(), {})
        self.assertEqual(sorted(self.found()), ["a", "b"])

    def test_the_board_and_look_say_it(self):
        self.put(self.a, "a.txt", "2")
        self.put(self.b, "a.txt", "3")
        self.session("c")
        rows = dict((r["name"], r["overlaps"]) for r in board.rows())
        self.assertEqual(rows, {"a": [{"name": "b", "files": ["a.txt"]}], "b": [{"name": "a", "files": ["a.txt"]}],
                                "c": []})
        self.assertIn("same files as b: a.txt", board.text(board.board()))
        self.assertIn("same files as b: a.txt", watch.look("a"))
        self.assertNotIn("same files", watch.look("c"))


if __name__ == "__main__":
    unittest.main()
