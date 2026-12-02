import io
import os
import unittest

from test_slice3 import S3Base
import oke


class TestMailLate(S3Base):
    """A PM's mail its mod has not typed in for two minutes shows on the board, with why."""

    def mail(self, sent):
        d = oke.inbox_dir("pm-toy")
        os.makedirs(d, exist_ok=True)
        with io.open(os.path.join(d, "%.6f-1-1.txt" % sent), "w", encoding="utf-8") as f:
            f.write(u"orchestrator: Job b: stop\n")
        return d

    def log(self, d, text, at):
        path = os.path.join(d, "deliver.log")
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.utime(path, (at, at))

    def test_young_mail_or_none_is_not_late(self):
        self.assertIsNone(oke.mail_late("pm-toy", now=1000))
        self.mail(1000)
        self.assertIsNone(oke.mail_late("pm-toy", now=1000 + oke.MAIL_LATE - 1))

    def test_late_mail_carries_the_mods_reason(self):
        d = self.mail(1000)
        self.assertEqual(oke.mail_late("pm-toy", now=1200), {"age": 200, "why": None})
        self.log(d, "2026-12-02T13:41:00Z mail waits 35s: oke tick fails: database is locked\n", 1035)
        self.assertEqual(oke.mail_late("pm-toy", now=1200),
                         {"age": 200, "why": "oke tick fails: database is locked"})
        self.assertEqual(oke.mail_words(oke.mail_late("pm-toy", now=1200)),
                         ", mail waiting 3m (oke tick fails: database is locked)")

    def test_an_older_log_or_a_went_in_line_gives_no_reason(self):
        d = self.mail(1000)
        self.log(d, "2026-12-02T13:00:00Z mail waits 35s: the PM is in a turn: it goes in as the turn ends\n", 900)
        self.assertIsNone(oke.mail_late("pm-toy", now=1200)["why"])
        self.log(d, "2026-12-02T13:41:00Z mail went in after 40s\n", 1040)
        self.assertIsNone(oke.mail_late("pm-toy", now=1200)["why"])
        self.assertEqual(oke.mail_words(None), "")

    def test_a_pm_not_running_says_so_not_its_last_reason(self):
        d = self.mail(1000)
        self.log(d, "2026-12-02T13:41:00Z mail waits 35s: the PM is in a turn: it goes in as the turn ends\n", 1035)
        self.assertEqual(oke.mail_late("pm-toy", now=1200, live=False), {"age": 200, "why": "its PM is not running"})


if __name__ == "__main__":
    unittest.main()
