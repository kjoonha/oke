# -*- coding: utf-8 -*-
"""Steps OKe takes in code so the PM and the orchestrator wake less (fewer model turns)."""
import io
import json
import os
import unittest

from test_fewer_turns import FewerTurnsBase
from test_oke import SpawnBase, spawn_ok
from test_flow import FlowWait
from test_oke import AGENT
import team as oke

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


class TestPmStart(SpawnBase):
    """A job PM starts with its skill and its role's standing assignment in its system prompt, and its job's
    assignment named in its first prompt: no Skill call, no Read of the standing assignment, no turn to set up."""

    def started(self):
        job = self.assignment("pm-toy", "pm")  # a job OKe knows; its PM session takes its name
        self.fake(spawn_ok())
        self.assertEqual(self.cli("spawn", job, "--pane", "w1:p9"), 0, self.err)
        a = os.path.join(oke.pm_job_dir(job), "assignment.md")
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
        self.assertIn(u"agent: %s" % oke.repo_key(self.repo), system)  # its role's standing assignment
        self.assertIn(u"You are the PM of job pm-toy", system)
        self.assertNotIn(u"Call the Skill tool", prompt)
        # the mod reads the job PM's folder from it
        self.assertIn(u"Your job's assignment is %s" % a.replace("\\", "/"), prompt)


class TestFirstJobBeforeTheStart(FewerTurnsBase):
    def test_the_first_give_starts_the_job_pm_then_the_orchestrator_sends_it_the_job(self):
        def start(job, fresh=False):
            state = oke.load_state()
            state["jobs"][job]["session"] = {"agent": job, "pane": "w1:p9", "session": "s-2"}
            oke.save_state(state)
            return "spawned"
        oke.job_pm_running = start
        self.job("fix-b", "intake")
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertEqual((out["pm_started"], out["pm_agent"]), ("spawned", "fix-b"))
        # started first, then the orchestrator sends it the job itself, by the job's name
        self.assertTrue(out["tell"].startswith(u"SendMessage fix-b: Job fix-b: assignment updated (seq 1)"), out)
        self.assertNotIn("for each of", out["tell"])  # its other jobs have PMs of their own


class TestIntakeInThePlanMessage(FewerTurnsBase):
    """A plan's message holds the job's intake, path and size guess: the PM reads no file for them."""

    def learned(self, *roles, **kw):
        s = oke.load_state()
        for role in roles + tuple(kw.get("empty", ())):
            s["pms"].setdefault(role, {"places": []})
        oke.save_state(s)
        for role in roles:
            self.put(os.path.join(oke.pm_wiki_path(role), "memory.md"), u"- %s knows a thing\n" % role)

    def plan_mail(self, words, header=u""):
        self.job("fix-b", "intake")
        self.put(os.path.join(self.home, "jobs", "fix-b", "intake.md"),
                 u"job: fix-b\n%s---\n## User's words\n%s\n\n## Interview\nnone: the user said not to ask\n"
                 % (header, words))
        s = oke.load_state()
        s["jobs"]["fix-b"].update({"path": self.repo})
        oke.save_state(s)
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        return [t for t in self.texts("fix-b") if "assignment updated" in t][-1]

    def test_a_short_intake_rides_in_the_message(self):
        mail = self.plan_mail(u"div(a, 0) raises ValueError \ub300\uc2e0")
        self.assertIn(u"Its intake: ## User's words; div(a, 0) raises ValueError \ub300\uc2e0", mail)
        self.assertIn(u"none: the user said not to ask", mail)
        self.assertIn(u"path: %s" % self.repo.replace("\\", "/"), mail)
        self.assertNotIn(u"size_hint", mail)

    def test_the_pms_to_consult_ride_in_the_message(self):
        self.learned("web", "docs")
        mail = self.plan_mail(u"show the new field", header=u"consult: web, docs\n")
        self.assertIn(u"Consult PMs: web (wiki: %s), docs (wiki: %s) (read their wikis, never write them)."
                      % (oke.pm_wiki_path("web").replace("\\", "/"), oke.pm_wiki_path("docs").replace("\\", "/")),
                      mail)

    def test_no_pms_to_consult_says_nothing(self):
        self.assertNotIn(u"Consult PMs", self.plan_mail(u"show it", header=u"consult: none\n"))

    def test_a_role_that_learned_nothing_is_said_not_consulted(self):
        # an intake edited after `job new` may still name one
        self.learned("web", empty=["docs"])
        mail = self.plan_mail(u"show the new field", header=u"consult: web, docs, nobody\n")
        self.assertIn(u"Consult PMs: web (wiki: ", mail)
        self.assertNotIn(u"docs (wiki: ", mail)
        self.assertIn(u"Not consulted, it learned nothing yet: docs.", mail)
        self.assertIn(u"Not consulted, no such role: nobody.", mail)

    def test_a_long_intake_still_names_the_pms_to_consult(self):
        self.learned("web")
        self.assertIn(u"Consult PMs: web (wiki: ", self.plan_mail(u"change the parser " * 200, header=u"consult: web\n"))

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

