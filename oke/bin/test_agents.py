"""Wait, tick, boundary, api-retry, spawn and locks. Shares the fake-herdr harness of test_oke."""
import io
import json
import os
import subprocess
import sys
import time
import unittest

from test_oke import put_pm, AG, AGENT, E, J, OK, SpawnBase, help_ok
import oke
import runtime_herdr


def PINFO(*names):
    return J({"process_info": {"foreground_processes": [{"name": n, "argv": [n]} for n in names]}})


def PANE_OK(pane="w1:p5"):
    return J({"pane": {"pane_id": pane}})


def started(argv):
    return [c for c in argv if c[:2] == ["agent", "start"]]


class AgentBase(SpawnBase):
    def setUp(self):
        SpawnBase.setUp(self)
        os.environ["HERDR_ENV"] = "1"
        self.key = oke.repo_key(self.repo)
        self.job("fix-a", "working")
        s = oke.load_state()
        put_pm(s, self.key, {"agent": "pm-toy", "pane": "w1:p3", "session": "s-pm", "seq": 1,
                             "terminal": "term-3"})
        s["orchestrator"] = {"pane": "w7:p1", "session": "s-o", "cwd": self.repo}
        oke.save_state(s)
        os.makedirs(oke.pm_dir(self.pm))
        self.write_pm_assignment()

    def write_pm_assignment(self):
        self.write_file(os.path.join(oke.pm_dir(self.pm), "assignment.md"),
                        "agent: pm-toy\nrole: pm\ncwd: %s\nseq: 1\n---\n" % self.repo)

    def write_file(self, path, text):
        folder = os.path.dirname(path)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        with io.open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def rec(self):
        return oke.load_state()["pms"][self.pm]["pm"]

    def set_rec(self, **fields):
        s = oke.load_state()
        s["pms"][self.pm]["pm"].update(fields)
        oke.save_state(s)

    def job_report(self, text):
        self.write_file(os.path.join(oke.pm_job_dir("fix-a"), "report.md"), text)

    def events(self):
        p = os.path.join(self.home, "events.log")
        if not os.path.exists(p):
            return ""
        with io.open(p, encoding="utf-8") as f:
            return f.read()

    def scenario(self, **over):
        s = {"agent list": [J({"agents": []})],
             "pane get": [J({"pane": {"pane_id": "w1:p3", "terminal_id": "term-3"}})],
             "pane process-info": [PINFO("bash")],
             "pane list": [J({"panes": []})],
             "workspace create": [J({"root_pane": {"pane_id": "w9:p1"}})],
             "pane split": [J({"pane": {"pane_id": "w1:p8"}})],
             "pane close": [J({"type": "ok"})],
             "agent start": [AGENT()],
             "agent prompt": [J({"type": "agent_prompted"})],
             "agent get": [AGENT("working", name="pm-toy", pane="w9:p1", session="s-pm2")]}
        s.update(over)
        self.fake(s)


class TestWait(AgentBase):
    def wait(self, polls):
        return oke.wait_loop("pm-toy", None, None, poll=0, max_polls=polls, jobs_key=self.pm)

    def test_one_blocked_read_is_not_a_dialog(self):
        # seen live: a PM at its start, its screen only the mascot, read once as stopped at a dialog
        self.fake({"agent get": [AGENT("blocked"), AGENT("working")], "agent read": [{"stdout": "▄▀\n", "exit": 0}]})
        self.assertIsNone(self.wait(4))
        self.fake({"agent get": [AGENT("blocked")], "agent read": [{"stdout": "Do you trust?\n", "exit": 0}]})
        self.assertTrue(self.wait(4).startswith("blocked"))

    def test_a_gone_pm_ends_the_wait(self):
        self.fake({"agent get": [E("agent_not_found")], "agent list": [J({"agents": []})]})
        self.assertEqual(self.wait(4), "gone")

    def test_a_lost_name_with_a_live_session_is_not_gone(self):
        self.fake({"agent get": [E("agent_not_found")],
                   "agent list": [J({"agents": [AG("other-name", status="working", pane="w1:p3", session="s-pm")]})]})
        self.assertIsNone(self.wait(5))

    def test_one_failed_look_is_not_a_death(self):
        self.fake({"agent get": [E("agent_not_found"), AGENT("working")], "agent list": [J({"agents": []})]})
        self.assertIsNone(self.wait(4))


