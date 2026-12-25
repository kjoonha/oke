import io
import json
import os
import re
import time
import unittest
from unittest import mock

import adopt
import board
import config
import core
import held
import launch
import transcript
import watch
import work
from test_transcript import assistant, call, peer, text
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

    def orchestrate(self, beating=True):
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        if beating:
            watch.beat("s-o")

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
        work.set_switch(None, "ship", True)
        self.session("a", answer=True)
        self.session("b", runtime="herdr")
        a, b = board.rows()
        self.assertEqual((a["answer"], a["ship"], a["runtime"]), (True, True, "bg"))
        self.assertEqual((b["answer"], b["ship"], b["runtime"]), (False, True, "herdr"))

    def test_a_held_popup(self):
        self.session(status="busy")
        held.open_ask("alpha", "question", {"questions": [{"question": "Which color?"}]})
        self.assertEqual(self.one()["held"], "Which color?")
        self.session("beta", status="waiting", waiting="permission prompt")
        held.open_ask("beta", "permission", {"tool_name": "Bash", "tool_input": {"command": "x"}})
        self.assertEqual(self.one("beta")["held"], "Bash: x")
        self.session("gamma")
        self.assertIsNone(self.one("gamma")["held"])

    def test_a_held_permission_names_what_it_would_run(self):
        self.session(status="waiting", waiting="permission prompt")
        held.open_ask("alpha", "permission", {"tool_name": "Bash",
                                             "tool_input": {"command": "npm install csv-stringify\nnpm test"}})
        self.assertEqual(self.one()["held"], "Bash: npm install csv-stringify")
        self.session("beta", status="waiting", waiting="permission prompt")
        held.open_ask("beta", "permission", {"tool_name": "Edit", "tool_input": {"file_path": "src/app.py"}})
        self.assertEqual(self.one("beta")["held"], "Edit: src/app.py")
        self.session("gamma", status="waiting", waiting="permission prompt")
        held.open_ask("gamma", "permission", {"tool_name": "WebFetch", "tool_input": {}})
        self.assertEqual(self.one("gamma")["held"], "WebFetch wants permission")

    def test_the_orchestrators_last_message_by_message_or_answer(self):
        self.session(entries=[peer("oke-orchestrator", u"Approved.\nGo on.", "2026-12-16T02:00:00.000Z"),
                              peer("someone", "hi", "2026-12-16T03:00:00.000Z")])
        self.assertEqual(self.one()["orchestrator_said"], u"Approved.")
        self.assertIsInstance(self.one()["said_at"], float)  # when, so the board can say how long ago
        ask = held.open_ask("alpha", "permission", {"tool_name": "Bash", "tool_input": {"command": "npm i x"}})
        before = time.time()
        work.answer("alpha", ask, "allow")  # now: later than the message
        self.assertEqual(self.one()["orchestrator_said"], "allowed Bash: npm i x")
        self.assertGreaterEqual(self.one()["said_at"], before - 1)
        ask = held.open_ask("alpha", "permission", {"tool_name": "Bash", "tool_input": {"command": "npm i x"}})
        work.release("alpha", ask)
        self.assertEqual(self.one()["orchestrator_said"], "left to you: Bash: npm i x")
        self.session("beta")
        self.assertIsNone(self.one("beta")["orchestrator_said"])
        self.assertIsNone(self.one("beta")["said_at"])


    def test_how_long_it_has_waited_for_you(self):
        said = [assistant("m1", text(u"Merge?"))]  # 2026-12-16T02:00:00Z
        self.session("a", "idle", entries=said)
        self.session("b", "busy", entries=said)
        self.session("c", None, entries=said)
        self.session("d", "idle")
        self.session("e", "waiting", "permission prompt", entries=said)
        got = dict((r["name"], r["waiting_since"]) for r in board.rows())
        self.assertEqual(got, {"a": 1797386400.0, "b": None, "c": None, "d": None, "e": 1797386400.0})
        self.orchestrate()
        work.set_switch("a", "answer", True)
        self.assertIsNone(self.one("a")["waiting_since"])  # the orchestrator's turn

    def test_the_text_says_how_long(self):
        self.session("a", "idle", entries=[assistant("m1", text(u"Merge?"))])
        for later, said in ((12, "12s"), (4 * 60 + 5, "4m"), (3 * 3600, "3h"), (2 * 86400, "2d"), (-30, "0s")):
            with mock.patch("board.time.time", return_value=1797386400.0 + later):
                self.assertIn(u"ship off  waiting %s" % said, board.text(board.board()))


