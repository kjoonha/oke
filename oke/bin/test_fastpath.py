# -*- coding: utf-8 -*-
"""The light path: the PM pick, the step's elapsed time on the board, the queue order after an answer,
questions in the user's language, and the review round cap."""
import io
import json
import os
import time
import unittest

from test_slice3 import S3Base, NL
from test_oke import J
import oke


def QUESTION(seq, body):
    return "type: question%sseq: %d%s---%s## Questions%s%s%s" % (NL, seq, NL, NL, NL, body, NL)


class TriageBase(S3Base):
    def setUp(self):
        super(TriageBase, self).setUp()
        self.fake({"agent list": [J({"agents": []})] * 20})  # status asks herdr, which CI lacks

    def intake(self, job, words):
        self.put(os.path.join(self.home, "jobs", job, "intake.md"),
                 u"job: %s\n---\n## Desired result\nx\n## User's words\n%s\n" % (job, words))


class TestPmPick(TriageBase):
    def test_only_fit_names_the_one_pm_that_worked_there(self):
        st = oke.load_state()
        st["pms"]["api"] = {"pm": {}, "places": [oke.real_dir(self.repo)]}
        st["pms"]["docs"] = {"pm": {}, "places": [self.path("other")]}
        oke.save_state(st)
        self.assertEqual(self.cli("pm", "list", "--path", self.repo), 0, self.err)
        fits = dict((p["name"], p["only_fit"]) for p in json.loads(self.out))
        self.assertEqual(fits, {"api": True, "docs": False})
        st = oke.load_state()
        st["pms"]["docs"]["places"].append(oke.real_dir(self.repo))
        oke.save_state(st)
        self.assertEqual(self.cli("pm", "list", "--path", self.repo), 0, self.err)
        self.assertFalse(any(p["only_fit"] for p in json.loads(self.out)))


class TestBoardElapsed(TriageBase):
    def test_now_says_how_long_the_step_runs(self):
        self.job("fix-a", "planning")
        self.intake("fix-a", "fix report.py")
        self.pm_job("fix-a", 1, "type: waiting%sseq: 1%son: planner subagent a1%s---%s" % (NL, NL, NL, NL))
        report = os.path.join(self.home, "jobs", "fix-a", "pm", "report.md")
        os.utime(report, (time.time() - 12 * 60 - 5, time.time() - 12 * 60 - 5))
        state = oke.load_state()
        tree = oke.board_tree(state, [])
        lines = [t for _, t in oke.board_lines(tree)]
        self.assertIn(u"job fix-a: planning · 12 min", lines)
        self.assertEqual(oke.step_elapsed(125 * 60), "2 h 5 min")


if __name__ == "__main__":
    unittest.main()
