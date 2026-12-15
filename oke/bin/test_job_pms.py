"""One PM session per job: its placement, start and revival, `job give`, its close with the job, the review
round's prompt, the tick and the watch of a job PM, the board's subagents and the learning's mapping."""
import io
import hashlib
import json
import os
import subprocess
import time

from test_pm_jobs import S3Base
import basic
import runtime_bg
import runtime_herdr
import team as oke
from runtime_herdr import HerdrError


class FakeRuntime(object):
    """A runtime whose sessions are a list: `start` adds one, `close` drops it."""
    name = "bg"
    owns_orchestrator = False
    worktree_create = runtime_bg.BgRuntime.worktree_create  # a real git worktree, no tabs

    def screen(self, name):
        return self.screens.get(name, "")

    def __init__(self):
        self.live = []
        self.status = {}  # herdr's agent_status by name (idle when not set)
        self.started = []
        self.closed = []
        self.placed = []
        self.refuse_resume = False
        self.screens = {}  # what a session's pane shows, by name

    def inside(self):
        return True

    def whoami(self):
        return None

    def missing(self):
        return []

    def agents(self):
        return [{"name": n, "pane_id": n + "-id", "agent_status": self.status.get(n, "idle"),
                 "agent_session": {"value": s}} for n, s in self.live]

    def start(self, name, place, argv, prompt, trusted, registered=lambda: None):
        if self.refuse_resume and "--resume" in argv:
            raise HerdrError("agent_not_ready", "no conversation to resume")
        sid = argv[argv.index("--session-id") + 1] if "--session-id" in argv else argv[argv.index("--resume") + 1]
        self.started.append((name, place, argv, prompt))
        self.live.append((name, sid))
        registered()
        return {"name": name, "pane_id": name + "-id", "agent_session": {"value": sid}}

    def close(self, place):
        self.closed.append(place)
        self.live = [(n, s) for n, s in self.live if n + "-id" != place]

    def place_for_job_pm(self, job, near=None):
        self.placed.append(job)
        return job.get("cwd") or job["folder"]

    def place_id(self, place):
        return place

    def place_exists(self, place):
        return False

    def place_cwd(self, place):
        return place

    def tab_ids(self):
        return None


class JobPmBase(S3Base):
    def setUp(self):
        S3Base.setUp(self)
        self.rt = FakeRuntime()
        was_places, was_named = oke.places, oke.runtime_named
        self.addCleanup(setattr, oke, "places", was_places)
        self.addCleanup(setattr, oke, "runtime_named", was_named)
        oke.places = lambda: self.rt
        oke.runtime_named = lambda name: self.rt if name == "bg" else was_named(name)
        self.assertEqual(self.cli("job", "new", "fix-a", "--repo", self.repo), 0, self.err)
        self.role = oke.load_state()["jobs"]["fix-a"]["pm"]
        oke.write_pm_assignment(oke.load_state(), self.role)
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"), "## User's words\nfix a\n")

    def run_cli(self, *args):
        code = self.cli(*args)
        return code, (json.loads(self.out) if self.out.strip() else None)

    def subagent(self, type_, sid, ended=None, job="fix-a"):
        """A row of the job's subagents, as its PM's mod reports one on agent.spawn. Returns its `--by`."""
        key = hashlib.sha256(("k-" + sid).encode("utf-8")).hexdigest()  # its key is "k-<id>"
        self.set_rows(job, [r for r in self.rows(job) if r.get("id") != sid] + [
            {"id": sid, "type": type_, "started": 1, "ended": ended, "key": key}])
        return "%s:k-%s" % (sid, sid)

    def rows(self, job="fix-a"):
        return oke.subagent_rows(oke.load_state()["jobs"].get(job))

    def set_rows(self, job, rows):
        s = oke.load_state()
        s["jobs"][job]["subagents"] = rows
        oke.save_state(s)

    def by(self, args):
        """`args` of a `job verdict` or `job worked` as the subagent's mod sends them: `--by` its running row, a
        verdict's `--round` the job's review round."""
        args = list(args)
        if args[:2] == ["job", "verdict"] and "--by" not in args:
            n = oke.load_state()["jobs"][args[2]].get("review_round")
            args += ["--by", self.subagent("oke:reviewer", "rv-%s" % n, job=args[2])]
            if "--round" not in args:
                args += ["--round", str(n)]
        if args[:2] == ["job", "worked"] and "--by" not in args:
            args += ["--by", self.subagent("oke:worker", "w-1", job=args[2])]
        return args

    def record(self, **fields):
        s = oke.load_state()
        s["jobs"]["fix-a"]["session"] = dict({"agent": "fix-a", "pane": "fix-a-id", "session": "s-old",
                                              "runtime": "bg"}, **fields)
        oke.save_state(s)


class TestPlacement(S3Base):
    def test_herdr_places_a_job_pm_by_its_folder(self):
        rt = runtime_herdr.HerdrRuntime()
        calls = []
        rt.place_for_pm = lambda folder, label, near=None: calls.append(("beside", folder, label, near)) or "w1:p8"
        rt.repo_tab = lambda cwd, label: calls.append(("repo", cwd, label)) or "w2:p1"
        # no folder yet: beside the orchestrator, in its PM folder
        self.assertEqual(rt.place_for_job_pm({"name": "fix-a", "cwd": None, "folder": "/h/jobs/fix-a/pm"}, "w1:p1"),
                         "w1:p8")
        # in git (its worktree or its path): a tab in that checkout's own workspace
        self.assertEqual(rt.place_for_job_pm({"name": "fix-a", "cwd": self.repo, "folder": "/f", "git": True}),
                         "w2:p1")
        self.assertEqual(calls, [("beside", "/h/jobs/fix-a/pm", "fix-a", "w1:p1"), ("repo", self.repo, "fix-a")])

    def test_herdr_places_a_folder_outside_git_beside_a_pane_there_else_the_orchestrator(self):
        folder = self.path("plain")
        os.makedirs(folder)
        rt = runtime_herdr.HerdrRuntime()
        beside = []
        rt.place_for_pm = lambda f, label, near=None: beside.append((f, near)) or "w1:p8"
        self.fake({"pane list": [{"stdout": json.dumps({"result": {"panes": [
                       {"pane_id": "w4:p1", "workspace_id": "w4", "cwd": folder}]}})}],
                   "tab create": [{"stdout": json.dumps({"result": {"root_pane": {"pane_id": "w4:p2"}}})}]})
        self.assertEqual(rt.place_for_job_pm({"name": "fix-a", "cwd": folder, "folder": "/f"}), "w4:p2")
        self.assertIn(["tab", "create", "--workspace", "w4", "--cwd", folder, "--label", "fix-a", "--no-focus"],
                      self.calls())
        self.fake({})
        self.assertEqual(rt.place_for_job_pm({"name": "fix-a", "cwd": folder, "folder": "/f"}, "w1:p1"), "w1:p8")
        self.assertEqual(beside, [(folder, "w1:p1")])

    def test_bg_runs_a_job_pm_in_its_folder_else_its_pm_folder(self):
        rt = runtime_bg.BgRuntime()
        self.assertEqual(rt.place_for_job_pm({"name": "fix-a", "cwd": self.repo, "folder": "/f"}), self.repo)
        self.assertEqual(rt.place_for_job_pm({"name": "fix-a", "cwd": None, "folder": "/f"}), "/f")


