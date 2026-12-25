import json
import os
import subprocess
import sys
import time
import unittest

import core
import held
from worktestutil import WorkBase


class TestHeld(WorkBase):
    def test_open_answer_close(self):
        ask = held.open_ask("alpha", "question", {"questions": [{"question": "Q?"}]})
        self.assertEqual([a["id"] for a in held.pending_asks("alpha")], [ask])
        self.assertIsNone(held.read_answer("alpha", ask))
        self.assertTrue(held.answer_ask("alpha", ask, {"answers": {"Q?": u"Ja, schön 是"}}))
        self.assertEqual(held.read_answer("alpha", ask), {"answers": {"Q?": u"Ja, schön 是"}})
        self.assertEqual(held.pending_asks("alpha"), [])  # answered: no longer open
        self.assertEqual(held.close_ask("alpha", ask), {"answers": {"Q?": u"Ja, schön 是"}})
        self.assertEqual(os.listdir(held.held_dir("alpha")), [])

    def test_answer_to_a_closed_ask_fails(self):
        ask = held.open_ask("alpha", "permission", {"tool_name": "Bash"})
        self.assertIsNone(held.close_ask("alpha", ask))
        self.assertFalse(held.answer_ask("alpha", ask, {"behavior": "allow"}))
        self.assertEqual(os.listdir(held.held_dir("alpha")), [])

    def test_close_returns_a_late_answer_and_shuts_out_later_ones(self):
        ask = held.open_ask("alpha", "permission", {"tool_name": "Bash"})
        self.assertTrue(held.answer_ask("alpha", ask, {"behavior": "deny"}))
        self.assertEqual(held.close_ask("alpha", ask), {"behavior": "deny"})
        self.assertFalse(held.answer_ask("alpha", ask, {"behavior": "allow"}))

    def test_a_stale_ask_is_closed(self):
        ask = held.open_ask("alpha", "question", {})
        path = os.path.join(held.held_dir("alpha"), ask + ".json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["at"] = time.time() - held.ASK_STALE - 1
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertEqual(held.pending_asks("alpha"), [])
        self.assertFalse(os.path.exists(path))
        self.assertFalse(held.answer_ask("alpha", ask, {"behavior": "allow"}))

    def test_an_ask_whose_hook_process_is_gone_is_closed(self):
        # Esc kills the hook before it closes its ask: the ask is not listed and cannot be answered
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        dead = held.open_ask("alpha", "question", {}, pid=p.pid)
        alive = held.open_ask("alpha", "question", {}, pid=os.getpid())
        self.assertEqual([a["id"] for a in held.pending_asks("alpha")], [alive])
        self.assertFalse(os.path.exists(os.path.join(held.held_dir("alpha"), dead + ".json")))
        self.assertFalse(held.answer_ask("alpha", dead, {"answers": {}}))

    def test_an_ask_whose_hooks_parent_is_gone_is_closed(self):
        # on Windows `sh bin/oke` stays as python's parent: Esc may kill only that one
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        held.open_ask("alpha", "question", {}, pid=os.getpid(), parent=p.pid)
        self.assertEqual(held.pending_asks("alpha"), [])

    def test_the_hook_records_its_own_process(self):
        ask = held.open_ask("alpha", "question", {})
        self.assertEqual(held.pending_asks("alpha")[0]["pid"], os.getpid())
        self.assertEqual(held.pending_asks("alpha")[0]["parent"], os.getppid())
        self.assertTrue(core.pid_alive(os.getpid()))

    def test_ids_sort_in_the_order_made(self):
        ids = [held.open_ask("alpha", "question", {}) for _ in range(5)]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual([a["id"] for a in held.pending_asks("alpha")], ids)

    def test_about_is_one_line(self):
        bash = {"kind": "permission", "payload": {"tool_name": "Bash", "tool_input": {"command": "\nnpm i x\nrm y"}}}
        self.assertEqual(held.about(bash), "Bash: npm i x")
        self.assertEqual(held.about({"kind": "permission", "payload": {"tool_name": "Foo"}}), "Foo wants permission")
        two = {"kind": "question", "payload": {"questions": [{"question": "A?\nmore"}, {"question": "B?"}]}}
        self.assertEqual(held.about(two), "A? / B?")
        self.assertEqual(held.about({"kind": "question", "payload": {}}), "a question")
        long = {"kind": "question", "payload": {"questions": [{"question": "x" * 500}]}}
        self.assertEqual(len(held.about(long)), 200)


if __name__ == "__main__":
    unittest.main()
