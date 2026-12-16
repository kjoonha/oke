"""The final review's fixes: stale asks, the pass-through answer, long permission notes, null answers, the macro
warning, `~` paths, watchers whose owner is gone, notes put back, the orchestrator inbox handed over."""
import io
import json
import os
import sys
import time

import core
import hooks
import inbox
import work
from test_hooks import HookBase, QUESTIONS


def log_lines(name):
    with io.open(os.path.join(work.session_dir(name), "log.jsonl"), encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def age_ask(name, ask_id, seconds):
    path = os.path.join(inbox.asks_dir(name), ask_id + ".json")
    with io.open(path, encoding="utf-8") as f:
        ask = json.load(f)
    ask["at"] = time.time() - seconds
    core.write_json_atomic(path, ask)


class TestStaleAsks(HookBase):
    def test_an_ask_past_the_cap_is_closed(self):
        self.session()
        old = inbox.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
        new = inbox.open_ask("alpha", "question", {"questions": QUESTIONS[:1]})
        age_ask("alpha", old, inbox.ASK_WAIT_MAX + 61)
        self.assertEqual([a["id"] for a in inbox.pending_asks("alpha")], [new])
        self.assertFalse(os.path.exists(os.path.join(inbox.asks_dir("alpha"), old + ".json")))

    def test_answer_to_a_stale_ask_fails(self):
        self.session()
        a = inbox.open_ask("alpha", "permission", {})
        age_ask("alpha", a, inbox.ASK_WAIT_MAX + 61)
        self.assertFalse(inbox.answer_ask("alpha", a, {"behavior": "allow"}))
        self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--basis", "b", "--", "allow"), 1)
        self.assertIn("no longer open", self.err)
        self.assertEqual(inbox.take("alpha"), [])

    def test_the_gate_time_counts_against_the_wait(self):
        env = self.session()
        self.config(ask_wait_seconds=1000)
        seen = []
        orig_wait, orig_gate = inbox.wait_answer, hooks._gate

        def slow_gate(hook_input, env):
            time.sleep(0.5)
            return orig_gate(hook_input, env)
        inbox.wait_answer = lambda name, ask_id, timeout, poll=0.5: seen.append(timeout)
        hooks._gate = slow_gate
        try:
            hooks.pre_tool_use(self.ask_input(), env)
        finally:
            inbox.wait_answer, hooks._gate = orig_wait, orig_gate
        self.assertLessEqual(seen[0], hooks.ASK_WAIT_MAX - 0.5)


class TestPass(HookBase):
    def test_pass_hands_the_question_to_the_user_at_once(self):
        env = self.session()
        self.config(ask_wait_seconds=20)

        import threading

        def run():
            end = time.time() + 5
            while time.time() < end:
                asks = inbox.pending_asks("alpha")
                if asks:
                    self.cli("answer", "alpha", "--ask", asks[0]["id"], "--pass", "--basis", "intent: the user's")
                    return
                time.sleep(0.05)
        t = threading.Thread(target=run)
        t.start()
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        t.join()
        self.assertLess(time.time() - start, 5)
        (line,) = log_lines("alpha")
        self.assertTrue(line["pass"])
        self.assertEqual(inbox.take("alpha"), [])  # no note to the session

    def test_pass_on_a_permission(self):
        env = self.session()
        self.config(ask_wait_seconds=20)
        self.answer_later("alpha", {})
        start = time.time()
        self.assertIsNone(hooks.permission_request({"session_id": "s-alpha", "tool_name": "Bash",
                                                    "tool_input": {"command": "curl x"}}, env))
        self.assertLess(time.time() - start, 5)

    def test_pass_needs_an_open_ask(self):
        self.session()
        self.assertEqual(self.cli("answer", "alpha", "--pass", "--basis", "b"), 1)
        self.assertEqual(self.cli("answer", "alpha", "--ask", "gone", "--pass", "--basis", "b"), 1)
        self.assertIn("no longer open", self.err)
        self.assertEqual(inbox.take("alpha"), [])


class TestPermissionNote(HookBase):
    def test_long_fields_are_cut_with_the_ask_file_named(self):
        env = self.session()
        self.config(ask_wait_seconds=0.2)
        hooks.permission_request({"session_id": "s-alpha", "tool_name": "Write",
                                  "tool_input": {"file_path": os.path.join(self.root, "a.txt"),
                                                 "content": "a" * 5000}}, env)
        (note,) = inbox.take("orchestrator")
        self.assertIn("a" * hooks.FIELD_MAX, note["text"])
        self.assertNotIn("a" * (hooks.FIELD_MAX + 1), note["text"])
        self.assertIn(os.path.join(inbox.asks_dir("alpha"), note["ask"] + ".json"), note["text"])

    def test_short_input_is_whole(self):
        env = self.session()
        self.config(ask_wait_seconds=0.2)
        hooks.permission_request({"session_id": "s-alpha", "tool_name": "Bash",
                                  "tool_input": {"command": "git tag x"}}, env)
        (note,) = inbox.take("orchestrator")
        self.assertNotIn("asks", note["text"])


class TestNullAnswer(HookBase):
    def test_null_values_are_refused(self):
        self.session()
        a = inbox.open_ask("alpha", "question", {"questions": QUESTIONS})
        for bad in ({u"어떤 색?": None}, {"Which toppings?": ["Ham", None]}):
            self.assertEqual(self.cli("answer", "alpha", "--ask", a, "--json", "--basis", "b", "--",
                                      json.dumps(bad, ensure_ascii=False)), 1)
            self.assertIn("null", self.err)
        self.assertIsNone(inbox.wait_answer("alpha", a, 0))


class TestTildeOutside(HookBase):
    def test_a_home_path_is_outside(self):
        self.assertTrue(hooks.outside_worktree("Edit", {"file_path": "~/.bashrc"}, "/home/me/wt", windows=False))
        self.assertTrue(hooks.outside_worktree("Write", {"file_path": "~\\x"}, "C:\\wt", windows=True))
        self.assertFalse(hooks.outside_worktree("Edit", {"file_path": "a~b"}, "/home/me/wt", windows=False))


class TestMacroWarning(HookBase):
    def stop_input(self):
        return {"hook_event_name": "Stop", "session_id": "s-alpha", "last_assistant_message": "m"}

    def test_a_clean_stop_clears_the_warning(self):
        repo = self.git_repo("repo")
        env = self.session(level=1, worktree={"path": repo}, cwd=repo, warning="uncommitted changes after the macro:\n?? x")
        hooks.stop(self.stop_input(), env)
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("warning"))

    def test_a_dirty_stop_keeps_it(self):
        repo = self.git_repo("repo")
        with io.open(os.path.join(repo, "x"), "w") as f:
            f.write(u"x")
        env = self.session(level=1, worktree={"path": repo}, cwd=repo, warning="uncommitted changes after the macro:\n?? x")
        hooks.stop(self.stop_input(), env)
        self.assertTrue(work.get_session(work.load_work(), "alpha").get("warning"))

    def test_a_new_macro_clears_it(self):
        self.session(level=1, warning="w")
        self.cli("send", "alpha", "--macro", "--from", "user", "--", "Commit this.")
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("warning"))


