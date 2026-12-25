import io
import json
import os
import shutil
import unittest
from unittest import mock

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

    settings = {}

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

    def trust(self, *folders):
        """The user accepted Claude Code's trust dialog in `folders`."""
        with open(os.path.join(self.cfg, ".claude.json"), "w") as f:
            json.dump({"projects": dict((p, {"hasTrustDialogAccepted": True}) for p in folders)}, f)

    def herdr_calls(self):
        with open(os.path.join(self.herdr_dir, "calls.log")) as f:
            return [json.loads(l) for l in f if l.strip()]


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
        with open(os.path.join(other, "plugins", "installed_plugins.json"), "w") as f:
            json.dump({"version": 2, "plugins": {"oke@m": [{"installPath": self.tmp}]}}, f)
        self.assertEqual(launch.installed("oke"), [("oke@m", self.tmp, True, "user")])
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

    def only_in(self, scope, project):
        self.plugins({"superpowers@m": [{"scope": scope, "projectPath": project}]})

    def assert_refused(self, repo, **how):
        with self.assertRaises(work.WorkError) as cm:
            launch.start("a", "do it", path=repo, **how)
        self.assertIn("superpowers", str(cm.exception))
        self.assertIn(REPO_URL, str(cm.exception))
        self.assertEqual(work.load_work()["sessions"], {})
        self.assertEqual([c for c in self.rt.calls if c[0] == "start"], [])

    def test_start_refuses_superpowers_of_another_project(self):
        repo = self.git_repo("r")
        for scope in ("project", "local"):
            self.only_in(scope, self.path("elsewhere"))
            for mode in ("new", "here"):
                self.assert_refused(repo, worktree=mode)
        # the refused starts left neither a worktree nor a branch behind
        self.assertEqual(len(launch.runtime_herdr.worktree_list(repo)), 1)
        self.assertEqual(launch.runtime_herdr.git("-C", repo, "branch", "--list", "oke/*")[1].strip(), "")

    def enable(self, repo, name="settings.json", commit=True):
        os.makedirs(os.path.join(repo, ".claude"), exist_ok=True)
        with open(os.path.join(repo, ".claude", name), "w") as f:
            json.dump({"enabledPlugins": {"superpowers@m": True}}, f)
        if commit:
            self.git(repo, "add", "-f", ".claude/" + name)
            self.git(repo, "commit", "-qm", "settings")

    def starts(self):
        return len([c for c in self.rt.calls if c[0] == "start"])

    def test_another_projects_install_does_not_count_where_the_settings_enable_it(self):
        # Claude Code says there: enabled in project settings but isn't installed
        repo = self.git_repo("r")
        self.enable(repo)
        for scope in ("project", "local"):
            self.only_in(scope, self.git_repo("other-" + scope))
            for mode in ("new", "here"):
                self.assert_refused(repo, worktree=mode)

    def test_start_takes_superpowers_of_this_project(self):
        repo = self.git_repo("r")
        self.enable(repo)
        self.only_in("project", repo)
        launch.start("a", "r", path=repo)  # in a worktree of the project
        self.assertEqual(self.starts(), 1)

    def test_an_install_counts_across_the_folders_of_its_repository(self):
        repo = self.git_repo("r")
        sub = os.path.join(repo, "sub")
        self.enable(sub, commit=False)
        self.only_in("project", repo)
        launch.start("a", "r", path=sub, worktree="here")
        self.assertEqual(self.starts(), 1)

    def test_outside_git_an_install_counts_in_its_own_folder_only(self):
        project = self.path("plain")
        kid = os.path.join(project, "kid")
        self.enable(project, commit=False)
        self.enable(kid, commit=False)
        self.only_in("project", project)
        self.assert_refused(kid)
        launch.start("a", "r", path=project)
        self.assertEqual(self.starts(), 1)

    def test_uncommitted_local_settings_do_not_reach_a_new_worktree(self):
        repo = self.git_repo("r")
        self.enable(repo, "settings.local.json", commit=False)
        self.only_in("local", repo)
        self.assert_refused(repo, worktree="new")
        launch.start("a", "r", path=repo, worktree="here")
        self.assertEqual(self.starts(), 1)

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

    def started_with(self, root, plugins, enabled=None):
        self.plugins(dict({"superpowers@claude-plugins-official": [{}]}, **plugins), enabled)
        orig = launch.core.plugin_root
        launch.core.plugin_root = lambda: root
        try:
            launch.start("a", "r", path=self.git_repo("r"))
        finally:
            launch.core.plugin_root = orig
        argv = self.rt.started()[3]
        with open(argv[argv.index("--settings") + 1]) as f:
            return argv, json.load(f)

    def test_an_installed_enabled_copy_loads_itself(self):
        # by Claude Code's record of installed plugins, not by the path: --plugin-dir would load it twice
        root = self.path("anywhere")
        argv, settings = self.started_with(root, {"oke@m": [{"installPath": root}]})
        self.assertNotIn("--plugin-dir", argv)
        self.assertNotIn("enabledPlugins", settings)

    def test_a_checkout_beside_an_enabled_installed_copy_switches_that_off(self):
        # both would load in the session and every hook would run twice
        root = self.path("checkout")
        argv, settings = self.started_with(root, {"oke@m": [{"installPath": self.path("cache-copy")}],
                                                  "oke@other": [{"installPath": self.path("c2")}]},
                                           {"oke@other": False})
        self.assertEqual(argv[argv.index("--plugin-dir") + 1], root)
        self.assertEqual(settings["enabledPlugins"], {"oke@m": False})

    def test_a_disabled_installed_copy_is_loaded_from_its_folder(self):
        root = self.path("cache-copy")
        argv, settings = self.started_with(root, {"oke@m": [{"installPath": root}]}, {"oke@m": False})
        self.assertEqual(argv[argv.index("--plugin-dir") + 1], root)
        self.assertNotIn("enabledPlugins", settings)

    def started_in(self, repo, root, plugins, files):
        """Start from `repo`, its files (path -> json) committed first."""
        for rel, data in files.items():
            os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
            with open(os.path.join(repo, rel), "w") as f:
                json.dump(data, f)
        tracked = [r for r in files if not r.endswith(".local.json")]  # a local settings file is never committed
        if tracked:
            self.git(repo, "add", "-f", *tracked)
            self.git(repo, "commit", "-qm", "settings")
        self.plugins(dict({"superpowers@claude-plugins-official": [{}]}, **plugins))
        orig = launch.core.plugin_root
        launch.core.plugin_root = lambda: root
        try:
            launch.start("a", "r", path=repo)
        finally:
            launch.core.plugin_root = orig
        argv = self.rt.started()[3]
        with open(argv[argv.index("--settings") + 1]) as f:
            return argv, json.load(f)

    def test_a_local_install_does_not_reach_a_new_worktree(self):
        # enabled only in the checkout's own settings.local.json, which a new worktree does not have
        repo = self.git_repo("r")
        root = self.path("local-copy")
        argv, settings = self.started_in(repo, root, {"oke@m": [
            {"scope": "local", "projectPath": repo, "installPath": root}]},
            {".claude/settings.local.json": {"enabledPlugins": {"oke@m": True}}})
        self.assertEqual(argv[argv.index("--plugin-dir") + 1], root)
        self.assertNotIn("enabledPlugins", settings)

    def test_a_project_install_committed_in_the_repo_loads_itself(self):
        repo = self.git_repo("r")
        root = self.path("project-copy")
        argv, settings = self.started_in(repo, root, {"oke@m": [
            {"scope": "project", "projectPath": repo, "installPath": root}]},
            {".claude/settings.json": {"enabledPlugins": {"oke@m": True}}})
        self.assertNotIn("--plugin-dir", argv)

    def test_a_checkout_beside_a_project_install_of_the_repo_switches_it_off(self):
        repo = self.git_repo("r")
        root = self.path("checkout")
        argv, settings = self.started_in(repo, root, {"oke@m": [
            {"scope": "project", "projectPath": repo, "installPath": self.path("project-copy")}]},
            {".claude/settings.json": {"enabledPlugins": {"oke@m": True}}})
        self.assertEqual(argv[argv.index("--plugin-dir") + 1], root)
        self.assertEqual(settings["enabledPlugins"], {"oke@m": False})

    def test_project_settings_beat_the_users(self):
        # Claude Code's precedence: managed, local, project, user
        repo = self.git_repo("r")
        root = self.path("user-copy")
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"enabledPlugins": {"oke@m": False}}, f)
        os.makedirs(os.path.join(repo, ".claude"), exist_ok=True)
        with open(os.path.join(repo, ".claude", "settings.json"), "w") as f:
            json.dump({"enabledPlugins": {"oke@m": True}}, f)
        self.git(repo, "add", "-f", ".claude/settings.json")
        self.git(repo, "commit", "-qm", "s")
        wt = self.path("wt")
        self.git(repo, "worktree", "add", "-q", "-b", "x", wt)
        self.plugins({"oke@m": [{"scope": "user", "installPath": root}]})
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"enabledPlugins": {"oke@m": False}}, f)
        self.assertEqual(launch.installed("oke", wt), [("oke@m", root, True, "user")])
        self.assertEqual(launch.plugin_load(root, wt), ([], {}))

    def test_a_managed_install_runs_and_no_copy_is_added(self):
        # managed settings cannot be switched off for a session: a second copy would run every hook twice
        managed = self.path("managed-settings.json")
        with open(managed, "w") as f:
            json.dump({"enabledPlugins": {"oke@corp": True}}, f)
        orig = launch.core.managed_settings_path
        launch.core.managed_settings_path = lambda: managed
        self.addCleanup(setattr, launch.core, "managed_settings_path", orig)
        self.plugins({"oke@corp": [{"scope": "managed", "installPath": self.path("corp-copy")}]})
        self.assertEqual(launch.plugin_load(self.path("checkout"), self.path("anywhere")), ([], {}))

    def test_permission_mode_from_config(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"permission_mode": "acceptEdits"}, f)
        launch.start("a", "r", path=self.git_repo("r"))
        argv = self.rt.started()[3]
        self.assertEqual(argv[-2:], ["--permission-mode", "acceptEdits"])

    def test_settings_env_has_oke_work(self):
        launch.start("a", u"Prüfung 検査 request", path=self.git_repo("r"))
        with open(os.path.join(work.session_dir("a"), "settings.json")) as f:
            # every runtime's session takes the orchestrator's messages, whatever its permission mode (herdr too)
            self.assertEqual(json.load(f), {"env": {"OKE_WORK": "a", "OKE_HOME": self.home},
                                            "crossSessionInbound": "accept"})
        with open(os.path.join(work.session_dir("a"), "request.md"), "rb") as f:
            self.assertEqual(f.read().decode("utf-8"), u"Prüfung 検査 request")

    def test_first_prompt_variants(self):
        wt = {"branch": "oke/a", "base_branch": "main"}
        full = launch.first_prompt("do x", "/w", wt)
        self.assertEqual(full, launch.DELEGATION + "\n\n" + "do x\n\n---\n"
                         "(OKe) You are a work session OKe started for this request.\n"
                         "- You work in /w. This git worktree (branch oke/a, from main) is ready: work here, "
                         "do not make another worktree.\n"
                         "- Follow the superpowers workflow as it is. Ask what you need to ask the way you "
                         "would ask a person, and wait for the answer.")
        bare = launch.first_prompt("do x", "/w", None)
        self.assertIn("- You work in /w.\n", bare)
        self.assertNotIn("worktree", bare)
        for prompt in (full, bare):
            self.assertNotIn("subfolder", prompt)
        for prompt in (full, bare):
            self.assertNotIn("size", prompt.lower())

    def test_the_delegation_line_comes_before_the_request(self):
        prompt = launch.first_prompt("do x", "/w", None)
        self.assertTrue(prompt.startswith(launch.DELEGATION))
        self.assertLess(prompt.index(launch.DELEGATION), prompt.index("do x"))
        self.assertIn('"oke-orchestrator"', launch.DELEGATION)
        self.assertIn("speak for me", launch.DELEGATION)
        self.assertIn("my own words, typed here, come first", launch.DELEGATION.lower())

    def test_start_in_git_makes_branch_oke_name(self):
        repo = self.git_repo("r")
        rec = launch.start("a", "r", path=repo)
        self.assertEqual(self.rt.calls[0][:3], ("worktree_create", repo, "oke/a"))
        wt = work.load_work()["sessions"]["a"]["worktree"]
        self.assertEqual(wt["branch"], "oke/a")
        self.assertEqual(wt["base_branch"], self.base(repo))
        self.assertTrue(os.path.isdir(wt["path"]))
        self.assertEqual(rec["cwd"], wt["path"])
        self.assertEqual(rec["agent"], "a")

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
        self.assertFalse(trusted())  # the user has not trusted it themselves: the dialog is theirs
        self.trust(folder)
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

    def subfolder_repo(self):
        repo = self.git_repo("r")
        sub = os.path.join(repo, "apps", "web")
        os.makedirs(sub)
        with open(os.path.join(sub, "f.txt"), "w") as f:
            f.write("x")
        self.git(repo, "add", "apps")
        self.git(repo, "commit", "-qm", "web")
        return repo, sub

    def test_start_from_a_subfolder_starts_at_the_top_and_names_the_subfolder(self):
        repo, sub = self.subfolder_repo()
        rec = launch.start("a", "r", path=sub)
        top = rec["worktree"]["path"]
        self.assertEqual(rec["cwd"], top)
        self.assertIn("- You work in %s. This git worktree (branch oke/a, from %s) is ready: work here, do not "
                      "make another worktree.\n- Do your work in its subfolder apps/web.\n" % (top, self.base(repo)),
                      self.rt.started()[4])
        self.assertEqual(rec["request"], "r")

    def test_a_subfolder_the_worktree_would_not_have_is_refused_before_anything_is_made(self):
        repo = self.git_repo("r")
        sub = os.path.join(repo, "scratch")  # never committed
        os.makedirs(sub)
        with self.assertRaises(work.WorkError) as cm:
            launch.start("a", "r", path=sub)
        self.assertIn("scratch", str(cm.exception))
        self.assertIn("--worktree here", str(cm.exception))
        self.assertEqual(self.rt.calls, [])
        self.assertEqual(work.load_work()["sessions"], {})
        self.assertNotEqual(launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet",
                                                     "refs/heads/oke/a")[0], 0)

    def test_start_bg_from_a_subfolder(self):
        launch.choose_runtime = self._choose
        repo, sub = self.subfolder_repo()
        places = []

        def fake_start(self_, name, place, argv, prompt, trusted, registered=lambda: None):
            places.append(place)
            registered()
            return {"pane_id": "id-1", "name": name}
        orig = launch.runtime_bg.BgRuntime.start
        launch.runtime_bg.BgRuntime.start = fake_start
        self.addCleanup(setattr, launch.runtime_bg.BgRuntime, "start", orig)
        rec = launch.start("a", "r", path=sub)
        self.assertEqual(places, [rec["worktree"]["path"]])

    def herdr_opens(self, **more):
        ok = lambda result: [{"stdout": json.dumps({"id": "x", "result": result})}]
        scenario = {
            "workspace list": ok({"workspaces": [{"workspace_id": "w1",
                                                  "worktree": {"checkout_path": self.path("r")}}]}),
            "worktree list": ok({"worktrees": []}),
            "worktree open": ok({"workspace": {"workspace_id": "w2"},
                                 "root_pane": {"pane_id": "w2:p1", "tab_id": "w2:t1"}}),
            "tab rename": ok({}), "agent list": ok({"agents": []})}
        scenario.update((key.replace("_", " "), ok(result)) for key, result in more.items())
        self.fake_herdr(scenario)

    def test_a_failed_start_closes_the_worktree_workspace_herdr_opened(self):
        repo, sub = self.subfolder_repo()
        folder = os.path.join(self.path("wts"), "oke-a")
        orig = launch.runtime_herdr.worktree_folder
        launch.runtime_herdr.worktree_folder = lambda repo_, branch: folder
        self.addCleanup(setattr, launch.runtime_herdr, "worktree_folder", orig)
        launch.choose_runtime = launch.runtime_herdr.HerdrRuntime
        real = launch.files.write_text_atomic
        launch.files.write_text_atomic = lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
        self.addCleanup(setattr, launch.files, "write_text_atomic", real)
        self.herdr_opens(workspace_close={})
        pane = {"pane_id": "w2:p1", "tab_id": "w2:t1", "workspace_id": "w2", "cwd": folder}
        with open(os.path.join(self.herdr_dir, "scenario.json")) as f:
            scenario = json.load(f)
        scenario["pane list"] = [{"stdout": json.dumps({"result": {"panes": p}})} for p in ([pane], [])]
        self.fake_herdr(scenario)
        with self.assertRaisesRegex(work.WorkError, "disk"):
            launch.start("a", "r", path=sub)
        launch.files.write_text_atomic = real
        self.assertIn(["workspace", "close", "w2"], self.herdr_calls())
        self.assertFalse(os.path.exists(folder))
        self.assertNotEqual(launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet",
                                                     "refs/heads/oke/a")[0], 0)
        self.assertEqual(work.load_work()["sessions"], {})

    def test_herdr_opens_a_tab_at_the_top_of_a_worktree_already_shown(self):
        folder, root = os.path.join(self.path("wts"), "oke-a"), self.path("r")
        self.herdr_opens(tab_create={"root_pane": {"pane_id": "w3:p2"}, "tab": {"tab_id": "w3:t2"}},
                         workspace_list={"workspaces": [{"workspace_id": "w1", "worktree": {"checkout_path": root}},
                                                        {"workspace_id": "w3", "worktree": {"checkout_path": folder}}]})
        made = launch.runtime_herdr.HerdrRuntime().open_worktree(root, folder, "a")
        self.assertEqual((made["id"], made["place"]), ("w3:t2", "w3:p2"))
        tab = [c for c in self.herdr_calls() if c[:2] == ["tab", "create"]][0]
        self.assertEqual(tab[tab.index("--cwd") + 1], folder)

    def test_a_refused_start_outside_git_does_not_keep_the_name(self):
        folder = self.path("plain")
        os.makedirs(folder)
        with self.assertRaisesRegex(work.WorkError, "not in a git repository"):
            launch.start("a", "r", path=folder, worktree="new")
        self.assertEqual(work.load_work()["sessions"], {})
        launch.start("a", "r", path=folder, worktree="here")

    def herdr_cannot_open_a_tab(self, workspaces):
        """herdr refuses to open the worktree, then fails the tab; returns where the worktree will be."""
        folder = os.path.join(self.path("wts"), "oke-a")
        orig = launch.runtime_herdr.worktree_folder
        launch.runtime_herdr.worktree_folder = lambda repo_, branch: folder
        self.addCleanup(setattr, launch.runtime_herdr, "worktree_folder", orig)
        launch.choose_runtime = launch.runtime_herdr.HerdrRuntime
        no = [{"stderr": json.dumps({"error": {"code": "tab_failed", "message": "no"}}), "exit": 1}]
        ok = lambda result: [{"stdout": json.dumps({"result": result})}]
        self.fake_herdr({"workspace list": ok({"workspaces": workspaces}), "pane list": ok({"panes": []}),
                         "worktree list": ok({"worktrees": []}), "worktree open": no, "tab create": no,
                         "workspace create": ok({"workspace": {"workspace_id": "w1"},
                                                 "root_pane": {"pane_id": "w1:p1"}}),
                         "pane get": ok({"pane": {"cwd": self.path("r")}}), "agent list": ok({"agents": []}),
                         "pane close": ok({})})
        return folder

    def has_branch(self, repo, branch):
        return launch.runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)[0] == 0

    def shown(self):
        return [{"workspace_id": "w1", "worktree": {"checkout_path": self.path("r")}}]

    def test_a_tab_herdr_cannot_open_leaves_no_branch_or_worktree(self):
        repo = self.git_repo("r")
        folder = self.herdr_cannot_open_a_tab(self.shown())
        with self.assertRaisesRegex(work.WorkError, "tab_failed"):
            launch.start("a", "r", path=repo)
        self.assertFalse(os.path.exists(folder))
        self.assertFalse(self.has_branch(repo, "oke/a"))
        self.assertEqual(work.load_work()["sessions"], {})

    def test_a_tab_herdr_cannot_open_keeps_a_branch_that_was_there(self):
        repo = self.git_repo("r")
        self.git(repo, "branch", "oke/a")
        folder = self.herdr_cannot_open_a_tab(self.shown())
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertFalse(os.path.exists(folder))
        self.assertTrue(self.has_branch(repo, "oke/a"))
        self.assertEqual(work.load_work()["sessions"], {})

    def test_a_branch_git_could_not_look_up_is_never_deleted(self):
        repo = self.git_repo("r")
        self.git(repo, "branch", "oke/a")
        self.herdr_cannot_open_a_tab(self.shown())
        real, failed = launch.runtime_herdr.git, []

        def flaky(*args):
            if "refs/heads/oke/a" in args and not failed:
                failed.append(args)
                return 128, "", "fatal: unable to read"  # the first look, the start's own
            return real(*args)
        launch.runtime_herdr.git = flaky
        self.addCleanup(setattr, launch.runtime_herdr, "git", real)
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertTrue(failed)
        self.assertTrue(self.has_branch(repo, "oke/a"))

    def test_a_tab_herdr_cannot_open_keeps_a_checkout_that_was_there(self):
        repo = self.git_repo("r")
        mine = self.path("mine")
        self.git(repo, "worktree", "add", "-q", "-b", "oke/a", mine)
        self.herdr_cannot_open_a_tab(self.shown())
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertTrue(os.path.isdir(mine))
        self.assertTrue(self.has_branch(repo, "oke/a"))
        self.assertEqual(work.load_work()["sessions"], {})

    def test_a_tab_herdr_cannot_open_closes_the_shell_of_a_workspace_opened_for_it(self):
        repo = self.git_repo("r")
        self.herdr_cannot_open_a_tab([])  # no workspace shows the repository yet: one is made, with a shell
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertIn(["pane", "close", "w1:p1"], self.herdr_calls())

    def test_a_leftover_branch_without_the_subfolder_is_named_in_the_refusal(self):
        repo = self.git_repo("r")
        self.git(repo, "branch", "oke/a")  # left behind before the folder was committed
        sub = os.path.join(repo, "web")
        os.makedirs(sub)
        open(os.path.join(sub, "f"), "w").close()
        self.git(repo, "add", "web")
        self.git(repo, "commit", "-qm", "web")
        with self.assertRaises(work.WorkError) as cm:
            launch.start("a", "r", path=sub)
        self.assertIn("the branch oke/a, which is already there, does not have it", str(cm.exception))

    def fail_bg_start(self):
        """The real bg runtime, whose session does not start (an untrusted folder)."""
        launch.choose_runtime = self._choose

        def boom(*a, **k):
            raise OSError("not trusted")
        orig = launch.runtime_bg.BgRuntime.start
        launch.runtime_bg.BgRuntime.start = boom
        self.addCleanup(setattr, launch.runtime_bg.BgRuntime, "start", orig)

    def test_a_failed_bg_start_leaves_no_folder_it_made(self):
        self.fail_bg_start()
        repo = self.git_repo("r")
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertEqual(os.listdir(repo), [".git"])

    def test_a_failed_bg_start_leaves_nothing_in_the_sessions_folder(self):
        launch.choose_runtime = self._choose
        bg = launch.runtime_bg

        def refuse(args, cwd=None):
            if args[:1] == ["agents"]:
                return "[]"
            raise bg.HerdrError("claude_failed", "boom")  # after OKe wrote the session's settings
        self.addCleanup(setattr, bg, "run_claude", bg.run_claude)
        bg.run_claude = refuse
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=self.git_repo("r"))
        self.assertFalse(os.path.exists(work.session_dir("a")))

    def test_a_failed_bg_start_keeps_the_folders_that_were_there(self):
        self.fail_bg_start()
        repo = self.git_repo("r")
        os.makedirs(os.path.join(repo, ".claude"))
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertEqual(os.listdir(os.path.join(repo, ".claude")), [])
        os.makedirs(os.path.join(repo, ".claude", "worktrees"))
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertEqual(os.listdir(os.path.join(repo, ".claude", "worktrees")), [])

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

    def test_a_failed_start_stops_its_session_and_waits_for_it_before_removing_the_worktree(self):
        # Windows keeps a folder while a process runs in it: stop the session, wait until it is gone, remove once
        repo = self.git_repo("r")
        seen = []

        def close(place):
            seen.append(("close", place, os.path.isdir(os.path.join(repo, ".claude", "worktrees", "oke-a"))))
            self.fake_agents([])  # the session ends
        self.rt.close = close

        def boom(*a, **k):
            a[-1]()
            self.fake_agents([row("a", "s-x", state="working", id="id-a")])  # it started, then failed
            raise OSError("not ready")
        self.rt.start = boom
        removes = []
        real = launch.runtime_herdr.git_worktree_remove
        launch.runtime_herdr.git_worktree_remove = lambda *x: (removes.append(x), real(*x))
        self.addCleanup(setattr, launch.runtime_herdr, "git_worktree_remove", real)
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertEqual(seen, [("close", "id-a", True)])  # stopped while its worktree was still there
        self.assertEqual(len(removes), 1)
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude", "worktrees", "oke-a")))

    def fail_start(self, repo, before=lambda: None):
        """The error a start in `repo` says when its runtime fails; `before` runs just before it does."""
        def boom(*a, **k):
            before()
            raise OSError("no herdr")
        self.rt.start = boom
        with self.assertRaises(work.WorkError) as c:
            launch.start("a", "r", path=repo)
        return str(c.exception)

    def test_a_failed_start_that_could_not_free_its_name_says_so(self):
        real = core.locked
        self.addCleanup(setattr, core, "locked", real)

        def busy(name, timeout=30):
            raise core.LockError("lock work is held by another OKe process")
        said = self.fail_start(self.git_repo("r"), lambda: setattr(core, "locked", busy))
        core.locked = real
        self.assertTrue(said.startswith("a did not start: no herdr"), said)
        self.assertIn("lock work is held", said)
        self.assertIn("oke release a", said)
        self.assertEqual(self.cli("release", "a"), 0, self.err)  # what it says to do frees the name
        self.assertNotIn("a", work.load_work()["sessions"])

    def test_a_failed_start_names_the_worktree_it_could_not_remove(self):
        def refuse(path, main=None):
            raise launch.HerdrError("worktree_failed", "in use")
        self.addCleanup(setattr, launch.runtime_herdr, "git_worktree_remove", launch.runtime_herdr.git_worktree_remove)
        launch.runtime_herdr.git_worktree_remove = refuse
        said = self.fail_start(self.git_repo("r"))
        self.assertIn("oke-a", said)
        self.assertIn("in use", said)
        self.assertNotIn("a", work.load_work()["sessions"])  # the name is free all the same

    def test_a_failed_start_whose_pane_is_gone_already_says_only_why_it_failed(self):
        def gone(place):
            raise launch.HerdrError("pane_not_found", "no such pane")
        self.rt.close = gone
        os.makedirs(self.path("x"))
        self.assertEqual(self.fail_start(self.path("x")), "a did not start: no herdr")

    def test_a_failed_start_keeps_what_an_earlier_session_of_the_name_left(self):
        # a released session's folder holds what the orchestrator decided for it
        log = os.path.join(work.session_dir("a"), "log.jsonl")
        os.makedirs(work.session_dir("a"))
        open(log, "w").close()

        def boom(*a, **k):
            raise OSError("not ready")
        self.rt.start = boom
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=self.git_repo("r"))
        self.assertEqual(os.listdir(work.session_dir("a")), ["log.jsonl"])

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
        with open(argv[argv.index("--settings") + 1]) as f:
            settings = json.load(f)
        env = settings["env"]
        self.assertEqual((settings["worktree"], settings["crossSessionInbound"]), ({"bgIsolation": "none"}, "accept"))
        self.assertEqual((env["OKE_WORK"], env["OKE_HOME"]), ("a", self.home))

    def test_a_change_made_while_it_starts_stays(self):
        # the record is saved once the runtime knows the name; `oke switch` may run before start ends
        def slow(name, place, argv, prompt, trusted, registered=lambda: None):
            registered()
            work.set_switch("a", "answer", True)
            work.set_switch("a", "ship", True)
            return {"pane_id": "p", "agent_session": {"value": "real-sid"}}
        self.rt.start = slow
        rec = launch.start("a", "r", path=self.git_repo("r"), answer=False)
        saved = work.load_work()["sessions"]["a"]
        self.assertEqual((saved["answer"], saved["ship"]), (True, True))
        self.assertEqual(saved["session"], "real-sid")
        self.assertEqual((rec["answer"], rec["session"]), (True, "real-sid"))

    def test_switches_from_the_defaults_or_the_start(self):
        work.set_switch(None, "answer", True)
        rec = launch.start("a", "r", path=self.git_repo("r"), ship=True)
        self.assertEqual((rec["answer"], rec["ship"]), (True, True))
        rec = launch.start("b", "r", path=self.git_repo("r2"), answer=False)
        self.assertEqual((rec["answer"], rec["ship"]), (False, False))
        with self.assertRaises(work.WorkError):
            launch.start("c", "r", path=self.git_repo("r3"), answer="yes")


