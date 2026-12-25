import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import adopt
import board
import core
import decisions
import guard
import held
import hooks
import launch
import watch
import work
from worktestutil import WorkBase, row

QUESTIONS = [{"question": u"Welche Farbe für Knöpfe?", "header": "Color", "multiSelect": False,
              "options": [{"label": "Blue", "description": "b"}, {"label": "Red", "description": "r"}]},
             {"question": "Which toppings?", "header": "Top", "multiSelect": True,
              "options": [{"label": "Cheese", "description": "c"}, {"label": "Ham", "description": "h"}]}]


class HookBase(WorkBase):
    def setUp(self):
        super(HookBase, self).setUp()
        self.config(ask_wait_seconds=3)
        self.root = self.path("wt")
        os.makedirs(self.root)

    def config(self, **values):
        with io.open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as f:
            json.dump(values, f)

    def session(self, name="alpha", answer=True, ship=False, watching=True, **fields):
        """A work session record, the orchestrator registered, and (`watching`) its watch's heartbeat fresh."""
        with core.locked("work"):
            data = work.load_work()
            fields.setdefault("worktree", {"path": self.root, "branch": "oke/" + name})
            fields.setdefault("cwd", self.root)
            data["sessions"][name] = work.new_record(data, session="s-" + name, answer=answer, ship=ship,
                                                     **fields)
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)
        if watching:
            watch.beat("s-o")
        return {"OKE_WORK": name}

    def ask_input(self):
        return {"hook_event_name": "PreToolUse", "session_id": "s-alpha", "tool_name": "AskUserQuestion",
                "tool_input": {"questions": QUESTIONS}}

    def later(self, fn, delay=0.3):
        def run():
            time.sleep(delay)
            fn()
        t = threading.Thread(target=run)
        t.start()
        self.addCleanup(t.join)

    def answer_later(self, name, answer, delay=0.3):
        """Answer the first held ask of `name` from another thread, as `oke answer` would."""
        def run():
            deadline = time.time() + 5
            while time.time() < deadline:
                asks = held.pending_asks(name)
                if asks:
                    held.answer_ask(name, asks[0]["id"], answer)
                    return
                time.sleep(0.05)
        self.later(run, delay)

    def quick(self, fn, *args):
        """fn(*args), which must not wait for ask_wait_seconds: far more than a busy computer takes without it."""
        self.config(ask_wait_seconds=30)
        start = time.time()
        out = fn(*args)
        self.assertLess(time.time() - start, 10)
        return out