class TestWatcherOwner(HookBase):
    def test_a_watcher_quits_when_its_owner_is_gone(self):
        self.session()
        calls = []

        def alive():
            calls.append(1)
            return False
        start = time.time()
        self.assertEqual(inbox.wait("alpha", 10, poll=0.05, alive=alive, alive_every=0.1), [])
        self.assertLess(time.time() - start, 2)
        self.assertEqual(len(calls), 2)  # two looks in a row: one failed look is not enough
        inbox.post("alpha", "say", "late", "user")
        self.assertEqual([n["text"] for n in inbox.take("alpha")], ["late"])  # left for the next watcher

    def test_one_miss_does_not_end_it(self):
        self.session()
        looks = []

        def alive():  # every other look misses: never two in a row
            looks.append(1)
            return len(looks) % 2 == 0
        start = time.time()
        self.assertEqual(inbox.wait("alpha", 0.6, poll=0.05, alive=alive, alive_every=0.1), [])
        self.assertGreaterEqual(time.time() - start, 0.55)  # it ran to its timeout
        self.assertGreaterEqual(len(looks), 2)  # a miss was followed by a hit, so it went on

    def test_an_unsure_look_counts_as_alive(self):
        self.session()

        def alive():
            raise RuntimeError("claude agents failed")
        start = time.time()
        inbox.wait("alpha", 0.5, poll=0.05, alive=alive, alive_every=0.1)
        self.assertGreaterEqual(time.time() - start, 0.45)

    def test_owner_checks(self):
        import cli
        self.session(live=True)
        self.assertTrue(cli.owner_alive("orchestrator", "s-o")())
        self.assertFalse(cli.owner_alive("orchestrator", "s-someone-else")())
        self.assertFalse(cli.owner_alive("nobody", None)())
        self.fake_agents([])
        self.assertFalse(cli.owner_alive("alpha", None)())