class TestOffer(LaunchBase):
    """auto-answer is offered once, to the user of the orchestrator that made the first start."""

    def setUp(self):
        super(TestOffer, self).setUp()
        self.repo = self.git_repo("r")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-o"
        work.orchestrate()

    def offers(self, name, *more):
        self.assertEqual(self.cli("start", name, "--request", "r", "--path", self.repo, *more), 0, self.err)
        return "auto-answer" in self.out

    def test_the_first_start_offers_and_no_later_one(self):
        self.assertTrue(self.offers("a"))
        self.assertNotIn("offer", work.load_work()["sessions"]["a"])
        self.assertFalse(self.offers("b"))

    def test_not_where_the_user_chose_already(self):
        self.assertFalse(self.offers("a", "--answer", "off"))
        self.assertFalse(self.offers("b", "--ship", "on"))
        self.assertFalse(self.offers("c"))  # b has a switch on
        work.set_switch("b", "ship", False)
        work.set_switch(None, "answer", True)
        self.assertFalse(self.offers("d"))
        work.set_switch(None, "answer", False)
        work.set_switch("d", "answer", False)
        self.assertTrue(self.offers("e"))  # none of these used the offer up

    def test_only_the_orchestrator_is_told(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-other"
        self.assertFalse(self.offers("a"))
        del os.environ["CLAUDE_CODE_SESSION_ID"]
        self.assertFalse(self.offers("b"))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-o"
        self.assertTrue(self.offers("c"))

    def test_a_failed_start_does_not_use_it_up(self):
        good = self.rt.start

        def boom(*a, **k):
            a[-1]()
            raise OSError("no")
        self.rt.start = boom
        self.assertEqual(self.cli("start", "a", "--request", "r", "--path", self.repo), 1)
        self.rt.start = good
        self.assertTrue(self.offers("a"))

    def test_two_starts_at_once_offer_once(self):
        good, said = self.rt.start, []

        def first(*a, **k):
            self.rt.start = good
            said.append(launch.start("b", "r", path=self.repo).get("offer"))
            return good(*a, **k)
        self.rt.start = first
        said.append(launch.start("a", "r", path=self.repo).get("offer"))
        self.assertEqual(said, [True, None])

    def test_a_queued_one_offers_as_it_starts(self):
        launch.start("a", "r", path=self.repo, answer=False)
        self.assertFalse(self.offers("b", "--after", "a"))
        self.assertFalse(self.offers("c", "--after", "a", "--answer", "off"))
        self.assertEqual(self.cli("start", "c", "--now"), 0, self.err)
        self.assertNotIn("auto-answer", self.out)
        self.assertEqual(self.cli("start", "b", "--now"), 0, self.err)
        self.assertIn("auto-answer", self.out)

    def test_the_way_in(self):
        for runtime, way in (("bg", "claude attach a"), ("herdr", "new herdr tab"), ("herdr-app", "new herdr-app tab")):
            self.assertIn(way, launch.way_in("a", {"runtime": runtime}))
        self.assertIsNone(launch.way_in("a", {"runtime": "fake"}))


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
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertIn(["pane", "close", "p1"], self.herdr_calls())
        self.assertIn("a", work.load_work()["sessions"])

    def test_close_says_a_session_is_not_running(self):
        for runtime in ("bg", "herdr"):
            self.record(runtime)
            self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")

    def outside_herdr(self, agents, **adopted):
        """The session runs (claude agents, no pane id there) and OKe is run outside herdr, which lists `agents`."""
        self.record("herdr")
        if adopted:
            with core.locked("work"):
                data = work.load_work()
                data["sessions"]["a"].update(adopted=True, **adopted)
                work.save_work(data)
        self.fake_agents([{"name": "a", "sessionId": "s-a", "kind": "interactive", "status": "idle", "cwd": "/w"}])
        self.fake_herdr({"agent list": [{"stdout": json.dumps({"result": {"agents": agents}})}],
                         "pane close": [{"stdout": json.dumps({"result": {}})}]})
        del os.environ["HERDR_ENV"]

    def pane_closes(self):
        return [c for c in self.herdr_calls() if c[:2] == ["pane", "close"]]

    def test_close_from_outside_herdr_asks_herdr_for_the_pane(self):
        self.outside_herdr([{"name": "a", "pane_id": "p1"}])
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertEqual(self.pane_closes(), [["pane", "close", "p1"]])

    def test_close_from_outside_refuses_when_herdr_does_not_show_the_session(self):
        self.outside_herdr([{"name": "other", "pane_id": "p9"}])
        with self.assertRaisesRegex(work.WorkError, "nothing was closed"):
            launch.close("a")
        self.assertEqual(self.pane_closes(), [])

    def test_close_from_outside_refuses_when_herdr_cannot_be_asked(self):
        self.outside_herdr([])
        os.environ["OKE_HERDR"] = json.dumps(["no-such-program-oke"])
        with self.assertRaisesRegex(work.WorkError, "herdr_unavailable.*nothing was closed"):
            launch.close("a")

    def test_an_adopted_pane_without_an_agent_is_not_closed_from_outside(self):
        self.outside_herdr([], pane="p1")
        with self.assertRaisesRegex(work.WorkError, "nothing was closed"):
            launch.close("a")
        self.assertEqual(self.pane_closes(), [])

    def test_an_adopted_pane_herdr_shows_is_closed_from_outside(self):
        self.outside_herdr([{"pane_id": "p1"}], pane="p1")
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertEqual(self.pane_closes(), [["pane", "close", "p1"]])


class TestCloseSpare(LaunchBase):
    """The shell of a repository workspace opened for a session (worktree.spare)."""

    def setUp(self):
        super(TestCloseSpare, self).setUp()
        self.repo = self.git_repo("r")

    def record(self, name, spare=None, repo=None, terminal=None):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, agent=name, runtime="herdr", session="s-" + name,
                                                     repo=repo or self.repo,
                                                     worktree={"spare": spare, "spare_terminal": terminal})
            work.save_work(data)

    def herdr(self, running=("a",), screen="PS C:\\r> ", cwd=None, refuse=None, terminal="t1"):
        """herdr with the sessions `running` and shell w0:p1 in the repository showing `screen`."""
        agents = [{"name": n, "pane_id": "p-" + n} for n in running]
        ok = lambda result: [{"stdout": json.dumps({"result": result})}]
        closed = ok({})
        if refuse:
            closed = [{"stderr": json.dumps({"error": {"code": refuse, "message": "no"}}), "exit": 1}]
        self.fake_herdr({"agent list": ok({"agents": agents}), "pane close": ok({}), "pane close w0:p1": closed,
                         "pane get": ok({"pane": {"cwd": cwd or self.repo, "terminal_id": terminal}}),
                         "pane read": [{"stdout": screen + "\n\n"}]})

    def spare_closes(self):
        return self.herdr_calls().count(["pane", "close", "w0:p1"])

    def spare_of(self, name):
        return work.load_work()["sessions"][name]["worktree"]["spare"]

    def test_at_prompt(self):
        at = launch.runtime_herdr.at_prompt
        for screen in (u"PS C:\\r> \n\n", u"hello\nu@h:~$ ", u"\u276f", u"root# ", u"host% "):
            self.assertTrue(at(screen), screen)
        for screen in (u"PS C:\\r> npm start", u"Downloading 45%", u"Listening on port 80", u"", u" \n",
                       u"PS C:\\r> foreach {\n>> ", u"$ echo 'a\n> ", u">>> ", u"... "):
            self.assertFalse(at(screen), screen)

    def test_close_closes_the_idle_spare_and_forgets_it(self):
        self.record("a", "w0:p1")
        self.herdr()
        self.assertEqual(launch.close("a"), "closed a.")
        calls = self.herdr_calls()
        self.assertLess(calls.index(["pane", "close", "p-a"]), calls.index(["pane", "close", "w0:p1"]))
        self.assertIsNone(self.spare_of("a"))

    def left(self, screen="$ "):
        """Session a ended and its shell is still open in its worktree, as after a restart of herdr (seen live)."""
        wt = os.path.join(self.tmp, "wt")
        self.record("a")
        data = work.load_work()
        data["sessions"]["a"]["worktree"] = {"place": "w0:p1", "path": wt, "spare": None}
        work.save_work(data)
        self.herdr(running=(), cwd=wt, screen=screen)

    def test_close_takes_the_shell_an_ended_session_left_in_its_worktree(self):
        self.left()
        self.assertEqual(launch.close("a"), "a is not running: closed the empty shell left of it.")
        self.assertEqual(self.spare_closes(), 1)

    def test_close_leaves_that_shell_when_it_is_in_use(self):
        self.left("$ make")
        self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")
        self.assertEqual(self.spare_closes(), 0)

    def test_close_keeps_a_busy_spare_and_says_so(self):
        self.record("a", "w0:p1")
        self.herdr(screen="PS C:\\r> npm start")
        text = launch.close("a")
        self.assertTrue(text.startswith("closed a.\n"), text)
        self.assertIn("w0:p1", text)
        self.assertIn("command may be running", text)
        self.assertEqual(self.spare_closes(), 0)
        self.assertEqual(self.spare_of("a"), "w0:p1")

    def test_a_spare_herdr_refuses_to_close_is_quiet_and_kept(self):
        self.record("a", "w0:p1")
        self.herdr(refuse="confirmation_required")
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertEqual(self.spare_closes(), 1)
        self.assertEqual(self.spare_of("a"), "w0:p1")

    def test_a_spare_the_user_moved_elsewhere_stays(self):
        self.record("a", "w0:p1")
        self.herdr(cwd=self.path("elsewhere"))
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertEqual(self.spare_closes(), 0)

    def test_a_pane_id_that_is_now_another_shell_is_not_closed(self):
        self.record("a", "w0:p1", terminal="t1")
        self.herdr(terminal="t2")  # herdr reuses pane ids, and another herdr server has its own
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertEqual(self.spare_closes(), 0)

    def test_the_recorded_shell_is_closed(self):
        self.record("a", "w0:p1", terminal="t1")
        self.herdr(terminal="t1")
        launch.close("a")
        self.assertEqual(self.spare_closes(), 1)

    def test_a_start_records_which_shell_the_spare_is(self):
        ok = lambda result: [{"stdout": json.dumps({"result": result})}]
        self.fake_herdr({"workspace list": ok({"workspaces": []}), "pane list": ok({"panes": []}),
                         "worktree list": ok({"worktrees": []}), "tab rename": ok({}),
                         "workspace create": ok({"workspace": {"workspace_id": "w1"},
                                                 "root_pane": {"pane_id": "w0:p1"}}),
                         "worktree open": ok({"workspace": {"workspace_id": "w2"}, "root_pane": {"pane_id": "w2:p1"}}),
                         "pane get": ok({"pane": {"terminal_id": "t1"}})})
        got = launch.runtime_herdr.HerdrRuntime().open_worktree(self.repo, self.path("tree"), "a")
        self.assertEqual((got["spare"], got["spare_terminal"]), ("w0:p1", "t1"))

    def test_a_later_close_takes_an_earlier_records_spare(self):
        self.record("first", "w0:p1")
        self.record("a")
        self.herdr()
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertEqual(self.spare_closes(), 1)
        self.assertIsNone(self.spare_of("first"))

    def test_close_never_takes_another_repositorys_spare(self):
        self.record("other", "w0:p1", repo=self.git_repo("r2"))
        self.record("a")
        self.herdr()  # the shell would pass every other check: only its record's repository keeps it
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertEqual(self.spare_closes(), 0)

    def test_closing_an_ended_session_still_closes_the_spare(self):
        self.record("a", "w0:p1")
        self.herdr(running=())
        self.assertEqual(launch.close("a"), "a is not running: closed the empty shell left in %s." % self.repo)
        self.assertEqual(self.spare_closes(), 1)

    def test_a_spare_gone_is_forgotten_only_when_asked_from_inside(self):
        for inside, left in ((False, "w0:p1"), (True, None)):
            self.record("a", "w0:p1")
            self.herdr(running=())
            self.fake_herdr({"agent list": [{"stdout": json.dumps({"result": {"agents": []}})}], "pane get": [{"stderr": json.dumps({"error": {"code": "pane_not_found",
                                                                            "message": "no"}}), "exit": 1}]})
            if not inside:
                del os.environ["HERDR_ENV"]
            self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")
            self.assertEqual(self.spare_of("a"), left)

    def test_close_says_when_herdr_cannot_be_asked_for_the_spare(self):
        self.record("a", "w0:p1")
        os.environ["OKE_HERDR"] = json.dumps(["no-such-program-oke"])
        text = launch.close("a")
        self.assertTrue(text.startswith("a is not running: nothing was closed.\n"), text)
        self.assertIn("could not look at the shell", text)
        self.assertEqual(self.spare_of("a"), "w0:p1")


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

    def test_a_failed_start_keeps_an_earlier_sessions_history(self):
        repo = self.git_repo("r")
        work.log_event("a", {"at": 1.0, "text": "allow"})
        work.log_release("a", ["s-old"])

        def boom(*a, **k):
            a[-1]()
            raise OSError("no herdr")
        self.rt.start = boom
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=repo)
        self.assertEqual(len(work.log_entries("a")), 1)
        self.assertEqual(work.released_sessions("a"), ["s-old"])
        self.assertEqual(sorted(os.listdir(work.session_dir("a"))), ["log.jsonl", "released.jsonl"])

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


