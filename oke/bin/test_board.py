import io
import json
import os
import re
import time
import unittest

import board
import core
import held
import launch
import transcript
import watch
import work
from test_transcript import assistant, peer, text
from worktestutil import WorkBase, row


def live(name, sid, status, waiting=None):
    r = row(name, sid, state=None, kind="interactive", status=status)
    if waiting:
        r["waitingFor"] = waiting
    return r


class BoardBase(WorkBase):
    def setUp(self):
        super(BoardBase, self).setUp()
        self.conf = self.path("claude-config")
        os.environ["CLAUDE_CONFIG_DIR"] = self.conf
        self.agents = []

    def session(self, name="alpha", status="idle", waiting=None, entries=None, **fields):
        """A work session; `status` is its live row's (None: not running); `entries` its transcript."""
        with core.locked("work"):
            data = work.load_work()
            fields.setdefault("runtime", "bg")
            data["sessions"][name] = work.new_record(data, agent=name, session="s-" + name, **fields)
            work.save_work(data)
        if status is not None:
            self.agents.append(live(name, "s-" + name, status, waiting))
        self.fake_agents(self.agents)
        if entries is not None:
            folder = os.path.join(self.conf, "projects", "C--w")
            os.makedirs(folder, exist_ok=True)
            with io.open(os.path.join(folder, "s-%s.jsonl" % name), "w", encoding="utf-8") as f:
                for e in entries:
                    f.write(json.dumps(e, ensure_ascii=False) + u"\n")

    def one(self, name="alpha"):
        return next(r for r in board.rows() if r["name"] == name)


class TestRows(BoardBase):
    def test_the_state_as_claude_agents_reports_it(self):
        self.session("a", "busy")
        self.session("b", "idle")
        self.session("c", "waiting", "permission prompt")
        self.session("d", None)
        got = dict((r["name"], (r["state"], r["waiting_for"])) for r in board.rows())
        self.assertEqual(got, {"a": ("busy", None), "b": ("idle", None), "c": ("waiting", "permission prompt"),
                               "d": ("stopped", None)})

    def test_the_last_message_as_it_is(self):
        self.session(entries=[assistant("m1", text(u"I wrote the design.\n\nDo you approve this design?"))])
        r = self.one()
        self.assertEqual(r["message"], u"I wrote the design.\n\nDo you approve this design?")
        self.assertEqual(r["line"], u"Do you approve this design?")
        self.assertEqual(r["state"], "idle")  # a question mark is no state of its own

    def test_the_switches(self):
        work.set_switch(None, "after", True)
        self.session("a", before=True)
        self.session("b", runtime="herdr")
        a, b = board.rows()
        self.assertEqual((a["before"], a["after"], a["runtime"]), (True, True, "bg"))
        self.assertEqual((b["before"], b["after"], b["runtime"]), (False, True, "herdr"))

    def test_a_held_popup(self):
        self.session(status="busy")
        held.open_ask("alpha", "question", {"questions": [{"question": "Which color?"}]})
        self.assertEqual(self.one()["held"], "Which color?")
        self.session("beta", status="waiting", waiting="permission prompt")
        held.open_ask("beta", "permission", {"tool_name": "Bash", "tool_input": {"command": "x"}})
        self.assertEqual(self.one("beta")["held"], "Bash wants permission")
        self.session("gamma")
        self.assertIsNone(self.one("gamma")["held"])

    def test_the_orchestrators_last_message_by_message_or_answer(self):
        self.session(entries=[peer("oke-orchestrator", u"Approved.\nGo on.", "2026-12-16T02:00:00.000Z"),
                              peer("someone", "hi", "2026-12-16T03:00:00.000Z")])
        self.assertEqual(self.one()["orchestrator_said"], u"Approved.")
        ask = held.open_ask("alpha", "permission", {})
        work.answer("alpha", ask, "allow")  # now: later than the message
        self.assertEqual(self.one()["orchestrator_said"], u"answered a held popup: allow")
        ask = held.open_ask("alpha", "permission", {})
        work.release("alpha", ask)
        self.assertEqual(self.one()["orchestrator_said"], u"released a held popup to you")
        self.session("beta")
        self.assertIsNone(self.one("beta")["orchestrator_said"])


class TestHeader(BoardBase):
    def test_header(self):
        self.session()
        self.assertEqual(board.header(), {"orchestrator": "none", "watching": False,
                                          "defaults": {"before": False, "after": False}})
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        work.set_switch(None, "before", True)
        self.agents.append(live("whatever-name", "s-o", "busy"))
        self.fake_agents(self.agents)
        watch.beat("s-o")
        self.assertEqual(board.header(), {"orchestrator": "alive", "watching": True,
                                          "defaults": {"before": True, "after": False}})

    def test_board_cli(self):
        self.session(entries=[assistant("m", text("Design written.\n\nShall I?"))], before=True)
        self.assertEqual(self.cli("board", "--json"), 0)
        got = json.loads(self.out)
        self.assertEqual(got["header"]["orchestrator"], "none")
        self.assertEqual([(r["name"], r["state"]) for r in got["rows"]], [("alpha", "idle")])
        self.assertEqual(self.cli("board"), 0)
        self.assertIn("orchestrator: none (not watching)   new sessions: before off, after off", self.out)
        # the last message as it is, every line
        self.assertIn("alpha  idle  before on  after off\n    Design written.\n    \n    Shall I?", self.out)


