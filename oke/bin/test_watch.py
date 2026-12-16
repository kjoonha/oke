import io
import json
import os
import time
import unittest

import core
import held
import runtime_bg
import watch
import work
from test_transcript import assistant, text
from worktestutil import WorkBase, row


def live(name, sid, status, waiting=None, **extra):
    r = row(name, sid, state=None, kind="interactive", status=status, **extra)
    if waiting:
        r["waitingFor"] = waiting
    return r


class WatchBase(WorkBase):
    def setUp(self):
        super(WatchBase, self).setUp()
        self.conf = self.path("claude-config")
        os.environ["CLAUDE_CONFIG_DIR"] = self.conf

    def session(self, name, before=True, after=False, **fields):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, agent=name, session="s-" + name, before=before,
                                                     after=after, runtime="bg", **fields)
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)


class TestPoll(WatchBase):
    def poll(self, rows):
        self.fake_agents(rows)
        return watch.poll(self.seen)

    def setUp(self):
        super(TestPoll, self).setUp()
        self.seen = {}

    def test_one_line_per_change(self):
        self.session("a")
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), [])
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), [])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), ["a: idle (turn ended)"])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])
        self.assertEqual(self.poll([live("a", "s-a", "waiting", "permission prompt")]),
                         ["a: waiting (permission prompt)"])
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), [])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), ["a: idle (turn ended)"])
        self.assertEqual(self.poll([]), ["a: exited"])
        self.assertEqual(self.poll([]), [])

    def test_a_held_popup_is_a_line_even_while_busy(self):
        self.session("a")
        self.poll([live("a", "s-a", "busy")])
        ask = held.open_ask("a", "question", {"questions": [{"question": "Q?"}]})
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), ["a: busy, held question %s" % ask])
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), [])
        held.close_ask("a", ask)
        # back to back holds each make a line
        second = held.open_ask("a", "permission", {"tool_name": "Write"})
        self.assertEqual(self.poll([live("a", "s-a", "waiting", "permission prompt")]),
                         ["a: waiting (permission prompt), held permission %s" % second])

    def test_only_sessions_with_a_switch_on(self):
        self.session("a", before=False, after=False)
        self.session("b", before=False, after=True)
        self.assertEqual(self.poll([live("a", "s-a", "idle"), live("b", "s-b", "idle")]), ["b: idle (turn ended)"])
        work.set_switch("a", "before", True)
        self.assertEqual(self.poll([live("a", "s-a", "idle"), live("b", "s-b", "idle")]), ["a: idle (turn ended)"])
        work.set_switch("a", "before", False)
        self.assertEqual(self.poll([live("a", "s-a", "waiting", "permission prompt"), live("b", "s-b", "idle")]), [])

    def test_a_session_found_by_its_id_and_a_stopped_bg_row(self):
        self.session("a")
        self.assertEqual(self.poll([row("renamed", "s-a", state="done", status="idle")]), ["a: idle (turn ended)"])
        self.assertEqual(self.poll([row("a", "s-a", state="stopped")]), ["a: exited"])

    def test_a_session_never_seen_running_is_no_exit(self):
        self.session("a")
        self.assertEqual(self.poll([]), [])

    def test_a_failed_look_is_one_line(self):
        self.session("a")
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        first = watch.poll(self.seen)
        self.assertEqual(len(first), 1)
        self.assertIn("cannot list the sessions", first[0])
        self.assertEqual(watch.poll(self.seen), [])

    def test_a_failed_look_still_shows_held_popups(self):
        self.session("a")
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        self.assertEqual(len(watch.poll(self.seen)), 1)
        ask = held.open_ask("a", "question", {"questions": []})
        self.assertEqual(watch.poll(self.seen), ["a: unknown, held question %s" % ask])
        self.assertEqual(watch.poll(self.seen), [])