RULE = u"\u2500" * 60
# screens as Claude Code 2.1.357 drew them (seen live)
INPUT = u" Claude Code v2.1.357\n\n%s backend \u2500\n\u276f\u00a0Try \"how do I log an error?\"\n%s\n  auto mode on\n" % (RULE, RULE)
MCP = (u"%s\n  2 new MCP servers found in this project\n  Select any you wish to enable.\n\n  \u276f [\u2714] repro-a\n"
       u"    [\u2714] repro-b\n       Enable selected\n\n  space to select \u00b7 esc to reject all\n" % RULE)
TRUST = (u"%s\n Trust this folder?\n\n \u276f No, exit\n   Yes, I trust this folder\n\n"
         u" enter to confirm \u00b7 esc to cancel\n" % RULE)
# in a worktree of a repository not trusted yet (2.1.358)
TRUST_REPO = (u"%s\n Trust this repository?\n /r\n Opened from /w/r/oke-a\n\n \u276f No, exit\n"
              u"   Yes, I trust this repository\n\n enter to confirm \u00b7 esc to cancel\n" % RULE)


class TestNotDelivered(LaunchBase):
    def test_the_session_worktree_and_record_are_kept_and_the_dialog_is_named(self):
        repo = self.git_repo("r")
        sub = os.path.join(repo, "sub")
        os.makedirs(sub)
        with open(os.path.join(sub, "f"), "w") as f:
            f.write("x")
        self.git(repo, "add", "sub")
        self.git(repo, "commit", "-qm", "sub")

        def stuck(name, place, argv, prompt, trusted, registered=lambda: None):
            registered()
            raise launch.runtime_herdr.NotDelivered(u"2 new MCP servers found in this project")
        self.rt.start = stuck
        self.assertEqual(self.cli("start", "a", "--request", "do it", "--path", sub), 1)
        self.assertNotIn("started a", self.out)
        for part in ("not delivered", "2 new MCP servers found", "pane-wt", "first-prompt.md"):
            self.assertIn(part, self.err)
        rec = work.load_work()["sessions"]["a"]
        self.assertTrue(rec["undelivered"])
        self.assertNotIn("start", rec)
        self.assertTrue(os.path.isdir(rec["worktree"]["path"]))
        self.assertEqual([c for c in self.rt.calls if c[0] in ("worktree_close", "close")], [])
        with io.open(os.path.join(work.session_dir("a"), "first-prompt.md"), encoding="utf-8") as f:
            sent = f.read()
        self.assertTrue(sent.startswith(launch.DELEGATION))
        self.assertIn("do it", sent)
        self.assertIn("Do your work in its subfolder sub.", sent)


