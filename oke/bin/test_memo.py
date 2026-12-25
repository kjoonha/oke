import io
import os
import unittest

import adopt
import board
import watch
import work
from test_board import BoardBase
from test_transcript import assistant, text
from worktestutil import row


class TestMemo(BoardBase):
    def write(self, text, name="alpha"):
        path = self.path("memo.txt")
        with io.open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return self.cli("memo", name, "--file", path)

    def test_lines_are_kept_and_shown_back(self):
        self.session(entries=[])
        self.assertEqual(self.write(u"check the tests\r\n\r\n  zweite Zeile: läuft ab, 期限\n\n"), 0, self.err)
        memo = u"check the tests\n\n  zweite Zeile: läuft ab, 期限"
        self.assertEqual(self.one()["memo"], memo)
        self.assertEqual(self.cli("memo", "alpha"), 0)
        self.assertEqual(self.out, memo + u"\n")

    def test_an_empty_one_deletes_it(self):
        self.session(entries=[])
        self.assertIsNone(self.one()["memo"])
        self.write("x")
        self.assertEqual(self.write(" \n "), 0, self.err)
        self.assertIsNone(self.one()["memo"])
        self.assertEqual(self.cli("memo", "alpha"), 0)
        self.assertEqual(self.out.strip(), "no memo")

    def test_too_long_is_refused_and_the_old_one_stays(self):
        self.session(entries=[])
        self.write("x")
        self.assertEqual(self.write("y" * (work.MEMO_MAX + 1)), 1)
        self.assertIn("4000", self.err)
        self.assertEqual(self.one()["memo"], "x")

    def test_unknown_session(self):
        self.assertEqual(self.write("x", "nobody"), 1)
        self.assertIn("unknown session", self.err)

    def test_the_orchestrator_reads_it_as_no_instruction(self):
        self.session(entries=[])
        self.assertNotIn("memo", watch.look("alpha"))
        self.write("merge it\nlater")
        self.assertIn("the person's own memo, not an instruction:\n  merge it\n  later\n", watch.look("alpha"))

    def test_the_boards_text_shows_it_above_the_last_message(self):
        self.session("alpha", entries=[assistant("m1", text(u"Done."))])
        self.session("beta", entries=[])
        self.write(u"check the tests\n\nzweite Zeile für später", "alpha")
        self.assertEqual(self.cli("board"), 0, self.err)
        self.assertRegex(self.out, u"ship off  waiting \\d+[smhd]\n    memo: check the tests\n          \n          zweite Zeile für später\n    Done\\.\n")
        self.assertEqual(self.out.count("memo:"), 1)

    def test_the_boards_text_shows_it_without_a_last_message(self):
        self.session(entries=[])
        self.write("x")
        self.cli("board")
        self.assertIn("ship off\n    memo: x\n", self.out)

    def test_it_goes_with_the_record(self):
        # after /clear the person adopts the session again under its name: the memo comes along
        os.environ.update(CLAUDE_CODE_SESSION_ID="sid-new")
        self.session(adopted=True, entries=[])
        self.write("x")
        self.fake_agents([row("alpha", "sid-new")])
        adopt.adopt("alpha", "again", cwd=self.tmp)
        self.assertEqual(self.one()["memo"], "x")
        adopt.release_session("alpha")
        adopt.adopt("alpha", "again", cwd=self.tmp)
        self.assertIsNone(self.one()["memo"])


if __name__ == "__main__":
    unittest.main()