class TestRun(WatchBase):
    def test_beats_and_stops_when_replaced(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle")])
        out = io.StringIO()
        loops = []

        def sleep(_):
            loops.append(1)
            self.assertTrue(watch.watching())
            if len(loops) == 2:
                with core.locked("work"):
                    data = work.load_work()
                    data["orchestrator"] = {"session": "s-new"}
                    work.save_work(data)
        self.assertEqual(watch.run("s-o", out=out, sleep=sleep), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "a: idle (turn ended)")
        self.assertIn("no longer the orchestrator", lines[-1])
        self.assertFalse(watch.watching())

    def test_an_error_in_one_loop_is_one_line_and_the_watch_goes_on(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle")])
        out = io.StringIO()
        loops = []
        real = watch.poll

        def broken(seen, data=None):
            raise core.LockError("work is locked")
        watch.poll = broken
        self.addCleanup(setattr, watch, "poll", real)

        def sleep(_):
            loops.append(1)
            if len(loops) == 3:
                watch.poll = real
            if len(loops) == 4:
                with core.locked("work"):
                    data = work.load_work()
                    data["orchestrator"] = {"session": "s-new"}
                    work.save_work(data)
        self.assertEqual(watch.run("s-o", out=out, sleep=sleep), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "watch: work is locked (the watch goes on)")
        self.assertEqual(lines[1], "a: idle (turn ended)")
        self.assertEqual(len(lines), 3)

    def test_a_slow_look_does_not_stale_the_heartbeat(self):
        # `claude agents` may take up to its timeout: the heartbeat goes on beside it
        self.session("a")
        self.assertGreater(watch.PROGRESS, runtime_bg.CLAUDE_TIMEOUT)
        stop = watch.start_beating("s-o", lambda: time.time() - 1, every=0.05)
        try:
            core.write_json_atomic(watch.heartbeat_path(), {"at": 0, "session": "s-o"})
            time.sleep(0.3)
            self.assertTrue(watch.watching())
        finally:
            stop()

    def test_a_watch_stuck_past_its_poll_limit_stops_beating(self):
        self.session("a")
        stop = watch.start_beating("s-o", lambda: time.time() - watch.PROGRESS - 1, every=0.05)
        try:
            time.sleep(0.3)
            self.assertFalse(watch.watching())
        finally:
            stop()

    def test_the_cli_needs_the_orchestrator(self):
        self.session("a")
        self.assertEqual(self.cli("watch"), 1)
        self.assertIn("inside", self.err)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-other"
        self.assertEqual(self.cli("watch"), 1)
        self.assertIn("oke orchestrate", self.err)

    def test_heartbeat_freshness(self):
        self.session("a")
        self.assertFalse(watch.watching())
        watch.beat("s-o")
        self.assertTrue(watch.watching())
        core.write_json_atomic(watch.heartbeat_path(), {"at": time.time() - watch.FRESH - 1, "session": "s-o"})
        self.assertFalse(watch.watching())


class TestLook(WatchBase):
    def transcript(self, sid, entries):
        folder = os.path.join(self.conf, "projects", "C--w")
        os.makedirs(folder, exist_ok=True)
        with io.open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + u"\n")

    def test_look_shows_state_held_and_last_message(self):
        self.session("a", after=True)
        self.fake_agents([live("a", "s-a2", "waiting", "permission prompt")])
        self.transcript("s-a2", [assistant("m1", text(u"설계입니다.\n\nDo you approve this design?"))])
        ask = held.open_ask("a", "question", {"questions": [
            {"question": "How should I finish?", "multiSelect": False,
             "options": [{"label": "Merge locally", "description": "into dev"}, {"label": "Keep the branch"}]}]})
        perm = held.open_ask("a", "permission", {"tool_name": "Bash", "tool_input": {"command": "git push"}})
        self.assertEqual(self.cli("look", "a"), 0, self.err)
        self.assertEqual(self.out, u"\n".join([
            u"a: waiting (permission prompt)   before on, after on",
            u"held question %s:" % ask,
            u"  Q: How should I finish?",
            u"    - Merge locally: into dev",
            u"    - Keep the branch",
            u"held permission %s:" % perm,
            u'  Bash {"command": "git push"}',
            u"last message:",
            u"설계입니다.",
            u"",
            u"Do you approve this design?",
        ]) + u"\n")

    def test_look_at_a_stopped_session_reads_its_recorded_transcript(self):
        self.session("a")
        self.transcript("s-a", [assistant("m1", text("Done."))])
        self.assertEqual(self.cli("look", "a"), 0, self.err)
        self.assertEqual(self.out, "a: stopped   before on, after off\nlast message:\nDone.\n")

    def test_look_shows_a_held_question_when_the_sessions_cannot_be_listed(self):
        self.session("a")
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        ask = held.open_ask("a", "question", {"questions": [{"question": "Which?", "options": [{"label": "A"}]}]})
        self.assertEqual(self.cli("look", "a"), 0, self.err)
        self.assertEqual(self.out.splitlines()[:4], [
            "a: unknown   before on, after off", "held question %s:" % ask, "  Q: Which?", "    - A"])

    def test_look_unknown_session(self):
        self.assertEqual(self.cli("look", "nobody"), 1)
        self.assertIn("unknown session", self.err)


if __name__ == "__main__":
    unittest.main()
