"""Basic mode: `oke be`, the session records, and the SessionStart hook."""
import io
import json
import os
import sys
import unittest

from test_oke import SpawnBase  # noqa: F401
import basic
import team as oke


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

    def test_pm_list_shows_memory_and_learned(self):
        self.add_pm("backend", "the API")
        with io.open(os.path.join(oke.pm_wiki_path("backend"), "memory.md"), "w", encoding="utf-8") as f:
            f.write(u"- one\n- two\n")
        with io.open(os.path.join(self.home, "learn", "learned.log"), "a", encoding="utf-8") if os.path.isdir(
                os.path.join(self.home, "learn")) else self.learned_log() as f:
            for t in "abcd":
                f.write(json.dumps({"pm": "backend", "text": t}) + "\n")
        self.assertEqual(self.cli("pm", "list"), 0, self.err)
        row = json.loads(self.out)[0]
        self.assertEqual((row["name"], row["about"], row["memory_lines"]), ("backend", "the API", 2))
        self.assertEqual(row["learned"], ["b", "c", "d"])
        self.assertIn("open_jobs", row)

    def learned_log(self):
        import learn
        os.makedirs(learn.learn_dir())
        return io.open(learn.learned_path(), "a", encoding="utf-8")

    def test_rename_moves_wiki_and_session_bindings(self):
        self.add_pm("backend", "the API")
        with io.open(os.path.join(oke.pm_wiki_path("backend"), "memory.md"), "w", encoding="utf-8") as f:
            f.write(u"- one\n")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        self.assertEqual(self.cli("be", "--none", "--session", "s2"), 0, self.err)
        self.assertEqual(self.cli("pm", "rename", "backend", "api"), 0, self.err)
        self.assertEqual(self.session("s1")["pm"], "api")
        self.assertIsNone(self.session("s2")["pm"])
        self.assertFalse(os.path.exists(oke.pm_wiki_path("backend")))
        with io.open(os.path.join(oke.pm_wiki_path("api"), "memory.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), u"- one\n")

    def test_rename_refused_only_for_open_jobs(self):
        self.add_pm("backend", "the API")
        st = oke.load_state()
        st["jobs"]["j1"] = {"pm": "backend", "phase": "working"}
        oke.save_state(st)
        self.assertEqual(self.cli("pm", "rename", "backend", "api"), 1)
        self.assertIn("j1", self.err)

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

    def test_a_rebind_without_a_transcript_logs_no_failure(self):
        # an old resumed session whose transcript Claude Code's cleanup took: nothing to extract, nothing wrong
        self.two_pms()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        basic.touch_session("s1", transcript=os.path.join(self.home, "gone.jsonl"))
        self.assertEqual(self.cli("be", "design", "--session", "s1"), 0, self.err)
        self.assertEqual(self.session("s1")["pm"], "design")
        self.assertFalse([e for e in oke.read_feedback() if "PM switch" in e.get("text", "")])

    def test_a_hook_reads_state_json_once(self):
        # every session runs these hooks (the prompt one before every prompt): state.json is read once a run
        self.two_pms()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        import core
        reads = []
        real = core.load_state
        core.load_state = lambda *a, **k: reads.append(1) or real(*a, **k)
        self.addCleanup(setattr, core, "load_state", real)
        self.assertIn("backend", self.hook())
        self.assertEqual(len(reads), 1)
        del reads[:]
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w"}))
        try:
            self.assertEqual(self.cli("hook", "prompt"), 0, self.err)
        finally:
            sys.stdin = old
        self.assertEqual(len(reads), 1)

    # ---- oke be

    def test_be_binds_and_prints_the_snapshot(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["pm"], "backend")
        self.assertIn("the API and its database", out["snapshot"])
        self.assertIn("do not edit the wiki files", out["note"])
        self.assertIn("be <pm> --subagent", out["note"])
        rec = self.session("s1")
        self.assertEqual(rec["pm"], "backend")
        for key in ("transcript", "offset", "started"):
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
        self.assertIn("do not edit the wiki files", out["preamble"])
        self.assertEqual(basic.PREAMBLE_RE.search(out["preamble"]).group(1), "design")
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
            self.assertIn("work as a PM, bind it with", text)
            self.assertIn(os.path.join(oke.plugin_root(), "bin").replace("\\", "/") + "/oke.py", text)
            self.assertIsNone(self.session("s-" + source)["pm"])
            self.assertEqual(self.session("s-" + source)["transcript"], "/t/s-%s.jsonl" % source)

    def test_bound_session_gets_the_snapshot_on_every_source(self):
        self.two_pms()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        for source in ("startup", "resume", "clear", "compact"):
            text = self.hook("s1", source)
            self.assertIn("the API and its database", text)
            self.assertIn("- design: the web UI", text)  # the roster, for naming another PM
            self.assertIn("session id s1", text)
            self.assertIn("be <pm> --subagent", text)
            self.assertIn(os.path.join(oke.plugin_root(), "bin").replace("\\", "/") + "/oke.py", text)
            self.assertNotIn("--session", text)
        self.assertEqual(self.session("s1")["pm"], "backend")

    def test_bound_session_sees_other_pms_page_indexes_to_read(self):
        self.two_pms()
        with io.open(os.path.join(oke.pm_wiki_path("design"), "index.md"), "w", encoding="utf-8") as f:
            f.write(u"".join(u"- p%d.md: when %d\n" % (n, n) for n in range(15)))
        with io.open(os.path.join(oke.pm_wiki_path("backend"), "index.md"), "w", encoding="utf-8") as f:
            f.write(u"- own.md: the bound PM's own page\n")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        text = self.hook("s1", "startup")
        self.assertIn("PM design: the web UI", text)
        self.assertIn("- p0.md: when 0", text)
        self.assertNotIn("- p14.md", text)  # capped
        self.assertIn("3 more: read", text)
        self.assertNotIn("PM backend: the API", text)  # its own wiki is in its snapshot
        self.assertIn("wiki read <page> --wiki <pm>", text)
        self.assertIn("which PM's page you read", text)

    def test_the_only_pm_has_no_other_wikis_to_read(self):
        self.add_pm("backend", "the API")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        self.assertNotIn("wiki read <page>", self.hook("s1", "startup"))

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
        st["jobs"]["fix-a"] = {"pm": "backend", "phase": "working", "session": {"agent": "fix-a", "session": "pmsess"}}
        oke.save_state(st)
        self.assertIsNone(self.hook("orch"))
        self.assertIsNone(self.hook("pmsess"))
        self.assertIsNotNone(self.hook("other"))

    def test_the_lean_settings_of_a_spawned_agent_mark_it_as_team(self):
        os.makedirs(self.path("f"))
        path = oke.write_lean_settings(self.path("f"))
        with io.open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["env"]["OKE_TEAM"], "1")

    def test_every_hook_records_the_sessions_permission_mode(self):
        self.two_pms()
        for event, mode in (("prompt", "bypassPermissions"), ("stop", "auto")):
            old = sys.stdin
            sys.stdin = io.StringIO(json.dumps({"session_id": "s9", "permission_mode": mode}))
            try:
                self.assertEqual(self.cli("hook", event), 0, self.err)
            finally:
                sys.stdin = old
            self.assertEqual(basic.read_session("s9")["permission_mode"], mode)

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
