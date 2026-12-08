"""A job's worker and reviewer as sessions of their own: `job work`, `job review`, `job verdict`, `job worked`."""
import io
import json
import time
import os

from test_pm_jobs import PmJobBase
import basic
import oke


class FakeRuntime(object):
    name = "bg"

    def __init__(self):
        self.live = []
        self.started = []
        self.closed = []

    def agents(self):
        return [{"name": n, "pane_id": n + "-id", "agent_status": "idle", "agent_session": {"value": s}}
                for n, s in self.live]

    def start(self, name, place, argv, prompt, trusted, registered=lambda: None):
        sid = argv[argv.index("--session-id") + 1] if "--session-id" in argv else "s-resumed"
        self.started.append((name, place, argv, prompt))
        self.live.append((name, sid))
        registered()
        return {"name": name, "pane_id": name + "-id", "agent_session": {"value": sid}}

    def close(self, place):
        self.closed.append(place)
        self.live = [(n, s) for n, s in self.live if n + "-id" != place]

    def new_tab(self, cwd, label, near=None):
        return cwd


class ChildBase(PmJobBase):
    def setUp(self):
        PmJobBase.setUp(self)
        self.rt = FakeRuntime()
        was_places, was_named = oke.places, oke.runtime_named
        self.addCleanup(setattr, oke, "places", was_places)
        self.addCleanup(setattr, oke, "runtime_named", was_named)
        oke.places = lambda: self.rt
        oke.runtime_named = lambda name: self.rt if name == "bg" else was_named(name)
        s = oke.load_state()
        s["jobs"]["fix-a"]["path"] = self.repo
        oke.save_state(s)

    def run_cli(self, *args, **kw):
        stdin = kw.get("stdin")
        was = oke.stdin_text
        if stdin is not None:
            oke.stdin_text = lambda: stdin
        try:
            code = self.cli(*args)
        finally:
            oke.stdin_text = was
        return code, (json.loads(self.out) if self.out.strip() else None)


