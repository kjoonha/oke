"""`oke watch` and `oke look`: the orchestrator's eyes. Python 3.8 or later.

The orchestrator runs `oke watch` under the Monitor tool: every few seconds it looks at `claude agents --json --all`
and the held folders of the sessions with a switch on, and prints one line per change, which wakes the orchestrator.
It refreshes a heartbeat file while it runs: a work session's hooks hold a popup only while the heartbeat is fresh
(someone is watching). `oke look <name>` is what the orchestrator then reads.
"""
import json
import os
import sys
import threading
import time

import core
import held
import runtime_bg
import runtime_herdr
import transcript
import work

BEAT = 5.0  # seconds between heartbeats: a thread beats beside the looks, so a slow `claude agents` never stales it
FRESH = 4 * BEAT  # seconds a heartbeat counts as fresh


def heartbeat_path():
    return os.path.join(work.orchestrator_dir(), "heartbeat.json")


def beat(session):
    """The watch of orchestrator session `session` runs now."""
    core.write_json_atomic(heartbeat_path(), {"at": time.time(), "session": session})


def watching(data=None):
    """Whether the registered orchestrator's watch beat within FRESH seconds."""
    data = work.load_work() if data is None else data
    orch = data.get("orchestrator")
    hb = core.read_json(heartbeat_path(), {})
    if not isinstance(orch, dict) or not isinstance(hb, dict) or not orch.get("session"):
        return False
    at = hb.get("at")
    return (hb.get("session") == orch["session"] and isinstance(at, (int, float))
            and 0 <= time.time() - at <= FRESH)


INTERVAL = 3.0  # seconds between looks
# A watch whose loop has not come round for this long is stuck, and stops beating: the longest a look can take
# (`claude agents` is killed at its timeout) and a pause, with room to spare.
PROGRESS = runtime_bg.CLAUDE_TIMEOUT + 4 * INTERVAL
_ERROR = "\0error"  # the key in `seen` of a failed look


def agent_rows():
    """The `claude agents --json --all` rows; work.LookError when they cannot be had."""
    try:
        return [r for r in runtime_bg.BgRuntime().rows() if isinstance(r, dict)]
    except (runtime_herdr.HerdrError, ValueError) as e:
        raise work.LookError("cannot list the sessions: claude agents failed (%s)" % e)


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


def poll(seen, data=None, rows=None):
    """One look at the sessions with a switch on: a line for each change since `seen` (updated). A change is a
    session that ended a turn (idle), waits (on a dialog), has a new held popup, or exited; a busy session is
    news only with a held popup."""
    data = work.load_work() if data is None else data
    lines = []
    if rows is None:
        try:
            rows = agent_rows()
        except work.LookError as e:
            if not seen.get(_ERROR):
                lines.append(u"watch: %s" % e)
            seen[_ERROR] = True
    if rows is not None:
        seen.pop(_ERROR, None)
    watched = [n for n in sorted(data["sessions"]) if work.any_switch(data, n)]
    for name in list(seen):
        if name not in watched and name != _ERROR:
            del seen[name]  # switched off: back on, it is news again
    for name in watched:
        if rows is None:  # what runs is unknown: the held popups are still news
            asks = held.pending_asks(name)
            key = ("unknown", tuple(a.get("id") for a in asks))
            if asks and seen.get(name) != key:
                lines.append(u"%s: unknown" % name + u"".join(u", held %s %s" % (a.get("kind"), a.get("id"))
                                                                 for a in asks))
            if asks or name in seen:
                seen[name] = key
            continue
        state = status_of(row_of(work.get_session(data, name), rows))
        if state is None:
            if seen.get(name) not in (None, "exited"):
                lines.append(u"%s: exited" % name)
            if name in seen:
                seen[name] = "exited"
            continue
        asks = held.pending_asks(name)
        key = (state, tuple(a.get("id") for a in asks))
        if seen.get(name) == key:
            continue
        seen[name] = key
        if state[0] == "busy" and not asks:
            continue
        line = u"%s: %s" % (name, state_line(state))
        if state == ("idle", None):
            line += u" (turn ended)"
        for a in asks:
            line += u", held %s %s" % (a.get("kind"), a.get("id"))
        lines.append(line)
    return lines


def start_beating(session, progressed, every=BEAT):
    """Beat the heartbeat every `every` seconds on a thread of its own, while `progressed()` (when the watch loop
    last came round) is within PROGRESS. Returns the function that stops it."""
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            if time.time() - progressed() <= PROGRESS:
                try:
                    beat(session)
                except (OSError, ValueError):
                    pass  # the next beat tries again
            stop.wait(every)
    threading.Thread(target=loop, daemon=True).start()
    return stop.set


def run(session, out=None, sleep=time.sleep, interval=INTERVAL):
    """Look every `interval` seconds and print each change, while a thread beats the heartbeat, until another
    session is the orchestrator. An error in one look is one line, and the watch goes on."""
    out = sys.stdout if out is None else out
    seen = {}
    progress = [time.time()]
    said = [None]
    beat(session)
    stop = start_beating(session, lambda: progress[0])
    try:
        while True:
            progress[0] = time.time()
            try:
                data = work.load_work()
                orch = data.get("orchestrator")
                if not isinstance(orch, dict) or orch.get("session") != session:
                    out.write(u"watch: this session is no longer the orchestrator: the watch stops\n")
                    out.flush()
                    return 0
                lines = poll(seen, data)
                said[0] = None
            except (core.LockError, OSError, ValueError) as e:
                lines = [] if said[0] == str(e) else [u"watch: %s (the watch goes on)" % e]
                said[0] = str(e)
            for line in lines:
                out.write(line + u"\n")
            out.flush()
            sleep(interval)
    finally:
        stop()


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


def look(name):
    """What the orchestrator reads before it acts: the state, the held popups, the last message as it is."""
    data = work.load_work()
    record = work.get_session(data, name)
    try:
        row = row_of(record, agent_rows())
        state = status_of(row)
        shown = state_line(state)
    except work.LookError:
        row, state, shown = None, None, u"unknown"
    switches = u", ".join(u"%s %s" % (w, "on" if work.switch_of(data, name, w) else "off") for w in work.SWITCHES)
    lines = [u"%s: %s   %s" % (name, shown, switches)]
    for a in held.pending_asks(name):
        payload = a.get("payload") if isinstance(a.get("payload"), dict) else {}
        lines.append(u"held %s %s:" % (a.get("kind"), a.get("id")))
        if a.get("kind") == "permission":
            lines.append(u"  %s %s" % (payload.get("tool_name"), json.dumps(payload.get("tool_input"),
                                                                            ensure_ascii=False)))
        else:
            lines.extend(_question_lines(payload.get("questions")))
    sid = (row or {}).get("sessionId") if state is not None else None
    message = transcript.last_message(transcript.find(sid or record.get("session")))
    lines.append(u"last message:")
    lines.append(message)
    return u"\n".join(lines)
