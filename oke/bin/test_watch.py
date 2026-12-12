"""OKe's watch: a job PM that owes its job an answer and, as herdr sees it, sits at a dialog, is gone, or is idle
for watch_minutes is told about to the orchestrator."""
import io
import json
from unittest import mock
import os
import time

from test_pm_jobs import PmJobBase, REPORT
import team as oke

NOW = int(time.time())


def age(path, seconds):
    """Every file under `path` (or `path` itself) last changed `seconds` before NOW."""
    paths = [path] if os.path.isfile(path) else [os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs]
    for p in paths:
        os.utime(p, (NOW - seconds, NOW - seconds))


class WatchBase(PmJobBase):
    def quiet_all(self, seconds):
        """Nothing anyone wrote since `seconds` before NOW."""
        age(os.path.join(self.home, "jobs"), seconds)
        if os.path.isdir(oke.pm_dir("pm-toy")):
            age(oke.pm_dir("pm-toy"), seconds)


class TestOwes(WatchBase):
    def owes(self):
        return oke.owes(oke.load_state(), "fix-a")

    def test_a_sent_assignment_owes_until_its_final_report_reached_the_orchestrator(self):
        self.pm_job("fix-a", 2)
        self.assertTrue(self.owes())
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.assertTrue(self.owes())  # a wait is no answer
        self.pm_job("fix-a", 2, REPORT("done", 2))
        self.assertTrue(self.owes())  # written, never told
        s = oke.load_state()
        s["jobs"]["fix-a"]["seen"] = "done:2"
        oke.save_state(s)
        self.assertFalse(self.owes())  # told: the orchestrator or the user has it now

    def test_an_unsent_assignment_or_a_finished_job_owes_nothing(self):
        self.pm_job("fix-a", 2, sent=False)
        self.assertFalse(self.owes())
        self.pm_job("fix-a", 2)
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "done"
        oke.save_state(s)
        self.assertFalse(self.owes())


