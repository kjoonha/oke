import io
import json
import os
import sys
import time

import hooks
import inbox
import work
from test_hooks import HookBase, QUESTIONS


def log_lines(name):
    with io.open(os.path.join(work.session_dir(name), "log.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


class TestOrchestrate(HookBase):
    def test_orchestrate_replaces_previous(self):
        self.session()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-new"
        os.environ["HERDR_PANE_ID"] = "p-7"
        self.assertEqual(self.cli("orchestrate"), 0)
        got = json.loads(self.out)
        self.assertEqual(got["orchestrator"]["session"], "s-new")
        self.assertEqual(got["orchestrator"]["pane"], "p-7")
        self.assertEqual([s["name"] for s in got["sessions"]], ["alpha"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-newer"
        os.environ.pop("HERDR_PANE_ID")
        self.cli("orchestrate")
        orch = work.load_work()["orchestrator"]
        self.assertEqual(orch["session"], "s-newer")
        self.assertIsNone(orch.get("pane"))

    def test_orchestrate_needs_a_session(self):
        self.assertEqual(self.cli("orchestrate"), 1)
        self.assertIn("inside a Claude Code session", self.err)


class TestAnswer(HookBase):
    def open_ask(self, kind="question"):
        return inbox.open_ask("alpha", kind, {})

    def test_answer_open_ask_writes_answer_file(self):
        self.session()
        a = inbox.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--basis", "b", "--", "Blue"), 0)
        self.assertEqual(inbox.wait_answer("alpha", a, 1), {"answers": {u"어떤 색?": "Blue"}})
        # several questions need --json
        b = inbox.open_ask("alpha", "question", {"questions": QUESTIONS})
        self.assertEqual(self.cli("answer", "alpha", "--ask", b, "--basis", "b", "--", "Blue"), 1)
        self.assertIn("--json", self.err)
        self.assertIsNone(inbox.wait_answer("alpha", b, 0))
        self.cli("answer", "alpha", "--ask", b, "--json", "--basis", "b", "--",
                 json.dumps({u"어떤 색?": "Red", "Which toppings?": "Ham"}, ensure_ascii=False))
        self.assertEqual(inbox.wait_answer("alpha", b, 1)["answers"]["Which toppings?"], "Ham")
        # permission
        p = inbox.open_ask("alpha", "permission", {})
        self.cli("answer", "alpha", "--ask", p, "--basis", "b", "--", "deny: no way")
        self.assertEqual(inbox.wait_answer("alpha", p, 1), {"behavior": "deny", "message": "no way"})
        q = inbox.open_ask("alpha", "permission", {})
        self.cli("answer", "alpha", "--ask", q, "--basis", "b", "--", "allow")
        self.assertEqual(inbox.wait_answer("alpha", q, 1), {"behavior": "allow"})
        r = inbox.open_ask("alpha", "permission", {})
        self.assertEqual(self.cli("answer", "alpha", "--ask", r, "--basis", "b", "--", "maybe"), 1)

    def test_answer_without_ask_posts_note(self):
        self.session()
        self.cli("answer", "alpha", "--basis", "b", "--", u"네, 진행해")
        notes = inbox.take("alpha")
        self.assertEqual([(n["kind"], n["sender"], n["text"]) for n in notes],
                         [("answer", "orchestrator", u"네, 진행해")])
        # an answer to an ask that is closed reaches no one: it fails, and no note goes either
        self.assertEqual(self.cli("answer", "alpha", "--ask", "gone", "--basis", "b", "--", "ok"), 1)
        self.assertIn("ask gone of alpha is no longer open", self.err)
        self.assertEqual(inbox.take("alpha"), [])
        self.assertEqual(len(log_lines("alpha")), 1)  # only the note above was logged

    def test_answer_logs_basis_and_guess(self):
        self.session()
        a = self.open_ask("permission")
        self.cli("answer", "alpha", "--ask", a, "--basis", u"스펙 3장", "--guess", "--", "allow")
        (line,) = log_lines("alpha")
        self.assertEqual((line["by"], line["ask"], line["text"], line["basis"], line["guess"]),
                         ("orchestrator", a, "allow", u"스펙 3장", True))
        self.assertIsInstance(line["at"], float)

    def test_answer_unknown_session_fails(self):
        self.assertEqual(self.cli("answer", "nobody", "--basis", "b", "--", "x"), 1)
        self.assertIn("unknown session", self.err)
        self.assertEqual(self.cli("send", "nobody", "--", "x"), 1)

    def test_hook_takes_the_answer_as_written(self):
        env = self.session()
        self.config(ask_wait_seconds=5)
        import threading

        def run():
            end = time.time() + 5
            while time.time() < end:
                asks = inbox.pending_asks("alpha")
                if asks:
                    self.cli("answer", "alpha", "--ask", asks[0]["id"], "--json", "--basis", "b", "--",
                             json.dumps({u"어떤 색?": "Blue", "Which toppings?": "Cheese, Ham"}, ensure_ascii=False))
                    return
                time.sleep(0.05)
        t = threading.Thread(target=run)
        t.start()
        out = hooks.pre_tool_use(self.ask_input(), env)
        t.join()
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["answers"]["Which toppings?"], "Cheese, Ham")


class TestSend(HookBase):
    def test_send_posts_say(self):
        self.session()
        self.cli("send", "alpha", "--", u"커밋해")
        notes = inbox.take("alpha")
        self.assertEqual([(n["kind"], n["sender"], n["text"], n.get("macro")) for n in notes],
                         [("say", "user", u"커밋해", None)])
        self.cli("send", "alpha", "--from", "orchestrator", "--", "x")
        self.assertEqual(inbox.take("alpha")[0]["sender"], "orchestrator")
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("macro_at"))

    def test_send_macro_sets_macro_at(self):
        self.session()
        self.cli("send", "alpha", "--macro", "--", "/commit")
        self.assertIsInstance(work.get_session(work.load_work(), "alpha")["macro_at"], float)
        self.assertTrue(inbox.take("alpha")[0]["macro"])
        self.assertEqual(log_lines("alpha")[0]["text"], "/commit")


class TestTypedWords(HookBase):
    """The user's own words reach a herdr session as typed input: hook text reads as an automated event."""

    def setUp(self):
        super(TestTypedWords, self).setUp()
        import runtime_herdr
        self._pause = runtime_herdr.TYPE_PAUSE
        runtime_herdr.TYPE_PAUSE = 0
        self.addCleanup(setattr, runtime_herdr, "TYPE_PAUSE", self._pause)

    def herdr_session(self, agents=None, **more):
        self.session(runtime="herdr", agent="alpha")
        if agents is None:
            agents = [{"name": "alpha", "pane_id": "w1:p2", "agent_status": "working"}]
        scenario = {"agent list": [{"stdout": json.dumps({"result": {"agents": agents}})}],
                    "pane send-text": [{"stdout": ""}], "pane send-keys": [{"stdout": ""}]}
        scenario.update(more)
        self.fake_herdr(scenario)

    def calls(self):
        path = os.path.join(self.herdr_dir, "calls.log")
        if not os.path.exists(path):
            return []
        with io.open(path, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def test_board_macro_is_typed_into_the_pane(self):
        self.herdr_session()
        self.assertEqual(self.cli("send", "alpha", "--macro", "--from", "user", "--", "Commit this."), 0)
        typed = [c for c in self.calls() if c[:2] in (["pane", "send-text"], ["pane", "send-keys"])]
        self.assertEqual(typed, [["pane", "send-text", "w1:p2", "Commit this."],
                                 ["pane", "send-keys", "w1:p2", "enter"]])
        self.assertEqual(inbox.take("alpha"), [])  # no hook note as well
        record = work.get_session(work.load_work(), "alpha")
        self.assertIsInstance(record["macro_at"], float)
        self.assertIsInstance(record["macro_delivered_at"], float)  # stamped at typing: the next Stop checks
        self.assertEqual(log_lines("alpha")[0]["text"], "Commit this.")
        self.assertIn("typed", self.out)

    def test_orchestrator_words_stay_notes(self):
        self.herdr_session()
        self.cli("send", "alpha", "--from", "orchestrator", "--", "The premise changed: x")
        self.assertFalse([c for c in self.calls() if c[:1] == ["pane"]])
        self.assertEqual([n["sender"] for n in inbox.take("alpha")], ["orchestrator"])

    def test_no_live_pane_falls_back_to_a_note(self):
        self.herdr_session(agents=[])
        self.cli("send", "alpha", "--macro", "--from", "user", "--", "Commit this.")
        self.assertFalse([c for c in self.calls() if c[:1] == ["pane"]])
        self.assertEqual([n["text"] for n in inbox.take("alpha")], ["Commit this."])
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("macro_delivered_at"))

    def test_failed_typing_falls_back_to_a_note(self):
        self.herdr_session(**{"pane send-text": [{"stderr": json.dumps({"error": {"code": "pane_not_found",
                                                                                   "message": "gone"}}),
                                                  "exit": 1}]})
        self.cli("send", "alpha", "--from", "user", "--", "hi")
        self.assertEqual([n["text"] for n in inbox.take("alpha")], ["hi"])

    def test_macro_refused_at_a_dialog(self):
        self.herdr_session(agents=[{"name": "alpha", "pane_id": "w1:p2", "agent_status": "blocked"}])
        self.assertEqual(self.cli("send", "alpha", "--macro", "--from", "user", "--", "Commit this."), 1)
        self.assertFalse([c for c in self.calls() if c[:1] == ["pane"]])
        self.assertEqual(inbox.take("alpha"), [])
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("macro_at"))

    def test_failed_enter_sends_no_second_copy(self):
        self.herdr_session(**{"pane send-keys": [{"stderr": json.dumps({"error": {"code": "x", "message": "x"}}),
                                                  "exit": 1}]})
        self.cli("send", "alpha", "--from", "user", "--", "hi")
        self.assertEqual(inbox.take("alpha"), [])

    def test_bg_session_gets_a_note(self):
        self.session(runtime="bg")
        self.cli("send", "alpha", "--from", "user", "--", "hi")
        self.assertEqual([n["sender"] for n in inbox.take("alpha")], ["user"])

    def test_several_lines_go_as_a_note(self):
        self.herdr_session()
        self.cli("send", "alpha", "--from", "user", "--", "one\ntwo")
        self.assertFalse([c for c in self.calls() if c[:1] == ["pane"]])
        self.assertEqual(len(inbox.take("alpha")), 1)

    def test_sender_defaults_to_orchestrator_in_the_orchestrator(self):
        self.herdr_session()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-o"
        self.cli("send", "alpha", "--", "hi")
        self.assertFalse([c for c in self.calls() if c[:1] == ["pane"]])
        self.assertEqual([n["sender"] for n in inbox.take("alpha")], ["orchestrator"])

    def test_unknown_sender_refused(self):
        self.session()
        self.assertEqual(self.cli("send", "alpha", "--from", "bob", "--", "hi"), 1)


class TestMacroTiming(HookBase):
    def stop_input(self):
        return {"hook_event_name": "Stop", "session_id": "s-alpha", "last_assistant_message": "m"}

    def dirty(self):
        repo = self.git_repo("repo")
        with io.open(os.path.join(repo, "n.txt"), "w") as f:
            f.write("x")
        return repo

    def test_stop_before_delivery_does_not_check(self):
        repo = self.dirty()
        env = self.session(level=1, worktree={"path": repo}, cwd=repo)
        self.cli("send", "alpha", "--macro", "--", "/commit")
        hooks.stop(self.stop_input(), env)
        record = work.get_session(work.load_work(), "alpha")
        self.assertIsNone(record.get("warning"))
        self.assertIsNotNone(record.get("macro_at"))

    def test_stop_after_delivery_checks_and_clears(self):
        repo = self.dirty()
        env = self.session(level=1, worktree={"path": repo}, cwd=repo)
        self.cli("send", "alpha", "--macro", "--", "/commit")
        self.config(inbox_wait_seconds=2)
        os.environ["OKE_WORK"] = "alpha"
        stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": "s-alpha"}))
        try:
            self.cli("hook", "wait-inbox")
        finally:
            sys.stdin = stdin
        self.assertEqual(self.code, 2)
        self.assertIsNotNone(work.get_session(work.load_work(), "alpha").get("macro_delivered_at"))
        hooks.stop(self.stop_input(), env)
        record = work.get_session(work.load_work(), "alpha")
        self.assertIn("n.txt", record["warning"])
        self.assertIsNone(record.get("macro_at"))
        self.assertIsNone(record.get("macro_delivered_at"))

    def test_plain_note_does_not_stamp(self):
        self.session()
        self.cli("send", "alpha", "--", "hi")
        self.config(inbox_wait_seconds=2)
        os.environ["OKE_WORK"] = "alpha"
        stdin = sys.stdin
        sys.stdin = io.StringIO("{}")
        try:
            self.cli("hook", "wait-inbox")
        finally:
            sys.stdin = stdin
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("macro_delivered_at"))


