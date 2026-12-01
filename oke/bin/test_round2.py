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

## Questions
none

## Learned
{learned}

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
## Learned
none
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
        self.assertEqual(self.cli("job", "workbase", "fix-a"), 0, self.err)  # the mod, as the work subagent starts
        self.put(os.path.join(self.repo, "a.txt"), u"hello\n")
        self.worked()

    def worked(self, learned=u"none"):
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"), WORK_DONE.format(learned=learned))

    def reviewed(self, findings=u"none", verdict=None):
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 0, self.err)
        self.assertEqual(self.cli("job", "review", "fix-a"), 0, self.err)  # the mod, as the reviewer starts
        text = REVIEW_PASS.format(seq=1, findings=findings)
        if verdict:
            text = text.replace(u"verdict: pass", u"verdict: %s" % verdict)
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"), text)
        self.assertEqual(self.cli("job", "reviewed", "fix-a"), 0, self.err)
        return json.loads(self.out.strip().splitlines()[-1])


class TestReviewedByCode(CodeDoneBase):
    def test_a_passing_review_is_reported_done_by_oke(self):
        out = self.reviewed(u"- [suggest] a.txt:1 add a newline\n- [pre-existing] b.txt:3 old typo")
        self.assertTrue(out["done"], out)
        header, body = self.report_of("fix-a")
        self.assertEqual((header["type"], header["seq"]), ("done", 2))
        self.assertIn(u"ValueError", oke.text_section(body, u"Summary"))
        self.assertIn(u"passed in round 1", body)
        self.assertIn(u"3 passed", oke.text_section(body, u"Check output"))
        self.assertIn(u"1: VERIFIED", oke.text_section(body, u"Acceptance criteria"))
        findings = oke.text_section(body, u"Findings")
        self.assertIn(u"[suggest] a.txt:1", findings)
        self.assertIn(u"[pre-existing] b.txt:3", findings)
        where = oke.text_section(body, u"Where the changes are")
        self.assertIn(self.repo.replace("\\", "/").lower(), where.lower())
        self.assertIn(u"a.txt", where)
        self.assertIn(u"uncommitted", where)
        self.assertEqual(oke.report_problem(os.path.join(oke.pm_job_dir("fix-a"), "report.md"),
                                            header), None)

    def test_a_review_with_changes_leaves_the_job_to_its_pm(self):
        out = self.reviewed(u"- [important] a.txt:1 wrong word", verdict=u"changes")
        self.assertFalse(out["done"])
        self.assertEqual(self.report_of("fix-a")[0]["type"], "waiting")

    def test_an_important_finding_under_a_pass_leaves_the_job_to_its_pm(self):
        self.assertFalse(self.reviewed(u"- [important] a.txt:1 wrong word")["done"])

    def test_a_commit_the_user_asked_for_leaves_the_job_to_its_pm(self):
        intake = os.path.join(self.home, "jobs", "fix-a", "intake.md")
        self.put(intake, u"job: fix-a\n---\n## User's words\nfix a.txt and commit it\n")
        out = self.reviewed()
        self.assertFalse(out["done"])
        self.assertIn("commit", out["why"])

    def test_a_commit_asked_for_later_leaves_the_job_to_its_pm(self):
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-a", "answer", "--text", u"커밋해줘"]),
                         0, self.err)
        self.pm_job("fix-a", 3, u"type: waiting\nseq: 3\non: review subagent a1\n---\n")
        self.assertFalse(self.reviewed()["done"])

    def test_a_pm_that_does_not_wait_on_the_review_keeps_its_report(self):
        self.pm_job("fix-a", 2, REPORT("question", 2))
        self.assertFalse(self.reviewed()["done"])
        self.assertEqual(self.report_of("fix-a")[0]["type"], "question")

    def test_a_job_that_changed_nothing_is_its_pms(self):
        os.remove(os.path.join(self.repo, "a.txt"))
        out = self.reviewed()
        self.assertFalse(out["done"])
        self.assertIn("changed no file", out["why"])

    def test_files_changed_after_the_review_leave_the_job_to_its_pm(self):
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 0, self.err)
        self.assertEqual(self.cli("job", "review", "fix-a"), 0, self.err)
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"),
                 REVIEW_PASS.format(seq=1, findings=u"none"))
        self.put(os.path.join(self.repo, "a.txt"), u"hello again\n")
        self.assertEqual(self.cli("job", "reviewed", "fix-a"), 0, self.err)
        self.assertFalse(json.loads(self.out.strip().splitlines()[-1])["done"])


