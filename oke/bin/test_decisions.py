import io
import json
import os
import time
import unittest

import adopt
import board
import core
import decisions
import work
from test_board import BoardBase
from test_transcript import REFUSED, assistant, call, peer, result, text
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

    def test_damage_in_the_released_ids_costs_only_its_line(self):
        work.log_release("alpha", ["s-1"])
        with io.open(os.path.join(work.session_dir("alpha"), "released.jsonl"), "ab") as f:
            f.write(b'\xc7\xd1 a note\n{"at": 2.0, "sess')  # not UTF-8, then a line cut short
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


def clock(year, month, day, hour=0, minute=0):
    return time.mktime((year, month, day, hour, minute, 0, 0, 0, -1))


class TestAllSessions(BoardBase):
    T = 1797386400.0  # 2026-12-16T02:00:00Z

    def log(self, name, after, about):
        work.log_event(name, {"at": self.T + after, "kind": "permission", "about": about, "text": "allow"})

    def two(self):
        self.session("alpha", entries=[peer("oke-orchestrator", "From alpha.", "2026-12-16T02:05:00.000Z")])
        self.session("beta-longer", entries=[peer("oke-orchestrator", "From beta.", "2026-12-16T02:03:00.000Z")])
        self.log("alpha", 60, "a1")
        self.log("beta-longer", 600, "b1")

    def seen(self, found):
        return [(e["name"], e["about"] or e["text"]) for e in found]

    ALL = [("alpha", "a1"), ("beta-longer", "From beta."), ("alpha", "From alpha."), ("beta-longer", "b1")]

    def test_every_session_in_order_of_time(self):
        self.two()
        found = decisions.all_entries()
        self.assertEqual(self.seen(found), self.ALL)
        lines = decisions.text(found).splitlines()
        self.assertEqual(lines[0][13:], "alpha        permission  a1 -> allow")
        self.assertEqual(lines[1][13:], "beta-longer  message     (not recorded) -> From beta.")

    def test_a_released_session_is_listed_in_full(self):
        self.two()
        adopt.release_session("alpha")
        self.assertEqual(self.seen(decisions.all_entries()), self.ALL)
        self.assertEqual([e["about"] or e["text"] for e in decisions.entries("alpha")], ["a1", "From alpha."])

    def give_id(self, sid):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["alpha"]["session"] = sid
            work.save_work(data)

    def of_alpha(self):
        return [e["about"] or e["text"] for e in decisions.entries("alpha")]

    def test_a_released_name_started_again_shows_the_new_session_only(self):
        self.two()
        adopt.release_session("alpha")
        self.agents = [a for a in self.agents if a["name"] != "alpha"]
        self.session("alpha", None)
        self.give_id("s-new")
        self.assertEqual(self.of_alpha(), [])
        self.log("alpha", 900, "a2")
        self.assertEqual(self.of_alpha(), ["a2"])
        self.assertEqual(self.seen(decisions.all_entries()), self.ALL + [("alpha", "a2")])  # nothing is lost
        adopt.release_session("alpha")
        self.assertEqual(self.of_alpha(), ["a1", "From alpha.", "a2"])  # no session has the name now: all of them

    def test_what_was_said_before_a_clear_is_the_same_session(self):
        self.two()
        self.agents = [a for a in self.agents if a["name"] != "alpha"]
        self.fake_agents(self.agents)
        self.give_id("s-new")
        work.log_release("alpha", ["s-alpha"], cleared=True)
        self.assertEqual(self.of_alpha(), ["a1", "From alpha."])
        self.assertEqual(board._last_answer("alpha", work.load_work()["sessions"]["alpha"])[1], "allowed a1")

    def test_one_session_id_under_two_names_is_listed_once_under_the_registered_one(self):
        self.two()
        adopt.release_session("alpha")
        self.session("zeta", None)
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["zeta"]["session"] = "s-alpha"  # adopted again under another name
            work.save_work(data)
        self.assertEqual([n for n, t in self.seen(decisions.all_entries()) if t == "From alpha."], ["zeta"])

    def test_since(self):
        self.two()
        self.assertEqual(self.seen(decisions.all_entries(since=self.T + 300)), self.ALL[2:])
        self.assertEqual([e["about"] or e["text"] for e in decisions.entries("alpha", since=self.T + 61)],
                         ["From alpha."])

    def test_the_forms_of_since(self):
        now = clock(2026, 12, 23, 7, 30)
        for word, want in (("8h", now - 8 * 3600), ("30m", now - 1800),
                           ("23:00", clock(2026, 12, 22, 23)), ("06:00", clock(2026, 12, 23, 6)),
                           ("07:30", now), ("12-22", clock(2026, 12, 22)),
                           ("12-22 23:00", clock(2026, 12, 22, 23)), ("12-24", clock(2025, 12, 24)),
                           ("2026-12-22", clock(2026, 12, 22)), ("2026-12-22 23:00", clock(2026, 12, 22, 23))):
            self.assertEqual(decisions.since(word, now), want, word)

    def test_a_since_that_is_none_of_the_forms(self):
        for word in ("25:00", "13-40", "8", "", "yesterday", "-3h", "9999999999h", "2026-02-30"):
            with self.assertRaises(work.WorkError, msg=word) as cm:
                decisions.since(word)
            self.assertIn("--since takes", str(cm.exception))

    def test_cli_of_every_session(self):
        self.assertEqual(self.cli("decisions"), 0, self.err)
        self.assertEqual(self.out.strip(), "no decisions yet")
        self.two()
        self.assertEqual(self.cli("decisions", "--json"), 0, self.err)
        self.assertEqual(self.seen(json.loads(self.out)), self.ALL)
        cut = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.T + 300))
        self.assertEqual(self.cli("decisions", "--since", cut), 0, self.err)
        self.assertEqual(len(self.out.splitlines()), 2)
        self.assertEqual(self.cli("decisions", "alpha", "--since", cut), 0, self.err)
        self.assertEqual(len(self.out.splitlines()), 1)
        self.assertEqual(self.cli("decisions", "--since", "2030-01-01"), 0, self.err)
        self.assertEqual(self.out.strip(), "no decisions since 01-01 00:00")
        self.assertEqual(self.cli("decisions", "--since", "soon"), 1)
        self.assertIn("--since takes", self.err)


class TestRefusals(BoardBase):
    def test_what_the_person_refused_is_listed(self):
        self.session(entries=[call("t1", command="git push --force"),
                              result("t1", REFUSED + "To tell you how to proceed, the user said:\nnot now", True)])
        got = decisions.entries("alpha")
        self.assertEqual([(e["kind"], e["about"], e["text"], e["refused"]) for e in got],
                         [("permission", "Bash: git push --force", "not now", True)])
        self.assertTrue(decisions.text(got).endswith("Bash: git push --force -> you refused it: not now"))

    def test_since_in_days(self):
        self.assertEqual(decisions.since("2d", now=1000000.0), 1000000.0 - 2 * 86400)


if __name__ == "__main__":
    unittest.main()
