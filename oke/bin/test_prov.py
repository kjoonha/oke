"""prov.py: the provenance of what OKe learned, and the freshness of it; the .meta.json sidecar."""
import io
import json
import os
import shutil
import tempfile
import time
import unittest

import prov
import wiki


def put(path, text, mode="w"):
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    with io.open(path, mode + "b") as f:
        f.write(text if isinstance(text, bytes) else text.encode("utf-8"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="oke-prov-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "shop")
        self.wiki = os.path.join(self.tmp, "wiki")
        os.makedirs(self.wiki)
        put(os.path.join(self.repo, ".git", "HEAD"), "ref: refs/heads/main\n")
        put(os.path.join(self.repo, ".git", "refs", "heads", "main"), "a" * 40 + "\n")
        put(os.path.join(self.repo, "tests", "conftest.py"),
            "import os\nif os.environ.get('SHOP_ENV') != 'test':\n    raise SystemExit('set SHOP_ENV=test')\n")
        put(os.path.join(self.repo, "Makefile"), "test:\n\tpytest\ncheck:\n\truff check src\n")
        put(os.path.join(self.repo, "package.json"), '{"scripts": {"lint": "eslint ."}}')
        put(os.path.join(self.repo, ".env"), "TOKEN=1\n")
        self.info = {"source": "extract", "session": "s1", "evidence": "observed", "cwd": self.repo.replace("\\", "/"),
                     "repo": prov.git_info(self.repo)}

    def add(self, line, rel="memory.md", info=None):
        """Append `line` to a file of the wiki and sync its record; returns the key."""
        path = os.path.join(self.wiki, *rel.split("/"))
        before = wiki._read(path)
        text = (before or "") + line + "\n"
        put(path, text)
        got = prov.sync(self.wiki, rel, before, text, self.info if info is None else info)
        return got["added"][0] if got["added"] else None

    def rec(self, k):
        return prov.lines(self.wiki)[k]

    def path(self, *p):
        return os.path.join(self.repo, *p)


class TestKeys(Base):
    def test_a_key_ignores_the_bullet_and_spaces_but_not_the_file(self):
        a = prov.key("memory.md", "- Run   the tests ")
        self.assertEqual(a, prov.key("memory.md", "* Run the tests"))
        self.assertEqual(a, prov.key("memory.md", "1. Run the tests"))
        self.assertNotEqual(a, prov.key("user.md", "- Run the tests"))
        self.assertRegex(a, r"^memory\.md#[0-9a-f]{12}$")

    def test_only_facts_get_records(self):
        text = "when: before the tests\nkeys: a, b\n\n# Heading\n```\n- code\n```\n| --- | :-: |\n- a fact\nplain fact\n"
        self.assertEqual(list(prov.lines_of("pages/t.md", text).values()), ["code", "a fact", "plain fact"])
        # memory.md: only its entries; a line a person wrote there by hand is no entry
        self.assertEqual(list(prov.lines_of("memory.md", "note\n- one\n").values()), ["one"])


class TestSync(Base):
    def test_a_new_entry_gets_a_record_and_a_removed_one_loses_it(self):
        k = self.add("- Run the tests with SHOP_ENV=test pytest -q")
        r = self.rec(k)
        self.assertEqual((r["source"], r["session"], r["evidence"]), ("extract", "s1", "observed"))
        self.assertEqual(r["text"], "Run the tests with SHOP_ENV=test pytest -q")
        self.assertEqual(r["repo"]["name"], "shop")
        self.assertEqual(r["repo"]["commit"], "a" * 40)
        self.assertEqual(r["cwd"], ".")
        path = os.path.join(self.wiki, "memory.md")
        before = wiki._read(path)
        put(path, "")
        got = prov.sync(self.wiki, "memory.md", before, "")
        self.assertEqual(list(got["removed"]), [k])
        self.assertEqual(prov.lines(self.wiki), {})

    def test_a_replaced_line_supersedes_the_old_key(self):
        old = self.add("- Use make test for the tests")
        path = os.path.join(self.wiki, "memory.md")
        before = wiki._read(path)
        after = "- Use make check for the tests\n"
        put(path, after)
        got = prov.sync(self.wiki, "memory.md", before, after, self.info)
        new = got["added"][0]
        self.assertEqual(self.rec(new)["supersedes"], old)
        self.assertNotIn(old, prov.lines(self.wiki))
        self.assertIn(old, got["removed"])

    def test_page_lines_get_records_and_when_lines_do_not(self):
        k = self.add("when: before the tests\n- tests need SHOP_ENV=test", "pages/tests.md")
        self.assertEqual(list(prov.lines(self.wiki)), [k])
        self.assertTrue(k.startswith("pages/tests.md#"))

    def test_hand_written_lines_have_no_record_and_nothing_breaks(self):
        put(os.path.join(self.wiki, "memory.md"), "- written by hand\n")
        self.assertEqual(prov.lines(self.wiki), {})
        self.assertEqual(prov.verify_first(self.wiki), [])
        # removing it changes nothing in the sidecar
        got = prov.sync(self.wiki, "memory.md", "- written by hand\n", "")
        self.assertEqual(got, {"added": [], "removed": {}})
        self.assertFalse(os.path.exists(os.path.join(self.wiki, ".meta.json")))

    def test_info_none_adds_no_record(self):
        put(os.path.join(self.wiki, "memory.md"), "- x line\n")
        self.assertEqual(prov.sync(self.wiki, "memory.md", "", "- x line\n", None)["added"], [])

    def test_evidence_is_user_observed_or_unknown(self):
        k = self.add("- one fact here", info=dict(self.info, evidence="inferred"))
        self.assertEqual(self.rec(k)["evidence"], "unknown")
        k = self.add("- user said so", info=dict(self.info, evidence="user"))
        self.assertEqual(self.rec(k)["evidence"], "user")

    def test_orphans_are_dropped_and_a_reworded_line_keeps_its_record(self):
        k = self.add("- Run the unit tests with pytest -q tests/unit")
        put(os.path.join(self.wiki, "memory.md"), "- Run the unit tests with pytest -q tests/unit/\n")
        prov.prune(self.wiki, "memory.md", wiki._read(os.path.join(self.wiki, "memory.md")))
        lines = prov.lines(self.wiki)
        self.assertNotIn(k, lines)
        (new, rec), = lines.items()
        self.assertTrue(rec["edited"])
        self.assertEqual(new, prov.key("memory.md", "- Run the unit tests with pytest -q tests/unit/"))
        put(os.path.join(self.wiki, "memory.md"), "- something else entirely\n")
        prov.prune_folder(self.wiki)
        self.assertEqual(prov.lines(self.wiki), {})

    def test_an_archived_page_loses_its_records(self):
        self.add("when: x\n- a page fact here", "pages/tests.md")
        wiki.archive(self.wiki, "tests.md", "test")
        self.assertEqual(prov.lines(self.wiki), {})


class TestAnchors(Base):
    def anchors(self, text, **kw):
        return prov.anchors(text, dict(self.info, **kw))

    def test_a_path_in_the_text_with_the_symbols_it_holds(self):
        (a,) = self.anchors("tests/conftest.py stops the run unless SHOP_ENV=test")
        self.assertEqual(a["path"], "tests/conftest.py")
        self.assertIn("SHOP_ENV", a["symbols"])
        self.assertEqual(a["size"], os.path.getsize(self.path("tests", "conftest.py")))
        self.assertEqual(len(a["sha1"]), 40)

    def test_a_bare_name_is_found_among_the_paths_the_session_touched(self):
        got = self.anchors("conftest.py needs SHOP_ENV")
        self.assertEqual(got, [])
        got = self.anchors("conftest.py needs SHOP_ENV", paths=[self.path("tests", "conftest.py").replace("\\", "/")])
        self.assertEqual([a["path"] for a in got], ["tests/conftest.py"])

    def test_make_and_package_rules(self):
        (m,) = self.anchors("run make check before a commit")
        self.assertEqual((m["path"], m["symbols"]), ("Makefile", ["^check:"]))
        (n,) = self.anchors("lint with pnpm run lint")
        self.assertEqual((n["path"], n["symbols"]), ("package.json", ['"lint"']))
        self.assertEqual(self.anchors("run make deploy"), [])

    def test_the_models_files_count_but_only_inside_the_repo_and_never_secrets(self):
        outside = os.path.join(self.tmp, "other.txt")
        put(outside, "x")
        got = self.anchors("some fact", files=["tests/conftest.py", "../other.txt", ".env", outside, "nope.py", 5])
        self.assertEqual([a["path"] for a in got], ["tests/conftest.py"])

    def test_a_big_file_is_not_anchored(self):
        put(self.path("big.txt"), b"x" * (prov.MAX_FILE + 1))
        self.assertEqual(self.anchors("see big.txt"), [])

    def test_no_repo_no_anchors(self):
        self.assertEqual(prov.anchors("tests/conftest.py", {"repo": None}), [])


class TestGit(Base):
    def test_normal_repo(self):
        g = prov.git_info(self.path("tests"))
        self.assertEqual((g["name"], g["branch"], g["commit"]), ("shop", "main", "a" * 40))
        self.assertEqual(g["root"], self.repo.replace("\\", "/"))

    def test_packed_refs(self):
        os.remove(self.path(".git", "refs", "heads", "main"))
        put(self.path(".git", "packed-refs"), "# pack-refs\n%s refs/heads/main\n" % ("b" * 40))
        self.assertEqual(prov.git_info(self.repo)["commit"], "b" * 40)

    def test_detached_head(self):
        put(self.path(".git", "HEAD"), "c" * 40 + "\n")
        g = prov.git_info(self.repo)
        self.assertEqual((g["branch"], g["commit"]), (None, "c" * 40))

    def test_a_worktree_with_a_gitdir_file(self):
        wt = os.path.join(self.tmp, "wt")
        gd = self.path(".git", "worktrees", "wt")
        put(os.path.join(wt, ".git"), "gitdir: %s\n" % gd.replace("\\", "/"))
        put(os.path.join(gd, "HEAD"), "ref: refs/heads/feature\n")
        put(os.path.join(gd, "commondir"), "../..\n")
        put(self.path(".git", "refs", "heads", "feature"), "d" * 40 + "\n")
        g = prov.git_info(wt)
        self.assertEqual((g["name"], g["branch"], g["commit"]), ("wt", "feature", "d" * 40))

    def test_not_a_repo(self):
        self.assertIsNone(prov.git_info(self.wiki))
        self.assertIsNone(prov.git_info(os.path.join(self.tmp, "missing", "deeper")))


class TestStatus(Base):
    def made(self, text):
        k = self.add("- " + text)
        return self.rec(k)

    def fact(self):
        return self.made("tests/conftest.py stops the run unless SHOP_ENV=test")

    def test_untouched_is_fresh(self):
        self.assertEqual(prov.status(self.fact()), "fresh")

    def test_touch_only_and_unrelated_edit_are_fresh(self):
        rec = self.fact()
        os.utime(self.path("tests", "conftest.py"), (1, 1))
        self.assertEqual(prov.status(rec), "fresh")  # sha1 same
        put(self.path("tests", "conftest.py"),
            "import os\n\nVALUE = 1\nif os.environ.get('SHOP_ENV') != 'test':\n    raise SystemExit('set SHOP_ENV=test')\n")
        self.assertEqual(prov.status(rec), "fresh")  # the symbol is still there

    def test_crlf_only_is_fresh(self):
        rec = self.fact()
        raw = prov._content(self.path("tests", "conftest.py")).replace(b"\n", b"\r\n")
        put(self.path("tests", "conftest.py"), raw)
        self.assertEqual(prov.status(rec), "fresh")

    def test_a_symbol_removed(self):
        rec = self.fact()
        put(self.path("tests", "conftest.py"), "print('nothing here')\n")
        c = prov.check(rec)
        self.assertEqual((c["status"], c["symbol"], c["path"]), ("symbol_missing", "SHOP_ENV", "tests/conftest.py"))

    def test_changed_when_it_had_no_symbols(self):
        rec = self.made("tests/conftest.py is where the fixtures are")
        self.assertEqual(rec["files"][0]["symbols"], [])
        put(self.path("tests", "conftest.py"), "print('other')\n")
        self.assertEqual(prov.status(rec), "changed")

    def test_deleted_and_renamed_are_gone(self):
        rec = self.fact()
        os.rename(self.path("tests", "conftest.py"), self.path("tests", "conf.py"))
        self.assertEqual(prov.status(rec), "gone")

    def test_a_branch_checkout_that_drops_the_symbol(self):
        rec = self.made("make check runs the linter")
        put(self.path("Makefile"), "test:\n\tpytest\n")
        c = prov.check(rec)
        self.assertEqual((c["status"], c["symbol"]), ("symbol_missing", "^check:"))

    def test_a_moved_repo_is_unknown(self):
        rec = self.fact()
        shutil.move(self.repo, self.repo + "-moved")
        self.assertEqual(prov.status(rec), "unknown")

    def test_a_line_without_files_and_an_imported_one_are_unknown(self):
        self.assertEqual(prov.status(self.made("Prices are integer cents")), "unknown")
        rec = dict(self.fact(), imported={"files": [{"path": "tests/conftest.py"}]})
        put(self.path("tests", "conftest.py"), "x\n")
        self.assertEqual(prov.status(rec), "unknown")

    def test_verify_first_lists_only_the_flagged_lines(self):
        self.fact()
        self.assertEqual(prov.verify_first(self.wiki), [])
        put(self.path("tests", "conftest.py"), "print(1)\n")
        (v,) = prov.verify_first(self.wiki)
        self.assertEqual((v["status"], v["symbol"], v["rel"]), ("symbol_missing", "SHOP_ENV", "memory.md"))

    def test_a_repo_shared_wiki_resolves_its_repo_on_another_machine(self):
        rec = self.fact()
        rec["repo"] = dict(rec["repo"], root=os.path.join(self.tmp, "elsewhere", "shop"))
        shared = os.path.join(self.repo, ".oke", "shared")
        os.makedirs(shared)
        self.assertEqual(prov.status(rec), "unknown")
        self.assertEqual(prov.status(rec, shared), "fresh")
        self.assertEqual(prov.resolve(rec, shared), self.repo.replace("\\", "/"))
        self.assertIsNone(prov.resolve(dict(rec, repo=dict(rec["repo"], name="other")), shared))


class TestSnapshot(Base):
    def snap(self):
        shared = os.path.join(self.tmp, "shared")
        if not os.path.isdir(shared):
            os.makedirs(shared)
        return wiki.snapshot(shared, self.wiki, "shop")

    def test_with_no_provenance_the_snapshot_is_what_it_always_was(self):
        shared = os.path.join(self.tmp, "shared")
        put(os.path.join(self.wiki, "memory.md"), "- run make check\n")
        put(os.path.join(self.wiki, "index.md"), "- release.md: when: before a release\n")
        put(os.path.join(shared, "user.md"), "- short answers\n")
        w, s = self.wiki.replace("\\", "/"), shared.replace("\\", "/")
        want = "\n".join([
            "## Memory snapshot",
            "OKe wrote this from the wikis when it gave this assignment; it stays as it is for this session. "
            "Open a page when its `when:` line fits: `<wiki>/pages/<page>` (read it with any file tool). "
            "Wikis: PM shop: %s, shared: %s." % (w, s), "",
            "### user.md (the user: preferences and corrections)\n- short answers\n",
            "### memory.md of PM shop\n- run make check\n",
            "### index.md of PM shop (pages in %s/pages/)\n- release.md: when: before a release\n" % w,
            "### memory.md of the shared wiki\nnone\n",
            "### index.md of the shared wiki (pages in %s/pages/)\nnone\n" % s])
        self.assertEqual(wiki.snapshot(shared, self.wiki, "shop"), want)
        # a record of an untouched file changes nothing either
        self.add("- tests/conftest.py stops the run unless SHOP_ENV=test")
        self.assertNotIn("verify first", self.snap())
        self.assertNotIn("A line marked", self.snap())

    def test_a_changed_entry_carries_the_mark_and_the_header_says_so_once(self):
        self.add("- tests/conftest.py stops the run unless SHOP_ENV=test")
        self.add("- Prices are integer cents")
        put(self.path("tests", "conftest.py"), "print(1)\n")
        text = self.snap()
        self.assertIn("- tests/conftest.py stops the run unless SHOP_ENV=test  [verify first: "
                      "tests/conftest.py no longer holds SHOP_ENV]", text)
        self.assertIn("- Prices are integer cents\n", text)
        self.assertEqual(text.count("[verify first: tests/"), 1)
        self.assertEqual(text.count("A line marked"), 1)
        self.assertIn("A line marked `[verify first", text)

    def test_changed_and_gone_marks_say_which(self):
        self.add("- tests/conftest.py is where the fixtures are")
        put(self.path("tests", "conftest.py"), "print('other')\n")
        self.assertRegex(self.snap(), r"\[verify first: tests/conftest.py changed since \d{4}-\d\d-\d\d\]")
        os.remove(self.path("tests", "conftest.py"))
        self.assertIn("[verify first: tests/conftest.py is gone]", self.snap())

    def test_flagged_page_lines_go_in_a_capped_block(self):
        for i in range(9):
            self.add("tests/conftest.py holds fixture number %d" % i, rel="pages/fx.md")
        put(self.path("tests", "conftest.py"), "print(1)\n")
        text = self.snap()
        block = text.split("### Verify first (their files changed since OKe learned them)\n", 1)[1]
        self.assertLessEqual(len(block.strip().splitlines()), 6)
        self.assertLessEqual(len(block), 800)
        self.assertIn("pages/fx.md: ", block)

    def test_an_unknown_line_is_not_marked(self):
        self.add("- tests/conftest.py stops the run unless SHOP_ENV=test")
        shutil.move(self.repo, self.repo + "-moved")
        self.assertNotIn("verify first", self.snap())

    def test_a_broken_sidecar_does_not_break_the_snapshot(self):
        put(os.path.join(self.wiki, ".meta.json"), "{ not json")
        self.assertIn("## Memory snapshot", self.snap())


class TestImported(Base):
    def test_a_bundle_row_is_cut_down_to_strings_and_short_lists(self):
        raw = {"source": "extract", "learned": "2026-01-01T00:00:00Z", "evidence": "bogus", "repo": {"name": "shop", "root": "/x", "commit": 5},
               "files": [{"path": "a.py", "symbols": ["A_B", 3]}, {"nope": 1}], "commands": ["make", 7], "extra": "x"}
        got = prov.imported(raw)
        self.assertEqual(got, {"source": "extract", "learned": "2026-01-01T00:00:00Z", "repo": {"name": "shop"},
                               "files": [{"path": "a.py", "symbols": ["A_B"]}], "commands": ["make"]})

    def test_attach_marks_the_line_imported_and_unchecked(self):
        put(os.path.join(self.wiki, "memory.md"), "- Run tests with make test\n")
        n = prov.attach(self.wiki, [("memory.md", "Run tests with make test", {"evidence": "user", "files": [{"path": "Makefile", "symbols": ["^test:"]}]}),
                                    ("memory.md", "a line that is not there", {})])
        self.assertEqual(n, 1)
        (rec,) = prov.lines(self.wiki).values()
        self.assertEqual((rec["source"], rec["checked"], rec["evidence"]), ("import", False, "user"))
        self.assertEqual(prov.status(rec), "unknown")
        self.assertNotIn("files", rec)

    def test_exported_rows_hold_no_machine_paths(self):
        k = self.add("- tests/conftest.py needs SHOP_ENV")
        out = prov.exported(self.rec(k))
        self.assertNotIn("root", out["repo"])
        self.assertEqual(out["files"], [{"path": "tests/conftest.py", "symbols": ["SHOP_ENV"]}])
        self.assertNotIn(self.tmp.replace("\\", "/"), json.dumps(out))


class TestMeta(Base):
    def test_the_usage_file_is_migrated_by_the_first_save(self):
        put(os.path.join(self.wiki, ".usage.json"), json.dumps({"a.md": {"created": 5, "uses": 2}}))
        self.assertEqual(wiki.load_usage(self.wiki)["a.md"]["uses"], 2)
        self.assertFalse(os.path.exists(os.path.join(self.wiki, ".meta.json")))
        usage = wiki.load_usage(self.wiki)
        usage["a.md"]["uses"] = 3
        wiki.save_usage(self.wiki, usage)
        self.assertTrue(os.path.exists(os.path.join(self.wiki, ".meta.json")))
        self.assertFalse(os.path.exists(os.path.join(self.wiki, ".usage.json")))
        self.assertEqual(wiki.load_usage(self.wiki)["a.md"]["uses"], 3)
        data = json.loads(wiki._read(os.path.join(self.wiki, ".meta.json")))
        self.assertEqual(sorted(data), ["lines", "pages", "version"])

    def test_an_unreadable_sidecar_is_empty_and_reported_and_rewritten(self):
        told = []
        self.addCleanup(setattr, wiki, "PROBLEM", None)
        wiki.PROBLEM = told.append
        put(os.path.join(self.wiki, ".meta.json"), "<<<<<<< HEAD\n{}\n=======\n")
        self.assertEqual(wiki.load_usage(self.wiki), {})
        self.assertEqual(prov.lines(self.wiki), {})
        self.assertTrue(told and ".meta.json" in told[0])
        self.add("- a fact written after it")
        json.loads(wiki._read(os.path.join(self.wiki, ".meta.json")))

    def test_deleting_the_sidecar_breaks_nothing(self):
        self.add("- one fact here")
        os.remove(os.path.join(self.wiki, ".meta.json"))
        self.assertEqual(prov.lines(self.wiki), {})
        self.assertEqual(wiki.status(self.wiki)["pages"], [])
        self.assertEqual(wiki._read(os.path.join(self.wiki, "memory.md")), "- one fact here\n")

    def test_a_usage_write_keeps_a_provenance_write_made_after_its_read(self):
        wiki.write(self.wiki, "tests.md", "when: x\n- one", "new", "t", "n")
        stale = wiki.load_usage(self.wiki)
        k = self.add("- a fact learned meanwhile")
        stale["tests.md"]["uses"] = 9
        wiki.save_usage(self.wiki, stale)
        self.assertIn(k, prov.lines(self.wiki))
        self.assertEqual(wiki.load_usage(self.wiki)["tests.md"]["uses"], 9)

    def test_meta_update_takes_the_lock_function_and_writes_only_changes(self):
        events = []

        class Lock(object):
            def __enter__(self):
                events.append("in")

            def __exit__(self, *a):
                events.append("out")
        self.addCleanup(setattr, wiki, "LOCK", None)
        wiki.LOCK = Lock
        wiki.meta_update(self.wiki, lambda m: None)
        self.assertEqual(events, ["in", "out"])
        self.assertFalse(os.path.exists(os.path.join(self.wiki, ".meta.json")))
        wiki.meta_update(self.wiki, lambda m: m["pages"].update(x={"created": 1}))
        self.assertTrue(os.path.exists(os.path.join(self.wiki, ".meta.json")))

    def test_the_sidecar_is_sorted_and_indented_for_a_shared_repo(self):
        self.add("- b fact here")
        self.add("- a fact here")
        text = wiki._read(os.path.join(self.wiki, ".meta.json"))
        self.assertIn('\n "lines": {', text)
        keys = [l.strip() for l in text.splitlines() if l.startswith('  "memory.md#')]
        self.assertEqual(keys, sorted(keys))


if __name__ == "__main__":
    unittest.main()
