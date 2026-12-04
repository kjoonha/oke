"""BgRuntime against a fake `claude` binary (the fake herdr script, which answers
any argv from a scenario)."""
import io
import json
import os
import subprocess
import sys
import unittest

from test_oke import put_pm, SpawnBase, HERE, spawn_ok  # noqa: F401
import oke
import runtime_bg

ROWS = [
    {"id": "a1", "sessionId": "s-1", "name": "fix-a-w1", "state": "working", "cwd": "/r"},
    {"id": "a2", "sessionId": "s-2", "name": "pm-toy", "state": "done", "cwd": "/r"},
    {"id": "a0", "sessionId": "s-0", "name": "fix-a-w1", "state": "stopped", "cwd": "/r"},
]


def OUT(text):
    return {"stdout": text, "exit": 0}


class BgBase(SpawnBase):
    def fake(self, scenario):
        SpawnBase.fake(self, scenario)
        os.environ["OKE_CLAUDE"] = os.environ["OKE_HERDR"]

    def setUp(self):
        SpawnBase.setUp(self)
        self.rt = runtime_bg.BgRuntime()
        runtime_bg.START_POLLS = 2

    def argv(self):
        return self.calls()


class TestBgRuntime(BgBase):
    def test_agents_map_states_and_drop_dead_ones(self):
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        agents = self.rt.agents()
        self.assertEqual([(a["name"], a["pane_id"], a["agent_status"]) for a in agents],
                         [("fix-a-w1", "a1", "working"), ("pm-toy", "a2", "idle")])
        self.assertEqual(agents[0]["agent_session"], {"value": "s-1"})
        self.assertEqual(self.rt.place_id("a0"), "a0")  # a dead one can still be closed
        self.assertFalse(self.rt.place_exists("a0"))

    def test_status_decides_between_working_and_idle(self):
        row = {"id": "a", "name": "n", "state": "working", "status": "idle"}
        self.assertEqual(runtime_bg.status_of(row), "idle")  # seen live on a waiting PM
        self.assertEqual(runtime_bg.status_of(dict(row, status="busy")), "working")
        self.assertEqual(runtime_bg.status_of(dict(row, state="done", status=None)), "idle")
        self.assertEqual(runtime_bg.status_of(dict(row, state="blocked")), "idle")  # a question, not a dialog
        self.assertEqual(runtime_bg.status_of(dict(row, state="blocked", status="busy")), "blocked")
        self.assertIsNone(runtime_bg.status_of(dict(row, state="stopped")))

    def test_unknown_agent(self):
        self.fake({"agents --json": [OUT("[]")]})
        with self.assertRaises(oke.HerdrError) as c:
            self.rt.agent("nobody")
        self.assertEqual(c.exception.code, "agent_not_found")

    def test_start_puts_prompt_first_and_adds_bg_settings(self):
        folder = self.path("agent")
        os.makedirs(folder)
        lean = os.path.join(folder, "lean-settings.json")
        with io.open(lean, "w", encoding="utf-8") as f:
            f.write(json.dumps({"env": {"X": "1"}}))
        self.fake({"go": [OUT("started")],
                   "agents --json": [OUT("[]"), OUT(json.dumps(ROWS))]})
        info = self.rt.start("fix-a-w1", self.repo, ["--settings", lean, "--allowedTools", "Bash"], "go",
                             trusted=lambda: False)
        self.assertEqual(info["pane_id"], "a1")
        start = self.argv()[0]
        self.assertEqual(start[:4], ["go", "--bg", "--name", "fix-a-w1"])
        with io.open(start[start.index("--settings") + 1], encoding="utf-8") as f:
            merged = json.load(f)
        self.assertEqual(merged["env"], {"X": "1"})
        self.assertEqual(merged["worktree"], {"bgIsolation": "none"})
        self.assertEqual(merged["crossSessionInbound"], "accept")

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
        place = self.path("home/pms/backend")
        os.makedirs(place)
        self.claude_json({os.path.expanduser("~").replace("\\", "/"): {"hasTrustDialogAccepted": True}})
        self.fake({"go": [{"stderr": "no session", "exit": 1}]})
        with self.assertRaises(oke.HerdrError) as c:
            self.rt.start("backend", place, [], "go", trusted=lambda: False)
        self.assertEqual(c.exception.code, "claude_failed")
        self.assertIn("has not trusted", c.exception.message)  # the home folder's trust does not count
        self.assertFalse(runtime_bg.trusted_by_claude(place))
        self.claude_json({self.path("home").replace("\\", "/"): {"hasTrustDialogAccepted": True}})
        self.assertTrue(runtime_bg.trusted_by_claude(place))  # trusted from the OKe home above it
        self.fake({"go": [{"stderr": "no session", "exit": 1}]})
        with self.assertRaises(oke.HerdrError) as c:
            self.rt.start("backend", place, [], "go", trusted=lambda: False)
        self.assertNotIn("has not trusted", c.exception.message)

    def test_bypass_becomes_dont_ask_with_the_role_tools(self):
        argv = runtime_bg.without_bypass(["--tools", "Bash,Edit", "--permission-mode", "bypassPermissions"])
        self.assertEqual(argv, ["--tools", "Bash,Edit", "--permission-mode", "dontAsk",
                                "--allowedTools", "Bash", "Edit"])
        self.assertEqual(runtime_bg.without_bypass(["--permission-mode", "dontAsk"]),
                         ["--permission-mode", "dontAsk"])

    def test_close_stops_then_removes(self):
        self.fake({"stop": [{"stderr": "not running", "exit": 1}], "rm": [OUT("")]})
        self.rt.close("a0")
        self.assertEqual(self.argv(), [["stop", "a0"], ["rm", "a0"]])

    def test_keys_and_attach_name_the_attach_command(self):
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        self.assertEqual(self.rt.attach("pm-toy"), "claude attach a2")
        with self.assertRaises(oke.HerdrError) as c:
            self.rt.keys("pm-toy", ["enter"])
        self.assertIn("claude attach a2", str(c.exception))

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
        old = runtime_bg.shutil.which
        runtime_bg.shutil.which = lambda name: shim
        try:
            self.assertEqual(runtime_bg.find_claude(), exe)
            os.remove(exe)
            self.assertEqual(runtime_bg.find_claude(), shim)  # the shim names nothing there: run it
            runtime_bg.shutil.which = lambda name: None
            self.assertEqual(runtime_bg.find_claude(), "claude")
        finally:
            runtime_bg.shutil.which = old

    def test_child_env_drops_nesting_variables(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        os.environ.update({"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "x", "AI_AGENT": "d",
                           "CLAUDE_CONFIG_DIR": "/c", "PATH_KEEP_ME": "y",
                           "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_OAUTH_TOKEN": "t",
                           "CLAUDE_CODE_SESSION_ID": "s"})
        env = runtime_bg.child_env()
        self.assertEqual(env["CLAUDE_CODE_USE_BEDROCK"], "1")  # the user's provider and login stay
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "t")
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", env)
        self.assertNotIn("CLAUDECODE", env)
        self.assertNotIn("CLAUDE_CODE_ENTRYPOINT", env)
        self.assertNotIn("AI_AGENT", env)
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/c")
        self.assertEqual(env["PATH_KEEP_ME"], "y")

    def test_worktree_inside_the_repo(self):
        git = lambda *a: subprocess.check_call(["git", "-C", self.repo] + list(a),
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not os.path.isdir(os.path.join(self.repo, ".git")):
            git("init", "-q")
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base")
        wt = self.rt.worktree_create(self.repo, "oke/fix-a", "fix-a")
        self.assertEqual(wt["path"], os.path.join(self.repo, ".claude", "worktrees", "oke-fix-a"))
        self.assertTrue(os.path.isdir(wt["path"]))
        # main stays clean; a second worktree adds no second line
        self.rt.worktree_remove(self.rt.worktree_create(self.repo, "oke/fix-b", "fix-b")["id"])
        status = subprocess.check_output(["git", "-C", self.repo, "status", "--porcelain"])
        self.assertEqual(status.strip(), b"")
        with open(os.path.join(self.repo, ".git", "info", "exclude")) as f:
            self.assertEqual(f.read().count("/.claude/worktrees/"), 1)
        self.rt.worktree_remove(wt["id"])
        self.assertFalse(os.path.isdir(wt["path"]))


class TestSpawnInBg(BgBase):
    def test_spawn_records_the_session_id_as_the_place(self):
        os.environ["OKE_RUNTIME"] = "bg"
        a = self.assignment("pm-toy", "pm")
        os.makedirs(oke.pm_dir("pm-toy"))  # where the PM runs
        prompt = oke.FIRST_PROMPT.format(agent="pm-toy", role="pm", path=a.replace("\\", "/"))
        self.fake({"agents --json": [OUT("[]"), OUT("[]"), OUT(json.dumps(ROWS))],
                   prompt: [OUT("started")]})
        self.assertEqual(self.cli("spawn", a), 0, self.err)
        self.assertEqual(json.loads(self.out), {"agent": "pm-toy", "pane": "a2", "session": "s-2"})
        rec = self.pm_record()
        self.assertEqual((rec["pane"], rec["terminal"]), ("a2", "a2"))
        self.assertEqual(self.argv()[1][0], prompt)

    def start_dead_pm(self, spawn_codes, open_job=True):
        os.environ["OKE_RUNTIME"] = "bg"
        st = oke.load_state()
        put_pm(st, "k", {"agent": "pm-toy", "pane": "a2", "session": "s-old", "role": "pm", "seq": 1})
        if open_job:
            st["jobs"]["fix-a"] = {"pm": "pm-toy", "phase": "working"}
        oke.save_state(st)
        seen = []
        was_spawn, was_alive = oke.cmd_spawn, oke.pm_alive
        self.addCleanup(setattr, oke, "cmd_spawn", was_spawn)
        self.addCleanup(setattr, oke, "pm_alive", was_alive)
        codes = list(spawn_codes)
        oke.pm_alive = lambda state, name: False

        def spawn(args):
            seen.append(args.resume)
            return codes.pop(0)
        oke.cmd_spawn = spawn
        return seen

    def test_a_dead_pm_with_an_open_job_comes_back_with_its_conversation(self):
        seen = self.start_dead_pm([0])
        self.assertEqual(oke.pm_running("pm-toy"), "resumed")
        self.assertEqual(seen, ["s-old"])

    def test_a_pm_whose_resume_fails_starts_fresh_and_it_is_logged(self):
        seen = self.start_dead_pm([1, 0])
        self.assertEqual(oke.pm_running("pm-toy"), "spawned")
        self.assertEqual(seen, ["s-old", None])
        self.assertIn("dead", [e["kind"] for e in oke.read_feedback()])

    def test_a_resume_that_shows_up_late_is_not_started_twice(self):
        seen = self.start_dead_pm([1, 0])
        was = oke.agent_named
        self.addCleanup(setattr, oke, "agent_named", was)
        oke.agent_named = lambda name: True
        self.assertEqual(oke.pm_running("pm-toy"), "resumed")
        self.assertEqual(seen, ["s-old"])

    def test_a_herdr_era_pm_is_closed_and_resumed_once(self):
        seen = self.start_dead_pm([0])
        st = oke.load_state()
        st["pms"]["pm-toy"]["pm"]["pane"] = "w1:p3"
        oke.save_state(st)
        closed = []
        was = oke.close_other_pm
        self.addCleanup(setattr, oke, "close_other_pm", was)
        oke.close_other_pm = lambda record, pm: closed.append(record["pane"]) or True
        self.assertEqual(oke.pm_running("pm-toy"), "resumed")
        self.assertEqual((closed, seen), (["w1:p3"], ["s-old"]))
        self.assertIsNone(oke.load_state()["pms"]["pm-toy"]["pm"]["pane"])

    def test_a_pm_that_could_not_be_stopped_there_is_not_started_twice(self):
        self.start_dead_pm([0])
        st = oke.load_state()
        st["pms"]["pm-toy"]["pm"]["pane"] = "w1:p3"
        oke.save_state(st)
        was = oke.close_other_pm
        self.addCleanup(setattr, oke, "close_other_pm", was)
        oke.close_other_pm = lambda record, pm: False
        with self.assertRaises(oke.StateError):
            oke.pm_running("pm-toy")
        self.assertEqual(oke.load_state()["pms"]["pm-toy"]["pm"]["pane"], "w1:p3")  # kept: it may still run

    def test_an_orchestrator_in_a_herdr_pane_is_known_by_its_session(self):
        st = oke.load_state()
        st["orchestrator"].update({"pane": "session:sid-o", "session": "sid-o"})
        oke.save_state(st)
        was = oke.list_agents
        self.addCleanup(setattr, oke, "list_agents", was)
        oke.list_agents = lambda: []
        me, _ = oke.whoami(oke.load_state(), "w1:p1", "sid-o")
        self.assertEqual(me[0], "orchestrator")

    def test_a_dead_pm_with_no_open_job_starts_fresh(self):
        seen = self.start_dead_pm([0], open_job=False)
        self.assertEqual(oke.pm_running("pm-toy"), "spawned")
        self.assertEqual(seen, [None])

    def test_pms_run_in_herdr_tabs_inside_herdr(self):
        del os.environ["OKE_RUNTIME"]
        self.assertEqual(oke.runtime().name, "bg")
        os.environ["HERDR_ENV"] = "1"
        self.assertEqual(oke.runtime().name, "herdr")  # tabs beside the orchestrator's
        self.assertEqual(oke.places().name, "herdr")

    def test_places_named_in_state(self):
        del os.environ["OKE_RUNTIME"]
        st = oke.load_state()
        st["runtime"] = "herdr"
        oke.save_state(st)
        self.assertEqual(oke.places().name, "herdr")
        self.assertEqual(oke.runtime().name, "herdr")
        os.environ["OKE_PLACES"] = "bg"
        self.assertEqual(oke.places().name, "bg")
        del os.environ["OKE_PLACES"]


class TestDeliverInBg(BgBase):
    def test_wait_hands_the_mail_to_the_caller(self):
        os.environ["OKE_RUNTIME"] = "bg"
        self.job("fix-a", "working")
        st = oke.load_state()
        put_pm(st, oke.repo_key(self.repo), {"agent": "pm-toy", "pane": "a2", "session": "s-2"})
        oke.save_state(st)
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        self.assertEqual(self.cli("send", "pm-toy", "stop", "now"), 0, self.err)
        line = oke.wait_loop("pm-toy", None, None, poll=0, max_polls=10, jobs_key="pm-toy")
        self.assertEqual(json.loads(line), {"deliver": {"to": "pm-toy", "text": "OKe inbox: user: stop now"}})
        self.assertEqual(oke.inbox_messages("pm-toy"), [])


class TestIdentityInBg(BgBase):
    def setUp(self):
        BgBase.setUp(self)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sid-orch"

    def test_claim_outside_herdr_picks_bg_and_records_the_session(self):
        del os.environ["OKE_RUNTIME"]
        self.fake({"agents --json": [OUT("[]")]})
        self.assertEqual(self.cli("status", "--claim"), 0, self.err)
        st = oke.load_state()
        self.assertEqual(st["runtime"], "bg")
        self.assertEqual(st["orchestrator"]["pane"], "session:sid-orch")

    def bg_pm(self):
        os.environ["OKE_RUNTIME"] = "bg"
        self.job("fix-a", "working")
        st = oke.load_state()
        put_pm(st, oke.repo_key(self.repo), {"agent": "pm-toy", "pane": "a2", "session": "s-2"})
        oke.save_state(st)

    def test_tick_knows_a_bg_pm_by_its_session(self):
        self.bg_pm()
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        self.assertEqual(self.cli("tick", "--pane", "session:s-2"), 0, self.err)
        self.assertEqual(json.loads(self.out)["agent"], "pm-toy")

    def test_a_bg_pms_tick_names_it(self):
        os.environ["OKE_RUNTIME"] = "bg"
        st = oke.load_state()
        st["orchestrator"] = {"pane": "session:sid-orch"}
        put_pm(st, oke.repo_key(self.repo), {"agent": "pm-toy", "pane": "a2", "session": "s-2"})
        oke.save_state(st)
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        self.assertEqual(self.cli("tick", "--pane", "session:s-2"), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["role"], "pm")


class TestBoardAndScreen(BgBase):
    def test_board_text(self):
        os.environ["OKE_RUNTIME"] = "bg"
        self.job("fix-a", "working")
        st = oke.load_state()
        st["jobs"]["fix-a"]["subagents"] = {"a1b2c3d4e5": {"type": "oke:worker", "at": 1}}
        oke.save_state(st)
        self.fake({"agents --json": [OUT(json.dumps(ROWS))]})
        self.assertEqual(self.cli("board"), 0, self.err)
        self.assertIn("To do for you: 0 questions", self.out)
        self.assertRegex(self.out, r"  job fix-a: working \S \d+ min\n    plan \S \[work\] \S review \S done\n")
        self.assertNotIn("fix-a-worker-a1b2c3", self.out)  # subagents only on the full board
        self.assertEqual(self.cli("board", "--full"), 0, self.err)
        self.assertIn("    worker fix-a-worker-a1b2c3: working", self.out)

    def test_screen_strips_terminal_escapes(self):
        log = "\x1b[38;2;1;2;3mhello\x1b[K\n\x1b[mhello\nworld \x1b]0;t\x07\n"
        self.fake({"agents --json": [OUT(json.dumps(ROWS))], "logs": [OUT(log)]})
        self.assertEqual(self.rt.screen("pm-toy"), "hello\nworld\n")


if __name__ == "__main__":
    unittest.main()