class TestAsk(HookBase):
    def test_passes_with_every_switch_off(self):
        env = self.session(answer=False, ship=False)
        self.assertIsNone(self.quick(hooks.pre_tool_use, self.ask_input(), env))
        self.assertEqual(held.pending_asks("alpha"), [])

    def test_either_switch_holds(self):
        env = self.session(answer=False, ship=True)
        self.answer_later("alpha", {"answers": {u"Welche Farbe für Knöpfe?": "Red", "Which toppings?": "Ham"}})
        self.assertIsNotNone(hooks.pre_tool_use(self.ask_input(), env))

    def test_passes_without_a_watch(self):
        env = self.session(watching=False)
        self.assertIsNone(self.quick(hooks.pre_tool_use, self.ask_input(), env))
        self.assertEqual(held.pending_asks("alpha"), [])

    def test_passes_with_a_stale_heartbeat_or_another_orchestrators(self):
        env = self.session(watching=False)
        core.write_json_atomic(watch.heartbeat_path(), {"at": time.time() - watch.FRESH - 1, "session": "s-o"})
        self.assertIsNone(self.quick(hooks.pre_tool_use, self.ask_input(), env))
        watch.beat("s-other")  # a watch of a session that is no longer the orchestrator
        self.assertIsNone(self.quick(hooks.pre_tool_use, self.ask_input(), env))

    def test_passes_outside_a_work_session(self):
        self.session()
        self.assertIsNone(self.quick(hooks.pre_tool_use, dict(self.ask_input(), session_id="other"), {}))

    def test_answered_returns_updated_input(self):
        env = self.session()
        self.answer_later("alpha", {"answers": {u"Welche Farbe für Knöpfe?": "Blue", "Which toppings?": ["Cheese", "Ham"]}})
        out = hooks.pre_tool_use(self.ask_input(), env)
        self.assertEqual(out, {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "allow",
            "updatedInput": {"questions": QUESTIONS,
                             "answers": {u"Welche Farbe für Knöpfe?": "Blue", "Which toppings?": "Cheese, Ham"}}}})
        self.assertEqual(os.listdir(held.held_dir("alpha")), [])  # closed: nothing left

    def test_the_held_record_has_the_whole_question(self):
        env = self.session()
        seen = []

        def look():
            seen.extend(held.pending_asks("alpha"))
            held.answer_ask("alpha", seen[0]["id"], {"release": True})
        self.later(look, 0.5)
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertEqual(seen[0]["kind"], "question")
        self.assertEqual(seen[0]["payload"], {"questions": QUESTIONS})

    def test_release_shows_the_popup_at_once(self):
        self.config(ask_wait_seconds=30)
        env = self.session()
        self.answer_later("alpha", {"release": True})
        self.assertIsNone(self.quick(hooks.pre_tool_use, self.ask_input(), env))
        self.assertEqual(os.listdir(held.held_dir("alpha")), [])

    def test_a_switch_turned_off_while_held_releases(self):
        self.config(ask_wait_seconds=30)
        env = self.session(answer=True, ship=True)
        self.later(lambda: work.set_switch("alpha", "answer", False))
        self.later(lambda: work.set_switch("alpha", "ship", False), 0.4)
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertLess(time.time() - start, 3)
        self.assertEqual(held.pending_asks("alpha"), [])

    def test_an_ask_closed_by_someone_else_releases(self):
        # an ask judged gone (its process looked dead) can be answered by nobody: the popup shows at once
        self.config(ask_wait_seconds=30)
        env = self.session()

        def close():
            for a in held.pending_asks("alpha"):
                held.close_ask("alpha", a["id"])
        self.later(close)
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertLess(time.time() - start, 3)

    def test_a_heartbeat_gone_stale_while_held_releases(self):
        self.config(ask_wait_seconds=30)
        env = self.session()
        self.later(lambda: core.write_json_atomic(watch.heartbeat_path(),
                                                  {"at": time.time() - watch.FRESH - 1, "session": "s-o"}))
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertLess(time.time() - start, 3)

    def test_times_out(self):
        self.config(ask_wait_seconds=0.5)
        env = self.session()
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertGreaterEqual(time.time() - start, 0.5)
        self.assertLess(time.time() - start, 2)
        self.assertEqual(os.listdir(held.held_dir("alpha")), [])

    def test_the_wait_is_capped_at_300(self):
        self.config(ask_wait_seconds=100000)
        self.assertEqual(hooks.wait_seconds(), hooks.ASK_WAIT_MAX)
        self.assertEqual(hooks.ASK_WAIT_MAX, 300)

    def test_an_answer_written_as_the_wait_runs_out_is_used(self):
        env = self.session()
        real = held.close_ask

        def close(name, ask_id):
            held.answer_ask(name, ask_id, {"answers": {u"Welche Farbe für Knöpfe?": "Red", "Which toppings?": "Ham"}})
            return real(name, ask_id)
        self.config(ask_wait_seconds=0.2)
        held.close_ask = close
        try:
            out = hooks.pre_tool_use(self.ask_input(), env)
        finally:
            held.close_ask = real
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["answers"][u"Welche Farbe für Knöpfe?"], "Red")

    def test_a_work_file_broken_while_held_releases_and_keeps_a_late_answer(self):
        env = self.session()
        real = held.close_ask

        def close(name, ask_id):
            held.answer_ask(name, ask_id, {"answers": {u"Welche Farbe für Knöpfe?": "Red", "Which toppings?": "Ham"}})
            return real(name, ask_id)

        def spoil():
            with open(work.work_path(), "wb") as f:
                f.write(b"{")
        held.close_ask = close
        self.addCleanup(setattr, held, "close_ask", real)
        self.later(spoil)
        out = self.quick(hooks.pre_tool_use, self.ask_input(), env)
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["answers"][u"Welche Farbe für Knöpfe?"], "Red")

    def test_cli_hook_reads_and_writes_utf8(self):
        env = self.session()
        os.environ.update(env)
        self.answer_later("alpha", {"answers": {u"Welche Farbe für Knöpfe?": u"Grün, 緑"}})
        raw = json.dumps(self.ask_input(), ensure_ascii=False).encode("utf-8")
        stdin, stdout = sys.stdin, sys.stdout
        out = io.BytesIO()
        fake_in = io.TextIOWrapper(io.BytesIO(raw), encoding="cp949", errors="replace")
        fake_out = io.TextIOWrapper(out, encoding="cp949", errors="replace")
        sys.stdin, sys.stdout = fake_in, fake_out
        try:
            import cli
            code = cli.main(["hook", "pre-tool-use"])
            sys.stdout.flush()
        finally:
            sys.stdin, sys.stdout = stdin, stdout
        self.assertEqual(code, 0)
        got = json.loads(out.getvalue().decode("utf-8"))
        self.assertEqual(got["hookSpecificOutput"]["updatedInput"]["answers"], {u"Welche Farbe für Knöpfe?": u"Grün, 緑"})

    def test_cli_hook_without_buffers(self):
        os.environ["OKE_WORK"] = "nobody"
        stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(self.ask_input()))
        try:
            self.cli("hook", "pre-tool-use")
        finally:
            sys.stdin = stdin
        self.assertEqual((self.code, self.out), (0, ""))

    def test_a_broken_hook_lets_the_session_go_on(self):
        env = self.session()
        os.environ.update(env)
        real = hooks.pre_tool_use
        hooks.HANDLERS["pre-tool-use"] = lambda i, e: 1 / 0
        stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(self.ask_input()))
        try:
            self.cli("hook", "pre-tool-use")
        finally:
            sys.stdin = stdin
            hooks.HANDLERS["pre-tool-use"] = real
        self.assertEqual((self.code, self.out), (0, ""))
        self.assertIn("oke hook pre-tool-use", self.err)