class TestLearn(CodeDoneBase):
    """`job learn`: the PM's mod asks whether a finished job holds anything for the PM's wiki."""

    def learn(self):
        self.assertEqual(self.cli("job", "learn", "fix-a"), 0, self.err)
        return json.loads(self.out.strip().splitlines()[-1])

    def test_a_job_with_nothing_learned_starts_no_learning_fork(self):
        self.assertTrue(self.reviewed()["done"])
        out = self.learn()
        self.assertFalse(out["learn"], out)

    def test_a_learned_line_starts_the_learning_fork_once(self):
        self.worked(learned=u"- the tests run with `python -m pytest -q`")
        self.assertTrue(self.reviewed()["done"])
        out = self.learn()
        self.assertTrue(out["learn"], out)
        self.assertTrue(out["prompt"].startswith(u"Learn from job fix-a."), out["prompt"])
        self.assertIn(u"wiki.md", out["prompt"])
        self.assertNotIn(u"${CLAUDE_PLUGIN_ROOT}", out["prompt"])
        self.assertFalse(self.learn()["learn"])  # one learning fork per job

    def test_a_page_marked_wrong_starts_the_learning_fork(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"), WORK_DONE.format(
            learned=u"none").replace(u"## wiki\nnone", u"## wiki\n- C:/oke/wiki/pms/k/pages/build.md: wrong: make check"))
        self.assertTrue(self.reviewed()["done"])
        self.assertTrue(self.learn()["learn"])

    def test_learned_shared_in_the_pms_report_counts(self):
        self.pm_job("fix-a", 2, u"type: done\nseq: 2\n---\n## Summary\nok\n## Learned\nnone\n"
                                u"## Learned (shared)\n- the user wants Korean commit messages\n")
        self.assertTrue(self.learn()["learn"])

    def test_a_plans_done_report_is_no_finished_job(self):
        self.worked(learned=u"- something")
        self.pm_job("fix-a", 2, u"type: done\nseq: 2\n---\n## Summary\nok\n")
        state = oke.load_state()
        state["jobs"]["fix-a"]["phase"] = "awaiting_approval"
        oke.save_state(state)
        out = self.learn()
        self.assertFalse(out["learn"])
        self.assertIn("not finished", out["why"])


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

    def test_earlier_findings_go_into_the_assignment(self):
        self.assertEqual(self.from_prompt(u"Review job fix-a.\nFiles: a.txt\nEarlier findings:\n"
                                          u"- [important] a.txt:1 wrong word: fixed, now hello\n"), 0, self.err)
        self.assertIn(u"## Earlier findings\n- [important] a.txt:1 wrong word: fixed, now hello", self.assignment())

    def test_an_in_place_job_without_files_is_refused_with_how_to_name_them(self):
        self.assertEqual(self.from_prompt(u"Review job fix-a."), 1)
        self.assertIn(u"Files:", self.err)

    def test_the_round_limit_still_holds(self):
        state = oke.load_state()
        state["jobs"]["fix-a"]["review_rounds"] = 1
        oke.save_state(state)
        self.assertEqual(self.from_prompt(u"Review job fix-a.\nFiles: a.txt"), 0, self.err)
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"),
                 REVIEW_PASS.format(seq=1, findings=u"- [important] a.txt:1 x"))
        self.assertEqual(self.from_prompt(u"Review job fix-a.\nFiles: a.txt"), 1)
        self.assertIn(u"review_cap", self.err)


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


