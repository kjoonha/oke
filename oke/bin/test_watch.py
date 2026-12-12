"""OKe's watch, by time: a job PM that owes its job an answer and did nothing for watch_minutes (nothing in its
folder changed: its files, its mod's heartbeat, its subagents' list) is told about to the orchestrator, and so is
an assignment its job PM never answered."""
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

    def beat(self, folder, seconds):
        """An agent's heartbeat (its mod writes it on a tool call), `seconds` before NOW."""
        if not os.path.isdir(folder):
            os.makedirs(folder)
        path = os.path.join(folder, oke.ACTIVE_FILE)
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(u"x")
        age(path, seconds)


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


class TestPmQuiet(WatchBase):
    """Rule 1: the orchestrator hears of a job PM that owes its job and did nothing a while."""

    def nudges(self, now=NOW):
        return oke.quiet_nudges(oke.load_state(), now)

    def test_a_job_pm_quiet_a_period_is_named(self):
        self.pm_job("fix-a", 2)
        self.quiet_all(9 * 60)
        self.assertEqual(self.nudges(), [])
        self.quiet_all(11 * 60)
        got = self.nudges()
        self.assertEqual([(n["pm"], n["job"], n["text"]) for n in got],
                         [("fix-a", "fix-a", "job fix-a: its PM did nothing for 11 min")])
        later = self.nudges(NOW + 10 * 60)
        self.assertNotEqual(later[0]["key"], got[0]["key"])  # the next period: told again
        self.assertEqual(self.nudges()[0]["key"], got[0]["key"])  # the same period: the same key

    def test_anything_new_in_its_folder_starts_the_count_again(self):
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.quiet_all(30 * 60)
        self.beat(oke.pm_job_dir("fix-a"), 60)  # its mod's heartbeat, its subagents' too
        self.assertEqual(self.nudges(), [])
        self.quiet_all(30 * 60)
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "subagents.json"), "[]")  # a worker subagent started
        self.assertEqual(self.nudges(), [])

    def test_a_pm_whose_subagent_runs_is_named_only_after_a_long_quiet(self):
        # seen live: told 3 times in 11 min while a worker subagent waited on an 11-minute test run
        live = mock.patch.object(oke, "pm_liveness", lambda state, job: True)
        live.start()
        self.addCleanup(live.stop)
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "subagents.json"),
                 json.dumps([{"id": "a1", "type": "oke:worker", "started": 1}]))
        self.quiet_all(25 * 60)
        self.assertEqual(self.nudges(), [])
        self.quiet_all(31 * 60)
        self.assertEqual([n["text"] for n in self.nudges()],
                         ["job fix-a: its PM waits on 1 subagent; nothing changed for 31 min"])
        keys = set(self.nudges(NOW + k * 10 * 60)[0]["key"] for k in range(9))  # 3 to 11 periods: told at 3 and 6
        self.assertEqual(len(keys), 2)
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "subagents.json"),
                 json.dumps([{"id": "a1", "type": "oke:worker", "started": 1, "ended": 2}]))
        self.quiet_all(11 * 60)
        self.assertEqual([n["text"] for n in self.nudges()], ["job fix-a: its PM did nothing for 11 min"])

    def test_a_dead_pm_with_a_subagent_row_left_running_did_nothing(self):
        # its session crashed: nothing ends the row, and a dead PM is no PM that waits
        live = mock.patch.object(oke, "pm_liveness", lambda state, job: False)
        live.start()
        self.addCleanup(live.stop)
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "subagents.json"),
                 json.dumps([{"id": "a1", "type": "oke:worker", "started": 1}]))
        self.quiet_all(11 * 60)
        self.assertEqual([n["text"] for n in self.nudges()], ["job fix-a: its PM did nothing for 11 min"])

    def test_a_pm_that_owes_nothing_is_not_named(self):
        self.pm_job("fix-a", 2, REPORT("question", 2))
        s = oke.load_state()
        s["jobs"]["fix-a"]["seen"] = "question:2"  # the user has it: the job waits on them
        oke.save_state(s)
        self.quiet_all(60 * 60)
        self.assertEqual(self.nudges(), [])

    def test_a_quiet_pm_is_told_again_after_1_2_4_8_periods_not_every_one(self):
        # issue #4: one finding fired 16 times on a PM mid-turn
        self.pm_job("fix-a", 2)
        self.quiet_all(11 * 60)
        keys = [self.nudges(NOW + k * 10 * 60)[0]["key"] for k in range(16)]  # 1 to 16 periods quiet
        self.assertEqual(len(set(keys)), 5)
        self.assertEqual([oke.backed_off(n) for n in (1, 2, 3, 4, 7, 8, 15, 16)], [1, 2, 2, 4, 4, 8, 8, 16])

    def test_a_pm_that_never_started_its_first_assignment_is_named(self):
        # issue #4: a PM sat idle hours on a sent seq 1 in intake ("taking the request")
        self.job("fix-b", "intake")
        self.pm_job("fix-b", 1)
        self.quiet_all(11 * 60)
        self.assertIn("fix-b", self.nudges()[0]["text"])

    def two_jobs_one_unanswered(self):
        """fix-a answered (`waiting`), fix-b sent and answered nothing; all quiet 30 min, both job PMs at work
        1 min ago."""
        self.job("fix-b", "intake")
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.pm_job("fix-b", 1)
        self.quiet_all(30 * 60)
        self.beat(oke.pm_job_dir("fix-a"), 60)
        self.beat(oke.pm_job_dir("fix-b"), 60)

    def test_a_sent_assignment_with_no_answer_at_its_seq_is_named_however_busy_its_pm_is(self):
        # #7: a PM at work never looked quiet while its assignment had no answer at all
        self.two_jobs_one_unanswered()
        got = self.nudges()
        self.assertEqual([n["text"] for n in got],
                         ["job fix-b: no answer to its assignment (seq 1) for 30 min: no `job ack`"])
        self.assertEqual(self.nudges(NOW + 5 * 60)[0]["key"], got[0]["key"])  # 3 periods: the key of 2
        self.assertNotEqual(self.nudges(NOW + 15 * 60)[0]["key"], got[0]["key"])  # 4: told again

    def test_an_ack_or_a_waiting_at_the_seq_answers_it(self):
        self.two_jobs_one_unanswered()
        self.assertEqual(self.cli("job", "ack", "fix-b"), 0, self.err)
        self.assertEqual(oke.pm_job_report("fix-b")[1].get("type"), "started")
        self.assertEqual(self.nudges(), [])
        self.pm_job("fix-b", 1, REPORT("waiting", 1))
        self.assertEqual(self.nudges(), [])
        self.pm_job("fix-b", 2)  # the next seq: answered nothing yet
        self.pm_job("fix-b", 2, REPORT("waiting", 1))
        age(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md"), 11 * 60)
        self.assertEqual([n["text"].split(":")[0] for n in self.nudges()], ["job fix-b"])

    def test_a_quiet_pm_gets_one_line_not_an_unanswered_one_too(self):
        self.two_jobs_one_unanswered()
        self.quiet_all(30 * 60)  # the job PMs too
        self.assertEqual([n["text"] for n in self.nudges()], ["job fix-a: its PM did nothing for 30 min",
                                                             "job fix-b: its PM did nothing for 30 min"])

    def test_an_assignment_not_sent_yet_is_not_named(self):
        self.job("fix-b", "intake")
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.pm_job("fix-b", 1, sent=False)
        self.quiet_all(30 * 60)
        self.beat(oke.pm_job_dir("fix-a"), 60)
        self.assertEqual(self.nudges(), [])
        self.assertEqual(self.cli("job", "ack", "fix-b"), 1)  # not sent: nothing to start

    def test_ack_keeps_a_report_that_says_more_and_refuses_what_it_cannot_start(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        self.assertEqual(self.cli("job", "ack", "fix-a"), 0, self.err)
        self.assertEqual(oke.pm_job_report("fix-a")[1].get("type"), "done")
        self.assertEqual(self.cli("job", "ack", "nope"), 1)
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "done"
        oke.save_state(s)
        self.assertEqual(self.cli("job", "ack", "fix-a"), 1)
        self.assertIn("nothing to start", self.err)

    def test_an_answer_not_yet_due_is_not_named(self):
        self.two_jobs_one_unanswered()
        age(os.path.join(oke.pm_job_dir("fix-b"), "assignment.md"), 5 * 60)
        self.assertEqual(self.nudges(), [])

    def test_the_minutes_come_from_config(self):
        self.put(os.path.join(self.home, "config.json"), '{"watch_minutes": 1}')
        self.pm_job("fix-a", 2)
        self.quiet_all(70)
        self.assertEqual(len(self.nudges()), 1)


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