class TestBand(BoardBase):
    def orchestrate(self, beating=True):
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        if beating:
            watch.beat("s-o")

    def switches(self, name, before, after):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name]["before"] = before
            data["sessions"][name]["after"] = after
            work.save_work(data)

    def test_band_work_states(self):
        self.session("a", before=True, after=False)
        self.session("b", before=False, after=False, adopted=True)
        self.orchestrate(beating=False)
        got = board.band("s-a")
        self.assertEqual((got["role"], got["name"], got["adopted"], got["state"], got["before"], got["after"]),
                         ("work", "a", False, "unwatched", True, False))
        self.assertEqual(board.band("s-b")["state"], "resting")
        self.assertTrue(board.band("s-b")["adopted"])
        watch.beat("s-o")
        self.assertEqual(board.band("s-a")["state"], "watching")
        self.assertEqual(board.band("s-b")["state"], "resting")
        self.switches("a", False, True)
        self.assertEqual(board.band("s-a")["state"], "watching")

    def test_band_orchestrator(self):
        self.session("a", before=True, after=False)
        self.session("b", before=False, after=True)
        self.session("c", before=False, after=False)
        self.orchestrate(beating=False)
        got = board.band("s-o")
        self.assertEqual((got["role"], got["name"], got["state"], got["watched"]), ("orchestrator", None, "unwatched", 2))
        watch.beat("s-o")
        self.assertEqual(board.band("s-o")["state"], "watching")
        self.switches("a", False, False)
        self.switches("b", False, False)
        got = board.band("s-o")
        self.assertEqual((got["state"], got["watched"]), ("resting", 0))

    def test_band_other_session(self):
        self.session("a")
        self.orchestrate()
        got = board.band("s-nobody")
        self.assertEqual(got, {"role": None, "name": None, "adopted": False, "state": None, "before": False,
                               "after": False, "watched": 0, "size": "medium", "mascot": "cat"})

    def test_band_size(self):
        for value, want in (("off", "off"), ("small", "small"), ("large", "large"), ("huge", "medium"), (3, "medium")):
            core.write_json_atomic(os.path.join(core.oke_home(), "config.json"), {"band_size": value})
            self.assertEqual(board.band("s-x")["size"], want)

    def test_band_mascot(self):
        for value, want in (("heart", "heart"), ("crown", "crown"), ("disco", "cat"), ("dragon", "cat"), (None, "cat"), (3, "cat")):
            core.write_json_atomic(os.path.join(core.oke_home(), "config.json"), {"band_mascot": value})
            self.assertEqual(board.band("s-x")["mascot"], want)

    def test_band_mascots_match_the_mod(self):
        ts = open(os.path.join(os.path.dirname(__file__), "..", "hooks", "band.ts"), encoding="utf-8").read()
        line = next(l for l in ts.splitlines() if l.startswith("export type Mascot ="))
        self.assertEqual(sorted(re.findall(r"'(\w+)'", line)), sorted(board.MASCOTS))

    def test_band_lists_no_agents(self):
        self.session("a", before=True)
        self.orchestrate()

        def boom(*args, **kwargs):
            raise AssertionError("band listed the agents")
        real, watch.agent_rows = watch.agent_rows, boom
        try:
            self.assertEqual(board.band("s-a")["state"], "watching")
            self.assertEqual(board.band("s-o")["role"], "orchestrator")
        finally:
            watch.agent_rows = real

    def test_band_cli(self):
        self.session("a")
        self.orchestrate()
        self.assertEqual(self.cli("band", "--session", "s-a", "--json"), 0)
        self.assertEqual(json.loads(self.out)["name"], "a")

    def test_row_adopted(self):
        self.session("a")
        self.session("b", adopted=True)
        self.assertFalse(self.one("a")["adopted"])
        self.assertTrue(self.one("b")["adopted"])


class TestOneRead(BoardBase):
    def test_each_transcript_is_read_once_per_row(self):
        self.session(entries=[assistant("m", text("Done."))])
        opened = []
        real = transcript.backwards

        def spy(path, limit=None):
            opened.append(path)
            return real(path, limit)
        transcript.backwards = spy
        self.addCleanup(setattr, transcript, "backwards", real)
        board.rows()
        self.assertEqual(len(opened), 1)

    def test_the_later_of_a_message_and_an_answer_wins_to_the_fraction(self):
        # a message and a popup answer in the same second: the full times decide
        self.session(entries=[peer("oke-orchestrator", "sent", "2026-12-16T02:05:00.900Z")])
        at = 1797386700.5  # 02:05:00.500, before the message
        work.log_event("alpha", {"at": at, "ask": "q", "text": "Blue", "release": False})
        self.assertEqual(board.rows()[0]["orchestrator_said"], "sent")


class TestWhere(BoardBase):
    def test_where_names_work_json(self):
        self.assertEqual(self.cli("where", "--json"), 0)
        got = json.loads(self.out)
        self.assertEqual(os.path.normcase(got["work"]), os.path.normcase(os.path.join(self.home, "work.json")))
        self.assertEqual(os.path.normcase(got["home"]), os.path.normcase(self.home))
        # the one definition of the names: the mod reads them here, the first prompt and the board use the same
        self.assertEqual((got["orchestrator_name"], got["former_name"]), (work.ORCHESTRATOR_NAME, work.FORMER_NAME))
        self.assertIn(work.ORCHESTRATOR_NAME, launch.DELEGATION)
        mod = core.read_text(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "board.tsx"))
        self.assertNotIn(work.ORCHESTRATOR_NAME, mod)


class TestUnknown(BoardBase):
    def test_rows_and_header_say_unknown(self):
        self.session(entries=[assistant("m", text("Done."))])
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        b = board.board()
        self.assertEqual(b["header"]["orchestrator"], "unknown")
        r = b["rows"][0]
        self.assertEqual((r["state"], r["message"]), ("unknown", "Done."))


if __name__ == "__main__":
    unittest.main()
