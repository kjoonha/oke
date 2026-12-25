import os
import unittest

import adopt
import board
import launch
import runtime_app
import work
from test_launch import LaunchBase
from worktestutil import row

TAKEN = {"screen": "working", "status": {"state": "working"}, "transcript": True}
TRUST = {"screen": u"Trust this folder?\n\u276f No, exit\n  Yes, I trust this folder", "status": {"state": "blocked"}}


class AppBase(LaunchBase):
    def setUp(self):
        super(AppBase, self).setUp()
        launch.choose_runtime, launch.runtime_named = self._choose, self._named
        for name, value in (("START_POLL", 0), ("DIALOG_LOOKS", 3)):
            self.addCleanup(setattr, runtime_app, name, getattr(runtime_app, name))
            setattr(runtime_app, name, value)

    def record(self, name="a"):
        return work.load_work()["sessions"].get(name)

    def mine(self, state="live", label="a"):
        return {"t7": {"address": "t7", "state": state, "cwd": "/w", "labels": {"herdr.space": "s1", "oke.work": label}}}

    def put(self, **fields):
        data = work.load_work()
        data["sessions"]["a"] = work.new_record(data, **dict(
            dict(agent="a", session="sid-a", runtime="herdr-app", pane="t7"), **fields))
        work.save_work(data)


class ChooseTest(AppBase):
    def test_a_tab_of_the_app(self):
        self.fake_app()
        self.assertEqual(launch.choose_runtime().name, "herdr-app")
        os.environ["HERDR_ENV"] = "1"  # herdr run inside a tab of the app: its own tabs
        self.assertEqual(launch.choose_runtime().name, "herdr")

    def test_an_hc_terminal_the_app_does_not_show(self):
        self.fake_app({"t1": {"address": "t1", "state": "live", "labels": {}}})
        self.assertEqual(launch.choose_runtime().name, "bg")

    def test_hc_that_cannot_tell(self):
        self.fake_app(down=True)
        self.assertEqual(launch.choose_runtime().name, "bg")
        os.environ["OKE_HC"] = "no-such-program-here"
        self.assertEqual(launch.choose_runtime().name, "bg")


class StartTest(AppBase):
    def test_opens_a_tab_in_the_callers_space(self):
        self.fake_app(script=[{"screen": ""}, TAKEN])
        repo = self.git_repo("repo")
        launch.start("a", u"- fix it\n\n\ub458\uc9f8 \uc904", path=repo)
        r = self.record()
        self.assertEqual((r["runtime"], r["pane"]), ("herdr-app", "t100"))
        t = self.hc_terminals()["t100"]
        self.assertEqual(t["labels"], {"herdr.space": "s1", "oke.work": "a"})
        self.assertTrue(os.path.samefile(t["cwd"], os.path.join(repo, ".claude", "worktrees", "oke-a")))
        self.assertIn(u"- fix it\n\n\ub458\uc9f8 \uc904", t["argv"][-1])
        self.assertEqual(t["argv"][-2], "--")  # a prompt that starts with "-" is no option
        run = self.hc_calls("run")[0]
        self.assertIn("--no-parent", run)  # it outlives the orchestrator's tab
        self.assertEqual(self.hc_calls("keys"), [])

    def test_answers_the_trust_dialog_of_its_own_folder_once(self):
        self.fake_app(script=[TRUST, TRUST, TAKEN])
        repo = self.git_repo("repo")
        self.trust(repo)
        launch.start("a", "r", path=repo)
        self.assertEqual(self.hc_calls("keys"), [["keys", "t100", "down", "enter"]])

    def test_the_trust_dialog_of_a_repository_never_trusted_is_the_persons(self):
        self.fake_app(script=[TRUST])
        with self.assertRaises(work.WorkError) as e:
            launch.start("a", "r", path=self.git_repo("repo"))
        self.assertIn("Trust this folder", str(e.exception))
        self.assertEqual(self.hc_calls("keys"), [])

    def test_another_dialog_is_the_persons(self):
        self.fake_app(script=[{"screen": "2 new MCP servers", "status": {"state": "blocked"}}])
        with self.assertRaises(work.WorkError) as e:
            launch.start("a", "r", path=self.git_repo("repo"))
        self.assertIn("2 new MCP servers", str(e.exception))
        self.assertTrue(self.record()["undelivered"])
        self.assertEqual(self.hc_terminals()["t100"]["state"], "live")
        # claude agents does not list it yet, and it can still be seen, shown and closed
        self.assertEqual([r["state"] for r in board.rows()], ["waiting"])
        self.assertEqual(launch.attach("a"), "")
        self.assertIn("closed a.", launch.close("a"))
        self.assertNotIn("t100", self.hc_terminals())

    def test_claude_that_ends_at_once_leaves_nothing(self):
        self.fake_app(script=[{"screen": "bad option --x", "state": "finished"}])
        repo = self.git_repo("repo")
        with self.assertRaises(work.WorkError) as e:
            launch.start("a", "r", path=repo)
        self.assertIn("bad option --x", str(e.exception))
        self.assertIsNone(self.record())
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude", "worktrees", "oke-a")))
        self.assertEqual(sorted(self.hc_terminals()), ["t1"])

    def test_a_failed_start_ends_its_running_terminal(self):
        self.fake_app(script=[TAKEN])
        orig = runtime_app.AppRuntime._wait_taken

        def lost(rt, *args):
            raise launch.HerdrError("unavailable", "gone")
        runtime_app.AppRuntime._wait_taken = lost
        self.addCleanup(setattr, runtime_app.AppRuntime, "_wait_taken", orig)
        with self.assertRaises(work.WorkError):
            launch.start("a", "r", path=self.git_repo("repo"))
        self.assertEqual(sorted(self.hc_terminals()), ["t1"])