class TestWork(ChildBase):
    def test_the_worker_starts_once_bound_to_its_pm(self):
        code, out = self.run_cli("job", "work", "fix-a")
        self.assertEqual(code, 0, self.err)
        self.assertEqual(out["worker"], "fix-a")
        name, place, argv, prompt = self.rt.started[0]
        self.assertIn("worker for job fix-a (PM pm-toy, reviewer fix-a-rv;", prompt)
        self.assertIn("Your PM sends you the job with SendMessage: wait for it.", prompt)
        sid = argv[argv.index("--session-id") + 1]
        self.assertEqual((basic.read_session(oke, sid) or {}).get("pm"), "pm-toy")
        settings = argv[argv.index("--settings") + 1]
        with io.open(settings, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["env"]["OKE_TEAM"], "")  # over the PM's: basic mode gives it the PM's memory
        self.assertIn("Agent", argv[argv.index("--tools") + 1].split(","))  # subagent-driven: a subagent per step
        # its PM's wikis are its system prompt; the session-start hook adds none
        with io.open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8") as f:
            self.assertIn("## Memory snapshot", f.read())
        folder = os.path.join(oke.oke_home(), "jobs", "fix-a", "fix-a-w")
        self.assertEqual(basic.child_role({"OKE_FOLDER": folder}), "worker")
        self.assertEqual(basic.child_role({"OKE_FOLDER": folder + "/../fix-a-rv"}), "reviewer")
        self.assertIsNone(basic.child_role({}))
        rec = oke.load_state()["jobs"]["fix-a"]["worker"]
        self.assertEqual((rec["agent"], rec["session"]), ("fix-a", sid))
        code, out = self.run_cli("job", "work", "fix-a")  # it runs: the PM messages it
        self.assertEqual((code, out.get("alive"), len(self.rt.started)), (0, True, 1))

    def test_a_worker_in_a_herdr_tab_gets_its_session_name(self):
        self.rt.name = "herdr"
        self.run_cli("job", "work", "fix-a")
        argv = self.rt.started[0][2]
        self.assertEqual(argv[argv.index("--name") + 1], "fix-a")  # the reviewer messages it by name

    def test_a_dead_worker_resumes_its_conversation(self):
        self.run_cli("job", "work", "fix-a")
        sid = oke.load_state()["jobs"]["fix-a"]["worker"]["session"]
        self.rt.live = []
        self.run_cli("job", "work", "fix-a")
        argv = self.rt.started[1][2]
        self.assertEqual(argv[argv.index("--resume") + 1], sid)
        self.assertEqual(oke.load_state()["jobs"]["fix-a"]["worker"]["session"], "s-resumed")

    def test_a_worker_whose_resume_fails_starts_fresh(self):
        self.run_cli("job", "work", "fix-a")
        self.rt.live = []
        start = self.rt.start

        def no_resume(name, place, argv, prompt, trusted, registered=lambda: None):
            if "--resume" in argv:
                raise oke.HerdrError("agent_not_ready", "no conversation")
            return start(name, place, argv, prompt, trusted, registered)
        self.rt.start = no_resume
        code, out = self.run_cli("job", "work", "fix-a")
        self.assertEqual(code, 0, self.err)
        self.assertIn("--session-id", self.rt.started[-1][2])
        self.assertIn("dead", [e["kind"] for e in oke.read_feedback()])

    def test_its_record_is_saved_before_the_start_so_a_cut_off_start_leaves_it_known(self):
        start = self.rt.start
        seen = []

        def look(name, place, argv, prompt, trusted, registered=lambda: None):
            seen.append((oke.load_state()["jobs"]["fix-a"].get("worker") or {}).get("agent"))
            return start(name, place, argv, prompt, trusted, registered)
        self.rt.start = look
        self.run_cli("job", "work", "fix-a")
        self.assertEqual(seen, ["fix-a"])

    def test_a_running_session_of_its_name_that_oke_lost_is_adopted(self):
        # seen live: an Esc in the PM's `job work` after the session came up and before its record was saved
        self.rt.live = [("fix-a", "s-orphan")]
        code, out = self.run_cli("job", "work", "fix-a")
        self.assertEqual((code, out.get("alive"), self.rt.started), (0, True, []), self.err)
        rec = oke.load_state()["jobs"]["fix-a"]["worker"]
        self.assertEqual((rec["agent"], rec["pane"], rec["session"]), ("fix-a", "fix-a-id", "s-orphan"))

    def test_a_restart_never_types_into_the_tab_its_dead_session_ran_in(self):
        # seen live: a claude killed in a pane garbles its shell; the start typed there never ran
        self.rt.name = "herdr"
        self.rt.place_exists = lambda place: True
        tabs = []
        self.rt.new_tab = lambda cwd, label, near=None: tabs.append(label) or "w9:p%d" % len(tabs)
        s = oke.load_state()
        s["jobs"]["fix-a"]["worktree"] = {"path": self.repo, "place": "w9:p0"}
        oke.save_state(s)
        self.run_cli("job", "work", "fix-a")
        self.assertEqual(self.rt.started[0][1], "w9:p0")  # the first start: the worktree's own pane
        s = oke.load_state()
        s["jobs"]["fix-a"]["worker"]["pane"] = "w9:p0"  # where herdr ran it
        oke.save_state(s)
        self.rt.live = []
        self.run_cli("job", "work", "fix-a")
        self.assertEqual(self.rt.started[1][1], "w9:p1")  # the restart: a new tab
        self.assertNotIn("w9:p0", self.rt.closed)  # the worktree's own pane stays (it roots the worktree)
        rec = oke.load_state()["jobs"]["fix-a"]["worker"]
        self.assertEqual(rec["pane"], "fix-a-id")
        self.rt.live = []
        self.run_cli("job", "work", "fix-a")
        self.assertIn("fix-a-id", self.rt.closed)  # a dead session's own tab closes before the next start

    def test_it_starts_empty_with_its_rules_and_waits_for_its_pm(self):
        code, out = self.run_cli("job", "work", "fix-a", "--mcp", "codegraph")
        self.assertIn("SendMessage fix-a `[fix-a] work:`", out["tell"])  # the PM sends the job
        path = os.path.join(oke.oke_home(), "jobs", "fix-a", "fix-a-w", "assignment.md")
        with io.open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("mcp: codegraph", text)
        self.assertNotIn("job review", text)  # who it is only: no rules, no job
        argv = self.rt.started[0][2]
        with io.open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8") as f:
            rules = f.read()
        self.assertIn("job review <job>` (a job in place adds `--files", rules)
        self.assertIn("job worked <job>", rules)
        self.assertIn("never a script, note or scratch file you made for yourself", rules)
        self.assertNotIn("name: worker", rules)  # the subagent's frontmatter is not its prompt