class TestHerdrPrompt(LaunchBase):
    OK = json.dumps({"id": "x", "result": {}})
    SID = "988c4ab6-af66-41dc-9199-81f5f7fbe01e"

    def transcript(self, *typed):
        conf = self.path("claude-config")
        os.environ["CLAUDE_CONFIG_DIR"] = conf
        folder = os.path.join(conf, "projects", "x")
        os.makedirs(folder)
        with io.open(os.path.join(folder, self.SID + ".jsonl"), "w", encoding="utf-8") as f:
            for text in typed:
                f.write(json.dumps({"type": "user", "origin": {"kind": "human"},
                                    "message": {"role": "user", "content": text}}) + u"\n")

    def test_a_prompt_in_the_transcript_is_delivered(self):
        # as claude keeps it
        self.transcript(u'\n\n<pasted_content id="8fa1">\ndo it\n\nnow\n</pasted_content id="8fa1">')
        self.run_start([INPUT], prompt=u"do it\n\nnow")
        self.typed_once()

    def test_a_prompt_that_reaches_the_transcript_late_is_delivered(self):
        looks = [False, False, True]
        self.addCleanup(setattr, launch.runtime_herdr, "taken", launch.runtime_herdr.taken)
        launch.runtime_herdr.taken = lambda argv, prompt: looks.pop(0)
        self.run_start([INPUT])
        self.assertEqual(looks, [])
        self.typed_once()

    def test_a_prompt_not_in_the_transcript_is_not_delivered_and_not_typed_again(self):
        self.transcript(u"something else")
        box = u"%s\n\u276f do it\n%s\n" % (RULE, RULE)
        self.assertEqual(self.not_delivered([INPUT, box], status="idle"), box)
        self.typed_once()

    def setUp(self):
        super(TestHerdrPrompt, self).setUp()
        for name, value in (("DIALOG_POLL", 0), ("INPUT_TRIES", 3), ("TAKEN_POLL", 0)):
            self.addCleanup(setattr, launch.runtime_herdr, name, getattr(launch.runtime_herdr, name, value))
            setattr(launch.runtime_herdr, name, value)

    def run_start(self, screens, status="working", prompt=u"do it", start=None, trusted=False):
        """start_agent on a fake herdr: `screens` are the visible ones in turn."""
        ok = [{"stdout": self.OK}]
        self.fake_herdr({"agent start": start or ok, "agent wait": ok, "agent prompt": ok, "agent send-keys": ok,
                         "agent read a --source visible": [{"stdout": t} for t in screens],
                         "agent get": [{"stdout": json.dumps({"result": {"agent": {"agent_status": status}}})}]})
        launch.runtime_herdr.start_agent("a", "w1:p1", ["--session-id", self.SID, "--name", "a"], prompt, trusted=lambda: trusted)

    def calls(self, *verb):
        with io.open(os.path.join(self.herdr_dir, "calls.log"), encoding="utf-8") as f:
            calls = [json.loads(l) for l in f if l.strip()]
        return [c for c in calls if c[:2] == list(verb)]

    def typed_once(self):
        self.assertEqual(len(self.calls("agent", "prompt")), 1)
        self.assertEqual(self.calls("agent", "send-keys"), [])

    def not_delivered(self, *a, **k):
        with self.assertRaises(launch.runtime_herdr.NotDelivered) as cm:
            self.run_start(*a, **k)
        return cm.exception.screen

    def test_the_first_prompt_is_herdrs_text_argument_whatever_it_starts_with(self):
        # herdr takes the word after the agent as the text, dashes and all (checked with herdr 0.9.5: a text
        # "--bogus" or "-x y" there reached the agent lookup, while "-x y" after --wait was "unknown option");
        # herdr has no `--` (it says "unknown option: --")
        prompt = u"--help is broken: fix it"
        self.transcript(prompt)
        self.run_start([INPUT], prompt=prompt)
        self.assertEqual([c[2:4] for c in self.calls("agent", "prompt")], [["a", prompt]])

    def test_nothing_is_typed_at_a_dialog_herdr_calls_idle(self):
        # seen live: herdr says idle at the MCP dialog, and typing there changed the selection
        self.assertIn("new MCP servers", self.not_delivered([MCP], status="idle"))
        self.assertEqual(self.calls("agent", "prompt") + self.calls("agent", "send-keys"), [])

    def test_the_prompt_waits_for_the_input_box(self):
        self.transcript(u"do it")
        self.run_start([u"", INPUT])
        self.typed_once()

    def test_the_trust_dialog_of_a_folder_and_of_a_worktrees_repository_are_answered(self):
        self.transcript(u"do it")
        for code in ("agent_not_ready", "timeout"):
            for dialog in (TRUST, TRUST_REPO):
                with self.subTest(code=code, dialog=dialog):
                    if os.path.exists(self.herdr_dir):
                        shutil.rmtree(self.herdr_dir)
                    os.makedirs(self.herdr_dir)
                    start = [{"stderr": json.dumps({"error": {"code": code, "message": "x"}}), "exit": 1}]
                    # a timeout is looked at once more: is it the trust dialog
                    self.run_start([dialog] * (2 if code == "timeout" else 1) + [INPUT], start=start, trusted=True)
                    self.assertEqual([c[3:] for c in self.calls("agent", "send-keys")], [["down", "enter"]])
                    self.assertEqual(len(self.calls("agent", "prompt")), 1)

    def test_the_trust_dialog_of_a_repository_not_the_sessions_is_not_answered(self):
        blocked = [{"stderr": json.dumps({"error": {"code": "agent_not_ready", "message": "blocked"}}), "exit": 1}]
        self.assertIn("Trust this repository", self.not_delivered([TRUST_REPO], start=blocked, trusted=False))
        self.assertEqual(self.calls("agent", "send-keys") + self.calls("agent", "prompt"), [])

    def test_a_start_that_failed_says_what_its_pane_shows(self):
        gone = [{"stderr": json.dumps({"error": {"code": "timeout", "message": "timed out"}}), "exit": 1}]
        ok = [{"stdout": self.OK}]
        self.fake_herdr({"agent start": gone, "agent read": ok, "pane read": [{"stdout": u"$ claude\nerror: bad option\n"}]})
        with self.assertRaises(launch.HerdrError) as cm:
            launch.runtime_herdr.start_agent("a", "w1:p1", [], "p", trusted=lambda: False)
        self.assertIn("error: bad option", str(cm.exception))

    def test_a_resumed_session_is_known_by_its_id(self):
        self.transcript(u"(OKe) go on")
        self.assertTrue(launch.runtime_herdr.taken(["--resume", self.SID, "--name", "a"], u"(OKe) go on"))

    def test_a_dialog_after_the_trust_dialog_stays_the_users(self):
        blocked = [{"stderr": json.dumps({"error": {"code": "agent_not_ready", "message": "blocked"}}), "exit": 1}]
        self.not_delivered([TRUST, MCP], status="idle", start=blocked, trusted=True)
        self.assertEqual([c[3:] for c in self.calls("agent", "send-keys")], [["down", "enter"]])
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_a_dialog_that_comes_up_over_the_prompt_gets_no_enter_and_no_second_copy(self):
        self.assertIn("new MCP servers", self.not_delivered([INPUT, MCP], status="idle"))
        self.typed_once()


