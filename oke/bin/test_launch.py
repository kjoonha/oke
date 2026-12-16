import json
import os
import shutil
import unittest

import core
import launch
import work
from worktestutil import WorkBase, row

REPO_URL = "https://github.com/obra/superpowers"


class FakeRuntime(object):
    """Records what launch asks of a runtime."""
    name = "fake"

    def __init__(self, cwd_of=None):
        self.calls = []
        self.cwd_of = cwd_of

    def worktree_create(self, repo, branch, label, start=None):
        self.calls.append(("worktree_create", repo, branch, label, start))
        path = os.path.join(repo, ".claude", "worktrees", "oke-" + label)
        launch.runtime_herdr.git_worktree_add(repo, path, branch, start)
        return {"id": "wt-" + label, "path": path, "place": "pane-wt"}

    def place_for_session(self, session):
        self.calls.append(("place_for_session", dict(session)))
        return "pane-placed"

    def place_cwd(self, place):
        return self.cwd_of or ""

    def start(self, name, place, argv, prompt, trusted, registered=lambda: None):
        self.calls.append(("start", name, place, list(argv), prompt, trusted))
        registered()
        return {"pane_id": place, "name": name}

    def worktree_places(self, repo, path, own=()):
        self.calls.append(("worktree_places", repo, path, tuple(own)))
        return list(own)

    def worktree_close(self, wid):
        self.calls.append(("worktree_close", wid))

    def started(self):
        return [c for c in self.calls if c[0] == "start"][0]


class LaunchBase(WorkBase):
    def setUp(self):
        super(LaunchBase, self).setUp()
        self.cfg = os.path.join(self.tmp, "claude-cfg")
        os.makedirs(os.path.join(self.cfg, "plugins"))
        os.environ["CLAUDE_CONFIG_DIR"] = self.cfg
        self.plugins({"superpowers@claude-plugins-official": [{}]})
        self.rt = FakeRuntime()
        self._choose = launch.choose_runtime
        launch.choose_runtime = lambda: self.rt
        self.addCleanup(setattr, launch, "choose_runtime", self._choose)
        self._named = launch.runtime_named
        launch.runtime_named = lambda n: self.rt if n == "fake" else self._named(n)
        self.addCleanup(setattr, launch, "runtime_named", self._named)

    def plugins(self, plugins, enabled=None):
        with open(os.path.join(self.cfg, "plugins", "installed_plugins.json"), "w") as f:
            json.dump({"version": 2, "plugins": plugins}, f)
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"enabledPlugins": enabled or {}}, f)


class TestSuperpowers(LaunchBase):
    def test_detection(self):
        self.assertTrue(launch.superpowers_installed())
        self.plugins({"other@x": [{}]})
        self.assertFalse(launch.superpowers_installed())
        self.plugins({"superpowers@m": [{}]}, {"superpowers@m": False})
        self.assertFalse(launch.superpowers_installed())
        os.remove(os.path.join(self.cfg, "plugins", "installed_plugins.json"))
        self.assertFalse(launch.superpowers_installed())

    def test_a_config_dir_of_its_own_is_the_only_one_read(self):
        # a run with CLAUDE_CONFIG_DIR (the drill's) sees its own plugins, never ~/.claude's
        other = os.path.join(self.tmp, "other-cfg")
        os.makedirs(os.path.join(other, "plugins"))
        os.environ["CLAUDE_CONFIG_DIR"] = other
        self.assertFalse(launch.superpowers_installed())
        self.assertTrue(launch.installed_copy(os.path.join(other, "plugins", "cache", "oke", "oke", "1.0.0")))
        self.assertFalse(launch.installed_copy(os.path.join(self.cfg, "plugins", "cache", "oke", "oke", "1.0.0")))
        self.assertFalse(launch.installed_copy(os.path.join(os.path.expanduser("~"), ".claude", "plugins", "x")))
        import runtime_bg
        self.assertEqual(runtime_bg.claude_json_path(), os.path.join(other, ".claude.json"))
        self.assertEqual(core.child_env()["CLAUDE_CONFIG_DIR"], other)  # what OKe's sessions inherit

    def test_start_refuses_without_superpowers(self):
        self.plugins({})
        with self.assertRaises(work.WorkError) as cm:
            launch.start("a", "do it", path=self.git_repo("r"))
        self.assertIn("superpowers", str(cm.exception))
        self.assertIn(REPO_URL, str(cm.exception))
        self.assertEqual(work.load_work()["sessions"], {})

    def test_choose_runtime(self):
        launch.choose_runtime = self._choose
        self.assertEqual(launch.choose_runtime().name, "bg")
        os.environ["HERDR_ENV"] = "1"
        self.assertEqual(launch.choose_runtime().name, "herdr")