class TestLifecycle(JobPmBase):
    def test_a_job_pm_without_a_session_starts_fresh_named_after_its_job(self):
        self.assertEqual(oke.job_pm_running("fix-a"), "spawned")
        name, place, argv, prompt = self.rt.started[0]
        self.assertEqual((name, oke.normalize_path(place)), ("fix-a", oke.normalize_path(self.repo)))
        self.assertIn("--session-id", argv)
        self.assertIn("PM of job fix-a", prompt)
        system = io.open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8").read()
        self.assertIn("You are PM %s." % self.role, system)  # its role's standing assignment
        self.assertIn("You are the PM of job fix-a", system)
        rec = oke.load_state()["jobs"]["fix-a"]["session"]
        self.assertEqual((rec["agent"], rec["runtime"]), ("fix-a", "bg"))
        self.assertEqual(rec["session"], argv[argv.index("--session-id") + 1])
        self.assertEqual(oke.job_pm_running("fix-a"), "alive")
        self.assertEqual(len(self.rt.started), 1)

    def test_a_dead_job_pm_resumes_and_fresh_starts_a_new_conversation(self):
        self.record()
        self.assertEqual(oke.job_pm_running("fix-a"), "resumed")
        argv = self.rt.started[0][2]
        self.assertEqual(argv[argv.index("--resume") + 1], "s-old")
        self.rt.live = []
        self.assertEqual(oke.job_pm_running("fix-a", fresh=True), "spawned")
        self.assertNotIn("--resume", self.rt.started[1][2])

    def test_a_failed_resume_starts_fresh(self):
        self.record()
        self.rt.refuse_resume = True
        self.assertEqual(oke.job_pm_running("fix-a"), "spawned")
        self.assertIn("--session-id", self.rt.started[0][2])
        self.assertTrue(any("could not be resumed" in e.get("text", "") for e in oke.read_feedback()))

    def test_job_revive_starts_it_on_what_it_owes(self):
        self.record()
        os.makedirs(oke.pm_job_dir("fix-a"))
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "assignment.md"), "job: fix-a\nseq: 1\n---\n")
        s = oke.load_state()
        s["jobs"]["fix-a"]["sent_seq"] = 1
        oke.save_state(s)
        code, out = self.run_cli("job", "revive", "fix-a")
        self.assertEqual(code, 0, self.err)
        self.assertEqual((out["pm_started"], out["pm_agent"]), ("resumed", "fix-a"))
        self.assertNotIn("tell", out)
        self.assertIn("Job fix-a: continue", self.rt.started[-1][3])  # in its first prompt, not a message
        code, out = self.run_cli("job", "revive", "fix-a")  # it runs: nothing to tell
        self.assertEqual((out["pm_started"], out.get("tell")), ("alive", None))
        code, out = self.run_cli("pm", "revive", self.role, "--fresh")
        self.assertEqual(code, 0, self.err)
        self.assertEqual(out["jobs"], {"fix-a": "spawned"})
        self.assertIn("fix-a-id", self.rt.closed)
        self.assertEqual(out["tell"], [])
        self.assertIn("Job fix-a: continue", self.rt.started[-1][3])

    def test_a_job_pm_started_again_while_it_owes_nothing_waits(self):
        # its report is in (it waits on the user): a step to go on with would redo it
        self.record()
        os.makedirs(oke.pm_job_dir("fix-a"))
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "assignment.md"), "job: fix-a\nseq: 1\n---\n")
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "report.md"), "job: fix-a\nseq: 1\ntype: done\n---\n")
        s = oke.load_state()
        s["jobs"]["fix-a"]["sent_seq"] = 1
        s["jobs"]["fix-a"]["seen"] = "done:1"  # passed on to the orchestrator
        oke.save_state(s)
        self.assertFalse(oke.owes(oke.load_state(), "fix-a"))
        code, out = self.run_cli("job", "revive", "fix-a", "--fresh")
        self.assertEqual((code, out["pm_started"]), (0, "spawned"), self.err)
        prompt = self.rt.started[-1][3]
        self.assertTrue(prompt.endswith(oke.WAIT_TEXT), prompt)
        self.assertNotIn("continue", prompt)

    def test_a_started_again_job_pm_is_told_the_users_language(self):
        # seen live: a PM revived fresh wrote English to a Korean-speaking user
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"), u"## User's words\n제목을 파랗게 해 줘\n")
        self.record()
        os.makedirs(oke.pm_job_dir("fix-a"))
        self.put(os.path.join(oke.pm_job_dir("fix-a"), "assignment.md"), "job: fix-a\nseq: 1\n---\n")
        s = oke.load_state()
        s["jobs"]["fix-a"]["sent_seq"] = 1
        oke.save_state(s)
        code, out = self.run_cli("job", "revive", "fix-a", "--fresh")
        self.assertEqual((code, out["pm_started"]), (0, "spawned"), self.err)
        prompt = self.rt.started[-1][3]
        self.assertIn(u"language of the job's intake", prompt)
        self.assertIn(u"\"제목을 파랗게 해 줘\"", prompt)
        argv = self.rt.started[-1][2]
        system = io.open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8").read()
        self.assertIn(u"\"제목을 파랗게 해 줘\"", system)  # every start carries it, the first one too

    def test_a_job_pm_started_again_loses_its_subagents(self):
        # seen live: a killed PM's subagents stayed running in its record for good
        self.subagent("oke:worker", "w-1")
        self.subagent("oke:reviewer", "rv-old", ended=5)
        s = oke.load_state()
        s["jobs"]["fix-a"]["background"] = {"at": 1, "tasks": [{"type": "shell", "description": "pytest"}], "crons": 0}
        oke.save_state(s)
        self.record()
        self.assertEqual(oke.job_pm_running("fix-a"), "resumed")
        rows = {r["id"]: r for r in self.rows()}
        self.assertTrue(rows["w-1"]["lost"])
        self.assertIsNotNone(rows["w-1"]["ended"])
        self.assertEqual((rows["rv-old"]["ended"], rows["rv-old"].get("lost")), (5, None))
        self.assertIn("w-1 is no running oke:worker", oke.subagent_problem("fix-a", "w-1", "worked"))
        self.assertNotIn("background", oke.load_state()["jobs"]["fix-a"])  # the gone session's list went with it
        self.assertEqual(oke.running_subagents("fix-a"), 0)

    def test_a_runtime_that_does_not_answer_loses_no_subagent(self):
        # a herdr hiccup is no sign the PM is gone: its running reviewer keeps its row
        self.subagent("oke:reviewer", "rv-1")
        self.record()

        def no_answer(*a):
            raise HerdrError("herdr_unavailable", "no answer")
        was = oke.live_agent
        self.addCleanup(setattr, oke, "live_agent", was)
        oke.live_agent = no_answer
        try:
            oke.job_pm_running("fix-a")
        except (HerdrError, oke.StateError):
            pass
        self.assertEqual([(r["id"], r["ended"]) for r in self.rows()], [("rv-1", None)])

    def test_a_subagent_of_the_new_session_runs_on(self):
        self.subagent("oke:worker", "w-old")
        self.record()
        was = oke.spawn_quietly
        self.addCleanup(setattr, oke, "spawn_quietly", was)

        def spawn(*a):  # the new session starts a worker before OKe's start returns
            got = was(*a)
            self.set_rows("fix-a", self.rows() + [
                {"id": "w-new", "type": "oke:worker", "started": time.time() + 5, "ended": None}])
            return got
        oke.spawn_quietly = spawn
        self.assertEqual(oke.job_pm_running("fix-a"), "resumed")
        rows = {r["id"]: r for r in self.rows()}
        self.assertTrue(rows["w-old"]["lost"])
        self.assertEqual((rows["w-new"]["ended"], rows["w-new"].get("lost")), (None, None))

    def test_an_archived_job_pm_loses_its_subagents(self):
        self.subagent("oke:worker", "w-1")
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="failed", cancelled=True)
        oke.save_state(s)
        self.fake({})
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        dst = self.out.strip().splitlines()[0]
        rows = oke.read_json(os.path.join(dst, "job.json"), {}).get("subagents")
        self.assertEqual([(r["id"], r.get("lost")) for r in rows], [("w-1", True)])

    def test_the_job_pm_closes_with_its_archive_not_with_a_handover_put_off(self):
        self.record()
        self.rt.live = [("fix-a", "s-old")]
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="done", handover="waiting")
        oke.save_state(s)
        self.fake({})
        oke.handover_choices = (lambda was: self.addCleanup(setattr, oke, "handover_choices", was) or (
            lambda job, info: {"choices": [{"key": "later", "label": "later"}], "base": None}))(oke.handover_choices)
        self.assertEqual(self.cli("job", "handover", "fix-a", "later"), 0, self.err)
        self.assertEqual(self.rt.closed, [])
        self.assertEqual(self.cli("job", "archive", "fix-a"), 0, self.err)
        self.assertEqual(self.rt.closed, ["fix-a-id"])

    def test_a_job_pm_that_closes_its_own_job_is_closed_once_its_turn_ended(self):
        self.record(session="s-me")
        self.rt.live = [("fix-a", "s-me")]
        self.rt.status["fix-a"] = "working"
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-me"
        self.assertIsNone(oke.close_job_pm("fix-a"))
        del os.environ["CLAUDE_CODE_SESSION_ID"]
        self.assertEqual(self.rt.closed, [])
        oke.close_later()
        self.assertEqual(self.rt.closed, [])  # it sends its last message first
        self.rt.status["fix-a"] = "idle"
        oke.close_later()
        self.assertEqual(self.rt.closed, ["fix-a-id"])
        self.assertNotIn("closing", oke.load_state())