class TestPermission(HookBase):
    def perm_input(self, tool="Bash", **tool_input):
        return {"hook_event_name": "PermissionRequest", "session_id": "s-alpha", "tool_name": tool,
                "tool_input": tool_input or {"command": "git tag x"}}

    def test_allow_and_deny(self):
        env = self.session()
        self.answer_later("alpha", {"behavior": "allow"})
        self.assertEqual(hooks.permission_request(self.perm_input(), env), {"hookSpecificOutput": {
            "hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}})
        self.answer_later("alpha", {"behavior": "deny", "message": "not now"})
        self.assertEqual(hooks.permission_request(self.perm_input(), env), {"hookSpecificOutput": {
            "hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": "not now"}}})

    def test_the_held_record_has_the_tool_and_its_input(self):
        env = self.session()
        seen = []

        def look():
            seen.extend(held.pending_asks("alpha"))
            held.answer_ask("alpha", seen[0]["id"], {"behavior": "allow"})
        self.later(look, 0.5)
        hooks.permission_request(self.perm_input(), env)
        self.assertEqual(seen[0]["kind"], "permission")
        self.assertEqual(seen[0]["payload"], {"tool_name": "Bash", "tool_input": {"command": "git tag x"}})

    def test_release(self):
        self.config(ask_wait_seconds=30)
        env = self.session()
        self.answer_later("alpha", {"release": True})
        self.assertIsNone(self.quick(hooks.permission_request, self.perm_input(), env))

    def test_ask_user_question_passes_at_once(self):
        env = self.session()
        self.assertIsNone(self.quick(hooks.permission_request, self.perm_input("AskUserQuestion", questions=QUESTIONS),
                                     env))
        self.assertEqual(held.pending_asks("alpha"), [])

    def test_passes_with_every_switch_off(self):
        env = self.session(answer=False)
        self.assertIsNone(self.quick(hooks.permission_request, self.perm_input(), env))

    def test_outside_worktree_passes_to_the_person(self):
        env = self.session()
        outside = os.path.join(self.tmp, "elsewhere", "a.txt")
        self.assertIsNone(self.quick(hooks.permission_request, self.perm_input("Edit", file_path=outside), env))
        self.assertEqual(held.pending_asks("alpha"), [])
        self.answer_later("alpha", {"behavior": "allow"})
        out = hooks.permission_request(self.perm_input("Edit", file_path=os.path.join(self.root, "a.txt")), env)
        self.assertEqual(out["hookSpecificOutput"]["decision"], {"behavior": "allow"})

    def folder_link(self, target, link):
        """A link to a folder: a junction on Windows (no right needed), else a symlink."""
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(target, link)
        else:
            os.symlink(target, link)
        self.addCleanup(os.rmdir if os.name == "nt" else os.remove, link)

    def elsewhere(self):
        """A folder outside the worktree, linked to from inside it as wt/link."""
        other = self.path("elsewhere")
        os.makedirs(os.path.join(other, "sub"))
        self.folder_link(other, os.path.join(self.root, "link"))
        return other

    def test_a_link_to_another_folder_passes_to_the_person(self):
        env = self.session()
        self.elsewhere()
        through = os.path.join(self.root, "link", "a.txt")
        self.assertIsNone(self.quick(hooks.permission_request, self.perm_input("Edit", file_path=through), env))
        self.assertEqual(held.pending_asks("alpha"), [])

    def test_a_path_through_a_link_is_judged_where_it_lands(self):
        self.elsewhere()
        for value in (os.path.join(self.root, "link", "new", "a.txt"), os.path.join("link", "a.txt")):
            self.assertTrue(guard.outside_worktree("Write", {"file_path": value}, self.root), value)
        self.assertTrue(guard.outside_worktree("NotebookEdit", {"notebook_path": os.path.join("link", "n.ipynb")},
                                               self.root))

    def test_a_link_whose_target_is_gone_is_still_outside(self):
        gone = self.path("gone")
        os.makedirs(gone)
        self.folder_link(gone, os.path.join(self.root, "dangling"))
        os.rmdir(gone)
        self.assertTrue(guard.outside_worktree("Write", {"file_path": os.path.join("dangling", "a.txt")}, self.root))

    def test_a_linked_file_is_outside(self):
        target = self.path("secret.txt")
        io.open(target, "w").close()
        try:
            os.symlink(target, os.path.join(self.root, "f.txt"))
        except OSError:
            self.skipTest("no right to make a file symlink")
        self.assertTrue(guard.outside_worktree("Edit", {"file_path": "f.txt"}, self.root))

    def test_a_link_whose_name_lower_would_change_is_still_outside(self):
        other = self.path("elsewhere")
        os.makedirs(other)
        name = u"\u212alink"  # KELVIN SIGN: str.lower() gives "k", which names no file on disk
        self.folder_link(other, os.path.join(self.root, name))
        self.assertTrue(guard.outside_worktree("Write", {"file_path": os.path.join(name, "a.txt")}, self.root))

    @unittest.skipIf(os.name == "nt", "a backslash separates folders on Windows")
    def test_a_link_with_a_backslash_in_its_name_is_still_outside(self):
        target = self.path("secret.txt")
        io.open(target, "w").close()
        os.symlink(target, os.path.join(self.root, "a\\b"))
        self.assertTrue(guard.outside_worktree("Edit", {"file_path": "a\\b"}, self.root))

    def test_links_that_stay_in_the_worktree_stay_inside(self):
        real = os.path.join(self.root, "real")
        os.makedirs(real)
        self.folder_link(real, os.path.join(self.root, "alias"))
        self.assertFalse(guard.outside_worktree("Edit", {"file_path": os.path.join("alias", "a.txt")}, self.root))
        self.folder_link(self.root, self.path("wt-link"))  # the worktree itself recorded by a linked name
        linked = self.path("wt-link")
        for value in (os.path.join(linked, "a.txt"), "a.txt"):
            self.assertFalse(guard.outside_worktree("Edit", {"file_path": value}, linked), value)

    @unittest.skipIf(os.name == "nt", "Windows drops `..` before it follows a link")
    def test_dot_dot_after_a_link_is_judged_where_it_lands(self):
        other = self.elsewhere()
        os.remove(os.path.join(self.root, "link"))
        os.symlink(os.path.join(other, "sub"), os.path.join(self.root, "link"))
        self.assertTrue(guard.outside_worktree("Write", {"file_path": "link/../a.txt"}, self.root))

    def test_root_falls_back_to_cwd(self):
        env = self.session(worktree=None, cwd=self.root)
        outside = os.path.join(self.tmp, "a.txt")
        self.assertIsNone(self.quick(hooks.permission_request, self.perm_input("Write", file_path=outside), env))

    def test_a_home_path_is_outside(self):
        self.assertTrue(guard.outside_worktree("Edit", {"file_path": "~/.bashrc"}, "/home/me/wt", windows=False))

    def test_outside_worktree_windows_paths(self):
        root = "C:\\Users\\me\\repo\\.worktrees\\alpha"
        nt = dict(windows=True)
        self.assertFalse(guard.outside_worktree("Edit", {"file_path": "c:/users/ME/repo/.worktrees/alpha/a.py"},
                                                root, **nt))
        self.assertFalse(guard.outside_worktree("Write", {"file_path": "/c/Users/me/repo/.worktrees/alpha/x/y"},
                                                root, **nt))
        self.assertFalse(guard.outside_worktree("Read", {"file_path": root}, root, **nt))
        self.assertTrue(guard.outside_worktree("Edit", {"file_path": "C:\\Users\\me\\repo\\a.py"}, root, **nt))
        self.assertTrue(guard.outside_worktree("Edit", {"file_path": root + "-other\\a.py"}, root, **nt))
        self.assertTrue(guard.outside_worktree("NotebookEdit", {"notebook_path": "D:\\n.ipynb"}, root, **nt))
        self.assertTrue(guard.outside_worktree("Read", {"file_path": "C:\\Users\\me\\repo\\..\\x"}, root, **nt))
        self.assertFalse(guard.outside_worktree("Edit", {"file_path": "C:\\Users\\me\\repo\\.worktrees\\alpha\\..\\alpha\\b"},
                                                root, **nt))
        self.assertFalse(guard.outside_worktree("Edit", {"file_path": "src\\a.py"}, root, **nt))
        self.assertTrue(guard.outside_worktree("Edit", {"file_path": "..\\..\\a.py"}, root, **nt))
        self.assertFalse(guard.outside_worktree("Bash", {"command": "rm -rf C:\\"}, root, **nt))
        self.assertFalse(guard.outside_worktree("Edit", {}, root, **nt))
        self.assertTrue(guard.outside_worktree("Edit", {"file_path": "/home/Me/a"}, "/home/me", windows=False))
        self.assertFalse(guard.outside_worktree("Edit", {"file_path": "/home/me/a"}, "/home/me", windows=False))


class TestClear(WorkBase):
    """/clear: SessionEnd keeps the old id by process, SessionStart moves the record to the new one."""

    def setUp(self):
        super(TestClear, self).setUp()
        self.conf = self.path("claude-config")
        os.makedirs(self.conf)
        os.environ["CLAUDE_CONFIG_DIR"] = self.conf
        self.repo = self.git_repo("repo")

    def end(self, sid, pid="4242", home=None):
        """bin/clear-end as Claude Code runs it on /clear."""
        env = dict(os.environ, OKE_HOME=home or self.home)
        env.pop("CLAUDE_PID", None)
        if pid is not None:
            env["CLAUDE_PID"] = pid
        script = os.path.join(os.path.dirname(os.path.abspath(hooks.__file__)), "clear-end")
        data = json.dumps({"hook_event_name": "SessionEnd", "reason": "clear", "session_id": sid,
                           "cwd": u"C:\\Übung"}, ensure_ascii=False).encode("utf-8")
        got = subprocess.run([shutil.which("sh"), script], input=data, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
        self.assertEqual((got.returncode, got.stdout, got.stderr), (0, b"", b""))

    def start(self, sid, pid="4242", source="clear", **env):
        if pid is not None:
            env["CLAUDE_PID"] = pid
        return hooks.session_start({"hook_event_name": "SessionStart", "source": source, "session_id": sid}, env)

    def clear(self, old, new, **env):
        self.end(old)
        return self.start(new, **env)

    def told(self, out):
        return ((out or {}).get("hookSpecificOutput") or {}).get("additionalContext")

    def test_the_session_is_told_again_whom_the_orchestrator_speaks_for(self):
        self.put("a", "one", adopted=True, cwd=self.repo)
        self.put("w1", "s-w1", worktree={"path": self.path("tree")}, cwd=self.repo)
        for name, old, where, env in (("a", "one", self.repo, {}), ("w1", "s-w1", self.path("tree"), {"OKE_WORK": "w1"})):
            out = self.clear(old, "new-" + name, **env)
            self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
            for part in (work.ORCHESTRATOR_NAME, "work session %s" % name, where, "come first"):
                self.assertIn(part, self.told(out))
        self.assertIn("work session a", self.told(self.clear("new-a", "newer")))  # and after the next /clear

    def test_nobody_else_is_told(self):
        self.put("a", "s-a")
        self.put("w1", "s-w1")
        self.assertIsNone(self.told(self.clear("s-nobody", "x1")))
        self.assertIsNone(self.told(self.start("s-a", source="resume")))
        adopt.release_session("w1")
        self.assertIsNone(self.told(self.clear("s-w1", "x3", OKE_WORK="w1")))

    def test_the_orchestrator_stays_one_and_is_told(self):
        self.put("a", "s-a", answer=True)
        watch.beat("s-o")
        out = self.clear("s-o", "o2")
        self.assertIn("oke:orchestrate", self.told(out))
        data = work.load_work()
        self.assertEqual((data["orchestrator"]["session"], data["orchestrator"]["cleared"]), ("o2", ["s-o"]))
        self.assertEqual(self.ids(), {"a": "s-a"})
        self.assertTrue(watch.watching())  # the watch has yet to take the new id: no popup is let go meanwhile
        self.clear("o2", "o3")
        self.assertEqual(work.orchestrator_ids(work.load_work()), ["o3", "s-o", "o2"])
        work.orchestrate({"CLAUDE_CODE_SESSION_ID": "o3"})  # the skill again: the watch can still follow
        self.assertEqual(work.orchestrator_ids(work.load_work()), ["o3", "s-o", "o2"])
        work.orchestrate({"CLAUDE_CODE_SESSION_ID": "other"})
        self.assertEqual(work.orchestrator_ids(work.load_work()), ["other"])
        self.assertIsNone(self.told(self.clear("o3", "o4")))

    def test_wrong_settings_are_still_told_beside_it(self):
        self.put("a", "one", adopted=True)
        with mock.patch.object(hooks.config, "problems", lambda: ["bad setting"]):
            out = self.clear("one", "two")
        self.assertEqual(out["systemMessage"], "bad setting")
        self.assertIn("work session a", self.told(out))

    def put(self, name, sid, **fields):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, session=sid, agent=name, **fields)
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)

    def ids(self):
        return dict((n, r["session"]) for n, r in work.load_work()["sessions"].items())

    def kept(self):
        folder = os.path.join(self.home, "clear")
        return os.listdir(folder) if os.path.isdir(folder) else []

    def test_an_adopted_session_keeps_its_band_and_record(self):
        adopt.adopt("a", None, {"CLAUDE_CODE_SESSION_ID": "old"}, self.repo)
        self.clear("old", "new")
        self.assertEqual(work.caller({}, {"session_id": "new"}), ("work", "a"))
        self.assertEqual((board.band("new")["name"], board.band("new")["adopted"]), ("a", True))
        self.assertEqual(self.kept(), [])

    def test_twice(self):
        self.put("a", "one", adopted=True)
        self.clear("one", "two")
        self.clear("two", "three")
        self.assertEqual(self.ids(), {"a": "three"})
        self.assertEqual(work.released_sessions("a"), ["one", "two"])

    def test_released_and_adopted_under_another_name(self):
        self.put("w1", "old")
        adopt.release_session("w1")
        env = {"CLAUDE_CODE_SESSION_ID": "old", "OKE_WORK": "w1"}
        adopt.adopt("b", None, env, self.repo)
        self.put("w1", "other")  # the old name, now another session's
        self.clear("old", "new", OKE_WORK="w1")
        self.assertEqual(work.caller({"OKE_WORK": "w1"}, {"session_id": "new"}), ("work", "b"))
        os.environ["OKE_WORK"] = "w1"
        self.assertEqual(board.band("new")["name"], "b")
        self.assertEqual(self.ids(), {"w1": "other", "b": "new"})

    def test_what_is_not_a_work_session_changes_nothing(self):
        self.put("a", "s-a")
        self.clear("s-nobody", "new")
        self.assertEqual(self.ids(), {"a": "s-a"})
        self.assertEqual(work.load_work()["orchestrator"]["session"], "s-o")
        self.assertEqual(self.kept(), [])

    def test_only_a_clear_moves_a_record(self):
        self.put("a", "old")
        self.end("old")
        for source in ("resume", "startup"):
            self.start("new", source=source)
        self.assertEqual(self.ids(), {"a": "old"})

    def test_another_process_does_not_take_it(self):
        self.put("a", "old")
        self.end("old", pid="1")
        self.start("new", pid="2")
        self.assertEqual(self.ids(), {"a": "old"})

    def test_a_stale_or_broken_file_is_ignored(self):
        self.put("a", "old")
        self.end("old")
        kept = os.path.join(self.home, "clear", "4242")
        os.utime(kept, (time.time() - 120, time.time() - 120))
        self.start("new")
        self.assertEqual((self.ids(), self.kept()), ({"a": "old"}, []))
        with io.open(kept, "w") as f:
            f.write(u'{"session_')
        self.start("new")
        self.assertEqual((self.ids(), self.kept()), ({"a": "old"}, []))

    def test_without_a_process_id_nothing_happens(self):
        self.put("a", "old")
        self.end("old", pid=None)
        self.assertEqual(self.kept(), [])
        for pid in (None, "../x"):
            self.start("new", pid=pid)
        self.assertEqual(self.ids(), {"a": "old"})

    def test_no_oke_home_is_not_made(self):
        home = self.path("no home")
        self.end("old", home=home)
        self.assertFalse(os.path.exists(home))

    def test_a_home_with_spaces(self):
        home = self.path("a home")
        os.makedirs(home)
        self.end("old", home=home)
        self.assertEqual(os.listdir(os.path.join(home, "clear")), ["4242"])

    def test_decisions_still_reads_what_was_said_before(self):
        self.put("a", "old", adopted=True)
        folder = os.path.join(self.conf, "projects", "x")
        os.makedirs(folder)
        with io.open(os.path.join(folder, "old.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": "2026-12-23T01:00:00Z",
                                "origin": {"kind": "peer", "name": work.ORCHESTRATOR_NAME},
                                "message": {"role": "user", "content": u"Go with A."}}) + u"\n")
        before = [e["text"] for e in decisions.all_entries()]
        self.assertEqual(len(before), 1)
        self.clear("old", "new")
        self.assertEqual([e["text"] for e in decisions.all_entries()], before)

    def test_a_request_that_had_reached_the_session_stays_delivered(self):
        folder = os.path.join(self.conf, "projects", "x")
        os.makedirs(folder)
        with io.open(os.path.join(folder, "s-got.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "origin": {"kind": "human"},
                                "message": {"role": "user", "content": u"do it"}}) + u"\n")
        self.put("got", "s-got", undelivered=True)
        self.put("none", "s-none", undelivered=True)
        self.clear("s-got", "new-got")
        self.clear("s-none", "new-none")
        sessions = work.load_work()["sessions"]
        self.assertFalse(watch.pending(sessions["got"]))
        self.assertTrue(watch.pending(sessions["none"]))


    def test_an_adopted_background_session_still_attaches_and_closes(self):
        # OKe did not name it: it is found by its session id alone, which /clear changes
        self.put("a", "old", adopted=True, runtime="bg")
        self.fake_agents([row("not-oke-s-name", "new", kind="background", status="idle")])
        with self.assertRaisesRegex(work.WorkError, "a is not running"):
            launch.attach("a")
        self.clear("old", "new")
        self.assertEqual(launch.attach("a"), "claude attach id-new")
        self.assertEqual(launch.close("a"), "closed a.")


    def test_resuming_the_cleared_conversation_is_still_the_started_session(self):
        self.put("w1", "old")
        self.clear("old", "new", OKE_WORK="w1")
        self.assertEqual(work.caller({"OKE_WORK": "w1"}, {"session_id": "old"}), ("work", "w1"))
        self.assertTrue(work.still_started(work.load_work(), "w1", "old"))
        adopt.release_session("w1")  # released: neither conversation is w1's any more
        self.put("w1", "other")
        for sid in ("old", "new"):
            self.assertEqual(work.caller({"OKE_WORK": "w1"}, {"session_id": sid}), (None, None))

    def test_a_released_session_stays_released(self):
        self.put("w1", "old")
        adopt.release_session("w1")
        self.clear("old", "new", OKE_WORK="w1")
        self.clear("new", "newer", OKE_WORK="w1")
        self.put("w1", "other")  # the old name, now another session's
        self.assertEqual(work.caller({"OKE_WORK": "w1"}, {"session_id": "newer"}), (None, None))
        self.assertEqual(self.ids(), {"w1": "other"})

    def test_a_busy_lock_is_said_and_the_settings_still_told(self):
        def busy(*args):
            raise core.LockError("work")
        self.addCleanup(setattr, work, "carry_clear", work.carry_clear)
        work.carry_clear = busy
        with io.open(os.path.join(self.home, "config.json"), "w") as f:
            f.write(u"{")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = hooks.session_start({"source": "clear", "session_id": "new"}, {"CLAUDE_PID": "1"})
        self.assertIn("not carried", err.getvalue())
        self.assertTrue(got["systemMessage"])

    def test_without_oke_home_the_home_is_the_one_python_takes(self):
        unix, windows = self.path("unix"), self.path("windows")
        for folder in (unix, windows):
            os.makedirs(os.path.join(folder, ".oke"))
        script = os.path.join(os.path.dirname(os.path.abspath(hooks.__file__)), "clear-end")
        for system, home, pid in (("", unix, "1"), ("Windows_NT", windows, "2")):
            env = dict(os.environ, HOME=unix, USERPROFILE=windows, OS=system, CLAUDE_PID=pid)
            env.pop("OKE_HOME")
            subprocess.run([shutil.which("sh"), script], input=b"{}", env=env, check=True)
            self.assertEqual(os.listdir(os.path.join(home, ".oke", "clear")), [pid])


