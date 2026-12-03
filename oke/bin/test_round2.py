# -*- coding: utf-8 -*-
"""Fewer model turns, round 2: steps OKe now takes in code so the PM and the orchestrator wake less."""
import io
import json
import os
import unittest

from test_fewer_turns import FewerTurnsBase
from test_oke import SpawnBase, spawn_ok
from test_slice3 import REPORT
from test_flow import FlowWait
from test_oke import AGENT
import oke

# the e2e's real answers (div-valueerror), as the mod saves them
WORK_DONE = u"""type: done
---
## Summary
`div(a, 0)` now raises `ValueError("division by zero")`. Uncommitted.
- `a.txt`: says hello

## Check output
`python -m pytest -q`

3 passed in 0.03s
exit code: 0

## Questions
none

## wiki
none
"""

REVIEW_PASS = u"""type: done
seq: {seq}
---
verdict: pass
## Check command
`python -m pytest -q`: passed (exit 0). Output: `3 passed in 0.03s`.
## Acceptance criteria
- 1: VERIFIED — a.txt says hello.
## Summary
The change is the one line, as planned.
## Findings
{findings}
## wiki
none
"""


class CodeDoneBase(FewerTurnsBase):
    """Job fix-a works in place in the test repository: its work subagent changed a.txt and answered done,
    the PM started the review (its report waits on it), and the reviewer answered."""

    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.plan("fix-a")
        self.pm_job("fix-a", 2, u"type: waiting\nseq: 2\non: review subagent a4c096ed8f941cf36\n---\n## Summary\nw\n")
        self.put(os.path.join(self.repo, "a.txt"), u"hello\n")
        self.worked()

    def worked(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"), WORK_DONE)


class TestReviewerFromPrompt(CodeDoneBase):
    """The PM's mod sets a review up from the PM's Agent prompt (`job reviewer --prompt -`)."""

    def from_prompt(self, text):
        was = oke.stdin_text
        oke.stdin_text = lambda: text
        try:
            code = self.cli("job", "reviewer", "fix-a", "--prompt", "-")
        finally:
            oke.stdin_text = was
        return code

    def assignment(self):
        with io.open(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md"), encoding="utf-8") as f:
            return f.read()

    def test_the_files_line_names_the_jobs_change(self):
        self.assertEqual(self.from_prompt(u"Review job fix-a.\nFiles: `a.txt`, b.txt\nAnswer in Korean."), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertTrue(out["prompt"].startswith(u"Review: "), out)
        self.assertIn(u"diff HEAD -- a.txt b.txt", self.assignment())
        self.assertIn(u"## Earlier findings\nnone", self.assignment())

    def test_a_name_with_a_space_in_backticks_or_quotes_is_one_file(self):
        self.assertEqual(oke.review_prompt_parts(u"Review job fix-a.\nFiles: `my notes.txt`, \"a, b.txt\" c.txt\n")[0],
                         [u"my notes.txt", u"a, b.txt", u"c.txt"])
        self.put(os.path.join(self.repo, "my notes.txt"), u"n\n")
        self.assertEqual(self.from_prompt(u"Review job fix-a.\nFiles: a.txt `my notes.txt`"), 0, self.err)
        self.assertIn(u"diff HEAD -- a.txt 'my notes.txt'", self.assignment())

    def test_earlier_findings_go_into_the_assignment(self):
        self.assertEqual(self.from_prompt(u"Review job fix-a.\nFiles: a.txt\nEarlier findings:\n"
                                          u"- [important] a.txt:1 wrong word: fixed, now hello\n"), 0, self.err)
        self.assertIn(u"## Earlier findings\n- [important] a.txt:1 wrong word: fixed, now hello", self.assignment())

    def test_an_in_place_job_without_files_is_refused_with_how_to_name_them(self):
        self.assertEqual(self.from_prompt(u"Review job fix-a."), 1)
        self.assertIn(u"Files:", self.err)

class TestPmStart(SpawnBase):
    """A PM starts with its skill and standing assignment in its system prompt, and its first job in its first
    prompt: no Skill call, no Read of the assignment, no turn to set up."""

    def started(self, mail=()):
        self.assignment("pm-toy", "pm")  # the PM OKe knows
        a = oke.write_pm_assignment(oke.load_state(), "pm-toy")  # its standing assignment, in its folder
        for text in mail:
            oke.queue_mail("pm-toy", "orchestrator", text)
        self.fake(spawn_ok())
        self.assertEqual(self.cli("spawn", a, "--pane", "w1:p9"), 0, self.err)
        return a, self.argv_of("agent", "start")[0], self.argv_of("agent", "prompt")[0][3]

    def test_the_skill_and_standing_assignment_are_in_the_system_prompt(self):
        a, start, prompt = self.started()
        path = start[start.index("--append-system-prompt-file") + 1]
        with io.open(oke.native_path(path), encoding="utf-8") as f:
            system = f.read()
        self.assertIn(u"# OKe PM", system)  # the skill, without its frontmatter
        self.assertNotIn(u"name: pm", system.split(u"# OKe PM")[0])
        self.assertNotIn(u"${CLAUDE_PLUGIN_ROOT}", system)
        self.assertIn(oke.plugin_root().replace("\\", "/") + u"/bin/oke.py", system)
        self.assertIn(u"agent: pm-toy", system)  # the standing assignment
        self.assertNotIn(u"Call the Skill tool", prompt)
        self.assertIn(a.replace("\\", "/"), prompt)  # the mod reads the PM's role and folder from it

    def test_the_first_job_rides_in_the_first_prompt(self):
        message = u"Job fix-a: assignment updated (seq 1). Re-read C:/oke/jobs/fix-a/pm/assignment.md."
        _, _, prompt = self.started([message])
        self.assertIn(u"OKe inbox: orchestrator: " + message, prompt)
        self.assertEqual(oke.inbox_messages("pm-toy"), [])  # delivered: no second turn for it


class TestFirstJobBeforeTheStart(FewerTurnsBase):
    def test_a_never_started_pms_first_job_is_queued_before_it_starts(self):
        state = oke.load_state()
        state["pms"]["pm-toy"]["pm"] = {}  # never started
        oke.save_state(state)
        seen = []

        def start(pm):
            seen.append([t for _, t in oke.inbox_messages(pm)])
            state = oke.load_state()
            state["pms"][pm]["pm"] = {"agent": pm, "pane": "w1:p9", "session": "s-2"}
            oke.save_state(state)
            return "spawned"
        oke.pm_running = start
        self.job("fix-b", "intake")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        self.assertEqual(len(seen), 1)
        self.assertTrue(any(u"Job fix-b: assignment updated (seq 1)" in t for t in seen[0]), seen)
        self.assertEqual(json.loads(self.out.strip().splitlines()[-1])["pm_started"], "spawned")


class TestIntakeInThePlanMessage(FewerTurnsBase):
    """A plan's message holds the job's intake, path and size guess: the PM reads no file for them."""

    def plan_mail(self, words):
        self.job("fix-b", "intake")
        self.put(os.path.join(self.home, "jobs", "fix-b", "intake.md"),
                 u"job: fix-b\n---\n## User's words\n%s\n\n## Interview\nnone: the user said not to ask\n" % words)
        s = oke.load_state()
        s["jobs"]["fix-b"].update({"path": self.repo})
        oke.save_state(s)
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        return [t for t in self.texts("pm-toy") if "assignment updated" in t][-1]

    def test_a_short_intake_rides_in_the_message(self):
        mail = self.plan_mail(u"div(a, 0) raises ValueError \ub300\uc2e0")
        self.assertIn(u"Its intake: ## User's words; div(a, 0) raises ValueError \ub300\uc2e0", mail)
        self.assertIn(u"none: the user said not to ask", mail)
        self.assertIn(u"path: %s" % self.repo.replace("\\", "/"), mail)
        self.assertNotIn(u"size_hint", mail)
        # delivered by the mod, the files below it do not bring the intake twice
        full = oke.with_files(mail.split(": ", 1)[1])
        self.assertEqual(full.count(u"none: the user said not to ask"), 1, full)

    def test_a_long_intake_stays_in_its_file(self):
        mail = self.plan_mail(u"change the parser " * 200)
        self.assertNotIn(u"change the parser", mail)
        self.assertIn(u"Its intake is long: read %s/jobs/fix-b/intake.md" % self.home.replace("\\", "/"), mail)
        self.assertNotIn(u"size_hint", mail)


class TestStalled(CodeDoneBase):
    """A PM whose report waits on a subagent that has ended: seen live, a review subagent the mod started itself
    ended, its answer reached no one, and the PM waited ten minutes. Its mod wakes it, the orchestrator's wait
    tells it, and `pending` shows it."""

    def setUp(self):
        CodeDoneBase.setUp(self)
        self.pm_job("fix-a", 2, u"type: waiting\nseq: 2\non: review subagent r1\n---\n## Summary\nw\n")
        target = os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md")
        self.assertEqual(self.cli("job", "subagent", "fix-a", "r1", "--type", "oke:reviewer", "--target",
                                  target), 0, self.err)

    def ended(self, ago):
        self.assertEqual(self.cli("job", "subagent", "fix-a", "r1", "--ended"), 0, self.err)
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["subagents"]["r1"]["ended"] -= ago
            oke.save_state(st)
        report = os.path.join(oke.pm_job_dir("fix-a"), "report.md")
        os.utime(report, (os.path.getmtime(report) - ago, os.path.getmtime(report) - ago))

    def stalled(self):
        return oke.stalled_jobs(oke.load_state(), "pm-toy")

    def test_a_running_subagent_is_no_stall(self):
        self.assertEqual(self.stalled(), [])

    def test_an_ended_one_is_named_with_its_answer(self):
        self.ended(100)
        [s] = self.stalled()
        self.assertEqual((s["job"], s["id"], s["on"]), ("fix-a", "r1", "review subagent r1"))
        self.assertGreaterEqual(s["ended_ago"], 100)
        self.assertIsNone(s["answer"])  # no answer OKe could save
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"), REVIEW_PASS.format(
            seq=1, findings=u"none"))
        self.assertTrue(self.stalled()[0]["answer"].endswith("fix-a-rv/report.md"))
        self.assertEqual(oke.stalled_jobs(oke.load_state(), "pm-toy", oke.STALL_WAKE + 100), [])

    def test_an_id_oke_never_saw_with_nothing_running_is_a_stall(self):
        self.pm_job("fix-a", 2, u"type: waiting\nseq: 2\non: review subagent zz9\n---\n## Summary\nw\n")
        self.assertEqual(self.stalled(), [])  # r1 still runs
        self.ended(0)
        self.assertEqual(self.stalled()[0]["id"], "zz9")

    def test_the_wait_tells_the_pm_and_pending_shows_it(self):
        self.ended(oke.STALL_PENDING + 10)
        self.assertTrue(oke.nudge("pm-toy", "stalled fix-a r1"))
        [(_, mail)] = oke.inbox_messages("pm-toy")
        self.assertIn(u"Job fix-a: your report waits on review subagent r1, which ended", mail)
        item = oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"])
        self.assertEqual(item["kind"], "stalled")
        self.assertIn(u"kind: answer", item["text"])

    def test_a_report_that_moved_on_is_no_stall(self):
        self.ended(500)
        self.pm_job("fix-a", 2, u"type: waiting\nseq: 2\non: work subagent w2\n---\n## Summary\nw\n")
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w2", "--type", "oke:worker"), 0, self.err)
        self.assertEqual(self.stalled(), [])
        self.assertNotEqual((oke.pending_item("fix-a", oke.load_state()["jobs"]["fix-a"]) or {}).get("kind"),
                            "stalled")


class TestFinishedByCode(FlowWait):
    """A PM's done report that `job finish` takes: OKe finishes the job, and the orchestrator only tells
    the user."""

    def test_an_answer_is_finished_too(self):
        s = oke.load_state()
        s["jobs"]["fix-a"].update({"phase": "intake", "answer": True})
        oke.save_state(s)
        self.pm_job("fix-a", 1, "type: done\nseq: 1\n---\n## Summary\nthe sign is computed in calc.py\n")
        self.fake({"agent get": [AGENT("idle")]})
        out = self.wait()
        self.assertTrue(out.startswith("finished fix-a (an answer"), out)
        self.assertIn("calc.py", out)
        self.assertNotIn("fix-a", oke.load_state()["jobs"])


if __name__ == "__main__":
    unittest.main()

