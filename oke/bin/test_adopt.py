import io
import json
import os
import subprocess
import time
import unittest
from unittest import mock

import adopt
import core
import diff
import launch
import work
from worktestutil import WorkBase, row


class AdoptBase(WorkBase):
    def setUp(self):
        super(AdoptBase, self).setUp()
        self.conf = self.path("claude-config")
        os.makedirs(self.conf)
        os.environ["CLAUDE_CONFIG_DIR"] = self.conf
        self.repo = self.git_repo("repo")
        self.env = {"CLAUDE_CODE_SESSION_ID": "sid-a"}

    def adopt(self, name="a", note=None, env=None, cwd=None):
        return adopt.adopt(name, note, self.env if env is None else env, cwd or self.repo)

    def record(self, name="a"):
        return work.load_work()["sessions"][name]

    def transcript(self, sid, entries):
        folder = os.path.join(self.conf, "projects", "x")
        os.makedirs(folder, exist_ok=True)
        with io.open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e) + u"\n")

    def human(self, text):
        return {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}}

    def request_md(self, name="a"):
        with io.open(os.path.join(work.session_dir(name), "request.md"), encoding="utf-8") as f:
            return f.read()

    def put(self, name, **fields):
        data = work.load_work()
        data["sessions"][name] = work.new_record(data, agent=name, **fields)
        work.save_work(data)

