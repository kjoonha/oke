"""BgRuntime against a fake `claude` (fake/herdr.py, which answers any argv from a scenario)."""
import io
import json
import os
import subprocess
import sys
import unittest

import core
import runtime_bg
import runtime_herdr
from runtime_herdr import HerdrError
from worktestutil import FAKE_HERDR, WorkBase

ROWS = [
    {"id": "a1", "sessionId": "s-1", "name": "fix-a", "state": "working", "cwd": "/r"},
    {"id": "a2", "sessionId": "s-2", "name": "docs", "state": "done", "cwd": "/r"},
    {"id": "a0", "sessionId": "s-0", "name": "fix-a", "state": "stopped", "cwd": "/r"},
]


def OUT(text):
    return {"stdout": text, "exit": 0}


class BgBase(WorkBase):
    def setUp(self):
        WorkBase.setUp(self)
        self.rt = runtime_bg.BgRuntime()
        self.repo = self.git_repo("repo")
        start_polls = runtime_bg.START_POLLS
        runtime_bg.START_POLLS = 2
        self.addCleanup(setattr, runtime_bg, "START_POLLS", start_polls)

    def fake(self, scenario):
        """`claude <argv>` answers from `scenario` (an argv prefix -> responses, as fake/herdr.py reads it)."""
        with io.open(os.path.join(self.herdr_dir, "scenario.json"), "w", encoding="utf-8") as f:
            json.dump(scenario, f)
        os.environ["FAKE_HERDR_DIR"] = self.herdr_dir
        os.environ["OKE_CLAUDE"] = json.dumps([sys.executable, FAKE_HERDR])

    def argv(self):
        """Every argv the fake claude was called with, in order."""
        with io.open(os.path.join(self.herdr_dir, "calls.log"), encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]


