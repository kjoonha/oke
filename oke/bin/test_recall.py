# -*- coding: utf-8 -*-
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recall  # noqa: E402


def T(s):
    return recall.tokens(s)


class Tokens(unittest.TestCase):
    def test_snake_identifier(self):
        t = T("Tests need SHOP_ENV")
        self.assertIn("shop_env", t)
        self.assertIn("shop", t)
        self.assertIn("env", t)

    def test_camel_case(self):
        t = T("call getUserName()")
        self.assertIn("getusername", t)
        self.assertIn("user", t)
        self.assertIn("name", t)

    def test_path(self):
        t = T("see tests\\conftest.py now")
        for want in ("tests/conftest.py", "tests", "conftest.py", "conftest"):
            self.assertIn(want, t)

    def test_flag(self):
        t = T("run with --dry-run")
        self.assertIn("--dry-run", t)
        self.assertIn("dry", t)

    def test_key_value(self):
        t = T("SHOP_ENV=test pytest -q")
        self.assertIn("shop_env", t)
        self.assertIn("test", t)
        self.assertIn("pytest", t)

    def test_stopwords_dropped(self):
        self.assertEqual(T("the and of"), [])

    def test_mixed_korean(self):
        t = T(u"pytest 돌리면 KeyError")
        self.assertIn("pytest", t)
        self.assertIn(u"돌리", t)
        self.assertIn(u"리면", t)
        self.assertIn("keyerror", t)
        self.assertIn("key", t)

    def test_hangul_particles_and_common_pieces(self):
        t = T(u"테스트를 실행해줘")
        self.assertIn(u"테스", t)
        self.assertIn(u"스트", t)
        self.assertNotIn(u"해줘", t)
        self.assertEqual(T(u"가"), [u"가"])

    def test_nfkc(self):
        self.assertIn("abc", T(u"ＡＢＣ"))


class Lex(unittest.TestCase):
    def docs(self):
        D = recall.Doc
        return [D("a", "pages/tests.md", "Tests need SHOP_ENV=test: tests/conftest.py stops without it", "", "tests.md before running the tests"),
                D("b", "pages/release.md", "Tag then deploy: make deploy", "", "release.md before a release"),
                D("c", "pages/db.md", u"마이그레이션은 alembic upgrade head", "", "db.md before a schema change")]

    def test_rank_finds_line(self):
        s = recall.make().fit(self.docs())
        r = s.rank("pytest fails, KeyError SHOP_ENV missing in conftest.py", 3)
        self.assertEqual(r[0][0], 0)
        self.assertTrue(0 < r[0][1] < 1)

    def test_korean(self):
        s = recall.make().fit(self.docs())
        self.assertEqual(s.rank(u"마이그레이션 어떻게 해?", 1)[0][0], 2)

    def test_nothing_matches(self):
        self.assertEqual(recall.make().fit(self.docs()).rank("zzz qqq", 3), [])

    def test_keys_raise_rank(self):
        D = recall.Doc
        plain = [D("a", "p", "run the checks before pushing", "", ""), D("b", "p", "something else here", "", "")]
        keyed = [D("a", "p", "run the checks before pushing", "", ""), D("b", "p", "something else here", "lint, flake8", "")]
        q = "flake8 lint"
        self.assertEqual(recall.make().fit(plain).rank(q, 2), [])
        r = recall.make().fit(keyed).rank(q, 2)
        self.assertEqual(r[0][0], 1)

    def test_speed_1000_docs(self):
        D = recall.Doc
        docs = [D(str(i), "p", "line %d about topic%d with helper_%d and path src/mod%d/file.py" % (i, i % 37, i, i % 50), "", "p%d.md when x" % (i % 30))
                for i in range(1000)]
        t0 = time.time()
        s = recall.make().fit(docs)
        r = s.rank("topic5 helper_77 src/mod7/file.py", 10)
        self.assertLess(time.time() - t0, 0.5)  # 150 ms on a quiet machine; slack for a loaded CI
        self.assertTrue(r)

    def test_fake_scorer_used(self):
        class Fake(recall.Scorer):
            def fit(self, docs):
                self.n = len(docs)
                return self

            def rank(self, query, k):
                return [(self.n - 1, 1.0)]
        recall.SCORERS["fake"] = Fake
        try:
            s = recall.make("fake").fit(self.docs())
            self.assertEqual(s.rank("anything", 1), [(2, 1.0)])
        finally:
            del recall.SCORERS["fake"]


if __name__ == "__main__":
    unittest.main()
