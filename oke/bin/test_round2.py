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

    def reviewed(self, findings=u"none", verdict=None):
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 0, self.err)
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

    def test_a_pull_request_the_user_asked_for_leaves_the_job_to_its_pm(self):
        for words in (u"fix a.txt and PR 만들어줘", u"a.txt 고치고 깃허브에 "
                      u"올려줘", u"fix a.txt, then open a pull request"):
            self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"), u"job: fix-a\n---\n## User's words\n%s\n" % words)
            self.assertTrue(oke.commit_asked("fix-a", oke.load_state()["jobs"]["fix-a"]), words)
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"), u"job: fix-a\n---\n## User's words\nfix a.txt\n")
        self.assertFalse(oke.commit_asked("fix-a", oke.load_state()["jobs"]["fix-a"]))

    def test_a_commit_asked_for_in_a_message_leaves_the_job_to_its_pm(self):
        self.assertEqual(self.as_orchestrator(["send", "pm-toy", "--job", "fix-a", u"Job fix-a: the user says: "
                                               u"commit it when the review passed"]), 0, self.err)
        self.assertTrue(oke.load_state()["jobs"]["fix-a"].get("commit_asked"))
        self.assertFalse(self.reviewed()["done"])

    def test_words_that_only_mention_a_commit_ask_for_none(self):
        # seen live: a re-plan said the earlier job's change was not committed yet, and OKe waited on a commit
        self.assertEqual(self.as_orchestrator(["job", "give", "fix-a", "answer", "--text",
                                               u"calc-sub의 sub는 아직 커밋되지 않았습니다. 제자리에서 작업하세요."]),
                         0, self.err)
        self.assertFalse(oke.load_state()["jobs"]["fix-a"].get("commit_asked"))
        for words in (u"fix a.txt; do not commit", u"a.txt 고쳐줘. 커밋은 하지 마", u"미커밋 변경은 그대로 둬",
                      u"the change is not committed yet", u"fix a.txt without pushing"):
            self.assertFalse(oke.asks_commit(words), words)
        for words in (u"fix a.txt and commit", u"커밋까지 해줘", u"푸시는 하지 말고 커밋만 해줘", u"push it"):
            self.assertTrue(oke.asks_commit(words), words)
        self.pm_job("fix-a", 3, u"type: waiting\nseq: 3\non: review subagent a1\n---\n")
        self.assertTrue(self.reviewed()["done"])

    def test_a_pm_that_does_not_wait_on_the_review_keeps_its_report(self):
        self.pm_job("fix-a", 2, REPORT("question", 2))
        self.assertFalse(self.reviewed()["done"])
        self.assertEqual(self.report_of("fix-a")[0]["type"], "question")

    def test_a_job_that_changed_nothing_is_its_pms(self):
        os.remove(os.path.join(self.repo, "a.txt"))
        out = self.reviewed()
        self.assertFalse(out["done"])
        self.assertIn("changed no file", out["why"])

    def test_a_file_changed_after_the_review_does_not_stop_the_job_finishing(self):
        self.assertEqual(self.cli("job", "reviewer", "fix-a", "--files", "a.txt"), 0, self.err)
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"),
                 REVIEW_PASS.format(seq=1, findings=u"none"))
        self.put(os.path.join(self.repo, "a.txt"), u"hello again\n")
        self.assertEqual(self.cli("job", "reviewed", "fix-a"), 0, self.err)
        self.assertTrue(json.loads(self.out.strip().splitlines()[-1])["done"])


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

    def test_the_prompt_names_the_users_language_and_the_reports_first_lines(self):
        # seen live: the review came back in English for a Korean user, and began at `verdict:`
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"),
                 u"job: fix-a\n---\n## User's words\na.txt를 고쳐줘\n")
        prompt = self.auto()["prompt"]
        self.assertIn(u"Write your answer's prose in Korean", prompt)
        self.assertIn(u"`type: done`, `seq: 1` and `---`", prompt)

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

    def test_a_small_job_is_not_reviewed(self):
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["size"] = "small"
            oke.save_state(st)
        self.assertFalse(self.auto()["review"])

    def test_a_file_name_with_a_space_is_one_file(self):
        self.put(os.path.join(self.repo, "my notes.txt"), u"n\n")
        out = self.auto()
        self.assertTrue(out["review"], out)
        self.assertEqual(sorted(out["files"]), ["a.txt", "my notes.txt"])
        self.assertIn(u"Files: `a.txt` `my notes.txt`", out["prompt"])
        text = self.rv_assignment()
        self.assertIn(u"diff HEAD -- a.txt 'my notes.txt'", text)
        self.assertNotIn(u"Other files changed", text)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["review_files"], ["a.txt", "my notes.txt"])

    def test_the_reviewer_is_told_the_users_language(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"),
                 u"job: fix-a\n---\n## User's words\na.txt\uc5d0 hello\ub97c \uc368\uc918\n")
        out = self.auto()
        self.assertIn(u"Write your answer's prose in Korean, the language of the user's words.", out["prompt"])
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"),
                 u"job: fix-a\n---\n## User's words\nfix a.txt please\n")
        self.assertIn(u"in the language of the user's words: fix a.txt please", self.auto()["prompt"])

    def test_a_work_answer_that_no_change_was_needed_goes_to_its_pm(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-w", "report.md"), WORK_DONE.replace(u"`div(a, 0)` now", u"No change needed: `div(a, 0)` already"))
        out = self.auto()
        self.assertFalse(out["review"])
        self.assertIn(u"no change", out["why"])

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
                 WORK_DONE.replace(u"type: done", u"type: question"))
        self.assertFalse(self.auto()["review"])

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

    def passed(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        self.pm_job("fix-a", 3, "type: done\nseq: 3\n---\n## Summary\nfixed the sign\n")
        self.put(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "assignment.md"),
                 "job: fix-a\nrole: reviewer\nseq: 1\n---\n")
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
        oke.finish_by_code = lambda job: (False, "its last review did not pass")
        try:
            out = self.wait()
        finally:
            oke.finish_by_code = real
        self.assertTrue(out.startswith("report done fix-a (its review passed: run `$OKE job finish fix-a`"), out)
        self.assertIn("fix-a", oke.load_state()["jobs"])

    def test_a_small_job_with_no_review_is_not_said_to_have_passed_one(self):
        # seen live: "its review passed" was said of a small job that had no review
        self.passed()
        os.remove(os.path.join(self.home, "jobs", "fix-a", "fix-a-rv", "report.md"))
        with oke.locked():
            st = oke.load_state()
            st["jobs"]["fix-a"]["size"] = "small"
            oke.save_state(st)
        saved = oke.finish_by_code
        oke.finish_by_code = lambda job: (False, "stopped")
        try:
            out = self.wait()
        finally:
            oke.finish_by_code = saved
        self.assertTrue(out.startswith("report done fix-a (a small job with no review: "
                                       "run `$OKE job finish fix-a`"), out)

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

