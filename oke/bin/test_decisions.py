import io
import json
import os
import unittest

import decisions
import work
from test_board import BoardBase
from test_transcript import assistant, peer, text
from worktestutil import row


class TestDecisions(BoardBase):
    def log(self, **entry):
        work.log_event("alpha", dict(entry, ask="q"))

    def test_popups_and_messages_in_order(self):
        self.session(entries=[assistant("m", text("Two ways.\n\nApproach A or B?")),
                              peer("oke-orchestrator", "Go with A.\nKeep it small.", "2026-12-16T02:05:00.000Z")])
        self.log(at=1797386600.0, kind="permission", about="Bash: npm i x", text="allow", release=False)
        self.log(at=1797386800.0, kind="permission", about="Bash: rm y", text="", release=True)
        got = decisions.entries("alpha")
        self.assertEqual([(e["kind"], e["about"], e["text"], e["release"]) for e in got],
                         [("permission", "Bash: npm i x", "allow", False),
                          ("message", "Approach A or B?", "Go with A.\nKeep it small.", False),
                          ("permission", "Bash: rm y", "", True)])
        lines = decisions.text(got).splitlines()
        self.assertEqual([l[13:] for l in lines],  # after "MM-DD HH:MM  "
                         ["permission  Bash: npm i x -> allow", "message     Approach A or B? -> Go with A.",
                          "permission  Bash: rm y -> left to you"])

    def test_another_sessions_message_is_no_decision(self):
        self.session(entries=[peer("someone", "hello", "2026-12-16T02:05:00.000Z"),
                              peer("oke-orchestrator", "Start.", "2026-12-16T02:06:00.000Z")])
        self.assertEqual([(e["about"], e["text"]) for e in decisions.entries("alpha")], [(None, "Start.")])

    def test_an_old_entry_and_a_broken_line(self):
        self.session(entries=[])
        self.log(at=1.0, text="allow", release=False)
        with io.open(os.path.join(work.session_dir("alpha"), "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(u'{"at": 2.0, "te\n[]\n')
        got = decisions.entries("alpha")
        self.assertEqual(len(got), 1)
        self.assertIn("(not recorded) -> allow", decisions.text(got))

    def test_several_answers_show_their_values(self):
        self.session(entries=[])
        self.log(at=1.0, kind="question", about="Color? / Size?",
                 text='{"Color?": "Red", "Size?": ["S", "M"]}', release=False)
        self.assertTrue(decisions.text(decisions.entries("alpha")).endswith("Color? / Size? -> Red, S, M"))

    def test_no_transcript_still_lists_the_log(self):
        self.session()  # no transcript written
        self.log(at=1.0, kind="question", about="Color?", text="Red", release=False)
        self.assertEqual(len(decisions.entries("alpha")), 1)

    def test_a_stopped_row_of_the_same_name_is_not_this_session(self):
        self.session(status=None, entries=[peer("oke-orchestrator", "Go.", "2026-12-16T02:05:00.000Z")])
        self.fake_agents([row("alpha", "s-older", state=None, kind="interactive", status=None)])
        self.assertEqual([e["text"] for e in decisions.entries("alpha")], ["Go."])

    def test_the_sessions_cannot_be_listed(self):
        self.session(entries=[peer("oke-orchestrator", "Go.", "2026-12-16T02:05:00.000Z")])
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        self.assertEqual([e["text"] for e in decisions.entries("alpha")], ["Go."])

    def test_a_broken_line_of_the_released_ids_is_skipped(self):
        work.log_release("alpha", ["s-1", None, "s-1"])
        with io.open(os.path.join(work.session_dir("alpha"), "released.jsonl"), "a", encoding="utf-8") as f:
            f.write(u'{"at": 2.0, "sess\n[]\n{"session": 5}\n')
        work.log_release("alpha", ["s-2"])
        self.assertEqual(work.released_sessions("alpha"), ["s-1", "s-2"])

    def test_the_names_with_a_history(self):
        self.session("registered", None)
        self.log(at=1.0, text="allow")
        work.log_release("gone", ["s-1"])
        os.makedirs(work.session_dir("only-a-request"))
        with io.open(os.path.join(self.home, "work", "stray"), "w") as f:
            f.write(u"x")
        self.assertEqual(work.history_names(), ["alpha", "gone", "registered"])

    def test_cli(self):
        self.session(entries=[])
        self.assertEqual(self.cli("decisions", "alpha"), 0, self.err)
        self.assertEqual(self.out.strip(), "no decisions yet")
        self.assertEqual(self.cli("decisions", "alpha", "--json"), 0, self.err)
        self.assertEqual(json.loads(self.out), [])
        self.assertEqual(self.cli("decisions", "nobody"), 1)
        self.assertIn("unknown session", self.err)


if __name__ == "__main__":
    unittest.main()
