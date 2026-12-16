import json
import os
import time
import unittest

import held
from worktestutil import WorkBase


class TestHeld(WorkBase):
    def test_open_answer_close(self):
        ask = held.open_ask("alpha", "question", {"questions": [{"question": "Q?"}]})
        self.assertEqual([a["id"] for a in held.pending_asks("alpha")], [ask])
        self.assertIsNone(held.read_answer("alpha", ask))
        self.assertTrue(held.answer_ask("alpha", ask, {"answers": {"Q?": u"예"}}))
        self.assertEqual(held.read_answer("alpha", ask), {"answers": {"Q?": u"예"}})
        self.assertEqual(held.pending_asks("alpha"), [])  # answered: no longer open
        self.assertEqual(held.close_ask("alpha", ask), {"answers": {"Q?": u"예"}})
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

    def test_ids_sort_in_the_order_made(self):
        ids = [held.open_ask("alpha", "question", {}) for _ in range(5)]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual([a["id"] for a in held.pending_asks("alpha")], ids)


if __name__ == "__main__":
    unittest.main()
