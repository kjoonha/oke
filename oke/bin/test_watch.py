"""OKe's watch, by time: a PM (with its workers and reviewers) or a job's worker and reviewer that owe an answer
and did nothing for watch_minutes is told about, to the orchestrator or to the PM. Also `--fresh` for a child."""
import io
import json
import os
import time

from test_children import ChildBase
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

    def with_worker(self, reviewer=False):
        s = oke.load_state()
        s["jobs"]["fix-a"]["worker"] = {"agent": "fix-a", "session": "s-w"}
        if reviewer:
            s["jobs"]["fix-a"]["reviewer"] = {"agent": "fix-a-rv", "session": "s-rv"}
        oke.save_state(s)
        self.put(os.path.join(oke.child_folder("fix-a", "worker"), "assignment.md"), "agent: fix-a\nrole: worker\n---\n")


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

    def test_a_reviewer_owes_its_rounds_verdict_and_a_worker_its_report(self):
        rv = oke.child_folder("fix-a", "reviewer")
        self.put(os.path.join(rv, "assignment.md"), "agent: fix-a-rv\nseq: 2\n---\n")
        self.assertTrue(oke.child_owes("fix-a", "reviewer"))
        self.put(os.path.join(rv, "report.md"), "agent: fix-a-rv\nseq: 2\ntype: done\n---\n")
        self.assertFalse(oke.child_owes("fix-a", "reviewer"))
        w = oke.child_folder("fix-a", "worker")
        self.assertFalse(oke.child_owes("fix-a", "worker"))  # never started
        self.put(os.path.join(w, "assignment.md"), "agent: fix-a\n---\n")
        self.assertTrue(oke.child_owes("fix-a", "worker"))
        self.put(os.path.join(w, "report.md"), "type: done\n---\n")
        age(os.path.join(w, "assignment.md"), 100)
        self.assertFalse(oke.child_owes("fix-a", "worker"))


class TestPmQuiet(WatchBase):
    """Rule 1: the orchestrator hears of a PM that owes and did nothing, with its workers and reviewers, a while."""

    def nudges(self, now=NOW):
        return oke.quiet_nudges(oke.load_state(), now)

    def test_a_pm_quiet_a_period_is_named_with_its_owed_jobs(self):
        self.pm_job("fix-a", 2)
        self.quiet_all(9 * 60)
        self.assertEqual(self.nudges(), [])
        self.quiet_all(11 * 60)
        got = self.nudges()
        self.assertEqual([(n["pm"], n["text"]) for n in got], [("pm-toy", "did nothing for 11 min (jobs: fix-a)")])
        later = self.nudges(NOW + 10 * 60)
        self.assertNotEqual(later[0]["key"], got[0]["key"])  # the next period: told again
        self.assertEqual(self.nudges()[0]["key"], got[0]["key"])  # the same period: the same key

    def test_any_activity_of_the_pm_or_its_children_starts_the_count_again(self):
        self.pm_job("fix-a", 2)
        self.quiet_all(30 * 60)
        self.beat(oke.pm_dir("pm-toy"), 60)
        self.assertEqual(self.nudges(), [])
        self.quiet_all(30 * 60)
        self.beat(oke.child_folder("fix-a", "worker"), 60)  # the PM waits while its worker works
        self.assertEqual(self.nudges(), [])

    def test_a_pm_that_owes_nothing_is_not_named(self):
        self.pm_job("fix-a", 2, REPORT("question", 2))
        s = oke.load_state()
        s["jobs"]["fix-a"]["seen"] = "question:2"  # the user has it: the job waits on them
        oke.save_state(s)
        self.quiet_all(60 * 60)
        self.assertEqual(self.nudges(), [])

    def test_a_pm_whose_worker_owes_gets_one_period_of_its_own_first(self):
        # seen in the drill: both rules rang at once, and the orchestrator told a sound PM to continue
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.with_worker()
        self.quiet_all(11 * 60)
        self.assertEqual(self.nudges(), [])  # the PM hears of its worker first
        self.assertEqual(len(oke.child_nudges(oke.load_state(), "pm-toy", NOW)), 1)
        self.quiet_all(21 * 60)
        self.assertEqual([n["text"] for n in self.nudges()], ["did nothing for 21 min (jobs: fix-a)"])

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

    def busy_with_two(self):
        """fix-a answered (its PM waits on purpose), fix-b sent and never answered; all quiet 30 min, but the PM
        itself worked a minute ago."""
        self.job("fix-b", "intake")
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.pm_job("fix-b", 1)
        self.quiet_all(30 * 60)
        self.beat(oke.pm_dir("pm-toy"), 60)

    def test_a_busy_pm_that_left_one_job_is_named_for_that_job(self):
        # #7: the PM's heartbeat is one for all its jobs; busy elsewhere, it never took up fix-b
        self.busy_with_two()
        got = self.nudges()
        self.assertEqual([n["text"] for n in got], ["job fix-b: its assignment (seq 1) got no report for 30 min "
                                                    "while the PM works on other jobs"])
        self.assertEqual(self.nudges()[0]["key"], got[0]["key"])  # told once
        self.assertEqual(self.nudges(NOW + 5 * 60)[0]["key"], got[0]["key"])  # 3 periods: still the key of 2
        self.assertNotEqual(self.nudges(NOW + 15 * 60)[0]["key"], got[0]["key"])  # 4 periods: told again

    def test_the_jobs_own_heartbeat_shows_the_pm_works_on_it(self):
        # review: a PM planning a job writes nothing in its channel until its turn ends; the mod's job heartbeat does
        self.busy_with_two()
        self.beat(oke.pm_job_dir("fix-b"), 60)
        self.assertEqual(self.nudges(), [])

    def test_a_busy_pm_with_one_job_is_never_named(self):
        self.pm_job("fix-a", 2)
        self.quiet_all(30 * 60)
        self.beat(oke.pm_dir("pm-toy"), 60)
        self.assertEqual(self.nudges(), [])

    def test_a_quiet_pm_whose_worker_owes_waits_a_period_for_both_rules(self):
        # the whole-PM rule's one period for the PM's own nudge holds the per-job rule back too
        self.busy_with_two()
        self.with_worker()
        self.quiet_all(11 * 60)
        self.assertEqual(self.nudges(), [])

    def test_a_busy_pm_whose_other_job_has_a_working_worker_is_still_named_for_the_left_one(self):
        self.busy_with_two()
        self.with_worker()
        self.beat(oke.child_folder("fix-a", "worker"), 30)
        self.assertEqual([n["text"].split(":")[0] for n in self.nudges()], ["job fix-b"])

    def test_the_minutes_come_from_config(self):
        self.put(os.path.join(self.home, "config.json"), '{"watch_minutes": 1}')
        self.pm_job("fix-a", 2)
        self.quiet_all(70)
        self.assertEqual(len(self.nudges()), 1)


