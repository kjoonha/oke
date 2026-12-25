"""`oke watch` and `oke look`: the orchestrator's eyes. Python 3.8 or later.

The orchestrator runs `oke watch` under the Monitor tool: every few seconds it looks at `claude agents --json --all`
and the held folders of the sessions with a switch on, and prints one line per change, which wakes the orchestrator.
It refreshes a heartbeat file while it runs: a work session's hooks hold a popup only while the heartbeat is fresh
(someone is watching). `oke look <name>` is what the orchestrator then reads.
"""
import hashlib
import json
import os
import sys
import threading
import time

import core
import held
import runtime_app
import runtime_bg
import runtime_herdr
import transcript
import work

BEAT = 5.0  # seconds between heartbeats: a thread beats beside the looks, so a slow `claude agents` never stales it
FRESH = 4 * BEAT  # seconds a heartbeat counts as fresh


def heartbeat_path():
    return os.path.join(work.orchestrator_dir(), "heartbeat.json")


def beat(session):
    """The watch of orchestrator session `session` runs now (in this process)."""
    core.write_json_atomic(heartbeat_path(), {"at": time.time(), "session": session, "pid": os.getpid()})


def seen_path():
    return os.path.join(work.orchestrator_dir(), "watch-seen.json")


def owners():
    """The processes the watch lives for: the orchestrator's Claude Code (CLAUDE_PID, which Claude Code gives a
    monitor and a Bash command) and the watch's own parent. On Windows the Monitor tool's kill takes the shell and
    may leave `oke.py watch` behind: the parent gone, it must stop, so a re-armed watch can take the lock."""
    pids = [os.getppid()]
    try:
        claude = int(os.environ.get("CLAUDE_PID") or 0)
    except ValueError:
        claude = 0
    return pids + ([claude] if claude > 0 else [])


def owners_alive(pids):
    return lambda: all(core.pid_alive(p) for p in pids)


def watching(data=None):
    """Whether the registered orchestrator's watch beat within FRESH seconds."""
    data = work.load_work() if data is None else data
    hb = core.read_json(heartbeat_path(), {})
    if not isinstance(hb, dict):
        return False
    at = hb.get("at")
    # also a beat from just before its /clear: the watch takes the new id at its next look
    return (hb.get("session") in work.orchestrator_ids(data) and isinstance(at, (int, float))
            and 0 <= time.time() - at <= FRESH)


INTERVAL = 3.0  # seconds between looks
# A watch whose loop has not come round for this long is stuck, and stops beating: the longest a look can take
# (`claude agents` is killed at its timeout) and a pause, with room to spare.
PROGRESS = runtime_bg.CLAUDE_TIMEOUT + 4 * INTERVAL
OUTAGE = 180.0  # seconds the looks must have failed before that is news: a Claude Code update takes `claude` away a while
BEGINNING = 60.0  # seconds a started session may sit idle before its first word: its first turn has yet to begin
_ERROR = "\0error"  # the key in `seen` of failed looks: {"since": when they began, "said": whether it was announced}


def row_of(record, rows):
    """The row of the session of `record` (by its name or its session id), a running one first; None when none."""
    name = record.get("agent") or record.get("name")
    mine = [r for r in rows if (name and r.get("name") == name)
            or (record.get("session") and r.get("sessionId") == record.get("session"))]
    running = [r for r in mine if work.row_live(r)]
    return (running or mine or [None])[0]


def status_of(row):
    """(status, waitingFor) of a running row as `claude agents` reports it, or None when it does not run."""
    if not row or not work.row_live(row):
        return None
    status = row.get("status") or {"working": "busy", "blocked": "waiting"}.get(runtime_bg.status_of(row), "idle")
    waiting = row.get("waitingFor") if isinstance(row.get("waitingFor"), str) else None
    return status, waiting


def state_line(state):
    if state is None:
        return u"stopped"
    status, waiting = state
    return u"%s (%s)" % (status, waiting) if waiting else status


_answered = {}  # transcript path -> (its size, transcript.answered of it): read again only once it grew


def answered(path):
    """transcript.answered, kept while the transcript does not grow."""
    try:
        size = os.path.getsize(path)
    except (OSError, TypeError):
        return None
    if _answered.get(path, (None,))[0] != size:
        _answered[path] = (size, transcript.answered(path))
    return _answered[path][1]