class AdoptTest(AdoptBase):
    def test_records_the_calling_session(self):
        got = self.adopt("a", "merge it")
        top = launch.git_top(self.repo)
        self.assertEqual(got, {"name": "a", "boundary": top, "inbound": None, "replaced": False})
        r = self.record()
        self.assertTrue(r["adopted"])
        self.assertEqual((r["session"], r["agent"], r["request"]), ("sid-a", "a", "merge it"))
        self.assertEqual((r["path"], r["cwd"], r["repo"], r["worktree"]), (top, top, top, None))
        # where its diff begins: HEAD now, with no transcript to say when it began
        self.assertEqual(r["start_commit"], subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo).decode().strip())
        self.assertEqual(r["runtime"], "interactive")
        self.assertFalse(r.get("pane"))
        self.assertTrue(r["started"])
        self.assertEqual((r["answer"], r["ship"]), (False, False))
        self.assertTrue(os.path.isfile(os.path.join(work.session_dir("a"), "request.md")))

    def test_no_note_and_not_a_repo(self):
        folder = self.path("plain")
        os.makedirs(folder)
        got = self.adopt("a", cwd=folder)
        self.assertEqual(got["boundary"], os.path.abspath(folder))
        r = self.record()
        self.assertEqual((r["request"], r["repo"], r["path"]), ("(adopted)", None, os.path.abspath(folder)))
        self.assertFalse(r.get("start_commit"))

    def test_herdr_pane(self):
        got = self.adopt(env=dict(self.env, HERDR_ENV="1", HERDR_PANE_ID="p1"))
        self.assertEqual((self.record()["runtime"], self.record()["pane"]), ("herdr", "p1"))
        self.adopt("b", env={"CLAUDE_CODE_SESSION_ID": "sid-b", "HERDR_PANE_ID": "p2"})
        self.assertEqual(self.record("b")["runtime"], "herdr")

    def background(self, sid="sid-a", name="started-as", **extra):
        """The `claude agents` row of a `claude --bg` session."""
        return row(name, sid, kind="background", id="b1", status="idle", **extra)

    def calls(self):
        with io.open(os.path.join(self.claude_dir, "calls.log"), encoding="utf-8") as f:
            return [json.loads(line)["argv"] for line in f]

    def test_a_background_session_is_recorded_as_one(self):
        self.fake_agents([self.background()])
        # the HERDR_* of the terminal `claude --bg` was typed in come along: that pane is not the session's
        self.adopt(env=dict(self.env, HERDR_ENV="1", HERDR_PANE_ID="p1"))
        self.assertEqual(self.record()["runtime"], "bg")
        self.assertFalse(self.record().get("pane"))

    def test_an_interactive_row_is_the_persons_own_terminal(self):
        self.fake_agents([row("a", "sid-a", state=None, kind="interactive", status="idle")])
        self.adopt()
        self.assertEqual(self.record()["runtime"], "interactive")

    def test_a_stopped_background_row_does_not_make_a_resumed_session_one(self):
        self.fake_agents([row("a", "sid-a", state="stopped", kind="background"),
                          row("a", "sid-a", state=None, kind="interactive", status="idle")])
        self.adopt()
        self.assertEqual(self.record()["runtime"], "interactive")

    def test_refuses_when_it_cannot_tell_whether_it_runs_in_the_background(self):
        self.adopt()
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        with self.assertRaises(work.WorkError) as c:
            self.adopt()  # again: nothing else looks at the running sessions
        self.assertIn("try again", str(c.exception))

    def test_a_released_background_session_adopted_again_attaches_and_closes(self):
        self.put("w1", session="sid-a", runtime="bg")
        adopt.release_session("w1")
        self.fake_agents([self.background(name="w1")])
        self.adopt("w1", env=dict(self.env, OKE_WORK="w1"))
        self.assertEqual(self.cli("attach", "w1"), 0, self.err)
        self.assertEqual(self.out, "claude attach b1\n")
        self.assertEqual(self.cli("close", "w1"), 0, self.err)
        self.assertEqual(self.out, "closed w1.\n")
        self.assertEqual([c for c in self.calls() if c[0] != "agents"], [["stop", "b1"], ["rm", "b1"]])

    def test_look_at_an_adopted_background_session_says_how_to_attach(self):
        self.fake_agents([self.background()])  # its name is not the record's until the mod renames it
        self.adopt()
        self.assertEqual(self.cli("look", "a"), 0, self.err)
        self.assertIn("claude attach b1\n", self.out)

    def test_close_never_stops_another_session_with_an_adopted_name(self):
        self.fake_agents([self.background()])
        self.adopt()
        self.fake_agents([self.background("sid-other", name="a")])
        self.assertEqual(self.cli("close", "a"), 0, self.err)
        self.assertEqual(self.out, "a is not running: nothing was closed.\n")
        self.assertEqual(self.cli("attach", "a"), 1)
        self.assertEqual([c for c in self.calls() if c[0] != "agents"], [])

    def test_request_md_holds_note_then_typed(self):
        self.transcript("sid-a", [self.human("m1"), self.human("m2")])
        self.adopt("a", "merge it")
        text = self.request_md()
        self.assertEqual(text, adopt.request_text("merge it", ["m1", "m2"]))
        self.assertTrue(text.startswith("(OKe) What I said when I handed this session over:\n\nmerge it"))
        self.assertIn("(OKe) What I said when I handed this session over:", text)
        self.assertIn("(OKe) What I typed in this session before handing it over, oldest first:", text)
        self.assertIn("m1\n\n---\n\nm2", text)

    def test_request_text_without_note(self):
        text = adopt.request_text(None, ["x"])
        self.assertTrue(text.startswith("(OKe) What I typed"))
        self.assertNotIn("What I said", text)

    def test_no_transcript(self):
        self.adopt("a", "go")
        self.assertTrue(self.request_md().endswith("(nothing typed yet)"))

    def test_needs_a_session_id(self):
        with self.assertRaises(work.WorkError) as c:
            self.adopt(env={})
        self.assertEqual(str(c.exception), "run /oke:adopt inside the Claude Code session to hand over")

    def test_refuses_a_work_session(self):
        self.put("w1", session="sid-a")  # as `oke start` records it
        with self.assertRaises(work.WorkError) as c:
            self.adopt(env=dict(self.env, OKE_WORK="w1"))
        self.assertIn("already is the work session w1", str(c.exception))

    def test_refuses_a_work_session_after_clear(self):
        self.put("w1", session="sid-a")
        with self.assertRaises(work.WorkError) as c:
            self.adopt(env={"CLAUDE_CODE_SESSION_ID": "sid-after-clear", "OKE_WORK": "w1"})
        self.assertIn("already is the work session w1", str(c.exception))

    def released_start(self):
        """A session `oke start` made as w1, then released: it keeps OKE_WORK for as long as it runs."""
        self.put("w1", session="sid-a")
        adopt.release_session("w1")
        return dict(self.env, OKE_WORK="w1")

    def test_adopts_a_released_work_session_again(self):
        env = self.released_start()
        self.adopt("w1", env=env)
        self.assertEqual((self.record("w1")["session"], self.record("w1")["adopted"]), ("sid-a", True))
        self.adopt("w1", "more", env=env)  # and once more, as any adopted session may
        self.assertEqual(self.record("w1")["request"], "more")

    def test_a_released_work_session_adopted_under_another_name_is_known_by_it(self):
        env = self.released_start()
        self.adopt("b", env=env)
        self.assertEqual(work.caller(env, {"session_id": "sid-a"}), ("work", "b"))

    def test_a_released_work_session_whose_name_was_started_anew(self):
        env = self.released_start()
        self.put("w1", session="sid-new")
        self.adopt("b", env=env)
        self.assertEqual(self.record("b")["session"], "sid-a")

    def test_refuses_the_orchestrator(self):
        work.orchestrate({"CLAUDE_CODE_SESSION_ID": "sid-a"})
        with self.assertRaises(work.WorkError) as c:
            self.adopt()
        self.assertIn("orchestrator cannot be adopted", str(c.exception))

    def test_bad_name(self):
        with self.assertRaises(work.WorkError) as c:
            self.adopt("Bad Name")
        self.assertIn("lower-case letters, digits and dashes", str(c.exception))

    def test_already_adopted_under_another_name(self):
        self.adopt("a")
        with self.assertRaises(work.WorkError) as c:
            self.adopt("b")
        self.assertEqual(str(c.exception), "this session is already adopted as a")

    def test_again_under_the_same_name_keeps_switches(self):
        self.adopt("a", "one")
        began = self.record()["start_commit"]
        self.assertTrue(began)
        work.set_switch("a", "answer", True)
        self.git(self.repo, "commit", "-q", "--allow-empty", "-m", "its work")
        got = self.adopt("a", "two")
        self.assertFalse(got["replaced"])
        r = self.record()
        self.assertEqual((r["request"], r["answer"]), ("two", True))
        self.assertEqual(r["start_commit"], began)  # its diff still begins where it was first adopted
        self.assertIn("two", self.request_md())

    def test_replaces_a_stopped_adopted_record(self):
        self.put("a", adopted=True, session="sid-old", request="old")
        got = self.adopt("a", "new")
        self.assertTrue(got["replaced"])
        r = self.record()
        self.assertEqual((r["session"], r["request"], r["adopted"]), ("sid-a", "new", True))

    def test_adopting_a_name_again_keeps_the_earlier_session_id(self):
        self.put("a", adopted=True, session="sid-old", request="old")
        self.adopt("a", "new")
        self.assertEqual(work.released_sessions("a"), ["sid-old"])
        self.adopt("a", "newer")  # the same session again: nothing to keep
        self.assertEqual(work.released_sessions("a"), ["sid-old"])

    def test_refuses_a_running_adopted_record(self):
        self.put("a", adopted=True, session="sid-old", request="old")
        self.fake_agents([row("a", "sid-old")])
        with self.assertRaises(work.WorkError) as c:
            self.adopt("a")
        self.assertIn("the name a is taken", str(c.exception))
        self.assertEqual(self.record()["session"], "sid-old")

    def test_refuses_a_started_record(self):
        self.put("a", session="sid-old", request="old")
        with self.assertRaises(work.WorkError) as c:
            self.adopt("a")
        self.assertIn("the name a is taken", str(c.exception))
        self.assertEqual(self.record()["session"], "sid-old")

    def test_look_error_says_try_again(self):
        self.put("a", adopted=True, session="sid-old")
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-claude-binary-x"])
        with self.assertRaises(work.WorkError) as c:
            self.adopt("a")
        self.assertIn("try again", str(c.exception))
        self.assertEqual(self.record()["session"], "sid-old")

    def test_refuses_a_live_session_of_that_name(self):
        self.fake_agents([row("a", "sid-other")])
        with self.assertRaises(work.WorkError) as c:
            self.adopt("a")
        self.assertIn("the name a is taken", str(c.exception))
        self.assertNotIn("a", work.load_work()["sessions"])

    def test_own_live_row_is_not_a_clash(self):
        self.fake_agents([row("a", "sid-a")])
        self.adopt("a")
        self.assertEqual(self.record()["session"], "sid-a")

    def test_inbound(self):
        self.assertIsNone(self.adopt("a")["inbound"])
        core.write_json_atomic(os.path.join(self.conf, "settings.json"), {"crossSessionInbound": "accept"})
        self.assertEqual(self.adopt("a")["inbound"], "accept")
        os.makedirs(os.path.join(self.repo, ".claude"))
        core.write_json_atomic(os.path.join(self.repo, ".claude", "settings.local.json"),
                               {"crossSessionInbound": "hold"})
        self.assertEqual(self.adopt("a")["inbound"], "hold")

    def test_a_projects_own_accept_does_not_count(self):
        os.makedirs(os.path.join(self.repo, ".claude"))
        mine = os.path.join(self.repo, ".claude", "settings.json")
        core.write_json_atomic(mine, {"crossSessionInbound": "accept"})
        self.assertIsNone(self.adopt("a")["inbound"])
        core.write_json_atomic(os.path.join(self.conf, "settings.json"), {"crossSessionInbound": "refuse"})
        core.write_json_atomic(mine, {"crossSessionInbound": "hold"})
        self.assertEqual(self.adopt("a")["inbound"], "refuse")

    def test_cli_text_and_inbound_line(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sid-a"
        old = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, old)
        self.assertEqual(self.cli("adopt", "a", "--note", "x"), 0)
        self.assertIn("adopted a (boundary: ", self.out)
        self.assertNotIn(adopt.INBOUND_LINE, self.out)
        self.assertIn(adopt.UNSET_LINE, self.out)  # unset: it depends on the two sessions' permission modes
        core.write_json_atomic(os.path.join(self.conf, "settings.json"), {"crossSessionInbound": "hold"})
        self.assertEqual(self.cli("adopt", "a", "--note", "x"), 0)
        self.assertIn(adopt.INBOUND_LINE, self.out)
        core.write_json_atomic(os.path.join(self.conf, "settings.json"), {"crossSessionInbound": "accept"})
        self.assertEqual(self.cli("adopt", "a"), 0)
        self.assertNotIn("crossSessionInbound", self.out)
        self.assertEqual(self.cli("adopt", "a", "--json"), 0)
        self.assertNotIn(adopt.INBOUND_LINE, self.out)
        self.assertEqual(json.loads(self.out)["inbound"], "accept")

    def test_note_file_drops_the_bom(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sid-a"
        old = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, old)
        f = self.path("note.txt")
        with io.open(f, "wb") as fh:
            fh.write(b"\xef\xbb\xbfmerge it")
        self.assertEqual(self.cli("adopt", "a", "--note-file", f), 0)
        self.assertEqual(self.record()["request"], "merge it")

    def test_note_file_stdin(self):
        import sys
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sid-a"
        old = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, old)
        real = sys.stdin
        sys.stdin = io.TextIOWrapper(io.BytesIO(b"\xef\xbb\xbffrom stdin"), encoding="utf-8")
        self.addCleanup(setattr, sys, "stdin", real)
        self.assertEqual(self.cli("adopt", "a", "--note-file", "-"), 0)
        self.assertEqual(self.record()["request"], "from stdin")

    def test_release_removes_the_record_and_keeps_files(self):
        self.adopt("a", "x")
        self.assertEqual(adopt.release_session("a"), 0)
        self.assertNotIn("a", work.load_work()["sessions"])
        self.assertTrue(os.path.isfile(os.path.join(work.session_dir("a"), "request.md")))

    def test_release_keeps_the_session_ids(self):
        self.adopt("a", "x")
        sid = work.load_work()["sessions"]["a"]["session"]
        self.fake_agents([row("a", "sid-after-clear", state=None, kind="interactive", status="idle")])
        adopt.release_session("a")
        self.assertEqual(work.released_sessions("a"), [sid, "sid-after-clear"])

    def test_release_keeps_the_id_when_the_sessions_cannot_be_listed(self):
        self.adopt("a", "x")
        sid = work.load_work()["sessions"]["a"]["session"]
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        adopt.release_session("a")
        self.assertEqual(work.released_sessions("a"), [sid])

    def test_release_lets_held_popups_go(self):
        import held
        self.adopt("a", "x")
        ask_id = held.open_ask("a", "question", {"questions": []})
        self.assertEqual(adopt.release_session("a"), 1)
        self.assertEqual(held.read_answer("a", ask_id), {"release": True})

    def test_release_unknown(self):
        with self.assertRaises(work.WorkError) as cm:
            adopt.release_session("nope")
        self.assertIn("unknown session", str(cm.exception))

    def test_cli_release(self):
        import held
        self.adopt("a", "x")
        held.open_ask("a", "question", {"questions": []})
        self.assertEqual(self.cli("release", "a"), 0)
        self.assertIn("released a", self.out)
        self.assertIn("(1 held popup(s) shown to you)", self.out)

    def test_close_interactive_adopted_stops_nothing(self):
        import runtime_bg
        from unittest import mock
        self.adopt("a", "x")
        with mock.patch.object(runtime_bg.BgRuntime, "close", side_effect=AssertionError("closed")):
            text = launch.close("a")
        self.assertEqual(text, "a is your own terminal session: OKe cannot close it. End it in its own window.")
        self.assertIn("a", work.load_work()["sessions"])

    def herdr_adopted(self, live=True):
        """An adopted session in herdr pane w1:p1: herdr knows it under another name and not yet by its session;
        `claude agents` lists it by its session id (its own id, not a pane)."""
        self.put("a", adopted=True, runtime="herdr", pane="w1:p1", session="sid-a")
        self.fake_agents([row("renamed", "sid-a")] if live else [])
        ok = {"stdout": json.dumps({"id": "x", "result": {}})}
        self.fake_herdr({"agent list": [{"stdout": json.dumps({"id": "x", "result": {"agents": [
            {"name": "other-name", "pane_id": "w1:p1", "agent_status": "idle"}]}})}],
            "pane close": [ok], "agent focus": [ok]})

    def herdr_calls(self):
        path = os.path.join(self.herdr_dir, "calls.log")
        if not os.path.exists(path):
            return ""
        with open(path) as f:
            return f.read()

    def test_close_herdr_adopted_closes_its_pane(self):
        self.herdr_adopted()
        self.assertEqual(launch.close("a"), "closed a.")
        calls = self.herdr_calls()
        self.assertIn('["pane", "close", "w1:p1"]', calls)
        self.assertNotIn("id-sid-a", calls)

    def test_close_herdr_adopted_leaves_a_pane_that_holds_another_session(self):
        self.put("a", adopted=True, runtime="herdr", pane="w1:p1", session="sid-a")
        self.fake_agents([row("a", "sid-new")])
        self.herdr_agents([{"name": "x", "pane_id": "w1:p1", "agent_session": {"value": "sid-new"}}])
        self.assertEqual(launch.close("a"), "a: its pane w1:p1 now holds another session: nothing was closed.")
        self.assertNotIn('"pane", "close"', self.herdr_calls())

    def test_close_herdr_adopted_not_running_says_so(self):
        self.herdr_adopted(live=False)
        self.assertEqual(launch.close("a"), "a is not running: nothing was closed.")
        self.assertNotIn('"pane", "close"', self.herdr_calls())

    def test_attach_herdr_adopted_focuses_its_pane(self):
        self.herdr_adopted()
        self.assertEqual(launch.attach("a"), "")
        self.assertIn('["agent", "focus", "w1:p1"]', self.herdr_calls())

    def test_attach_herdr_adopted_not_running(self):
        self.herdr_adopted(live=False)
        with self.assertRaises(work.WorkError) as c:
            launch.attach("a")
        self.assertEqual(str(c.exception), "a is not running: `oke resume a` opens it again")
        self.assertNotIn("focus", self.herdr_calls())

    def test_readopt_after_clear_replaces_the_record(self):
        # after /clear the same process runs on, still under the name the record gave it, with the new id
        self.put("a", adopted=True, session="sid-old", request="old")
        self.fake_agents([row("a", "sid-a")])
        got = self.adopt("a", "again")
        self.assertTrue(got["replaced"])
        self.assertEqual(self.record()["session"], "sid-a")

    def test_whitespace_note_is_no_note(self):
        self.adopt("a", "   \n ")
        self.assertEqual(self.record()["request"], "(adopted)")
        self.assertNotIn("What I said", self.request_md())
        self.adopt("a", "  merge it \n")
        self.assertEqual(self.record()["request"], "merge it")

    def test_release_logs_time_in_seconds(self):
        import held
        self.adopt("a", "x")
        held.open_ask("a", "question", {"questions": []})
        adopt.release_session("a")
        with io.open(os.path.join(work.session_dir("a"), "log.jsonl"), encoding="utf-8") as f:
            entry = json.loads(f.readline())
        self.assertIsInstance(entry["at"], float)
        self.assertEqual((entry["kind"], entry["about"], entry["release"]), ("question", "a question", True))

    def test_attach_interactive(self):
        self.adopt("a", "x")
        self.assertEqual(launch.attach("a"), "a is your own terminal session: go to its window.")


