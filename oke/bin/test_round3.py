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
from test_oke import AG, J, SpawnBase, help_ok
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
        oke.save_state(st)
        oke.write_json_atomic(oke.children_path(self.pm), {
            "q-w1": {"agent": "q-w1", "job": "q", "pane": "w2:p1", "session": "s-w", "role": "worker"}})

    def agents(self, *agents):
        s = help_ok()
        s["agent list"] = [J({"agents": list(agents)})]
        self.fake(s)

    def test_a_new_session_in_the_recorded_pane_is_the_orchestrator(self):
        os.environ.update(HERDR_PANE_ID="w7:p1", CLAUDE_CODE_SESSION_ID="s-new")
        self.agents(AG(name=None, pane="w7:p1", session="s-new"))
        code, _, err = run_main(["job", "auto", "q"])
        self.assertEqual(code, 0, err)
        st = oke.load_state()
        self.assertTrue(st["jobs"]["q"]["auto"])
        self.assertEqual(st["orchestrator"]["session"], "s-new")
        # herdr gone now: the recorded session alone still says who it is
        self.fake({})
        self.assertEqual(run_main(["job", "auto", "q", "--off"])[0], 0)

    def test_a_worker_pane_is_still_refused(self):
        os.environ.update(HERDR_PANE_ID="w2:p1", CLAUDE_CODE_SESSION_ID="s-w")
        self.agents(AG(name="q-w1", pane="w2:p1", session="s-w"), AG(name=None, pane="w7:p1", session="s-old"))
        code, _, err = run_main(["job", "auto", "q"])
        self.assertEqual(code, 1)
        self.assertIn("only the orchestrator", err)
        self.assertEqual(oke.load_state()["orchestrator"]["session"], "s-old")

    def test_a_worker_in_a_pane_id_that_came_back_is_refused(self):
        os.environ.update(HERDR_PANE_ID="w7:p1", CLAUDE_CODE_SESSION_ID="s-w")
        self.agents(AG(name="q-w1", pane="w7:p1", session="s-w"))
        self.assertEqual(run_main(["job", "auto", "q"])[0], 1)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-other"
        self.agents(AG(name="some-agent", pane="w7:p1", session="s-other"))
        self.assertEqual(run_main(["job", "auto", "q"])[0], 1)
        self.assertFalse(oke.load_state()["jobs"]["q"].get("auto"))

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


class TestQueue(PmBase):
    def setUp(self):
        PmBase.setUp(self)
        self.pmc("add", "a")
        for name in ("one", "two"):
            self.assertEqual(self.cli("job", "new", name, "--pm", "a", "--path", self.repo), 0, self.err)
            self.write("home/jobs/%s/plan.md" % name, "job: %s\n---\n## Workspace\nnone\n" % name)
            st = oke.load_state()
            st["jobs"][name]["workspace_said"] = "here"  # the user said: in their checkout
            oke.save_state(st)

    def test_a_job_waits_for_the_other_in_its_checkout_until_that_one_is_done(self):
        self.advance("one", "working")
        self.advance("two", "awaiting_approval")
        self.assertEqual(self.cli("job", "phase", "two", "working"), 3, self.err)
        self.assertEqual(json.loads(self.out)["waits_for"], "one")
        st = oke.load_state()
        st["jobs"]["one"]["phase"] = "done"
        oke.save_state(st)
        self.assertEqual(self.cli("job", "phase", "two", "working"), 0, self.err)
        self.assertEqual(oke.load_state()["jobs"]["two"]["phase"], "working")

    def test_the_name_waited_for_is_read_again(self):
        self.advance("one", "working")
        self.advance("two", "awaiting_approval")
        self.assertEqual(self.cli("job", "phase", "two", "working"), 3)
        st = oke.load_state()
        st["jobs"]["two"]["queued"]["for"] = "someone-old"
        oke.save_state(st)
        self.assertEqual(oke.waits_for(oke.load_state(), "two"), "one")
        info = oke.load_state()["jobs"]["two"]
        self.assertEqual(oke.job_step("two", info, None, oke.waits_for(oke.load_state(), "two"))[0],
                         "waiting for one to finish")


class TestRunTimed(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_command_runs_in_its_own_session(self):
        p = oke.run_timed([sys.executable, "-c", "import os; print(os.getsid(0))"], stdout=subprocess.PIPE)
        self.assertNotEqual(int(p.stdout.decode().strip()), os.getsid(0))


if __name__ == "__main__":
    unittest.main()
