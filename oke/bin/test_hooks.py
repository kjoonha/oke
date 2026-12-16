import io
import json
import os
import sys
import threading
import time

import core
import hooks
import inbox
import work
from worktestutil import WorkBase, row

QUESTIONS = [{"question": u"어떤 색?", "header": "Color", "multiSelect": False,
              "options": [{"label": "Blue", "description": "b"}, {"label": "Red", "description": "r"}]},
             {"question": "Which toppings?", "header": "Top", "multiSelect": True,
              "options": [{"label": "Cheese", "description": "c"}, {"label": "Ham", "description": "h"}]}]


class HookBase(WorkBase):
    def setUp(self):
        super(HookBase, self).setUp()
        self.config(ask_wait_seconds=2)
        self.root = self.path("wt")
        os.makedirs(self.root)

    def config(self, **values):
        with io.open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as f:
            json.dump(values, f)

    def session(self, name="alpha", level=2, orchestrator=True, live=True, **fields):
        with core.locked("work"):
            data = work.load_work()
            fields.setdefault("worktree", {"path": self.root, "branch": "oke/" + name})
            fields.setdefault("cwd", self.root)
            data["sessions"][name] = work.new_record(data, session="s-" + name, level=level, **fields)
            if orchestrator:
                data["orchestrator"] = {"name": "orch", "session": "s-o"}
            work.save_work(data)
        self.fake_agents([row("orch", "s-o")] if live else [])
        return {"OKE_WORK": name}

    def ask_input(self):
        return {"hook_event_name": "PreToolUse", "session_id": "s-alpha", "tool_name": "AskUserQuestion",
                "tool_input": {"questions": QUESTIONS}}

    def answer_later(self, name, answer, delay=0.3):
        """Answer the first open ask of `name` from another thread, as `oke answer` would."""
        def run():
            deadline = time.time() + 5
            while time.time() < deadline:
                asks = inbox.pending_asks(name)
                if asks:
                    inbox.answer_ask(name, asks[0]["id"], answer)
                    return
                time.sleep(0.05)
        t = threading.Thread(target=run)
        t.start()
        self.addCleanup(t.join)
        return t


class TestAsk(HookBase):
    def test_ask_passes_at_once_without_live_orchestrator(self):
        env = self.session(live=False)
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertLess(time.time() - start, 0.5)
        self.assertEqual(inbox.pending_asks("alpha"), [])
        self.assertEqual(inbox.take("orchestrator"), [])
        # an unregistered orchestrator passes at once too
        env = self.session(orchestrator=False)
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = None
            work.save_work(data)
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertLess(time.time() - start, 0.5)

    def test_ask_passes_at_level_1(self):
        env = self.session(level=1)
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertLess(time.time() - start, 0.5)
        self.assertEqual(inbox.take("orchestrator"), [])

    def test_ask_passes_outside_a_work_session(self):
        self.session()
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(dict(self.ask_input(), session_id="other"), {}))
        self.assertLess(time.time() - start, 0.5)

    def test_ask_answered_returns_updated_input(self):
        env = self.session()
        self.answer_later("alpha", {"answers": {u"어떤 색?": "Blue", "Which toppings?": ["Cheese", "Ham"]}})
        out = hooks.pre_tool_use(self.ask_input(), env)
        self.assertEqual(out, {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "allow",
            "updatedInput": {"questions": QUESTIONS,
                             "answers": {u"어떤 색?": "Blue", "Which toppings?": "Cheese, Ham"}}}})
        notes = inbox.take("orchestrator")
        self.assertEqual([n["kind"] for n in notes], ["question"])
        self.assertEqual(notes[0]["sender"], "alpha")
        self.assertTrue(notes[0]["ask"])
        self.assertIn(u"어떤 색?", notes[0]["text"])
        # the ask is closed: no ask or answer file is left
        self.assertEqual(os.listdir(inbox.asks_dir("alpha")), [])

    def test_ask_times_out_empty(self):
        self.config(ask_wait_seconds=0.5)
        env = self.session()
        start = time.time()
        self.assertIsNone(hooks.pre_tool_use(self.ask_input(), env))
        self.assertGreaterEqual(time.time() - start, 0.5)
        self.assertLess(time.time() - start, 2)
        self.assertEqual(os.listdir(inbox.asks_dir("alpha")), [])
        self.assertEqual(len(inbox.take("orchestrator")), 1)

    def test_cli_hook_reads_and_writes_utf8(self):
        env = self.session()
        os.environ.update(env)
        self.answer_later("alpha", {"answers": {u"어떤 색?": u"보라색"}})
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
        self.assertEqual(got["hookSpecificOutput"]["updatedInput"]["answers"], {u"어떤 색?": u"보라색"})

    def test_cli_hook_without_buffers(self):
        os.environ["OKE_WORK"] = "nobody"
        stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(self.ask_input()))
        try:
            self.cli("hook", "pre-tool-use")
        finally:
            sys.stdin = stdin
        self.assertEqual((self.code, self.out), (0, ""))