class TestChildAlerts(ChildBase):
    """What a PM's mod tells it about its workers and reviewers: never by time."""

    def keys(self):
        return [a["key"].split(":")[0] for a in oke.child_alerts("pm-toy")]

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def pm_report(self, kind, on="worker fix-a"):
        folder = oke.pm_job_dir("fix-a")
        self.put(os.path.join(folder, "assignment.md"), "seq: 2\n---\n")
        self.put(os.path.join(folder, "report.md"), "type: %s\nseq: 2\non: %s\n---\n" % (kind, on))

    def test_an_idle_worker_its_pm_waits_on_is_named(self):
        self.run_cli("job", "work", "fix-a")
        self.assertEqual(self.keys(), [])  # no PM report waits on it
        self.pm_report("waiting")
        self.assertEqual(self.keys(), ["idle"])
        # a report of its own from earlier changes nothing: the PM sent it new work since (seen live)
        worker = os.path.join(oke.oke_home(), "jobs", "fix-a", "fix-a-w", "report.md")
        self.put(worker, "type: done\nseq: 1\n---\n")
        self.assertEqual(self.keys(), ["idle"])
        self.pm_report("done")
        self.assertEqual(self.keys(), [])  # the PM went on: nothing waits
        self.pm_report("waiting", on="work subagent a1")
        self.assertEqual(self.keys(), [])  # a subagent: the orchestrator's watch has it
        self.pm_report("waiting", on="job fix-b")
        self.assertEqual(self.keys(), [])  # another job, not this worker

    def test_the_idle_alert_is_told_again_only_after_the_worker_worked_a_while(self):
        self.run_cli("job", "work", "fix-a")
        self.pm_report("waiting")
        alerts = oke.child_alerts("pm-toy")
        self.assertEqual([(a["key"], a.get("rearm")) for a in alerts], [("idle:fix-a:2", oke.IDLE_REARM)])

    def test_a_working_worker_is_never_named_however_long_it_runs(self):
        self.run_cli("job", "work", "fix-a")
        self.rt.agents = lambda: [{"name": "fix-a", "pane_id": "fix-a-id", "agent_status": "working",
                                   "agent_session": {"value": "s"}}]
        self.assertEqual(self.keys(), [])

    def test_a_gone_worker_is_named_with_how_to_start_it_again(self):
        self.run_cli("job", "work", "fix-a")
        self.rt.live = []
        alerts = oke.child_alerts("pm-toy")
        self.assertEqual([a["key"] for a in alerts], ["gone:fix-a:worker"])
        self.assertIn("$OKE job work fix-a", alerts[0]["text"])

    def test_a_runtime_that_cannot_answer_says_nothing(self):
        self.run_cli("job", "work", "fix-a")

        def down():
            raise oke.HerdrError("herdr_unavailable", "down")
        self.rt.agents = down
        # nothing to tell, and the tick holds the job: not read is neither there nor gone
        self.assertEqual(oke.child_alerts("pm-toy"), [{"key": "hold:fix-a", "hold": True}])