class TestHooksJson(unittest.TestCase):
    def test_the_watch_starts_with_the_orchestrate_skill(self):
        # a plugin skill's trigger is its qualified name (seen live: the bare `orchestrate` never fires)
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(hooks.__file__))), ".claude-plugin",
                            "plugin.json")
        with io.open(path, encoding="utf-8") as f:
            [monitor] = json.load(f)["experimental"]["monitors"]
        self.assertEqual(monitor["when"], "on-skill-invoke:oke:orchestrate")
        self.assertEqual(monitor["command"], 'sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" watch')

    def test_the_hooks(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(hooks.__file__))), "hooks", "hooks.json")
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["modules"], ["./board.tsx"])
        h = data["hooks"]
        self.assertEqual(sorted(h), ["PermissionRequest", "PreToolUse", "SessionEnd", "SessionStart"])
        oke = 'sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" hook '
        [start] = h["SessionStart"]
        self.assertEqual((start["matcher"], start["hooks"][0]["command"]), ("startup|resume|clear", oke + "session-start"))
        [end] = h["SessionEnd"]  # no Python: Claude Code gives these hooks 1.5 s in all
        self.assertEqual((end["matcher"], [x["command"] for x in end["hooks"]]),
                         ("clear", ['sh "${CLAUDE_PLUGIN_ROOT}/bin/clear-end"']))
        self.assertEqual(h["PreToolUse"][0]["matcher"], "AskUserQuestion")
        for event, word in (("PreToolUse", "pre-tool-use"), ("PermissionRequest", "permission-request")):
            [cmd] = [x for group in h[event] for x in group["hooks"]]
            self.assertEqual(cmd["command"], oke + word)
            # the longest hold ends well before Claude Code kills the hook, and an ask outliving that kill is stale
            self.assertGreaterEqual(cmd["timeout"], hooks.ASK_WAIT_MAX + 30)
            self.assertEqual(cmd["timeout"], held.ASK_STALE)
            self.assertEqual(sorted(cmd), ["command", "timeout", "type"])
        self.assertEqual(hooks.EVENTS, ("pre-tool-use", "permission-request", "session-start"))


if __name__ == "__main__":
    unittest.main()