class TestTick(AgentBase):
    def setUp(self):
        AgentBase.setUp(self)

    def tick(self, pane, agents, *flags):
        self.fake({"agent list": [J({"agents": agents})]})
        self.assertEqual(self.cli("tick", "--pane", pane, *flags), 0)
        return json.loads(self.out)

    def test_unknown_pane_does_nothing(self):
        out = self.tick("w9:p9", [])
        self.assertIsNone(out["role"])
        self.assertEqual(self.calls(), [])

    def test_a_pane_with_another_session_is_not_the_orchestrator(self):
        # pane ids come back after a herdr restart: pane alone is not identity
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session="someone-else")])
        self.assertIsNone(out["role"])
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session="someone-else")], "--session", "someone-else")
        self.assertIsNone(out["role"])

    def test_the_mods_session_names_the_orchestrator_when_herdr_knows_none(self):
        # herdr without its Claude hook lists no session: the mod's own session id still identifies it
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session=None)])
        self.assertIsNone(out["role"])
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session=None)], "--session", "s-o")
        self.assertEqual(out["role"], "orchestrator")

    def test_a_pane_whose_session_herdr_does_not_know_is_not_the_orchestrator(self):
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session=None)])
        self.assertIsNone(out["role"])

    def test_all_alive_writes_nothing(self):
        with io.open(oke.state_path(), encoding="utf-8") as f:
            before = f.read()
        self.tick("w1:p3", [AG("pm-toy", pane="w1:p3", session="s-pm"),
                            AG(None, pane="w7:p1", session="s-o")])
        with io.open(oke.state_path(), encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def test_records_a_pm_session_that_spawn_could_not_see(self):
        self.set_rec(session=None)
        self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o"),
                            AG("pm-toy", pane="w1:p3", session="s-new")])
        self.assertEqual(self.rec()["session"], "s-new")

    def test_a_pms_tick_names_its_live_subagents_and_its_jobs(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["subagents"] = {"a1": {"type": "oke:worker", "at": 1.0},
                                           "r1": {"type": "oke:reviewer", "at": 2.0, "target": "/h/r.md"},
                                           "a0": {"type": "oke:worker", "at": 0.5, "ended": 1.0}}
        oke.save_state(s)
        out = self.tick("w1:p3", [AG("pm-toy", pane="w1:p3", session="s-pm")])
        self.assertEqual(out["subagents"], {"a1": {"job": "fix-a", "type": "oke:worker", "target": None},
                                            "a0": {"job": "fix-a", "type": "oke:worker", "target": None,
                                                   "ended": True},
                                            "r1": {"job": "fix-a", "type": "oke:reviewer", "target": "/h/r.md"}})
        info = out["job_info"]["fix-a"]
        self.assertEqual(info["phase"], "working")
        self.assertEqual(os.path.normcase(info["cwd"]), os.path.normcase(self.repo.replace("\\", "/")))
        # the folder as it is spelled on disk: seen live, a lower-cased one was "no git repository" to a subagent
        self.assertEqual(info["cwd"].rstrip("/"), os.path.realpath(self.repo).replace("\\", "/").rstrip("/"))

    def test_new_events_from_offset(self):
        oke.log_event("started pm-toy pane w1:p3")
        # no offset yet: a mod that just started does not replay old events
        first = self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o"), AG("pm-toy", pane="w1:p3")])
        self.assertEqual(first["events"], [])
        oke.log_event("gave_up pm-toy")
        again = self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o"), AG("pm-toy", pane="w1:p3")],
                          "--events-from", str(first["events_offset"]))
        self.assertEqual(len(again["events"]), 1)
        self.assertIn("gave_up pm-toy", again["events"][0])

    def test_board_tree(self):
        self.write_file(os.path.join(oke.pm_dir(self.pm), "board.md"), "## Now\nplanning\n")
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o"),
                                  AG("pm-toy", pane="w1:p3", status="working")], "--board")
        repo = out["board"][0]
        self.assertEqual(repo["pm"]["agent"], "pm-toy")
        self.assertEqual(repo["pm"]["status"], "working")
        self.assertIn("planning", repo["pm"]["board"])
        job = repo["jobs"][0]
        self.assertEqual((job["job"], job["phase"]), ("fix-a", "working"))
        self.assertEqual(job["agents"], [])
        self.assertIn("pending", job)
        self.assertFalse(job["subagent"])
        self.job_report("type: waiting\nseq: 2\non: work subagent a7\n---\n")
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o")], "--board")
        self.assertTrue(out["board"][0]["jobs"][0]["subagent"])  # it works without a pane

    def test_a_plain_sessions_board_is_every_pms_jobs(self):
        # basic mode: no role, the board only when the mod asks for it
        out = self.tick("w9:p9", [AG("pm-toy", pane="w1:p3", status="working")])
        self.assertIsNone(out["board"])
        out = self.tick("w9:p9", [AG("pm-toy", pane="w1:p3", status="working")], "--board")
        self.assertIsNone(out["role"])
        self.assertEqual((out["board"][0]["pm"]["agent"], out["board"][0]["pm"]["status"]), ("pm-toy", "working"))
        self.assertEqual(out["board"][0]["jobs"][0]["job"], "fix-a")

    def test_the_job_card_shows_its_subagents(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["subagents"] = {
            "a0aaaaaa1": {"type": "oke:worker", "at": 1.0, "ended": 2.0},
            "a1bbbbbb2": {"type": "oke:worker", "at": 3.0},
            "r0cccccc3": {"type": "oke:reviewer", "at": 0.5, "ended": 0.7,
                          "target": os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md")},
            "r1dddddd4": {"type": "oke:reviewer", "at": 0.8, "ended": 0.9,
                          "target": os.path.join(self.home, "jobs", "fix-a", "fix-a-rv2", "assignment.md")}}
        oke.save_state(s)
        self.write_file(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv2", "report.md"),
                        "type: done\nseq: 1\n---\nverdict: pass\n")
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o")], "--board")
        nodes = dict((n["agent"], n) for n in out["board"][0]["jobs"][0]["agents"])
        # the running work subagent, and the last review that ended; an older one of a type is not shown
        self.assertEqual(sorted(nodes), ["fix-a-reviewer-r1dddd", "fix-a-worker-a1bbbb"])
        self.assertEqual((nodes["fix-a-worker-a1bbbb"]["role"], nodes["fix-a-worker-a1bbbb"]["status"]),
                         ("worker", "working"))
        self.assertEqual((nodes["fix-a-reviewer-r1dddd"]["status"], nodes["fix-a-reviewer-r1dddd"]["report"]),
                         ("off", "done"))
        self.assertTrue(out["board"][0]["jobs"][0]["subagent"])

    def test_duration_seconds(self):
        self.assertEqual([oke.duration_seconds(t) for t in ("2h", "40m", "1h30m", "90s", "soon", "")],
                         [7200, 2400, 5400, 90, None, None])

    def test_board_shows_the_pms_todos_and_cost_and_tick_names_its_folder(self):
        todos = [{"content": "write test", "status": "completed"}, {"content": "fix", "status": "in_progress"},
                 "junk", {"content": "docs"}]
        self.write_file(os.path.join(oke.pm_dir(self.pm), "todos.json"), json.dumps(todos))
        self.write_file(os.path.join(oke.pm_dir(self.pm), "usage.json"), json.dumps({"usd": 0.42}))
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o"), AG("pm-toy", pane="w1:p3")], "--board")
        pm = out["board"][0]["pm"]
        self.assertEqual(pm["todos"], [{"content": "write test", "status": "completed"},
                                       {"content": "fix", "status": "in_progress"},
                                       {"content": "docs", "status": "pending"}])
        self.assertEqual(pm["cost"], 0.42)
        me = self.tick("w1:p3", [AG("pm-toy", pane="w1:p3", session="s-pm")])
        self.assertEqual(os.path.normcase(me["folder"]), os.path.normcase(oke.pm_dir(self.pm)))


class TestBoundary(AgentBase):
    def boundary(self, pane):
        self.fake({"agent list": [J({"agents": [AG("pm-toy", pane="w1:p3", session="s-pm"),
                                                AG(None, pane="w7:p1", session="s-o")]})]})
        self.assertEqual(self.cli("boundary", "--pane", pane), 0)
        return json.loads(self.out)

    def test_a_pm_answers_per_job_and_the_orchestrator_has_none(self):
        folder = oke.pm_job_dir("fix-a")
        self.write_file(os.path.join(folder, "assignment.md"), "seq: 1\n---\nplan it\n")
        # a subagent still runs for it: not the end of that task yet
        self.write_file(os.path.join(folder, "report.md"),
                        "seq: 1\ntype: waiting\non: planner subagent a1\n---\n.\n")
        self.assertEqual(self.boundary("w1:p3")["answered"], [])
        self.write_file(os.path.join(folder, "report.md"), "seq: 1\ntype: done\n---\nplan\n")
        self.assertEqual(self.boundary("w1:p3")["answered"], ["fix-a:1"])
        self.assertEqual(self.boundary("w7:p1")["answered"], [])

    def test_the_boundary_names_the_next_work_and_the_threshold(self):
        folder = oke.pm_job_dir("fix-a")
        self.write_file(os.path.join(folder, "assignment.md"), "seq: 1\n---\nwork\n")
        self.write_file(os.path.join(folder, "report.md"), "seq: 1\ntype: done\n---\nnew\n")
        out = self.boundary("w1:p3")
        self.assertEqual(out["min_percent"], 30)
        self.assertIn("job fix-a is open (", out["next"])
        self.write_file(os.path.join(self.home, "config.json"), '{"compact_min_percent": 50}')
        self.assertEqual(self.boundary("w1:p3")["min_percent"], 50)

    def test_a_pms_next_work_is_its_other_open_jobs(self):
        # in a checkout of its own: two jobs in one checkout take turns
        self.assertEqual(self.cli("job", "new", "fix-b", "--repo", self.git_repo("other")), 0, self.err)
        self.advance("fix-b", "working")
        state = oke.load_state()
        state["jobs"]["fix-b"]["pm"] = state["jobs"]["fix-a"]["pm"]
        oke.save_state(state)
        for job, seq_line in (("fix-a", "type: done"), ("fix-b", None)):
            folder = oke.pm_job_dir(job)
            self.write_file(os.path.join(folder, "assignment.md"), "seq: 1\n---\n## goal\n%s goal\n" % job)
            if seq_line:
                self.write_file(os.path.join(folder, "report.md"), "seq: 1\n%s\n---\n.\n" % seq_line)
        out = self.boundary("w1:p3")
        self.assertEqual(out["answered"], ["fix-a:1"])
        self.assertIn("job fix-b is open (", out["next"])
        self.assertIn("fix-b goal", out["next"])
        self.assertIn("job fix-a is open (", out["next"])  # answered, but it comes back


class TestApiRetry(AgentBase):
    def retry(self, pane, *args):
        self.fake({"agent list": [J({"agents": [AG("pm-toy", pane="w1:p3", session="s-pm"),
                                                AG(None, pane="w7:p1", session="s-o")]})]})
        self.assertEqual(self.cli("api-retry", "--pane", pane, *args), 0)
        return json.loads(self.out)

    def retry_file(self):
        return os.path.join(oke.pm_dir(self.pm), "api-retry.json")

    def pm_job(self, seq, report=None):
        folder = oke.pm_job_dir("fix-a")
        self.write_file(os.path.join(folder, "assignment.md"), "seq: %d\n---\nwork\n" % seq)
        if report:
            self.write_file(os.path.join(folder, "report.md"), report)
        return folder

    def test_backoff_doubles_from_30s_to_a_5_minute_cap(self):
        delays = [self.retry("w1:p3", "--attempt", str(n), "--error", "overloaded")["delay"]
                  for n in (1, 2, 3, 4, 5, 6)]
        self.assertEqual(delays, [30, 60, 120, 240, 300, 300])
        self.assertTrue(os.path.exists(self.retry_file()))

    def test_missing_error_kind_is_retried(self):
        self.assertEqual(self.retry("w1:p3", "--attempt", "1", "--error", "")["action"], "retry")
        self.assertEqual(self.retry("w1:p3", "--attempt", "2", "--error", "unknown")["action"], "retry")
        self.assertEqual(self.retry("w1:p3", "--attempt", "3", "--error", "")["action"], "give_up")

    def test_permanent_error_gives_up_with_a_failed_report(self):
        folder = self.pm_job(2, "type: waiting\nseq: 2\n---\n")
        out = self.retry("w1:p3", "--attempt", "1", "--error", "authentication_failed")
        self.assertEqual(out["action"], "give_up")
        header = oke.read_header(os.path.join(folder, "report.md"))
        self.assertEqual((header["type"], header["seq"]), ("failed", 2))
        self.assertFalse(os.path.exists(self.retry_file()))

    def test_give_up_keeps_a_final_report_of_the_current_seq(self):
        folder = self.pm_job(2, "type: done\nseq: 2\n---\nfinished\n")
        self.assertEqual(self.retry("w1:p3", "--attempt", "1", "--error", "authentication_failed")["action"], "give_up")
        self.assertEqual(oke.read_header(os.path.join(folder, "report.md"))["type"], "done")

    def test_limit_comes_from_config(self):
        self.write_file(os.path.join(self.home, "config.json"), '{"api_retry_limit": 2}')
        self.assertEqual(self.retry("w1:p3", "--attempt", "2", "--error", "rate_limit")["action"], "retry")
        self.assertEqual(self.retry("w1:p3", "--attempt", "3", "--error", "rate_limit")["action"], "give_up")

    def test_default_limit_is_20(self):
        self.assertEqual(self.retry("w1:p3", "--attempt", "20", "--error", "rate_limit")["action"], "retry")
        self.assertEqual(self.retry("w1:p3", "--attempt", "21", "--error", "rate_limit")["action"], "give_up")

    def test_clear_removes_the_file(self):
        self.retry("w1:p3", "--attempt", "1", "--error", "overloaded")
        self.assertEqual(self.retry("w1:p3", "--clear")["action"], "cleared")
        self.assertFalse(os.path.exists(self.retry_file()))

    def test_orchestrator_retries_without_a_file(self):
        out = self.retry("w7:p1", "--attempt", "1", "--error", "overloaded")
        self.assertEqual((out["action"], out["role"]), ("retry", "orchestrator"))
        out = self.retry("w7:p1", "--attempt", "1", "--error", "billing_error")
        self.assertEqual(out["action"], "give_up")

    def test_not_an_oke_session(self):
        self.assertEqual(self.retry("w9:p9", "--attempt", "1", "--error", "overloaded")["action"], "none")


class TestClaimRecordsSession(AgentBase):
    def test_claim_records_the_session(self):
        s = oke.load_state()
        s["orchestrator"] = {"pane": "w7:p1"}
        oke.save_state(s)
        os.environ["HERDR_PANE_ID"] = "w7:p1"
        sc = help_ok()
        sc["agent list"] = [J({"agents": [AG(None, pane="w7:p1", session="s-o9")]})]
        sc["pane process-info"] = [J({"process_info": {"foreground_processes": [
            {"name": "claude.exe", "cwd": "C:\\r\\", "argv": ["claude.exe", "--plugin-dir", "P",
                                                              "--continue", "--model", "opus"]}]}})]
        self.fake(sc)
        self.assertEqual(self.cli("status", "--claim"), 0)
        orch = oke.load_state()["orchestrator"]
        self.assertNotIn("argv", orch)
        self.assertEqual(orch["session"], "s-o9")

    def test_a_new_orchestrator_session_keeps_the_last_ones_cost(self):
        # seen live: after a restart `oke cost` had lost the first orchestrator's dollars
        s = oke.load_state()
        s["orchestrator"] = {"pane": "w7:p1", "session": "s-old"}
        oke.save_state(s)
        oke.write_json_atomic(os.path.join(oke.oke_home(), "usage.json"), {"usd": 1.5})
        os.environ["HERDR_PANE_ID"] = "w7:p1"
        sc = help_ok()
        sc["agent list"] = [J({"agents": [AG(None, pane="w7:p1", session="s-new")]})]
        sc["pane process-info"] = [J({"process_info": {"foreground_processes": []}})]
        self.fake(sc)
        self.assertEqual(self.cli("status", "--claim"), 0)
        self.assertEqual(oke.folder_cost(oke.oke_home()), 1.5)
        self.assertFalse(os.path.exists(os.path.join(oke.oke_home(), "usage.json")))  # the new one starts at 0
        oke.write_json_atomic(os.path.join(oke.oke_home(), "usage.json"), {"usd": 0.25})
        self.fake(sc)
        self.assertEqual(self.cli("status", "--claim"), 0)  # the same session again: nothing banked twice
        self.assertEqual(oke.folder_cost(oke.oke_home()), 1.75)


class TestSpawnTerminal(AgentBase):
    def spawn_scenario(self):
        self.fake({"agent list": [J({"agents": []})], "pane split": [J({"pane": {"pane_id": "w1:p9"}})],
                   "agent start": [AGENT()], "agent prompt": [J({"type": "agent_prompted"})],
                   "agent get": [AGENT("working", name="pm-toy", pane="w1:p9", session="s-pm9")],
                   "pane get": [J({"pane": {"pane_id": "w1:p9", "terminal_id": "term-9"}})]})

    def test_spawn_records_the_terminal_of_its_pane(self):
        a = self.assignment("pm-toy", "pm")
        self.spawn_scenario()
        self.assertEqual(self.cli("spawn", a, "--split-from", "w7:p1"), 0, self.err)
        self.assertEqual(self.rec()["terminal"], "term-9")

    def test_a_new_pm_session_ends_the_subagents_of_the_old_one(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["subagents"] = {"a1": {"type": "oke:worker", "at": 1.0}}
        oke.save_state(s)
        a = self.assignment("pm-toy", "pm")
        self.spawn_scenario()
        self.assertEqual(self.cli("spawn", a, "--split-from", "w7:p1"), 0, self.err)
        rec = oke.load_state()["jobs"]["fix-a"]["subagents"]["a1"]
        self.assertTrue(rec["ended"])
        self.assertTrue(rec["gone"])

    def test_spawn_starts_only_pms(self):
        a = self.assignment("fix-a-w1", "worker", "fix-a")
        self.fake({})
        self.assertEqual(self.cli("spawn", a, "--split-from", "w1:p3"), 1)
        self.assertIn("OKe starts only PMs in panes", self.err)
        self.assertEqual(self.calls(), [])


class TestLock(AgentBase):
    def test_a_file_system_without_locks_is_an_error_not_a_held_lock(self):
        import errno
        name = "msvcrt" if os.name == "nt" else "fcntl"
        mod = __import__(name)
        real = mod.locking if os.name == "nt" else mod.flock

        def no_locks(*a):
            raise OSError(errno.ENOLCK, "No locks available")
        setattr(mod, "locking" if os.name == "nt" else "flock", no_locks)
        try:
            with self.assertRaises(oke.StateError) as e:
                oke.try_lock("x")
        finally:
            setattr(mod, "locking" if os.name == "nt" else "flock", real)
        self.assertIn("file system with locks", str(e.exception))

    def test_second_try_fails_until_unlock(self):
        self.assertTrue(oke.try_lock("x"))
        self.assertFalse(oke.try_lock("x"))
        oke.unlock("x")
        self.assertTrue(oke.try_lock("x"))

    def hold_in_child(self, name):
        code = ("import sys, time; sys.path.insert(0, %r); import oke; "
                "print(oke.try_lock(%r), flush=True); time.sleep(60)") % (os.path.dirname(oke.__file__), name)
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, universal_newlines=True)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), "True")
        return p

    def test_another_process_holds_the_lock_until_it_dies(self):
        p = self.hold_in_child("x")
        self.assertFalse(oke.try_lock("x"))
        oke.unlock("x")  # not ours: it stays with the child
        self.assertFalse(oke.try_lock("x"))
        with self.assertRaises(oke.StateError):
            with oke.locked("x", timeout=0.2):
                pass
        p.kill()
        p.wait()
        self.assertTrue(oke.try_lock("x"))  # the OS freed it with the process
        oke.unlock("x")

    def test_a_lock_held_for_long_is_never_taken_over(self):
        self.hold_in_child("x")
        old = time.time() - 3600
        os.utime(oke.lock_path("x"), (old, old))
        self.assertFalse(oke.try_lock("x"))