class TestConsultAlerts(ChildBase):
    """A PM waiting on a PM it consults (`on: pm <b>`) hears when that PM sits idle or is gone: never by time."""

    def setUp(self):
        ChildBase.setUp(self)
        s = oke.load_state()
        for name in ("web", "docs"):
            s["pms"][name] = {"pm": {"agent": name, "pane": name + "-id", "session": "s-" + name}, "places": []}
        oke.save_state(s)
        self.rt.live = [("web", "s-web"), ("docs", "s-docs")]

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def pm_report(self, kind, on, seq=2):
        folder = oke.pm_job_dir("fix-a")
        self.put(os.path.join(folder, "assignment.md"), "seq: 2\n---\n")
        self.put(os.path.join(folder, "report.md"), "type: %s\nseq: %d\non: %s\n---\n" % (kind, seq, on))

    def alerts(self):
        return [a for a in oke.child_alerts("pm-toy") if a["key"].startswith("consult")]

    def test_an_idle_consulted_pm_is_named_with_one_more_ask(self):
        self.pm_report("waiting", "pm web")
        alerts = self.alerts()
        self.assertEqual([a["key"] for a in alerts], ["consult:fix-a:2:web:0"])
        self.assertIn("PM web", alerts[0]["text"])
        self.assertIn("once more", alerts[0]["text"])

    def test_after_a_reminder_it_says_to_plan_without_the_answer(self):
        self.pm_report("waiting", "pm web (reminded)")
        alerts = self.alerts()
        self.assertEqual([a["key"] for a in alerts], ["consult:fix-a:2:web:1"])
        self.assertIn("no answer (reminded once)", alerts[0]["text"])
        self.assertIn("## Consult", alerts[0]["text"])

    def test_a_working_consulted_pm_is_not_named(self):
        self.pm_report("waiting", "pm web")
        self.rt.agents = lambda: [{"name": "web", "pane_id": "web-id", "agent_status": "working",
                                   "agent_session": {"value": "s-web"}}]
        self.assertEqual(self.alerts(), [])

    def test_a_gone_consulted_pm_is_named_with_how_to_start_it(self):
        self.pm_report("waiting", "pm web")
        self.rt.live = [("docs", "s-docs")]
        alerts = self.alerts()
        self.assertEqual([a["key"] for a in alerts], ["consult-gone:fix-a:2:web"])
        self.assertIn("$OKE pm revive web", alerts[0]["text"])

    def test_each_pm_waited_on_is_named(self):
        self.pm_report("waiting", "pm web, docs")
        self.assertEqual(sorted(a["key"] for a in self.alerts()), ["consult:fix-a:2:docs:0", "consult:fix-a:2:web:0"])
        self.pm_report("waiting", "pm web (reminded), docs")  # reminded is each PM's own
        self.assertEqual(sorted(a["key"] for a in self.alerts()), ["consult:fix-a:2:docs:0", "consult:fix-a:2:web:1"])

    def test_no_wait_no_alert(self):
        self.pm_report("done", "pm web")
        self.assertEqual(self.alerts(), [])
        self.pm_report("waiting", "pm web", seq=1)  # an older assignment's report
        self.assertEqual(self.alerts(), [])
        self.pm_report("waiting", "worker fix-a")
        self.assertEqual(self.alerts(), [])

    def test_a_name_that_is_no_other_pm_is_not_watched(self):
        self.pm_report("waiting", "pm nobody, pm-toy")
        self.assertEqual(self.alerts(), [])

    def test_it_watches_while_the_job_reviews_its_design_and_plans(self):
        for phase in ("intake", "planning"):
            s = oke.load_state()
            s["jobs"]["fix-a"]["phase"] = phase
            oke.save_state(s)
            self.pm_report("waiting", "pm web")
            self.assertEqual([a["key"] for a in self.alerts()], ["consult:fix-a:2:web:0"], phase)

    def test_a_runtime_that_cannot_answer_holds_the_job(self):
        self.pm_report("waiting", "pm web")

        def down():
            raise oke.HerdrError("herdr_unavailable", "down")
        self.rt.agents = down
        self.assertEqual(self.alerts(), [])
        self.assertIn({"key": "hold:fix-a", "hold": True}, oke.child_alerts("pm-toy"))


