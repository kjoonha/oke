import io
import json
import os
import sys
import subprocess
import time
import unittest
from unittest import mock

import core
import held
import runtime_bg
import watch
import work
from test_transcript import REFUSED, STOP, assistant, call, peer, result, text, typed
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

    def session(self, name, answer=True, ship=False, **fields):
        with core.locked("work"):
            data = work.load_work()
            data["sessions"][name] = work.new_record(data, agent=name, session="s-" + name, answer=answer,
                                                     ship=ship, **dict({"runtime": "bg"}, **fields))
            data["orchestrator"] = {"session": "s-o"}
            work.save_work(data)


    def transcript(self, sid, entries):
        folder = os.path.join(self.conf, "projects", "C--w")
        os.makedirs(folder, exist_ok=True)
        with io.open(os.path.join(folder, sid + ".jsonl"), "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + u"\n")


class TestUndelivered(WatchBase):
    def poll(self, rows):
        self.fake_agents(rows)
        return watch.poll(self.seen)

    def setUp(self):
        super(TestUndelivered, self).setUp()
        self.seen = {}

    def test_says_once_when_the_session_takes_input_whatever_its_switches(self):
        self.session("a", answer=False, undelivered=True)
        self.assertEqual(self.poll([]), [])  # seen live: not listed while at a startup dialog
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), ["a: ready for its request (not delivered yet)"])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])

    def test_a_session_that_has_its_request_is_like_any_other(self):
        self.session("a", answer=False, undelivered=True)
        self.transcript("s-a", [{"type": "user", "origin": {"kind": "peer", "name": work.ORCHESTRATOR_NAME,
                                                            "body": "do it"}, "message": {"content": "do it"}}])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])