if __name__ == "__main__":
    unittest.main()


class TestByName(AgentBase):
    """`close`, `keys`, `read` and `attach` take an OKe agent's name, also after a herdr restart lost it."""

    def test_close_by_a_pms_name_closes_the_pane_its_session_runs_in(self):
        # seen live: `oke close <pm>` -> pane_not_found; only the pane id worked
        self.fake({"agent list": [J({"agents": [AG(None, pane="w2C:p14", session="s-pm")]})],
                   "pane close": [J({})]})
        self.assertEqual(self.cli("close", "pm-toy"), 0, self.err)
        self.assertIn(["pane", "close", "w2C:p14"], self.calls())
        self.assertEqual(json.loads(self.out), {"closed": "pm-toy", "place": "w2C:p14"})

    def test_keys_and_read_by_name_reach_a_session_herdr_knows_by_another_name(self):
        self.fake({"agent list": [J({"agents": [AG("claude-7", pane="w2C:p14", session="s-pm")]})],
                   "agent send-keys": [J({})], "agent read": [{"stdout": "screen\n", "exit": 0}]})
        self.assertEqual(self.cli("keys", "pm-toy", "esc"), 0, self.err)
        self.assertIn(["agent", "send-keys", "claude-7", "esc"], self.calls())
        self.assertEqual(self.cli("read", "pm-toy"), 0, self.err)
        self.assertEqual(self.out, "screen\n")

    def test_close_by_name_of_an_agent_that_does_not_run_closes_nothing(self):
        # found in review: its recorded pane may hold another agent after a herdr restart
        self.fake({"agent list": [J({"agents": [AG("someone", pane="w1:p3", session="s-x")]})],
                   "pane close": [J({})]})
        self.assertEqual(self.cli("close", "pm-toy"), 0, self.err)
        self.assertEqual(json.loads(self.out), {"closed": "pm-toy", "running": False})
        self.assertFalse([c for c in self.calls() if c[:2] == ["pane", "close"]])

    def test_the_word_orchestrator_names_no_agent(self):
        self.fake({"pane close": [E("pane_not_found", "pane orchestrator not found")]})
        self.assertEqual(self.cli("close", "orchestrator"), 1)
        self.assertNotIn(["pane", "close", "w7:p1"], self.calls())

    def test_attach_to_a_pm_that_does_not_run_says_how_to_start_it(self):
        self.fake({"agent list": [J({"agents": []})], "agent focus": [E("agent_not_found", "pm-toy")]})
        self.assertEqual(self.cli("attach", "pm-toy"), 1)
        self.assertIn("pm revive", json.loads(self.out)["hint"])