class AttachCloseTest(AppBase):
    def test_attach_shows_the_tab(self):
        self.fake_app(self.mine())
        self.put()
        self.assertEqual(launch.attach("a"), "")
        self.assertEqual(self.hc_calls("do"), [["do", "agent.focus", "--terminal", "t7"]])

    def test_attach_without_a_window_gives_the_way_in(self):
        self.fake_app(self.mine(), app_error="no Herdr window")
        self.put()
        self.assertIn("hc attach t7", launch.attach("a"))

    def test_close_from_outside_the_app(self):
        self.fake_app(self.mine())
        os.environ.pop("HC_TERMINAL_ID")
        self.put()
        self.assertEqual(launch.close("a"), "closed a.")
        self.assertNotIn("t7", self.hc_terminals())

    def test_never_another_terminal(self):
        for terminals in (self.mine(label="b"), self.mine(state="finished"), {}):
            self.fake_app(terminals)
            self.put()
            self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")
            with self.assertRaises(work.WorkError):
                launch.attach("a")
        self.assertEqual(self.hc_calls("kill"), [])

    def test_hc_that_cannot_tell_closes_nothing(self):
        self.fake_app(self.mine(), down=True)
        self.put()
        with self.assertRaises(work.WorkError) as e:
            launch.close("a")
        self.assertIn("cannot tell whether a is running", str(e.exception))


class AdoptTest(AppBase):
    def adopt(self, name="a", terminal="t1"):
        return adopt.adopt(name, None, {"CLAUDE_CODE_SESSION_ID": "sid-a", "HC_TERMINAL_ID": terminal},
                           self.git_repo("repo"))

    def test_a_session_in_a_tab_can_be_shown_and_closed(self):
        self.fake_app()
        self.adopt()
        self.assertEqual((self.record()["runtime"], self.record()["pane"]), ("herdr-app", "t1"))
        self.assertEqual(launch.attach("a"), "")
        self.assertEqual(launch.close("a"), "closed a.")

    def test_a_background_session_started_from_a_tab_is_not_in_it(self):
        self.fake_app()
        self.fake_agents([row("a", "sid-a", kind="background")])
        self.adopt()
        self.assertEqual(self.record()["runtime"], "bg")
        self.assertEqual(self.hc_calls("label"), [])

    def test_an_hc_terminal_outside_the_app_is_the_persons_own(self):
        self.fake_app({"t2": {"address": "t2", "state": "live", "labels": {}}})
        self.adopt(terminal="t2")
        self.assertEqual(self.record()["runtime"], "interactive")


class BareShellTest(AppBase):
    """After herdr-core restarts it opens a shell where a session was, with the session's label (seen live)."""

    def shell(self, screen="$ ", **fields):
        t = self.mine()["t7"]
        t.update(argv=["/bin/bash"], pid=5, foreground={"argv": ["/bin/bash"], "name": "bash", "pid": 5}, status=None)
        t.update(fields)
        self.fake_app({"t7": t}, script=[{"screen": screen}])
        self.put(cwd="/w")

    def test_the_session_does_not_run_in_it(self):
        self.shell()
        self.assertIsNone(runtime_app.of_session(self.record(), "a"))
        self.shell(status={"app": "claude-code", "state": "done"})  # adopted: started in the shell
        self.assertEqual(runtime_app.of_session(self.record(), "a"), "t7")

    def test_a_close_takes_an_idle_one_and_leaves_a_used_one(self):
        self.shell(screen="$ make\nbuilding", foreground={"argv": ["make"], "name": "make", "pid": 9})
        self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")
        self.assertIn("t7", self.hc_terminals())
        self.shell()
        self.assertEqual(launch.close("a"), "a is not running: closed the empty shell left of it.")
        self.assertNotIn("t7", self.hc_terminals())

    def test_the_shell_of_an_adopted_session_is_the_users(self):
        self.shell()
        self.put(cwd="/w", adopted=True)
        launch.close("a")
        self.assertIn("t7", self.hc_terminals())

    def test_an_undelivered_start_names_the_terminal(self):
        self.fake_app(script=[TRUST])
        with self.assertRaises(work.WorkError) as e:
            launch.start("a", "r", path=self.git_repo("repo"))
        self.assertIn("(pane t100)", str(e.exception))


if __name__ == "__main__":
    unittest.main()
