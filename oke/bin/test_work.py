import json
import unittest

import core
import work
from worktestutil import WorkBase, row


class TestWork(WorkBase):
    def test_defaults_when_no_file(self):
        self.assertEqual(work.load_work()["defaults"], {"level": 1, "handoff": False})
        self.assertEqual(work.load_work()["sessions"], {})
        self.assertIsNone(work.load_work()["orchestrator"])

    def add(self, name):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, request="r")
            work.save_work(data)

    def test_level_default_and_override(self):
        work.set_level(None, 2)
        self.add("a")
        self.assertEqual(work.level_of(work.load_work(), "a"), 2)
        work.set_level("a", 3)
        data = work.load_work()
        self.assertEqual(work.level_of(data, "a"), 3)
        self.assertEqual(data["defaults"]["level"], 2)

    def test_level_rejects_out_of_range(self):
        self.add("a")
        for bad in (0, 4, True):
            with self.assertRaises(work.WorkError):
                work.set_level("a", bad)
        with self.assertRaises(work.WorkError):
            work.set_level("nobody", 2)

    def test_handoff_default_and_override(self):
        work.set_handoff(None, True)
        self.add("a")
        self.assertTrue(work.handoff_of(work.load_work(), "a"))
        work.set_handoff("a", False)
        data = work.load_work()
        self.assertFalse(work.handoff_of(data, "a"))
        self.assertTrue(data["defaults"]["handoff"])

    def test_get_session_unknown(self):
        with self.assertRaisesRegex(work.WorkError, "unknown session: x"):
            work.get_session(work.load_work(), "x")

    def test_name_pattern(self):
        self.assertTrue(work.NAME.match("fix-a1"))
        for bad in ("", "-a", "A", "a_b", "a" * 41):
            self.assertFalse(work.NAME.match(bad), bad)

    def test_same_agent_ignores_reused_pane(self):
        rec = {"agent": "a", "session": "s1", "pane": "p1"}
        self.assertFalse(work.same_agent(rec, {"name": "b", "pane_id": "p1"}))
        self.assertTrue(work.same_agent(rec, {"name": "a"}))
        self.assertTrue(work.same_agent(rec, {"name": "x", "agent_session": {"value": "s1"}}))

    def test_caller_by_env_then_session_then_orchestrator(self):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["a"] = work.new_record(data, session="s-a")
            data["orchestrator"] = {"name": "orch", "session": "s-o"}
            work.save_work(data)
        self.assertEqual(work.caller({"OKE_WORK": "b"}, {"session_id": "s-o"}), ("work", "b"))
        self.assertEqual(work.caller({}, {"session_id": "s-a"}), ("work", "a"))
        self.assertEqual(work.caller({}, {"session_id": "s-o"}), ("orchestrator", None))
        self.assertEqual(work.caller({}, {"session_id": "other"}), (None, None))
        self.assertEqual(work.caller({}, {}), (None, None))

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

    def test_level_and_handoff_commands(self):
        self.add("a")
        self.assertEqual(self.cli("level", "--default", "2"), 0, self.err)
        self.assertEqual(self.cli("level", "a", "3"), 0, self.err)
        self.assertEqual(self.cli("level", "a"), 0)
        self.assertEqual(self.out.strip(), "3")
        self.assertEqual(self.cli("level", "a", "4"), 1)
        self.assertIn("level must be 1, 2 or 3", self.err)
        self.assertEqual(self.cli("level", "nobody", "2"), 1)
        self.assertIn("unknown session: nobody", self.err)
        self.assertEqual(self.cli("handoff", "a", "on"), 0, self.err)
        self.assertEqual(self.cli("handoff", "--default", "on"), 0, self.err)
        self.assertEqual(self.cli("handoff", "a", "maybe"), 1)
        data = work.load_work()
        self.assertEqual(data["defaults"], {"level": 2, "handoff": True})
        self.assertTrue(work.handoff_of(data, "a"))

    def test_sessions_json(self):
        self.add("a", session="s-a")
        self.fake_agents([row("a", "s-a")])
        self.assertEqual(self.cli("sessions", "--json"), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["sessions"][0]["name"], "a")
        self.assertTrue(out["sessions"][0]["alive"])
        self.assertFalse(out["orchestrator"]["alive"])
        self.assertEqual(self.cli("sessions"), 0)
        self.assertIn("a  level 1  handoff off  running  do it", self.out)

    def test_oke_py_runs_cli(self):
        import oke
        self.assertEqual(oke.main(["level", "--default", "3"]), 0)
        self.assertEqual(work.load_work()["defaults"]["level"], 3)


if __name__ == "__main__":
    unittest.main()