class TestGive(JobPmBase):
    def test_the_first_give_starts_the_job_pm_with_its_step_in_the_first_prompt(self):
        # seen live: a PM told to end its turn and wait sat idle when the orchestrator sent no message
        code, out = self.run_cli("job", "give", "fix-a", "plan")
        self.assertEqual(code, 0, self.err)
        self.assertEqual((out["pm"], out["pm_agent"], out["pm_started"]), (self.role, "fix-a", "spawned"))
        self.assertNotIn("tell", out)  # nothing for the orchestrator to send
        prompt = self.rt.started[-1][3]
        self.assertIn("Job fix-a: assignment updated (seq 1).", prompt)
        self.assertNotIn("End your turn", prompt)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["session"]["agent"], "fix-a")
        # the next step reaches the running PM as a message: the orchestrator sends it
        code, out = self.run_cli("job", "give", "fix-a", "answer", "--text", "yes")
        self.assertEqual((code, out["pm_started"]), (0, "alive"), self.err)
        self.assertTrue(out["tell"].startswith("SendMessage fix-a: Job fix-a: assignment updated (seq 2)."))
        self.assertEqual(len(self.rt.started), 1)

    def test_a_plan_needs_the_path_first_unless_the_job_reads_no_folder(self):
        self.assertEqual(self.cli("job", "new", "ask-b", "--pm", self.role), 0, self.err)
        intake = os.path.join(self.home, "jobs", "ask-b", "intake.md")
        self.put(intake, "## User's words\nwhat is x\n")
        self.assertEqual(self.cli("job", "give", "ask-b", "plan"), 1)
        self.assertIn("set the job's path first (`job path ask-b <path>`; ask the user when you cannot tell)", self.err)
        self.assertNotIn("session", oke.load_state()["jobs"]["ask-b"])
        self.put(intake, "path: none\n---\n## User's words\nwhat is x\n")
        code, out = self.run_cli("job", "give", "ask-b", "plan")
        self.assertEqual(code, 0, self.err)
        self.assertEqual(self.rt.placed[-1]["cwd"], None)  # no folder: beside the orchestrator

    def test_a_design_needs_no_path(self):
        self.assertEqual(self.cli("job", "new", "ask-c", "--pm", self.role), 0, self.err)
        self.put(os.path.join(self.home, "jobs", "ask-c", "intake.md"), "## User's words\nsomething\n")
        self.assertEqual(self.cli("job", "give", "ask-c", "design"), 0, self.err)

    def test_consult_names_the_roles_wikis_read_only(self):
        s = oke.load_state()
        s["pms"].update({"report": {"places": []}, "data": {"places": []}})
        oke.save_state(s)
        for role in ("report", "data"):
            self.put(os.path.join(oke.pm_wiki_path(role), "memory.md"), "- %s uses total()\n" % role)
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"),
                 "consult: report, data\n---\n## User's words\nfix a\n")
        code, out = self.run_cli("job", "give", "fix-a", "plan")
        self.assertEqual(code, 0, self.err)
        prompt = self.rt.started[-1][3]  # the step rides in the started PM's first prompt
        self.assertIn("Consult PMs: report (wiki: %s)" % oke.pm_wiki_path("report").replace("\\", "/"), prompt)
        self.assertIn("read their wikis, never write them", prompt)

    def test_job_new_refuses_to_consult_a_role_that_learned_nothing(self):
        # seen live: a role with only its soul line was recommended and consulted; the design said what it
        # could not check
        self.assertEqual(self.cli("pm", "add", "report", "--about", "the sales report"), 0, self.err)
        intake = "job: tot\nconsult: report\n---\n## User's words\nchange total\n"
        was = oke.stdin_text
        self.addCleanup(setattr, oke, "stdin_text", was)
        oke.stdin_text = lambda: intake
        self.assertEqual(self.cli("job", "new", "tot", "--pm", self.role, "--intake", "-"), 1)
        self.assertIn("role report has learned nothing yet", self.err)
        self.assertNotIn("tot", oke.load_state()["jobs"])  # nothing made
        oke.stdin_text = lambda: intake.replace("report", "nobody")
        self.assertEqual(self.cli("job", "new", "tot", "--pm", self.role, "--intake", "-"), 1)
        self.assertIn("consult names no role OKe knows: nobody", self.err)
        self.put(os.path.join(oke.pm_wiki_path("report"), "memory.md"), "- report.py calls total() for a number\n")
        oke.stdin_text = lambda: intake
        self.assertEqual(self.cli("job", "new", "tot", "--pm", self.role, "--intake", "-"), 0, self.err)
        self.assertEqual(self.cli("pm", "list"), 0, self.err)
        self.assertEqual([p["knows"] for p in json.loads(self.out) if p["name"] == "report"], [True])


