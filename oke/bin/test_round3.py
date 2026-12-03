# -*- coding: utf-8 -*-
"""Round 3: the orchestrator gate after a restart, the model allowlist, the in-place queue, a
command run in its own session."""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest

import oke
from test_oke import AG, J, SpawnBase, help_ok, put_pm
from test_pms import PmBase


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = oke.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestOrchestratorAfterRestart(SpawnBase):
    def setUp(self):
        SpawnBase.setUp(self)
        os.environ["HERDR_ENV"] = "1"
        self.job("q", "intake")
        st = oke.load_state()
        st["orchestrator"] = {"pane": "w7:p1", "session": "s-old"}
        put_pm(st, oke.repo_key(self.repo), {"agent": "pm-toy", "pane": "w2:p1", "session": "s-w"})
        oke.save_state(st)

    def agents(self, *agents):
        s = help_ok()
        s["agent list"] = [J({"agents": list(agents)})]
        self.fake(s)

    def test_a_new_session_in_the_recorded_pane_is_the_orchestrator(self):
        os.environ.update(HERDR_PANE_ID="w7:p1", CLAUDE_CODE_SESSION_ID="s-new")
        self.agents(AG(name=None, pane="w7:p1", session="s-new"))
        code, _, err = run_main(["job", "rounds", "q", "7"])
        self.assertEqual(code, 0, err)
        st = oke.load_state()
        self.assertEqual(st["jobs"]["q"]["review_rounds"], 7)
        self.assertEqual(st["orchestrator"]["session"], "s-new")
        # herdr gone now: the recorded session alone still says who it is
        self.fake({})
        self.assertEqual(run_main(["job", "rounds", "q", "8"])[0], 0)

    def test_a_pm_pane_is_still_refused(self):
        os.environ.update(HERDR_PANE_ID="w2:p1", CLAUDE_CODE_SESSION_ID="s-w")
        self.agents(AG(name="pm-toy", pane="w2:p1", session="s-w"), AG(name=None, pane="w7:p1", session="s-old"))
        code, _, err = run_main(["job", "rounds", "q", "7"])
        self.assertEqual(code, 1)
        self.assertIn("only the orchestrator", err)
        self.assertEqual(oke.load_state()["orchestrator"]["session"], "s-old")

    def test_a_pm_in_a_pane_id_that_came_back_is_refused(self):
        os.environ.update(HERDR_PANE_ID="w7:p1", CLAUDE_CODE_SESSION_ID="s-w")
        self.agents(AG(name="pm-toy", pane="w7:p1", session="s-w"))
        self.assertEqual(run_main(["job", "rounds", "q", "7"])[0], 1)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-other"
        self.agents(AG(name="some-agent", pane="w7:p1", session="s-other"))
        self.assertEqual(run_main(["job", "rounds", "q", "7"])[0], 1)
        self.assertNotIn("review_rounds", oke.load_state()["jobs"]["q"])

    def test_the_claim_records_the_callers_session(self):
        os.environ.update(HERDR_PANE_ID="w5:p1", CLAUDE_CODE_SESSION_ID="s-claim")
        st = oke.load_state()
        st["orchestrator"] = {}
        oke.save_state(st)
        self.agents()
        code, _, err = run_main(["status", "--claim"])
        self.assertEqual(code, 0, err)
        orch = oke.load_state()["orchestrator"]
        self.assertEqual((orch["pane"], orch["session"]), ("w5:p1", "s-claim"))


class TestAllowedModels(SpawnBase):
    def args(self, header, allowed):
        config = oke.load_config()
        config.update(lean_launch=False, allowed_models=allowed)
        config["models"]["pm"] = "free-coder"
        argv = oke.launch_args("pm", config, self.home, self.home, header=header)
        return argv[argv.index("--model") + 1]

    def test_a_header_model_outside_the_list_falls_back(self):
        self.assertEqual(self.args({"model": "claude-opus-4"}, ["free-coder", "free-fast"]), "free-coder")
        self.assertEqual(self.args({"model": "free-fast"}, ["free-coder", "free-fast"]), "free-fast")
        self.assertEqual(self.args({"model": "sonnet"}, []), "sonnet")  # empty: any
        self.assertEqual(oke.load_config()["allowed_models"], [])

    def test_review_subagents_run_on_opus_by_default_and_no_worker_model_is_kept(self):
        # the mod gives every review subagent models.reviewer (tick's reviewer_model)
        models = oke.load_config()["models"]
        self.assertEqual(models["reviewer"], "opus")
        self.assertNotIn("worker", models)


class TestRunTimed(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_command_runs_in_its_own_session(self):
        p = oke.run_timed([sys.executable, "-c", "import os; print(os.getsid(0))"], stdout=subprocess.PIPE)
        self.assertNotEqual(int(p.stdout.decode().strip()), os.getsid(0))


if __name__ == "__main__":
    unittest.main()
