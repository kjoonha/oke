import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest

import adopt
import board
import config
import core
import diff
import hooks
import launch
import work
from test_board import BoardBase
from worktestutil import template

NEW = u"\uc0c8 \ud30c\uc77c.txt"  # a Korean name with a space


class DiffBase(BoardBase):
    """A repository `repo` on `main`, and session alpha in the worktree `wt` on branch oke/alpha."""

    def setUp(self):
        super(DiffBase, self).setUp()
        self.repo, self.wt = self.path("repo"), self.path("wt")
        self.start = self.copy_start(self.tmp)
        self.session(path=self.repo, repo=self.repo, cwd=self.wt, start_commit=self.start,
                     worktree={"path": self.wt, "branch": "oke/alpha", "base_branch": "main"})

    def copy_start(self, into):
        """`repo` and its worktree `wt` as every test begins, copied into the folder `into`; the start commit."""
        def build(folder):
            repo = os.path.join(folder, "repo")
            os.makedirs(repo)
            self.git(repo, "init", "-q")
            self.git(repo, "commit", "-q", "--allow-empty", "-m", "init")
            self.git(repo, "branch", "-M", "main")
            self.git(repo, "config", "core.autocrlf", "false")
            self.put(repo, "a.txt", "one\n")
            self.put(repo, "gone.txt", "bye\n")
            self.commit(repo, "start")
            self.git(repo, "worktree", "add", "-b", "oke/alpha", os.path.join(folder, "wt"))
            return self.out_of(repo, "rev-parse", "HEAD")
        source, start = template("diff", build)
        for name in ("repo", "wt"):
            shutil.copytree(os.path.join(source, name), os.path.join(into, name))
        # a worktree and its repository name each other by absolute path: point the copies at each other
        for link in (("wt", ".git"), ("repo", ".git", "worktrees", "wt", "gitdir")):
            path = os.path.join(into, *link)
            with io.open(path, encoding="utf-8", newline="") as f:
                text = f.read()
            moved = text.replace(source.replace(os.sep, "/"), into.replace(os.sep, "/"))
            self.assertNotEqual(moved, text, path)
            with io.open(path, "r+", encoding="utf-8", newline="") as f:  # git hides wt/.git: "w" cannot open it
                f.write(moved)
                f.truncate()
        return start

    def put(self, folder, name, text):
        with io.open(os.path.join(folder, name), "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def commit(self, folder, message):
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-q", "-m", message)

    def out_of(self, folder, *args):
        return subprocess.check_output(["git"] + list(args), cwd=folder).decode("utf-8").strip()

    def two_commits(self, wt):
        self.put(wt, "a.txt", "one\ntwo\n")
        self.commit(wt, "c1")
        self.put(wt, "b.txt", "b\n")
        self.commit(wt, "c2")

    def copy_two_commits(self):
        """two_commits(self.wt), copied: only what they add, so what a test did to the repository stays."""
        def build(folder):
            self.copy_start(folder)
            self.two_commits(os.path.join(folder, "wt"))
        source = template("work_on", build)[0]
        git, made = os.path.join(self.repo, ".git"), os.path.join(source, "repo", ".git")
        ref = os.path.join("refs", "heads", "oke", "alpha")
        with io.open(os.path.join(git, ref), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), self.start, "the copy is only right on top of the start commit")

        def new_only(a, b):  # git's objects are read-only, and the ones already there are the same
            if not os.path.exists(b):
                shutil.copy2(a, b)
        shutil.copytree(os.path.join(made, "objects"), os.path.join(git, "objects"), copy_function=new_only,
                        dirs_exist_ok=True)
        for name in (ref, os.path.join("logs", ref)):
            shutil.copyfile(os.path.join(made, name), os.path.join(git, name))
        shutil.copytree(os.path.join(made, "worktrees", "wt"), os.path.join(git, "worktrees", "wt"),
                        ignore=shutil.ignore_patterns("gitdir"), dirs_exist_ok=True)
        self.put(self.wt, "a.txt", "one\ntwo\n")
        self.put(self.wt, "b.txt", "b\n")

    def work_on(self):
        """Two commits, then a change, a new file and a deletion not committed."""
        self.copy_two_commits()
        self.put(self.wt, "a.txt", "one\ntwo\nthree\n")
        self.put(self.wt, NEW, "n\n")
        os.remove(os.path.join(self.wt, "gone.txt"))

    def files(self):
        return dict((f["path"], f) for f in diff.summary("alpha")["files"])