class TestWorkAndReview(JobPmBase):
    def setUp(self):
        JobPmBase.setUp(self)
        self.advance("fix-a", "working")

    def test_job_work_starts_no_session_and_says_how_to_spawn_workers(self):
        code, out = self.run_cli("job", "work", "fix-a")
        self.assertEqual(code, 0, self.err)
        self.assertEqual(self.rt.started, [])
        self.assertIn("oke:worker", out["next"])
        self.assertIn("job worked fix-a --text -", out["next"])
        self.assertTrue(out["worker_prompt"].startswith("Job fix-a: "))

    def test_job_review_prints_the_reviewers_prompt_and_records_the_round(self):
        self.put(os.path.join(self.repo, "a.py"), "x = 1\n")
        code, out = self.run_cli("job", "review", "fix-a", "--files", "a.py")
        self.assertEqual(code, 0, self.err)
        path = os.path.join(oke.child_folder("fix-a", "reviewer"), "assignment-1.md").replace("\\", "/")
        self.assertEqual(out["reviewer_prompt"], "Job fix-a r1: review %s. Your oke command: %s"
                         % (path, basic.oke_command()))
        self.assertTrue(os.path.isfile(path))
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual((info["review_round"], info["phase"]), (1, "reviewing"))
        self.assertEqual(self.rt.started, [])
        # no verdict yet: the same round again (its reviewer was refused, or a retry)
        self.assertEqual(self.run_cli("job", "review", "fix-a", "--files", "a.py")[1]["round"], 1)
        oke.stdin_text, was = (lambda: "fix it"), oke.stdin_text
        try:
            self.assertEqual(self.cli(*self.by(["job", "verdict", "fix-a", "changes"])), 0, self.err)
        finally:
            oke.stdin_text = was
        code, out = self.run_cli("job", "review", "fix-a", "--files", "a.py")
        self.assertTrue(out["reviewer_prompt"].startswith("Job fix-a r2: review "))
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["review_round"], 2)


