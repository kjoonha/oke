import io
import json
import os
import unittest

import board
import usage
import work
from test_board import BoardBase
from test_transcript import assistant, text


def said(mid, out, fresh=1, made=0, cached=0):
    e = assistant(mid, text("x"))
    e["message"]["usage"] = {"output_tokens": out, "input_tokens": fresh, "cache_creation_input_tokens": made,
                             "cache_read_input_tokens": cached}
    return e


class TestUsage(BoardBase):
    def used(self, name="alpha"):
        return usage.of(name, work.get_session(work.load_work(), name))

    def write(self, entries, *where, **how):
        path = os.path.join(self.conf, "projects", "C--w", *where)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with io.open(path, how.get("mode", "a"), encoding="utf-8") as f:
            for e in entries:
                f.write(e if isinstance(e, str) else json.dumps(e) + u"\n")

    def test_an_answer_counts_once_and_its_last_entry_counts(self):
        self.session(entries=[said("m1", 5, 2, 3, 100), said("m1", 7, 2, 3, 100), assistant("m2", text("no usage")),
                              said("m3", 1)])
        self.assertEqual(self.used(), {"out": 8, "in": 6, "cached": 100})

    def test_what_is_added_later_is_added(self):
        self.session(entries=[said("m1", 5)])
        self.assertEqual(self.used()["out"], 5)
        half = json.dumps(said("m3", 100)) + u"\n"
        self.write([said("m1", 6), said("m2", 10), half[:50]], "s-alpha.jsonl")
        self.assertEqual(self.used()["out"], 16)
        self.write([half[50:]], "s-alpha.jsonl")
        self.assertEqual(self.used()["out"], 116)
        self.write([said("n%d" % i, 1) for i in range(50)], "s-alpha.jsonl")
        self.assertEqual(self.used()["out"], 166)
        self.assertEqual(self.used()["out"], 166)
        self.write([said("z", 3)], "s-alpha.jsonl", mode="w")  # written anew, shorter
        self.assertEqual(self.used()["out"], 3)

    def test_subagents_and_before_a_clear(self):
        self.session(entries=[said("m1", 1)])
        self.write([dict(said("s1", 10), isSidechain=True)], "s-alpha", "subagents", "agent-1.jsonl")
        self.write([said("o1", 100)], "s-old.jsonl")
        self.write([said("p1", 1000)], "s-let-go.jsonl")
        work.log_release("alpha", ["s-old"], cleared=True)
        work.log_release("alpha", ["s-let-go"])
        self.assertEqual(self.used()["out"], 111)

    def test_none_and_a_broken_note(self):
        self.session(entries=[])
        self.assertIsNone(self.used())
        self.session("b", entries=[said("m1", 5)])
        os.makedirs(work.session_dir("b"), exist_ok=True)
        for broken in ("[]", "{", json.dumps({os.path.join(self.conf, "projects", "C--w", "s-b.jsonl"): {"read": 1}})):
            with io.open(os.path.join(work.session_dir("b"), "usage.json"), "w") as f:
                f.write(broken)
            self.used("b")
        os.remove(os.path.join(work.session_dir("b"), "usage.json"))
        self.assertEqual(self.used("b")["out"], 5)

    def test_the_board_says_it(self):
        self.session(entries=[said("m1", 45300, 1200000, 0, 23000000)])
        self.session("b", entries=[])
        self.assertEqual([r["usage"] for r in board.rows()], [{"out": 45300, "in": 1200000, "cached": 23000000}, None])
        self.assertIn("45k tokens written, 1.2M read (+23M from the cache)", board.text(board.board()))


if __name__ == "__main__":
    unittest.main()