class TestPmState(WatchBase):
    """Rule 1: the orchestrator hears of a job PM that owes its job and is not at work, as herdr sees it."""

    def setUp(self):
        WatchBase.setUp(self)
        self.states = {}
        live = mock.patch.object(oke, "pm_state", side_effect=lambda state, job, agents=None: self.states.get(job))
        live.start()
        self.addCleanup(live.stop)

    def nudges(self, now=NOW):
        return oke.watch_nudges(oke.load_state(), [], now)

    def keys(self, now=NOW):
        return [n["key"].split(":")[0] for n in self.nudges(now)]

    def test_a_working_pm_is_never_told_however_long(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "working"  # also: waiting on its background subagents
        self.assertEqual(self.nudges(NOW), [])
        self.assertEqual(self.nudges(NOW + 24 * 3600), [])

    def test_an_idle_pm_is_told_after_a_period_and_again_after_2_4_8_periods(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "idle"
        self.assertEqual(self.nudges(NOW), [])  # its turn just ended
        self.assertEqual(self.nudges(NOW + 9 * 60), [])
        first = self.nudges(NOW + 11 * 60)
        self.assertEqual([(n["pm"], n["job"]) for n in first], [("fix-a", "fix-a")])
        self.assertIn("job fix-a: its PM is idle for 11 min and owes a report", first[0]["text"])
        keys = [self.nudges(NOW + m * 60)[0]["key"] for m in (15, 21, 35, 41, 79, 81)]
        # seen live: one nudge each period for a PM the orchestrator rightly left alone, 16 of them
        self.assertEqual(len({first[0]["key"]} | set(keys)), 4)  # at 1, 2, 4 and 8 periods
        self.assertEqual(keys[0], first[0]["key"])
        self.assertEqual(keys[1], keys[2])
        self.assertEqual(keys[3], keys[4])

    def test_an_unknown_state_counts_as_idle(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "unknown"
        self.nudges(NOW)
        self.assertEqual(self.keys(NOW + 11 * 60), ["idle"])

    def test_an_idle_pm_whose_background_shell_runs_is_not_told(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "idle"
        self.nudges(NOW)
        with mock.patch.object(oke, "shell_runs", return_value=True):
            self.assertEqual(self.nudges(NOW + 11 * 60), [])  # the shell's end starts its next turn
        self.assertEqual(self.keys(NOW + 12 * 60), ["idle"])
        self.assertFalse(oke.SHELL_RUNS.search(u"a shellfish recipe"))

    def test_only_the_footer_under_the_input_box_says_a_shell_runs(self):
        # seen live: while `sleep` ran in the background the turn's last line and the footer said so
        running = (u"● started\n\n✻ Cooked for 2s · done 8:04 PM · 1 shell still running\n\n"
                   u"──────\n❯ \n──────\n  ⏵⏵ bypass permissions on · 1 shell · ↓ to manage\n")
        ended = u"● finished\n\n✻ Cooked for 2s · 1 shell still running\n──────\n❯ \n──────\n  ⏵⏵ bypass permissions on\n"
        self.pm_job("fix-a", 2)
        rt = mock.Mock()
        with mock.patch.object(oke, "named_target", return_value=(rt, "fix-a")):
            rt.screen.return_value = running
            self.assertTrue(oke.shell_runs("fix-a"))
            rt.screen.return_value = ended  # a line above the input box says nothing now
            self.assertFalse(oke.shell_runs("fix-a"))

    def test_done_is_idle_and_work_in_between_starts_the_count_again(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "done"
        self.nudges(NOW)
        self.states["fix-a"] = "working"
        self.nudges(NOW + 8 * 60)
        self.states["fix-a"] = "idle"
        self.assertEqual(self.nudges(NOW + 12 * 60), [])  # idle seen from here on
        self.assertEqual(self.nudges(NOW + 19 * 60), [])
        self.assertEqual(self.keys(NOW + 23 * 60), ["idle"])

    def test_a_pm_at_a_dialog_is_told_at_once(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "blocked"
        got = self.nudges(NOW)
        self.assertEqual(got[0]["text"], "job fix-a: its PM waits at a dialog or a question")
        self.assertEqual(self.nudges(NOW + 5 * 60)[0]["key"], got[0]["key"])  # one line a while
        # still there: told again at 1, 2, 4... periods, so a fix that did not work is heard of
        keys = {self.nudges(NOW + m * 60)[0]["key"] for m in (11, 19, 21, 39, 41)}
        self.assertEqual(len(keys | {got[0]["key"]}), 4)

    def test_a_gone_pm_is_told_after_a_short_grace(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "gone"
        self.assertEqual(self.nudges(NOW), [])  # a start, or a blip of the list
        self.assertEqual([n["text"] for n in self.nudges(NOW + 40)], ["job fix-a: its PM's session is gone"])

    def test_no_answer_from_the_runtime_keeps_what_was_seen(self):
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "idle"
        self.nudges(NOW)
        self.states["fix-a"] = None
        self.assertEqual(self.nudges(NOW + 11 * 60), [])
        self.states["fix-a"] = "idle"
        self.assertEqual(self.keys(NOW + 12 * 60), ["idle"])  # still the idle that began at NOW

    def test_a_pm_that_owes_nothing_is_not_told(self):
        self.pm_job("fix-a", 2, sent=False)
        self.states["fix-a"] = "blocked"
        self.assertEqual(self.nudges(NOW + 3600), [])
        self.pm_job("fix-a", 2, REPORT("question", 2))
        s = oke.load_state()
        s["jobs"]["fix-a"]["seen"] = "question:2"  # it waits on the user
        oke.save_state(s)
        self.assertEqual(self.nudges(NOW + 3600), [])

    def test_the_minutes_come_from_config(self):
        self.put(os.path.join(self.home, "config.json"), '{"watch_minutes": 1}')
        self.pm_job("fix-a", 2)
        self.states["fix-a"] = "idle"
        self.nudges(NOW)
        self.assertEqual(self.keys(NOW + 70), ["idle"])

class TestPmStateReadsHerdr(WatchBase):
    def test_pm_state_reads_herdr(self):
        self.pm_job("fix-a", 2)
        s = oke.load_state()
        s["jobs"]["fix-a"]["session"] = {"agent": "fix-a", "pane": "w1:p3"}
        oke.save_state(s)
        with mock.patch.object(oke, "record_runtime", return_value=None), \
                mock.patch.object(oke, "live_agent", side_effect=lambda r, agents: agents[0] if agents else None):
            self.assertEqual(oke.pm_state(oke.load_state(), "fix-a", [{"agent_status": "blocked"}]), "blocked")
            self.assertEqual(oke.pm_state(oke.load_state(), "fix-a", []), "gone")
        s["jobs"]["fix-a"]["session"] = None
        oke.save_state(s)
        self.assertEqual(oke.pm_state(oke.load_state(), "fix-a", []), "gone")

    def test_a_bg_pm_idle_while_its_subagent_runs_is_working(self):
        # the bg runtime shows a PM waiting on its background subagents idle (seen live); herdr shows it working,
        # so there a stale row mutes nothing
        self.pm_job("fix-a", 2)
        s = oke.load_state()
        s["jobs"]["fix-a"]["session"] = {"agent": "fix-a", "pane": "w1:p3"}
        oke.save_state(s)
        rows = os.path.join(oke.pm_job_dir("fix-a"), "subagents.json")
        oke.write_json_atomic(rows, [{"id": "w1", "type": "oke:worker", "started": NOW, "ended": None}])
        idle = [{"agent_status": "idle"}]
        with mock.patch.object(oke, "live_agent", side_effect=lambda r, agents: agents[0] if agents else None):
            with mock.patch.object(oke, "record_runtime", return_value="bg"),                     mock.patch.object(oke, "record_agents", return_value=idle):
                self.assertEqual(oke.pm_state(oke.load_state(), "fix-a", None), "working")
                oke.write_json_atomic(rows, [{"id": "w1", "type": "oke:worker", "started": NOW, "ended": NOW}])
                self.assertEqual(oke.pm_state(oke.load_state(), "fix-a", None), "idle")
                oke.write_json_atomic(rows, [{"id": "w1", "type": "oke:worker", "started": NOW, "ended": None}])
            with mock.patch.object(oke, "record_runtime", return_value="herdr"),                     mock.patch.object(oke, "record_agents", return_value=idle):
                self.assertEqual(oke.pm_state(oke.load_state(), "fix-a", None), "idle")


class TestToldReports(WatchBase):
    def test_a_report_told_while_the_orchestrator_had_no_name_waits_for_its_queue(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        was = oke.orchestrator_name
        oke.orchestrator_name = lambda state: None
        try:
            self.assertEqual(self.cli("job", "tell", "fix-a"), 0, self.err)
        finally:
            oke.orchestrator_name = was
        self.assertIsNone(json.loads(self.out)["text"])
        self.assertTrue(oke.owes(oke.load_state(), "fix-a"))  # untold: the watch still counts it
        self.assertEqual(oke.pass_on_untold(oke.load_state()), ["report done fix-a"])
        self.assertFalse(oke.owes(oke.load_state(), "fix-a"))

    def test_the_queue_passes_on_a_report_it_shows(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        self.assertEqual(self.cli("pending", "--full"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"].get("seen"), "done:2")