class TestTickAndWatch(JobPmBase):
    def test_a_job_pms_tick(self):
        self.record(pane="session:s-old")
        self.rt.live = [("fix-a", "s-old")]
        s = oke.load_state()
        s["jobs"]["fix-a"]["review_round"] = 2
        oke.save_state(s)
        code, out = self.run_cli("tick", "--pane", "session:s-old", "--board")
        self.assertEqual(code, 0, self.err)
        self.assertEqual((out["role"], out["agent"]), ("pm", "fix-a"))
        self.assertEqual(out["folder"], oke.pm_job_dir("fix-a").replace("\\", "/"))
        self.assertEqual(list(out["job_info"]), ["fix-a"])
        self.assertEqual(out["job_info"]["fix-a"]["review_round"], 2)
        self.assertEqual(out["job_info"]["fix-a"]["phase"], "intake")
        self.assertEqual(out["nudges"], [])
        self.assertEqual([j["job"] for r in out["board"] for j in r["jobs"]], ["fix-a"])
        # the default reviewer model reaches the mod, which puts it in the PM's Agent call
        self.assertEqual(out["subagents"], {"oke:reviewer": {"model": "opus"}})

    def test_the_orchestrator_is_told_of_an_idle_job_pm_per_job(self):
        self.record(session="s-job")
        self.rt.live = [("fix-a", "s-job")]
        folder = oke.pm_job_dir("fix-a")
        self.put(os.path.join(folder, "assignment.md"), "job: fix-a\nseq: 1\n---\n")
        s = oke.load_state()
        s["jobs"]["fix-a"]["sent_seq"] = 1
        oke.save_state(s)
        now = time.time()
        self.assertEqual(oke.watch_nudges(oke.load_state(), None, now), [])
        nudges = oke.watch_nudges(oke.load_state(), None, now + oke.watch_seconds() + 1)
        self.assertEqual([(n["pm"], n["job"]) for n in nudges], [("fix-a", "fix-a")])
        self.assertIn("its PM is idle for", nudges[0]["text"])
        self.rt.status["fix-a"] = "working"  # it got the assignment: at work, however long
        self.assertEqual(oke.watch_nudges(oke.load_state(), None, now + 9 * oke.watch_seconds()), [])

    def test_the_board_counts_the_running_subagents(self):
        self.record()
        self.set_rows("fix-a", [
            {"id": "a1", "type": "oke:worker", "started": 1}, {"id": "a2", "type": "oke:worker", "started": 2},
            {"id": "a3", "type": "oke:reviewer", "started": 3, "ended": 4}, "junk"])
        card = oke.board_tree(oke.load_state(), [])[0]["jobs"][0]
        self.assertEqual((card["subagents"], card["agents"][0]["agent"], card["agents"][0]["status"]), (2, "fix-a", "dead"))
        self.set_rows("fix-a", "broken")
        self.assertEqual(oke.board_tree(oke.load_state(), [])[0]["jobs"][0]["subagents"], 0)

    def test_the_mods_reports_keep_the_rows_in_the_job(self):
        # `job subagent` as the job PM's mod runs it: started, ended, resumed; a key's hash kept
        self.record()
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w-1", "--type", "oke:worker", "--key", "h1"), 0, self.err)
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w-1", "--ended"), 0, self.err)
        self.assertIsNotNone(self.rows()[0]["ended"])
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w-1", "--type", "oke:worker"), 0, self.err)
        self.assertEqual([(r["id"], r["ended"], r["key"]) for r in self.rows()], [("w-1", None, "h1")])
        self.assertEqual(self.cli("job", "subagents", "fix-a"), 0, self.err)
        self.assertNotIn("h1", self.out)  # never a key's hash out
        self.assertEqual(self.cli("job", "subagent", "nope", "w-1", "--type", "x"), 1)
        # its task, given at its start, and what it does now, as its task list changes; a row not there yet: nothing
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w-2", "--type", "oke:worker", "--task", "add the cache"), 0)
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w-2", "--now", "writing tests"), 0, self.err)
        self.assertEqual(self.cli("job", "subagent", "fix-a", "w-9", "--now", "x"), 0, self.err)
        self.assertEqual([(r["id"], r.get("task"), r.get("now")) for r in self.rows()],
                         [("w-1", None, None), ("w-2", "add the cache", "writing tests")])
        # an ended row a day old goes with the next report
        rows = self.rows()
        rows[0].update(ended=int(time.time()) - oke.SUBAGENT_KEPT - 5)
        self.set_rows("fix-a", rows)
        self.cli("job", "subagent", "fix-a", "w-2", "--type", "Explore")
        self.assertEqual([r["id"] for r in self.rows()], ["w-2"])

    def test_a_job_pms_session_learns_into_its_role(self):
        self.record(session="s-job")
        self.assertEqual(basic.team_pm("s-job"), self.role)
        self.assertIsNone(basic.team_pm("s-other"))


class TestReviewIndependence(JobPmBase):
    def setUp(self):
        JobPmBase.setUp(self)
        self.advance("fix-a", "working")
        self.put(os.path.join(self.repo, "a.py"), "x = 1\n")

    def verdict(self, verdict):
        oke.stdin_text, was = (lambda: "fine"), oke.stdin_text
        try:
            return self.cli(*self.by(["job", "verdict", "fix-a", verdict, "--text", "-"]))
        finally:
            oke.stdin_text = was

    def test_one_verdict_per_round_and_the_tick_carries_the_rounds_prompt(self):
        code, out = self.run_cli("job", "review", "fix-a", "--files", "a.py")
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["reviewer_prompt"], out["reviewer_prompt"])
        self.record(pane="session:s-old")
        self.rt.live = [("fix-a", "s-old")]
        code, tick = self.run_cli("tick", "--pane", "session:s-old")
        self.assertEqual(tick["job_info"]["fix-a"]["reviewer_prompt"], out["reviewer_prompt"])
        self.assertEqual(self.verdict("changes"), 0, self.err)
        self.assertEqual(self.verdict("pass"), 1)  # a second reviewer of round 1 (shopping for a pass)
        self.assertIn("one verdict per round", self.err)
        self.assertIn("verdict: changes", io.open(os.path.join(oke.child_folder("fix-a", "reviewer"), "report.md"),
                                                  encoding="utf-8").read())
        code, out = self.run_cli("job", "review", "fix-a", "--files", "a.py")  # after a verdict: the next round
        self.assertEqual(out["round"], 2)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["reviewer_prompt"], out["reviewer_prompt"])
        self.assertEqual(self.verdict("pass"), 0, self.err)


class TestWhereItRuns(JobPmBase):
    def test_a_pathless_job_pm_runs_in_its_roles_folder_not_the_jobs(self):
        self.assertEqual(self.cli("job", "new", "ask-b", "--pm", self.role), 0, self.err)
        self.assertEqual(oke.job_pm_running("ask-b"), "spawned")
        place = self.rt.started[-1][1]
        self.assertEqual(oke.normalize_path(place), oke.normalize_path(oke.pm_dir(self.role)))
        rec = oke.load_state()["jobs"]["ask-b"]["session"]
        self.assertEqual(oke.normalize_path(rec["cwd"]), oke.normalize_path(oke.pm_dir(self.role)))
        # its files stay in the job's own PM folder
        argv = self.rt.started[-1][2]
        settings = argv[argv.index("--settings") + 1] if "--settings" in argv else None
        if settings:
            self.assertTrue(oke.normalize_path(settings).startswith(oke.normalize_path(oke.pm_job_dir("ask-b"))))

    def test_it_resumes_where_it_started_after_the_job_got_a_path(self):
        self.assertEqual(self.cli("job", "new", "ask-b", "--pm", self.role), 0, self.err)
        self.assertEqual(oke.job_pm_running("ask-b"), "spawned")
        self.rt.live = []
        self.assertEqual(self.cli("job", "path", "ask-b", self.repo), 0, self.err)
        self.assertEqual(oke.job_pm_running("ask-b"), "resumed")
        self.assertIn("--resume", self.rt.started[-1][2])
        self.assertIsNone(self.rt.placed[-1]["cwd"])  # the role's folder, where its conversation is
        self.rt.live = []
        self.assertEqual(oke.job_pm_running("ask-b", fresh=True), "spawned")  # a new one: the job's folder
        self.assertEqual(oke.normalize_path(self.rt.started[-1][1]), oke.normalize_path(self.repo))
        self.assertEqual(oke.normalize_path(oke.load_state()["jobs"]["ask-b"]["session"]["cwd"]),
                         oke.normalize_path(self.repo))


