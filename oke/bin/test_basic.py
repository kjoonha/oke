"""Basic mode: `oke be`, the session records, and the SessionStart hook."""
import io
import json
import os
import sys
import unittest

from test_oke import put_pm, SpawnBase  # noqa: F401
import oke


class TestBasic(SpawnBase):
    def setUp(self):
        SpawnBase.setUp(self)
        for k in ("OKE_TEAM", "OKE_LEARNER"):
            os.environ.pop(k, None)

    def add_pm(self, name, about):
        st = oke.load_state()
        st["pms"][name] = {"pm": {}, "places": []}
        oke.save_state(st)
        self.assertEqual(self.cli("pm", "soul", name, "--about", about), 0, self.err)

    def two_pms(self):
        self.add_pm("backend", "the API and its database")
        self.add_pm("design", "the web UI")

    def session(self, sid):
        with io.open(os.path.join(self.home, "sessions", sid + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def hook(self, sid="s1", source="startup", **extra):
        data = dict({"session_id": sid, "transcript_path": "/t/%s.jsonl" % sid, "cwd": "/w", "source": source},
                    **extra)
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            code = self.cli("hook", "session-start")
        finally:
            sys.stdin = old
        self.assertEqual(code, 0, self.err)
        if not self.out.strip():
            return None
        out = json.loads(self.out)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        return out["additionalContext"]

    # ---- oke be

    def test_be_binds_and_prints_the_snapshot(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["pm"], "backend")
        self.assertIn("the API and its database", out["snapshot"])
        rec = self.session("s1")
        self.assertEqual(rec["pm"], "backend")
        for key in ("transcript", "offset", "seen", "started"):
            self.assertIn(key, rec)

    def test_be_rebinds_and_unbinds(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        self.assertEqual(self.cli("be", "design", "--session", "s1"), 0)
        self.assertEqual(self.session("s1")["pm"], "design")
        self.assertEqual(self.cli("be", "--none", "--session", "s1"), 0, self.err)
        self.assertIsNone(self.session("s1")["pm"])

    def test_be_keeps_the_rest_of_the_record(self):
        self.two_pms()
        self.hook("s1")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        self.assertEqual(self.session("s1")["transcript"], "/t/s1.jsonl")

    def test_be_refuses_an_unknown_pm_with_the_roster(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "nobody", "--session", "s1"), 1)
        self.assertIn("backend", self.err)
        self.assertIn("design", self.err)
        self.assertFalse(os.path.exists(os.path.join(self.home, "sessions", "s1.json")))

    def test_be_subagent_prints_the_preamble_and_binds_nothing(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "design", "--subagent"), 0, self.err)
        out = json.loads(self.out)
        self.assertIn("the web UI", out["preamble"])
        self.assertIn("design", out["preamble"])
        self.assertFalse(os.path.isdir(os.path.join(self.home, "sessions")))

    def test_be_needs_a_session_or_subagent(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "backend"), 1)
        self.assertEqual(self.cli("be", "backend", "--session", "s1", "--subagent"), 1)
        self.assertEqual(self.cli("be", "--none"), 1)

    # ---- the SessionStart hook

    def test_unbound_session_gets_the_roster_and_the_instruction(self):
        self.two_pms()
        for source in ("startup", "resume", "clear", "compact"):
            text = self.hook("s-" + source, source)
            self.assertIn("- backend: the API and its database", text)
            self.assertIn("- design: the web UI", text)
            self.assertIn("be <pm> --session s-%s" % source, text)
            self.assertIn("be <pm> --subagent", text)
            self.assertIn(os.path.join(oke.plugin_root(), "bin").replace("\\", "/") + "/oke.py", text)
            self.assertIsNone(self.session("s-" + source)["pm"])
            self.assertEqual(self.session("s-" + source)["transcript"], "/t/s-%s.jsonl" % source)

    def test_bound_session_gets_the_snapshot_on_every_source(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        for source in ("startup", "resume", "clear", "compact"):
            text = self.hook("s1", source)
            self.assertIn("the API and its database", text)
            self.assertNotIn("the web UI", text)
            self.assertNotIn("--session", text)
        self.assertEqual(self.session("s1")["pm"], "backend")

    def test_zero_pms_gets_only_the_session_id(self):
        self.assertEqual(self.hook("s9"), "OKe session id: s9")

    def test_learner_and_team_agents_are_skipped(self):
        self.two_pms()
        os.environ["OKE_LEARNER"] = "1"
        self.assertIsNone(self.hook("s1"))
        del os.environ["OKE_LEARNER"]
        os.environ["OKE_TEAM"] = "1"
        self.assertIsNone(self.hook("s2"))
        del os.environ["OKE_TEAM"]
        self.assertFalse(os.path.exists(os.path.join(self.home, "sessions", "s1.json")))
        self.assertFalse(os.path.exists(os.path.join(self.home, "sessions", "s2.json")))

    def test_the_orchestrator_and_pm_sessions_are_team_agents(self):
        self.two_pms()
        st = oke.load_state()
        st["orchestrator"]["session"] = "orch"
        st["pms"]["backend"]["pm"] = {"agent": "backend", "session": "pmsess"}
        oke.save_state(st)
        self.assertIsNone(self.hook("orch"))
        self.assertIsNone(self.hook("pmsess"))
        self.assertIsNotNone(self.hook("other"))

    def test_the_lean_settings_of_a_spawned_agent_mark_it_as_team(self):
        os.makedirs(self.path("f"))
        path = oke.write_lean_settings(self.path("f"))
        with io.open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["env"]["OKE_TEAM"], "1")

    def test_a_hook_never_breaks_a_session(self):
        self.two_pms()
        for raw in ("", "not json", "[]", '{"session_id": 5}'):
            old = sys.stdin
            sys.stdin = io.StringIO(raw)
            try:
                self.assertEqual(self.cli("hook", "session-start"), 0)
            finally:
                sys.stdin = old
            self.assertEqual(self.out.strip(), "")
        with io.open(os.path.join(self.home, "state.json"), "w") as f:
            f.write("{broken")
        self.assertIsNone(self.hook("s1"))


if __name__ == "__main__":
    unittest.main()
