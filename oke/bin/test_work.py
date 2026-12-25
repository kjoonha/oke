import json
import unittest
from unittest import mock

import adopt
import core
import work
from worktestutil import WorkBase, row


class TestWork(WorkBase):
    def test_defaults_when_no_file(self):
        self.assertEqual(work.load_work()["defaults"], {"answer": False, "ship": False})
        self.assertEqual(work.load_work()["sessions"], {})
        self.assertIsNone(work.load_work()["orchestrator"])

    def test_switches_saved_under_their_old_names_carry_over(self):
        # before 1.x the switches were `before` (now answer) and `after` (now ship)
        core.write_json_atomic(work.work_path(), {
            "orchestrator": None, "defaults": {"before": True, "after": False},
            "sessions": {"a": {"request": "r", "before": False, "after": True},
                         "b": {"request": "r", "before": True, "answer": False}}})
        data = work.load_work()
        self.assertEqual(data["defaults"], {"answer": True, "ship": False})
        self.assertEqual((work.switch_of(data, "a", "answer"), work.switch_of(data, "a", "ship")), (False, True))
        self.assertFalse(work.switch_of(data, "b", "answer"))  # a new name already there wins
        self.assertNotIn("before", data["sessions"]["a"])
        work.set_switch("a", "answer", True)  # a save writes the new names only
        saved = core.read_json(work.work_path(), {})
        self.assertEqual(saved["defaults"], {"answer": True, "ship": False})
        self.assertEqual({k: saved["sessions"]["a"].get(k) for k in ("answer", "ship", "before", "after")},
                         {"answer": True, "ship": True, "before": None, "after": None})

    def test_a_broken_file_is_refused_and_kept(self):
        for broken in (b"", b'{"sessions": {"a"', b"\xff\xfe", b"[]", b'{"sessions": []}'):
            with self.subTest(broken=broken):
                with open(work.work_path(), "wb") as f:
                    f.write(broken)
                with self.assertRaisesRegex(work.WorkError, "work.json"):
                    work.set_switch(None, "answer", True)
                with open(work.work_path(), "rb") as f:
                    self.assertEqual(f.read(), broken)

    def test_a_file_that_cannot_be_opened_is_refused_and_kept(self):
        self.add("a")
        with open(work.work_path(), "rb") as f:
            before = f.read()
        # what a lock another program holds (antivirus, sync) raises on Windows
        with mock.patch("files.read_text", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaisesRegex(work.WorkError, "work.json"):
                work.set_switch(None, "answer", True)
        with open(work.work_path(), "rb") as f:
            self.assertEqual(f.read(), before)

    def add(self, name):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, request="r")
            work.save_work(data)

    def test_switches_default_and_override(self):
        work.set_switch(None, "answer", True)
        self.add("a")
        data = work.load_work()
        self.assertTrue(work.switch_of(data, "a", "answer"))
        self.assertFalse(work.switch_of(data, "a", "ship"))
        self.assertTrue(work.any_switch(data, "a"))
        work.set_switch("a", "answer", False)
        work.set_switch("a", "ship", True)
        data = work.load_work()
        self.assertFalse(work.switch_of(data, "a", "answer"))
        self.assertTrue(work.switch_of(data, "a", "ship"))
        self.assertEqual(data["defaults"], {"answer": True, "ship": False})
        work.set_switch("a", "ship", False)
        self.assertFalse(work.any_switch(work.load_work(), "a"))

    def test_switch_rejects_bad_values(self):
        self.add("a")
        with self.assertRaises(work.WorkError):
            work.set_switch("a", "middle", True)
        with self.assertRaises(work.WorkError):
            work.set_switch("a", "answer", "yes")
        with self.assertRaises(work.WorkError):
            work.set_switch("nobody", "answer", True)

    def test_unknown_session_has_no_switch_on(self):
        work.set_switch(None, "answer", True)
        self.assertFalse(work.any_switch(work.load_work(), "nobody"))

    def test_get_session_unknown(self):
        with self.assertRaisesRegex(work.WorkError, "unknown session: x"):
            work.get_session(work.load_work(), "x")

    def test_name_pattern(self):
        self.assertTrue(work.NAME.match("fix-a1"))
        for bad in ("", "-a", "A", "a_b", "a" * 41, "a-"):
            self.assertFalse(work.NAME.match(bad), bad)

    def test_same_agent_ignores_reused_pane(self):
        rec = {"agent": "a", "session": "s1", "pane": "p1"}
        self.assertFalse(work.same_agent(rec, {"name": "b", "pane_id": "p1"}))
        self.assertTrue(work.same_agent(rec, {"name": "a"}))
        self.assertTrue(work.same_agent(rec, {"name": "x", "agent_session": {"value": "s1"}}))

    def test_caller_by_session_then_orchestrator_then_env(self):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, session="s-a")
            data["orchestrator"] = {"name": "orch", "session": "s-o"}
            work.save_work(data)
        self.assertEqual(work.caller({"OKE_WORK": "b"}, {"session_id": "s-o"}), ("orchestrator", None))
        self.assertEqual(work.caller({"OKE_WORK": "b"}, {"session_id": "other"}), ("work", "b"))
        self.assertEqual(work.caller({}, {"session_id": "s-a"}), ("work", "a"))
        self.assertEqual(work.caller({}, {"session_id": "s-o"}), ("orchestrator", None))
        self.assertEqual(work.caller({}, {"session_id": "other"}), (None, None))
        self.assertEqual(work.caller({}, {}), (None, None))

    def started_then_released(self):
        """The environment of a session `oke start` made as a, then released: it keeps OKE_WORK while it runs."""
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, session="s-a")
            work.save_work(data)
        adopt.release_session("a")
        return {"CLAUDE_CODE_SESSION_ID": "s-a", "OKE_WORK": "a"}

    def test_a_released_work_session_can_become_the_orchestrator(self):
        env = self.started_then_released()
        self.assertEqual(work.orchestrate(env)["orchestrator"]["session"], "s-a")
        self.assertEqual(work.caller(env, {"session_id": "s-a"}), ("orchestrator", None))

    def test_a_released_session_is_not_the_one_started_anew_under_its_name(self):
        env = self.started_then_released()
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, session="s-new")
            work.save_work(data)
        self.assertEqual(work.caller(env, {"session_id": "s-a"}), (None, None))
        work.orchestrate(env)
        self.assertEqual(work.caller(env, {"session_id": "s-a"}), ("orchestrator", None))

    def test_the_orchestrator_is_one_even_after_a_release_and_clear(self):
        env = dict(self.started_then_released(), CLAUDE_CODE_SESSION_ID="s-after-clear")  # an id no release kept
        work.orchestrate(env)
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, session="s-new")  # it starts a session of that name
            work.save_work(data)
        self.assertEqual(work.caller(env, {"session_id": "s-after-clear"}), ("orchestrator", None))

    def test_orchestrate_refuses_a_started_session_after_clear(self):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, session="s-a")
            work.save_work(data)
        with self.assertRaises(work.WorkError) as c:
            work.orchestrate({"CLAUDE_CODE_SESSION_ID": "s-after-clear", "OKE_WORK": "a"})
        self.assertIn("this is OKe's work session a", str(c.exception))

    def test_orchestrate_refuses_an_adopted_session(self):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, session="s-a", adopted=True)
            work.save_work(data)
        with self.assertRaises(work.WorkError) as c:
            work.orchestrate({"CLAUDE_CODE_SESSION_ID": "s-a"})
        self.assertEqual(str(c.exception), "this session is OKe's work session a: release it first (oke release a)")
        self.assertIsNone(work.load_work()["orchestrator"])
        work.orchestrate({"CLAUDE_CODE_SESSION_ID": "s-o"})
        self.assertEqual(work.load_work()["orchestrator"]["session"], "s-o")

    def test_orchestrator_alive_false_when_unregistered_or_gone(self):
        self.fake_agents([row("orch", "s-o")])
        self.assertFalse(work.orchestrator_alive(work.load_work()))
        data = work.load_work()
        data["orchestrator"] = {"name": "orch", "session": "s-o"}
        self.assertTrue(work.orchestrator_alive(data))
        self.fake_agents([row("orch", "s-o", state="stopped")])
        self.assertFalse(work.orchestrator_alive(data))
        self.fake_agents([])
        self.assertFalse(work.orchestrator_alive(data))

    def test_live_sessions_joins_herdr_and_claude(self):
        self.fake_agents([row("b", "s-b")])
        self.herdr_agents([{"name": "a", "pane_id": "p1", "agent_session": {"value": "s-a"}}])
        names = sorted(a["name"] for a in work.live_sessions())
        self.assertEqual(names, ["a", "b"])
        self.assertTrue(work.alive({"agent": "a"}))
        self.assertFalse(work.alive({"agent": "zzz", "pane": "p1"}))

    def test_alive_without_any_runtime(self):
        import os
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        with self.assertRaises(work.LookError):  # unknown, not stopped
            work.alive({"agent": "a"})