class TestPoll(WatchBase):
    def poll(self, rows):
        self.fake_agents(rows)
        return watch.poll(self.seen)

    def setUp(self):
        super(TestPoll, self).setUp()
        self.seen = {}
        self.addCleanup(setattr, watch, "OUTAGE", watch.OUTAGE)

    def test_a_short_failure_is_no_news(self):
        # seen live: Claude Code's own updates took `claude` away for a minute or two, again and again
        self.session("a")
        for _ in range(3):
            self.assertEqual(watch.poll(self.seen, error="gone"), [])
        self.seen = json.loads(json.dumps(self.seen))  # as the watch keeps it over a restart
        watch.OUTAGE = 0
        self.assertEqual(watch.poll(self.seen, error="gone"), ["watch: gone"])
        self.assertEqual(watch.poll(self.seen, error="gone"), [])
        watch.OUTAGE = 60
        self.poll([])  # it works again: the next failure is counted from its own start
        self.assertEqual(watch.poll(self.seen, error="gone"), [])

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

    def test_a_turn_too_short_to_be_seen_busy(self):
        # the orchestrator asks for no notice of its own: the watch must not miss an answer given between two looks
        idle, said = [live("a", "s-a", "idle")], [assistant("m1", text("A or B?"))]
        self.session("a")
        self.transcript("s-a", said)
        self.assertEqual(self.poll(idle), ["a: idle (turn ended)"])
        said.append(peer("not-renamed-yet", "A."))
        self.transcript("s-a", said)
        self.assertEqual(self.poll(idle), [])  # it has not answered yet
        said.append(assistant("m2", text("Done.")))
        self.transcript("s-a", said)
        self.assertEqual(watch.poll(self.seen, error="gone"), [])
        self.assertEqual(self.poll(idle), [])  # it may have begun just now: the look is older than its words
        self.assertEqual(self.poll(idle), ["a: idle (turn ended)"])
        self.assertEqual(self.poll(idle), [])
        said.append(assistant("m3", text("One more word.")))
        self.transcript("s-a", said)
        self.assertEqual(self.poll(idle), [])

    def test_a_turn_seen_busy_is_announced_once(self):
        said = [assistant("m1", text("A or B?"))]
        self.session("a")
        self.transcript("s-a", said)
        self.poll([live("a", "s-a", "idle")])
        self.transcript("s-a", said + [peer("oke-orchestrator", "A.")])
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), [])
        self.transcript("s-a", said + [peer("oke-orchestrator", "A."), assistant("m2", text("Done."))])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), ["a: idle (turn ended)"])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])

    def test_a_turn_that_began_after_the_look_is_announced_only_at_its_end(self):
        said = [assistant("m1", text("A or B?"))]
        self.session("a")
        self.transcript("s-a", said)
        self.poll([live("a", "s-a", "idle")])
        said += [peer("oke-orchestrator", "A."), assistant("m2", text("I will look."))]
        self.transcript("s-a", said)
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])  # the rows were read before it began
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), [])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), ["a: idle (turn ended)"])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])

    def test_a_subagents_report_is_no_message(self):
        back = peer("general-purpose", "done")
        back["origin"].update(senderTaskId="x", handback=True)
        self.session("a")
        self.transcript("s-a", [back, assistant("m2", text("Done."))])
        self.poll([live("a", "s-a", "idle")])
        self.assertIsNone(self.seen["a"][2])

    def test_what_an_older_watch_kept_is_no_news(self):
        self.session("a")
        self.transcript("s-a", [peer("oke-orchestrator", "A."), assistant("m2", text("Done."))])
        self.seen = {"a": [["idle", None], []]}
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])

    def test_a_session_just_started_has_ended_no_turn(self):
        def stamp(ago):
            return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - ago))
        idle = [live("a", "s-a", "idle")]
        self.session("a", started=stamp(5))
        self.assertEqual(self.poll(idle), [])
        self.transcript("s-a", [assistant("m1", text("Hello."))])
        self.assertEqual(self.poll(idle), ["a: idle (turn ended)"])
        self.session("b", started=stamp(watch.BEGINNING + 5))  # it never began: that is news
        self.assertEqual(self.poll(idle + [live("b", "s-b", "idle")]), ["b: idle (turn ended)"])

    def test_only_sessions_with_a_switch_on(self):
        self.session("a", answer=False, ship=False)
        self.session("b", answer=False, ship=True)
        self.assertEqual(self.poll([live("a", "s-a", "idle"), live("b", "s-b", "idle")]), ["b: idle (turn ended)"])
        work.set_switch("a", "answer", True)
        self.assertEqual(self.poll([live("a", "s-a", "idle"), live("b", "s-b", "idle")]), ["a: idle (turn ended)"])
        work.set_switch("a", "answer", False)
        self.assertEqual(self.poll([live("a", "s-a", "waiting", "permission prompt"), live("b", "s-b", "idle")]), [])

    def test_a_session_found_by_its_id_and_a_stopped_bg_row(self):
        self.session("a")
        self.assertEqual(self.poll([row("renamed", "s-a", state="done", status="idle")]), ["a: idle (turn ended)"])
        self.assertEqual(self.poll([row("a", "s-a", state="stopped")]), ["a: exited"])

    def test_a_session_never_seen_running_is_no_exit(self):
        self.session("a")
        self.assertEqual(self.poll([]), [])

    def test_a_failed_look_is_one_line(self):
        watch.OUTAGE = 0
        self.session("a")
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        first = watch.poll(self.seen)
        self.assertEqual(len(first), 1)
        self.assertIn("cannot list the sessions", first[0])
        self.assertEqual(watch.poll(self.seen), [])

    def test_a_failed_look_makes_no_old_news_new(self):
        watch.OUTAGE = 0
        # seen live: Claude Code updated itself, `claude` was gone for a minute, and then every finished session was
        # announced again
        self.session("a")
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), ["a: idle (turn ended)"])
        self.assertEqual(watch.poll(self.seen, error="gone"), ["watch: gone"])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), [])
        watch.poll(self.seen, error="gone")
        self.assertEqual(self.poll([live("a", "s-a", "busy")]), [])
        self.assertEqual(self.poll([live("a", "s-a", "idle")]), ["a: idle (turn ended)"])

    def test_a_failed_look_still_shows_held_popups(self):
        self.session("a")
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        self.assertEqual(watch.poll(self.seen), [])
        ask = held.open_ask("a", "question", {"questions": []})
        self.assertEqual(watch.poll(self.seen), ["a: unknown, held question %s" % ask])
        self.assertEqual(watch.poll(self.seen), [])