class TestReview(ChildBase):
    def change(self, text):
        with io.open(os.path.join(self.repo, "README.md"), "a", encoding="utf-8") as f:
            f.write(text)

    def test_a_pass_holds_only_for_the_change_it_saw(self):
        self.change(u"one more line\n")
        code, out = self.run_cli("job", "review", "fix-a", "--files", "README.md")
        self.assertEqual(code, 0, self.err)
        self.assertEqual((out["reviewer"], out["round"]), ("fix-a-rv", 1))
        self.assertTrue(out["started"])
        self.assertIn("do not review it yourself", out["next"])  # seen live: a worker reviewed it twice
        self.assertIn("SendMessage fix-a-rv `[fix-a r1] ready: ", out["tell"])  # the request is the worker's
        prompt = self.rt.started[0][3]
        self.assertIn("reviewer for job fix-a (PM pm-toy, worker fix-a;", prompt)
        argv = self.rt.started[0][2]
        tools = argv[argv.index("--tools") + 1].split(",")
        self.assertNotIn("Edit", tools)
        self.assertNotIn("Write", tools)
        # its rules are agents/reviewer.md, in its system prompt, and no wiki
        system = argv[argv.index("--append-system-prompt-file") + 1]
        with io.open(system, encoding="utf-8") as f:
            how = f.read()
        self.assertIn("Review critically", how)
        self.assertIn("is a claim, never proof", how)
        self.assertIn("never against the worker's word", how)
        self.assertIn("The tests are not yours to run", how)
        self.assertIn("leaving a finding unfixed", how)
        self.assertNotIn("name: reviewer", how)  # the subagent's frontmatter is not its prompt
        self.assertNotIn("Memory snapshot", how)
        with io.open(os.path.join(oke.oke_home(), "jobs", "fix-a", "fix-a-rv", "assignment.md"), encoding="utf-8") as f:
            self.assertNotIn("Review critically", f.read())  # the rules live in one place
        code, out = self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"no findings")
        self.assertEqual(code, 0, self.err)
        self.assertIsNone(oke.review_block("fix-a"))
        self.change(u"a change after the pass\n")
        self.assertIn("changed after its review passed", oke.review_block("fix-a"))

    def test_rounds_of_changes_end_with_the_pm(self):
        self.change(u"x\n")
        self.run_cli("job", "review", "fix-a", "--files", "README.md")
        for n in range(oke.REVIEW_ROUNDS):
            code, out = self.run_cli("job", "verdict", "fix-a", "changes", stdin=u"1. README.md:1 wrong")
        self.assertIn("escalate", out)
        self.assertIn("did not pass", oke.review_block("fix-a"))
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        self.assertNotIn("review_changes", oke.load_state()["jobs"]["fix-a"])  # a new cycle counts from 0

    def test_a_steps_pass_is_not_the_jobs(self):
        self.change(u"x\n")
        self.assertEqual(self.run_cli("job", "review", "fix-a", "--files", "README.md", "--step", "two")[0], 1)
        self.run_cli("job", "review", "fix-a", "--files", "README.md", "--step", "1/2")
        with io.open(os.path.join(oke.oke_home(), "jobs", "fix-a", "fix-a-rv", "assignment.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("reviews step 1/2 of the plan only", text)
        self.assertNotIn("review pass`", text)  # a step's pass goes to the worker only
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        self.assertIn("covered step 1/2 only", oke.review_block("fix-a"))
        self.run_cli("job", "review", "fix-a", "--files", "README.md")  # the final review
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        self.assertIsNone(oke.review_block("fix-a"))

    def test_the_users_own_edit_keeps_an_in_place_pass(self):
        self.change(u"x\n")
        self.run_cli("job", "review", "fix-a", "--files", "README.md")
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        with io.open(os.path.join(self.repo, "notes.txt"), "w", encoding="utf-8") as f:
            f.write(u"the user's own file")
        self.assertIsNone(oke.review_block("fix-a"))


class TestWorked(ChildBase):
    def test_a_report_needs_its_type_and_rule(self):
        self.assertEqual(self.run_cli("job", "worked", "fix-a", stdin=u"all good")[0], 1)
        code, out = self.run_cli("job", "worked", "fix-a", stdin=u"type: done\n---\n## Summary\nfixed\n")
        self.assertEqual(code, 0, self.err)
        with io.open(out["report"], encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("type: done"))

    def test_the_sessions_close_with_the_job(self):
        self.run_cli("job", "work", "fix-a")
        oke.stop_children("fix-a")
        self.assertEqual(self.rt.closed, ["fix-a-id"])

    def child_files(self):
        w, rv = oke.child_folder("fix-a", "worker"), oke.child_folder("fix-a", "reviewer")
        for d in (w, rv):
            if not os.path.isdir(d):
                os.makedirs(d)
        with io.open(os.path.join(w, "todos.json"), "w", encoding="utf-8") as f:
            json.dump([{"id": "1", "content": "add neg", "status": "completed"},
                       {"id": "2", "content": "test neg", "status": "in_progress"},
                       {"id": "3", "content": "run the check", "status": "pending"}], f)
        with io.open(os.path.join(w, "board.md"), "w", encoding="utf-8") as f:
            f.write(u"## Decision needed\nnone\n## Blocked\nnone\n## To check\n- run it on the real simulator: "
                    u"the test is a mock\n")
        with io.open(os.path.join(rv, "report.md"), "w", encoding="utf-8") as f:
            f.write(u"agent: fix-a-rv\n---\nverdict: pass\n1. fine\n## To check\n- the timeout on a slow disk\n")

    def test_the_card_shows_the_workers_steps_and_notes_and_the_handover_asks_them(self):
        self.run_cli("job", "work", "fix-a")
        self.child_files()
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "working"
        oke.save_state(s)
        job = [j for repo in oke.board_tree(oke.load_state(), self.rt.agents()) for j in repo["jobs"]
               if j["job"] == "fix-a"][0]
        self.assertEqual(job["flow"]["by"], "worker")
        self.assertEqual([t["status"] for t in job["flow"]["tasks"]], ["completed", "in_progress", "pending"])
        self.assertEqual(job["now"], "test neg")
        self.assertEqual(job["notes"], [["check", "run it on the real simulator: the test is a mock", "worker"],
                                        ["check", "the timeout on a slow disk", "reviewer"]])
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="done", handover="waiting")
        oke.save_state(s)
        job = [j for repo in oke.board_tree(oke.load_state(), self.rt.agents()) for j in repo["jobs"]
               if j["job"] == "fix-a"][0]
        self.assertEqual(len(job["notes"]), 2)  # a job waiting for its handover keeps them
        notes = oke.handover_choices("fix-a", oke.load_state()["jobs"]["fix-a"])["notes"]
        self.assertEqual(notes[0], {"kind": "check", "text": "run it on the real simulator: the test is a mock"})

    def test_a_list_and_notes_from_an_earlier_round_show_nothing(self):
        self.run_cli("job", "work", "fix-a")
        self.child_files()
        later = time.time() + 5
        for role in ("worker", "reviewer"):
            path = os.path.join(oke.child_folder("fix-a", role), "assignment.md")
            with io.open(path, "a", encoding="utf-8") as f:
                f.write(u"x")
            os.utime(path, (later, later))  # the next round's assignment
        self.assertEqual(oke.job_flow("fix-a", "working"), (None, []))

    def test_a_child_launch_names_its_folder_for_its_task_list(self):
        folder = oke.child_folder("fix-a", "worker")
        os.makedirs(folder)
        args = oke.launch_args("worker", oke.load_config(), oke.oke_home(), "plugin", folder=folder)
        settings = args[args.index("--settings") + 1]
        with io.open(settings, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["env"]["OKE_FOLDER"], folder)

    def test_the_board_shows_the_sessions_and_attach_finds_their_runtime(self):
        self.run_cli("job", "work", "fix-a")
        state = oke.load_state()
        job = [j for repo in oke.board_tree(state, self.rt.agents()) for j in repo["jobs"] if j["job"] == "fix-a"][0]
        self.assertEqual(job["sessions"], [{"role": "worker", "agent": "fix-a", "runtime": "bg", "alive": True}])
        attached = []
        self.rt.attach = lambda agent: attached.append(agent)
        self.assertEqual(self.cli("attach", "fix-a"), 0, self.err)
        self.assertEqual(attached, ["fix-a"])


class TestHandover(ChildBase):
    def worktree(self):
        import subprocess
        wt = os.path.join(self.home, "wt-fix-a")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.check_call(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "oke/fix-a", wt])
        s = oke.load_state()
        head = subprocess.check_output(["git", "-C", self.repo, "rev-parse", "HEAD"]).decode().strip()
        s["jobs"]["fix-a"]["worktree"] = {"path": wt, "start": head}
        s["jobs"]["fix-a"]["worked"] = True
        oke.save_state(s)
        return wt, g

    def keys(self):
        info = oke.load_state()["jobs"]["fix-a"]
        return [c["key"] for c in oke.handover_choices("fix-a", info)["choices"]],             oke.handover_choices("fix-a", info)["state"]

    def test_a_worktree_job_always_gets_merge_pr_later(self):
        import subprocess
        wt, g = self.worktree()
        with io.open(os.path.join(wt, "new.txt"), "w", encoding="utf-8") as f:
            f.write(u"x")
        subprocess.check_call(["git", "-C", wt, "add", "new.txt"])
        subprocess.check_call(g + ["-C", wt, "commit", "-qm", "x"])
        keys, line = self.keys()
        self.assertEqual(keys, ["revise", "merge", "pr", "later"])
        self.assertIn("1 commit ahead", line)
        self.assertIn("branch not pushed", line)
        self.assertNotIn("uncommitted", line)
        with io.open(os.path.join(wt, "left.txt"), "w", encoding="utf-8") as f:
            f.write(u"x")
        self.assertIn("uncommitted changes (left.txt)", self.keys()[1])  # it says which file
        os.remove(os.path.join(wt, "left.txt"))
        with io.open(os.path.join(wt, "new.txt"), "w", encoding="utf-8") as f:
            f.write(u"y")  # a tracked file changed: its status line starts with a space
        self.assertIn("uncommitted changes (new.txt)", self.keys()[1])
        subprocess.check_call(["git", "-C", wt, "checkout", "-q", "--", "new.txt"])
        main = oke.default_branch(self.repo)
        subprocess.check_call(g + ["-C", self.repo, "merge", "-q", "oke/fix-a"])
        keys, line = self.keys()
        self.assertEqual(keys, ["revise", "merge", "pr", "later"])  # the same: the worker judges what is left
        self.assertIn("already in %s" % main, line)

    def test_the_base_is_the_branch_the_worktree_came_from(self):
        import subprocess
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.check_call(g + ["-C", self.repo, "checkout", "-qb", "rebuild"])
        wt, _ = self.worktree()
        s = oke.load_state()
        s["jobs"]["fix-a"]["worktree"]["base_branch"] = "rebuild"
        oke.save_state(s)
        info = oke.load_state()["jobs"]["fix-a"]
        offer = oke.handover_choices("fix-a", info)
        self.assertEqual(offer["base"], "rebuild")
        self.assertIn("into rebuild", [c["label"] for c in offer["choices"] if c["key"] == "merge"][0])
        s["jobs"]["fix-a"]["worktree"].pop("base_branch")
        s["jobs"]["fix-a"]["base"] = None
        oke.save_state(s)  # a worktree from before the record: the repository's default branch
        self.assertEqual(oke.handover_choices("fix-a", oke.load_state()["jobs"]["fix-a"])["base"],
                         oke.default_branch(self.repo))


    def test_a_commit_keeps_a_worktree_jobs_pass(self):
        import subprocess
        wt, g = self.worktree()
        with io.open(os.path.join(wt, "new.txt"), "w", encoding="utf-8") as f:
            f.write(u"x")
        self.run_cli("job", "review", "fix-a")
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        self.assertIsNone(oke.review_block("fix-a"))
        subprocess.check_call(["git", "-C", wt, "add", "new.txt"])
        subprocess.check_call(g + ["-C", wt, "commit", "-qm", "x"])
        self.assertIsNone(oke.review_block("fix-a"))
        main = oke.default_branch(self.repo)
        subprocess.check_call(g + ["-C", self.repo, "merge", "-q", "--squash", "oke/fix-a"])
        subprocess.check_call(g + ["-C", self.repo, "commit", "-qm", "squash"])
        self.assertTrue(oke.squash_merged(self.repo, main, "oke/fix-a"))


    def test_a_change_after_the_pass_is_named(self):
        # seen live: a test run after the pass left cache files, and the refusal named none of them
        wt, g = self.worktree()
        with io.open(os.path.join(wt, "new.txt"), "w", encoding="utf-8") as f:
            f.write(u"x")
        self.run_cli("job", "review", "fix-a")
        self.run_cli("job", "verdict", "fix-a", "pass", stdin=u"ok")
        os.makedirs(os.path.join(wt, "cache"))
        with io.open(os.path.join(wt, "cache", "run.bin"), "w", encoding="utf-8") as f:
            f.write(u"made by a test run")
        block = oke.review_block("fix-a")
        self.assertIn("changed after its review passed: cache/run.bin.", block)
        self.assertIn("delete them and try again", block)
        import shutil
        shutil.rmtree(os.path.join(wt, "cache"))
        self.assertIsNone(oke.review_block("fix-a"))  # the run's files gone: the pass holds again

    def test_names_with_spaces_and_korean_are_compared_as_they_are(self):
        import subprocess
        wt, g = self.worktree()
        for name in (u"my file.txt", u"한.txt"):
            with io.open(os.path.join(wt, name), "w", encoding="utf-8") as f:
                f.write(u"x")
        subprocess.check_call(["git", "-C", wt, "add", "-A"])
        subprocess.check_call(g + ["-C", wt, "commit", "-qm", "x"])
        main = oke.default_branch(self.repo)
        self.assertFalse(oke.squash_merged(self.repo, main, "oke/fix-a"))  # main holds none of it
        before = oke.job_diff_hash(oke.load_state()["jobs"]["fix-a"])
        with io.open(os.path.join(wt, u"한.txt"), "w", encoding="utf-8") as f:
            f.write(u"changed after the review")
        self.assertNotEqual(oke.job_diff_hash(oke.load_state()["jobs"]["fix-a"]), before)

    def test_a_done_job_is_not_reviewed_again(self):
        s = oke.load_state()
        s["jobs"]["fix-a"]["phase"] = "done"
        oke.save_state(s)
        self.assertEqual(self.run_cli("job", "review", "fix-a")[0], 1)


    def test_only_an_offered_choice_is_taken(self):
        s = oke.load_state()
        s["jobs"]["fix-a"].update(phase="done", handover="waiting")
        oke.save_state(s)
        code, _ = self.run_cli("job", "handover", "fix-a", "pr")  # in place: no branch to open a PR from
        self.assertEqual(code, 1)
        self.assertIn("offers", self.err)