class TestSmallByCode(CodeDoneBase):
    """A small job has no review: its work subagent's done is the job's done, reported by OKe."""

    def setUp(self):
        CodeDoneBase.setUp(self)
        self.pm_job("fix-a", 2, u"type: waiting\nseq: 2\non: work subagent a4c096ed8f941cf36\n---\n## Summary\nw\n")
        self.sized("small")

    def sized(self, size):
        s = oke.load_state()
        s["jobs"]["fix-a"]["size"] = size
        oke.save_state(s)

    def reported(self):
        self.assertEqual(self.cli("job", "reviewed", "fix-a"), 0, self.err)
        return json.loads(self.out.strip().splitlines()[-1])

    def test_its_work_subagents_done_is_reported_done_by_oke(self):
        out = self.reported()
        self.assertTrue(out["done"], out)
        header, body = self.report_of("fix-a")
        self.assertEqual((header["type"], header["seq"]), ("done", 2))
        self.assertIn(u"a small job", oke.text_section(body, u"Summary"))
        self.assertIn(u"3 passed", oke.text_section(body, u"Check output"))
        self.assertIn(u"a.txt", oke.text_section(body, u"Where the changes are"))
        self.assertEqual(oke.report_problem(os.path.join(oke.pm_job_dir("fix-a"), "report.md"), header), None)
        self.assertIsNone(oke.review_block("fix-a"))  # `job finish` takes it with no review

    def test_a_normal_job_still_waits_for_its_review(self):
        self.sized("normal")
        out = self.reported()
        self.assertFalse(out["done"])
        self.assertIsNotNone(oke.review_block("fix-a"))

    def test_a_small_job_with_no_check_command_is_reviewed(self):
        plan = os.path.join(self.home, "jobs", "fix-a", "plan.md")
        with io.open(plan, encoding="utf-8") as f:
            text = f.read()
        text = oke.re.sub(u"## Check command\n[^#]*", u"## Check command\nnone (a text change)\n\n", text)
        self.put(plan, text)
        self.assertEqual(oke.check_spec("fix-a")[0], "none")
        self.assertFalse(self.reported()["done"])

    def test_a_small_job_the_pm_sent_to_review_is_finished_by_its_review(self):
        self.reviewed()  # its PM waits on the work subagent: the review's answer reports nothing
        self.assertIsNotNone(oke.latest_report(os.path.join(self.home, "jobs", "fix-a"), r"-rv\d*$"))
        self.assertFalse(self.reported()["done"])

    def test_a_work_answer_with_no_check_output_goes_to_its_pm(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"),
                 WORK_DONE.format(learned=u"none").replace(u"## Check output", u"## Other"))
        out = self.reported()
        self.assertFalse(out["done"])
        self.assertIn("Check output", out["why"])


