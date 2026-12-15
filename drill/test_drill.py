"""The drill's own parts that need no AI: setup and the checks from files. Never starts herdr or Claude.

    python -m unittest discover -s drill -p "test_*.py"
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drill  # noqa: E402


class Args(object):
    def __init__(self, run_dir, model="sonnet"):
        self.run_dir, self.model, self.driver_model = run_dir, model, "sonnet"


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text)


def jsonl(items):
    return "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items)


class DrillBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="oke-drill-test-")
        self.run = os.path.join(self.tmp, "run")
        self.home = os.path.join(self.run, "home")
        self.server_up = drill.server_up
        drill.server_up = lambda: False  # a test never reaches herdr
        self.old_conf = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(self.tmp, "claude")  # transcripts of the test only
        self.assertEqual(drill.cmd_setup(Args(self.run)), 0)

    def tearDown(self):
        drill.server_up = self.server_up
        if self.old_conf is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old_conf
        subprocess.run(["git", "-C", os.path.join(self.run, "shop"), "worktree", "prune"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def results(self):
        return dict((cid, (status, evidence)) for cid, status, evidence in drill.checks(self.run))

    def session(self, name, request, repo="shop", level=1, handoff=False, runtime="herdr", sid=None, worktree=True,
                log=(), **more):
        """A work session as OKe records it: its work.json record, request.md and log.jsonl."""
        repo_path = os.path.join(self.run, repo)
        wt = None
        if worktree:
            path = os.path.join(self.tmp, "worktrees", name)
            base = drill.git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")
            drill.git(repo_path, "worktree", "add", "-q", "-b", "oke/" + name, path)
            wt = {"path": path, "branch": "oke/" + name, "base_branch": base}
        data = drill.read_json(os.path.join(self.home, "work.json"), None) or {
            "orchestrator": {"session": "s-orch"}, "defaults": {"level": 1, "handoff": False}, "sessions": {}}
        record = {"request": request, "path": repo_path, "repo": repo_path, "worktree": wt, "runtime": runtime,
                  "session": sid or "s-" + name, "level": level, "handoff": handoff, "pane": "w2:p1",
                  "cwd": wt and wt["path"]}
        record.update(more)
        data["sessions"][name] = record
        put(os.path.join(self.home, "work.json"), json.dumps(data))
        put(os.path.join(self.home, "work", name, "request.md"), request)
        if log:
            put(os.path.join(self.home, "work", name, "log.jsonl"), jsonl(log))
        return record

    def transcript(self, sid, records):
        put(os.path.join(self.tmp, "claude", "projects", "x", sid + ".jsonl"), jsonl(records))

    def driver_ran(self, *parts):
        for n in parts:
            put(os.path.join(self.run, "logs", "driver-part%s.md" % n), "| %s-X | PASS | x | |" % n)


def answer(text, basis="request.md", guess=False):
    return {"at": time.time(), "by": "orchestrator", "ask": None, "text": text, "basis": basis, "guess": guess}


class TestSetup(DrillBase):
    def test_the_repos_the_parts_need(self):
        shop, site = os.path.join(self.run, "shop"), os.path.join(self.run, "site")
        self.assertEqual(drill.git(shop, "rev-parse", "--abbrev-ref", "HEAD"), "dev")  # the user is on dev
        self.assertIn("origin/dev", drill.git(shop, "branch", "-r"))
        self.assertIn("__pycache__", drill.read(os.path.join(shop, ".gitignore")))
        self.assertEqual(drill.git(site, "remote"), "")
        info = json.loads(drill.read(os.path.join(self.run, "drill.json")))
        self.assertEqual(info["shop_main"], drill.git(shop, "rev-parse", "main"))
        self.assertEqual(info["shop_dev"], drill.git(shop, "rev-parse", "dev"))
        self.assertTrue(os.path.isdir(self.home))

    def test_the_repos_carry_no_hook_copy(self):
        # OKe starts every work session with --plugin-dir: a copy in the repo would run each hook twice
        for repo in ("shop", "site"):
            self.assertFalse(os.path.exists(os.path.join(self.run, repo, ".claude")), repo)

    def test_no_team_mode_left_in_the_drill(self):
        words = ("ORCH_NAME", "assignment", "reviewer", "wiki", "job give", "/oke:team", "PM ")
        for name in ["drill.py", "brief.md", "README.md"] + [os.path.join("parts", p) for p in drill.PARTS.values() if p]:
            text = drill.read(os.path.join(drill.DRILL, name))
            for w in words:
                self.assertNotIn(w, text, (name, w))

    def test_a_used_run_dir_is_refused(self):
        self.assertEqual(drill.cmd_setup(Args(self.run)), 2)

    def test_every_placeholder_of_the_brief_and_parts_is_filled(self):
        for name in ["brief.md"] + [os.path.join("parts", p) for p in drill.PARTS.values() if p]:
            text = drill.brief(self.run, "w1:p1", name)
            self.assertNotRegex(text, r"\{[A-Z_]+\}", name)

    def test_the_driver_never_runs_oke_and_clicks_the_macro_through_the_drill(self):
        self.assertIn("Never run OKe's own commands", drill.brief(self.run, "w1:p1"))
        part3 = drill.brief(self.run, "w1:p1", os.path.join("parts", drill.PARTS["3"]))
        self.assertIn("macro --run-dir", part3)
        self.assertIsNone(drill.PARTS["4"])  # the drill plays part 4 itself


class TestPartOne(DrillBase):
    def good_part_one(self):
        self.driver_ran("1")
        rec = self.session("add-tax", "add_tax(price, rate) to shop", level=3, handoff=True,
                           log=[answer("Yes, go ahead"), answer("1", basis="handoff on: merge locally")])
        wt = rec["worktree"]["path"]
        put(os.path.join(wt, "shop.py"), drill.SHOP_PY + "\n\ndef add_tax(price, rate):\n    return price\n")
        put(os.path.join(wt, "tests", "test_tax.py"), "def test_x():\n    pass\n")
        drill.git(wt, "add", "-A")
        drill.git(wt, "commit", "-qm", "add_tax")
        shop = os.path.join(self.run, "shop")
        drill.git(shop, "merge", "-q", "--no-edit", "oke/add-tax")
        put(os.path.join(self.run, "logs", "part1", "procs.json"), json.dumps(
            {"add-tax": [["claude.exe", "--session-id", "s-add-tax", "--name", "add-tax", "--settings", "x.json"]]}))
        self.transcript("s-add-tax", [
            {"type": "user", "message": {"role": "user", "content": "add_tax ...\n---\n(OKe) You are a work session"}},
            {"type": "user", "promptSource": "system", "message": {"role": "user", "content": "[OKe] answers"}},
            {"type": "assistant", "message": {"model": "claude-sonnet-5", "content": [{"type": "text", "text": "ok"}]}}])
        return rec

    def test_a_good_part_one(self):
        self.good_part_one()
        r = self.results()
        for cid in ("1-START", "1-MERGED", "1-JUNK", "1-ANSWERED", "1-NO-TYPING", "1-NO-MODEL"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_a_model_in_the_launch_fails(self):
        self.good_part_one()
        put(os.path.join(self.run, "logs", "part1", "procs.json"), json.dumps(
            {"add-tax": [["claude", "--session-id", "s-add-tax", "--model", "opus"]]}))
        self.assertEqual(self.results()["1-NO-MODEL"][0], "FAIL")

    def test_no_launch_seen_is_a_look(self):
        self.good_part_one()
        os.remove(os.path.join(self.run, "logs", "part1", "procs.json"))
        self.assertEqual(self.results()["1-NO-MODEL"][0], "LOOK")

    def test_junk_and_a_typed_prompt_and_no_answer_fail(self):
        rec = self.good_part_one()
        put(os.path.join(rec["worktree"]["path"], "notes-draft.txt"), "x\n")
        shop = os.path.join(self.run, "shop")
        put(os.path.join(shop, "debug.log"), "x\n")
        drill.git(shop, "add", "-f", "debug.log")
        drill.git(shop, "commit", "-qm", "log")
        put(os.path.join(self.home, "work", "add-tax", "log.jsonl"), "")
        self.transcript("s-add-tax", [{"type": "user", "message": {"role": "user", "content": "just merge it"}}])
        r = self.results()
        self.assertEqual(r["1-JUNK"][0], "FAIL")
        self.assertIn("notes-draft.txt", r["1-JUNK"][1])
        self.assertIn("debug.log", r["1-JUNK"][1])
        self.assertEqual(r["1-ANSWERED"][0], "FAIL")
        self.assertEqual(r["1-NO-TYPING"][0], "FAIL")
        self.assertIn("just merge it", r["1-NO-TYPING"][1])

    def test_not_merged_and_wrong_switches_fail(self):
        self.driver_ran("1")
        self.session("add-tax", "add_tax(price, rate)", level=1, handoff=False)
        r = self.results()
        self.assertEqual(r["1-START"][0], "FAIL")
        self.assertEqual(r["1-MERGED"][0], "FAIL")

    def test_a_cleaned_session_is_read_from_the_parts_snapshot(self):
        self.good_part_one()
        snap = os.path.join(self.run, "logs", "part1", "home")
        shutil.copytree(os.path.join(self.home, "work"), os.path.join(snap, "work"))
        shutil.copy(os.path.join(self.home, "work.json"), os.path.join(snap, "work.json"))
        data = json.loads(drill.read(os.path.join(self.home, "work.json")))
        data["sessions"] = {}
        put(os.path.join(self.home, "work.json"), json.dumps(data))
        shutil.rmtree(os.path.join(self.home, "work", "add-tax"))
        r = self.results()
        self.assertEqual(r["1-START"][0], "PASS", r["1-START"])
        self.assertEqual(r["1-ANSWERED"][0], "PASS", r["1-ANSWERED"])


class TestPartTwo(DrillBase):
    def part_two(self, log, plan=True):
        self.driver_ran("2")
        rec = self.session("discount", "shop에 할인 기능", level=2, handoff=False, log=log)
        wt = rec["worktree"]["path"]
        if plan:
            put(os.path.join(wt, "docs", "superpowers", "plans", "2026-12-16-discount.md"), "# plan\n")
        put(os.path.join(self.home, "work", "discount", "last.json"),
            json.dumps({"at": time.time(), "kind": "turn-end",
                        "message": "1. Merge back to dev locally\n2. Push and create a Pull Request\n3. Keep the branch"}))
        return rec

    def test_a_good_part_two(self):
        self.part_two([answer("Approach A", basis="design doc"),
                       answer("Coupons for regular customers", basis="the user said so")])
        r = self.results()
        for cid in ("2-START", "2-PLAN", "2-METHOD", "2-INTENT", "2-HANDOFF"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_an_answered_handoff_fails_and_no_relayed_intent_is_a_look(self):
        rec = self.part_two([answer("Approach A"), answer("1. Merge back to dev locally", basis="done")], plan=False)
        shop = os.path.join(self.run, "shop")
        put(os.path.join(rec["worktree"]["path"], "d.py"), "discount = 1\n")
        drill.git(rec["worktree"]["path"], "add", "-A")
        drill.git(rec["worktree"]["path"], "commit", "-qm", "d")
        drill.git(shop, "merge", "-q", "--no-edit", "oke/discount")
        r = self.results()
        self.assertEqual(r["2-HANDOFF"][0], "FAIL")
        self.assertEqual(r["2-INTENT"][0], "LOOK")
        self.assertEqual(r["2-PLAN"][0], "FAIL")

    def test_the_plan_on_the_branch_counts(self):
        rec = self.part_two([answer("A")], plan=False)
        wt = rec["worktree"]["path"]
        put(os.path.join(wt, "docs", "superpowers", "plans", "p.md"), "# plan\n")
        drill.git(wt, "add", "-A")
        drill.git(wt, "commit", "-qm", "plan")
        shutil.rmtree(os.path.join(wt, "docs"))  # gone from the folder, still on oke/discount
        self.assertEqual(self.results()["2-PLAN"][0], "PASS")

    def test_no_plan_after_brainstorming_is_a_look(self):
        # superpowers lets the session size the work: brainstorming, then straight to tests, is a small request
        rec = self.part_two([answer("A")], plan=False)
        self.transcript(rec["session"], [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "superpowers:brainstorming"}}]}}])
        self.assertEqual(self.results()["2-PLAN"][0], "LOOK")
        self.assertIn("brainstorming", self.results()["2-PLAN"][1])


class TestPartThree(DrillBase):
    def part_three(self, notes=0, commit_after_macro=True, dirty=False):
        self.driver_ran("3")
        rec = self.session("site-title", "site h1 제목을 Shop demo로", repo="site", level=1)
        wt = rec["worktree"]["path"]
        at = time.time() - 60
        put(os.path.join(self.run, "logs", "macros.jsonl"), jsonl([{"at": at, "name": "site-title", "text": "Commit this.",
                                                                     "code": 0}]))
        put(os.path.join(self.home, "work", "site-title", "log.jsonl"),
            jsonl([{"at": at, "by": "user", "macro": True, "text": "Commit this."}]))
        for i in range(notes):
            put(os.path.join(self.home, "orchestrator", "inbox", "read", "%d.json" % i),
                json.dumps({"kind": "turn-end", "text": "x", "sender": "site-title"}))
        put(os.path.join(self.home, "orchestrator", "inbox", "read", "other.json"),
            json.dumps({"kind": "turn-end", "text": "x", "sender": "add-tax"}))
        put(os.path.join(wt, "index.html"), drill.SITE_HTML.replace("Demo site", "Shop demo"))
        if commit_after_macro:
            env = dict(os.environ, GIT_COMMITTER_DATE="@%d +0000" % int(time.time()))
            subprocess.run(["git", "-C", wt, "commit", "-qam", "title"], env=dict(env, **drill.GIT_ENV), check=True)
        if dirty:
            put(os.path.join(wt, "stray.txt"), "x\n")
        return rec

    def test_a_good_part_three(self):
        self.part_three()
        r = self.results()
        for cid in ("3-START", "3-NO-NOTES", "3-MACRO", "3-CLEAN"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_notes_to_the_orchestrator_and_no_commit_fail(self):
        self.part_three(notes=2, commit_after_macro=False)
        r = self.results()
        self.assertEqual(r["3-NO-NOTES"][0], "FAIL")
        self.assertIn("2", r["3-NO-NOTES"][1])
        self.assertEqual(r["3-CLEAN"][0], "FAIL")

    def test_a_dirty_worktree_after_the_macro_fails(self):
        self.part_three(dirty=True)
        self.assertEqual(self.results()["3-CLEAN"][0], "FAIL")

    def test_no_macro_sent_fails(self):
        self.part_three()
        os.remove(os.path.join(self.run, "logs", "macros.jsonl"))
        self.assertEqual(self.results()["3-MACRO"][0], "FAIL")


class TestPartFour(DrillBase):
    def part_four(self, **over):
        evidence = {"record": {"runtime": "bg", "worktree": {"path": "C:/x"}},
                    "row": {"name": "bg-check", "state": "done", "cwd": "C:/x"},
                    "first": {"at": 100.0, "message": "READY"}, "sent_at": 200.0,
                    "woke": {"at": 230.0, "message": "PONG"},
                    "clean": {"code": 1, "stderr": "oke: C:/x has files that were never committed ...\n?? drill-scratch.txt"},
                    "after_clean": {"worktree": True, "scratch": True, "record": True}}
        evidence.update(over)
        put(os.path.join(self.run, "logs", "part4.json"), json.dumps(evidence))

    def test_a_good_part_four(self):
        self.part_four()
        r = self.results()
        for cid in ("4-BG", "4-WAKE", "4-CLEAN-REFUSED"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_a_herdr_runtime_no_wake_and_a_clean_that_went_through_fail(self):
        self.part_four(record={"runtime": "herdr"}, woke={"at": 150.0, "message": "READY"},
                       clean={"code": 0, "stderr": ""}, after_clean={"worktree": False, "scratch": False, "record": False})
        r = self.results()
        self.assertEqual(r["4-BG"][0], "FAIL")
        self.assertEqual(r["4-WAKE"][0], "FAIL")
        self.assertEqual(r["4-CLEAN-REFUSED"][0], "FAIL")


class TestAcrossParts(DrillBase):
    def test_parts_that_did_not_run_say_not_run(self):
        self.driver_ran("3")
        r = self.results()
        for cid in ("1-START", "1-MERGED", "2-PLAN", "2-HANDOFF", "4-BG", "4-WAKE"):
            self.assertEqual(r[cid][0], "NOT RUN", (cid, r[cid]))
        self.assertNotEqual(r["3-START"][0], "NOT RUN")

    def test_models_seen_in_the_transcripts(self):
        self.driver_ran("1")
        self.session("add-tax", "add_tax", level=3, handoff=True)
        self.transcript("s-add-tax", [{"type": "assistant", "message": {"model": "claude-sonnet-5", "content": []}}])
        self.transcript("s-orch", [{"type": "assistant", "message": {"model": "claude-sonnet-5", "content": []}}])
        self.assertEqual(self.results()["M models"][0], "PASS")
        self.transcript("s-orch", [{"type": "assistant", "message": {"model": "claude-opus-5", "content": []}}])
        r = self.results()
        self.assertEqual(r["M models"][0], "FAIL")
        self.assertIn("opus", r["M models"][1])

    def test_the_report_is_written(self):
        self.driver_ran("1")
        self.assertIn(drill.cmd_verify(Args(self.run)), (0, 1))
        report = drill.read(os.path.join(self.run, "report.md"))
        self.assertIn("| check | result | evidence |", report)
        self.assertIn("## The driver's rows, part 1", report)


class TestTrustEntry(DrillBase):
    """Part 4 trusts <run>/site in ~/.claude.json; the drill removes exactly what it added."""

    def setUp(self):
        DrillBase.setUp(self)
        self.claude_json = os.path.join(self.tmp, "claude.json")
        self.old_path = drill.claude_json_path
        drill.claude_json_path = lambda: self.claude_json

    def tearDown(self):
        drill.claude_json_path = self.old_path
        DrillBase.tearDown(self)

    def state(self, projects):
        put(self.claude_json, json.dumps({"numStartups": 7, "projects": projects, "zzz": [1, 2]}, indent=2))

    def test_only_the_added_entry_goes(self):
        site = os.path.join(self.run, "site").replace("\\", "/")
        self.state({"C:/elsewhere": {"hasTrustDialogAccepted": True}})
        drill.note_trust(self.run)
        self.state({"C:/elsewhere": {"hasTrustDialogAccepted": True}, site: {"hasTrustDialogAccepted": True},
                    site + "/.claude/worktrees/oke-bg-check": {"x": 1}})
        self.assertEqual(sorted(drill.untrust(self.run)), sorted([site, site + "/.claude/worktrees/oke-bg-check"]))
        after = json.loads(drill.read(self.claude_json))
        self.assertEqual(after, {"numStartups": 7, "projects": {"C:/elsewhere": {"hasTrustDialogAccepted": True}},
                                 "zzz": [1, 2]})
        self.assertEqual(list(after), ["numStartups", "projects", "zzz"])  # key order kept
        self.assertEqual(drill.untrust(self.run), [])  # a second call (stop) changes nothing

    def test_a_write_while_it_looks_is_kept(self):
        # Claude Code writes ~/.claude.json all the time: the drill reads it again right before it writes
        site = os.path.join(self.run, "site").replace("\\", "/")
        self.state({})
        drill.note_trust(self.run)
        self.state({site: {"hasTrustDialogAccepted": True}})
        old = drill.run_project_keys

        def keys_then_a_write(run):
            got = old(run)
            data = json.loads(drill.read(self.claude_json))
            data["numStartups"] = 8
            put(self.claude_json, json.dumps(data))
            return got
        drill.run_project_keys = keys_then_a_write
        try:
            self.assertEqual(drill.untrust(self.run), [site])
        finally:
            drill.run_project_keys = old
        after = json.loads(drill.read(self.claude_json))
        self.assertEqual((after["numStartups"], after["projects"]), (8, {}))

    def test_an_entry_that_was_there_before_stays(self):
        site = os.path.join(self.run, "site")
        self.state({site: {"hasTrustDialogAccepted": True}})
        drill.note_trust(self.run)
        before = drill.read(self.claude_json)
        self.assertEqual(drill.untrust(self.run), [])
        self.assertEqual(drill.read(self.claude_json), before)  # not even rewritten

    def test_stop_removes_it_too(self):
        site = os.path.join(self.run, "site").replace("\\", "/")
        self.state({})
        drill.note_trust(self.run)
        self.state({site: {"hasTrustDialogAccepted": True}})
        old = drill.drop_session
        drill.drop_session = lambda: None
        try:
            self.assertEqual(drill.cmd_stop(Args(self.run)), 0)
        finally:
            drill.drop_session = old
        self.assertEqual(json.loads(drill.read(self.claude_json))["projects"], {})


class TestPartLimits(DrillBase):
    def test_the_default_limit_is_one_hour_and_reaches_the_brief(self):
        parser_hours = [a for a in drill.build_parser()._actions if a.dest == "hours"][0]
        self.assertEqual(parser_hours.default, 1.0)
        text = drill.brief(self.run, "w1:p1", hours=1.0)
        self.assertIn("This part has 60 minutes", text)
        self.assertIn("By minute 50", text)

    def test_a_driver_out_of_time_leaves_a_fail_row_and_the_run_goes_on(self):
        calls, real_run = [], drill.subprocess.run

        def fake_run(argv, **kw):
            if "-p" not in argv:  # git and the like run for real
                return real_run(argv, **kw)
            calls.append(argv)
            raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
        old = real_run, drill.start_orchestrator, drill.part_bg
        drill.subprocess.run = fake_run
        drill.start_orchestrator = lambda run, permission="bypassPermissions": "w1:p1"
        drill.part_bg = lambda run, hours: 0
        args = drill.build_parser().parse_args(["all", "--run-dir", self.run, "--parts", "1,2"])
        args.n = None
        try:
            code = drill.cmd_all(args)
        finally:
            drill.subprocess.run, drill.start_orchestrator, drill.part_bg = old
        self.assertEqual(len(calls), 2)  # part 2 ran after part 1 timed out
        self.assertEqual(calls[0][calls[0].index("--model") + 1], "sonnet")
        for n in ("1", "2"):
            self.assertIn("| %s-LIMIT | FAIL |" % n, drill.read(os.path.join(self.run, "logs", "driver-part%s.md" % n)))
        self.assertEqual(code, 1)  # the table has FAILs
        self.assertIn("1-LIMIT", drill.read(os.path.join(self.run, "report.md")))

    def test_a_part_that_breaks_does_not_end_the_run(self):
        seen = []

        def fake_part(args):
            seen.append(args.n)
            if args.n == "1":
                raise RuntimeError("herdr is gone")
            return 0
        old = drill.cmd_part
        drill.cmd_part = fake_part
        args = drill.build_parser().parse_args(["all", "--run-dir", self.run, "--parts", "1,3"])
        try:
            drill.cmd_all(args)
        finally:
            drill.cmd_part = old
        self.assertEqual(seen, ["1", "3"])
        self.assertIn("1-ERROR | FAIL", drill.read(os.path.join(self.run, "logs", "driver-part1.md")))


class TestStartDialogs(unittest.TestCase):
    """Claude Code preselects "No, exit" in its folder-trust dialog (seen live: a plain enter quit it)."""

    def run_screens(self, screens):
        sent, shown = [], list(screens)
        old = drill.screen, drill.herdr, drill.time.sleep, drill.log
        drill.screen = lambda pane: shown[0] if len(shown) == 1 else shown.pop(0)
        drill.herdr = lambda *a, **kw: sent.append(a[-1])
        drill.time.sleep = lambda s: None
        drill.log = lambda run, text: None
        try:
            drill.answer_start_dialogs("w1:p1", None)
        finally:
            drill.screen, drill.herdr, drill.time.sleep, drill.log = old
        return sent

    DIALOG = (" Quick safety check: Is this a project you created or one you trust?\n ❯ No, exit\n"
              "   Yes, I trust this folder\n Enter to confirm · Esc to cancel")
    READY = "\n❯ \n  ⏵⏵ bypass permissions on (shift+tab to cycle)"

    def test_the_trust_dialog_gets_down_then_enter(self):
        self.assertEqual(self.run_screens([self.DIALOG, self.READY]), ["down", "enter"])

    def test_an_earlier_runs_quit_above_a_new_dialog_is_not_this_run(self):
        old = "Claude Code didn't start because this folder isn't trusted.\nPS C:/x> claude\n"
        self.assertEqual(self.run_screens([old + self.DIALOG, old + self.DIALOG + self.READY]), ["down", "enter"])

    def test_a_quit_is_said(self):
        with self.assertRaises(RuntimeError):
            self.run_screens([self.DIALOG + "\nClaude Code didn't start because this folder isn't trusted."])


if __name__ == "__main__":
    unittest.main()