class TestUndelivered(BoardBase):
    def test_needs_you_while_it_waits_at_a_dialog(self):
        # claude agents does not list it yet; herdr does
        self.session("a", status=None, runtime="herdr", undelivered=True, answer=True)
        self.herdr_agents([{"name": "a", "pane_id": "w1:p1", "agent_status": "idle"}])
        row = self.one("a")
        self.assertEqual((row["group"], row["state"], row["line"]), ("needs_you", "waiting", "request not delivered"))

    def test_done_once_its_pane_is_gone(self):
        self.session("a", status=None, runtime="herdr", undelivered=True)
        self.herdr_agents([])
        self.assertEqual(self.one("a")["group"], "done")


class TestHeader(BoardBase):
    def test_header(self):
        self.session()
        self.assertEqual(board.header(), {"orchestrator": "none", "watching": False,
                                          "defaults": {"answer": False, "ship": False},
                                          "theme": "default", "mascot": "cat", "diff_tool": "board"})
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        work.set_switch(None, "answer", True)
        self.agents.append(live("whatever-name", "s-o", "busy"))
        self.fake_agents(self.agents)
        watch.beat("s-o")
        self.assertEqual(board.header(), {"orchestrator": "alive", "watching": True,
                                          "defaults": {"answer": True, "ship": False},
                                          "theme": "default", "mascot": "cat", "diff_tool": "board"})

    def test_the_theme_and_the_mascot_come_from_config(self):
        for value, want in (("claude", "claude"), ("plain", "plain"), ("light", "light"), ("mascot", "mascot"),
                            ("neon", "default"), (3, "default"), (None, "default")):
            core.write_json_atomic(os.path.join(core.oke_home(), "config.json"), {"theme": value, "band_mascot": "slime"})
            self.assertEqual((board.header()["theme"], board.header()["mascot"]), (want, "slime"))
            self.assertEqual(board.band("s-x")["theme"], want)

    def test_each_row_says_whose_turn_it_is(self):
        self.orchestrate()
        self.session("busy-one", "busy", answer=True)
        self.session("gone", None, answer=True)
        self.session("asks-you", "waiting", "permission prompt", answer=True)  # a popup not held: always yours
        self.session("held-one", "waiting", "permission prompt", answer=True)
        held.open_ask("held-one", "permission", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.session("yours-idle", "idle")  # switches off: nobody else answers it
        self.session("orch-idle", "idle", answer=True)  # its turn ended: the orchestrator says what is next
        got = dict((r["name"], r["group"]) for r in board.rows())
        self.assertEqual(got, {"busy-one": "working", "gone": "done", "asks-you": "needs_you",
                               "held-one": "orchestrator", "yours-idle": "needs_you", "orch-idle": "orchestrator"})

    def test_a_held_popup_is_the_orchestrators_turn_while_the_session_shows_busy(self):
        self.orchestrate()
        self.session(status="busy", answer=True)  # as `claude agents` reports it while the hook holds the popup
        ask = held.open_ask("alpha", "question", {"questions": [{"question": "Which color?"}]})
        self.assertEqual(self.one()["group"], "orchestrator")
        # nor does a failed listing put it back among the sessions at work
        self.assertEqual(board.rows(agents=board.UNKNOWN)[0]["group"], "orchestrator")
        work.release("alpha", ask)  # no longer held: the session is at work again
        self.assertEqual(self.one()["group"], "working")

    def test_with_no_watch_running_everything_waiting_is_yours(self):
        self.orchestrate(beating=False)
        self.session("orch-idle", "idle", answer=True)
        self.assertEqual(self.one("orch-idle")["group"], "needs_you")

    def test_board_cli(self):
        self.session(entries=[assistant("m", text("Design written.\n\nShall I?"))], answer=True)
        self.assertEqual(self.cli("board", "--json"), 0)
        got = json.loads(self.out)
        self.assertEqual(got["header"]["orchestrator"], "none")
        self.assertEqual([(r["name"], r["state"]) for r in got["rows"]], [("alpha", "idle")])
        self.assertEqual(self.cli("board"), 0)
        self.assertIn("orchestrator: none (not watching)   new sessions: answer off, ship off", self.out)
        # the last message as it is, every line
        self.assertRegex(self.out, "alpha  idle  answer on  ship off  waiting \\d+[smhd]\n    Design written.\n    \n    Shall I\\?")


    def test_a_question_left_to_the_person_needs_them_until_it_says_more(self):
        said = [assistant("m1", text("Half a cent up or to even?"))]
        self.session(entries=said, answer=True)
        self.orchestrate()
        self.assertEqual(self.one()["group"], "orchestrator")
        self.assertEqual(self.cli("leave", "alpha"), 0, self.err)
        r = self.one()
        self.assertEqual((r["group"], r["orchestrator_said"]), ("needs_you", "left to you: Half a cent up or to even?"))
        self.session(entries=said + [assistant("m2", text("Done."))], answer=True)
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["alpha"]["left"] = watch.digest(u"Half a cent up or to even?")
            work.save_work(data)
        self.assertEqual(self.one()["group"], "orchestrator")
        self.session("beta", entries=[])
        self.assertEqual(self.cli("leave", "beta"), 1)

    def test_the_text_groups_sessions_as_the_pane_does(self):
        rows = [dict(self.text_row(n), group=g) for n, g in (("a", "working"), ("b", "needs_you"), ("c", "done"),
                                                              ("d", "queued"), ("e", "working"))]
        said = board.text({"header": self.text_header(), "rows": rows}).splitlines()
        self.assertEqual([l.split("  ")[0] for l in said[1:] if l],
                         ["NEEDS YOU", "b", "WORKING", "a", "e", "WAITING FOR ANOTHER", "d", "closed: c"])
        with io.open(os.path.join(os.path.dirname(board.__file__), "..", "hooks", "board.tsx"), encoding="utf-8") as f:
            pane = f.read()
        self.assertEqual(re.findall(r"\['(\w+)', '([A-Z ]+)'\]", pane)[:-1], list(board.HEADINGS))  # but for DONE

    def test_an_empty_board_says_what_to_type(self):
        said = board.text({"header": self.text_header(), "rows": []})
        self.assertIn("/oke:orchestrate", said)
        self.assertIn("/oke:adopt <name>", said)

    def text_header(self):
        return {"orchestrator": "none", "watching": False, "defaults": {"answer": False, "ship": False}}

    def text_row(self, name):
        return {"name": name, "state": "idle", "waiting_for": None, "waiting_since": None, "held": None, "answer": False,
                "ship": False, "orchestrator_said": None, "overlaps": [], "usage": None, "memo": None, "message": u""}

    def test_the_text_names_closed_sessions_in_one_line(self):
        self.session("alpha", "busy")
        self.session("beta", None)
        self.session("gamma", None)
        self.assertEqual(self.cli("board"), 0, self.err)
        self.assertIn("alpha  busy", self.out)
        self.assertNotIn("beta  stopped", self.out)
        self.assertEqual(self.out.splitlines()[-1], "closed: beta, gamma")


class TestBand(BoardBase):
    def switches(self, name, answer, ship):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name]["answer"] = answer
            data["sessions"][name]["ship"] = ship
            work.save_work(data)

    def test_band_work_states(self):
        self.session("a", answer=True, ship=False)
        self.session("b", answer=False, ship=False, adopted=True)
        self.orchestrate(beating=False)
        got = board.band("s-a")
        self.assertEqual((got["role"], got["name"], got["adopted"], got["state"], got["answer"], got["ship"]),
                         ("work", "a", False, "unwatched", True, False))
        self.assertEqual(board.band("s-b")["state"], "resting")
        self.assertTrue(board.band("s-b")["adopted"])
        watch.beat("s-o")
        self.assertEqual(board.band("s-a")["state"], "watching")
        self.assertEqual(board.band("s-b")["state"], "resting")
        self.switches("a", False, True)
        self.assertEqual(board.band("s-a")["state"], "watching")

    def test_band_orchestrator(self):
        self.session("a", answer=True, ship=False)
        self.session("b", answer=False, ship=True)
        self.session("c", answer=False, ship=False)
        self.orchestrate(beating=False)
        got = board.band("s-o")
        self.assertEqual((got["role"], got["name"], got["state"], got["watched"]), ("orchestrator", None, "unwatched", 2))
        watch.beat("s-o")
        self.assertEqual(board.band("s-o")["state"], "watching")
        self.switches("a", False, False)
        self.switches("b", False, False)
        got = board.band("s-o")
        self.assertEqual((got["state"], got["watched"]), ("resting", 0))

    def test_band_of_a_started_session_after_a_clear(self):
        # /clear gives the session a new id that no record has; OKE_WORK, from its start, stays
        self.session("a", answer=True, ship=False)
        self.orchestrate()
        os.environ["OKE_WORK"] = "a"
        got = board.band("s-after-clear")
        self.assertEqual((got["role"], got["name"], got["state"], got["answer"]), ("work", "a", "watching", True))
        os.environ["OKE_WORK"] = "gone"  # released: no record, no band
        self.assertIsNone(board.band("s-after-clear")["role"])

    def test_band_of_a_released_session_adopted_under_another_name(self):
        # it keeps OKE_WORK=a for as long as it runs; the record of its id is b's
        self.session("b", answer=False, ship=True, adopted=True)
        self.orchestrate()
        os.environ["OKE_WORK"] = "a"
        got = board.band("s-b")
        self.assertEqual((got["role"], got["name"], got["adopted"], got["answer"], got["ship"]),
                         ("work", "b", True, False, True))
        self.session("a", answer=True, ship=False)  # the old name, now another session's
        got = board.band("s-b")
        self.assertEqual((got["name"], got["adopted"], got["answer"], got["ship"]), ("b", True, False, True))

    def test_band_other_session(self):
        self.session("a")
        self.orchestrate()
        got = board.band("s-nobody")
        self.assertEqual(got, {"role": None, "name": None, "adopted": False, "state": None, "answer": False,
                               "ship": False, "watched": 0, "size": "medium", "mascot": "cat", "theme": "default"})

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
        self.assertEqual(sorted(re.findall(r"'(\w+)'", line)), sorted(config.MASCOTS))

    def test_band_lists_no_agents(self):
        self.session("a", answer=True)
        self.orchestrate()

        def boom(*args, **kwargs):
            raise AssertionError("band listed the agents")
        real, work.agent_rows = work.agent_rows, boom
        try:
            self.assertEqual(board.band("s-a")["state"], "watching")
            self.assertEqual(board.band("s-o")["role"], "orchestrator")
        finally:
            work.agent_rows = real

    def test_band_cli(self):
        self.session("a")
        self.orchestrate()
        self.assertEqual(self.cli("band", "--session", "s-a", "--json"), 0)
        self.assertEqual(json.loads(self.out)["name"], "a")

    def test_band_says_when_the_record_was_made(self):
        self.session("a", adopted=True, started="2026-12-23T10:00:00")
        self.assertEqual(board.band("s-a")["started"], "2026-12-23T10:00:00")  # anew at each adoption

    def test_row_adopted(self):
        self.session("a")
        self.session("b", adopted=True)
        self.assertFalse(self.one("a")["adopted"])
        self.assertTrue(self.one("b")["adopted"])


