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


class TestFreshPmWakesItsOtherJobs(FewerTurnsBase):
    def test_a_respawned_pm_is_told_to_continue_each_other_open_job(self):
        self.job("fix-b", "working")
        self.job("fix-c", "working")
        for name in ("fix-b", "fix-c"):
            self.put(os.path.join(self.home, "jobs", name, "pm", "assignment.md"),
                     "agent: pm-toy\nrole: pm\njob: %s\nseq: 1\n---\n" % name)
            self.put(os.path.join(self.home, "jobs", name, "pm", "report.md"),
                     "type: waiting\nseq: 1\non: subagent fix-b-w1\n---\n" if name == "fix-b"
                     else "type: done\nseq: 1\n---\nx\n")
            s = oke.load_state()
            s["jobs"][name]["sent_seq"] = 1
            oke.save_state(s)
        oke.pm_running = lambda pm: "spawned"
        self.job("fix-d", "intake")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-d", "plan"]), 0, self.err)
        texts = self.texts("pm-toy")
        self.assertIn("oke: Job fix-b: continue", texts)
        self.assertNotIn("oke: Job fix-c: continue", texts)  # it reported done already

    def test_a_waiting_report_on_subagents_that_are_gone_is_not_a_valid_report(self):
        header = {"type": "waiting", "on": "subagent"}
        job = {"subagents": {"w1": {"gone": True}}}
        self.assertTrue(oke.stale_waiting(job, header))
        job["subagents"]["w2"] = {"type": "oke:worker"}
        self.assertFalse(oke.stale_waiting(job, header))
        self.assertFalse(oke.stale_waiting({}, header))  # unrecorded subagents: cannot tell


class TestIdlePmWithMail(FewerTurnsBase):
    def test_a_herdr_pm_with_mail_is_left_to_its_mod_and_a_bg_pm_is_delivered_by_the_caller(self):
        import runtime_bg
        oke.queue_mail("pm-toy", "orchestrator", "hello")

        class Idle(object):
            def agent(self, name):
                return {"agent_status": "idle"}
        was = oke.runtime
        self.addCleanup(setattr, oke, "runtime", was)
        oke.runtime = lambda: Idle()
        self.assertIsNone(oke.look_at("pm-toy", oke.pm_dir("pm-toy")))
        bg = object.__new__(runtime_bg.BgRuntime)
        bg.agent = lambda name: {"agent_status": "idle"}
        oke.runtime = lambda: bg
        self.assertEqual(oke.look_at("pm-toy", oke.pm_dir("pm-toy")), "?deliver")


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

