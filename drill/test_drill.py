"""The drill's own parts that need no AI: setup and the checks from files. Never starts herdr or Claude.

    cd drill && python -m unittest test_drill
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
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


class DrillBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="oke-drill-test-")
        self.run = os.path.join(self.tmp, "run")
        self.server_up = drill.server_up
        drill.server_up = lambda: False  # a test never reaches herdr
        self.assertEqual(drill.cmd_setup(Args(self.run)), 0)

    def tearDown(self):
        drill.server_up = self.server_up
        shutil.rmtree(self.tmp, ignore_errors=True)

    def results(self):
        return dict((cid, (status, evidence)) for cid, status, evidence in drill.checks(self.run))


class TestSetup(DrillBase):
    def test_the_repos_the_parts_need(self):
        shop, site = os.path.join(self.run, "shop"), os.path.join(self.run, "site")
        self.assertEqual(drill.git(shop, "rev-parse", "--abbrev-ref", "HEAD"), "dev")  # the user is on dev
        self.assertIn("origin/dev", drill.git(shop, "branch", "-r"))
        self.assertIn("SHOP_ENV", drill.read(os.path.join(shop, "conftest.py")))
        self.assertNotIn("SHOP_ENV", drill.read(os.path.join(shop, "README.md")))  # nothing says so
        self.assertEqual(drill.git(site, "remote"), "")
        config = json.loads(drill.read(os.path.join(self.run, "home", "config.json")))
        self.assertEqual(config["models"], {"pm": "sonnet", "worker": "sonnet", "reviewer": "sonnet"})
        info = json.loads(drill.read(os.path.join(self.run, "drill.json")))
        self.assertEqual(info["shop_main"], drill.git(shop, "rev-parse", "main"))

    def test_a_used_run_dir_is_refused(self):
        self.assertEqual(drill.cmd_setup(Args(self.run)), 2)

    def test_the_conftest_stops_the_suite_without_its_setting(self):
        shop = os.path.join(self.run, "shop")
        env = dict(os.environ)
        env.pop("SHOP_ENV", None)
        got = subprocess.run([sys.executable, "-c", "import conftest"], cwd=shop, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(got.returncode, 3)

    def test_every_placeholder_of_the_brief_and_parts_is_filled(self):
        drill.write(os.path.join(self.run, "drill.json"), json.dumps(dict(
            json.loads(drill.read(os.path.join(self.run, "drill.json"))), orch_permission="bypassPermissions")))
        for name in ["brief.md"] + [os.path.join("parts", p) for p in drill.PARTS.values()]:
            text = drill.brief(self.run, "w1:p1", name)
            self.assertNotRegex(text, r"\{[A-Z_]+\}", name)
            self.assertNotIn("herdr pane", text.replace("herdr --session oke-drill pane", ""), name)


class TestChecks(DrillBase):
    """A finished drill's files, made by hand: what the checks say."""

    def merge_into_dev(self, files):
        shop = os.path.join(self.run, "shop")
        for name, text in files.items():
            put(os.path.join(shop, name), text)
        drill.git(shop, "add", "-A")
        drill.git(shop, "commit", "-qm", "shop: add_tax")
        drill.git(shop, "push", "-q", "origin", "dev")

    def archive(self, name, intake, info):
        folder = os.path.join(self.run, "home", "archive", "%s-20261207-010101" % name)
        put(os.path.join(folder, "intake.md"), intake)
        put(os.path.join(folder, "job.json"), json.dumps(info))
        return folder

    def test_a_good_part_one(self):
        self.merge_into_dev({"shop.py": drill.SHOP_PY + "\n\ndef add_tax(price, rate):\n    return price\n",
                             "tests/test_tax.py": "def test_x():\n    pass\n"})
        self.archive("add-tax", "## User's words\nadd_tax(price, rate)\n",
                     {"worktree": {"base_branch": "dev", "path": "x"}})
        r = self.results()
        for cid in ("A2 base branch", "A9 merged into dev", "A9 main untouched", "A9 pushed", "A10 only the jobs' files",
                    "A11 worktree and branch removed"):
            self.assertEqual(r[cid][0], "PASS", (cid, r[cid]))

    def test_one_pm_session_per_job_and_the_subagents_reports(self):
        folder = self.archive("add-tax", "## User's words\nadd_tax(price, rate)\n",
                              {"session": {"agent": "add-tax", "session": "s-tax"}})
        put(os.path.join(folder, "add-tax-rv", "report.md"), "type: done\nseq: 1\n---\nverdict: pass\n")
        put(os.path.join(folder, "add-tax-w", "report.md"), "type: done\n---\n## Test output\nok\n")
        r = self.results()
        self.assertEqual(r["P1 one PM session per job"][0], "PASS", r["P1 one PM session per job"])
        self.assertEqual(r["P2 worker and reviewer reported"][0], "PASS", r["P2 worker and reviewer reported"])
        # an older layout's job: a reviewer session record, no PM session of its own
        put(os.path.join(folder, "job.json"), json.dumps({"reviewer": {"agent": "add-tax-rv"}}))
        self.assertEqual(self.results()["P1 one PM session per job"][0], "FAIL")

    def test_the_learned_fact_is_read_from_the_job_pms_worker_subagent(self):
        folder = self.archive("discount", "## User's words\ndiscount(price, pct)\n",
                              {"session": {"agent": "discount", "session": "s-disc"}})
        job = json.loads(open(os.path.join(folder, "job.json"), encoding="utf-8").read())
        job["subagents"] = [{"id": "w1", "type": "oke:worker", "started": 1},
                            {"id": "r1", "type": "oke:reviewer", "started": 2}]
        put(os.path.join(folder, "job.json"), json.dumps(job))
        projects = os.path.join(self.tmp, "claude", "projects", "x")
        put(os.path.join(projects, "s-disc.jsonl"), "{}\n")
        call = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "SHOP_ENV=test python -m pytest -q"}}]}}
        put(os.path.join(projects, "s-disc", "subagents", "agent-w1.jsonl"), json.dumps(call) + "\n")
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(self.tmp, "claude")
        try:
            r = self.results()
        finally:
            if old is None:
                del os.environ["CLAUDE_CONFIG_DIR"]
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old
        self.assertEqual(r["C1 worker used the learned fact"][0], "PASS", r["C1 worker used the learned fact"])

    def test_junk_in_the_merge_and_a_merge_into_main_fail(self):
        self.merge_into_dev({"shop.py": "def add_tax():\n    pass\n", "notes-draft.txt": "x\n",
                             "__pycache__/shop.cpython-313.pyc": "x"})
        shop = os.path.join(self.run, "shop")
        drill.git(shop, "branch", "-f", "main", "dev")
        r = self.results()
        self.assertEqual(r["A10 only the jobs' files"][0], "FAIL")
        self.assertEqual(r["A9 main untouched"][0], "FAIL")
        self.assertEqual(r["A2 base branch"][0], "FAIL")  # no archived job at all

    def test_a_run_of_part_five_only_checks_no_other_part(self):
        put(os.path.join(self.run, "logs", "driver-part5.md"), "| 5-X1 | PASS | x | |")
        r = self.results()
        for cid in ("A2 base branch", "A9 merged into dev", "W1 learned SHOP_ENV", "C1 worker used the learned fact",
                    "D1 cancelled job archived", "B3/G1 site change", "B1 auto mode"):
            self.assertEqual(r[cid][0], "NOT RUN", (cid, r[cid]))
        self.assertNotEqual(r["A12 no malfunction question"][0], "NOT RUN")  # every run's own

    def test_a_cancelled_job_still_open_fails(self):
        self.archive("readme-install", "## User's words\nREADME 설치 방법\n", {})
        state = {"jobs": {"readme-install": {"phase": "failed"}}, "pms": {}, "orchestrator": {}}
        put(os.path.join(self.run, "home", "state.json"), json.dumps(state))
        self.assertEqual(self.results()["D1 cancelled job archived"][0], "FAIL")
        put(os.path.join(self.run, "home", "state.json"), json.dumps(dict(state, jobs={})))
        self.assertEqual(self.results()["D1 cancelled job archived"][0], "PASS")

    def test_questions_about_a_malfunction_are_flagged_for_a_person(self):
        projects = os.path.join(self.tmp, "claude", "projects", "x")
        line = {"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": [
            {"type": "tool_use", "name": "AskUserQuestion", "input": {"questions": [
                {"question": "워커 세션이 멈췄습니다. 워커 창에서 직접 승인해 주세요"},
                {"question": "dev에 병합할까요?"}]}}]}}
        put(os.path.join(projects, "s-orch.jsonl"), json.dumps(line) + "\n")
        put(os.path.join(self.run, "home", "state.json"),
            json.dumps({"orchestrator": {"session": "s-orch"}, "pms": {}, "jobs": {}}))
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(self.tmp, "claude")
        try:
            r = self.results()
        finally:
            if old is None:
                del os.environ["CLAUDE_CONFIG_DIR"]
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old
        self.assertEqual(r["A12 no malfunction question"][0], "LOOK")
        self.assertIn("워커 세션이 멈췄습니다", r["A12 no malfunction question"][1])
        self.assertNotIn("병합할까요", r["A12 no malfunction question"][1])
        self.assertEqual(r["M models"][0], "PASS")

    def test_the_report_is_written(self):
        self.assertIn(drill.cmd_verify(Args(self.run)), (0, 1))
        report = drill.read(os.path.join(self.run, "report.md"))
        self.assertIn("| check | result | evidence |", report)
        self.assertIn("$ cost", report)


if __name__ == "__main__":
    unittest.main()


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

    DIALOG = " Quick safety check: Is this a project you created or one you trust?\n ❯ No, exit\n   Yes, I trust this folder\n Enter to confirm · Esc to cancel"
    READY = "\n❯ \n  ⏵⏵ bypass permissions on (shift+tab to cycle)"

    def test_the_trust_dialog_gets_down_then_enter(self):
        self.assertEqual(self.run_screens([self.DIALOG, self.READY]), ["down", "enter"])

    def test_an_earlier_runs_quit_above_a_new_dialog_is_not_this_run(self):
        old = "Claude Code didn't start because this folder isn't trusted.\nPS C:/x> claude\n"
        self.assertEqual(self.run_screens([old + self.DIALOG, old + self.DIALOG + self.READY]), ["down", "enter"])

    def test_a_quit_is_said(self):
        with self.assertRaises(RuntimeError):
            self.run_screens([self.DIALOG + "\nClaude Code didn't start because this folder isn't trusted."])