class TestOneRead(BoardBase):
    def test_the_last_answer_says_what_it_was_about(self):
        self.session(entries=[])
        bash = {"kind": "permission", "about": "Bash: npm i x", "release": False}
        for entry, line in (
                (dict(bash, text="allow"), "allowed Bash: npm i x"),
                (dict(bash, text=" Allow "), "allowed Bash: npm i x"),
                (dict(bash, text="deny: no"), "denied Bash: npm i x"),
                ({"kind": "question", "about": "Color?", "text": "Blue", "release": False}, "answered Color?: Blue"),
                ({"kind": "question", "about": "A? / B?", "text": '{"A?": "x", "B?": ["y", "z"]}', "release": False},
                 "answered A? / B?: x, y, z"),
                ({"kind": "permission", "about": "Bash: rm y", "text": "", "release": True},
                 "left to you: Bash: rm y"),
                ({"text": "allow", "release": False}, "answered a held popup: allow"),
                ({"text": "", "release": True}, "released a held popup to you")):
            work.log_event("alpha", dict(entry, at=1797386700.5, ask="q"))
            self.assertEqual(board.rows()[0]["orchestrator_said"], line)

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


class TestNameUsedAgain(BoardBase):
    """A name's folder and its log outlive the session: the board shows only what this session was answered."""

    def take(self, sid):
        """Session `sid` adopts the name alpha (no session by that name runs)."""
        self.fake_agents([])
        adopt.adopt("alpha", None, {"CLAUDE_CODE_SESSION_ID": sid}, self.tmp)

    def said(self):
        return self.one()["orchestrator_said"]

    def answered(self, about, **more):
        work.log_event("alpha", dict({"at": time.time(), "kind": "permission", "about": about, "text": "allow",
                                      "release": False}, **more))

    def test_after_a_release(self):
        self.take("s-old")
        self.answered("Bash: old")
        held.open_ask("alpha", "question", {"questions": []})
        adopt.release_session("alpha")  # the held popup is left to the person, and logged as the name is let go
        self.take("s-new")
        self.assertIsNone(self.said())
        self.answered("Bash: new")
        self.assertEqual(self.said(), "allowed Bash: new")

    def test_after_a_stopped_adopted_record_is_replaced(self):
        self.take("s-old")
        self.answered("Bash: old")
        work.log_event("alpha", {"at": time.time(), "kind": "message", "about": "Merge?", "text": "",
                                 "release": True})  # `oke leave`
        self.take("s-new")
        self.assertIsNone(self.said())

    def test_the_same_session_adopted_again_keeps_its_answer(self):
        self.take("s-a")
        self.answered("Bash: mine")
        self.take("s-a")
        self.assertEqual(self.said(), "allowed Bash: mine")

    def test_an_entry_that_names_no_session_is_of_the_one_running_when_it_was_written(self):
        work.log_event("alpha", {"at": 1.0, "text": "allow", "release": False})  # from before entries named one
        self.take("s-new")
        self.assertIsNone(self.said())
        work.log_event("alpha", {"at": time.time() + 1, "text": "deny", "release": False, "session": None})
        self.assertEqual(self.said(), "answered a held popup: deny")