class TestDeadPmGetsAFreshSession(AgentBase):
    def test_revive_fresh_closes_a_running_pm_and_starts_a_new_session(self):
        # seen live after an update: a resumed PM kept the old way of working; no way to start it fresh
        self.scenario(**{"agent list": [J({"agents": [AG("pm-toy", pane="w1:p3", session="s-pm")]}),
                                        J({"agents": []})]})
        self.assertEqual(self.cli("pm", "revive", self.pm, "--fresh"), 0, self.err)
        self.assertIn(["pane", "close", "w1:p3"], self.calls())
        start = started(self.calls())
        self.assertEqual(len(start), 1)
        self.assertNotIn("--resume", start[0])

    def test_a_wait_does_not_call_a_pm_revived_fresh_gone(self):
        # found in review: the orchestrator's wait saw the closed PM gone and revived it a second time
        s = oke.load_state()
        s["pms"][self.pm]["fresh_at"] = time.time()
        oke.save_state(s)
        self.fake({"agent get": [E("agent_not_found")], "agent list": [J({"agents": []})]})
        self.assertIsNone(oke.wait_loop("pm-toy", None, None, poll=0, max_polls=4, jobs_key=self.pm))
        s["pms"][self.pm]["fresh_at"] = time.time() - 120
        oke.save_state(s)
        self.assertEqual(oke.wait_loop("pm-toy", None, None, poll=0, max_polls=4, jobs_key=self.pm), "gone")

    def test_revive_fresh_stops_when_the_pm_will_not_close(self):
        self.scenario(**{"agent list": [J({"agents": [AG("pm-toy", pane="w1:p3", session="s-pm")]})]})
        oke.STOP_POLLS, old = 1, oke.STOP_POLLS
        self.addCleanup(setattr, oke, "STOP_POLLS", old)
        self.assertEqual(self.cli("pm", "revive", self.pm, "--fresh"), 1)
        self.assertIn("still runs", self.err)
        self.assertFalse(started(self.calls()))

    def test_work_for_a_dead_pm_resumes_its_conversation(self):
        self.scenario()
        self.assertEqual(oke.pm_running("pm-toy"), "resumed")  # an open job: its conversation goes on
        start = started(self.calls())
        self.assertEqual(len(start), 1)
        self.assertIn("w9:p1", start[0])
        self.assertIn("--resume", start[0])
        self.assertIn("pm-toy", start[0][start[0].index("--name"):][:30])  # its session's name: SendMessage reaches it
        prompt = self.argv_of("agent", "prompt")[0][3]
        self.assertIn("You are OKe PM pm-toy", prompt)
        self.assertEqual(self.rec()["pane"], "w9:p1")

    def test_a_revived_pm_closes_its_dead_tab(self):
        self.set_rec(pane="w1:p3", terminal="term-3")
        self.scenario()
        self.assertEqual(oke.pm_running("pm-toy"), "resumed")
        self.assertIn(["pane", "close", "w1:p3"], self.calls())
        # herdr gave that pane id to another terminal (the user's, after a restart): left alone
        self.set_rec(pane="w1:p3", terminal="term-old")
        self.scenario()
        oke.pm_running("pm-toy")
        self.assertNotIn(["pane", "close", "w1:p3"], self.calls())
        # an agent still runs there: left alone
        self.set_rec(pane="w1:p3", terminal="term-3", agent="gone-pm")
        self.scenario(**{"agent list": [J({"agents": []}), J({"agents": []}),
                                        J({"agents": [AG("someone", pane="w1:p3", session="s-x")]})]})
        oke.pm_running("pm-toy")
        self.assertNotIn(["pane", "close", "w1:p3"], self.calls())

    def test_a_pm_that_fails_to_start_leaves_no_tab(self):
        # seen live: each failed start left a tab with a stuck claude (four calcpm tabs)
        self.scenario(**{"agent start": [E("unexpected")]})
        self.assertRaises(oke.StateError, oke.pm_running, "pm-toy")
        self.assertIn(["pane", "close", "w9:p1"], self.calls())

    def test_a_failed_start_keeps_its_tab_when_it_may_hold_an_agent(self):
        # at a dialog: the user answers it there
        self.scenario(**{"agent start": [E("unexpected", "claude stopped at a dialog")]})
        self.assertRaises(oke.StateError, oke.pm_running, "pm-toy")
        self.assertNotIn(["pane", "close", "w9:p1"], self.calls())
        # an agent runs in the new tab after all: the start only looked failed
        self.scenario(**{"agent start": [E("unexpected")],
                         # the 5th list is the one after the failed starts (resumed, then fresh)
                         "agent list": [J({"agents": []})] * 4 + [
                             J({"agents": [AG("someone", pane="w9:p1", session="s-y")]}), J({"agents": []})]})
        self.assertRaises(oke.StateError, oke.pm_running, "pm-toy")
        self.assertNotIn(["pane", "close", "w9:p1"], self.calls())
        # herdr cannot list its agents: unknown, so the tab stays
        self.scenario(**{"agent start": [E("unexpected")],
                         "agent list": [J({"agents": []})] * 4 + [E("herdr_unavailable"), J({"agents": []})]})
        self.assertRaises(oke.StateError, oke.pm_running, "pm-toy")
        self.assertNotIn(["pane", "close", "w9:p1"], self.calls())

    def test_a_live_pm_is_left_alone(self):
        self.fake({"agent list": [J({"agents": [AG("pm-toy", pane="w1:p3", session="s-pm")]})]})
        self.assertEqual(oke.pm_running("pm-toy"), "alive")
        self.assertEqual(started(self.calls()), [])