def beginning(record, path):
    """Whether the session was started just now and has said nothing yet: idle, but no turn has ended."""
    try:
        since = time.time() - time.mktime(time.strptime(record.get("started"), "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError, OverflowError):
        return False
    return 0 <= since < BEGINNING and not transcript.last_message(path)


def pending(record):
    """Whether `oke start` could not give the session its request and nothing has reached it since."""
    if not record.get("undelivered"):
        return False
    path = transcript.find(record.get("session"))
    got = transcript.read(path, work.ORCHESTRATOR_NAME)
    return not (got["message"] or got["said"] is not None or transcript.typed_messages(path))


def watched_live(data):
    """How many sessions with a switch on ran at the watch's last look; all of them before its first."""
    names = [n for n in data["sessions"] if work.any_switch(data, n)]
    kept = core.read_json(seen_path(), {})
    if isinstance(kept, dict) and kept.get("session") in work.orchestrator_ids(data) \
            and isinstance(kept.get("seen"), dict):
        names = [n for n in names if isinstance(kept["seen"].get(n), list)]  # else "exited", or never seen running
    return len(names)


def poll(seen, data=None, rows=None, error=None):
    """One look at the sessions with a switch on: a line for each change since `seen` (updated). A change is a
    session that ended a turn (idle; also one that began and ended between two looks, on a message of the
    orchestrator's), waits (on a dialog), has a new held popup, or exited; a busy session is
    news only with a held popup."""
    data = work.load_work() if data is None else data
    lines = []
    if rows is None and error is None:
        try:
            rows = work.agent_rows()
        except work.LookError as e:
            error = e
    if rows is None:
        failing = seen.get(_ERROR)
        if not isinstance(failing, dict):
            failing = seen[_ERROR] = {"since": time.time(), "said": False}
        if not failing["said"] and time.time() - failing["since"] >= OUTAGE:
            lines.append(u"watch: %s" % error)
            failing["said"] = True
    if rows is not None:
        seen.pop(_ERROR, None)
    import after
    queued = after.names(data)
    for name in queued:  # whatever the switches: they say who answers it, not whether it starts
        news = None
        if after.of(data["sessions"][name]).get("failed"):  # who tried it was told
            seen[name] = "queued"
            continue
        if after.look(data, name):
            news = u"can start"
        elif rows is not None:
            news = after.stuck(data, name, lambda n, r: status_of(row_of(r, rows)) is not None)
        if news and seen.get(name) != news:
            lines.append(u"%s: %s" % (name, after.line(data, name, news if news != u"can start" else None)))
        if news or rows is not None:
            seen[name] = news or "queued"
    waiting = [n for n in sorted(data["sessions"]) if pending(work.get_session(data, n))]
    for name in waiting if rows is not None else []:
        # whatever the switches: the session is not listed while at a startup dialog, so idle means it takes input
        if status_of(row_of(work.get_session(data, name), rows)) == ("idle", None) and seen.get(name) != "ready":
            seen[name] = "ready"
            lines.append(u"%s: ready for its request (not delivered yet)" % name)
    watched = [n for n in sorted(data["sessions"]) if work.any_switch(data, n) and n not in waiting + queued]
    for name in list(seen):
        if name not in watched + waiting + queued and name != _ERROR:
            del seen[name]  # switched off: back on, it is news again
    for name in watched:
        if rows is None:  # what runs is unknown: the held popups are still news
            asks = held.pending_asks(name)
            known = seen.get(name)  # what it did last stays known: seen again after the failure, it is no news
            key = [known[0] if isinstance(known, list) else "unknown", [a.get("id") for a in asks]]
            if known == "exited" and not asks:
                continue
            if asks and known != key:
                lines.append(u"%s: unknown" % name + u"".join(u", held %s %s" % (a.get("kind"), a.get("id"))
                                                                 for a in asks))
            if asks or name in seen:
                seen[name] = key + (known[2:] if isinstance(known, list) else [])
            continue
        record = work.get_session(data, name)
        row = row_of(record, rows)
        state = status_of(row)
        if state is None:
            if isinstance(seen.get(name), list) or seen.get(name) == "ready":
                path = transcript.find(session_id(record, row))
                middle = not record.get("closed") and transcript.cut_off(path)
                lines.append(u"%s: exited" % name + (
                    u" in the middle of its work" + _asks(path, u"at") if middle else u""))
            if name in seen:
                seen[name] = "exited"
            continue
        asks = held.pending_asks(name)
        key, known = [list(state), [a.get("id") for a in asks], None], seen.get(name)  # lists: `seen` is kept as JSON
        if state == ("idle", None) and not asks:
            path = transcript.find(session_id(record, row))
            if beginning(record, path):
                continue
            key[2] = answered(path)
        if isinstance(known, list) and known[:2] == key[:2]:
            if key[2] is None:
                continue
            if len(known) < 3:  # kept by an OKe that did not note it: no news
                seen[name] = key
            if seen[name][2] == key[2]:
                continue
            # the rows are older than the transcript: it may just have begun that turn. The next look tells
            if known[3:] != [key[2]]:
                seen[name] = known[:3] + [key[2]]
                continue
        seen[name] = key
        if state[0] == "busy" and not asks:
            continue
        line = u"%s: %s" % (name, state_line(state))
        if state == ("idle", None):
            line += u" (turn ended)"
        for a in asks:
            line += u", held %s %s" % (a.get("kind"), a.get("id"))
        if state[0] == "waiting" and not asks:
            line += _asks(transcript.find(session_id(record, row)))
        lines.append(line)
    return lines


def _asks(path, what=u"asks the user"):
    """", asks the user: ..." of what the session at `path` waits on, "" when its transcript does not say. `what`: "at"
    for one that ended there: it may only have been running a command."""
    asks = transcript.open_calls(path)
    about = held.about_waiting(asks) if what == u"asks the user" else held.about_all(asks)
    return u", %s: %s" % (what, about) if about else u""


def start_beating(session, progressed, every=BEAT):
    """Beat the heartbeat every `every` seconds on a thread of its own, while `progressed()` (when the watch loop
    last came round) is within PROGRESS. Returns the function that stops it."""
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            if time.time() - progressed() <= PROGRESS:
                try:
                    # only while still the orchestrator: a replaced one's beat would hold for the new one
                    orch = work.load_work().get("orchestrator")
                    if isinstance(orch, dict) and orch.get("session") == session:
                        beat(session)
                except (OSError, ValueError, work.WorkError):
                    pass  # the next beat tries again
            stop.wait(every)
    threading.Thread(target=loop, daemon=True).start()
    return stop.set


ORCHESTRATE_WAIT = 15.0  # seconds `oke orchestrate` waits for the plugin's watch to beat
GONE_LOOKS = 2  # looks in a row without the orchestrator's own row before the watch stops


def wait_watching(session, seconds=None):
    """Whether a watch beats for orchestrator `session`, waiting up to ORCHESTRATE_WAIT seconds for one."""
    end = time.time() + (ORCHESTRATE_WAIT if seconds is None else seconds)
    while True:
        hb = core.read_json(heartbeat_path(), {})
        if watching() and isinstance(hb, dict) and hb.get("session") == session:
            return True
        if time.time() >= end:
            return False
        time.sleep(0.25)


def run(session, out=None, sleep=time.sleep, interval=INTERVAL, owner_alive=None):
    """The orchestrator's watch, for the whole of its Claude Code session (the plugin's monitor starts it as
    /oke:orchestrate runs). While `session` is the registered orchestrator it looks every `interval` seconds and
    prints each change, and a thread beats the heartbeat; before that, or once another session took over, it waits
    and beats nothing. After a /clear in the orchestrator it goes on under the new id. It stops when its session's process or its own parent is gone (`owner_alive`), when `claude agents` no longer
    lists the session, or at once when another watch holds its lock. An error in one look is one line;
    the watch goes on, and the next look finds that look's changes again. What it announced is kept (watch-seen.json),
    so a restart announces only what is new; while that cannot be written, a restart announces it again."""
    out = sys.stdout if out is None else out
    if owner_alive is None:
        owner_alive = owners_alive(owners())

    def say(*lines):
        for line in lines:
            out.write(line + u"\n")
        out.flush()
    lock = "watch-" + session  # held for the watch's whole life: the OS frees it when the process dies
    if not core.try_lock(lock):
        say(u"watch: another watch already runs for this session")
        return 0
    kept = core.read_json(seen_path(), {})
    try:
        ids = work.orchestrator_ids(work.load_work())
    except work.WorkError:  # the first look says so
        ids = []
    seen = kept.get("seen") if isinstance(kept, dict) and kept.get("session") in (ids if session in ids else [session]) \
        and isinstance(kept.get("seen"), dict) else {}
    progress = 0.0  # when the loop last came round as the orchestrator: the thread beats only after it
    said = None
    active = None  # None: not yet the orchestrator; True: it is; False: it was, and was replaced
    own_live, gone = False, 0
    noted = False  # whether this watch wrote what it saw: the band counts the running sessions by it
    written = json.dumps(seen, sort_keys=True)  # what watch-seen.json holds: a failed write is tried again
    stop = start_beating(session, lambda: progress)
    try:
        while owner_alive():
            try:
                data = work.load_work()
                ids = work.orchestrator_ids(data)
                if session in ids[1:]:  # a /clear gave the orchestrator a new id
                    if not core.try_lock("watch-" + ids[0]):
                        say(u"watch: another watch already runs for this session")
                        return 0
                    stop()
                    core.unlock(lock)
                    session, lock = ids[0], "watch-" + ids[0]
                    stop = start_beating(session, lambda: progress)
                    active, own_live, gone, written = None, False, 0, None
                mine = ids[:1] == [session]
                if not mine:
                    if active:
                        say(u"watch: this session is no longer the orchestrator: the watch waits")
                        active = False
                    progress = 0.0
                else:
                    if active is None or not active:
                        beat(session)
                    active = True
                    progress = time.time()
                    try:
                        rows, error = work.agent_rows(), None
                    except work.LookError as e:
                        rows, error = None, e
                    if rows is not None:
                        live = status_of(row_of({"session": session}, rows)) is not None
                        own_live = own_live or live
                        gone = 0 if live or not own_live else gone + 1
                        if gone >= GONE_LOOKS:
                            say(u"watch: the orchestrator's session no longer runs: the watch stops")
                            return 0
                    after = json.loads(json.dumps(seen))  # a look that fails midway leaves `seen` as it was
                    lines = poll(after, data, rows, error)
                    say(*lines)  # said first: only what was said counts as announced
                    seen = after
                    now = json.dumps(seen, sort_keys=True)
                    if now != written or (rows is not None and not noted):
                        core.write_json_atomic(seen_path(), {"session": session, "seen": seen})
                        written, noted = now, noted or rows is not None
                    said = None
            except (core.LockError, work.WorkError, OSError, ValueError) as e:
                if said != str(e):
                    say(u"watch: %s (the watch goes on)" % e)
                said = str(e)
            sleep(interval)
        say(u"watch: the orchestrator's session ended: the watch stops")
        return 0
    finally:
        stop()
        core.unlock(lock)


def _question_lines(questions):
    lines = []
    for q in questions if isinstance(questions, list) else []:
        if not isinstance(q, dict):
            continue
        lines.append(u"  Q: %s%s" % (q.get("question") or "", " (pick any)" if q.get("multiSelect") else ""))
        for o in q.get("options") or []:
            if isinstance(o, dict):
                desc = o.get("description")
                lines.append(u"    - %s%s" % (o.get("label") or "", u": %s" % desc if desc else ""))
    return lines


def _ask_lines(ask):
    """A popup in full, for the orchestrator to judge."""
    payload = ask.get("payload") if isinstance(ask.get("payload"), dict) else {}
    if ask.get("kind") == "permission":
        return [u"  %s %s" % (payload.get("tool_name"), json.dumps(payload.get("tool_input"), ensure_ascii=False))]
    return _question_lines(payload.get("questions"))


def _refused(path):
    """The calls the session's person refused and did not allow since, each once, with what they said. Not a plan or a
    question they sent back: that is an answer, which the session has."""
    lines = []
    for r in transcript.refusals(path):
        if r["allowed_later"] or r["ask"]["kind"] == "question" or r["ask"]["payload"].get("tool_name") == "ExitPlanMode":
            continue
        said = u" ".join(r["said"].split())
        lines.append(held.about(r["ask"]) + (u" (they said: %s)" % said if said else u""))
    return list(dict.fromkeys(lines))


WINDOW_LINES = 20  # of a dialog's window, at most


def _left_lines(record, path):
    """What a session waits on that no hook holds: its open calls, else (a dialog of Claude Code's own, such as a
    plugin recommendation) what its window shows."""
    asks = transcript.open_calls(path)
    if asks:
        questions = [a for a in asks if a["kind"] == "question"]
        asks = questions or asks
        return [u"asks the user:" if questions or len(asks) == 1 else u"asks the user one of these (the others may be "
                u"running):"] + [line for a in asks for line in _ask_lines(a)]
    screen = u""
    if record.get("runtime") == "herdr":
        screen = runtime_herdr.read_screen(record.get("pane") or record.get("agent") or record.get("name"))
    elif record.get("runtime") == "herdr-app" and record.get("pane"):
        screen = runtime_app.screen_of(record["pane"])
    shown = [line.rstrip() for line in screen.splitlines() if line.strip()][-WINDOW_LINES:]
    return [u"its window shows:"] + [u"  " + line for line in shown] if shown else []


def session_id(record, row):
    """The Claude Code session id of `record`, whose row is `row`: the row's while it runs (a /clear gives a new
    one), else the record's."""
    return (row.get("sessionId") if status_of(row) is not None else None) or record.get("session")


def digest(message):
    return hashlib.sha1(message.encode("utf-8", "replace")).hexdigest()[:16]


def leave(name):
    """Leave what session `name` asks in its last message to the person: the board shows it as theirs until it says
    something new, and `oke decisions` lists it."""
    record = work.get_session(work.load_work(), name)
    try:
        row = row_of(record, work.agent_rows())
    except work.LookError:
        row = None
    message = transcript.last_message(transcript.find(session_id(record, row)))
    asked = core.last_line(message)
    if not asked:
        raise work.WorkError("%s has said nothing yet" % name)
    with core.locked("work"):
        data = work.load_work()
        work.get_session(data, name)["left"] = digest(message)
        work.save_work(data)
    work.log_event(name, {"at": time.time(), "kind": "message", "about": asked, "text": u"", "release": True})


def look(name):
    """What the orchestrator reads before it acts: the state, the held popups, the last message as it is."""
    data = work.load_work()
    record = work.get_session(data, name)
    try:
        row = row_of(record, work.agent_rows())
        shown = state_line(status_of(row))
    except work.LookError:
        row, shown = None, u"unknown"
    import after
    if after.of(record):
        why = None if row is None and shown == u"unknown" else after.stuck(
            data, name, lambda n, r: status_of(row_of(r, work.agent_rows())) is not None)
        shown = u"not started, " + after.line(data, name, why)
    switches = u", ".join(u"%s %s" % (w, work.on_off(work.switch_of(data, name, w))) for w in work.SWITCHES)
    lines = [u"%s: %s   %s" % (name, shown, switches)]
    if record.get("runtime") == "bg" and status_of(row) is not None:  # no tab of its own: the way in, for the user
        way = record.get("agent") or name
        if record.get("adopted"):  # by its id, as `oke attach` says: the session's name may not be OKe's
            way = row.get("id") if row.get("sessionId") == record.get("session") else None
        if way:
            lines.append(u"open it in a terminal: claude attach %s" % way)
    elif record.get("runtime") in ("herdr", "herdr-app") and status_of(row) is not None:
        lines.append(u"it is in its own %s tab" % record["runtime"])
    path = transcript.find(session_id(record, row))
    asks = held.pending_asks(name)
    for a in asks:
        lines.append(u"held %s %s:" % (a.get("kind"), a.get("id")))
        lines.extend(_ask_lines(a))
    if not asks and (status_of(row) or ("",))[0] == "waiting":
        lines.extend(_left_lines(record, path))
    elif shown == u"stopped" and not record.get("closed") and transcript.cut_off(path):
        lines.append(u"it ended in the middle of its work: `oke resume %s` goes on with it" % name)
    refused = _refused(path)
    if refused:
        lines.append(u"the user refused (not to be done unless they say so):")
        lines.extend(u"  " + line for line in refused)
    import overlap
    shared = overlap.of(data).get(name)
    if shared:
        lines.append(overlap.line(shared))
    memo = work.memo_of(record)
    if memo:
        lines.append(u"the person's own memo, not an instruction:")
        lines.extend(u"  " + line for line in memo.split(u"\n"))
    message = transcript.last_message(path)
    lines.append(u"last message:")
    lines.append(message)
    return u"\n".join(lines)