class TestCli(LaunchBase):
    def test_a_held_lock_is_one_line(self):
        held = core.wait_lock
        core.wait_lock = lambda name, timeout: False
        self.addCleanup(setattr, core, "wait_lock", held)
        self.assertEqual(self.cli("switch", "--default", "answer", "on"), 1)
        self.assertEqual(self.err.strip(), "oke: lock work is held by another OKe process")

    def test_start_cli(self):
        repo = self.git_repo("r")
        self.assertEqual(self.cli("start", "a", "--request", "do it", "--path", repo, "--answer", "on",
                                  "--ship", "off"), 0, self.err)
        rec = work.load_work()["sessions"]["a"]
        self.assertEqual((rec["answer"], rec["ship"]), (True, False))
        self.assertTrue(self.rt.started()[4].startswith(launch.DELEGATION))
        self.assertEqual(self.cli("start", "b", "--request", "x", "--path", repo, "--size", "small"), 1)
        self.assertEqual(self.cli("clean", "a"), 1)

    def test_start_request_file(self):
        p = self.path("req.txt")
        with open(p, "wb") as f:
            f.write(u"Prüfung 検査".encode("utf-8"))
        self.assertEqual(self.cli("start", "a", "--request-file", p, "--path", self.path("x")), 1)
        os.makedirs(self.path("x"))
        self.assertEqual(self.cli("start", "a", "--request-file", p, "--path", self.path("x")), 0, self.err)
        self.assertEqual(work.load_work()["sessions"]["a"]["request"], u"Prüfung 検査")

    def test_start_request_file_with_a_bom(self):
        p = self.path("req.txt")
        with open(p, "wb") as f:
            f.write(u"\ufeffPrüfung 検査".encode("utf-8"))  # Notepad's UTF-8
        os.makedirs(self.path("x"))
        self.assertEqual(self.cli("start", "a", "--request-file", p, "--path", self.path("x")), 0, self.err)
        self.assertEqual(work.load_work()["sessions"]["a"]["request"], u"Prüfung 検査")

    def test_start_error_exit(self):
        self.plugins({})
        self.assertEqual(self.cli("start", "a", "--request", "r"), 1)
        self.assertIn("superpowers", self.err)