class TestStart(LaunchBase):
    def test_start_argv_has_no_model_or_effort(self):
        launch.start("a", "r", path=self.git_repo("r"))
        argv = self.rt.started()[3]
        self.assertNotIn("--model", argv)
        self.assertNotIn("--effort", argv)

    def test_start_argv_session_id_name_settings(self):
        launch.start("a", "r", path=self.git_repo("r"))
        argv = self.rt.started()[3]
        self.assertEqual(argv[0], "--session-id")
        self.assertEqual(argv[2:4], ["--name", "a"])
        self.assertEqual(argv[4], "--settings")
        self.assertEqual(argv[5], os.path.join(work.session_dir("a"), "settings.json"))
        self.assertEqual(work.load_work()["sessions"]["a"]["session"], argv[1])

    def test_start_argv_loads_this_oke(self):
        launch.start("a", "r", path=self.git_repo("r"))
        argv = self.rt.started()[3]
        root = argv[argv.index("--plugin-dir") + 1]
        self.assertEqual(root, os.path.dirname(os.path.dirname(os.path.abspath(launch.__file__))))
        self.assertTrue(os.path.isfile(os.path.join(root, ".claude-plugin", "plugin.json")))

    def test_start_argv_skips_plugin_dir_for_an_installed_copy(self):
        # an installed oke loads itself in every session: --plugin-dir would load it twice
        installed = os.path.join(self.cfg, "plugins", "cache", "oke", "oke", "1.0.0")
        orig = launch.core.plugin_root
        launch.core.plugin_root = lambda: installed
        try:
            launch.start("a", "r", path=self.git_repo("r"))
        finally:
            launch.core.plugin_root = orig
        self.assertNotIn("--plugin-dir", self.rt.started()[3])

    def test_permission_mode_from_config(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"permission_mode": "acceptEdits"}, f)
        launch.start("a", "r", path=self.git_repo("r"))
        argv = self.rt.started()[3]
        self.assertEqual(argv[-2:], ["--permission-mode", "acceptEdits"])

    def test_settings_env_has_oke_work(self):
        launch.start("a", u"한글 request", path=self.git_repo("r"))
        with open(os.path.join(work.session_dir("a"), "settings.json")) as f:
            self.assertEqual(json.load(f), {"env": {"OKE_WORK": "a", "OKE_HOME": self.home}})
        with open(os.path.join(work.session_dir("a"), "request.md"), "rb") as f:
            self.assertEqual(f.read().decode("utf-8"), u"한글 request")

    def test_first_prompt_variants(self):
        wt = {"branch": "oke/a", "base_branch": "main"}
        full = launch.first_prompt("do x", "/w", "large", wt)
        self.assertEqual(full, "do x\n\n---\n(OKe) You are a work session OKe started for this request.\n"
                         "- You work in /w. This git worktree (branch oke/a, from main) is ready: work here, "
                         "do not make another worktree.\n"
                         "- Size: large (set by whoever started you).\n"
                         "- Follow the superpowers workflow as it is. Ask what you need to ask the way you "
                         "would ask a person, and wait for the answer.")
        bare = launch.first_prompt("do x", "/w", None, None)
        self.assertIn("- You work in /w.\n", bare)
        self.assertNotIn("worktree", bare)
        self.assertIn("- Judge the size once you have read the code, say it in one line, and go on.", bare)
        self.assertNotIn("set by whoever", bare)

    def test_start_in_git_makes_branch_oke_name(self):
        repo = self.git_repo("r")
        rec = launch.start("a", "r", path=repo, size="small")
        self.assertEqual(self.rt.calls[0][:3], ("worktree_create", repo, "oke/a"))
        wt = work.load_work()["sessions"]["a"]["worktree"]
        self.assertEqual(wt["branch"], "oke/a")
        self.assertEqual(wt["base_branch"], self.base(repo))
        self.assertTrue(os.path.isdir(wt["path"]))
        self.assertEqual(rec["cwd"], wt["path"])
        self.assertEqual(rec["agent"], "a")
        self.assertIn("Size: small", self.rt.started()[4])

    def base(self, repo):
        return launch.runtime_herdr.git("-C", repo, "rev-parse", "--abbrev-ref", "HEAD")[1].strip()

    def test_here_and_non_git(self):
        folder = self.path("plain")
        os.makedirs(folder)
        rec = launch.start("a", "r", path=folder)
        self.assertEqual([c[0] for c in self.rt.calls], ["place_for_session", "start"])
        self.assertIsNone(rec["worktree"])
        self.assertEqual(rec["cwd"], folder)
        with self.assertRaises(work.WorkError):
            launch.start("b", "r", path=folder, worktree="new")

    def test_start_herdr_uses_place_for_session(self):
        folder = self.path("plain")
        os.makedirs(folder)
        launch.start("a", "r", path=folder, worktree="here")
        call = self.rt.calls[0]
        self.assertEqual(call[0], "place_for_session")
        self.assertEqual(call[1]["name"], "a")
        self.assertEqual(call[1]["cwd"], folder)
        self.assertEqual(self.rt.started()[2], "pane-placed")

    def test_trusted_only_in_the_session_folder(self):
        folder = self.path("plain")
        os.makedirs(folder)
        launch.start("a", "r", path=folder)
        trusted = self.rt.started()[5]
        self.rt.cwd_of = folder
        self.assertTrue(trusted())
        self.rt.cwd_of = self.path("elsewhere")
        self.assertFalse(trusted())

    def test_start_bg_outside_herdr(self):
        launch.choose_runtime = self._choose
        repo = self.git_repo("r")
        calls = []

        def fake_start(self_, name, place, argv, prompt, trusted, registered=lambda: None):
            calls.append((name, place, argv))
            registered()
            return {"pane_id": "id-1", "name": name}
        orig = launch.runtime_bg.BgRuntime.start
        launch.runtime_bg.BgRuntime.start = fake_start
        self.addCleanup(setattr, launch.runtime_bg.BgRuntime, "start", orig)
        rec = launch.start("a", "r", path=repo)
        self.assertEqual(rec["runtime"], "bg")
        self.assertEqual(calls[0][1], rec["worktree"]["path"])
        self.assertIn(os.path.join(".claude", "worktrees", "oke-a"), rec["worktree"]["path"])

    def test_start_refuses_taken_name(self):
        repo = self.git_repo("r")
        launch.start("a", "r", path=repo)
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.fake_agents([row("b", "s-b")])
        with self.assertRaises(work.WorkError):
            launch.start("b", "r", path=repo)
        with self.assertRaises(work.WorkError):
            launch.start("Bad Name", "r", path=repo)

    def test_failed_start_rolls_back(self):
        repo = self.git_repo("r")
        good = self.rt.start

        def boom(*a, **k):
            a[-1]()  # the record is saved first
            raise OSError("no herdr")
        self.rt.start = boom
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertEqual(work.load_work()["sessions"], {})
        self.assertFalse(os.path.exists(work.session_dir("a")))
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude", "worktrees", "oke-a")))
        self.assertNotEqual(launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet",
                                                     "refs/heads/oke/a")[0], 0)
        self.assertIn(("worktree_close", "wt-a"), self.rt.calls)
        self.rt.start = good
        launch.start("a", "r", path=repo)
        self.assertIn("a", work.load_work()["sessions"])

    def test_failed_start_keeps_a_branch_it_did_not_make(self):
        repo = self.git_repo("r")
        self.git(repo, "branch", "oke/a")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "later")  # oke/a stays behind: unmerged-looking work

        def boom(*a, **k):
            raise OSError("no herdr")
        self.rt.start = boom
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertEqual(launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet",
                                                  "refs/heads/oke/a")[0], 0)
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude", "worktrees", "oke-a")))

    def test_failed_start_keeps_a_checkout_it_reused(self):
        repo = self.git_repo("r")
        mine = self.path("mine")
        self.git(repo, "worktree", "add", "-q", "-b", "oke/a", mine)
        with open(os.path.join(mine, "wip.txt"), "w") as f:
            f.write("x")
        self.git(mine, "add", "wip.txt")
        self.git(mine, "commit", "-q", "-m", "wip")

        def reuse(repo_, branch, label, start=None):
            path = launch.runtime_herdr.checkout_of(repo_, branch)  # as HerdrRuntime does
            return {"id": "wt-" + label, "path": path, "place": "pane-wt"}
        self.rt.worktree_create = reuse

        def boom(*a, **k):
            raise OSError("no herdr")
        self.rt.start = boom
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertTrue(os.path.isfile(os.path.join(mine, "wip.txt")))
        self.assertEqual(launch.runtime_herdr.checkout_of(repo, "oke/a"), os.path.normpath(mine))
        self.assertEqual(launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet",
                                                  "refs/heads/oke/a")[0], 0)

    def test_failed_prepare_rolls_back(self):
        repo = self.git_repo("r")
        real = launch.files.write_text_atomic
        launch.files.write_text_atomic = lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
        self.addCleanup(setattr, launch.files, "write_text_atomic", real)
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        launch.files.write_text_atomic = real
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude", "worktrees", "oke-a")))
        self.assertFalse(os.path.exists(work.session_dir("a")))
        self.assertNotEqual(launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet",
                                                     "refs/heads/oke/a")[0], 0)
        self.assertEqual(work.load_work()["sessions"], {})
        launch.start("a", "r", path=repo)
        self.assertIn("a", work.load_work()["sessions"])

    def test_session_id_from_runtime_wins(self):
        orig = self.rt.start

        def other(name, place, argv, prompt, trusted, registered=lambda: None):
            registered()
            return {"pane_id": "id-9", "agent_session": {"value": "real-sid"}}
        self.rt.start = other
        rec = launch.start("a", "r", path=self.git_repo("r"))
        self.assertEqual(rec["session"], "real-sid")
        self.assertEqual(work.load_work()["sessions"]["a"]["session"], "real-sid")
        self.rt.start = orig
        rec = launch.start("b", "r", path=self.git_repo("r2"))
        self.assertEqual(rec["session"], self.rt.started()[3][1])

    def test_real_bg_start_argv_and_settings(self):
        launch.choose_runtime = self._choose
        launch.runtime_named = self._named
        bg = launch.runtime_bg
        calls = []

        def fake_run(args, cwd=None):
            calls.append(list(args))
            if args[:1] == ["agents"] and any("--bg" in c for c in calls):
                return json.dumps([row("a", "real", id="bgid", state="working")])
            return "[]" if args[:1] == ["agents"] else ""
        orig_run = bg.run_claude
        bg.run_claude = fake_run
        self.addCleanup(setattr, bg, "run_claude", orig_run)
        rec = launch.start("a", "r", path=self.git_repo("r"))
        argv = [c for c in calls if "--bg" in c][0]
        self.assertEqual(argv.count("--name"), 1)
        self.assertNotIn("--model", argv)
        self.assertNotIn("--effort", argv)
        self.assertEqual(rec["session"], "real")
        merged = argv[argv.index("--settings") + 1]
        self.assertTrue(merged.endswith("bg-settings.json"))
        with open(merged) as f:
            env = json.load(f)["env"]
        self.assertEqual((env["OKE_WORK"], env["OKE_HOME"]), ("a", self.home))

    def test_a_change_made_while_it_starts_stays(self):
        # the record is saved once the runtime knows the name; `oke level` / `oke handoff` may run before start ends
        def slow(name, place, argv, prompt, trusted, registered=lambda: None):
            registered()
            work.set_level("a", 3)
            work.set_handoff("a", True)
            with core.locked("work"):
                data = work.load_work()
                data["sessions"]["a"]["warning"] = "w"
                work.save_work(data)
            return {"pane_id": "p", "agent_session": {"value": "real-sid"}}
        self.rt.start = slow
        rec = launch.start("a", "r", path=self.git_repo("r"), level=2)
        saved = work.load_work()["sessions"]["a"]
        self.assertEqual((saved["level"], saved["handoff"], saved["warning"]), (3, True, "w"))
        self.assertEqual(saved["session"], "real-sid")
        self.assertEqual((rec["level"], rec["session"]), (3, "real-sid"))

    def test_level_and_handoff(self):
        work.set_level(None, 2)
        rec = launch.start("a", "r", path=self.git_repo("r"), handoff=True)
        self.assertEqual((rec["level"], rec["handoff"]), (2, True))
        rec = launch.start("b", "r", path=self.git_repo("r2"), level=3)
        self.assertEqual((rec["level"], rec["handoff"]), (3, False))