class TestChildQuiet(WatchBase):
    """Rule 2: a PM hears of a job whose worker or reviewer owes and neither did anything a while."""

    def nudges(self, now=NOW):
        return oke.child_nudges(oke.load_state(), "pm-toy", now)

    def test_a_quiet_worker_and_reviewer_are_named_to_the_pm(self):
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.with_worker(reviewer=True)
        self.quiet_all(11 * 60)
        self.assertEqual([n["text"] for n in self.nudges()], ["job fix-a: its worker and reviewer did nothing for 11 min"])
        self.beat(oke.child_folder("fix-a", "reviewer"), 30)
        self.assertEqual(self.nudges(), [])

    def test_a_worker_that_reported_is_not_watched(self):
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.with_worker()
        self.put(os.path.join(oke.child_folder("fix-a", "worker"), "report.md"), "type: done\n---\n")
        self.quiet_all(11 * 60)
        age(os.path.join(oke.child_folder("fix-a", "worker"), "assignment.md"), 12 * 60)
        self.assertEqual(self.nudges(), [])  # its PM wraps up: no noise about it

    def test_a_job_without_a_worker_session_is_not_watched_here(self):
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.quiet_all(60 * 60)
        self.assertEqual(self.nudges(), [])  # rule 1 covers the PM

    def test_the_tick_carries_them(self):
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.with_worker()
        self.quiet_all(30 * 60)
        self.assertTrue(oke.child_nudges(oke.load_state(), "pm-toy"))  # now, by the clock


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


class TestFresh(ChildBase):
    def test_fresh_closes_a_running_worker_and_starts_a_new_conversation(self):
        self.run_cli("job", "work", "fix-a")
        code, out = self.run_cli("job", "work", "fix-a", "--fresh")
        self.assertEqual(code, 0, self.err)
        self.assertEqual(self.rt.closed, ["fix-a-id"])
        argv = self.rt.started[-1][2]
        self.assertNotIn("--resume", argv)
        self.assertIn("--session-id", argv)
        self.assertNotIn("alive", out)

    def test_fresh_starts_a_dead_reviewer_with_no_resume(self):
        self.run_cli("job", "work", "fix-a")
        self.run_cli("job", "review", "fix-a", "--files", "a.py")
        self.rt.live = [(n, s) for n, s in self.rt.live if n != "fix-a-rv"]
        code, out = self.run_cli("job", "review", "fix-a", "--files", "a.py", "--fresh")
        self.assertEqual(code, 0, self.err)
        argv = self.rt.started[-1][2]
        self.assertEqual(self.rt.started[-1][0], "fix-a-rv")
        self.assertNotIn("--resume", argv)