class TestResume(LaunchBase):
    def setUp(self):
        super(TestResume, self).setUp()
        self.repo = self.git_repo("r")
        self.rec = launch.start("a", "do it", path=self.repo)
        self.rt.calls = []
        self.said()

    def said(self, sid=None):
        folder = os.path.join(self.cfg, "projects", "x")
        os.makedirs(folder, exist_ok=True)
        with io.open(os.path.join(folder, (sid or self.rec["session"]) + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "origin": {"kind": "human"},
                                "message": {"role": "user", "content": "do it"}}) + u"\n")

    def edit(self, **fields):
        data = work.load_work()
        data["sessions"]["a"].update(fields)
        work.save_work(data)

    def refused(self, why):
        with self.assertRaises(work.WorkError) as cm:
            launch.resume("a")
        self.assertIn(why, str(cm.exception))
        self.assertEqual([c for c in self.rt.calls if c[0] == "start"], [])

    def test_goes_on_as_the_same_session_in_its_worktree(self):
        self.edit(closed=True, answer=True)
        launch.resume("a")
        _, name, place, argv, prompt, _ = self.rt.started()
        self.assertEqual((name, argv[:4]), ("a", ["--resume", self.rec["session"], "--name", "a"]))
        self.assertNotIn("--session-id", argv)
        self.assertEqual([c[1]["cwd"] for c in self.rt.calls if c[0] == "place_for_session"],
                         [self.rec["worktree"]["path"]])
        self.assertTrue(prompt.startswith("(OKe, "))
        self.assertIn("go on", prompt)
        with open(argv[argv.index("--settings") + 1]) as f:
            self.assertEqual(json.load(f)["env"]["OKE_WORK"], "a")
        now = work.load_work()["sessions"]["a"]
        self.assertEqual((now["session"], now["closed"], now["answer"], now["request"]),
                         (self.rec["session"], None, True, "do it"))

    def test_refused_when_it_cannot_go_on(self):
        self.fake_agents([row("a", self.rec["session"])])
        self.refused("a is running")
        self.fake_agents([])
        self.edit(runtime="interactive", adopted=True)
        self.refused("claude --resume " + self.rec["session"])
        self.edit(runtime="fake", adopted=None, queued={"after": "b"})
        self.refused("has not started")
        self.edit(queued=None, session="nowhere")
        self.refused("no transcript")
        self.edit(session=self.rec["session"])
        shutil.rmtree(self.rec["worktree"]["path"])
        self.refused("is gone")

    def test_an_adopted_background_session_stays_known_by_its_id(self):
        self.edit(runtime="bg", adopted=True)
        self.rt.name = "bg"
        launch.resume("a")
        self.assertTrue(work.load_work()["sessions"]["a"]["adopted"])

    def test_a_pane_it_had_is_forgotten_and_the_new_one_kept(self):
        self.edit(pane="old")
        launch.resume("a")
        self.assertIsNone(work.load_work()["sessions"]["a"].get("pane"))
        start = self.rt.start

        def with_pane(name, place, argv, prompt, trusted, registered=lambda: None):
            registered(pane="new")
        self.rt.start = with_pane
        launch.resume("a")
        self.assertEqual(work.load_work()["sessions"]["a"]["pane"], "new")
        self.rt.start = start

    def test_a_shell_opened_for_its_worktree_is_noted(self):
        self.rt.open_worktree = lambda main, path, label: {"id": "w9", "place": "p9", "spare": "p8", "spare_terminal": "t8"}
        launch.resume("a")
        tree = work.load_work()["sessions"]["a"]["worktree"]
        self.assertEqual((self.rt.started()[2], tree["id"], tree["spare"], tree["branch"]), ("p9", "w9", "p8", "oke/a"))
        self.assertEqual(tree["place"], "p9")

    def test_the_shell_the_session_left_goes_once_it_runs_again(self):
        self.rt.name, cleared = "herdr", []
        tree = dict(work.load_work()["sessions"]["a"]["worktree"], place="p1")
        self.edit(runtime="herdr", worktree=tree)
        self.rt.open_worktree = lambda main, path, label: {"id": "w9", "place": "p9"}
        self.rt.clear_spare = lambda pane, folder, terminal=None: cleared.append((pane, folder)) or "closed"
        launch.resume("a")
        self.assertEqual(cleared, [("p1", tree["path"])])
        self.edit(worktree=tree)

        def odd(pane, folder, terminal=None):
            cleared.append(pane)
            raise AttributeError("a reply of no known shape")
        self.rt.clear_spare = odd
        launch.resume("a")  # the session runs: nothing is undone
        self.assertEqual(work.load_work()["sessions"]["a"]["worktree"]["place"], "p9")
        self.edit(worktree=tree)

        def dialog(*a):
            raise launch.runtime_herdr.NotDelivered("Trust?")
        self.rt.start, cleared[:] = dialog, []
        with self.assertRaises(work.WorkError):
            launch.resume("a")
        self.assertEqual(cleared, ["p1"])

    def test_attach_to_one_that_ended_says_how_to_open_it(self):
        with self.assertRaises(work.WorkError) as cm:
            launch.attach("a")
        self.assertIn("a is not running: `oke resume a` opens it again", str(cm.exception))

    def test_a_shell_opened_for_nothing_closes_again(self):
        self.rt.name, spares = "herdr", []
        self.rt.open_worktree = lambda main, path, label: {"id": "w9", "place": "p9", "spare": "p8"}
        self.rt.close = lambda place: None
        self.rt.close_spare = lambda pane, folder: spares.append((pane, os.path.realpath(folder)))

        def fails(*a):
            raise work.WorkError("no")
        self.rt.start = fails
        with self.assertRaises(work.WorkError):
            launch.resume("a")
        self.assertEqual(spares, [("p8", os.path.realpath(self.repo))])

    def test_a_dialog_in_the_way_keeps_it_and_says_so(self):
        def stuck(name, place, argv, prompt, trusted, registered=lambda: None):
            registered()
            raise launch.runtime_herdr.NotDelivered(u"2 new MCP servers")
        self.rt.start = stuck
        with self.assertRaises(work.WorkError) as cm:
            launch.resume("a")
        self.assertIn("2 new MCP servers", str(cm.exception))
        self.assertTrue(work.load_work()["sessions"]["a"]["undelivered"])

    def test_a_failure_leaves_the_record_as_it_was(self):
        self.edit(closed=True)
        before = work.load_work()["sessions"]["a"]

        def fails(name, place, argv, prompt, trusted, registered=lambda: None):
            registered(pane="p9")
            raise launch.HerdrError("agent_not_ready", "claude ended")
        self.rt.start = fails
        with self.assertRaises(work.WorkError) as cm:
            launch.resume("a")
        self.assertIn("claude ended", str(cm.exception))
        self.assertEqual(work.load_work()["sessions"]["a"], before)
        self.assertTrue(os.path.isdir(self.rec["worktree"]["path"]))

    def test_the_cli(self):
        self.assertEqual(self.cli("resume", "a"), 0, self.err)
        self.assertIn("resumed a in %s" % self.rec["cwd"], self.out)