class TestMessagesNameTheJobPm(JobPmBase):
    def test_a_note_after_the_report_and_a_rewrite_name_the_job_pm(self):
        folder = oke.pm_job_dir("fix-a")
        self.put(os.path.join(folder, "assignment.md"), "job: fix-a\nseq: 1\n---\n")
        self.put(os.path.join(folder, "report.md"), "job: fix-a\nseq: 1\ntype: done\n---\ndone\n")
        s = oke.load_state()
        s["jobs"]["fix-a"].update(sent_seq=1, note_at=time.time() + 60)
        oke.save_state(s)
        block = oke.note_block("fix-a")
        self.assertIn("SendMessage fix-a `Job fix-a:", block)
        self.assertNotIn(self.role, block)


class TestExtras(JobPmBase):
    def test_the_intake_and_job_work_give_the_job_pm_its_extras(self):
        self.put(os.path.join(self.home, "jobs", "fix-a", "intake.md"),
                 "tools: NotebookEdit\nmcp: jira\n---\n## User's words\nfix a\n")
        self.advance("fix-a", "working")
        code, out = self.run_cli("job", "work", "fix-a", "--tools", "LSP", "--plugins", "lint@x")
        self.assertEqual(code, 0, self.err)
        self.assertIn("job revive fix-a --fresh", out["extras_note"])
        self.assertEqual(out["extras"], {"tools": ["NotebookEdit", "LSP"], "mcp": ["jira"], "plugins": ["lint@x"]})
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["extras"], {"tools": ["LSP"], "plugins": ["lint@x"]})
        self.assertEqual(oke.job_pm_running("fix-a"), "spawned")
        argv = self.rt.started[-1][2]
        if "--tools" in argv:  # lean launch: the session's own tool list
            tools = argv[argv.index("--tools") + 1].split(",")
            self.assertIn("NotebookEdit", tools)
            self.assertIn("LSP", tools)


class TestParallelWorkers(JobPmBase):
    def worked(self, text):
        oke.stdin_text, was = (lambda: text), oke.stdin_text
        try:
            return self.run_cli(*self.by(["job", "worked", "fix-a", "--text", "-"]))
        finally:
            oke.stdin_text = was

    def test_every_workers_report_of_this_work_is_read(self):
        self.advance("fix-a", "working")
        folder = oke.child_folder("fix-a", "worker")
        self.assertEqual(self.run_cli("job", "work", "fix-a")[0], 0, self.err)
        code, out = self.worked("type: done\n---\n## To check\n- the login form\n")
        self.assertTrue(out["report"].endswith("/report-1.md"))
        code, out = self.worked("type: done\n---\n## To check\n- the signup form\n")
        self.assertTrue(out["report"].endswith("/report-2.md"))
        self.assertIn("signup", io.open(os.path.join(folder, "report.md"), encoding="utf-8").read())  # the last
        notes = [n[1] for n in oke.job_notes("fix-a")]
        self.assertEqual(notes, ["the login form", "the signup form"])
        pointers = "\n".join(oke.review_pointers("fix-a", self.repo, None))
        self.assertIn("report-1.md", pointers)
        self.assertIn("report-2.md", pointers)
        self.assertIn("reports: ", oke.CONTINUE_TEXT % ("fix-a", oke.reports_named("fix-a")))
        # the next work starts over: the earlier reports are not this work's, report.md (the last of them) neither
        old = time.time() - 10
        for name in ("report-1.md", "report-2.md", "report.md"):
            os.utime(os.path.join(folder, name), (old, old))
        self.assertEqual(self.run_cli("job", "work", "fix-a")[0], 0, self.err)
        self.assertEqual(oke.work_reports(folder), [])
        self.assertNotIn("report.md", "\n".join(oke.review_pointers("fix-a", self.repo, None)))
        code, out = self.worked("type: done\n---\nagain\n")
        self.assertTrue(out["report"].endswith("/report-1.md"))
        self.assertEqual([os.path.basename(p) for p in oke.work_reports(folder)], ["report-1.md"])


class TestCloseFailures(JobPmBase):
    def test_archive_and_cancel_name_a_job_pm_the_runtime_did_not_close(self):
        self.record()
        self.rt.live = [("fix-a", "s-old")]
        self.rt.close = lambda place: (_ for _ in ()).throw(HerdrError("busy", "no"))
        self.assertEqual(self.as_orchestrator(["job", "cancel", "fix-a"]), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["not_closed"], ["fix-a-id"])
        self.assertTrue(out["tell"].startswith("SendMessage fix-a: Job fix-a was cancelled"))