class TestWorkFiles(CodeDoneBase):
    """The files an in-place job changed: what git shows changed in its folder since its work started, the
    folder's changes from before left out."""

    def again(self):
        """The folder as the work starts again from now: a.txt counts as from before the job."""
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"].pop("work_base", None)
            oke.save_state(st)
        self.assertEqual(self.cli("job", "workbase", "fix-a"), 0, self.err)

    def files(self):
        return oke.job_files("fix-a", oke.load_state()["jobs"]["fix-a"])

    def test_the_files_changed_since_the_work_started(self):
        self.assertEqual(self.files(), (["a.txt"], None))
        self.again()
        self.put(os.path.join(self.repo, "sub", "c.txt"), u"new\n")
        self.assertEqual(self.files(), (["sub/c.txt"], None))

    def test_the_first_record_stays(self):
        self.put(os.path.join(self.repo, "b.txt"), u"b\n")
        self.assertEqual(self.cli("job", "workbase", "fix-a"), 0, self.err)  # a second work subagent
        self.assertEqual(sorted(self.files()[0]), ["a.txt", "b.txt"])

    def test_a_file_changed_before_the_job_that_changes_again_is_unsure(self):
        self.again()
        self.put(os.path.join(self.repo, "a.txt"), u"hello again\n")
        files, why = self.files()
        self.assertIsNone(files)
        self.assertIn("a.txt", why)

    def test_no_record_no_files(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"].pop("work_base", None)
            oke.save_state(st)
        files, why = self.files()
        self.assertIsNone(files)
        self.assertIn("before the job's work", why)

    def test_a_small_jobs_done_report_names_its_files_not_one_a_name_contains(self):
        # seen in review: the work answer's "data.txt" took in the user's own "a.txt"
        self.again()  # a.txt is the user's
        self.put(os.path.join(self.repo, "data.txt"), u"d\n")
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"),
                 WORK_DONE.format(learned=u"none").replace(u"`a.txt`", u"`data.txt`"))
        self.pm_job("fix-a", 2, u"type: waiting\nseq: 2\non: work subagent a4c\n---\n## Summary\nw\n")
        s = oke.load_state()
        s["jobs"]["fix-a"]["size"] = "small"
        oke.save_state(s)
        self.assertEqual(self.cli("job", "reviewed", "fix-a"), 0, self.err)
        self.assertTrue(json.loads(self.out.strip().splitlines()[-1])["done"])
        where = oke.text_section(self.report_of("fix-a")[1], u"Where the changes are")
        self.assertIn(u"data.txt", where)
        self.assertNotIn(u" a.txt", where)

    def test_a_small_job_whose_files_oke_cannot_tell_goes_to_its_pm(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"].pop("work_base", None)
            st["jobs"]["fix-a"]["size"] = "small"
            oke.save_state(st)
        self.pm_job("fix-a", 2, u"type: waiting\nseq: 2\non: work subagent a4c\n---\n## Summary\nw\n")
        self.assertEqual(self.cli("job", "reviewed", "fix-a"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertFalse(out["done"])
        self.assertIn("before the job's work", out["why"])


class TestReviewByCode(CodeDoneBase):
    """A job that needs its review: as its work subagent answers done, the PM's mod has OKe write the review
    round (`job autoreview`) and starts the review subagent itself, so the PM does not wake for the work answer."""

    def setUp(self):
        CodeDoneBase.setUp(self)
        self.waits_on_work()

    def waits_on_work(self, seq=2):
        self.pm_job("fix-a", seq, u"type: waiting\nseq: %d\non: work subagent a4c096ed8f941cf36\n---\n## Summary\nw\n" % seq)

    def auto(self):
        self.assertEqual(self.cli("job", "autoreview", "fix-a"), 0, self.err)
        return json.loads(self.out.strip().splitlines()[-1])

    def rv_assignment(self):
        with io.open(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md"), encoding="utf-8") as f:
            return f.read()

    def test_the_first_round_is_written_with_the_files_git_shows(self):
        self.put(os.path.join(self.repo, "sub", "new.txt"), u"n\n")
        out = self.auto()
        self.assertTrue(out["review"], out)
        self.assertEqual(out["seq"], 1)
        self.assertEqual(sorted(out["files"]), ["a.txt", "sub/new.txt"])
        path = os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md").replace("\\", "/")
        self.assertTrue(out["prompt"].startswith(u"Review: %s\n\nReview job fix-a.\nFiles: " % path), out["prompt"])
        text = self.rv_assignment()
        self.assertIn(u"seq: 1", text)
        self.assertIn(u"a.txt", text)
        self.assertIn(u"sub/new.txt", text)
        # done needs the files this review saw: recorded as it starts
        self.assertTrue(oke.load_state()["jobs"]["fix-a"].get("review_trees"))

    def test_a_later_round_carries_the_earlier_findings_and_the_work_answer(self):
        self.reviewed(u"- [important] a.txt:1 wrong word", verdict=u"changes")
        self.waits_on_work()
        self.put(os.path.join(self.repo, "a.txt"), u"hello, fixed\n")
        out = self.auto()
        self.assertTrue(out["review"], out)
        self.assertEqual(out["seq"], 2)
        earlier = oke.text_section(oke.report_body(
            os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md")), u"Earlier findings")
        self.assertIn(u"wrong word", earlier)
        self.assertIn(u"ValueError", earlier)  # the work subagent's answer

    def test_a_job_whose_files_oke_cannot_tell_goes_to_its_pm(self):
        self.reset_base()
        self.put(os.path.join(self.repo, "a.txt"), u"hello again\n")
        out = self.auto()
        self.assertFalse(out["review"])
        self.assertIn(u"a.txt", out["why"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md")))

    def reset_base(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"].pop("work_base", None)
            oke.save_state(st)
        self.assertEqual(self.cli("job", "workbase", "fix-a"), 0, self.err)

    def test_a_job_that_changed_no_file_goes_to_its_pm(self):
        self.reset_base()  # a.txt is from before the work
        out = self.auto()
        self.assertFalse(out["review"])
        self.assertIn(u"no file", out["why"])

    def test_a_round_past_the_limit_goes_to_its_pm(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["review_rounds"] = 1
            oke.save_state(st)
        self.reviewed(u"- [important] a.txt:1 wrong word", verdict=u"changes")
        self.waits_on_work()
        out = self.auto()
        self.assertFalse(out["review"])
        self.assertIn(u"asks: review_cap", out["why"])

    def test_a_small_job_is_not_reviewed(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["size"] = "small"
            oke.save_state(st)
        self.assertFalse(self.auto()["review"])

    def test_a_work_answer_after_a_passing_review_goes_to_its_pm(self):
        # the answer to a commit instruction: no new review
        self.reviewed()
        self.waits_on_work()
        out = self.auto()
        self.assertFalse(out["review"])
        self.assertIn(u"passed", out["why"])

    def test_a_pm_that_does_not_wait_on_the_work_keeps_it(self):
        self.pm_job("fix-a", 2, REPORT("question", 2))
        self.assertFalse(self.auto()["review"])

    def test_a_work_answer_that_is_no_done_goes_to_its_pm(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"),
                 WORK_DONE.format(learned=u"none").replace(u"type: done", u"type: question"))
        self.assertFalse(self.auto()["review"])

    def test_a_work_answer_with_no_check_output_goes_to_its_pm(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"),
                 WORK_DONE.format(learned=u"none").replace(u"## Check output", u"## Other"))
        self.assertIn(u"Check output", self.auto()["why"])


class TestIntakeInThePlanMessage(FewerTurnsBase):
    """A plan's message holds the job's intake, path and size guess: the PM reads no file for them."""

    def plan_mail(self, words):
        self.job("fix-b", "intake")
        self.put(os.path.join(self.home, "jobs", "fix-b", "intake.md"),
                 u"job: fix-b\n---\n## User's words\n%s\n\n## Interview\nnone: the user said not to ask\n" % words)
        s = oke.load_state()
        s["jobs"]["fix-b"].update({"path": self.repo, "size_hint": "small"})
        oke.save_state(s)
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-b", "plan"]), 0, self.err)
        return [t for t in self.texts("pm-toy") if "assignment updated" in t][-1]

    def test_a_short_intake_rides_in_the_message(self):
        mail = self.plan_mail(u"div(a, 0) raises ValueError \ub300\uc2e0")
        self.assertIn(u"Its intake: ## User's words; div(a, 0) raises ValueError \ub300\uc2e0", mail)
        self.assertIn(u"none: the user said not to ask", mail)
        self.assertIn(u"path: %s" % self.repo.replace("\\", "/"), mail)
        self.assertIn(u"size_hint: small", mail)
        # delivered by the mod, the files below it do not bring the intake twice
        full = oke.with_files(mail.split(": ", 1)[1])
        self.assertEqual(full.count(u"none: the user said not to ask"), 1, full)

    def test_a_long_intake_stays_in_its_file(self):
        mail = self.plan_mail(u"change the parser " * 200)
        self.assertNotIn(u"change the parser", mail)
        self.assertIn(u"Its intake is long: read %s/jobs/fix-b/intake.md" % self.home.replace("\\", "/"), mail)
        self.assertIn(u"size_hint: small", mail)


class TestAutoGoesOn(FewerTurnsBase):
    """A plan the user said not to ask about: its PM's `job planned` approves it, and the PM starts the work in
    the same turn."""

    def setUp(self):
        FewerTurnsBase.setUp(self)
        self.job("fix-b", "planning")
        self.fake({"agent get": [AGENT("working")]})
        self.pm_job("fix-b", 1)
        self.plan("fix-b")

    def auto(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-b"]["auto"] = True
            oke.save_state(st)

    def test_planned_approves_it_and_tells_the_pm_to_start_the_work(self):
        self.auto()
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertTrue(out["auto"], out)
        self.assertIn("Start the work subagent now", out["next"])
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "working")
        self.assertIn("kind: execute", self.assignment_of("fix-b"))
        # its message would only wake the PM again
        self.assertFalse(any("Job fix-b:" in t for t in self.texts("pm-toy")), self.texts("pm-toy"))
        # the orchestrator's wait says OKe approved it, once
        said = oke.check_pm_once("pm-toy", "pm-toy")
        self.assertTrue(said.startswith("auto_approved fix-b"), said)
        self.assertNotEqual((oke.check_pm_once("pm-toy", "pm-toy") or "")[:13], "auto_approved")

    def test_a_job_the_user_decides_waits_for_the_approval(self):
        self.assertEqual(self.cli("job", "planned", "fix-b"), 0, self.err)
        out = json.loads(self.out.strip().splitlines()[-1])
        self.assertNotIn("auto", out)
        self.assertEqual(oke.load_state()["jobs"]["fix-b"]["phase"], "planning")


class TestFinishedByCode(FlowWait):
    """A PM's done report that `job finish` takes: OKe finishes the job, and the orchestrator only tells
    the user."""

    def passed(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        self.pm_job("fix-a", 3, "type: done\nseq: 3\n---\n## Summary\nfixed the sign\n")
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md"),
                 "job: fix-a\nrole: reviewer\nseq: 1\n---\n")
        oke.record_review_tree("fix-a")  # what the review saw, as the mod records it
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"),
                 "type: done\nseq: 1\n---\nverdict: pass\n## Acceptance criteria\n- 1: VERIFIED - a.txt:1\n")
        self.fake({"agent get": [AGENT("idle")]})

    def test_a_done_after_a_passing_review_is_finished_and_archived(self):
        self.passed()
        out = self.wait()
        self.assertTrue(out.startswith("finished fix-a (its review passed"), out)
        self.assertIn("fixed the sign", out)  # the report, for the orchestrator to tell the user
        self.assertNotIn("fix-a", oke.load_state()["jobs"])
        self.assertTrue(oke.archived_dir("fix-a"))

    def test_a_refused_finish_leaves_the_orchestrator_to_run_it(self):
        self.passed()
        real = oke.finish_by_code
        oke.finish_by_code = lambda job: (False, "the files changed after the review")
        try:
            out = self.wait()
        finally:
            oke.finish_by_code = real
        self.assertTrue(out.startswith("report done fix-a (its review passed: run `$OKE job finish fix-a`"), out)
        self.assertIn("fix-a", oke.load_state()["jobs"])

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

