"""Slice 3: several jobs per PM, inbox, per-PM wait, user queue."""
import io
import json
import os
import time
import unittest

from test_oke import put_pm, AG, AGENT, E, J, OK, SpawnBase
from test_agents import PANE_OK, AgentBase, started
import oke


class S3Base(SpawnBase):
    def setUp(self):
        SpawnBase.setUp(self)
        os.environ["HERDR_ENV"] = "1"
        self.key = oke.repo_key(self.repo)

    def put(self, path, text):
        d = os.path.dirname(path)
        if not os.path.isdir(d):
            os.makedirs(d)
        with io.open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path

    def pm_job(self, job, seq, report=None, sent=True):
        """The orchestrator's assignment for `job`, sent unless `sent` is False, and
        optionally the PM's report."""
        folder = os.path.join(self.home, "jobs", job, "pm")
        self.put(os.path.join(folder, "assignment.md"),
                 "agent: pm-toy\nrole: pm\njob: %s\nseq: %d\n---\n" % (job, seq))
        if sent:
            s = oke.load_state()
            if job in s["jobs"]:
                s["jobs"][job]["sent_seq"] = seq
                oke.save_state(s)
        if report:
            self.put(os.path.join(folder, "report.md"), report)
        return folder


class TestJobState(S3Base):
    def test_job_new_prints_the_pm_job_dir_and_records_phase_at(self):
        before = time.time()
        self.assertEqual(self.cli("job", "new", "fix-a", "--repo", self.repo), 0)
        info = json.loads(self.out)
        self.assertTrue(info["pm_job_dir"].endswith("/jobs/fix-a/pm"))
        self.assertGreaterEqual(oke.load_state()["jobs"]["fix-a"]["phase_at"], before)

    def test_phase_reviewing_is_accepted_and_moves_phase_at(self):
        self.job("fix-a", "working")
        oke.save_state(dict(oke.load_state(), jobs={"fix-a": dict(oke.load_state()["jobs"]["fix-a"], phase_at=1.0)}))
        self.assertEqual(self.cli("job", "phase", "fix-a", "reviewing"), 0)
        job = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual(job["phase"], "reviewing")
        self.assertGreater(job["phase_at"], 1.0)

    def test_done_from_planning_is_refused(self):
        # seen live: a PM answered with a done report but ran no `job answer`
        self.job("fix-a", "planning")
        self.assertEqual(self.cli("job", "phase", "fix-a", "done"), 1)
        self.assertIn("allowed only from working", self.err)

    def test_a_plan_that_changes_nothing_is_an_answer(self):
        # seen live: a PM answered a question as a plan, and the user was asked to approve it
        self.job("fix-a", "planning")
        self.pm_job("fix-a", 1)
        plan = os.path.join(oke.oke_home(), "jobs", "fix-a", "plan.md")
        with io.open(plan, "w", encoding="utf-8") as f:
            f.write(u"## Approach\nsize: small\n\n## Changes\nnone (answer only)\n")
        self.assertEqual(self.cli("job", "planned", "fix-a"), 1)
        self.assertIn("job answer fix-a", self.err)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["phase"], "planning")

    def test_a_planning_job_is_never_set_reviewing(self):
        # seen live: an orchestrator set a planning job reviewing to get past done's refusal
        self.job("fix-a", "planning")
        self.assertEqual(self.cli("job", "phase", "fix-a", "reviewing"), 1)
        self.assertIn("cannot go from planning to reviewing", self.err)

class InboxBase(S3Base):
    def setUp(self):
        S3Base.setUp(self)
        self.job("fix-a", "working")
        s = oke.load_state()
        put_pm(s, self.key, {"agent": "pm-toy", "pane": "w1:p3", "session": "s-pm"})
        s["orchestrator"] = {"pane": "w7:p1"}
        oke.save_state(s)

    def texts(self, agent):
        """The messages the last command said to send `agent` (its `tell`: the sender sends them itself)."""
        out = []
        for line in (self.out or "").splitlines():
            try:
                tell = json.loads(line).get("tell")
            except (ValueError, AttributeError):
                continue
            if tell and tell.startswith("SendMessage %s" % agent):
                out.append(tell.split(": ", 1)[1])
        return out


NL = chr(10)


QUESTION_BLOCK = NL.join(["## Questions", "job: add a subtract button", "decide: which sign the button shows",
                          "options:", "- minus: the button shows -", "- word: the button shows sub", ""])