class TestSummary(DiffBase):
    def test_commits_and_uncommitted_as_one(self):
        self.work_on()
        before = [self.out_of(self.wt, *a) for a in (("rev-parse", "HEAD"), ("status", "--porcelain"),
                                                    ("for-each-ref",), ("diff", "--cached"))]
        got = self.files()
        self.assertEqual(sorted(got), sorted(["a.txt", "b.txt", "gone.txt", NEW]))
        self.assertEqual([(got[p]["status"], got[p]["added"], got[p]["removed"], got[p]["committed"])
                          for p in ("a.txt", "b.txt", "gone.txt", NEW)],
                         [("M", 2, 0, False), ("A", 1, 0, True), ("D", 0, 1, False), ("A", 1, 0, False)])
        after = [self.out_of(self.wt, *a) for a in (("rev-parse", "HEAD"), ("status", "--porcelain"),
                                                   ("for-each-ref",), ("diff", "--cached"))]
        self.assertEqual(before, after)  # looking changes nothing of the session's

    def test_staged_unstaged_and_new_files_are_all_in_it(self):
        self.put(self.wt, "a.txt", "one\nstaged\n")
        self.put(self.wt, "staged.txt", "s\n")
        self.git(self.wt, "add", "a.txt", "staged.txt")
        self.put(self.wt, "a.txt", "one\nstaged\nunstaged\n")  # both in one file
        self.put(self.wt, "new.txt", "n\n")
        got = self.files()
        self.assertEqual(sorted(got), ["a.txt", "new.txt", "staged.txt"])
        self.assertEqual((got["a.txt"]["added"], [f["committed"] for f in got.values()]), (2, [False] * 3))
        self.assertEqual(self.out_of(self.wt, "diff", "--cached", "--name-only").split(), ["a.txt", "staged.txt"])

    def test_nothing_changed_yet(self):
        self.assertEqual(diff.summary("alpha")["files"], [])

    def test_main_moving_on_is_not_the_sessions_work(self):
        self.work_on()
        self.put(self.repo, "other.txt", "x\n")
        self.commit(self.repo, "someone else's")
        self.assertNotIn("other.txt", self.files())
        self.commit(self.wt, "c3")
        self.git(self.wt, "rebase", "-q", "main")
        self.assertEqual(sorted(self.files()), sorted(["a.txt", "b.txt", "gone.txt", NEW]))

    def test_after_the_merge_and_the_cleanup(self):
        self.work_on()
        self.commit(self.wt, "c3")
        diff.note("alpha")  # as the turn ends
        self.git(self.repo, "merge", "-q", "oke/alpha")
        diff.note("alpha")  # merged: nothing of its own to note, the last pair stays
        self.assertEqual(len(self.files()), 4)  # the worktree is still there
        self.git(self.repo, "worktree", "remove", self.wt)
        self.git(self.repo, "branch", "-D", "oke/alpha")
        self.put(self.repo, "later.txt", "x\n")
        self.commit(self.repo, "later")
        self.assertEqual(sorted(self.files()), sorted(["a.txt", "b.txt", "gone.txt", NEW]))

    def test_a_commit_made_and_merged_after_the_last_note(self):
        self.work_on()
        self.commit(self.wt, "c3")
        diff.note("alpha")
        self.put(self.wt, "last.txt", "x\n")
        self.commit(self.wt, "c4")
        self.git(self.repo, "merge", "-q", "oke/alpha")  # no turn ended, no popup came in between
        self.assertIn("last.txt", self.files())
        self.git(self.repo, "worktree", "remove", self.wt)
        self.assertIn("last.txt", self.files())  # the branch is still there
        self.assertFalse(diff.summary("alpha")["as_noted"])
        self.git(self.repo, "branch", "-D", "oke/alpha")
        got = diff.summary("alpha")
        self.assertTrue(got["as_noted"])  # what OKe saw last, and it says so
        self.assertIn("as OKe last saw it", diff.text(got))

    def test_committed_and_merged_with_nothing_noted(self):
        self.work_on()
        self.commit(self.wt, "c3")
        self.git(self.repo, "merge", "-q", "oke/alpha")
        self.assertEqual(len(self.files()), 4)

    def others(self, where, name="other.txt"):
        self.put(where, name, "x\n")
        self.commit(where, "someone else's " + name)

    def test_a_rebase_on_the_remote_while_local_main_is_behind(self):
        remote = self.path("remote")
        self.git(self.tmp, "clone", "-q", self.repo, remote)
        self.others(remote)
        self.git(self.repo, "remote", "add", "origin", remote)
        self.git(self.repo, "fetch", "-q", "origin")
        self.git(self.repo, "branch", "--set-upstream-to=origin/main", "main")
        self.work_on()
        self.commit(self.wt, "c3")
        self.git(self.wt, "rebase", "-q", "origin/main")
        self.assertNotIn("other.txt", self.files())
        self.assertEqual(len(self.files()), 4)

    def test_merged_and_moved_on_to_main_with_a_file_left(self):
        self.work_on()
        self.commit(self.wt, "c3")
        diff.note("alpha")
        self.git(self.repo, "merge", "-q", "oke/alpha")
        self.others(self.repo)
        self.git(self.wt, "merge", "-q", "--ff-only", "main")
        clean = sorted(self.files())
        self.assertEqual(len(clean), 4)
        self.put(self.wt, "left.txt", "x\n")
        got = self.files()
        self.assertEqual(sorted(got), sorted(clean + ["left.txt"]))
        self.assertEqual([p for p in got if not got[p]["committed"]], ["left.txt"])

    def test_only_moved_on_to_main(self):
        self.others(self.repo)
        self.git(self.wt, "merge", "-q", "--ff-only", "main")
        self.assertEqual(self.files(), {})  # it committed nothing: none of this is its work

    def test_a_commit_taken_back_is_not_its_work(self):
        self.put(self.wt, "b.txt", "b\n")
        self.commit(self.wt, "c1")
        self.git(self.wt, "reset", "-q", "--hard", "HEAD~1")
        self.assertEqual(self.files(), {})

    def test_what_git_cannot_add_is_left_out_and_named(self):
        self.work_on()
        inner = os.path.join(self.wt, "inner")
        os.makedirs(inner)
        self.git(inner, "init", "-q")  # a repository with no commit: git add refuses everything for it
        self.put(inner, "x.txt", "x\n")
        got = diff.summary("alpha")
        self.assertEqual(len(got["files"]), 4)
        self.assertEqual(got["left_out"], ["inner/"])
        self.assertIn("left out, git could not read: inner/", diff.text(got))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_a_file_named_nul(self):
        self.work_on()
        path = u"\\\\?\\" + os.path.join(os.path.realpath(self.wt), "nul")  # what a stray `> nul` of Git Bash leaves
        with open(path, "w") as f:
            f.write("x")
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        got = diff.summary("alpha")
        os.remove(path)
        self.assertEqual((len(got["files"]), got["left_out"]), (4, ["nul"]))

    def test_the_users_git_settings_hide_nothing_and_break_nothing(self):
        for k, v in (("status.showUntrackedFiles", "no"), ("core.autocrlf", "true"), ("core.safecrlf", "true"),
                     ("core.splitIndex", "true"), ("log.showSignature", "true")):
            self.git(self.repo, "config", k, v)
        self.put(self.wt, "new.txt", "x\n")
        self.assertEqual(list(self.files()), ["new.txt"])
        git_dir = self.out_of(self.wt, "rev-parse", "--absolute-git-dir")
        before = sorted(os.listdir(git_dir))
        s = diff.summary("alpha")
        self.assertEqual(sorted(os.listdir(git_dir)), before)
        self.assertTrue(diff._one_commit("alpha", self.repo, s["base"], s["head"], s["to"]))

    def test_the_worktree_gone_and_nothing_noted(self):
        self.git(self.repo, "worktree", "remove", self.wt)
        self.git(self.repo, "branch", "-D", "oke/alpha")
        with self.assertRaises(work.WorkError) as c:
            diff.summary("alpha")
        self.assertIn("worktree is gone", str(c.exception))

    def test_commits_git_no_longer_has(self):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["alpha"]["span"] = {"base": "1" * 40, "head": "2" * 40}
            work.save_work(data)
        self.git(self.repo, "worktree", "remove", self.wt)
        with self.assertRaises(work.WorkError) as c:
            diff.summary("alpha")
        self.assertIn("no longer has", str(c.exception))

    def test_a_rename_and_a_binary(self):
        self.git(self.wt, "mv", "gone.txt", "kept.txt")
        with open(os.path.join(self.wt, "x.bin"), "wb") as f:
            f.write(b"\0\1\2" * 10)
        got = self.files()
        self.assertEqual((got["kept.txt"]["status"], got["kept.txt"]["old"]), ("R", "gone.txt"))
        self.assertEqual((got["x.bin"]["added"], got["x.bin"]["removed"]), (None, None))

    def test_adopted_with_no_transcript_from_the_commit_it_was_adopted_on(self):
        """With no transcript to say when it began, what came before the adoption is not its work, unless it is not
        committed yet."""
        self.put(self.repo, "before.txt", "x\n")
        self.commit(self.repo, "before")
        self.put(self.repo, "a.txt", "one\nedited before\n")
        os.environ.setdefault("CLAUDE_CONFIG_DIR", self.path("conf"))
        adopt.adopt("gamma", None, {"CLAUDE_CODE_SESSION_ID": "sid-g"}, self.repo)
        self.put(self.repo, "c.txt", "c\n")
        self.commit(self.repo, "after")
        self.assertEqual(sorted(f["path"] for f in diff.summary("gamma")["files"]), ["a.txt", "c.txt"])

    def test_in_the_folder_itself(self):
        self.session("beta", path=self.repo, repo=self.repo, cwd=self.repo, start_commit=self.start)
        self.put(self.repo, "b.txt", "b\n")
        self.commit(self.repo, "c")
        self.assertEqual([f["path"] for f in diff.summary("beta")["files"]], ["b.txt"])

    def test_who_has_one(self):
        # adopted before OKe noted where an adopted session began: nothing to start a diff from
        self.session("gamma", adopted=True, repo=self.repo, cwd=self.repo)
        self.session("delta", adopted=True, repo=self.repo, cwd=self.repo, start_commit=self.start)
        rows = dict((r["name"], r["diff"]) for r in board.rows())
        self.assertEqual(rows, {"alpha": True, "gamma": False, "delta": True})
        with self.assertRaises(work.WorkError) as c:
            diff.summary("gamma")
        self.assertIn("where its work began", str(c.exception))


