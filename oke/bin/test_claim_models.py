# -*- coding: utf-8 -*-
"""The orchestrator's claim of where it runs, and the models an assignment may pick."""
import contextlib
import io
import os
import unittest

import team as oke
from test_oke import J, SpawnBase, help_ok, put_pm


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = oke.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestClaim(SpawnBase):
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


if __name__ == "__main__":
    unittest.main()