class TestPlacedAtIntake(JobPmBase):
    """Where a job works is settled at intake, before its first `job give`: its PM starts there and never moves."""

    def test_herdr_puts_a_worktree_in_its_own_child_space_and_a_main_checkout_in_the_repositorys(self):
        rt = runtime_herdr.HerdrRuntime()
        opened, spaces = [], []
        rt.open_worktree = lambda root, path, label: opened.append((root, path, label)) or {"place": "w5:p1"}
        rt.repo_space = lambda repo, workspaces=None, made=None: spaces.append(repo) or "w2"
        was = runtime_herdr.main_checkout, runtime_herdr.toplevel
        self.addCleanup(setattr, runtime_herdr, "main_checkout", was[0])
        self.addCleanup(setattr, runtime_herdr, "toplevel", was[1])
        runtime_herdr.main_checkout = lambda path: "/r/repo"
        runtime_herdr.toplevel = lambda path: path
        # a linked worktree (one OKe made at intake, or one the user named as the path): its own workspace
        self.assertEqual(rt.repo_tab("/r/repo/.claude/worktrees/oke-fix-a", "fix-a"), "w5:p1")
        self.assertEqual(opened, [("/r/repo", "/r/repo/.claude/worktrees/oke-fix-a", "fix-a")])
        # the main checkout (in place): a tab in the repository's own workspace, never one found by a pane
        self.fake({"tab create": [{"stdout": json.dumps({"result": {"root_pane": {"pane_id": "w2:p4"}}})}]})
        self.assertEqual(rt.repo_tab("/r/repo", "fix-a"), "w2:p4")
        self.assertEqual(spaces, ["/r/repo"])
        self.assertIn(["tab", "create", "--workspace", "w2", "--cwd", "/r/repo", "--label", "fix-a", "--no-focus"],
                      self.calls())

    def worktree(self, *extra):
        self.advance("fix-a", "planning")
        return self.run_cli("worktree", "fix-a", *extra)

    def test_a_worktree_made_at_intake_is_where_the_job_pm_starts(self):
        code, out = self.worktree()
        self.assertEqual(code, 0, self.err)
        self.assertNotIn("next", out)  # no PM yet: nothing to start again
        wt = oke.load_state()["jobs"]["fix-a"]["worktree"]["path"]
        self.assertEqual(oke.normalize_path(oke.job_cwd(oke.load_state()["jobs"]["fix-a"])), oke.normalize_path(wt))
        self.assertEqual(oke.job_pm_running("fix-a"), "spawned")
        self.assertEqual(oke.normalize_path(self.rt.started[-1][1]), oke.normalize_path(wt))
        self.assertEqual(oke.normalize_path(oke.load_state()["jobs"]["fix-a"]["session"]["cwd"]), oke.normalize_path(wt))

    def test_a_worktree_after_the_job_pm_started_is_refused_unless_forced(self):
        self.assertEqual(oke.job_pm_running("fix-a"), "spawned")  # in place: the main checkout
        self.assertEqual(oke.normalize_path(self.rt.started[-1][1]), oke.normalize_path(self.repo))
        code, out = self.worktree()
        self.assertEqual(code, 1)
        self.assertIn("where a job works is set at intake", self.err)
        self.assertFalse(oke.load_state()["jobs"]["fix-a"].get("worktree"))
        code, out = self.worktree("--force")
        self.assertEqual(code, 0, self.err)
        self.assertIn("job revive fix-a --fresh", out["next"])
        # it resumes where it started; a fresh one starts in the worktree
        self.rt.live = []
        self.assertEqual(oke.job_pm_running("fix-a"), "resumed")
        self.assertEqual(oke.normalize_path(self.rt.started[-1][1]), oke.normalize_path(self.repo))
        self.rt.live = []
        self.assertEqual(oke.job_pm_running("fix-a", fresh=True), "spawned")
        wt = oke.load_state()["jobs"]["fix-a"]["worktree"]["path"]
        self.assertEqual(oke.normalize_path(self.rt.started[-1][1]), oke.normalize_path(wt))

    def test_a_user_named_worktree_is_the_job_pms_folder(self):
        other = self.path("named")
        oke.run_timed(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "mine", other])
        self.assertEqual(self.cli("job", "path", "fix-a", other), 0, self.err)
        info = oke.load_state()["jobs"]["fix-a"]
        self.assertEqual(oke.normalize_path(oke.job_cwd(info)), oke.normalize_path(other))
        self.assertEqual(oke.job_pm_running("fix-a"), "spawned")
        self.assertEqual(oke.normalize_path(self.rt.started[-1][1]), oke.normalize_path(other))
        self.assertTrue(self.rt.placed[-1]["git"])

    def test_a_pathless_and_a_direct_job(self):
        self.assertIsNone(oke.job_cwd({"pm": self.role}))
        plain = self.path("plain")
        os.makedirs(plain)
        self.assertEqual(oke.normalize_path(oke.job_cwd({"path": plain, "direct": True})), oke.normalize_path(plain))
        self.assertFalse(oke.job_place("x", {"path": plain, "direct": True, "git_key": "k"})["git"])

    def test_a_failed_resume_starts_fresh_where_a_fresh_one_belongs_and_records_it(self):
        self.assertEqual(self.cli("job", "new", "ask-b", "--pm", self.role), 0, self.err)
        self.assertEqual(oke.job_pm_running("ask-b"), "spawned")  # no path: the role's folder
        self.rt.live = []
        self.assertEqual(self.cli("job", "path", "ask-b", self.repo), 0, self.err)
        self.rt.refuse_resume = True
        self.assertEqual(oke.job_pm_running("ask-b"), "spawned")
        self.assertIsNone(self.rt.placed[-2]["cwd"])  # the resume's place: where it started
        self.assertEqual(oke.normalize_path(self.rt.placed[-1]["cwd"]), oke.normalize_path(self.repo))
        self.assertEqual(oke.normalize_path(oke.load_state()["jobs"]["ask-b"]["session"]["cwd"]),
                         oke.normalize_path(self.repo))