class TestCli(WorkBase):
    def add(self, name, **fields):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, request="do it", **fields)
            work.save_work(data)

    def test_switch_command(self):
        self.add("a")
        self.assertEqual(self.cli("switch", "--default", "answer", "on"), 0, self.err)
        self.assertEqual(self.cli("switch", "a", "ship", "on"), 0, self.err)
        self.assertEqual(self.cli("switch", "a"), 0)
        self.assertEqual(self.out.strip(), "answer off, ship on")
        self.assertEqual(self.cli("switch", "--default"), 0)
        self.assertEqual(self.out.strip(), "answer on, ship off")
        self.assertEqual(self.cli("switch", "a", "ship", "maybe"), 1)
        self.assertIn("on or off", self.err)
        self.assertEqual(self.cli("switch", "a", "middle", "on"), 1)
        self.assertIn("answer or ship", self.err)
        self.assertEqual(self.cli("switch", "nobody", "answer", "on"), 1)
        self.assertIn("unknown session: nobody", self.err)
        self.assertEqual(self.cli("switch"), 1)
        data = work.load_work()
        self.assertEqual(data["defaults"], {"answer": True, "ship": False})
        self.assertTrue(work.switch_of(data, "a", "ship"))

    def test_sessions_json(self):
        self.add("a", session="s-a")
        self.fake_agents([row("a", "s-a")])
        self.assertEqual(self.cli("sessions", "--json"), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["sessions"][0]["name"], "a")
        self.assertTrue(out["sessions"][0]["alive"])
        self.assertFalse(out["orchestrator"]["alive"])
        self.assertEqual(self.cli("sessions"), 0)
        self.assertIn("a  answer off  ship off  running  do it", self.out)

    def test_oke_py_runs_cli(self):
        import oke
        self.assertEqual(oke.main(["switch", "--default", "ship", "on"]), 0)
        self.assertTrue(work.load_work()["defaults"]["ship"])


if __name__ == "__main__":
    unittest.main()