class TestClean(LaunchBase):
    def started(self, name="a"):
        repo = self.git_repo("r")
        rec = launch.start(name, "r", path=repo)
        return repo, rec["worktree"]

    def test_clean_refuses_untracked_and_lists_them(self):
        repo, wt = self.started()
        mine = os.path.join(wt["path"], "notes.txt")
        with open(mine, "w") as f:
            f.write("x")
        with self.assertRaises(work.WorkError) as cm:
            launch.clean("a")
        self.assertIn("notes.txt", str(cm.exception))
        self.assertTrue(os.path.isfile(mine))
        self.assertIn("a", work.load_work()["sessions"])
        self.assertTrue(os.path.isdir(work.session_dir("a")))

    def test_clean_refuses_ignored_files(self):
        repo, wt = self.started()
        with open(os.path.join(wt["path"], ".gitignore"), "w") as f:
            f.write(".env\n")
        self.git(wt["path"], "add", ".gitignore")
        self.git(wt["path"], "commit", "-q", "-m", "ignore")
        env = os.path.join(wt["path"], ".env")
        with open(env, "w") as f:
            f.write("SECRET=1")
        with self.assertRaises(work.WorkError) as cm:
            launch.clean("a")
        self.assertIn(".env", str(cm.exception))
        self.assertTrue(os.path.isfile(env))
        self.assertIn("a", work.load_work()["sessions"])

    def test_clean_discard_ignored_removes_only_ignored_files(self):
        repo, wt = self.started()
        with open(os.path.join(wt["path"], ".gitignore"), "w") as f:
            f.write(".env\n__pycache__/\n")
        self.git(wt["path"], "add", ".gitignore")
        self.git(wt["path"], "commit", "-q", "-m", "ignore")
        self.git(repo, "merge", "-q", "--ff-only", "oke/a")
        os.makedirs(os.path.join(wt["path"], "__pycache__"))
        with open(os.path.join(wt["path"], "__pycache__", "x.pyc"), "w") as f:
            f.write("x")
        with open(os.path.join(wt["path"], ".env"), "w") as f:
            f.write("SECRET=1")
        with self.assertRaises(work.WorkError) as cm:
            launch.clean("a")
        self.assertIn("--discard-ignored", str(cm.exception))
        out = launch.clean("a", discard_ignored=True)
        self.assertTrue(out["worktree_removed"])
        self.assertFalse(os.path.exists(wt["path"]))

    def test_clean_discard_ignored_still_refuses_untracked(self):
        repo, wt = self.started()
        with open(os.path.join(wt["path"], ".gitignore"), "w") as f:
            f.write(".env\n")
        self.git(wt["path"], "add", ".gitignore")
        self.git(wt["path"], "commit", "-q", "-m", "ignore")
        env = os.path.join(wt["path"], ".env")
        mine = os.path.join(wt["path"], "notes.txt")
        for p in (env, mine):
            with open(p, "w") as f:
                f.write("x")
        with self.assertRaises(work.WorkError) as cm:
            launch.clean("a", discard_ignored=True)
        self.assertIn("notes.txt", str(cm.exception))
        self.assertTrue(os.path.isfile(env))  # nothing removed when anything else is there
        self.assertTrue(os.path.isfile(mine))

    def test_clean_deletes_the_branch_of_a_folder_deleted_by_hand(self):
        repo, wt = self.started()
        shutil.rmtree(wt["path"])
        out = launch.clean("a")
        self.assertTrue(out["branch_deleted"])

    def test_clean_removes_merged(self):
        repo, wt = self.started()
        out = launch.clean("a")
        self.assertFalse(os.path.exists(wt["path"]))
        self.assertTrue(out["branch_deleted"])
        self.assertNotIn("a", work.load_work()["sessions"])
        self.assertFalse(os.path.exists(work.session_dir("a")))
        self.assertIn(("worktree_close", "wt-a"), self.rt.calls)

    def test_clean_waits_while_windows_holds_the_folder(self):
        repo, wt = self.started()
        real = launch.runtime_herdr.git_worktree_remove
        tries = []

        def held(path, main=None):
            tries.append(path)
            if len(tries) == 1:
                raise launch.HerdrError("worktree_failed", "error: failed to delete '%s': Permission denied" % path)
            real(path, main)
        launch.runtime_herdr.git_worktree_remove = held
        self.addCleanup(setattr, launch.runtime_herdr, "git_worktree_remove", real)
        self.addCleanup(setattr, launch, "REMOVE_POLL", launch.REMOVE_POLL)
        launch.REMOVE_POLL = 0.01
        out = launch.clean("a")
        self.assertEqual(len(tries), 2)
        self.assertTrue(out["worktree_removed"])
        self.assertFalse(os.path.exists(wt["path"]))
        self.assertNotIn("a", work.load_work()["sessions"])

    def test_clean_finishes_a_removal_git_left_half_done(self):
        repo, wt = self.started()
        # what a removal Windows interrupted leaves: an empty folder, git's record of it gone
        self.git(repo, "worktree", "remove", "--force", wt["path"])
        os.makedirs(wt["path"])
        ran = []
        real = launch.runtime_herdr.git

        def git(*args, **kw):
            ran.append(args)
            return real(*args, **kw)
        launch.runtime_herdr.git = git
        self.addCleanup(setattr, launch.runtime_herdr, "git", real)
        out = launch.clean("a")
        self.assertFalse([a for a in ran if "status" in a])  # no status: git -C would judge the main checkout
        self.assertTrue(out["worktree_removed"])
        self.assertFalse(os.path.exists(wt["path"]))
        self.assertNotIn("a", work.load_work()["sessions"])

    def test_clean_keeps_unmerged_branch(self):
        repo, wt = self.started()
        with open(os.path.join(wt["path"], "f.txt"), "w") as f:
            f.write("x")
        self.git(wt["path"], "add", "f.txt")
        self.git(wt["path"], "commit", "-q", "-m", "work")
        out = launch.clean("a")
        self.assertFalse(os.path.exists(wt["path"]))
        self.assertFalse(out["branch_deleted"])
        code = launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet", "refs/heads/oke/a")[0]
        self.assertEqual(code, 0)
        self.assertNotIn("a", work.load_work()["sessions"])

    def test_clean_force_branch(self):
        repo, wt = self.started()
        with open(os.path.join(wt["path"], "f.txt"), "w") as f:
            f.write("x")
        self.git(wt["path"], "add", "f.txt")
        self.git(wt["path"], "commit", "-q", "-m", "work")
        self.assertTrue(launch.clean("a", force_branch=True)["branch_deleted"])

    def test_clean_refuses_running(self):
        self.started()
        self.fake_agents([row("a", "s")])
        with self.assertRaises(work.WorkError):
            launch.clean("a")