class TestBgRuntime(BgBase):
    def test_agents_map_states_and_drop_dead_ones(self):
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        agents = self.rt.agents()
        self.assertEqual([(a["name"], a["pane_id"], a["agent_status"]) for a in agents],
                         [("fix-a", "a1", "working"), ("docs", "a2", "idle")])
        self.assertEqual(agents[0]["agent_session"], {"value": "s-1"})

    def test_status_decides_between_working_and_idle(self):
        row = {"id": "a", "name": "n", "state": "working", "status": "idle"}
        self.assertEqual(runtime_bg.status_of(row), "idle")  # seen live on a waiting session
        self.assertEqual(runtime_bg.status_of(dict(row, status="busy")), "working")
        self.assertEqual(runtime_bg.status_of(dict(row, state="done", status=None)), "idle")
        self.assertEqual(runtime_bg.status_of(dict(row, state="blocked")), "idle")  # a question, not a dialog
        self.assertEqual(runtime_bg.status_of(dict(row, state="blocked", status="busy")), "blocked")
        self.assertIsNone(runtime_bg.status_of(dict(row, state="stopped")))

    def test_unknown_agent(self):
        self.fake({"agents --json": [OUT("[]")]})
        with self.assertRaises(HerdrError) as c:
            self.rt.agent("nobody")
        self.assertEqual(c.exception.code, "agent_not_found")

    def test_start_puts_prompt_last_after_dashes_and_adds_bg_settings(self):
        folder = self.path("agent")
        os.makedirs(folder)
        own = os.path.join(folder, "settings.json")
        with io.open(own, "w", encoding="utf-8") as f:
            f.write(json.dumps({"env": {"X": "1"}}))
        self.fake({"--bg": [OUT("started")],
                   "agents --json": [OUT("[]"), OUT(json.dumps(ROWS))]})
        # a prompt that starts with "-" would be read as an option (seen live: the session started idle)
        info = self.rt.start("fix-a", self.repo, ["--settings", own, "--allowedTools", "Bash"], "- fix the bug",
                             trusted=lambda: False)
        self.assertEqual(info["pane_id"], "a1")
        start = self.argv()[0]
        self.assertEqual(start[:3], ["--bg", "--name", "fix-a"])
        # `--` ends the options, a variadic one like --allowedTools included
        self.assertEqual(start[-2:], ["--", "- fix the bug"])
        self.assertEqual(start[start.index("--settings") + 1], own)

    def test_a_start_that_fails_at_once_says_why_and_leaves_no_row(self):
        jobs = self.path("conf/jobs/b7")
        os.makedirs(jobs)
        self.claude_json({self.repo.replace("\\", "/"): {"hasTrustDialogAccepted": True}})
        with io.open(os.path.join(jobs, "state.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"state": "failed", "detail": "exit 1 before init: bad option"}))
        failed = {"id": "b7", "name": "x", "state": "failed", "cwd": "/r"}
        self.fake({"--bg": [OUT(u"backgrounded \u00b7 b7 \u00b7 x\n")], "agents --json": [OUT(json.dumps([failed]))],
                   "rm": [OUT("")]})
        runtime_bg.START_POLLS = 30
        with self.assertRaises(HerdrError) as c:
            self.rt.start("x", self.repo, [], "go", trusted=lambda: False)
        self.assertIn("exit 1 before init: bad option", c.exception.message)
        self.assertEqual(len([a for a in self.argv() if a[0] == "agents"]), 1)
        self.assertEqual(self.argv()[-1], ["rm", "b7"])

    def test_a_resume_wakes_a_kept_job_without_options(self):
        # seen live: with options `claude --bg --resume` of a job it still lists starts a copy under another id
        kept = dict(ROWS[2], name="fix-b", id="b1", sessionId="s-9")
        alive = dict(kept, state="working")
        argv = ["--resume", "s-9", "--name", "fix-b", "--settings", "f"]
        self.fake({"--bg": [OUT("")], "agents --json": [OUT(json.dumps([kept])), OUT(json.dumps([alive]))]})
        self.rt.start("fix-b", self.repo, argv, "go on", trusted=lambda: False)
        self.assertEqual([a for a in self.argv() if a[0] == "--bg"], [["--bg", "--resume", "s-9", "--", "go on"]])

    def test_a_resume_finds_the_session_by_its_id_and_not_a_row_from_before(self):
        # an adopted session has a name of its own in Claude Code; its row says failed until it runs again
        kept = dict(ROWS[2], name="My task", id="b1", sessionId="s-9", state="failed")
        self.fake({"--bg": [OUT(u"backgrounded \u00b7 b1 \u00b7 My task")], "agents --json": [
            OUT(json.dumps([kept])), OUT(json.dumps([kept])), OUT(json.dumps([dict(kept, state="working")]))]})
        got = self.rt.start("mine", self.repo, ["--resume", "s-9", "--name", "mine"], "go on", trusted=lambda: False)
        self.assertEqual(got["pane_id"], "b1")
        self.assertEqual([a for a in self.argv() if a[0] == "rm"], [])

    def test_a_resume_of_a_job_no_longer_listed_takes_the_options(self):
        alive = dict(ROWS[0], name="fix-b", id="b1", sessionId="s-9")
        argv = ["--resume", "s-9", "--name", "fix-b", "--settings", "f"]
        self.fake({"--bg": [OUT("")], "agents --json": [OUT("[]"), OUT(json.dumps([alive]))]})
        self.rt.start("fix-b", self.repo, argv, "go on", trusted=lambda: False)
        self.assertEqual([a for a in self.argv() if a[0] == "--bg"],
                         [["--bg", "--name", "fix-b", "--resume", "s-9", "--settings", "f", "--", "go on"]])

    def claude_json(self, projects):
        conf = self.path("conf")
        os.makedirs(conf, exist_ok=True)
        with io.open(os.path.join(conf, ".claude.json"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"projects": projects}))
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = conf
        self.addCleanup(lambda: os.environ.pop("CLAUDE_CONFIG_DIR") if old is None
                        else os.environ.__setitem__("CLAUDE_CONFIG_DIR", old))

    def test_a_start_in_an_untrusted_folder_says_how_to_trust_it(self):
        place = self.path("home/sessions/backend")
        os.makedirs(place)
        self.claude_json({os.path.expanduser("~").replace("\\", "/"): {"hasTrustDialogAccepted": True}})
        self.fake({"go": [{"stderr": "no session", "exit": 1}]})
        with self.assertRaises(HerdrError) as c:
            self.rt.start("backend", place, [], "go", trusted=lambda: False)
        self.assertEqual(c.exception.code, "claude_failed")
        self.assertIn("has not trusted", c.exception.message)  # the home folder's trust does not count
        # what to do, step by step, and how to start it again
        self.assertIn('`cd "%s"`, run `claude`, choose "Yes, I trust this folder"' % place, c.exception.message)
        self.assertFalse(runtime_bg.trusted_by_claude(place))
        self.claude_json({self.path("home").replace("\\", "/"): {"hasTrustDialogAccepted": True}})
        self.assertTrue(runtime_bg.trusted_by_claude(place))  # trusted from the OKe home above it
        self.fake({"go": [{"stderr": "no session", "exit": 1}]})
        with self.assertRaises(HerdrError) as c:
            self.rt.start("backend", place, [], "go", trusted=lambda: False)
        self.assertNotIn("has not trusted", c.exception.message)

    def test_trust_above_a_repository_does_not_reach_into_it(self):
        # seen live: the folder above was trusted, and `claude --bg` in the repository's worktree still refused
        above = os.path.join(self.tmp, "above")
        repo = os.path.join(above, "shop")
        tree = os.path.join(repo, ".claude", "worktrees", "oke-tax")
        os.makedirs(os.path.join(repo, ".git"))
        os.makedirs(tree)
        io.open(os.path.join(tree, ".git"), "w").close()  # a worktree's .git is a file
        self.claude_json({above.replace("\\", "/"): {"hasTrustDialogAccepted": True}})
        self.assertFalse(runtime_bg.trusted_by_claude(repo))
        self.assertFalse(runtime_bg.trusted_by_claude(tree))
        self.fake({"go": [{"stderr": "Workspace not trusted. Run `claude` in %s once" % tree, "exit": 1}]})
        with self.assertRaises(HerdrError) as c:
            self.rt.start("tax", tree, [], "go", trusted=lambda: False)
        self.assertIn('`cd "%s"`' % repo, c.exception.message)
        self.assertEqual(c.exception.message.count("trusted"), 1)  # said once, not in Claude Code's words and OKe's
        self.assertNotIn(tree, c.exception.message)  # OKe removes the worktree of a failed start
        self.claude_json({repo.replace("\\", "/"): {"hasTrustDialogAccepted": True}})
        self.assertTrue(runtime_bg.trusted_by_claude(tree))

    def test_bypass_becomes_dont_ask(self):
        argv = runtime_bg.without_bypass(["--tools", "Bash,Edit", "--permission-mode", "bypassPermissions"])
        self.assertEqual(argv, ["--tools", "Bash,Edit", "--permission-mode", "dontAsk"])
        self.assertEqual(runtime_bg.without_bypass(["--permission-mode", "dontAsk"]),
                         ["--permission-mode", "dontAsk"])

    def test_close_stops_then_removes(self):
        self.fake({"stop": [{"stderr": "not running", "exit": 1}], "rm": [OUT("")]})
        self.rt.close("a0")
        self.assertEqual(self.argv(), [["stop", "a0"], ["rm", "a0"]])

    def test_attach_names_the_attach_command(self):
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        self.assertEqual(self.rt.attach("docs"), "claude attach docs")

    def test_an_npm_shim_starts_the_exe_it_names(self):
        bin_dir = os.path.join(self.tmp, "npm")
        exe = os.path.join(bin_dir, "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
        os.makedirs(os.path.dirname(exe))
        io.open(exe, "w").close()
        shim = os.path.join(bin_dir, "claude.cmd")
        with io.open(shim, "w") as f:
            # a JS shim names node.exe first: never start that
            f.write('@ECHO off\r\nIF EXIST "%dp0%\\node.exe" (SET "_prog=%dp0%\\node.exe")\r\n'
                    '"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe"   %*\r\n')
        io.open(os.path.join(bin_dir, "node.exe"), "w").close()
        old = core.shutil.which
        core.shutil.which = lambda name: shim
        try:
            self.assertEqual(core.find_claude(), exe)
            os.remove(exe)
            self.assertEqual(core.find_claude(), shim)  # the shim names nothing there: run it
            core.shutil.which = lambda name: None
            self.assertEqual(core.find_claude(), "claude")
        finally:
            core.shutil.which = old

    def test_output_in_the_console_code_page_is_read(self):
        # cmd.exe says "is not recognized" in the console's code page (cp1252 here, a German Windows), not UTF-8
        said = u"Der Befehl \"claude.exe\" ist entweder falsch geschrieben oder konnte nicht gefunden werden: ungültig."
        self.assertEqual(core.text_of(said.encode("cp1252"), fallback="cp1252"), said)
        self.assertEqual(core.text_of(said.encode("utf-8"), fallback="cp1252"), said)
        self.assertEqual(core.text_of(b"a\r\nb\xff", fallback="ascii"), u"a\nb\ufffd")
        # each line on its own: one line in the code page (or a cut UTF-8 tail) leaves the other lines UTF-8
        cut = u"検査".encode("utf-8")  # three bytes a letter
        self.assertEqual(core.text_of(cut + b"\n" + said.encode("cp1252"), fallback="cp1252"), u"検査\n" + said)
        self.assertEqual(core.text_of(cut + b"\n" + cut[:-1], fallback="ascii"), u"検査\n検\ufffd")

    def test_child_env_drops_nesting_variables(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        os.environ.update({"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "x", "AI_AGENT": "d",
                           "CLAUDE_CONFIG_DIR": "/c", "PATH_KEEP_ME": "y",
                           "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_OAUTH_TOKEN": "t",
                           "CLAUDE_CODE_SESSION_ID": "s", "CLAUDE_CODE_MESSAGING_SOCKET": "uds:x",
                           "CLAUDE_CODE_MESSAGING_TOKEN": "tok", "CLAUDE_CODE_CHILD_SESSION": "1",
                           "CLAUDE_PID": "1", "CLAUDE_PROJECT_DIR": "/p", "CLAUDE_PLUGIN_ROOT": "/r",
                           "CLAUDE_PLUGIN_DATA": "/d", "CLAUDE_ENV_FILE": "/e"})
        env = core.child_env()
        self.assertEqual(env["CLAUDE_CODE_USE_BEDROCK"], "1")  # the user's provider and login stay
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "t")
        for gone in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
                     "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_PID", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT",
                     "CLAUDE_PLUGIN_DATA", "CLAUDE_ENV_FILE"):
            self.assertNotIn(gone, env)  # a work session must never look like its parent
        self.assertNotIn("CLAUDECODE", env)
        self.assertNotIn("CLAUDE_CODE_ENTRYPOINT", env)
        self.assertNotIn("AI_AGENT", env)
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/c")
        self.assertEqual(env["PATH_KEEP_ME"], "y")

    def test_herdr_runs_without_the_callers_session_variables(self):
        import runtime_herdr
        seen = {}
        real = runtime_herdr.run_timed

        def spy(argv, timeout, **kw):
            seen.update(kw.get("env") or {"unset": True})
            return real(argv, timeout, **kw)
        runtime_herdr.run_timed = spy
        self.addCleanup(setattr, runtime_herdr, "run_timed", real)
        self.fake_herdr({"agent list": [{"stdout": json.dumps({"result": {"agents": []}})}]})
        os.environ.update({"CLAUDE_CODE_SESSION_ID": "s", "CLAUDE_CODE_MESSAGING_SOCKET": "uds:x"})
        runtime_herdr.list_agents()
        self.assertNotIn("unset", seen)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", seen)
        self.assertNotIn("CLAUDE_CODE_MESSAGING_SOCKET", seen)
        self.assertEqual(seen.get("HERDR_ENV"), "1")

    def test_git_runs_in_the_c_locale(self):
        seen = {}
        real = core.run_timed

        def spy(argv, timeout, **kw):
            seen.update(kw.get("env") or {})
            return real(argv, timeout, **kw)
        core.run_timed = spy
        self.addCleanup(setattr, core, "run_timed", real)
        os.environ["LANG"] = "ko_KR.UTF-8"
        core.git("--version")
        self.assertEqual((seen.get("LC_ALL"), seen.get("LANGUAGE")), ("C", "C"))
        self.assertIn("PATH", seen)

    def test_a_failed_worktree_add_leaves_no_folder(self):
        def fail(repo, path, branch, start=None):
            os.makedirs(os.path.dirname(path))  # git makes these first and leaves them when the checkout fails
            raise runtime_herdr.HerdrError("worktree_failed", "checkout failed")
        real = runtime_bg.git_worktree_add
        runtime_bg.git_worktree_add = fail
        self.addCleanup(setattr, runtime_bg, "git_worktree_add", real)
        with self.assertRaises(runtime_herdr.HerdrError):
            self.rt.worktree_create(self.repo, "oke/fix-a", "fix-a")
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".claude")))

    def test_a_checkout_left_of_the_branch_is_reused(self):
        first = self.rt.worktree_create(self.repo, "oke/fix-a", "fix-a")
        again = self.rt.worktree_create(self.repo, "oke/fix-a", "fix-a")
        self.assertEqual((again["path"], again["made_dirs"]), (first["path"], []))

    def test_worktree_inside_the_repo(self):
        wt = self.rt.worktree_create(self.repo, "oke/fix-a", "fix-a")
        self.assertEqual(wt["path"], os.path.join(self.repo, ".claude", "worktrees", "oke-fix-a"))
        self.assertTrue(os.path.isdir(wt["path"]))
        # main stays clean; a second worktree adds no second line
        runtime_herdr.git_worktree_remove(self.rt.worktree_create(self.repo, "oke/fix-b", "fix-b")["path"], self.repo)
        status = subprocess.check_output(["git", "-C", self.repo, "status", "--porcelain"])
        self.assertEqual(status.strip(), b"")
        with open(os.path.join(self.repo, ".git", "info", "exclude")) as f:
            self.assertEqual(f.read().count("/.claude/worktrees/"), 1)
        runtime_herdr.git_worktree_remove(wt["path"], self.repo)
        self.assertFalse(os.path.isdir(wt["path"]))


if __name__ == "__main__":
    unittest.main()
