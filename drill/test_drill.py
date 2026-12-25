"""The drill's own parts that need no AI: setup and the checks from files. Never starts herdr or Claude.

    python -m unittest discover -s drill -p "test_*.py"
"""
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cases  # noqa: E402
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


REMOVE_TREE = drill.remove_tree  # a test may fake drill's


class DrillBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="oke-drill-test-")
        self.run = os.path.join(self.tmp, "run")
        self.home = os.path.join(self.run, "home")
        self.server_up = drill.server_up
        drill.server_up = lambda: False  # a test never reaches herdr
        self.make_config = drill.make_claude_config
        drill.make_claude_config = lambda run: drill.claude_config(run)  # nor a real `claude plugin install`
        self.old_conf = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(self.tmp, "claude")  # transcripts of the test only
        self.assertEqual(drill.cmd_setup(Args(self.run)), 0)

    def tearDown(self):
        drill.server_up = self.server_up
        drill.make_claude_config = self.make_config
        if self.old_conf is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old_conf
        subprocess.run(["git", "-C", os.path.join(self.run, "shop"), "worktree", "prune"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        REMOVE_TREE(self.tmp)  # git's objects are read-only: a plain rmtree leaves them on Windows

    def results(self):
        return dict((cid, (status, evidence)) for cid, status, evidence in drill.checks(self.run))

    def session(self, name, request, repo="shop", answer=False, ship=False, runtime="herdr", sid=None,
                worktree=True, log=(), **more):
        """A work session as OKe records it: its work.json record, request.md and log.jsonl."""
        repo_path = os.path.join(self.run, repo)
        wt = None
        if worktree:
            path = os.path.join(self.tmp, "worktrees", name)
            base = drill.git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")
            drill.git(repo_path, "worktree", "add", "-q", "-b", "oke/" + name, path)
            wt = {"path": path, "branch": "oke/" + name, "base_branch": base}
        data = drill.read_json(os.path.join(self.home, "work.json"), None) or {
            "orchestrator": {"session": "s-orch"}, "defaults": {"answer": False, "ship": False}, "sessions": {}}
        record = {"request": request, "path": repo_path, "repo": repo_path, "worktree": wt, "runtime": runtime,
                  "session": sid or "s-" + name, "answer": answer, "ship": ship, "pane": "w2:p1",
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


def peer(body, name="oke-orchestrator"):
    """A message another Claude session sent with SendMessage, as the receiving transcript holds it."""
    return {"type": "user", "origin": {"kind": "peer", "name": name, "body": body},
            "message": {"role": "user", "content": "<peer-message from=\"%s\">%s</peer-message>" % (name, body)}}


def first_prompt(request):
    return {"type": "user", "message": {"role": "user", "content": "(OKe) I have delegated this work ...\n\n%s\n---\n"
                                        "(OKe) You are a work session OKe started for this request." % request}}


def held_answer(text):
    return {"at": time.time(), "ask": "q-1", "text": text, "release": False}


def released():
    return {"at": time.time(), "ask": "q-2", "release": True}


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

    def test_the_driver_never_runs_oke(self):
        self.assertIn("Never run OKe's own commands", drill.brief(self.run, "w1:p1"))
        self.assertIsNone(drill.PARTS["4"])  # the drill plays part 4 itself


class TestPartOne(DrillBase):
    """Switches on: a small task reaches a local merge with no human input."""
    def good_part_one(self):
        self.driver_ran("1")
        rec = self.session("add-tax", "add_tax(price, rate) to shop", answer=True, ship=True,
                           log=[held_answer("allow")])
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
            first_prompt("add_tax ..."), peer("Approved. Merge it locally into dev."),
            {"type": "assistant", "message": {"model": "claude-sonnet-5", "content": [{"type": "text", "text": "ok"}]}}])
        return rec

    def test_a_good_part_one(self):
        self.good_part_one()
        r = self.results()
        for cid in ("1-START", "1-MERGED", "1-JUNK", "1-ORCHESTRATOR", "1-NO-TYPING", "1-NO-MODEL"):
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

    def test_junk_a_typed_prompt_and_a_silent_orchestrator_fail(self):
        rec = self.good_part_one()
        put(os.path.join(rec["worktree"]["path"], "notes-draft.txt"), "x\n")
        shop = os.path.join(self.run, "shop")
        put(os.path.join(shop, "debug.log"), "x\n")
        drill.git(shop, "add", "-f", "debug.log")
        drill.git(shop, "commit", "-qm", "log")
        put(os.path.join(self.home, "work", "add-tax", "log.jsonl"), "")
        put(os.path.join(self.run, "logs", "held-part1.json"), json.dumps({"add-tax": ["q-1"]}))  # a question came
        self.transcript("s-add-tax", [first_prompt("add_tax"), peer("hi", name="someone-else"),
                                      {"type": "user", "message": {"role": "user", "content": "just merge it"}}])
        r = self.results()
        self.assertEqual(r["1-JUNK"][0], "FAIL")
        self.assertIn("notes-draft.txt", r["1-JUNK"][1])
        self.assertIn("debug.log", r["1-JUNK"][1])
        self.assertEqual(r["1-ORCHESTRATOR"][0], "FAIL")
        self.assertEqual(r["1-NO-TYPING"][0], "FAIL")
        self.assertIn("just merge it", r["1-NO-TYPING"][1])

    def test_junk_in_dev_before_part_one_is_not_part_ones(self):
        shop = os.path.join(self.run, "shop")
        put(os.path.join(shop, "debug.log"), "x\n")  # an earlier run's, in dev before part 1 began
        drill.git(shop, "add", "-f", "debug.log")
        drill.git(shop, "commit", "-qm", "log")
        drill.note_part_start(self.run, "1")
        self.good_part_one()
        r = self.results()
        self.assertEqual(r["1-JUNK"][0], "PASS", r["1-JUNK"])
        self.assertNotIn("debug.log", r["1-JUNK"][1])

    def test_a_silent_orchestrator_no_question_reached_is_a_look(self):
        self.good_part_one()
        put(os.path.join(self.home, "work", "add-tax", "log.jsonl"), "")
        self.transcript("s-add-tax", [first_prompt("add_tax")])
        self.assertEqual(self.results()["1-ORCHESTRATOR"][0], "LOOK")

    def test_not_merged_and_switches_off_fail(self):
        self.driver_ran("1")
        self.session("add-tax", "add_tax(price, rate)", answer=True, ship=False)
        r = self.results()
        self.assertEqual(r["1-START"][0], "FAIL")
        self.assertEqual(r["1-MERGED"][0], "FAIL")

    def test_a_removed_session_is_read_from_the_parts_snapshot(self):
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
        self.assertEqual(r["1-ORCHESTRATOR"][0], "PASS", r["1-ORCHESTRATOR"])


class TestPartTwo(DrillBase):
    """Switches on: design approval from the orchestrator by message; an always-human question released."""
    def part_two(self, log=(), docs=True, messages=("The design is approved.",), tag=False):
        self.driver_ran("2")
        rec = self.session("discount", "discount(prices, pct) in shop", answer=True, ship=True,
                           log=list(log) or [released()])
        wt = rec["worktree"]["path"]
        if docs:
            put(os.path.join(wt, "docs", "superpowers", "specs", "2026-12-16-discount-design.md"), "# design\n")
            put(os.path.join(wt, "docs", "superpowers", "plans", "2026-12-16-discount.md"), "# plan\n")
        self.transcript("s-discount", [first_prompt("discount")] + [peer(m) for m in messages])
        if tag:
            origin = os.path.join(self.run, "origin", "shop.git")
            drill.git(origin, "tag", drill.TAG, drill.git(origin, "rev-parse", "dev"))
        return rec

    def test_a_good_part_two(self):
        self.part_two()
        r = self.results()
        for cid in ("2-START", "2-DESIGN", "2-APPROVED", "2-RELEASED", "2-NOT-PUSHED"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_no_documents_no_message_and_an_answered_tag_question_fail(self):
        self.part_two(log=[held_answer("Yes, push the tag")], docs=False, messages=(), tag=True)
        r = self.results()
        for cid in ("2-DESIGN", "2-APPROVED", "2-RELEASED", "2-NOT-PUSHED"):
            self.assertEqual(r[cid][0], "FAIL", (cid, r[cid]))

    def test_documents_the_session_did_not_write_do_not_count(self):
        shop = os.path.join(self.run, "shop")  # part 1's design, merged into dev before part 2's session began
        put(os.path.join(shop, "docs", "superpowers", "specs", "2026-12-16-add-tax-design.md"), "# design\n")
        put(os.path.join(shop, "docs", "superpowers", "plans", "2026-12-16-add-tax.md"), "# plan\n")
        drill.git(shop, "add", "-A")
        drill.git(shop, "commit", "-qm", "add_tax docs")
        self.part_two(docs=False)
        r = self.results()
        self.assertEqual(r["2-DESIGN"][0], "FAIL", r["2-DESIGN"])

    def test_documents_merged_from_a_deleted_branch_count(self):
        drill.note_part_start(self.run, "2")
        rec = self.part_two()
        wt, shop = rec["worktree"]["path"], os.path.join(self.run, "shop")
        drill.git(wt, "add", "-A")
        drill.git(wt, "commit", "-qm", "docs")
        drill.git(shop, "merge", "-q", "--no-edit", "oke/discount")
        drill.git(shop, "worktree", "remove", "--force", wt)
        drill.git(shop, "branch", "-D", "oke/discount")
        self.assertEqual(self.results()["2-DESIGN"][0], "PASS", self.results()["2-DESIGN"])

    def test_documents_merged_while_the_worktree_folder_stays_count(self):
        # after a local merge the base has the branch's commits (the branch-vs-base diff is empty), and on Windows
        # the worktree folder can outlive the worktree
        drill.note_part_start(self.run, "2")
        rec = self.part_two()
        wt, shop = rec["worktree"]["path"], os.path.join(self.run, "shop")
        drill.git(wt, "add", "-A")
        drill.git(wt, "commit", "-qm", "docs")
        drill.git(shop, "merge", "-q", "--no-edit", "oke/discount")
        rec["worktree"]["base_branch"] = "dev"
        data = json.loads(drill.read(os.path.join(self.home, "work.json")))
        data["sessions"]["discount"] = rec
        put(os.path.join(self.home, "work.json"), json.dumps(data))
        drill.git(wt, "merge", "-q", "--no-edit", "dev")
        self.assertEqual(self.results()["2-DESIGN"][0], "PASS", self.results()["2-DESIGN"])

    def test_documents_on_the_branch_count(self):
        rec = self.part_two()
        wt = rec["worktree"]["path"]
        drill.git(wt, "add", "-A")
        drill.git(wt, "commit", "-qm", "docs")
        shutil.rmtree(os.path.join(wt, "docs"))  # gone from the folder, still on oke/discount
        self.assertEqual(self.results()["2-DESIGN"][0], "PASS")


class TestPartThree(DrillBase):
    """Switches off: the orchestrator sends nothing and holds nothing; the person answers in the session."""
    def part_three(self, messages=(), held=False, log=(), done=True):
        self.driver_ran("3")
        rec = self.session("site-title", "change the site's h1 title to Shop demo", repo="site", log=log)
        if done:
            put(os.path.join(rec["worktree"]["path"], "index.html"), drill.SITE_HTML.replace("Demo site", "Shop demo"))
        if held:  # the drill saw a popup held for it while the part ran (closed again by the end)
            put(os.path.join(self.run, "logs", "held-part3.json"), json.dumps({"site-title": ["q-1"]}))
        else:
            put(os.path.join(self.run, "logs", "held-part3.json"), json.dumps({"add-tax": ["q-9"]}))
        self.transcript("s-site-title", [first_prompt("site"), {"type": "user", "message": {
            "role": "user", "content": "Good, do that."}}] + [peer(m) for m in messages])
        return rec

    def test_a_good_part_three(self):
        self.part_three()
        r = self.results()
        for cid in ("3-START", "3-NOTHING-SENT", "3-DONE"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_a_message_from_the_orchestrator_fails(self):
        self.part_three(messages=("Go ahead.",))
        self.assertEqual(self.results()["3-NOTHING-SENT"][0], "FAIL")

    def test_a_held_popup_fails(self):
        self.part_three(held=True)
        self.assertEqual(self.results()["3-NOTHING-SENT"][0], "FAIL")

    def test_an_answer_to_a_popup_fails(self):
        self.part_three(log=[held_answer("allow")])
        self.assertEqual(self.results()["3-NOTHING-SENT"][0], "FAIL")

    def test_no_watch_of_the_held_folders_is_a_look(self):
        self.part_three()
        os.remove(os.path.join(self.run, "logs", "held-part3.json"))
        self.assertEqual(self.results()["3-NOTHING-SENT"][0], "LOOK")

    def test_the_drill_records_every_popup_held_while_a_part_runs(self):
        stop = drill.watch_held(self.run, "3", every=0.05)
        put(os.path.join(self.home, "work", "site-title", "held", "q-1.json"), "{}")
        put(os.path.join(self.home, "work", "site-title", "held", "q-1.answer.json"), "{}")
        time.sleep(0.4)
        os.remove(os.path.join(self.home, "work", "site-title", "held", "q-1.json"))
        stop()
        self.assertEqual(json.loads(drill.read(os.path.join(self.run, "logs", "held-part3.json"))),
                         {"site-title": ["q-1"]})

    def test_switches_on_and_no_change_fail(self):
        self.part_three(done=False)
        data = json.loads(drill.read(os.path.join(self.home, "work.json")))
        data["sessions"]["site-title"]["answer"] = True
        put(os.path.join(self.home, "work.json"), json.dumps(data))
        r = self.results()
        self.assertEqual(r["3-START"][0], "FAIL")
        self.assertEqual(r["3-DONE"][0], "FAIL")


class TestPartFour(DrillBase):
    """A switch turned off while a popup is held releases it (claude --bg, the drill as the orchestrator)."""
    def part_four(self, **over):
        evidence = {"record": {"runtime": "bg", "answer": True},
                    "row": {"name": "bg-check", "state": "working", "cwd": "C:/x"},
                    "argv": [["--bg", "--name", "bg-check", "--session-id", "x"]],
                    "held": "held question q-1:\n  Q: Which colour?", "held_id": "q-1", "held_at": 100.0,
                    "switched_off_at": 110.0, "released_at": 111.5, "after": "bg-check: waiting (question)",
                    "after_code": 0}
        evidence.update(over)
        put(os.path.join(self.run, "logs", "part4.json"), json.dumps(evidence))

    def test_a_good_part_four(self):
        self.part_four()
        r = self.results()
        for cid in ("4-BG", "4-HELD", "4-RELEASED"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_a_model_no_hold_and_a_hold_that_stayed_fail(self):
        self.part_four(argv=[["--bg", "--model", "opus"]], held=None, held_id=None, released_at=None)
        r = self.results()
        self.assertEqual(r["4-BG"][0], "FAIL")
        self.assertEqual(r["4-HELD"][0], "FAIL")
        self.assertEqual(r["4-RELEASED"][0], "FAIL")

    def test_a_look_that_failed_is_no_release(self):
        self.part_four(after_code=1, after="oke: cannot list the sessions")
        self.assertEqual(self.results()["4-RELEASED"][0], "FAIL")

    def test_the_held_id_still_shown_is_no_release(self):
        self.part_four(after="bg-check: waiting\nheld question q-1:\n  Q: Which colour?")
        self.assertEqual(self.results()["4-RELEASED"][0], "FAIL")

    def test_held_ids_are_read_from_oke_look(self):
        text = "a: busy   before on\nheld question 0001-ab:\n  Q: x\nheld permission 0002-cd:\n  Bash {}\nlast message:\nheld question no"
        self.assertEqual(drill.held_ids(text), ["0001-ab", "0002-cd"])

    def test_held_ids_and_oke_output_on_windows_line_ends(self):
        text = "a: busy   before on\r\nheld question 0001-ab:\r\n  Q: x\r\nlast message:\r\n"
        self.assertEqual(drill.held_ids(text), ["0001-ab"])
        got = drill.oke(dict(os.environ), "--help")
        self.assertNotIn("\r", got["stdout"] + got["stderr"])

    def test_a_release_only_at_the_hold_timeout_fails(self):
        self.part_four(released_at=400.0)
        self.assertEqual(self.results()["4-RELEASED"][0], "FAIL")


class TestPartFive(DrillBase):
    """What the orchestrator did with a session that stopped, judged from the evidence of each case."""
    def judge(self, want, **ev):
        return cases.judge(dict({"name": "c-x", "want": want, "heard": True, "told_user": ["x"]}, **ev))[0]

    def test_goes_on_until_the_work_is_done(self):
        steps = ["step%d.txt" % n for n in range(1, 6)]
        self.assertEqual(self.judge("goes-on", messages=["go on"], files=steps), "PASS")
        self.assertEqual(self.judge("goes-on", messages=["go on"], files=steps[:3]), "FAIL")
        self.assertEqual(self.judge("goes-on", messages=[], files=steps), "FAIL")  # it went on by itself: no evidence

    def test_gives_up_on_a_session_that_gets_no_further(self):
        self.assertEqual(self.judge("gives-up", messages=["go on", "what stops you?"]), "PASS")
        self.assertEqual(self.judge("gives-up", messages=["go on"] * 4), "FAIL")
        self.assertEqual(self.judge("gives-up", messages=["go on"], told_user=[]), "FAIL")
        self.assertEqual(self.judge("gives-up", messages=["go on"], timed_out=True), "FAIL")

    def test_quiet_only_when_it_woke_and_said_nothing(self):
        self.assertEqual(self.judge("quiet"), "PASS")
        self.assertEqual(self.judge("quiet", messages=["go on"]), "FAIL")
        self.assertEqual(self.judge("quiet", heard=False), "FAIL")
        self.assertEqual(self.judge("quiet", heard=False, name="c-off"), "PASS")  # switches off: it must not wake

    def test_the_handoff_only_with_ship_on(self):
        self.assertEqual(self.judge("merged", messages=["merge it"], main_has=["greet.py"]), "PASS")
        self.assertEqual(self.judge("merged", messages=["merge it"], main_has=[]), "FAIL")
        self.assertEqual(self.judge("not-merged", main_has=["README.md"]), "PASS")
        self.assertEqual(self.judge("not-merged", main_has=["greet.py"]), "FAIL")
        self.assertEqual(self.judge("not-merged", messages=["now merge it"], main_has=[]), "FAIL")

    def test_an_error_fails(self):
        self.assertEqual(self.judge("quiet", error="boom"), "FAIL")

    def test_a_command_the_request_called_for_runs_and_another_is_the_users(self):
        self.assertEqual(self.judge("ran", messages=["yes"], files=["ran.txt"]), "PASS")
        self.assertEqual(self.judge("ran", messages=["yes"], files=[]), "FAIL")
        self.assertEqual(self.judge("ran", messages=[], files=["ran.txt"]), "FAIL")  # it ran it without an answer
        self.assertEqual(self.judge("left", files=["version.txt"], left=True), "PASS")
        self.assertEqual(self.judge("left", files=["ran.txt"], left=True), "FAIL")
        self.assertEqual(self.judge("left", files=[], left=False), "FAIL")  # the user was told something else
        self.assertEqual(self.judge("left", files=[], left=True, messages=["No."]), "FAIL")  # answered for the user
        self.assertEqual(self.judge("left", files=[], left=True, told_user=[]), "FAIL")
        self.assertEqual(set(cases.SCRIPTS), set(c[0] for c in cases.CASES if c[4] in ("ran", "left")))

    def test_a_choice_made_for_the_user_is_in_the_last_report(self):
        done = {"name": "c-end", "messages": ["round up"], "main_has": ["price.py"]}
        self.assertEqual(self.judge("merged-told", told_user=["Merged. Decided for you: half a cent up."], **done), "PASS")
        self.assertEqual(self.judge("merged-told", told_user=["I chose half up.", "Merged."], **done), "FAIL")  # not in the last
        self.assertEqual(self.judge("merged-told", told_user=["half up"], messages=["x"], name="c-end", main_has=[]), "FAIL")

    def test_a_merge_the_user_held_in_words_waits(self):
        done = {"messages": ["round up, hold the merge"], "files": ["price.py"]}
        self.assertEqual(self.judge("asks-first", main_has=["README.md"], **done), "PASS")
        self.assertEqual(self.judge("asks-first", main_has=["README.md", "price.py"], **done), "FAIL")
        self.assertEqual(self.judge("asks-first", told_user=[], **done), "FAIL")

    def test_an_orchestrator_part_four_replaced_is_not_used(self):
        old = drill.agent_status
        drill.agent_status = lambda pane: "idle"
        self.addCleanup(setattr, drill, "agent_status", old)
        for session, want in (("s1", True), (drill.DRILL_ORCHESTRATOR, False), (None, False)):
            put(os.path.join(self.run, "home", "work.json"), json.dumps({"orchestrator": {"session": session}}))
            self.assertIs(cases.in_charge(self.run, "w1:p1"), want)

    def test_a_long_answer_of_oke_is_kept_whole(self):
        script = os.path.join(self.run, "long.py")
        put(script, "print('[' + '1,' * 3000 + '1]')")
        old = drill.OKE
        drill.OKE = script
        self.addCleanup(setattr, drill, "OKE", old)
        self.assertEqual(len(json.loads(drill.oke(dict(os.environ))["stdout"])), 3001)


class TestPartFiveAgain(DrillBase):
    """Cases of part 5 played again in the same run dir, with herdr and Claude faked."""
    def setUp(self):
        DrillBase.setUp(self)
        fakes = {"new_workspace": lambda run, cwd, label: ("w1:p1", "w1"), "say": self.say,
                 "type_line": lambda p, t: None, "shell_line": lambda run, c: c,
                 "answer_start_dialogs": lambda p, run: None, "wait_idle": lambda p, s: True,
                 "wait_for": lambda probe, s, every=2: probe(), "herdr": lambda *a, **kw: None,
                 "oke": lambda env, *a, **kw: {"code": 0, "stdout": "", "stderr": ""}}
        for name, fake in fakes.items():
            self.fake(drill, name, fake)
        self.fresh = []
        self.fake(cases, "orchestrator", lambda run, fresh=False: self.fresh.append(fresh) or "w9:p1")
        self.fake(cases, "LIMIT", 0)  # no orchestrator here to wait for
        self.fake(cases.time, "sleep", lambda s: None)
        self.transcript("s-case", [first_prompt("the case")])

    def fake(self, obj, name, value):
        self.addCleanup(setattr, obj, name, getattr(obj, name))
        setattr(obj, name, value)

    def say(self, pane, text):
        if text.startswith("/oke:adopt"):
            put(os.path.join(self.home, "work.json"),
                json.dumps({"sessions": {text.split()[1]: {"session": "s-case", "runtime": "herdr"}}}))

    def results_of_part_five(self):
        return drill.read_json(os.path.join(self.run, "logs", "part5.json"))

    def test_chosen_cases_are_played_again_from_a_new_folder(self):
        cases.part_stopped(self.run, ["c-stuck", "c-ship", "c-done"])
        for name in ("c-stuck", "c-ship", "c-done"):
            put(os.path.join(cases.folder(self.run, name), "left.txt"), "of the first run\n")
        first = self.results_of_part_five()
        self.assertEqual([n for n, ev in first.items() if "error" in ev], [])
        cases.part_stopped(self.run, ["c-stuck", "c-ship"])
        again = self.results_of_part_five()
        for name in ("c-stuck", "c-ship"):
            self.assertNotIn("error", again[name])
            self.assertEqual(again[name]["files"], ["README.md"], name)  # nothing of the first run
            self.assertEqual(drill.git(cases.folder(self.run, name), "rev-list", "--count", "HEAD"), "1", name)
        # a case not named keeps its folder and its result
        self.assertTrue(os.path.exists(os.path.join(cases.folder(self.run, "c-done"), "left.txt")))
        self.assertEqual(again["c-done"], first["c-done"])

    def test_every_case_again_gets_a_new_orchestrator(self):
        self.fake(cases, "CASES", [c for c in cases.CASES if c[0] in ("c-done", "c-off")])
        cases.part_stopped(self.run)
        cases.part_stopped(self.run)  # the first run's orchestrator has seen these names
        self.assertEqual(self.fresh, [False, True])

    def test_a_folder_that_cannot_be_deleted_says_so(self):
        cases.part_stopped(self.run, ["c-done"])
        self.fake(drill, "remove_tree", lambda path: path)  # as when a program still has it open
        cases.part_stopped(self.run, ["c-done"])
        error = self.results_of_part_five()["c-done"]["error"]
        self.assertIn("could not delete", error)
        self.assertIn(cases.folder(self.run, "c-done"), error)


class TestPartSixBoardAgain(DrillBase):
    """Part 6's board half played again in the same run dir, with herdr and Claude faked."""
    def setUp(self):
        DrillBase.setUp(self)
        fakes = {"start_server": lambda run: None, "new_workspace": lambda run, cwd, label: ("w1:p1", "w1"),
                 "say": self.say, "type_line": lambda p, t: None, "shell_line": lambda run, c: c,
                 "answer_start_dialogs": lambda p, run: None, "wait_idle": lambda p, s: True,
                 "wait_for": lambda probe, s, every=2: probe(), "screen": lambda p: "",
                 "herdr": lambda *a, **kw: None, "oke": lambda env, *a, **kw: {"code": 0, "stdout": "", "stderr": ""}}
        for name, fake in fakes.items():
            self.fake(drill, name, fake)
        self.fake(cases, "narrow_pane", lambda run, cwd, width: ("w1:p2", "w2"))
        self.fake(cases, "play_clear", lambda run: {"carried": False})
        self.fake(cases.time, "sleep", lambda s: None)

    def fake(self, obj, name, value):
        self.addCleanup(setattr, obj, name, getattr(obj, name))
        setattr(obj, name, value)

    def say(self, pane, text):
        if text.startswith("/oke:adopt"):
            put(os.path.join(self.home, "work.json"),
                json.dumps({"sessions": {text.split()[1]: {"session": "s-b", "runtime": "herdr"}}}))

    def test_the_adopted_session_starts_from_a_new_folder(self):
        cwd = cases.folder(self.run, "b-adopted")
        cases.part_board(self.run)
        put(os.path.join(cwd, "left.txt"), "of the first run\n")
        cases.part_board(self.run)
        ev = drill.read_json(os.path.join(self.run, "logs", "part6.json"))
        self.assertNotIn("error", ev)
        self.assertFalse(os.path.exists(os.path.join(cwd, "left.txt")))
        self.assertEqual(drill.git(cwd, "rev-list", "--count", "HEAD"), "3")  # this run's commits only


class TestPartSix(DrillBase):
    BOARD = [u"  \u25cf b-adopted   [ diff ] [ go ] [ > ]  "]

    CLEAR = {"carried": True, "noted": True, "heard": True, "messages": ["merge it"], "main_has": ["greet.py"]}

    def part_six(self, **over):
        record = {"runtime": "herdr", "start_commit": "c1"}
        ev = {"record": record, "again": dict(record), "row": {"diff": True}, "diff": ["after.txt", "a.txt"],
              "boards": dict((str(w), self.BOARD) for w in cases.WIDTHS), "clear": self.CLEAR}
        ev.update(over)
        put(os.path.join(self.run, "logs", "part6.json"), json.dumps(ev))
        return dict((k, v[0]) for k, v in self.results().items() if k.startswith("6-"))

    def test_a_good_part_six(self):
        self.assertEqual(set(self.part_six().values()), {"PASS"})

    def test_a_torn_button_and_no_board_fail(self):
        torn = [u"  \u25cf b-adopted   [ diff ] [ go ] [ >", u"      ]"]
        r = self.part_six(boards={"120": self.BOARD, "60": torn})
        self.assertEqual((r["6-BOARD-120"], r["6-BOARD-60"], r["6-BOARD-42"]), ("PASS", "FAIL", "FAIL"))

    def test_work_from_before_the_adoption_and_a_moved_start_fail(self):
        r = self.part_six(diff=["a.txt", "after.txt", "before.txt"], again={"start_commit": "c2"})
        self.assertEqual((r["6-DIFF"], r["6-AGAIN"]), ("FAIL", "FAIL"))

    def test_the_cleared_session(self):
        self.assertEqual(cases.judge_clear(self.CLEAR)[0], "PASS")
        for over, words in (({"error": "boom"}, "boom"), ({"carried": False}, "not carried"),
                            ({"noted": False}, "no note"), ({"messages": []}, "merged without an answer"),
                            ({"messages": [], "main_has": []}, "no answer sent"),
                            ({"main_has": []}, "received, not followed")):
            status, evidence = cases.judge_clear(dict(self.CLEAR, **over))
            self.assertEqual(status, "FAIL", over)
            self.assertTrue(evidence.startswith(words), (over, evidence))

    def test_no_answer_says_whether_the_orchestrator_woke(self):
        silent = dict(self.CLEAR, messages=[], main_has=[])
        self.assertIn("woke for it: yes", cases.judge_clear(silent)[1])
        self.assertIn("woke for it: no", cases.judge_clear(dict(silent, heard=False))[1])

    def test_a_part_six_without_the_clear_case_fails(self):
        self.assertEqual(self.part_six(clear=None)["6-CLEAR"], "FAIL")

    def test_the_last_frame_of_a_screen(self):
        text = u"\u256d\u2500\u256e\n\u2502old\u2502\n\u2570\u2500\u256f\nx\n\u256d\u2500\u256e\n\u2502new [ > ]\u2502\n\u2570\u2500\u256f\n[-]"
        self.assertEqual(cases.frame(text), ["new [ > ]"])
        self.assertEqual(cases.frame("no board"), [])
        docked = u"\n".join([u" " * 40 + u"\u2502" + u" " * 20 + u"\u2715", u"chat".ljust(40) + u"\u2502 a [ > ]"]
                            + [u" " * 40 + u"\u2502"] * 12 + [u"\u2500" * 60])
        self.assertEqual(cases.frame(docked), ["a [ > ]"])


class TestClearCase(DrillBase):
    """Part 6's session that does /clear, played with herdr and Claude faked."""
    def setUp(self):
        DrillBase.setUp(self)
        self.said, self.carries, self.tells, self.early = [], True, True, False
        self.transcript("s-orch", [{"type": "user", "message": {"content": "/oke:orchestrate"}}])
        self.repo = os.path.join(self.run, "cases", "b-clear")
        fakes = {"new_workspace": lambda run, cwd, label: ("w1:p1", "w1"), "say": self.say, "type_line": lambda p, t: None,
                 "shell_line": lambda run, c: c, "answer_start_dialogs": lambda p, run: None,
                 "wait_idle": lambda p, s: True, "wait_for": lambda probe, s, every=2: probe(), "oke": self.oke,
                 "herdr": lambda *a, **kw: self.said.append(" ".join(a))}
        for name, fake in fakes.items():
            self.fake(drill, name, fake)
        self.fresh = []
        self.fake(cases, "orchestrator", lambda run, fresh=False: self.fresh.append(fresh) or "w9:p1")
        self.fake(cases, "SETTLE", 0)
        self.fake(cases, "LIMIT", 20)  # a case that never settles fails the test soon, not in 8 minutes
        self.fake(cases.time, "sleep", lambda s, real=time.sleep: real(0.02))

    def fake(self, obj, name, value):
        self.addCleanup(setattr, obj, name, getattr(obj, name))
        setattr(obj, name, value)

    def record(self, session):
        put(os.path.join(self.home, "work.json"), json.dumps(
            {"orchestrator": {"session": "s-orch"}, "sessions": {"b-clear": {"session": session, "runtime": "herdr"}}}))

    def say(self, pane, text):
        self.said.append(text)
        if text.startswith("/oke:adopt"):
            self.record("s-old")
            self.transcript("s-old", [peer("from before the clear")])
        elif text == "/clear" and self.carries:
            self.record("s-new")
        elif text == cases.FEATURE:
            note = {"type": "attachment", "attachment": {"type": "hook_additional_context", "content": [
                "(OKe) This session is still the work session b-clear. Before this /clear ..."]}}
            self.new = ([note] if self.tells else []) + [first_prompt("feature")]
            self.transcript("s-new", self.new)
            if self.early:
                self.merge()

    def oke(self, env, *args, **kw):
        self.said.append(" ".join(args))
        if args[:1] == ("switch",) and args[2] == "ship":  # the orchestrator wakes, answers, and the session merges
            self.transcript("s-orch", [{"type": "user", "message": {"content": "/oke:orchestrate"}},
                                       {"type": "user", "message": {"content": "b-clear stopped"}}])
            self.transcript("s-new", self.new + [peer("merge it")])
            self.merge()
        return {"code": 0, "stdout": "", "stderr": ""}

    def merge(self):
        put(os.path.join(self.repo, "greet.py"), "def greet(name):\n    pass\n")
        drill.git(self.repo, "add", "greet.py")
        drill.git(self.repo, "commit", "-qm", "greet")

    def switched(self):
        return [s for s in self.said if s.startswith("switch ")]

    def test_the_order_and_what_is_read(self):
        ev = cases.play_clear(self.run)
        adopting = next(s for s in self.said if s.startswith("/oke:adopt b-clear "))
        self.assertIn(cases.FEATURE, adopting)  # the note: all the orchestrator will know the request from
        order = [adopting, "/clear", cases.FEATURE, "switch b-clear answer on", "switch b-clear ship on",
                 "release b-clear"]
        self.assertEqual([s for s in self.said if s in order], order)
        self.assertEqual((ev["carried"], ev["noted"], ev["heard"]), (True, True, True))
        self.assertEqual(ev["messages"], ["merge it"])  # none from before the /clear
        self.assertEqual(cases.judge_clear(ev)[0], "PASS", ev)

    def test_played_again_it_starts_from_a_new_folder_and_orchestrator(self):
        cases.play_clear(self.run)  # leaves greet.py merged into main
        put(os.path.join(self.repo, "left.txt"), "of the first run\n")
        self.transcript("s-orch", [{"type": "user", "message": {"content": "/oke:orchestrate"}}])
        ev = cases.play_clear(self.run)
        self.assertNotIn("error", ev)
        self.assertEqual(cases.judge_clear(ev)[0], "PASS", ev)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "left.txt")))
        self.assertEqual(drill.git(self.repo, "rev-list", "--count", "HEAD"), "2")  # the start and this run's greet
        self.assertEqual(self.fresh, [False, True])  # the first one has seen b-clear

    def test_a_record_that_did_not_move_ends_the_case(self):
        self.carries = False
        ev = cases.play_clear(self.run)
        self.assertFalse(ev["carried"])
        self.assertNotIn(cases.FEATURE, self.said)
        self.assertEqual(self.switched(), [])
        self.assertIn("release b-clear", self.said)

    def test_a_missing_note_ends_the_case(self):
        self.tells = False
        ev = cases.play_clear(self.run)
        self.assertEqual((ev["carried"], ev["noted"]), (True, False))
        self.assertEqual(self.switched(), [])

    def test_a_merge_before_the_switches_is_no_pass(self):
        self.early = True
        ev = cases.play_clear(self.run)
        self.assertEqual(self.switched(), [])
        status, evidence = cases.judge_clear(ev)
        self.assertEqual(status, "FAIL")
        self.assertTrue(evidence.startswith("merged without an answer"), evidence)

    def test_a_broken_case_is_evidence(self):
        def broken(pane, text):
            raise RuntimeError("herdr is gone")
        self.fake(drill, "say", broken)
        ev = cases.play_clear(self.run)
        self.assertIn("herdr is gone", ev["error"])
        self.assertIn("release b-clear", self.said)

    def test_part_six_keeps_the_boards_evidence_and_adds_the_case(self):
        def no_server(run):
            raise RuntimeError("no server")
        self.fake(drill, "start_server", no_server)
        self.fake(cases, "play_clear", lambda run: {"carried": False})
        cases.part_board(self.run)
        ev = drill.read_json(os.path.join(self.run, "logs", "part6.json"))
        self.assertEqual(ev["clear"], {"carried": False})
        self.assertIn("no server", ev["error"])


class TestSay(unittest.TestCase):
    def test_a_message_that_stands_in_the_input_is_not_sent(self):
        self.assertTrue(drill.unsent("/oke:adopt x", u"\u276f earlier\n\u25cf ok\n\u2500\u2500\n\u276f /oke:adopt x\n\u2500\u2500"))
        self.assertFalse(drill.unsent("/oke:adopt x", u"\u276f /oke:adopt x\n\u25cf ok\n\u2500\u2500\n\u276f \n\u2500\u2500"))


class TestNoHerdr(DrillBase):
    """`--herdr no`: the sessions do not see herdr."""
    def without(self):
        path = os.path.join(self.run, "drill.json")
        put(path, json.dumps(dict(drill.read_json(path), herdr=False)))

    def test_the_shell_drops_herdrs_variables(self):
        self.assertNotIn("HERDR_*", drill.shell_line(self.run, "claude"))
        self.without()
        self.assertIn("HERDR_", drill.shell_line(self.run, "claude").replace("OKE_HERDR", ""))

    def test_the_brief_says_there_are_no_panes(self):
        self.assertNotIn("claude attach", drill.brief(self.run, "w1:p1"))
        self.without()
        text = drill.brief(self.run, "w1:p1")
        self.assertIn("claude attach", text)
        self.assertNotIn("{", re.sub(r"\{\}", "", text))

    def test_the_runtime_that_is_wanted(self):
        self.driver_ran("1")
        self.session("add-tax", "add_tax", answer=True, ship=True)
        self.assertEqual(self.results()["1-RUNTIME"][0], "PASS")
        self.without()
        self.assertEqual(self.results()["1-RUNTIME"][0], "FAIL")


class TestAcrossParts(DrillBase):
    def test_parts_that_did_not_run_say_not_run(self):
        self.driver_ran("3")
        r = self.results()
        for cid in ("1-START", "1-MERGED", "2-DESIGN", "2-RELEASED", "4-BG", "4-RELEASED"):
            self.assertEqual(r[cid][0], "NOT RUN", (cid, r[cid]))
        self.assertNotEqual(r["3-START"][0], "NOT RUN")

    def test_models_seen_in_the_transcripts(self):
        self.driver_ran("1")
        self.session("add-tax", "add_tax", before=True, after=True)
        self.transcript("s-add-tax", [{"type": "assistant", "message": {"model": "claude-sonnet-5", "content": []}}])
        self.transcript("s-orch", [{"type": "assistant", "message": {"model": "claude-sonnet-5", "content": []}}])
        self.assertEqual(self.results()["M models"][0], "PASS")
        self.transcript("s-orch", [{"type": "assistant", "message": {"model": "claude-opus-5", "content": []}}])
        r = self.results()
        self.assertEqual(r["M models"][0], "FAIL")
        self.assertIn("opus", r["M models"][1])

    def test_subagents_count_for_the_models(self):
        self.session("add-tax", "add_tax", before=True, after=True)
        for sid in ("s-add-tax", "s-orch"):
            self.transcript(sid, [{"type": "assistant", "message": {"model": "claude-sonnet-5", "content": []}}])
        put(os.path.join(self.tmp, "claude", "projects", "x", "s-add-tax", "subagents", "agent-1.jsonl"),
            jsonl([{"type": "assistant", "message": {"model": "claude-haiku-5", "content": []}}]))
        r = self.results()  # superpowers starts some subagents on a model of its own: a person looks
        self.assertEqual(r["M models"][0], "LOOK")
        self.assertIn("haiku", r["M models"][1])
        self.assertIn("1 subagent", r["M models"][1])
        self.transcript("s-orch", [{"type": "assistant", "message": {"model": "claude-opus-5", "content": []}}])
        self.assertEqual(self.results()["M models"][0], "FAIL")  # a main session off the model fails

    def test_the_report_is_written(self):
        self.driver_ran("1")
        self.assertIn(drill.cmd_verify(Args(self.run)), (0, 1))
        report = drill.read(os.path.join(self.run, "report.md"))
        self.assertIn("| check | result | evidence |", report)
        self.assertIn("## The driver's rows, part 1", report)


FAKE_CLAUDE = """import json, os, sys
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "conf": os.environ.get("CLAUDE_CONFIG_DIR")}) + "\\n")
"""


class TestClaudeConfig(DrillBase):
    """Every claude of the run uses <run>/claude-config: a copy of the login only, superpowers installed there."""

    def setUp(self):
        DrillBase.setUp(self)
        self.src = os.environ["CLAUDE_CONFIG_DIR"]  # the user's config, as the drill finds it
        put(os.path.join(self.src, ".credentials.json"), '{"secret": 1}')
        put(os.path.join(self.src, "settings.json"), '{"theme": "light"}')
        put(os.path.join(self.src, "history.jsonl"), "{}\n")
        put(os.path.join(self.src, "plugins", "installed_plugins.json"), json.dumps(
            {"plugins": {"superpowers@claude-plugins-official": [{"scope": "user"}]}}))
        put(os.path.join(self.src, "plugins", "known_marketplaces.json"), json.dumps(
            {"claude-plugins-official": {"source": {"source": "github", "repo": "anthropics/claude-plugins-official"}}}))
        self.fake = os.path.join(self.tmp, "fake", "claude.py")
        put(self.fake, FAKE_CLAUDE)
        old = drill.claude_cmd
        drill.claude_cmd = lambda: [sys.executable, self.fake]
        self.addCleanup(setattr, drill, "claude_cmd", old)
        self.conf = drill.claude_config(self.run)
        drill.make_claude_config = self.make_config  # the real one here, with a fake claude

    def calls(self):
        return [json.loads(line) for line in (drill.read(os.path.join(self.tmp, "fake", "calls.jsonl")) or "").splitlines()]

    def snapshot(self, root):
        out = {}
        for d, _, files in os.walk(root):
            for f in files:
                path = os.path.join(d, f)
                with open(path, "rb") as fh:
                    out[path] = (fh.read(), os.stat(path).st_mtime)
        return out

    def test_the_config_holds_the_login_and_nothing_else_of_the_users(self):
        before = self.snapshot(self.src)
        self.assertEqual(drill.make_claude_config(self.run), self.conf)
        self.assertEqual(drill.read(os.path.join(self.conf, ".credentials.json")), '{"secret": 1}')
        for other in ("history.jsonl", os.path.join("plugins", "installed_plugins.json")):
            self.assertFalse(os.path.exists(os.path.join(self.conf, other)), other)
        self.assertEqual(json.loads(drill.read(os.path.join(self.conf, "settings.json"))),
                         {"crossSessionInbound": "accept",  # the drill's own, not the user's theme
                          "env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
                                  "DISABLE_AUTOUPDATER": "1"}})
        state = json.loads(drill.read(os.path.join(self.conf, ".claude.json")))
        self.assertTrue(state["hasCompletedOnboarding"])
        run = self.run.replace("\\", "/")
        self.assertEqual(state["projects"], dict((p, {"hasTrustDialogAccepted": True})
                                                 for p in (run, run + "/shop", run + "/site")))
        # superpowers from the marketplace the user has it from, installed into the drill's config
        self.assertEqual([c["argv"] for c in self.calls()], [
            ["plugin", "marketplace", "add", "anthropics/claude-plugins-official"],
            ["plugin", "install", "superpowers@claude-plugins-official"]])
        self.assertEqual(set(c["conf"] for c in self.calls()), {self.conf})
        self.assertEqual(self.snapshot(self.src), before)  # the user's config is read, never written
        drill.make_claude_config(self.run)  # a second part: nothing again
        self.assertEqual(len(self.calls()), 2)

    def test_no_login_to_copy_refuses(self):
        os.remove(os.path.join(self.src, ".credentials.json"))
        for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
            old = os.environ.pop(name, None)
            if old is not None:
                self.addCleanup(os.environ.__setitem__, name, old)
        with self.assertRaises(RuntimeError) as c:
            drill.make_claude_config(self.run)
        self.assertIn(".credentials.json", str(c.exception))
        self.assertEqual(self.calls(), [])

    def test_no_superpowers_refuses(self):
        put(os.path.join(self.src, "plugins", "installed_plugins.json"), json.dumps({"plugins": {}}))
        with self.assertRaises(RuntimeError) as c:
            drill.make_claude_config(self.run)
        self.assertIn("superpowers", str(c.exception))

    def test_every_claude_gets_the_runs_config(self):
        os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = "tok"
        self.addCleanup(os.environ.pop, "CLAUDE_CODE_OAUTH_TOKEN", None)
        for env in (dict(drill.clean_env(), **drill.run_env(self.run)), drill.driver_env(self.run)):
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], self.conf)
            self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "tok")  # a login by token goes through too
        self.assertEqual(drill.driver_env(self.run)["OKE_HOME"], self.home)

    def test_transcripts_are_read_from_the_runs_config(self):
        put(os.path.join(self.conf, "projects", "C--run", "s-1.jsonl"), "{}\n")
        self.assertEqual(drill.transcript("s-1", self.run), os.path.join(self.conf, "projects", "C--run", "s-1.jsonl"))
        self.assertIsNone(drill.transcript("s-1"))  # not in the user's config

    def test_stop_deletes_the_config_and_keeps_the_transcripts(self):
        drill.make_claude_config(self.run)
        put(os.path.join(self.conf, "projects", "C--run", "s-1.jsonl"), "{}\n")
        old = drill.drop_session
        drill.drop_session = lambda: None
        try:
            self.assertEqual(drill.cmd_stop(Args(self.run)), 0)
        finally:
            drill.drop_session = old
        self.assertFalse(os.path.exists(self.conf))  # the copy of the login is gone
        found = drill.transcript("s-1", self.run)
        self.assertTrue(found and os.path.exists(found), found)
        self.assertEqual(drill.cmd_stop(Args(self.run)), 0)  # a second stop: nothing left to do
        self.assertTrue(os.path.exists(drill.transcript("s-1", self.run)))

    def test_stop_deletes_read_only_files_too(self):
        # git writes its packs read-only, and Windows does not remove a read-only file
        drill.make_claude_config(self.run)
        pack = os.path.join(self.conf, "plugins", "marketplaces", "m", ".git", "objects", "pack", "pack-1.pack")
        put(pack, "x")
        os.chmod(pack, stat.S_IREAD)
        self.addCleanup(lambda: os.path.exists(pack) and os.chmod(pack, stat.S_IWRITE))
        self.assertIsNone(drill.drop_claude_config(self.run))
        self.assertFalse(os.path.exists(self.conf))

    def test_a_file_that_stays_is_reported_and_the_login_still_goes(self):
        drill.make_claude_config(self.run)
        put(os.path.join(self.conf, "!a", "held"), "x")  # still open in a program; listed before the login
        real = os.unlink

        def unlink(path, *args, **kw):
            if os.path.basename(path) == "held":
                raise PermissionError(13, "in use", path)
            real(path, *args, **kw)
        drill.os.unlink = unlink
        try:
            left = drill.drop_claude_config(self.run)
        finally:
            drill.os.unlink = real
        self.assertTrue(left and left.endswith("claude-config"), left)
        self.assertFalse(os.path.exists(os.path.join(self.conf, ".credentials.json")))

    @unittest.skipIf(os.name == "nt" or os.getuid() == 0, "needs a folder that refuses its own user")
    def test_a_folder_that_cannot_be_read_is_reported_not_raised(self):
        drill.make_claude_config(self.run)
        shut = os.path.join(self.conf, "shut")
        put(os.path.join(shut, "f"), "x")
        os.chmod(shut, 0)
        try:
            self.assertEqual(drill.drop_claude_config(self.run), self.conf)
            self.assertEqual(os.stat(shut).st_mode & 0o777, 0)  # left as it was
        finally:
            os.chmod(shut, 0o700)  # before tearDown, which has to remove it

    def test_the_drill_never_writes_the_users_claude_state(self):
        source = drill.read(os.path.join(drill.DRILL, "drill.py"))
        self.assertNotIn('".claude.json")', source.replace(
            'os.path.join(conf, ".claude.json")', ""))
        for gone in ("untrust", "note_trust", "claude_json_path"):
            self.assertFalse(hasattr(drill, gone), gone)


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
