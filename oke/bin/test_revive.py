"""Slice 2: revive, tick, api-retry, locks. Shares the fake-herdr harness of test_oke."""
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


class ReviveBase(SpawnBase):
    def setUp(self):
        SpawnBase.setUp(self)
        os.environ["HERDR_ENV"] = "1"
        self.key = oke.repo_key(self.repo)
        self.job("fix-a", "working")
        s = oke.load_state()
        put_pm(s, self.key, {"agent": "pm-toy", "pane": "w1:p3", "session": "s-pm", "seq": 1,
                             "terminal": "term-3"})
        s["orchestrator"] = {"pane": "w7:p1", "session": "s-o", "cwd": self.repo,
                             "argv": ["--plugin-dir", "X", "--resume", "old", "--model", "opus"]}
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

    def revive_scenario(self, **over):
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


class TestRevive(ReviveBase):
    def test_closes_the_old_pane_and_starts_in_a_place_of_its_own_with_resume(self):
        # live: a force-killed claude leaves terminal modes set and the next start command
        # typed into that shell arrives garbled, so the old pane is never reused
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertEqual(self.argv_of("pane", "close"), [["pane", "close", "w1:p3"]])
        start = started(self.calls())
        self.assertEqual(len(start), 1)
        self.assertIn("w9:p1", start[0])
        self.assertEqual(start[0][start[0].index("--resume") + 1], "s-pm")
        prompt = self.argv_of("agent", "prompt")[0]
        self.assertIn("restarted", prompt[3])
        rec = self.rec()
        self.assertEqual((rec["revives"], rec["session"], rec["pane"]), (1, "s-pm2", "w9:p1"))
        self.assertIn("revived pm-toy", self.events())

    def test_a_pm_revive_ends_its_subagents_and_names_their_jobs(self):
        # a PM's work and review subagents live in its session: a restart ends them
        s = oke.load_state()
        s["jobs"]["fix-a"]["subagents"] = {"a1": {"type": "oke:worker", "at": 1.0},
                                           "r1": {"type": "oke:reviewer", "at": 2.0, "ended": 3.0}}
        oke.save_state(s)
        self.assertEqual(sorted(oke.job_subagents(oke.load_state(), self.pm)), ["a1", "r1"])
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")
        subs = oke.load_state()["jobs"]["fix-a"]["subagents"]
        self.assertTrue(subs["a1"]["ended"])
        self.assertTrue(subs["a1"]["gone"])
        self.assertEqual(subs["r1"]["ended"], 3.0)  # ended before: left as it was
        self.assertNotIn("gone", subs["r1"])
        self.assertEqual(oke.job_subagents(oke.load_state(), self.pm), {"r1": {
            "job": "fix-a", "type": "oke:reviewer", "target": None, "ended": True}})  # a1 went with the session
        prompt = self.argv_of("agent", "prompt")[0][3]
        self.assertIn("Your work and review subagents ended with your old session (jobs fix-a)", prompt)

    def test_a_pm_revive_without_subagents_names_none(self):
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertNotIn("subagents ended", self.argv_of("agent", "prompt")[0][3])

    def test_a_reused_pane_id_is_not_closed(self):
        # after a herdr restart the recorded pane id can be a user's new shell
        self.set_rec(terminal="term-old")
        self.revive_scenario(**{"pane get": [J({"pane": {"pane_id": "w1:p3", "terminal_id": "term-user"}})]})
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertEqual(self.argv_of("pane", "close"), [])

    def test_a_pane_with_no_recorded_terminal_is_not_closed(self):
        s = oke.load_state()
        s["pms"][self.pm]["pm"].pop("terminal", None)
        oke.save_state(s)
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertEqual(self.argv_of("pane", "close"), [])

    def test_a_pm_whose_jobs_are_held_revives_after_unhold(self):
        self.git(self.repo, "branch", "oke/fix-a")
        self.revive_scenario()
        self.assertEqual(self.cli("job", "hold", "fix-a"), 0, self.err)
        self.assertEqual(oke.revive("pm-toy"), "not_needed")
        self.assertEqual(self.cli("job", "unhold", "fix-a"), 0, self.err)
        self.assertEqual(oke.revive("pm-toy"), "revived")

    def test_revive_records_the_new_terminal(self):
        self.revive_scenario(**{"pane get": [J({"pane": {"pane_id": "w9:p1", "terminal_id": "term-9"}})]})
        oke.revive("pm-toy")
        self.assertEqual(self.rec()["terminal"], "term-9")

    def test_revives_are_counted_before_the_start(self):
        # a watcher killed mid-start must not leave the count where it was
        seen = []
        original = oke.relaunch

        def spy(*a):
            seen.append(self.rec()["revives"])
            return original(*a)
        oke.relaunch = spy
        try:
            self.revive_scenario()
            oke.revive("pm-toy")
        finally:
            oke.relaunch = original
        self.assertEqual(seen, [1])

    def test_a_record_gone_under_the_lock_is_unknown(self):
        self.revive_scenario()
        original = oke.find_target
        calls = []

        def vanishing(state, name):
            calls.append(name)
            return original(state, name) if len(calls) == 1 else None
        oke.find_target = vanishing
        try:
            self.assertEqual(oke.revive("pm-toy"), "unknown")
        finally:
            oke.find_target = original

    def test_a_pane_that_refuses_to_close_is_left(self):
        self.revive_scenario(**{"pane close": [E("confirmation_required")]})
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertIn("w9:p1", started(self.calls())[0])

    def test_the_orchestrator_pane_is_never_closed(self):
        self.revive_scenario(**{
                                "agent get": [AGENT("working", name="oke-orch", pane="w1:p8", session="s-o2")]})
        self.assertEqual(oke.revive("orchestrator"), "revived")
        self.assertEqual(self.argv_of("pane", "close"), [])

    def test_busy_when_another_watcher_holds_the_lock(self):
        self.assertTrue(oke.try_lock("revive-pm-toy"))
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "busy")
        self.assertEqual(self.calls(), [])

    def test_lock_released_after_revive(self):
        self.revive_scenario()
        oke.revive("pm-toy")
        self.assertTrue(oke.try_lock("revive-pm-toy"))

    def test_listed_agent_is_alive(self):
        self.revive_scenario(**{"agent list": [J({"agents": [AG("pm-toy", pane="w1:p3")]})]})
        self.assertEqual(oke.revive("pm-toy"), "alive")
        self.assertEqual(started(self.calls()), [])

    def test_another_claude_in_the_recorded_pane_is_not_this_agent(self):
        # a pane id alone is no identity: oke wait would otherwise loop on "alive" forever
        self.revive_scenario(**{"agent list": [J({"agents": [AG(None, pane="w1:p3", session=None)]})]})
        self.assertEqual(oke.revive("pm-toy"), "revived")

    def test_an_asked_revive_has_no_limit(self):
        self.set_rec(revives=3, report_mtime=None)
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")

    def test_an_automatic_resume_is_never_repeated_without_a_report(self):
        # autonomy full: a revive that failed or died at once goes to the user
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy", auto=True), "revived")
        self.assertTrue(self.rec()["auto_revived"])
        self.assertEqual(oke.revive("pm-toy", auto=True), "ask")
        self.assertEqual(oke.revive("pm-toy"), "revived")  # the user said resume
        self.assertFalse(self.rec()["auto_revived"])
        self.assertEqual(oke.revive("pm-toy", auto=True), "revived")

    def test_a_revived_agent_gets_the_mail_queued_while_it_was_down(self):
        # seen in an e2e: the mail stayed in the inbox and the PM worked from the older assignment
        oke.queue_mail("pm-toy", "orchestrator", "use the new plan")
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertIn("OKe inbox: orchestrator: use the new plan", json.dumps(self.calls()))
        self.assertEqual(oke.inbox_messages("pm-toy"), [])

    def test_mail_a_deliver_holds_is_left_to_it(self):
        oke.queue_mail("pm-toy", "orchestrator", "use the new plan")
        self.assertTrue(oke.try_lock("deliver-pm-toy"))
        try:
            self.revive_scenario()
            self.assertEqual(oke.revive("pm-toy"), "revived")
        finally:
            oke.unlock("deliver-pm-toy")
        self.assertNotIn("use the new plan", json.dumps(self.calls()))
        self.assertEqual(len(oke.inbox_messages("pm-toy")), 1)

    def test_only_mail_that_fits_goes_with_the_start(self):
        # a Windows command line holds about 32k characters
        for i in range(3):
            oke.queue_mail("pm-toy", "orchestrator", ("m%d " % i) + "x" * 7000)
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertIn("m1 x", json.dumps(self.calls()))
        self.assertNotIn("m2 x", json.dumps(self.calls()))
        self.assertEqual([t[:17] for _, t in oke.inbox_messages("pm-toy")], ["orchestrator: m2 "])  # left to deliver

    def test_mail_stays_queued_when_the_revive_fails(self):
        oke.queue_mail("pm-toy", "orchestrator", "use the new plan")
        original = oke.relaunch

        def broken(*a):
            raise runtime_herdr.HerdrError("agent_not_ready", "no")
        self.revive_scenario()
        self.assertEqual(len(oke.inbox_messages("pm-toy")), 1)
        oke.relaunch = broken
        try:
            self.assertEqual(oke.revive("pm-toy"), "failed")
        finally:
            oke.relaunch = original
        self.assertEqual(len(oke.inbox_messages("pm-toy")), 1)

    def test_an_automatic_resume_lost_to_an_outage_does_not_count(self):
        original = oke.relaunch

        def down(*a):
            raise runtime_herdr.HerdrError("herdr_unavailable", "down")
        oke.relaunch = down
        try:
            self.revive_scenario()
            with self.assertRaises(runtime_herdr.HerdrError):
                oke.revive("pm-toy", auto=True)
        finally:
            oke.relaunch = original
        self.assertFalse(self.rec().get("auto_revived"))
        self.assertEqual(oke.revive("pm-toy", auto=True), "revived")  # not refused as a second one

    def test_a_report_after_an_automatic_resume_allows_the_next(self):
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy", auto=True), "revived")
        self.job_report("type: waiting\nseq: 2\n---\n")
        os.utime(os.path.join(oke.pm_job_dir("fix-a"), "report.md"), (1e9, 1e9))
        self.assertEqual(oke.revive("pm-toy", auto=True), "revived")

    def test_new_report_resets_the_death_count(self):
        self.job_report("type: waiting\nseq: 2\n---\n")
        self.set_rec(revives=3, report_mtime=1.0)
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "revived")
        self.assertEqual(self.rec()["revives"], 1)

    def test_strip_resume(self):
        self.assertEqual(oke.strip_resume(["-r", "--model", "x", "--resume", "id", "-c", "--resume=z", "a"]),
                         ["--model", "x", "a"])

    def test_failed_start_counts_and_logs(self):
        self.revive_scenario(**{"agent start": [E("agent_start_failed")]})
        self.assertEqual(oke.revive("pm-toy"), "failed")
        self.assertEqual(self.rec()["revives"], 1)
        self.assertIn("revive_failed pm-toy", self.events())
        self.assertTrue(oke.try_lock("revive-pm-toy"))

    def test_failed_start_closes_its_new_pane(self):
        # live: a timed-out start left the name registered on a dead shell, which a
        # watcher would read as alive
        self.revive_scenario(**{"agent start": [E("timeout")]})
        self.assertEqual(oke.revive("pm-toy"), "failed")
        self.assertIn(["pane", "close", "w9:p1"], self.calls())

    def test_reset_lets_the_user_resume_after_give_up(self):
        self.set_rec(revives=3, report_mtime=None, gave_up=True)
        self.revive_scenario()
        self.assertEqual(self.cli("revive", "pm-toy", "--reset"), 0)
        self.assertEqual(self.out.strip(), "revived")
        self.assertEqual(self.rec()["revives"], 1)

    def test_unknown_agent(self):
        self.revive_scenario()
        self.assertEqual(oke.revive("nobody"), "unknown")
        self.assertEqual(self.calls(), [])

    def test_revive_removes_a_stale_api_retry_file(self):
        marker = os.path.join(oke.pm_dir(self.pm), "api-retry.json")
        self.write_file(marker, "{}")
        self.revive_scenario()
        oke.revive("pm-toy")
        self.assertFalse(os.path.exists(marker))

    def test_pm_revives_with_its_launch_args(self):
        self.revive_scenario(**{"pane get": [PANE_OK("w1:p3")],
                                "pane list": [J({"panes": []})],
                                "workspace create": [J({"root_pane": {"pane_id": "w9:p1"}})],
                                "agent get": [AGENT("working", name="pm-toy", pane="w9:p1", session="s-pm")]})
        self.assertEqual(oke.revive("pm-toy"), "revived")
        # its own workspace, labelled with its name, as `oke place` gives it
        self.assertIn("--label pm-toy", " ".join(self.argv_of("workspace", "create")[-1]))
        start = started(self.calls())[0]
        self.assertEqual(start[2], "pm-toy")
        self.assertEqual(start[start.index("--resume") + 1], "s-pm")
        self.assertEqual(start[start.index("--model") + 1], "opus")
        self.assertIn("pms/pm-toy/assignment.md", self.argv_of("agent", "prompt")[0][3])
        self.assertEqual(oke.load_state()["pms"][self.pm]["pm"]["revives"], 1)

    def test_pm_not_needed_without_open_job(self):
        self.assertEqual(self.cli("job", "phase", "fix-a", "failed"), 0)
        self.revive_scenario()
        self.assertEqual(oke.revive("pm-toy"), "not_needed")

    def test_orchestrator_revives_from_its_recorded_argv(self):
        self.revive_scenario(**{"pane get": [E("pane_not_found")], "pane process-info": [E("pane_not_found")],
                                "agent get": [AGENT("working", name="oke-orch", pane="w1:p8", session="s-o2")]})
        self.assertEqual(oke.revive("orchestrator"), "revived")
        start = started(self.calls())[0]
        self.assertEqual(start[2], "oke-orch")
        self.assertEqual(start[start.index("--") + 1:],
                         ["--plugin-dir", "X", "--model", "opus", "--resume", "s-o"])
        self.assertIn("w1:p3", self.argv_of("pane", "split")[0])
        self.assertEqual(self.argv_of("agent", "prompt")[0][3], "/oke:start")
        orch = oke.load_state()["orchestrator"]
        self.assertEqual((orch["pane"], orch["revives"]), ("w1:p8", 1))

    def test_orchestrator_without_recorded_argv_is_not_revived(self):
        s = oke.load_state()
        del s["orchestrator"]["argv"]
        oke.save_state(s)
        self.revive_scenario()
        self.assertEqual(oke.revive("orchestrator"), "not_needed")