class TestPatches(DiffBase):
    def patches(self, *only, **kw):
        s = diff.summary("alpha")
        return dict((p["path"], p) for p in diff.patches("alpha", s["base"], s["to"], only or None, **kw))

    def test_hunks_of_one_file_or_all(self):
        self.work_on()
        self.assertEqual(self.patches("a.txt"), {"a.txt": {"path": "a.txt", "cut": False,
                                                          "patch": "@@ -1,1 +1,3 @@\n one\n+two\n+three\n"}})
        self.assertEqual(self.patches(NEW)[NEW]["patch"], "@@ -0,0 +1,1 @@\n+n\n")
        self.assertEqual(len(self.patches()), 4)

    def test_the_users_git_settings_do_not_change_it(self):
        self.work_on()
        for k, v in (("diff.noprefix", "true"), ("color.ui", "always"), ("diff.external", "no-such-program"),
                     ("diff.context", "0")):
            self.git(self.repo, "config", k, v)
        self.assertEqual(self.patches("a.txt")["a.txt"]["patch"], "@@ -1,1 +1,3 @@\n one\n+two\n+three\n")

    def test_a_renamed_file_and_a_folder_that_took_its_name(self):
        self.put(self.wt, "k", "kept line\n" * 5)
        self.commit(self.wt, "k")
        self.git(self.repo, "merge", "-q", "oke/alpha")  # `k` is on main now
        self.git(self.wt, "mv", "k", "z")
        os.makedirs(os.path.join(self.wt, "k"))
        self.put(os.path.join(self.wt, "k"), "b", "not z\n")
        self.commit(self.wt, "z")
        self.assertEqual(self.patches("z")["z"]["patch"], "")  # only renamed
        self.assertEqual(self.patches("k/b")["k/b"]["patch"], "@@ -0,0 +1,1 @@\n+not z\n")

    def test_blank_lines_are_kept(self):
        self.git(self.repo, "config", "diff.suppressBlankEmpty", "true")
        self.put(self.wt, "a.txt", "one\n\ntwo\n")
        self.commit(self.wt, "c")
        self.git(self.repo, "merge", "-q", "oke/alpha")
        self.put(self.wt, "a.txt", "one\n\ntwo\nthree\n")
        self.commit(self.wt, "d")
        self.assertEqual(self.patches("a.txt")["a.txt"]["patch"], "@@ -1,3 +1,4 @@\n one\n \n two\n+three\n")

    def test_a_name_git_would_read_as_a_pattern(self):
        self.put(self.wt, "[a].txt", "x\n")
        self.put(self.wt, "a", "y\n")
        self.assertEqual(list(self.patches("[a].txt")), ["[a].txt"])

    def test_a_long_one_is_cut_to_whole_hunks_that_parse(self):
        self.put(self.wt, "a.txt", "one\n" + "line\n" * 5000)
        got = self.patches("a.txt", limit=1000)["a.txt"]
        self.assertTrue(got["cut"])
        self.assertLessEqual(len(got["patch"]), 1000)
        head, body = got["patch"].split("\n", 1)
        lines = body.splitlines()
        self.assertEqual(head, "@@ -1,1 +1,%d @@" % len(lines))
        self.assertEqual(set(l[0] for l in lines), {" ", "+"})

    def test_control_characters_cannot_reach_the_terminal(self):
        self.put(self.wt, "esc.txt", u"a\x1b[31mb\tc\n")
        self.assertEqual(self.patches("esc.txt")["esc.txt"]["patch"], u"@@ -0,0 +1,1 @@\n+a\ufffd[31mb\tc\n")