class TestLogUnreadableWork(BoardBase):
    def test_an_entry_is_logged_though_work_json_cannot_be_read(self):
        # the popup is answered before it is logged: logging must not fail an answer that was delivered
        with io.open(work.work_path(), "w", encoding="utf-8") as f:
            f.write(u"{")
        work.log_event("alpha", {"at": 1.0, "text": "allow"})
        self.assertEqual(work.log_entries("alpha"), [{"at": 1.0, "text": "allow", "session": None}])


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


class TestAsksAndCutOff(BoardBase):
    PUSH = call("t1", command="git push --force")

    def test_a_dialog_left_to_the_person_is_named(self):
        self.session(status="waiting", waiting="permission prompt", entries=[assistant("m", text("Earlier.")), self.PUSH])
        r = self.one()
        self.assertEqual((r["group"], r["waiting_for"], r["line"]),
                         ("needs_you", "permission prompt", "? Bash: git push --force"))
        self.assertEqual(r["asks"], ["Bash: git push --force"])
        self.assertIn("    asks you: Bash: git push --force", board.text(board.board()))

    def test_a_busy_sessions_running_command_is_no_question(self):
        self.session(status="busy", entries=[self.PUSH])
        self.assertEqual(self.one()["asks"], [])

    def test_a_session_that_ended_in_the_middle_needs_you(self):
        self.session("cut", None, entries=[self.PUSH])
        self.session("done", None, entries=[assistant("m", text("Done."))])
        self.assertEqual((self.one("cut")["group"], self.one("done")["group"]), ("needs_you", "done"))
        self.assertTrue(self.one("cut")["cut_off"])
        said = board.text(board.board())
        self.assertIn("ended in the middle of its work: oke resume cut", said)
        self.assertIn("    was at: Bash: git push --force", said)
        self.assertEqual(board._line(False, False, [{"kind": "permission", "payload": {
            "tool_name": "Bash", "tool_input": {"command": c}}} for c in ("sleep 9", "rm x")], ""),
            "? one of Bash: sleep 9 / Bash: rm x")
        self.assertNotIn("asks you", said)
        self.assertIn("closed: done", said)

    def test_not_one_that_was_closed(self):
        self.session("cut", None, entries=[self.PUSH], closed=True)
        self.assertEqual(self.one("cut")["group"], "done")


if __name__ == "__main__":
    unittest.main()