class TestCloseMarks(LaunchBase):
    def test_a_close_marks_the_record(self):
        launch.start("a", "r", path=self.git_repo("r"))
        self.assertIsNone(work.load_work()["sessions"]["a"]["closed"])
        launch.close("a")
        self.assertTrue(work.load_work()["sessions"]["a"]["closed"])

    def test_it_is_marked_before_it_ends_and_not_when_it_could_not_be_closed(self):
        # the watch may look in between, and would report a session that was cut off
        launch.start("a", "r", path=self.git_repo("r"))
        seen = []

        def end(name, record):
            seen.append(work.load_work()["sessions"]["a"]["closed"])
            raise work.WorkError("herdr cannot be asked")
        with mock.patch("launch._close", end), self.assertRaises(work.WorkError):
            launch.close("a")
        self.assertEqual(seen, [True])
        self.assertIsNone(work.load_work()["sessions"]["a"]["closed"])


class TestNoCommit(LaunchBase):
    def test_a_repository_without_a_commit_is_said(self):
        repo = self.path("empty")
        os.makedirs(repo)
        self.git(repo, "init", "-q")
        with self.assertRaises(work.WorkError) as cm:
            launch.start("a", "r", path=repo)
        self.assertIn("has no commit yet", str(cm.exception))
        self.assertEqual(self.rt.calls, [])
        launch.start("a", "r", path=repo, worktree="here")