class TestNote(DiffBase):
    def span(self):
        return work.load_work()["sessions"]["alpha"].get("span")

    def test_noted_only_while_the_branch_has_its_own(self):
        diff.note("alpha")
        self.assertIsNone(self.span())
        self.work_on()
        diff.note("alpha")
        self.assertEqual(self.span(), {"base": self.start, "head": self.out_of(self.wt, "rev-parse", "HEAD")})

    def test_a_popup_notes_it_also_with_the_switches_off(self):
        self.work_on()
        for event, given in ((hooks.pre_tool_use, {"tool_name": "AskUserQuestion", "tool_input": {"questions": []}}),
                             (hooks.permission_request, {"tool_name": "Bash", "tool_input": {"command": "git merge"}})):
            with core.locked("work"):
                data = work.load_work()
                data["sessions"]["alpha"]["span"] = None
                work.save_work(data)
            self.assertIsNone(event(given, {"OKE_WORK": "alpha"}))
            self.assertIsNotNone(self.span())

    def test_a_note_that_fails_never_stops_the_popup(self):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["alpha"]["worktree"] = {"path": 5, "base_branch": ["x"]}
            work.save_work(data)
        self.assertIsNone(hooks.pre_tool_use({"tool_name": "AskUserQuestion", "tool_input": {}}, {"OKE_WORK": "alpha"}))

    def test_cli(self):
        self.work_on()
        self.assertEqual(self.cli("diff", "alpha", "--note"), 0, self.err)
        self.assertIsNotNone(self.span())
        self.assertEqual(self.cli("diff", "alpha"), 0, self.err)
        self.assertIn("a.txt  +2 -0  (not committed)", self.out)
        self.assertEqual(self.cli("diff", "alpha", "--json"), 0, self.err)
        s = json.loads(self.out)
        self.assertEqual(self.cli("diff", "alpha", "--patch", "--json", "--file", NEW, "--from", s["base"], "--to", s["to"]), 0,
                         self.err)
        self.assertEqual([p["path"] for p in json.loads(self.out)], [NEW])


