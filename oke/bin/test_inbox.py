import io
import json
import os
import threading
import time
import unittest

import inbox
import work
from worktestutil import WorkBase


class InboxTest(WorkBase):
    def test_post_take_order(self):
        for t in ("one", "two", "three"):
            inbox.post("alpha", "say", t, "user")
        notes = inbox.take("alpha")
        self.assertEqual([n["text"] for n in notes], ["one", "two", "three"])
        self.assertEqual(set(notes[0]), {"kind", "text", "sender", "ask", "at"})
        self.assertEqual(inbox.take("alpha"), [])
        self.assertEqual(len(os.listdir(os.path.join(work.session_dir("alpha"), "inbox", "read"))), 3)

    def test_two_watchers_one_delivery(self):
        got = []

        def run():
            got.extend(inbox.wait("alpha", 1.5, poll=0.05))

        threads = [threading.Thread(target=run) for _ in range(2)]
        for t in threads:
            t.start()
            time.sleep(0.1)
        inbox.post("alpha", "say", "hello", "user")
        for t in threads:
            t.join()
        self.assertEqual(len(got), 1)

    def test_newer_watcher_takes_over(self):
        first = []
        t = threading.Thread(target=lambda: first.append(inbox.wait("alpha", 5, poll=0.05)))
        start = time.time()
        t.start()
        time.sleep(0.2)
        second = []
        t2 = threading.Thread(target=lambda: second.append(inbox.wait("alpha", 1, poll=0.05)))
        t2.start()
        t.join()
        self.assertLess(time.time() - start, 3)
        self.assertEqual(first, [[]])
        inbox.post("alpha", "say", "x", "user")
        t2.join()
        self.assertEqual(len(second[0]), 1)

    def test_note_posted_during_take_is_kept(self):
        inbox.post("alpha", "say", "old", "user")
        real = os.rename
        calls = []

        def rename(src, dst):
            if not calls:
                calls.append(1)
                inbox.post("alpha", "say", "late", "user")
            return real(src, dst)

        inbox.os.rename = rename
        try:
            notes = inbox.take("alpha")
        finally:
            inbox.os.rename = real
        self.assertEqual([n["text"] for n in notes], ["old"])
        self.assertEqual([n["text"] for n in inbox.take("alpha")], ["late"])

    def test_wait_takes_existing_notes_at_once(self):
        inbox.post("alpha", "say", "waiting", "user")
        start = time.time()
        self.assertEqual(len(inbox.wait("alpha", 5, poll=1.0)), 1)
        self.assertLess(time.time() - start, 0.9)

    def test_korean_note_roundtrip(self):
        inbox.post("alpha", "say", "커밋해", "user")
        notes = inbox.take("alpha")
        self.assertEqual(notes[0]["text"], "커밋해")
        self.assertIn("커밋해", inbox.render(notes))

    def test_render_texts(self):
        say = {"kind": "say", "text": "hi", "sender": "user", "ask": None, "at": 1}
        self.assertEqual(inbox.render([say]), "[OKe] The user sent this from the OKe board: hi")
        ans = {"kind": "answer", "text": "yes", "sender": "orchestrator", "ask": None, "at": 1}
        self.assertEqual(inbox.render([ans]),
                         "[OKe] Your user's delegate (the OKe orchestrator) answers: yes")
        q = {"kind": "question", "text": "which?", "sender": "alpha", "ask": "a1", "at": 1}
        out = inbox.render([q])
        self.assertIn("[OKe] Session alpha \u2014 question (ask a1):\nwhich?\nLevel 1, after-handoff off.", out)
        self.assertIn('oke answer alpha --ask a1 --basis "..." [--guess] -- "<answer>"', out)

    def test_render_say_by_sender(self):
        orch = {"kind": "say", "text": "The premise changed: x", "sender": "orchestrator", "ask": None, "at": 1}
        self.assertEqual(inbox.render([orch]),
                         "[OKe] Your user's delegate (the OKe orchestrator) says: The premise changed: x")
        user = dict(orch, sender="user", text="hi")
        self.assertEqual(inbox.render([user]), "[OKe] The user sent this from the OKe board: hi")

    def test_ask_answer_roundtrip(self):
        ask_id = inbox.open_ask("alpha", "question", {"q": "묻기"})
        pending = inbox.pending_asks("alpha")
        self.assertEqual([p["id"] for p in pending], [ask_id])
        self.assertEqual(pending[0]["payload"], {"q": "묻기"})
        inbox.answer_ask("alpha", ask_id, {"answer": "답"})
        self.assertEqual(inbox.wait_answer("alpha", ask_id, 1, poll=0.05), {"answer": "답"})
        self.assertEqual(inbox.pending_asks("alpha"), [])
        inbox.close_ask("alpha", ask_id)
        self.assertIsNone(inbox.wait_answer("alpha", ask_id, 0.1, poll=0.05))

    def test_wait_answer_times_out_none(self):
        ask_id = inbox.open_ask("alpha", "question", {})
        start = time.time()
        self.assertIsNone(inbox.wait_answer("alpha", ask_id, 0.3, poll=0.05))
        self.assertLess(time.time() - start, 2)

    def test_inbox_wait_cli_exit_codes(self):
        with io.open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"inbox_wait_seconds": 1}, f)
        self.assertEqual(self.cli("inbox", "wait", "alpha"), 0)
        inbox.post("alpha", "say", "커밋해", "user")
        self.assertEqual(self.cli("inbox", "wait", "alpha"), 2)
        self.assertIn("[OKe] The user sent this from the OKe board: 커밋해", self.err)

    def test_oke_routes_inbox(self):
        import oke
        self.assertIn("inbox", oke.NEW_WORDS)


if __name__ == "__main__":
    unittest.main()