class TestHookCaps(HookBase):
    def test_ask_wait_capped_at_300(self):
        env = self.session()
        self.config(ask_wait_seconds=1000)
        seen = []
        orig = inbox.wait_answer
        inbox.wait_answer = lambda name, ask_id, timeout, poll=0.5: seen.append(timeout)
        try:
            self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        finally:
            inbox.wait_answer = orig
        self.assertEqual(len(seen), 1)
        self.assertTrue(299 < seen[0] <= 300)

    def test_wait_inbox_failure_exits_zero(self):
        self.session()
        os.environ["OKE_WORK"] = "alpha"
        import cli
        orig = cli.inbox_wait

        def boom(owner):
            raise RuntimeError("boom")
        cli.inbox_wait = boom
        stdin = sys.stdin
        sys.stdin = io.StringIO("{}")
        try:
            self.cli("hook", "wait-inbox")
        finally:
            cli.inbox_wait = orig
            sys.stdin = stdin
        self.assertEqual(self.code, 0)
        self.assertEqual(len(self.err.strip().splitlines()), 1)
        self.assertNotIn("Traceback", self.err)


class TestFixRound(HookBase):
    def test_interactive_row_counts_as_alive(self):
        self.session(live=False)
        data = work.load_work()
        self.fake_agents([{"kind": "interactive", "id": None, "name": "x", "sessionId": "s-o",
                           "state": None, "status": "busy"}])
        self.assertTrue(work.orchestrator_alive(data))
        self.fake_agents([{"kind": "interactive", "id": None, "name": "x", "sessionId": "s-o",
                           "state": None, "status": None}])
        self.assertFalse(work.orchestrator_alive(data))

    def test_answer_ask_refuses_a_closed_ask(self):
        self.session()
        a = inbox.open_ask("alpha", "permission", {})
        inbox.close_ask("alpha", a)
        self.assertFalse(inbox.answer_ask("alpha", a, {"behavior": "allow"}))
        self.assertEqual(os.listdir(inbox.asks_dir("alpha")) if os.path.isdir(inbox.asks_dir("alpha")) else [], [])
        b = inbox.open_ask("alpha", "permission", {})
        self.assertTrue(inbox.answer_ask("alpha", b, {"behavior": "allow"}))

    def test_answer_fails_when_ask_closed_midway(self):
        self.session()
        a = inbox.open_ask("alpha", "permission", {})
        orig = inbox.pending_asks
        inbox.pending_asks = lambda name: [{"id": a, "kind": "permission", "payload": {}}]
        inbox.close_ask("alpha", a)
        try:
            self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--basis", "b", "--", "allow"), 1)
        finally:
            inbox.pending_asks = orig
        self.assertIn("no longer open", self.err)
        self.assertEqual(inbox.take("alpha"), [])
        self.assertEqual(os.listdir(inbox.asks_dir("alpha")), [])

    def test_an_answer_written_as_the_wait_runs_out_is_used(self):
        # the answer lands after the hook's last look but before it closes the ask: answer_ask said it went
        # through, so the hook must take it, not delete it unread
        env = self.session()
        orig = inbox.wait_answer

        def late(name, ask_id, timeout, poll=0.5):
            self.assertTrue(inbox.answer_ask(name, ask_id, {"behavior": "deny", "message": "late"}))
            return None  # the wait ran out first
        inbox.wait_answer = late
        try:
            out = hooks.permission_request({"hook_event_name": "PermissionRequest", "session_id": "s-alpha",
                                            "tool_name": "Bash", "tool_input": {"command": "x"}}, env)
        finally:
            inbox.wait_answer = orig
        self.assertEqual(out["hookSpecificOutput"]["decision"], {"behavior": "deny", "message": "late"})
        self.assertEqual(os.listdir(inbox.asks_dir("alpha")), [])

    def test_close_ask_returns_the_answer_and_shuts_out_later_ones(self):
        self.session()
        a = inbox.open_ask("alpha", "permission", {})
        self.assertIsNone(inbox.close_ask("alpha", a))
        self.assertFalse(inbox.answer_ask("alpha", a, {"behavior": "allow"}))
        b = inbox.open_ask("alpha", "permission", {})
        self.assertTrue(inbox.answer_ask("alpha", b, {"behavior": "allow"}))
        self.assertEqual(inbox.close_ask("alpha", b), {"behavior": "allow"})

    def test_stamp_failure_still_delivers_notes(self):
        self.session()
        self.cli("send", "alpha", "--macro", "--", "/commit")
        self.config(inbox_wait_seconds=2)
        orig = work.mark_macro_delivered

        def boom(*a):
            raise RuntimeError("boom")
        work.mark_macro_delivered = boom
        err = io.StringIO()
        stderr = sys.stderr
        sys.stderr = err
        try:
            import cli
            code = cli.inbox_wait("alpha")
        finally:
            work.mark_macro_delivered = orig
            sys.stderr = stderr
        self.assertEqual(code, 2)
        self.assertIn("/commit", err.getvalue())

    def test_json_rejects_a_partial_answer(self):
        # the hooks reference maps "each question's text" to its answer; a partial map was never shown to work
        self.session()
        a = inbox.open_ask("alpha", "question", {"questions": QUESTIONS})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--json", "--basis", "b", "--",
                                  json.dumps({u"어떤 색?": "Blue"}, ensure_ascii=False)), 1)
        self.assertIn("Which toppings?", self.err)
        self.assertIn("every question", self.err)
        self.assertIsNone(inbox.wait_answer("alpha", a, 0))

    def test_json_rejects_unknown_questions(self):
        self.session()
        a = inbox.open_ask("alpha", "question", {"questions": QUESTIONS})
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--json", "--basis", "b", "--",
                                  json.dumps({"Nope": "x"})), 1)
        self.assertIn("Which toppings?", self.err)
        self.assertIsNone(inbox.wait_answer("alpha", a, 0))