class TestTool(DiffBase):
    def config(self, tool):
        core.write_json_atomic(os.path.join(self.home, "config.json"), {"diff_tool": tool})

    def recorder(self, code=0):
        """A program that writes down its arguments and folder."""
        script, log = self.path("tool.py"), self.path("tool.json")
        with io.open(script, "w", encoding="utf-8") as f:
            f.write(u"import json, os, sys\njson.dump([sys.argv[1:], os.getcwd()], open(%r, 'w'))\nsys.exit(%d)\n"
                    % (log, code))
        return [sys.executable, script], log

    def ran(self, log):
        deadline = time.time() + 20
        while time.time() < deadline:
            got = core.read_json(log, None)
            if got:
                return got
            time.sleep(0.05)
        self.fail("the tool did not run")

    def test_which_tool(self):
        for value, tool in ((None, "board"), ("gitk", "gitk"), ("git gui", "git gui"), ("emacs", "board"), ([], "board"),
                            (["x", "{base}"], "command"), ([1], "board")):
            self.config(value)
            self.assertEqual(diff.tool_of(config.load())[0], tool)
        self.config("gitk")
        self.assertEqual(board.header()["diff_tool"], "gitk")

    def test_a_program_gets_one_commit_with_everything(self):
        self.work_on()
        argv, log = self.recorder()
        self.config(argv + ["{base}..{commit}"])
        refs = self.out_of(self.repo, "for-each-ref")
        self.assertEqual(self.cli("diff", "alpha", "--open"), 0, self.err)
        args, cwd = self.ran(log)
        base, commit = args[0].split("..")
        self.assertEqual(base, self.start)
        self.assertEqual(self.out_of(self.repo, "rev-parse", commit + "^"), self.start)  # one commit, on the base
        self.assertEqual(self.out_of(self.repo, "show", commit + ":a.txt").split(), ["one", "two", "three"])
        self.assertEqual(self.out_of(self.repo, "for-each-ref"), refs)
        self.assertEqual(os.path.normcase(os.path.realpath(cwd)), os.path.normcase(os.path.realpath(self.wt)))

    def test_one_that_does_not_start_says_so(self):
        self.addCleanup(setattr, diff, "START_WAIT", diff.START_WAIT)
        diff.START_WAIT = 60  # on a busy computer Python alone takes more than a second to start, and to fail
        self.work_on()
        self.config(["no-such-program-oke", "{commit}"])
        self.assertEqual(self.cli("diff", "alpha", "--open"), 1)
        self.assertIn("no-such-program-oke", self.err)
        argv, _ = self.recorder(code=3)
        self.config(argv)
        self.assertEqual(self.cli("diff", "alpha", "--open"), 1)
        self.assertIn("3", self.err)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_a_launcher_that_leaves_its_program_running_is_no_failure(self):
        # Git for Windows' gitk.exe starts wish, does not wait, and exits with its code so far: 259, still active
        self.work_on()
        argv, _ = self.recorder(code=259)
        self.config(argv)
        self.assertEqual(self.cli("diff", "alpha", "--open"), 0, self.err)

    def test_no_window_is_opened_where_nobody_would_see_it(self):
        self.work_on()
        self.addCleanup(setattr, diff, "has_screen", diff.has_screen)
        diff.has_screen = lambda: False
        for tool in ("gitk", "git gui"):
            self.config(tool)
            self.assertEqual(self.cli("diff", "alpha", "--open"), 1)
            self.assertIn("no screen", self.err)
        argv, log = self.recorder()
        self.config(argv)  # the person's own command may well need none
        self.assertEqual(self.cli("diff", "alpha", "--open"), 0, self.err)
        self.ran(log)

    def test_the_copy_git_gui_opens(self):
        self.work_on()
        s = diff.summary("alpha")
        copy = diff.staged_copy("alpha", s["base"], s["to"])
        status = self.out_of(copy, "-c", "core.quotepath=off", "status", "--porcelain").splitlines()
        self.assertEqual(sorted(status), sorted(["M  a.txt", "A  b.txt", "D  gone.txt", 'A  "%s"' % NEW]))
        self.git(copy, "commit", "-q", "-m", "pressed by mistake")
        self.assertEqual(self.out_of(self.repo, "log", "--format=%s", "main"), "start\ninit")
        self.assertEqual(len(self.out_of(self.repo, "worktree", "list").splitlines()), 2)  # git knows of no copy
        core.write_json_atomic(os.path.join(copy, ".git", "oke-pid"), 0)  # its program has ended
        again = diff.staged_copy("alpha", s["base"], s["to"])
        self.assertFalse(os.path.exists(copy))  # the one before is cleared
        self.assertTrue(os.path.exists(os.path.join(again, "a.txt")))

    def test_a_copy_about_to_open_is_not_cleared(self):
        self.work_on()
        s = diff.summary("alpha")
        copy = diff.staged_copy("alpha", s["base"], s["to"])
        starting = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(starting.communicate)
        self.assertEqual(core.read_json(os.path.join(copy, ".git", "oke-pid"), None), os.getpid())
        core.write_json_atomic(os.path.join(copy, ".git", "oke-pid"), starting.pid)  # as another `oke diff --open`
        diff.staged_copy("alpha", s["base"], s["to"])
        self.assertTrue(os.path.exists(os.path.join(copy, "a.txt")))

    def test_release_clears_the_copies(self):
        self.work_on()
        s = diff.summary("alpha")
        copy = diff.staged_copy("alpha", s["base"], s["to"])
        core.write_json_atomic(os.path.join(copy, ".git", "oke-pid"), 0)
        self.assertEqual(self.cli("release", "alpha"), 0, self.err)
        self.assertFalse(os.path.exists(copy))


class TestStart(BoardBase):
    def test_the_start_commit_is_recorded(self):
        repo = self.git_repo("r")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode().strip()
        self.assertEqual(launch.start_commit(repo, None), head)
        self.assertEqual(launch.start_commit(repo, "no-such-branch"), head)
        self.assertIsNone(launch.start_commit(self.tmp, None))


if __name__ == "__main__":
    unittest.main()