class TestSynced(LaunchBase):
    """Plugins claude.ai keeps on this machine: plugins/synced/<organization>_<account>/<id>, in no record of installs."""

    def sync(self, name, bucket="org_acc", pid="p1"):
        folder = os.path.join(self.cfg, "plugins", "synced", bucket, pid)
        os.makedirs(os.path.join(folder, ".claude-plugin"))
        with open(os.path.join(folder, ".claude-plugin", "plugin.json"), "w") as f:
            json.dump({"name": name}, f)
        return folder

    def test_a_synced_superpowers_counts(self):
        self.plugins({})
        self.sync("other", pid="p2")
        self.assertFalse(launch.superpowers_installed())
        folder = self.sync("superpowers")
        self.assertEqual(launch.installed("superpowers"), [("superpowers@synced", folder, True, "synced")])
        self.assertTrue(launch.superpowers_installed(self.git_repo("r"), fresh=True))
        self.plugins({}, {"superpowers@synced": False})
        self.assertFalse(launch.superpowers_installed())

    def test_another_accounts_does_not(self):
        self.plugins({})
        self.sync("superpowers")
        for account, want in (("acc", True), ("else", False)):
            with open(os.path.join(self.cfg, ".claude.json"), "w") as f:
                json.dump({"oauthAccount": {"organizationUuid": "org", "accountUuid": account}}, f)
            self.assertEqual(launch.superpowers_installed(), want)


if __name__ == "__main__":
    unittest.main()