class TestWaitRevives(ReviveBase):
    def setUp(self):
        ReviveBase.setUp(self)
        self.revived = []
        self._revive = oke.revive

    def tearDown(self):
        oke.revive = self._revive
        ReviveBase.tearDown(self)

    def stub(self, *results):
        results = list(results)

        def fake_revive(name, auto=False):
            self.revived.append(name)
            return results.pop(0) if len(results) > 1 else results[0]
        oke.revive = fake_revive

    def wait(self, polls):
        return oke.wait_loop("pm-toy", None, None, poll=0, max_polls=polls, jobs_key=self.pm)

    def test_a_gone_pm_ends_the_wait_without_a_revive(self):
        # the caller decides; OKe revives nobody by itself
        self.stub("revived")
        self.fake({"agent get": [E("agent_not_found")], "agent list": [J({"agents": []})]})
        self.assertEqual(self.wait(4), "gone")
        self.assertEqual(self.revived, [])

    def test_a_lost_name_with_a_live_session_is_not_gone(self):
        self.fake({"agent get": [E("agent_not_found")],
                   "agent list": [J({"agents": [AG("other-name", status="working", pane="w1:p3", session="s-pm")]})]})
        self.assertIsNone(self.wait(5))

    def test_one_failed_look_is_not_a_death(self):
        self.fake({"agent get": [E("agent_not_found"), AGENT("working")], "agent list": [J({"agents": []})]})
        self.assertIsNone(self.wait(4))