def REPORT(kind, seq):
    """A PM report in the required form: a `waiting` one names what it waits on, a `question` one
    asks one question."""
    on = "on: planner subagent a1%s" % NL if kind == "waiting" else ""
    body = QUESTION_BLOCK if kind == "question" else ""
    return "type: %s%sseq: %d%s%s---%s%s" % (kind, NL, seq, NL, on, NL, body)


class TestPmWait(InboxBase):
    def setUp(self):
        InboxBase.setUp(self)
        # fix-a works: no review yet, so its done report stays with the PM

    def wait(self, polls=5):
        return oke.wait_loop("pm-toy", None, None, poll=0, max_polls=polls, jobs_key="pm-toy")

    def test_a_final_report_names_its_job_and_is_returned_once(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        self.fake({"agent get": [AGENT("working")]})
        self.assertTrue(self.wait().startswith("report done fix-a"))
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["seen"], "done:2")
        self.assertIsNone(self.wait())

    def test_a_planning_jobs_done_with_no_change_is_recorded_as_an_answer(self):
        # seen live: a PM answered a question with a done report and never ran `job answer`
        self.job("fix-b", "planning")
        plan = os.path.join(oke.oke_home(), "jobs", "fix-b", "plan.md")
        with io.open(plan, "w", encoding="utf-8") as f:
            f.write(u"change: none — explanation only\n---\n## Approach\nsize: small\n")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        self.fake({"agent get": [AGENT("working")]})
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertTrue(said.startswith("finished fix-b (an answer"), said)  # OKe finished it as an answer
        self.assertNotIn("fix-b", oke.load_state()["jobs"])
        self.assertTrue(oke.archived_dir("fix-b"))

    def test_a_planning_jobs_done_with_a_plan_is_no_answer(self):
        self.job("fix-b", "planning")
        self.planned("fix-b")
        self.pm_job("fix-b", 1, REPORT("done", 1))
        self.fake({"agent get": [AGENT("working")]})
        self.assertTrue(oke.check_pm_once("pm-toy", "pm-toy").startswith("report done fix-b"))
        self.assertFalse(oke.load_state()["jobs"]["fix-b"].get("answer"))

    def test_a_job_added_later_is_seen(self):
        self.fake({"agent get": [AGENT("working")]})
        self.assertIsNone(oke.check_pm_once("pm-toy", "pm-toy"))
        self.job("fix-b", "planning")
        self.pm_job("fix-b", 1, REPORT("question", 1))
        self.assertEqual(oke.check_pm_once("pm-toy", "pm-toy"), "report question fix-b")

    def test_the_oldest_report_comes_first(self):
        self.job("fix-b", "planning")
        self.planned("fix-b")
        old = self.pm_job("fix-b", 1, REPORT("done", 1))
        self.pm_job("fix-a", 1, REPORT("done", 1))
        os.utime(os.path.join(old, "report.md"), (1, 1))
        self.fake({"agent get": [AGENT("working")]})
        self.assertTrue(self.wait().startswith("report done fix-b"))

    def test_an_idle_pm_owing_a_report_is_named_to_the_orchestrator(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        self.assertEqual(self.wait(), "idle_no_report fix-a")  # OKe tells; the orchestrator asks the PM
        self.assertEqual(self.wait(), "idle_no_report again fix-a")

    def test_a_pm_idle_only_between_two_turns_owes_nothing_yet(self):
        # seen live: herdr shows `done` between a PM's turns, and the next message woke it again
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        oke.NO_REPORT_AFTER = 60
        self.assertIsNone(self.wait())
        oke.NO_REPORT_AFTER = 0
        self.assertEqual(self.wait(), "idle_no_report fix-a")

    def test_a_job_whose_subagent_runs_owes_nothing(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        state = oke.load_state()
        state["jobs"]["fix-a"]["subagents"] = {"a1": {"type": "oke:worker", "at": time.time()}}
        oke.save_state(state)
        self.assertIsNone(self.wait())  # its end wakes the PM
        state["jobs"]["fix-a"]["subagents"]["a1"]["ended"] = 2
        oke.save_state(state)
        self.assertEqual(self.wait(), "idle_no_report fix-a")

    def test_a_hand_off_is_owed_only_once_the_pm_worked_after_it(self):
        # seen live: `silent` right after `job give`, the message not yet in, a resumed PM still starting
        self.pm_job("fix-a", 3, REPORT("waiting", 2), sent=False)
        oke.record_handed("fix-a")
        oke.UNSTARTED_AFTER = 300
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())  # not started on it yet
        self.fake({"agent get": [AGENT("working"), AGENT("idle")]})
        self.assertEqual(self.wait(), "idle_no_report fix-a")  # it worked after the hand-off, then stopped

    def test_a_pm_busy_with_its_start_has_not_taken_the_hand_off(self):
        # found in review: working on its start prompt (or another job) is not working on the hand-off
        self.pm_job("fix-a", 3, REPORT("waiting", 2), sent=False)
        oke.record_handed("fix-a")
        oke.UNSTARTED_AFTER = 300
        self.fake({"agent get": [AGENT("working"), AGENT("working"), AGENT("idle")]})
        self.assertIsNone(self.wait())  # busy, then idle: the message has not come yet
        self.fake({"agent get": [AGENT("working"), AGENT("idle")]})
        self.assertEqual(self.wait(), "idle_no_report fix-a")  # it came, and the PM stopped again

    def test_a_subagent_whose_end_never_came_counts_for_a_while_only(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        state = oke.load_state()
        state["jobs"]["fix-a"]["subagents"] = {"a1": {"type": "oke:worker", "at": 1}}  # started long ago
        oke.save_state(state)
        self.assertEqual(self.wait(), "idle_no_report fix-a")

    def test_a_hand_off_the_pm_never_takes_is_owed_after_a_while(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2), sent=False)
        oke.record_handed("fix-a")
        state = oke.load_state()
        state["jobs"]["fix-a"]["handed_at"] -= 600  # the message never reached it
        oke.save_state(state)
        oke.UNSTARTED_AFTER = 300
        self.fake({"agent get": [AGENT("idle")]})
        self.assertEqual(self.wait(), "idle_no_report fix-a")

    def test_a_job_without_a_pm_assignment_is_not_owed(self):
        self.job("fix-b", "intake")
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())

    def test_a_seen_final_report_is_not_owed(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        s = oke.load_state()
        s["jobs"]["fix-a"].update(seen="done:2", phase="awaiting_approval")
        oke.save_state(s)
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())

    def test_a_bad_report_names_the_job(self):
        self.pm_job("fix-a", 2, "garbage")
        self.fake({"agent get": [AGENT("idle")]})
        self.assertTrue(self.wait().startswith("bad_report fix-a "))
        self.assertTrue(self.wait().startswith("bad_report again fix-a "))

    def test_the_pm_retry_marker_holds_the_wait(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        oke.write_json_atomic(os.path.join(oke.pm_dir(self.pm), "api-retry.json"), {"attempt": 1, "delay": 30})
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())

    def test_a_pm_at_a_dialog_is_blocked(self):
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("blocked")], "agent read": [{"stdout": "Allow? 1. Yes", "exit": 0}]})
        self.assertEqual(self.wait(), "blocked" + NL + "Allow? 1. Yes")

    def test_a_report_written_while_the_pm_read_blocked_comes_first(self):
        # a PM reads blocked, then writes its report meanwhile
        folder = self.pm_job("fix-a", 2, REPORT("waiting", 2))
        original = oke.look_at

        def blocked_then_report(*a, **kw):
            self.put(os.path.join(folder, "report.md"), REPORT("done", 2))
            return "blocked" + NL + "Allow? 1. Yes"
        oke.look_at = blocked_then_report
        try:
            self.assertTrue(oke.check_pm_once("pm-toy", "pm-toy").startswith("report done fix-a"))
        finally:
            oke.look_at = original

    def test_a_job_whose_message_is_not_sent_yet_is_not_owed(self):
        # the orchestrator writes the assignment, then sets the phase, then maybe starts the PM
        # the PM, and only then sends: that gap is no "idle, no report"
        self.pm_job("fix-a", 3, REPORT("waiting", 2), sent=False)
        self.fake({"agent get": [AGENT("idle")]})
        self.assertIsNone(self.wait())

    def test_a_hand_off_marks_its_seq_as_sent(self):
        self.pm_job("fix-a", 3, sent=False)
        self.fake({})
        self.assertEqual(oke.record_handed("fix-a"), 0)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["sent_seq"], 3)
        # the job's assignment carries the wikis' snapshot as it was handed over
        with io.open(os.path.join(oke.pm_job_dir("fix-a"), "assignment.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("## Memory snapshot", text)
        self.assertEqual(oke.read_header(os.path.join(oke.pm_job_dir("fix-a"), "assignment.md"))["seq"], 3)

    def test_a_blocked_report_after_a_question_at_the_same_seq_comes_through(self):
        folder = self.pm_job("fix-a", 2, REPORT("question", 2))
        self.fake({"agent get": [AGENT("working")]})
        self.assertEqual(self.wait(), "report question fix-a")
        self.put(os.path.join(folder, "report.md"), REPORT("blocked", 2))
        self.assertEqual(self.wait(), "report blocked fix-a")

    def test_a_pm_with_open_jobs_is_watched(self):
        # the orchestrator's mod waits on each PM `tick` lists
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.assertEqual(oke.watched_pms(oke.load_state()), ["pm-toy"])
        self.advance("fix-a", "done")
        self.assertEqual(oke.watched_pms(oke.load_state()), [])

    def test_a_wait_with_a_time_limit_says_still_when_nothing_came(self):
        self.pm_job("fix-a", 2, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("working")]})
        self.assertEqual(oke.wait_loop("pm-toy", None, None, poll=0, max_polls=50, jobs_key="pm-toy",
                                       max_seconds=0), "still")

    def test_a_job_still_silent_is_reported_again_then_left(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        self.assertEqual(self.wait(), "idle_no_report fix-a")
        self.assertEqual(self.wait(), "idle_no_report again fix-a")
        self.assertIsNone(self.wait(8))  # the user was told; no endless wake-ups

    def test_two_waits_at_once_return_a_report_only_once(self):
        self.pm_job("fix-a", 2, REPORT("done", 2))
        self.fake({"agent get": [AGENT("working")]})
        original = oke.load_state

        def other_wait_marks_it_meanwhile():
            # the first unlocked read sees the report fresh; the other wait then marks it
            s = original()
            if not calls:
                calls.append(1)
                marked = original()
                marked["jobs"]["fix-a"]["seen"] = "done:2"
                oke.save_state(marked)
            return s
        calls = []
        oke.load_state = other_wait_marks_it_meanwhile
        try:
            self.assertIsNone(oke.check_pm_once("pm-toy", "pm-toy"))
        finally:
            oke.load_state = original

    def test_a_new_hand_off_for_the_job_clears_the_warnings(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        self.wait()
        self.wait()
        self.pm_job("fix-a", 4, REPORT("waiting", 2), sent=False)
        oke.record_handed("fix-a")
        self.assertEqual(self.wait(), "idle_no_report fix-a")  # counted from one again
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["warned"][0], 4)

    def test_a_pm_without_open_jobs_ends_the_wait(self):
        self.advance("fix-a", "done")
        self.fake({"agent get": [AGENT("idle")]})
        self.assertEqual(self.wait(), "no_jobs")

    def test_cli_needs_jobs_and_a_pm(self):
        self.fake({})
        self.assertEqual(self.cli("wait", "pm-toy"), 1)
        self.assertIn("--jobs", self.err)
        self.assertEqual(self.cli("wait", "fix-a-w1", "--jobs"), 1)

class TestPmFolderUsers(AgentBase):
    pm_job = S3Base.pm_job
    put = S3Base.put

    def setUp(self):
        # AgentBase's PM, without its children: a PM has no worker panes
        SpawnBase.setUp(self)
        os.environ["HERDR_ENV"] = "1"
        self.key = oke.repo_key(self.repo)
        self.job("fix-a", "working")
        s = oke.load_state()
        put_pm(s, self.key, {"agent": "pm-toy", "pane": "w1:p3", "session": "s-pm", "seq": 1})
        s["orchestrator"] = {"pane": "w7:p1", "session": "s-o", "cwd": self.repo}
        oke.save_state(s)
        os.makedirs(oke.pm_dir(self.pm))
        self.write_pm_assignment()

    def give_up(self):
        self.fake({"agent list": [J({"agents": [AG("pm-toy", pane="w1:p3", session="s-pm")]})]})
        self.assertEqual(self.cli("api-retry", "--pane", "w1:p3", "--attempt", "1",
                                  "--error", "billing_error"), 0)

    def test_a_pm_give_up_fails_only_the_jobs_owing_a_report(self):
        self.job("fix-b", "working")
        owing = self.pm_job("fix-a", 3, REPORT("waiting", 2))
        answered = self.pm_job("fix-b", 1, REPORT("done", 1))
        self.give_up()
        self.assertEqual(oke.read_header(os.path.join(owing, "report.md")), {"type": "failed", "seq": 3})
        self.assertEqual(oke.read_header(os.path.join(answered, "report.md"))["type"], "done")

    def test_status_gives_each_job_its_pm_seq_and_folder(self):
        self.pm_job("fix-a", 4)
        self.fake({"agent list": [J({"agents": []})], "agent start --help": [OK], "agent prompt --help": [OK],
                   "agent wait --help": [OK], "agent read --help": [OK], "agent send-keys --help": [OK],
                   "pane split --help": [OK], "tab create --help": [OK]})
        self.assertEqual(self.cli("status"), 0)
        out = json.loads(self.out)
        self.assertEqual(out["jobs"]["fix-a"]["pm_seq"], 4)
        self.assertTrue(out["jobs"]["fix-a"]["pm_job_dir"].endswith("/jobs/fix-a/pm"))
        self.assertNotIn("seq", out["pms"][self.pm])


class TestPendingUnsent(InboxBase):
    def test_an_assignment_written_but_not_sent_is_pending(self):
        # the orchestrator was compacted between writing seq 3 and oke send --job
        self.pm_job("fix-a", 3, REPORT("waiting", 2), sent=False)
        self.fake({})
        self.cli("pending")
        items = json.loads(self.out)["items"]
        self.assertEqual([(i["job"], i["kind"]) for i in items], [("fix-a", "unsent")])

    def test_a_report_of_unknown_type_after_two_warnings_is_pending(self):
        self.pm_job("fix-a", 3, REPORT("progress", 3))
        self.fake({"agent get": [AGENT("idle")]})
        oke.wait_loop("pm-toy", None, None, poll=0, max_polls=5, jobs_key="pm-toy")
        oke.wait_loop("pm-toy", None, None, poll=0, max_polls=5, jobs_key="pm-toy")
        self.cli("pending")
        items = json.loads(self.out)["items"]
        self.assertEqual([(i["job"], i["kind"]) for i in items], [("fix-a", "silent")])

    def test_a_silent_job_after_two_warnings_is_pending(self):
        self.pm_job("fix-a", 3, REPORT("waiting", 2))
        self.fake({"agent get": [AGENT("idle")]})
        oke.wait_loop("pm-toy", None, None, poll=0, max_polls=5, jobs_key="pm-toy")
        oke.wait_loop("pm-toy", None, None, poll=0, max_polls=5, jobs_key="pm-toy")
        self.cli("pending")
        items = json.loads(self.out)["items"]
        self.assertEqual([(i["job"], i["kind"]) for i in items], [("fix-a", "silent")])


class TestPending(S3Base):
    def pending(self):
        self.fake({})
        self.assertEqual(self.cli("pending"), 0)
        return json.loads(self.out)["items"]

    def at(self, job, t):
        s = oke.load_state()
        s["jobs"][job]["phase_at"] = t
        oke.save_state(s)

    def test_order_is_rank_then_time(self):
        self.job("q", "working")
        self.pm_job("q", 2, REPORT("question", 2))
        self.job("d", "planning")
        self.pm_job("d", 1, REPORT("done", 1))
        self.assertEqual(self.cli("job", "new", "w", "--repo", self.repo), 0)
        with open(os.path.join(oke.oke_home(), "jobs", "w", "plan.md"), "w") as f:
            f.write("job: w\n---\n## Workspace\nnew worktree (branch oke/w)\n")  # q works in the checkout itself
        self.advance("w", "working")
        self.pm_job("w", 1, REPORT("waiting", 1))
        items = self.pending()
        self.assertEqual([(i["job"], i["kind"]) for i in items],
                         [("d", "report_done"), ("q", "question")])

    def test_a_report_of_an_old_seq_is_not_pending(self):
        self.job("q", "working")
        self.pm_job("q", 3, REPORT("question", 2))
        self.assertEqual(self.pending(), [])

    def test_done_and_failed_jobs_are_left_out(self):
        self.job("x", "done")
        self.pm_job("x", 1, REPORT("question", 1))
        self.assertEqual(self.pending(), [])


if __name__ == "__main__":
    unittest.main()