class TestFailedLook(LaunchBase):
    def blind(self):
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])

    def test_start_refuses_when_it_cannot_tell_the_name_is_free(self):
        repo = self.git_repo("r")
        self.blind()
        with self.assertRaises(work.WorkError) as cm:
            launch.start("a", "r", path=repo)
        self.assertIn("cannot tell", str(cm.exception))
        self.assertEqual(self.rt.calls, [])

    def test_clean_refuses_when_it_cannot_tell_it_stopped(self):
        repo = self.git_repo("r")
        rec = launch.start("a", "r", path=repo)
        self.blind()
        with self.assertRaises(work.WorkError) as cm:
            launch.clean("a")
        self.assertIn("cannot tell", str(cm.exception))
        self.assertTrue(os.path.isdir(rec["worktree"]["path"]))
        self.assertIn("a", work.load_work()["sessions"])

    def test_close_refuses_when_it_cannot_tell_it_runs(self):
        repo = self.git_repo("r")
        launch.start("a", "r", path=repo)
        self.blind()
        with self.assertRaises(work.WorkError) as cm:
            launch.close("a")
        self.assertIn("cannot tell", str(cm.exception))


class TestAttachClose(LaunchBase):
    def record(self, runtime):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, agent="a", runtime=runtime, session="s-a")
            work.save_work(data)

    def test_attach_bg_hint(self):
        self.record("bg")
        self.fake_agents([row("a", "s-a")])
        self.assertIn("claude attach", launch.attach("a"))

    def test_attach_herdr_focuses(self):
        self.record("herdr")
        self.herdr_agents([{"name": "a", "pane_id": "p1", "agent_status": "idle"}])
        os.environ["HERDR_ENV"] = "1"
        self.fake_herdr({"agent list": [{"stdout": json.dumps({"id": "x", "result": {"agents": [
            {"name": "a", "pane_id": "p1", "agent_status": "idle"}]}})}],
            "agent focus": [{"stdout": json.dumps({"id": "x", "result": {}})}]})
        self.assertEqual(launch.attach("a"), "")
        with open(os.path.join(self.herdr_dir, "calls.log")) as f:
            self.assertIn('["agent", "focus", "a"]', f.read())

    def test_attach_not_running(self):
        self.record("bg")
        with self.assertRaises(work.WorkError):
            launch.attach("a")
        with self.assertRaises(work.WorkError):
            launch.attach("nope")

    def test_close_keeps_record(self):
        self.record("herdr")
        self.fake_herdr({"agent list": [{"stdout": json.dumps({"id": "x", "result": {"agents": [
            {"name": "a", "pane_id": "p1", "agent_status": "idle"}]}})}],
            "pane close": [{"stdout": json.dumps({"id": "x", "result": {}})}]})
        launch.close("a")
        with open(os.path.join(self.herdr_dir, "calls.log")) as f:
            self.assertIn('["pane", "close", "p1"]', f.read())
        self.assertIn("a", work.load_work()["sessions"])