class TestFailedLook(HookBase):
    """A look at the live sessions that cannot run (claude or herdr missing, hung, or answering garbage) says
    "unknown", never "not running"."""

    def blind(self):
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])

    def test_alive_raises_when_it_cannot_look(self):
        self.session()
        self.blind()
        with self.assertRaises(work.LookError):
            work.alive(work.get_session(work.load_work(), "alpha"))
        with self.assertRaises(work.LookError):
            work.orchestrator_alive(work.load_work())

    def test_a_watcher_keeps_waiting_when_it_cannot_look(self):
        import cli
        self.session()
        self.blind()
        start = time.time()
        self.assertEqual(inbox.wait("alpha", 0.6, poll=0.05, alive=cli.owner_alive("alpha"), alive_every=0.05), [])
        self.assertGreaterEqual(time.time() - start, 0.55)  # ran to its timeout: unsure is alive

    def test_sessions_says_unknown(self):
        self.session()
        self.blind()
        self.assertEqual(self.cli("sessions", "--json"), 0, self.err)
        out = json.loads(self.out)
        self.assertIsNone(out["sessions"][0]["alive"])
        self.assertIsNone(out["orchestrator"]["alive"])
        self.assertEqual(self.cli("sessions"), 0, self.err)
        self.assertIn("orchestrator: unknown", self.out)
        self.assertIn("alpha  level 2  handoff off  unknown", self.out)

    def test_sessions_looks_once(self):
        self.session()
        self.session("beta")
        looks = []
        real = work.live_sessions

        def counted():
            looks.append(1)
            return real()
        work.live_sessions = counted
        try:
            self.assertEqual(self.cli("sessions"), 0, self.err)
        finally:
            work.live_sessions = real
        self.assertEqual(len(looks), 1)

    def test_a_question_passes_to_the_person_when_it_cannot_look(self):
        env = self.session()
        self.blind()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertEqual(inbox.pending_asks("alpha"), [])

    def test_a_turn_end_is_posted_when_it_cannot_look(self):
        env = self.session()
        self.blind()
        hooks.stop({"hook_event_name": "Stop", "session_id": "s-alpha", "last_assistant_message": "m"}, env)
        self.assertEqual([n["kind"] for n in inbox.take("orchestrator")], ["turn-end"])


class TestOrchestrateHandover(HookBase):
    def test_orchestrate_ends_the_old_watcher(self):
        self.session()
        import threading
        got = []
        t = threading.Thread(target=lambda: got.append(inbox.wait("orchestrator", 10, poll=0.05)))
        start = time.time()
        t.start()
        time.sleep(0.3)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-new"
        self.assertEqual(self.cli("orchestrate"), 0)
        t.join()
        self.assertEqual(got, [[]])
        self.assertLess(time.time() - start, 5)

    def test_orchestrate_refused_in_a_work_session(self):
        self.session()
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-alpha"
        os.environ["OKE_WORK"] = "alpha"
        self.assertEqual(self.cli("orchestrate"), 1)
        self.assertIn("work session", self.err)
        self.assertEqual(work.load_work()["orchestrator"]["session"], "s-o")


class TestTakeRecovery(HookBase):
    def test_a_note_that_cannot_be_read_goes_back(self):
        inbox.post("alpha", "say", "x", "user")
        orig = inbox._read
        inbox._read = lambda path: None
        try:
            self.assertEqual(inbox.take("alpha"), [])
        finally:
            inbox._read = orig
        self.assertEqual([n["text"] for n in inbox.take("alpha")], ["x"])

    def test_notes_go_back_when_delivery_fails(self):
        import cli
        self.session()
        self.config(inbox_wait_seconds=1)
        inbox.post("alpha", "say", "x", "user")
        orig = inbox.render

        def boom(notes):
            raise RuntimeError("boom")
        inbox.render = boom
        try:
            with self.assertRaises(RuntimeError):
                cli.inbox_wait("alpha")
        finally:
            inbox.render = orig
        self.assertEqual([n["text"] for n in inbox.take("alpha")], ["x"])

    def test_old_read_notes_are_pruned(self):
        inbox.post("alpha", "say", "old", "user")
        inbox.take("alpha")
        read = os.path.join(inbox.inbox_dir("alpha"), "read")
        (old,) = os.listdir(read)
        past = time.time() - 8 * 86400
        os.utime(os.path.join(read, old), (past, past))
        inbox.post("alpha", "say", "new", "user")
        inbox._pruned.discard(read)
        inbox.take("alpha")
        self.assertEqual(len(os.listdir(read)), 1)
        self.assertNotIn(old, os.listdir(read))


if __name__ == "__main__":
    import unittest
    unittest.main()