class AdoptCommandTest(unittest.TestCase):
    def test_command_carries_the_delegation_verbatim(self):
        path = os.path.join(core.plugin_root(), "commands", "adopt.md")
        with io.open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn(launch.DELEGATION, text)
        self.assertIn("$ARGUMENTS", text)
        self.assertIn("adopt <name> --note-file -", text)


class StartCommitTest(AdoptBase):
    """Where an adopted session's diff begins: where HEAD was when the session began."""

    def commit(self, folder, when, name):
        """Commit a file `name` at `when` (the reflog's time); the commit."""
        with io.open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(u"x\n")
        self.git(folder, "add", "-A")
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "@%d +0000" % when}):
            self.git(folder, "commit", "-q", "-m", name)
        return self.head(folder)

    def head(self, folder):
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=folder).decode().strip()

    def began(self, when):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(when))
        self.transcript("sid-a", [{"type": "summary"}, dict(self.human("go"), timestamp=stamp)])

    def test_work_committed_before_the_adoption_is_in_it(self):
        self.git(self.repo, "config", "log.showSignature", "true")
        before = self.commit(self.repo, 2000000000, "earlier.txt")
        self.began(2000000100)
        self.commit(self.repo, 2000000200, "work.txt")
        self.adopt()
        self.assertEqual(self.record()["start_commit"], before)
        self.assertEqual([f["path"] for f in diff.summary("a")["files"]], ["work.txt"])

    def test_a_worktree_made_during_the_session(self):
        made_on = self.head(self.repo)
        self.began(2000000100)
        wt = self.path("wt")
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "@2000000200 +0000"}):
            self.git(self.repo, "worktree", "add", "-q", "-b", "work", wt)
        self.commit(wt, 2000000300, "work.txt")
        self.adopt(cwd=wt)
        self.assertEqual(self.record()["start_commit"], made_on)

    def test_without_a_time_it_is_head_now(self):
        self.commit(self.repo, 2000000000, "work.txt")
        self.adopt()
        self.assertEqual(self.record()["start_commit"], self.head(self.repo))

    def test_adopting_again_moves_the_start_back_never_forward(self):
        before = self.commit(self.repo, 2000000000, "earlier.txt")
        self.commit(self.repo, 2000000200, "work.txt")
        self.adopt()
        self.began(2000000100)
        self.adopt()
        self.assertEqual(self.record()["start_commit"], before)
        self.began(2000000300)
        self.adopt()
        self.assertEqual(self.record()["start_commit"], before)

    def test_a_noted_commit_that_is_gone_is_kept(self):
        self.adopt()
        data = work.load_work()
        data["sessions"]["a"]["start_commit"] = "1" * 40
        work.save_work(data)
        self.adopt()
        self.assertEqual(self.record()["start_commit"], "1" * 40)


if __name__ == "__main__":
    unittest.main()