class TestLockHold(LaunchBase):
    def test_the_slow_look_runs_outside_the_work_lock(self):
        held = []
        real = work.live_sessions

        def look():
            free = core.try_lock("work")
            if free:
                core.unlock("work")
            held.append(not free)
            return real()
        work.live_sessions = look
        self.addCleanup(setattr, work, "live_sessions", real)
        launch.start("a", "r", path=self.git_repo("r"))
        self.assertEqual(held, [False])

    def test_a_name_taken_during_the_look_is_refused(self):
        real = work.live_sessions

        def look():  # another start writes the record while this one looks
            with core.locked("work"):
                data = work.load_work()
                data["sessions"]["a"] = work.new_record(data, session="s-other")
                work.save_work(data)
            return real()
        work.live_sessions = look
        self.addCleanup(setattr, work, "live_sessions", real)
        with self.assertRaises(work.WorkError) as cm:
            launch.start("a", "r", path=self.git_repo("r"))
        self.assertIn("taken", str(cm.exception))
        self.assertEqual(work.load_work()["sessions"]["a"]["session"], "s-other")


class TestNameReservation(LaunchBase):
    def test_a_second_start_of_the_name_is_refused_while_the_first_runs(self):
        repo = self.git_repo("r")
        good = self.rt.start
        second = []

        def first(name, place, argv, prompt, trusted, registered=lambda: None):
            # before the runtime knows the name, another `oke start a` comes in
            self.rt.start = good
            try:
                launch.start("a", "other", path=self.git_repo("r2"))
            except work.WorkError as e:
                second.append(str(e))
            registered()
            return {"pane_id": "p"}
        self.rt.start = first
        rec = launch.start("a", "mine", path=repo)
        self.assertEqual(len(second), 1)
        self.assertIn("taken", second[0])
        saved = work.load_work()["sessions"]["a"]
        self.assertEqual((saved["request"], rec["request"]), ("mine", "mine"))
        self.assertNotIn("start", saved)  # the reservation's token goes once the start is done

    def test_a_failed_start_leaves_a_record_it_does_not_own(self):
        repo = self.git_repo("r")

        def replaced(name, place, argv, prompt, trusted, registered=lambda: None):
            with core.locked("work"):  # another start's record took the name (a clean, then a start, meanwhile)
                data = work.load_work()
                data["sessions"]["a"] = work.new_record(data, request="theirs", start="their-token")
                work.save_work(data)
            os.makedirs(work.session_dir("a"), exist_ok=True)
            registered()
            return {"pane_id": "p"}
        self.rt.start = replaced
        with self.assertRaises(work.WorkError):
            launch.start("a", "mine", path=repo)
        self.assertEqual(work.load_work()["sessions"]["a"]["request"], "theirs")
        self.assertTrue(os.path.isdir(work.session_dir("a")))

    def test_the_name_is_reserved_before_the_worktree_is_made(self):
        repo = self.git_repo("r")
        seen = []
        create = self.rt.worktree_create

        def look(*a, **k):
            seen.append(work.load_work()["sessions"].get("a"))
            return create(*a, **k)
        self.rt.worktree_create = look
        launch.start("a", "r", path=repo)
        self.assertIsInstance(seen[0], dict)
        self.assertTrue(seen[0].get("start"))


