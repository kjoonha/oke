import io
import json
import os

import board
import core
import inbox
import work
from worktestutil import WorkBase, row


class BoardBase(WorkBase):
    def session(self, name="alpha", state="done", last=None, **fields):
        """A work session; `state` is its live row's (None: not alive); `last` = (kind, message)."""
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, session="s-" + name, runtime="bg", **fields)
            work.save_work(data)
        self.agents = getattr(self, "agents", [])
        if state is not None:
            self.agents.append(row(name, "s-" + name, state=state))
        self.fake_agents(self.agents)
        if last is not None:
            core.write_json_atomic(os.path.join(work.session_dir(name), "last.json"),
                                   {"at": 1, "kind": last[0], "message": last[1]})

    def one(self, name="alpha"):
        return next(r for r in board.rows() if r["name"] == name)


class TestRows(BoardBase):
    def test_state_waiting_on_open_ask(self):
        self.session(state="working", level=2, handoff=True)
        inbox.open_ask("alpha", "question", {"questions": [{"question": u"어떤 색?\nmore", "options": []}]})
        r = self.one()
        self.assertEqual(r["state"], "waiting")
        self.assertEqual(r["line"], u"어떤 색?")
        self.assertEqual((r["level"], r["handoff"], r["runtime"]), (2, True, "bg"))
        self.assertEqual(sorted(r), sorted(["name", "state", "line", "level", "handoff", "warning", "runtime",
                                            "guesses", "last_answer"]))
        # a permission ask waits too
        self.session("beta", state="working")
        inbox.open_ask("beta", "permission", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual(self.one("beta")["state"], "waiting")
        self.assertIn("Bash", self.one("beta")["line"])

    def test_a_question_mark_is_no_state(self):
        # the board shows what the runtime says; the last message's last line is text, not a judgment
        self.session(last=("turn-end", u"I wrote the design.\n\nShall I go on with the plan?\n\n"))
        self.assertEqual((self.one()["state"], self.one()["line"]), ("idle", "Shall I go on with the plan?"))
        self.session("beta", last=("turn-end", u"설계를 썼습니다.\n진행할까요？"))
        self.assertEqual(self.one("beta")["state"], "idle")
        self.session("gamma", state="working", last=("turn-end", "Done?"))
        self.assertEqual((self.one("gamma")["state"], self.one("gamma")["line"]), ("working", ""))

    def test_state_idle_shows_the_last_line(self):
        long = "x" * 100
        self.session(last=("turn-end", "Summary.\nAll tests pass."), warning="uncommitted changes after the macro:\n M a")
        r = self.one()
        self.assertEqual((r["state"], r["line"]), ("idle", "All tests pass."))
        self.assertIn("uncommitted", r["warning"])
        self.session("beta", last=("turn-end", long))
        self.assertEqual(self.one("beta")["line"], "x" * 80)
        self.session("gamma")  # no last message at all
        self.assertEqual((self.one("gamma")["state"], self.one("gamma")["line"]), ("idle", ""))

    def test_herdr_done_is_done(self):
        self.session(state=None, agent="alpha", last=("turn-end", "Finished."))
        self.herdr_agents([{"name": "alpha", "pane_id": "w1:p1", "agent_status": "done"}])
        self.assertEqual((self.one()["state"], self.one()["line"]), ("done", "Finished."))

    def test_not_running_is_stopped(self):
        self.session(state=None, last=("turn-end", "Go on?"))
        inbox.open_ask("alpha", "question", {"questions": [{"question": "Which?"}]})
        self.assertEqual(self.one()["state"], "stopped")

    def test_state_blocked_at_a_dialog(self):
        # a permission dialog the orchestrator did not answer: claude agents says blocked
        self.session(state="blocked", last=("turn-end", "Earlier report."))
        self.assertEqual((self.one()["state"], self.one()["line"]), ("blocked", ""))

    def test_an_error_turn_is_shown_not_judged(self):
        self.session(state="done", last=("error", "rate limited"))
        self.assertEqual((self.one()["state"], self.one()["line"]), ("idle", "error: rate limited"))
        self.session("beta", state="working", last=("error", "rate limited"))
        self.assertEqual(self.one("beta")["state"], "working")
        self.session("gamma", state="blocked", last=("error", "rate limited"))
        self.assertEqual(self.one("gamma")["state"], "blocked")

    def test_guesses_counted(self):
        self.session()
        work.log_event("alpha", {"by": "orchestrator", "text": "a", "guess": True})
        work.log_event("alpha", {"by": "orchestrator", "text": "b", "guess": False})
        work.log_event("alpha", {"by": "user", "macro": True, "text": "Commit this."})
        work.log_event("alpha", {"by": "orchestrator", "text": "c", "guess": True})
        with io.open(os.path.join(work.session_dir("alpha"), "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(u"not json\n")
        self.assertEqual(self.one()["guesses"], 2)
        self.session("beta")
        self.assertEqual(self.one("beta")["guesses"], 0)

    def test_last_answer(self):
        self.session()
        self.assertIsNone(self.one()["last_answer"])
        work.log_event("alpha", {"by": "orchestrator", "text": u"Blue\nmore", "guess": False})
        self.assertEqual(self.one()["last_answer"], "Blue")
        work.log_event("alpha", {"by": "orchestrator", "text": "x" * 200, "guess": True})
        work.log_event("alpha", {"by": "user", "macro": True, "text": "Commit this."})
        last = self.one()["last_answer"]
        self.assertTrue(last.startswith("guess: x"))
        self.assertEqual(len(last), board.LINE_MAX)
        work.log_event("alpha", {"by": "orchestrator", "ask": "a1", "pass": True, "text": "", "guess": False})
        self.assertEqual(self.one()["last_answer"], "passed a question to you")
        self.assertIn("answered: passed a question to you", board.text(board.board()))


class TestHeader(BoardBase):
    def test_header_without_orchestrator(self):
        self.session()
        h = board.header()
        self.assertEqual(h, {"orchestrator": "none", "defaults": {"level": 1, "handoff": False}})
        # registered but not alive is none too
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            data["defaults"] = {"level": 3, "handoff": True}
            work.save_work(data)
        self.assertEqual(board.header()["orchestrator"], "none")
        self.agents.append(row("orch", "s-o"))
        self.fake_agents(self.agents)
        self.assertEqual(board.header(), {"orchestrator": "alive", "defaults": {"level": 3, "handoff": True}})

    def test_board_cli(self):
        self.session(last=("turn-end", "Shall I?"), level=2)
        self.assertEqual(self.cli("board", "--json"), 0)
        got = json.loads(self.out)
        self.assertEqual(got["header"]["orchestrator"], "none")
        self.assertEqual([(r["name"], r["state"]) for r in got["rows"]], [("alpha", "idle")])
        self.assertEqual(self.cli("board"), 0)
        self.assertIn("orchestrator: none", self.out)
        self.assertIn("alpha  idle", self.out)
        self.assertIn("Shall I?", self.out)



class TestUnknown(BoardBase):
    """`claude agents` or herdr failed: the board still shows levels, warnings, guesses and asks."""

    def test_rows_and_header_say_unknown(self):
        self.session(state="working", warning="uncommitted changes after the macro:\n M a")
        self.session("beta", state="working", level=2)
        inbox.open_ask("beta", "question", {"questions": [{"question": "Which?", "options": []}]})
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        b = board.board()
        self.assertEqual(b["header"]["orchestrator"], "unknown")
        rows = dict((r["name"], r) for r in b["rows"])
        self.assertEqual(rows["alpha"]["state"], "unknown")
        self.assertIn("uncommitted", rows["alpha"]["warning"])
        self.assertEqual((rows["beta"]["state"], rows["beta"]["line"], rows["beta"]["level"]), ("waiting", "Which?", 2))
        self.assertEqual(self.cli("board", "--json"), 0, self.err)
        self.assertEqual(json.loads(self.out)["header"]["orchestrator"], "unknown")
        self.assertEqual(self.cli("board"), 0, self.err)
        self.assertIn("orchestrator: unknown", self.out)
        self.assertIn("alpha  unknown", self.out)


if __name__ == "__main__":
    import unittest
    unittest.main()