class TestTick(ReviveBase):
    def setUp(self):
        ReviveBase.setUp(self)
        self.revived = []
        self._revive = oke.revive
        oke.revive = lambda name, auto=False: self.revived.append(name) or "revived"

    def tearDown(self):
        oke.revive = self._revive
        ReviveBase.tearDown(self)

    def tick(self, pane, agents, *flags):
        self.fake({"agent list": [J({"agents": agents})]})
        self.assertEqual(self.cli("tick", "--pane", pane, *flags), 0)
        return json.loads(self.out)

    def test_unknown_pane_does_nothing(self):
        out = self.tick("w9:p9", [])
        self.assertIsNone(out["role"])
        self.assertEqual(self.revived, [])
        self.assertEqual(self.calls(), [])

    def test_the_watchers_revive_nobody(self):
        out = self.tick("w7:p1", [AG(None, pane="w7:p1", session="s-o")])
        self.assertEqual(out["role"], "orchestrator")
        out = self.tick("w1:p3", [AG("pm-toy", pane="w1:p3", session="s-pm")])
        self.assertEqual(out["role"], "pm")
        self.assertEqual(self.revived, [])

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
        self.assertEqual(self.revived, [])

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
        self.assertEqual(self.revived, [])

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
        oke.log_event("revived pm-toy pane w1:p3")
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