class TestRun(WatchBase):
    def run_watch(self, on_loop, session="s-o"):
        """watch.run until its owner (the orchestrator's Claude process) is gone; `on_loop(n)` runs at each pause."""
        out = io.StringIO()
        loops = []
        owner = [True]

        def sleep(_):
            loops.append(1)
            if on_loop(len(loops)) is False:
                owner[0] = False
        self.assertEqual(watch.run(session, out=out, sleep=sleep, owner_alive=lambda: owner[0]), 0)
        return out.getvalue().splitlines()

    def test_goes_on_under_the_new_id_after_a_clear(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle"), live("o", "s-o", "busy")])
        beats = []

        def step(n):
            if n == 1:
                with core.locked("work"):
                    data = work.load_work()
                    data["orchestrator"] = {"session": "o2", "cleared": ["s-o"]}
                    work.save_work(data)
                self.fake_agents([live("a", "s-a", "idle"), live("o", "o2", "busy")])
            if n == 2:
                beats.append(core.read_json(watch.heartbeat_path(), {})["session"])
                self.assertFalse(core.try_lock("watch-o2"))  # no second watch beside it
                self.assertTrue(core.try_lock("watch-s-o"))
                core.unlock("watch-s-o")
                self.fake_agents([live("a", "s-a", "waiting", "x"), live("o", "o2", "busy")])
            return n < 3
        lines = self.run_watch(step)
        self.assertEqual(lines[:2], ["a: idle (turn ended)", "a: waiting (x)"])  # nothing twice, nothing lost
        self.assertEqual(beats, ["o2"])
        self.assertEqual(core.read_json(watch.seen_path(), {})["session"], "o2")

    def test_a_watch_started_anew_after_a_clear_says_nothing_twice(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle"), live("o", "s-o", "busy")])
        self.run_watch(lambda n: False)
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "o2", "cleared": ["s-o"]}
            work.save_work(data)
        self.assertNotIn("a: idle (turn ended)", self.run_watch(lambda n: False, session="o2"))

    def test_the_role_ends_when_told_to(self):
        self.session("a")
        self.assertEqual(self.cli("orchestrate", "--stop"), 0, self.err)
        self.assertIsNone(work.load_work()["orchestrator"])
        self.assertIn("a", work.load_work()["sessions"])
        self.assertEqual(self.cli("orchestrate", "--stop"), 0, self.err)
        self.assertIn("no session was", self.out)

    def test_beats_and_waits_when_replaced_and_stops_with_its_session(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle"), live("o", "s-o", "busy")])
        fresh = []

        def step(n):
            fresh.append(watch.watching())
            if n == 2:
                with core.locked("work"):
                    data = work.load_work()
                    data["orchestrator"] = {"session": "s-new"}
                    work.save_work(data)
            return n < 4
        lines = self.run_watch(step)
        self.assertEqual(lines[0], "a: idle (turn ended)")
        self.assertIn("no longer the orchestrator: the watch waits", lines[1])
        self.assertEqual(lines[-1], "watch: the orchestrator's session ended: the watch stops")
        self.assertEqual(fresh[:2], [True, True])

    def test_the_watch_lives_only_while_claude_and_its_own_parent_do(self):
        # Windows: the Monitor tool kills the watch's shell and may leave `oke.py watch` behind
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        os.environ["CLAUDE_PID"] = str(os.getpid())
        real = watch.os.getppid
        self.addCleanup(setattr, watch.os, "getppid", real)
        watch.os.getppid = lambda: os.getpid()
        self.assertTrue(watch.owners_alive(watch.owners())())
        watch.os.getppid = lambda: dead.pid
        self.assertFalse(watch.owners_alive(watch.owners())())
        os.environ["CLAUDE_PID"] = str(dead.pid)
        watch.os.getppid = lambda: os.getpid()
        self.assertFalse(watch.owners_alive(watch.owners())())

    def test_waits_until_its_session_is_the_orchestrator(self):
        # the plugin's monitor starts as /oke:orchestrate runs, before `oke orchestrate` registers the session
        self.session("a")
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = None
            work.save_work(data)
        self.fake_agents([live("a", "s-a", "idle"), live("o", "s-o", "busy")])

        def step(n):
            if n == 2:
                with core.locked("work"):
                    data = work.load_work()
                    data["orchestrator"] = {"session": "s-o"}
                    work.save_work(data)
            return n < 4
        lines = self.run_watch(step)
        self.assertEqual(lines[0], "a: idle (turn ended)")

    def test_a_second_watch_for_the_same_session_stops_at_once(self):
        # the first watch holds an OS lock for its whole life: another process holds it here
        self.session("a")
        code = ("import os, sys, time; sys.path.insert(0, %r); os.environ['OKE_HOME'] = %r\n"
                "import core; assert core.try_lock('watch-s-o'); print('held', flush=True); time.sleep(30)"
                % (os.path.dirname(os.path.abspath(watch.__file__)), self.home))
        other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
        self.addCleanup(other.kill)
        self.assertEqual(other.stdout.readline().strip(), b"held")
        lines = self.run_watch(lambda n: n < 3)
        self.assertEqual(lines, ["watch: another watch already runs for this session"])
        self.assertFalse(watch.watching())

    def test_a_replaced_orchestrators_beat_never_counts_for_the_new_one(self):
        self.session("a")
        with core.locked("work"):
            data = work.load_work()
            data["orchestrator"] = {"session": "s-new"}
            work.save_work(data)
        stop = watch.start_beating("s-o", time.time, every=0.05)
        try:
            time.sleep(0.3)
        finally:
            stop()
        self.assertFalse(os.path.exists(watch.heartbeat_path()))

    def test_stops_when_the_orchestrators_own_session_no_longer_runs(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle"), live("o", "s-o", "busy")])

        def step(n):
            if n == 2:
                self.fake_agents([live("a", "s-a", "idle")])
            return n < 10
        lines = self.run_watch(step)
        self.assertEqual(lines[-1], "watch: the orchestrator's session no longer runs: the watch stops")
        self.assertLess(len(lines), 4)

    def test_a_restarted_watch_does_not_announce_again(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle"), live("o", "s-o", "busy")])
        self.assertEqual(self.run_watch(lambda n: n < 2)[0], "a: idle (turn ended)")
        lines = self.run_watch(lambda n: n < 2)
        self.assertNotIn("a: idle (turn ended)", lines)

    def test_the_band_counts_the_sessions_that_run(self):
        for n in ("a", "b", "c"):
            self.session(n)
        self.assertEqual(watch.watched_live(work.load_work()), 3)  # no look yet
        self.fake_agents([live("a", "s-a", "busy"), live("b", "s-b", "idle"), live("o", "s-o", "busy")])
        self.run_watch(lambda n: n < 2)
        self.assertEqual(watch.watched_live(work.load_work()), 2)
        self.fake_agents([live("a", "s-a", "busy"), live("o", "s-o", "busy")])
        self.run_watch(lambda n: n < 2)
        self.assertEqual(watch.watched_live(work.load_work()), 1)
        os.remove(watch.seen_path())
        self.fake_agents([live("o", "s-o", "busy")])
        self.run_watch(lambda n: n < 2)
        self.assertEqual(watch.watched_live(work.load_work()), 0)

    def test_orchestrate_says_whether_the_watch_runs(self):
        self.session("a")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-o"
        watch.ORCHESTRATE_WAIT = 0.2
        self.assertEqual(self.cli("orchestrate"), 0, self.err)
        self.assertFalse(json.loads(self.out)["watching"])
        watch.beat("s-o")
        self.assertEqual(self.cli("orchestrate"), 0, self.err)
        self.assertTrue(json.loads(self.out)["watching"])

    def test_an_error_in_one_loop_is_one_line_and_the_watch_goes_on(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle")])
        out = io.StringIO()
        loops = []
        real = watch.poll

        def broken(seen, data=None, rows=None, error=None):
            raise core.LockError("work is locked")
        watch.poll = broken
        self.addCleanup(setattr, watch, "poll", real)

        def sleep(_):
            loops.append(1)
            if len(loops) == 3:
                watch.poll = real
        alive = lambda: len(loops) < 4
        self.assertEqual(watch.run("s-o", out=out, sleep=sleep, owner_alive=alive), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "watch: work is locked (the watch goes on)")
        self.assertEqual(lines[1], "a: idle (turn ended)")
        self.assertEqual(len(lines), 3)

    def test_a_broken_work_file_is_one_line_and_the_watch_goes_on(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle")])
        with open(work.work_path(), "rb") as f:
            good = f.read()

        def put(content):
            with open(work.work_path(), "wb") as f:
                f.write(content)
        put(b"{")
        out = io.StringIO()
        loops = []

        def sleep(_):
            loops.append(1)
            if len(loops) == 2:
                put(good)
        self.assertEqual(watch.run("s-o", out=out, sleep=sleep, owner_alive=lambda: len(loops) < 3), 0)
        lines = out.getvalue().splitlines()
        self.assertIn("work.json", lines[0])
        self.assertIn("(the watch goes on)", lines[0])
        self.assertEqual(lines[1], "a: idle (turn ended)")

    def test_a_look_that_fails_midway_loses_no_change(self):
        self.session("a")
        self.session("b")
        self.fake_agents([live("a", "s-a", "idle"), live("b", "s-b", "idle"), live("o", "s-o", "busy")])
        real = held.pending_asks
        self.addCleanup(setattr, held, "pending_asks", real)
        failures = []

        def fails_once_at_b(name):
            if name == "b" and not failures:
                failures.append(name)
                raise core.LockError("held-b is locked")
            return real(name)
        held.pending_asks = fails_once_at_b
        self.assertEqual(self.run_watch(lambda n: n < 3)[:-1], [
            "watch: held-b is locked (the watch goes on)", "a: idle (turn ended)", "b: idle (turn ended)"])

    def test_a_watch_that_cannot_write_what_it_saw_still_announces_and_writes_it_later(self):
        self.session("a")
        self.fake_agents([live("a", "s-a", "idle"), live("o", "s-o", "busy")])
        real = core.write_json_atomic
        self.addCleanup(setattr, core, "write_json_atomic", real)
        broken = [True]

        def write(path, obj):
            if broken[0] and path == watch.seen_path():
                raise OSError("disk full")
            real(path, obj)
        core.write_json_atomic = write

        def step(n):
            if n == 3:
                broken[0] = False
            return n < 5
        self.assertEqual(self.run_watch(step)[:-1], [
            "a: idle (turn ended)", "watch: disk full (the watch goes on)"])
        self.assertIn("a", core.read_json(watch.seen_path(), {}).get("seen", {}))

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

    def test_the_cli_needs_a_claude_session(self):
        self.session("a")
        self.assertEqual(self.cli("watch"), 1)
        self.assertIn("inside", self.err)

    def test_heartbeat_freshness(self):
        self.session("a")
        self.assertFalse(watch.watching())
        watch.beat("s-o")
        self.assertTrue(watch.watching())
        core.write_json_atomic(watch.heartbeat_path(), {"at": time.time() - watch.FRESH - 1, "session": "s-o"})
        self.assertFalse(watch.watching())


class TestLook(WatchBase):
    def test_look_shows_state_held_and_last_message(self):
        self.session("a", ship=True)
        self.fake_agents([live("a", "s-a2", "waiting", "permission prompt")])
        self.transcript("s-a2", [assistant("m1", text(u"Das ist der Entwurf für später.\n\nDo you approve this design?"))])
        ask = held.open_ask("a", "question", {"questions": [
            {"question": "How should I finish?", "multiSelect": False,
             "options": [{"label": "Merge locally", "description": "into dev"}, {"label": "Keep the branch"}]}]})
        perm = held.open_ask("a", "permission", {"tool_name": "Bash", "tool_input": {"command": "git push"}})
        self.assertEqual(self.cli("look", "a"), 0, self.err)
        self.assertEqual(self.out, u"\n".join([
            u"a: waiting (permission prompt)   answer on, ship on",
            u"open it in a terminal: claude attach a",
            u"held question %s:" % ask,
            u"  Q: How should I finish?",
            u"    - Merge locally: into dev",
            u"    - Keep the branch",
            u"held permission %s:" % perm,
            u'  Bash {"command": "git push"}',
            u"last message:",
            u"Das ist der Entwurf für später.",
            u"",
            u"Do you approve this design?",
        ]) + u"\n")

    def test_look_says_how_to_open_a_background_session(self):
        # it has no tab: a user told to answer it there must be told the way in
        for runtime, on, want in (("bg", True, True), ("bg", False, False), ("herdr", True, False),
                                    ("interactive", True, False)):
            self.session("a", runtime=runtime)
            self.fake_agents([live("a", "s-a", "waiting", "input needed")] if on else [])
            self.assertEqual(self.cli("look", "a"), 0, self.err)
            self.assertEqual("open it in a terminal: claude attach a\n" in self.out, want, (runtime, on))

    def test_look_at_a_stopped_session_reads_its_recorded_transcript(self):
        self.session("a")
        self.transcript("s-a", [assistant("m1", text("Done."))])
        self.assertEqual(self.cli("look", "a"), 0, self.err)
        self.assertEqual(self.out, "a: stopped   answer on, ship off\nlast message:\nDone.\n")

    def test_look_shows_a_held_question_when_the_sessions_cannot_be_listed(self):
        self.session("a")
        os.environ["OKE_CLAUDE"] = json.dumps(["no-such-program-oke"])
        ask = held.open_ask("a", "question", {"questions": [{"question": "Which?", "options": [{"label": "A"}]}]})
        self.assertEqual(self.cli("look", "a"), 0, self.err)
        self.assertEqual(self.out.splitlines()[:4], [
            "a: unknown   answer on, ship off", "held question %s:" % ask, "  Q: Which?", "    - A"])

    def test_look_unknown_session(self):
        self.assertEqual(self.cli("look", "nobody"), 1)
        self.assertIn("unknown session", self.err)


class TestWhatItWaitsOn(WatchBase):
    PUSH = call("t1", command="git push --force\nmore")

    def waits(self, *entries, **row_fields):
        self.session("a", **row_fields)
        self.fake_agents([live("a", "s-a", "waiting", "permission prompt")])
        self.transcript("s-a", list(entries))

    def test_look_and_the_watch_name_a_dialog_left_to_the_person(self):
        self.waits(assistant("m0", text("Earlier.")), self.PUSH)
        self.assertEqual(watch.poll({}), ["a: waiting (permission prompt), asks the user: Bash: git push --force"])
        self.cli("look", "a")
        self.assertIn('asks the user:\n  Bash {"command": "git push --force\\nmore"}\n', self.out)

    def test_look_shows_a_question_with_its_options(self):
        self.waits(call("t1", "AskUserQuestion", questions=[{"question": "Coffee?", "options": [{"label": "yes"}]}]))
        self.cli("look", "a")
        self.assertIn("asks the user:\n  Q: Coffee?\n    - yes\n", self.out)

    def test_of_several_calls_only_one_may_be_what_it_asks(self):
        self.waits(call("t1", command="sleep 9"), call("t2", command="rm x"))
        self.assertIn("asks the user: one of Bash: sleep 9 / Bash: rm x", watch.poll({})[0])

    def test_a_held_popup_is_not_named_twice(self):
        self.waits(self.PUSH)
        held.open_ask("a", "permission", {"tool_name": "Bash", "tool_input": {"command": "git push --force"}})
        self.assertNotIn("asks the user", watch.poll({})[0])
        self.cli("look", "a")
        self.assertNotIn("asks the user", self.out)

    def test_a_dialog_of_claude_codes_own_shows_its_window(self):
        for runtime, screen in (("herdr", "runtime_herdr.read_screen"), ("herdr-app", "runtime_app.screen_of")):
            self.waits(assistant("m0", text("Done.")), runtime=runtime, pane="t7")
            with mock.patch(screen, return_value="\nLSP plugin recommendation\n\n  1. Yes  \n"):
                self.cli("look", "a")
            self.assertIn("its window shows:\n  LSP plugin recommendation\n    1. Yes\n", self.out)

    def test_look_lists_what_the_person_refused(self):
        self.waits(call("t1", command="git push --force"), result("t1", REFUSED + STOP, True),
                   call("t2", command="ls"), result("t2", REFUSED + STOP, True), call("t3", command="ls"), result("t3"))
        self.cli("look", "a")
        self.assertIn("the user refused (not to be done unless they say so):\n  Bash: git push --force\n", self.out)
        self.assertNotIn("Bash: ls", self.out)

    def test_an_exit_in_the_middle_says_so(self):
        self.session("a")
        self.fake_agents([])
        for entries, want in (([self.PUSH], "a: exited in the middle of its work, at: Bash: git push --force"),
                              ([typed("go")], "a: exited in the middle of its work"),
                              ([assistant("m", text("Done."))], "a: exited")):
            self.transcript("s-a", entries)
            self.assertEqual(watch.poll({"a": [["busy", None], [], None]}), [want])

    def test_look_at_a_background_session_that_was_cut_off_says_how_to_go_on(self):
        self.session("a")
        self.transcript("s-a", [self.PUSH])
        self.fake_agents([row("a", "s-a", "stopped")])  # claude lists it on
        self.cli("look", "a")
        self.assertIn("oke resume a", self.out)

    def test_look_gives_the_words_of_a_refusal_and_leaves_out_a_plan_sent_back(self):
        words = REFUSED + "To tell you how to proceed, the user said:\nuse a constant"
        self.waits(call("t1", "Edit", file_path="a.py"), result("t1", words, True),
                   call("t2", "ExitPlanMode", plan="x"), result("t2", words, True),
                   call("t3", "AskUserQuestion", questions=[{"question": "Which?"}]), result("t3", words, True))
        self.cli("look", "a")
        self.assertIn("unless they say so):\n  Edit: a.py (they said: use a constant)\nlast", self.out)

    def test_look_says_how_to_go_to_a_tab(self):
        for runtime, tab in (("herdr", "herdr tab"), ("herdr-app", "herdr-app tab")):
            self.session("a", runtime=runtime)
            self.fake_agents([live("a", "s-a", "idle")])
            self.cli("look", "a")
            self.assertIn("it is in its own %s" % tab, self.out)
            self.assertNotIn("claude attach", self.out)


if __name__ == "__main__":
    unittest.main()