class TestWorkSubagent(ChildBase):
    def test_a_work_subagent_only_after_job_work_failed(self):
        self.assertEqual(self.run_cli("job", "subagent-ok", "fix-a")[1]["ok"], False)

        def broken(*a, **kw):
            raise oke.HerdrError("agent_not_ready", "no session")
        self.rt.start = broken
        self.assertEqual(self.run_cli("job", "work", "fix-a")[0], 1)
        self.assertEqual(self.run_cli("job", "subagent-ok", "fix-a")[1]["ok"], True)


class TestMovedPm(ChildBase):
    def test_a_pm_from_another_runtime_is_a_move_not_a_death(self):
        self.assertEqual(oke.record_runtime({"pane": "22113347"}), "bg")
        self.assertEqual(oke.record_runtime({"pane": "session:abc"}), "bg")
        self.assertEqual(oke.record_runtime({"pane": "w2c:p1"}), "herdr")
        self.assertIsNone(oke.record_runtime({"pane": None}))
        self.rt.name = "herdr"
        self.assertTrue(oke.other_era({"pane": "22113347"}))
        self.assertFalse(oke.other_era({"pane": "w1:p3"}))

    def test_okes_watch_moves_a_pm_from_the_other_runtime_instead_of_calling_it_dead(self):
        self.rt.name = "herdr"
        s = oke.load_state()
        s["pms"]["pm-toy"]["pm"]["pane"] = "22113347"  # a background session from before
        oke.save_state(s)
        moved = []
        was = oke.pm_running
        self.addCleanup(setattr, oke, "pm_running", was)
        oke.pm_running = lambda key: moved.append(key) or "resumed"
        self.assertIsNone(oke.pm_look("pm-toy", "pm-toy"))
        self.assertEqual(moved, ["pm-toy"])
        self.assertNotIn("dead", [e["kind"] for e in oke.read_feedback()])


if __name__ == "__main__":
    import unittest
    unittest.main()