class TestBoundary(ReviveBase):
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
        oke.queue_mail("pm-toy", "orchestrator", "also fix mul")
        self.assertIn("mail waiting: ", self.boundary("w1:p3")["next"])
        self.assertIn("also fix mul", self.boundary("w1:p3")["next"])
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
        state = oke.load_state()
        state["jobs"]["fix-b"]["held"] = True
        oke.save_state(state)
        self.assertNotIn("fix-b", self.boundary("w1:p3")["next"])


class TestApiRetry(ReviveBase):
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


class TestClaimRecordsLaunch(ReviveBase):
    def test_claim_records_argv_session_and_cwd(self):
        s = oke.load_state()
        s["orchestrator"] = {"pane": "w7:p1", "revives": 2}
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
        self.assertEqual(orch["argv"], ["--plugin-dir", "P", "--model", "opus"])
        self.assertEqual(orch["session"], "s-o9")
        self.assertEqual(orch["cwd"], "C:\\r\\")
        self.assertEqual(orch["revives"], 0)


class TestClaimAfterRevive(ReviveBase):
    def test_claim_by_a_revived_orchestrator_keeps_the_count(self):
        s = oke.load_state()
        s["orchestrator"].update(pane="w7:p9", revives=2, agent="oke-orch")
        oke.save_state(s)
        os.environ["HERDR_PANE_ID"] = "w7:p9"
        sc = help_ok()
        sc["agent list"] = [J({"agents": [AG("oke-orch", pane="w7:p9", session="s-o")]})]
        sc["pane process-info"] = [PINFO("claude.exe")]
        self.fake(sc)
        self.assertEqual(self.cli("status", "--claim"), 0)
        self.assertEqual(oke.load_state()["orchestrator"]["revives"], 2)

    def test_a_revived_orchestrator_pane_is_closed_on_the_next_revive(self):
        s = oke.load_state()
        s["orchestrator"].update(agent="oke-orch", terminal="term-5", pane="w1:p5")
        oke.save_state(s)
        self.revive_scenario(**{"agent get": [AGENT("working", name="oke-orch", pane="w1:p8", session="s-o2")],
                                "pane get": [J({"pane": {"pane_id": "w1:p5", "terminal_id": "term-5"}})]})
        self.assertEqual(oke.revive("orchestrator"), "revived")
        self.assertEqual(self.argv_of("pane", "close"), [["pane", "close", "w1:p5"]])


class TestSpawnTerminal(ReviveBase):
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


class TestLock(ReviveBase):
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