class TestHerdrPrompt(LaunchBase):
    def test_the_first_prompt_is_herdrs_text_argument_whatever_it_starts_with(self):
        # herdr takes the word after the agent as the text, dashes and all (checked with herdr 0.9.5: a text
        # "--bogus" or "-x y" there reached the agent lookup, while "-x y" after --wait was "unknown option");
        # herdr has no `--` (it says "unknown option: --")
        prompt = u"--help is broken: fix it"
        ok = json.dumps({"id": "x", "result": {}})
        self.fake_herdr({"agent start": [{"stdout": ok}], "agent wait": [{"stdout": ok}],
                         "agent read": [{"stdout": ""}, {"stdout": prompt}], "agent prompt": [{"stdout": ok}],
                         "agent get": [{"stdout": json.dumps({"result": {"agent": {"agent_status": "working"}}})}]})
        launch.runtime_herdr.start_agent("a", "w1:p1", ["--name", "a"], prompt, trusted=lambda: False)
        with open(os.path.join(self.herdr_dir, "calls.log")) as f:
            calls = [json.loads(l) for l in f if l.strip()]
        prompts = [c for c in calls if c[:2] == ["agent", "prompt"]]
        self.assertEqual([c[2:4] for c in prompts], [["a", prompt]])


class TestCli(LaunchBase):
    def test_a_held_lock_is_one_line(self):
        held = core.wait_lock
        core.wait_lock = lambda name, timeout: False
        self.addCleanup(setattr, core, "wait_lock", held)
        self.assertEqual(self.cli("level", "--default", "2"), 1)
        self.assertEqual(self.err.strip(), "oke: lock work is held by another OKe process")

    def test_start_cli(self):
        repo = self.git_repo("r")
        self.assertEqual(self.cli("start", "a", "--request", "do it", "--path", repo, "--size", "small",
                                  "--level", "2", "--handoff", "on"), 0, self.err)
        rec = work.load_work()["sessions"]["a"]
        self.assertEqual((rec["level"], rec["handoff"]), (2, True))
        self.assertIn("Size: small", self.rt.started()[4])

    def test_start_request_file(self):
        p = self.path("req.txt")
        with open(p, "wb") as f:
            f.write(u"한글".encode("utf-8"))
        self.assertEqual(self.cli("start", "a", "--request-file", p, "--path", self.path("x")), 1)
        os.makedirs(self.path("x"))
        self.assertEqual(self.cli("start", "a", "--request-file", p, "--path", self.path("x")), 0, self.err)
        self.assertEqual(work.load_work()["sessions"]["a"]["request"], u"한글")

    def test_start_request_file_with_a_bom(self):
        p = self.path("req.txt")
        with open(p, "wb") as f:
            f.write(u"\ufeff한글".encode("utf-8"))  # Notepad's UTF-8
        os.makedirs(self.path("x"))
        self.assertEqual(self.cli("start", "a", "--request-file", p, "--path", self.path("x")), 0, self.err)
        self.assertEqual(work.load_work()["sessions"]["a"]["request"], u"한글")

    def test_start_error_exit(self):
        self.plugins({})
        self.assertEqual(self.cli("start", "a", "--request", "r"), 1)
        self.assertIn("superpowers", self.err)


if __name__ == "__main__":
    unittest.main()