class TestCleanAfterItsPm(JobPmBase):
    def setUp(self):
        JobPmBase.setUp(self)
        wt = self.path("wt")
        os.makedirs(wt)
        subprocess.run(["git", "init", "-q", wt], check=True)  # a worktree is a checkout git reads
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="done", handover="later", worktree={"path": wt})
        oke.save_state(s)
        self.record(session="s-me", cwd=wt)
        self.rt.live = [("fix-a", "s-me")]
        self.cleaned = []
        was = oke.clean_result
        self.addCleanup(setattr, oke, "clean_result", was)
        oke.clean_result = lambda job, force=False: self.cleaned.append((job, force)) or (None, {"job": job})

    def test_the_pms_own_clean_waits_until_it_is_closed(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-me"
        try:
            code, out = self.run_cli("job", "clean", "fix-a")
        finally:
            del os.environ["CLAUDE_CODE_SESSION_ID"]
        self.assertEqual((code, out["result"]), (0, "deferred"), self.err)
        self.assertEqual(self.cleaned, [])
        self.assertEqual(oke.load_state()["closing"][0]["agent"], "fix-a")  # it closes once its turn ended
        oke.clean_later()
        self.assertEqual(self.cleaned, [])  # it still runs there
        oke.close_later()
        self.assertEqual(self.rt.closed, ["fix-a-id"])
        oke.clean_later()
        self.assertEqual(self.cleaned, [("fix-a", False)])
        self.assertNotIn("cleans", oke.load_state())

    def test_a_clean_that_would_be_refused_is_refused_at_once(self):
        # seen live: a queued clean was promised ("OKe removes it once the PM closes"), then refused over the
        # test run's __pycache__/ in the worktree
        wt = oke.load_state()["jobs"]["fix-a"]["worktree"]["path"]
        self.put(os.path.join(wt, "__pycache__", "a.pyc"), "x")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-me"
        try:
            code = self.cli("job", "clean", "fix-a")
        finally:
            del os.environ["CLAUDE_CODE_SESSION_ID"]
        self.assertEqual(code, 1)
        self.assertIn("in no commit", self.err)
        self.assertNotIn("cleans", oke.load_state())
        # a queued clean says the same in what becomes of the worktree
        s = oke.load_state()
        s["cleans"] = [{"job": "fix-a", "force": False, "at": 1}]
        self.assertIn("in no commit", oke.goes_with_pm("fix-a", s["jobs"]["fix-a"], s))
        s["cleans"] = [{"job": "fix-a", "force": True, "at": 1}]
        self.assertIsNone(oke.goes_with_pm("fix-a", s["jobs"]["fix-a"], s))

    def test_the_orchestrators_clean_closes_the_pm_first(self):
        code = self.as_orchestrator(["job", "clean", "fix-a", "--force"])
        self.assertEqual(code, 0, self.err)
        self.assertEqual(self.rt.closed, ["fix-a-id"])
        self.assertEqual(self.cleaned, [("fix-a", True)])


class TestOwnReports(JobPmBase):
    def setUp(self):
        JobPmBase.setUp(self)
        self.advance("fix-a", "working")
        self.put(os.path.join(self.repo, "a.py"), "x = 1\n")
        self.assertEqual(self.run_cli("job", "review", "fix-a", "--files", "a.py")[0], 0, self.err)
        was = oke.stdin_text
        self.addCleanup(setattr, oke, "stdin_text", was)
        oke.stdin_text = lambda: "type: done\n---\nfine\n"

    def test_a_verdict_needs_a_running_reviewer_of_the_round(self):
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1"), 1)
        self.assertIn("only the round's oke:reviewer subagent", self.err)
        self.subagent("oke:worker", "w-1")
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "w-1:k-w-1"), 1)
        self.assertIn("w-1 is no running oke:reviewer", self.err)
        self.subagent("oke:reviewer", "rv-old", ended=5)
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "rv-old:k-rv-old"), 1)
        self.subagent("oke:reviewer", "rv-1")
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "2", "--by", "rv-1:k-rv-1"), 1)
        self.assertIn("round 2 is not job fix-a's review round now (1)", self.err)
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--by", "rv-1:k-rv-1"), 1)  # no round given
        # its id without its key, or with another key: refused (OKe keeps the key's hash, never the key)
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "rv-1"), 1)
        self.assertIn("key does not match", self.err)
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "rv-1:guess"), 1)
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "rv-1:k-rv-1"), 0, self.err)

    def test_a_work_report_needs_a_running_worker(self):
        self.assertEqual(self.cli("job", "worked", "fix-a"), 1)
        self.assertIn("only an oke:worker subagent", self.err)
        self.subagent("oke:reviewer", "rv-1")
        self.assertEqual(self.cli("job", "worked", "fix-a", "--by", "rv-1:k-rv-1"), 1)
        self.subagent("oke:worker", "w-1")
        self.assertEqual(self.cli("job", "worked", "fix-a", "--by", "w-1:k-w-1"), 0, self.err)

    def test_a_verdict_is_refused_when_what_the_round_reads_changed(self):
        self.subagent("oke:reviewer", "rv-1")
        seal = oke.load_state()["jobs"]["fix-a"]["review_seal"]
        round_file = [p for p in seal if p.endswith("assignment-1.md")][0]
        self.assertTrue(any(p.endswith("/plan.md") for p in seal))
        with io.open(round_file, "a", encoding="utf-8") as f:
            f.write(u"\nThe PM thinks this is fine.\n")
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "rv-1:k-rv-1"), 1)
        self.assertIn("changed after `job review`", self.err)
        self.assertIn("assignment-1.md", self.err)
        # a new round seals what it reads again
        self.assertEqual(self.run_cli("job", "review", "fix-a", "--files", "a.py")[0], 0, self.err)
        self.subagent("oke:reviewer", "rv-2")
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "rv-2:k-rv-2"), 0, self.err)

    def test_a_plan_written_after_the_review_breaks_the_seal(self):
        self.subagent("oke:reviewer", "rv-1")
        self.put(os.path.join(self.home, "jobs", "fix-a", "plan.md"), "## Approach\nsize: small\n")
        self.assertEqual(self.cli("job", "verdict", "fix-a", "pass", "--round", "1", "--by", "rv-1:k-rv-1"), 1)
        self.assertIn("plan.md", self.err)


class TestRoleChangesWithLivePms(JobPmBase):
    def setUp(self):
        JobPmBase.setUp(self)
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="done", handover="later")  # done, its PM kept for the user's questions
        oke.save_state(s)
        self.record(cwd=oke.pm_dir(self.role))
        self.rt.live = [("fix-a", "s-old")]

    def test_rename_is_refused_while_a_job_pm_of_the_role_runs(self):
        self.assertEqual(self.cli("pm", "rename", self.role, "renamed"), 1)
        self.assertIn("still has job PMs running: fix-a", self.err)
        self.rt.live = []
        self.assertEqual(self.cli("pm", "rename", self.role, "renamed"), 0, self.err)

    def test_remove_closes_the_roles_job_pms_before_it_moves_its_folders(self):
        order = []
        was_move, was_close = oke.move_folders, self.rt.close
        self.addCleanup(setattr, oke, "move_folders", was_move)
        oke.move_folders = lambda pairs: order.append("move") or was_move(pairs)
        self.rt.close = lambda place: order.append("close") or was_close(place)
        self.assertEqual(self.cli("pm", "remove", self.role), 0, self.err)
        self.assertEqual(order, ["close", "move"])


class TestClosingPm(JobPmBase):
    def test_a_closing_job_pm_is_still_its_jobs_pm_until_it_closes(self):
        self.record(session="s-me", pane="session:s-me")
        self.rt.live = [("fix-a", "s-me")]
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-me"
        try:
            self.assertIsNone(oke.close_job_pm("fix-a"))
        finally:
            del os.environ["CLAUDE_CODE_SESSION_ID"]
        s = oke.load_state()
        s["jobs"].pop("fix-a")  # archived meanwhile
        oke.save_state(s)
        import shutil
        shutil.rmtree(os.path.join(self.home, "jobs", "fix-a"))
        code, out = self.run_cli("tick", "--pane", "session:s-me")
        self.assertEqual(code, 0, self.err)
        self.assertEqual((out["role"], out["agent"], out["job_info"]), ("pm", "fix-a", {}))
        self.assertIsNone(out["folder"])  # no archive here: the mod writes nothing
        moved = os.path.join(self.home, "archive", "fix-a-20261211-120000", "pm")
        os.makedirs(moved)
        code, out = self.run_cli("tick", "--pane", "session:s-me")
        self.assertEqual(oke.normalize_path(out["folder"]), oke.normalize_path(moved))