class TestPermission(HookBase):
    def perm_input(self, tool="Bash", **tool_input):
        return {"hook_event_name": "PermissionRequest", "session_id": "s-alpha", "tool_name": tool,
                "tool_input": tool_input or {"command": "git tag x"}}

    def test_permission_answered_allow_and_deny(self):
        env = self.session()
        self.answer_later("alpha", {"behavior": "allow"})
        self.assertEqual(hooks.permission_request(self.perm_input(), env), {"hookSpecificOutput": {
            "hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}})
        note = inbox.take("orchestrator")[0]
        self.assertEqual(note["kind"], "permission")
        self.assertIn("git tag x", note["text"])
        self.answer_later("alpha", {"behavior": "deny", "message": "not now"})
        self.assertEqual(hooks.permission_request(self.perm_input(), env), {"hookSpecificOutput": {
            "hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": "not now"}}})

    def test_permission_passes_ask_user_question_at_once(self):
        env = self.session()
        start = time.time()
        self.assertIsNone(hooks.permission_request(
            self.perm_input("AskUserQuestion", questions=QUESTIONS), env))
        self.assertLess(time.time() - start, 0.5)
        self.assertEqual(inbox.take("orchestrator"), [])

    def test_permission_passes_at_level_1(self):
        env = self.session(level=1)
        self.assertIsNone(hooks.permission_request(self.perm_input(), env))
        self.assertEqual(inbox.take("orchestrator"), [])

    def test_permission_outside_worktree_passes_to_human(self):
        env = self.session()
        outside = os.path.join(self.tmp, "elsewhere", "a.txt")
        start = time.time()
        self.assertIsNone(hooks.permission_request(self.perm_input("Edit", file_path=outside), env))
        self.assertLess(time.time() - start, 0.5)
        self.assertEqual(inbox.take("orchestrator"), [])
        # inside the worktree it is asked
        self.answer_later("alpha", {"behavior": "allow"})
        out = hooks.permission_request(self.perm_input("Edit", file_path=os.path.join(self.root, "a.txt")), env)
        self.assertEqual(out["hookSpecificOutput"]["decision"], {"behavior": "allow"})

    def test_permission_root_falls_back_to_cwd(self):
        env = self.session(worktree=None, cwd=self.root)
        outside = os.path.join(self.tmp, "a.txt")
        self.assertIsNone(hooks.permission_request(self.perm_input("Write", file_path=outside), env))
        self.assertEqual(inbox.take("orchestrator"), [])

    def test_outside_worktree_windows_paths(self):
        root = "C:\\Users\\me\\repo\\.worktrees\\alpha"
        nt = dict(windows=True)
        self.assertFalse(hooks.outside_worktree("Edit", {"file_path": "c:/users/ME/repo/.worktrees/alpha/a.py"},
                                                root, **nt))
        self.assertFalse(hooks.outside_worktree("Write", {"file_path": "/c/Users/me/repo/.worktrees/alpha/x/y"},
                                                root, **nt))
        self.assertFalse(hooks.outside_worktree("Read", {"file_path": root}, root, **nt))
        self.assertTrue(hooks.outside_worktree("Edit", {"file_path": "C:\\Users\\me\\repo\\a.py"}, root, **nt))
        # a sibling whose name starts with the root's is outside
        self.assertTrue(hooks.outside_worktree("Edit", {"file_path": root + "-other\\a.py"}, root, **nt))
        self.assertTrue(hooks.outside_worktree("NotebookEdit", {"notebook_path": "D:\\n.ipynb"}, root, **nt))
        self.assertTrue(hooks.outside_worktree("Read", {"file_path": "C:\\Users\\me\\repo\\..\\x"}, root, **nt))
        self.assertFalse(hooks.outside_worktree("Edit", {"file_path": "C:\\Users\\me\\repo\\.worktrees\\alpha\\..\\alpha\\b"},
                                                root, **nt))
        # relative paths resolve against the root; Bash and other tools are the orchestrator's call
        self.assertFalse(hooks.outside_worktree("Edit", {"file_path": "src\\a.py"}, root, **nt))
        self.assertTrue(hooks.outside_worktree("Edit", {"file_path": "..\\..\\a.py"}, root, **nt))
        self.assertFalse(hooks.outside_worktree("Bash", {"command": "rm -rf C:\\"}, root, **nt))
        self.assertFalse(hooks.outside_worktree("Edit", {}, root, **nt))
        # posix
        self.assertTrue(hooks.outside_worktree("Edit", {"file_path": "/home/Me/a"}, "/home/me", windows=False))
        self.assertFalse(hooks.outside_worktree("Edit", {"file_path": "/home/me/a"}, "/home/me", windows=False))


class TestStop(HookBase):
    def last(self, name="alpha"):
        with io.open(os.path.join(work.session_dir(name), "last.json"), encoding="utf-8") as f:
            return json.load(f)

    def stop_input(self, message=u"끝났습니다"):
        return {"hook_event_name": "Stop", "session_id": "s-alpha", "stop_hook_active": False,
                "last_assistant_message": message}

    def test_stop_writes_last_and_posts_at_level_2(self):
        env = self.session(level=2)
        self.assertIsNone(hooks.stop(self.stop_input(), env))
        last = self.last()
        self.assertEqual((last["kind"], last["message"]), ("turn-end", u"끝났습니다"))
        self.assertIsInstance(last["at"], float)
        notes = inbox.take("orchestrator")
        self.assertEqual([(n["kind"], n["sender"], n["text"]) for n in notes], [("turn-end", "alpha", u"끝났습니다")])

    def test_stop_posts_nothing_at_level_1(self):
        env = self.session(level=1)
        hooks.stop(self.stop_input(), env)
        self.assertEqual(self.last()["kind"], "turn-end")
        self.assertEqual(inbox.take("orchestrator"), [])

    def test_stop_posts_nothing_without_live_orchestrator(self):
        env = self.session(level=3, live=False)
        hooks.stop(self.stop_input(), env)
        self.assertEqual(self.last()["kind"], "turn-end")
        self.assertEqual(inbox.take("orchestrator"), [])

    def test_stop_ignores_plain_sessions(self):
        self.session()
        hooks.stop(dict(self.stop_input(), session_id="other"), {})
        self.assertFalse(os.path.exists(os.path.join(work.session_dir("alpha"), "last.json")))
        self.assertEqual(inbox.take("orchestrator"), [])

    def test_stop_failure_writes_error_and_posts(self):
        env = self.session(level=2)
        hooks.stop_failure({"hook_event_name": "StopFailure", "session_id": "s-alpha", "error": "rate_limit",
                            "error_details": "429 Too Many Requests"}, env)
        last = self.last()
        self.assertEqual(last["kind"], "error")
        self.assertIn("rate_limit", last["message"])
        notes = inbox.take("orchestrator")
        self.assertEqual([n["kind"] for n in notes], ["error"])
        self.assertIn("429", notes[0]["text"])

    def test_macro_check_flags_dirty_worktree(self):
        repo = self.git_repo("repo")
        env = self.session(level=1, worktree={"path": repo}, cwd=repo, macro_at=time.time(),
                           macro_delivered_at=time.time())
        self.assertIsNone(hooks.post_macro_check("alpha"))
        with io.open(os.path.join(repo, u"새.txt"), "w", encoding="utf-8") as f:
            f.write(u"x")
        warning = hooks.post_macro_check("alpha")
        self.assertIn(u"새.txt", warning)
        self.assertEqual(work.get_session(work.load_work(), "alpha")["warning"], warning)
        # the first Stop after the macro checks once and clears macro_at
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["alpha"].pop("warning")
            work.save_work(data)
        hooks.stop(self.stop_input(), env)
        record = work.get_session(work.load_work(), "alpha")
        self.assertIsNone(record.get("macro_at"))
        self.assertIsNone(record.get("macro_delivered_at"))
        self.assertIn(u"새.txt", record["warning"])
        with core.locked("work"):
            data = work.load_work()
            data["sessions"]["alpha"].pop("warning")
            work.save_work(data)
        hooks.stop(self.stop_input(), env)
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("warning"))
        # nothing was deleted
        self.assertTrue(os.path.exists(os.path.join(repo, u"새.txt")))


class TestMacroCheckTimeout(HookBase):
    def test_the_git_status_has_a_time_limit(self):
        repo = self.git_repo("repo")
        self.session(level=1, worktree={"path": repo}, cwd=repo)
        seen = []
        real = core.git

        def git(*args, **kw):
            seen.append(kw.get("timeout"))
            return core.TIMED_OUT, "", "git status did not answer in 1 s: OKe stopped it"
        core.git = git
        try:
            self.assertIsNone(hooks.post_macro_check("alpha"))
        finally:
            core.git = real
        self.assertEqual(seen, [hooks.MACRO_CHECK_TIMEOUT])
        self.assertLess(hooks.MACRO_CHECK_TIMEOUT, 120)
        self.assertIsNone(work.get_session(work.load_work(), "alpha").get("warning"))


class TestWaitInbox(HookBase):
    def test_wait_inbox_ignores_plain_sessions(self):
        self.session()
        self.config(inbox_wait_seconds=5)
        self.assertIsNone(hooks.wait_owner({"session_id": "other"}, {}))
        inbox.post("alpha", "say", "hi", "user")
        os.environ.pop("OKE_WORK", None)
        stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": "other"}))
        start = time.time()
        try:
            self.cli("hook", "wait-inbox")
        finally:
            sys.stdin = stdin
        self.assertLess(time.time() - start, 1)
        self.assertEqual((self.code, self.err), (0, ""))
        self.assertEqual(len(inbox.take("alpha")), 1)

    def test_wait_inbox_owner(self):
        self.session()
        self.assertEqual(hooks.wait_owner({"session_id": "s-alpha"}, {}), "alpha")
        self.assertEqual(hooks.wait_owner({}, {"OKE_WORK": "beta"}), "beta")
        self.assertEqual(hooks.wait_owner({"session_id": "s-o"}, {}), "orchestrator")

    def test_wait_inbox_delivers_like_inbox_wait(self):
        self.session()
        os.environ["OKE_WORK"] = "alpha"
        inbox.post("alpha", "say", u"커밋해", "user")
        stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": "s-alpha"}))
        try:
            self.cli("hook", "wait-inbox")
        finally:
            sys.stdin = stdin
        self.assertEqual(self.code, 2)
        self.assertIn(u"커밋해", self.err)


class TestHooksJson(HookBase):
    def test_hooks_json(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(hooks.__file__))), "hooks", "hooks.json")
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["modules"], ["./board.tsx"])
        h = data["hooks"]

        def cmds(event):
            return [x for group in h[event] for x in group["hooks"]]

        oke = 'sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" hook '
        for event in ("Stop", "SessionStart"):
            wake = [x for x in cmds(event) if x["command"] == oke + "wait-inbox"]
            self.assertEqual(len(wake), 1)
            self.assertTrue(wake[0]["asyncRewake"])
            self.assertEqual(wake[0]["timeout"], 86400)
        self.assertIn(oke + "stop", [x["command"] for x in cmds("Stop")])
        self.assertEqual(h["PreToolUse"][0]["matcher"], "AskUserQuestion")
        self.assertEqual(cmds("PreToolUse")[0]["command"], oke + "pre-tool-use")
        self.assertEqual(cmds("PreToolUse")[0]["timeout"], 360)
        self.assertEqual(cmds("PermissionRequest")[0]["command"], oke + "permission-request")
        self.assertEqual(cmds("PermissionRequest")[0]["timeout"], 360)
        self.assertEqual(cmds("StopFailure")[0]["command"], oke + "stop-failure")


if __name__ == "__main__":
    import unittest
    unittest.main()
