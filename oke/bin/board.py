"""The board: one row per work session. Python 3.8 or later.

A row shows what is there, judged by nothing else: the state and what it waits for as `claude agents` reports it
(busy, idle, waiting; stopped when the session does not run; unknown when the sessions cannot be listed), the
session's last message as it is (from its transcript), a held popup, the two switches, the orchestrator's last
message to it (a message it sent, or an answer to a held popup, whichever came last) and how to go to it. A row that
needs the person also says since when (its transcript).
"""
import os
import time

import after
import config
import core
import diff
import held
import overlap
import runtime_app
import runtime_herdr
import transcript
import usage
import watch
import work

LINE_MAX = 80
# the pane's headings (hooks/board.tsx: GROUPS), in its order; `done` is one line at the end
HEADINGS = (("needs_you", u"NEEDS YOU"), ("orchestrator", u"FOR THE ORCHESTRATOR"), ("working", u"WORKING"),
            ("queued", u"WAITING FOR ANOTHER"))


def _ago(at, now):
    """How long ago `at` was, from `now` (both seconds since the epoch): 12s, 4m, 3h, 2d, as the pane writes it."""
    s = int(max(0.0, now - at) + 0.5)
    for unit, size in ((u"d", 86400), (u"h", 3600), (u"m", 60)):
        if s >= size:
            return u"%d%s" % (s // size, unit)
    return u"%ds" % s


def _held_line(ask):
    return held.subjects(ask)[0][:LINE_MAX]


def _answer_line(e):
    """One line on the log entry of an answer to a held popup; one from before the log said what it was about
    (no `about`) names the answer alone."""
    about, text = e.get("about"), core.first_line(work.answer_text(e))[:LINE_MAX]
    if e.get("release"):
        return u"left to you: %s" % about if about else u"released a held popup to you"
    if not about:
        return u"answered a held popup: %s" % text
    if e.get("kind") == "permission":
        return u"%s %s" % (u"denied" if work.permission_word(text) == "deny" else u"allowed", about)
    return u"answered %s: %s" % (about, text)


def _last_answer(name, record):
    """(time, one line) of the orchestrator's last answer to a held popup of this session, or (None, None)."""
    last = (None, None)
    for e in work.log_entries(name, record):
        last = (e["at"], _answer_line(e)[:LINE_MAX])
    return last


def _orchestrator_said(name, record, sent, sent_at):
    """(one line, when) of the later, by full time, of the orchestrator's last message to the session and its last
    popup answer; (None, None) when it said neither."""
    answered_at, answered = _last_answer(name, record)
    if answered is not None and (sent is None or (sent_at or 0) <= answered_at):
        return answered, float(answered_at)
    return (core.first_line(sent)[:LINE_MAX], float(sent_at) if sent_at is not None else None) if sent is not None else (None, None)


def _group(data, name, status, asks, message=u""):
    """Whose turn it is: needs_you (only the person will answer), orchestrator (a switch is on, the watch runs and
    the session waits on it: a held popup, or an ended turn), working (busy, no popup held), done (not running). One that waits to start: _queued."""
    if status == "stopped":
        return "done"
    if asks:  # before busy: a session shows busy while its hook holds the popup
        return "orchestrator"  # a popup is held only for a watching orchestrator
    if status in ("busy", "unknown"):
        return "working"
    left = data["sessions"][name].get("left")
    if status == "idle" and left and left == watch.digest(message):
        return "needs_you"  # the orchestrator left what it asks to the person (`oke leave`)
    if status == "idle" and work.any_switch(data, name) and watch.watching(data):
        return "orchestrator"
    return "needs_you"  # a popup shown to the person, or an ended turn nobody else answers


def _queued(data, name, rows):
    """(group, one line) of a session that waits to start after another."""
    why = after.stuck(data, name, lambda n, r: rows is UNKNOWN or watch.status_of(watch.row_of(r, rows)) is not None)
    line = after.line(data, name, why)
    if why:
        return "needs_you", line
    if not watch.watching(data):
        return "needs_you", line + u", but no orchestrator watches"
    return "orchestrator" if after.of(data["sessions"][name])["done"] else "queued", line


UNKNOWN = object()  # in place of the rows: the sessions could not be listed


def _look():
    try:
        return work.agent_rows()
    except work.LookError:
        return UNKNOWN


def _still_open(record, name):
    """Whether the terminal of session `name` is still there in herdr or herdr-app; True when that cannot be told."""
    try:
        if record.get("runtime") == "herdr-app":
            return runtime_app.of_session(record, name) is not None
        return any(a.get("name") == name for a in runtime_herdr.list_agents())
    except (runtime_herdr.HerdrError, ValueError, AttributeError):
        return True


def _asks(left, cut_off, status):
    """What the row says the session waits on, or was at when it was cut off: one line each."""
    if cut_off:
        return [held.about(a) for a in left]
    return [held.about_waiting(left)] if left and status == "waiting" else []


def _line(undelivered, cut_off, asks, message):
    """The session in one line."""
    if undelivered:
        return u"request not delivered"
    if cut_off:
        return u"ended in the middle of its work"
    return u"? %s" % held.about_waiting(asks)[:LINE_MAX] if asks else core.last_line(message)[:LINE_MAX]


def _row(data, name, rows, overlaps):
    record = work.get_session(data, name)
    agent = watch.row_of(record, rows) if rows is not UNKNOWN else None
    state = watch.status_of(agent) if rows is not UNKNOWN else None
    if rows is UNKNOWN:
        status, waiting = "unknown", None
    elif state is None:
        status, waiting = "stopped", None
    else:
        status, waiting = state
    undelivered = watch.pending(record)
    if undelivered and status == "stopped" and _still_open(record, name):
        status, waiting = "waiting", "request not delivered"  # not listed while at a startup dialog
    sid = watch.session_id(record, agent)
    path = transcript.find(sid)
    got = transcript.read(path, work.ORCHESTRATOR_NAME)
    message = got["message"]
    asks = held.pending_asks(name)
    said, said_at = _orchestrator_said(name, record, got["said"], got["said_at"])
    group = _group(data, name, status, asks, message)
    left = transcript.open_calls(path) if status in ("waiting", "stopped") and not asks else []
    cut_off = status == "stopped" and not record.get("closed") and transcript.cut_off(path)
    if cut_off:
        group = "needs_you"
    if after.of(record):
        status, waiting = "queued", None
        group, message = _queued(data, name, rows)
    if undelivered and status != "stopped":
        group = "needs_you"
    return {"name": name, "state": status, "group": group, "waiting_for": waiting, "message": message,
            "line": _line(undelivered, cut_off, status == "waiting" and left, message), "asks": _asks(left, cut_off, status),
            "cut_off": cut_off, "held": _held_line(asks[0]) if asks else None,
            "answer": work.switch_of(data, name, "answer"), "ship": work.switch_of(data, name, "ship"),
            "adopted": record.get("adopted") is True,
            "orchestrator_said": said, "said_at": said_at, "runtime": record.get("runtime"),
            "waiting_since": got["stopped_at"] if group == "needs_you" and not undelivered else None,
            "memo": work.memo_of(record), "diff": diff.available(record),
            "overlaps": overlaps.get(name, []), "usage": usage.of(name, record, sid)}


def rows(data=None, agents=None):
    data = work.load_work() if data is None else data
    agents = _look() if agents is None else agents
    overlaps = overlap.of(data)
    return [_row(data, name, agents, overlaps) for name in sorted(data["sessions"])]


def header(data=None, agents=None):
    data = work.load_work() if data is None else data
    agents = _look() if agents is None else agents
    orch = data.get("orchestrator")
    if not isinstance(orch, dict):
        said = "none"
    elif agents is UNKNOWN:
        said = "unknown"
    else:
        said = "alive" if watch.status_of(watch.row_of(orch, agents)) is not None else "none"
    settings = config.load()
    return {"orchestrator": said, "watching": watch.watching(data), "defaults": dict(data["defaults"]),
            "theme": settings["theme"], "mascot": settings["band_mascot"], "diff_tool": diff.tool_of(settings)[0]}


def board():
    """The header and the rows from one look at the sessions."""
    data = work.load_work()
    agents = _look()
    return {"header": header(data, agents), "rows": rows(data, agents)}


def band(session_id):
    """One session's band: who it is to the orchestrator and whether it is watched. Reads work.json and the watch
    heartbeat only (every session's mod asks every few seconds), never `claude agents`. Which work session it is, is
    what its hooks go by (work.caller)."""
    data = work.load_work()
    settings = config.load()
    out = {"role": None, "name": None, "adopted": False, "state": None, "answer": False, "ship": False,
           "watched": 0, "size": settings["band_size"],
           "mascot": settings["band_mascot"], "theme": settings["theme"]}
    if not session_id:
        return out
    beating = watch.watching(data)
    orch = data.get("orchestrator")
    if isinstance(orch, dict) and orch.get("session") == session_id:
        watched = watch.watched_live(data)
        out.update(role="orchestrator", watched=watched,
                   state=("watching" if watched else "resting") if beating else "unwatched")
        return out
    name = work.caller(os.environ, {"session_id": session_id})[1]
    record = data["sessions"].get(name)
    if isinstance(record, dict):
        out.update(role="work", name=name, adopted=record.get("adopted") is True, started=record.get("started"),
                   answer=work.switch_of(data, name, "answer"), ship=work.switch_of(data, name, "ship"))
        out["state"] = ("resting" if not work.any_switch(data, name)
                        else "watching" if beating else "unwatched")
    return out


def text(b):
    h = b["header"]
    out = [u"orchestrator: %s (%s)   new sessions: answer %s, ship %s" % (
        h["orchestrator"], "watching" if h["watching"] else "not watching",
        work.on_off(h["defaults"]["answer"]), work.on_off(h["defaults"]["ship"]))]
    if not b["rows"]:
        out.append(u"No work sessions yet. Type /oke:orchestrate and say what you want done, or type /oke:adopt <name> in a "
                   u"session you already have.")
    closed = [r["name"] for r in b["rows"] if r["group"] == "done"]
    for group, heading in HEADINGS:
        mine = [r for r in b["rows"] if r["group"] == group]
        if mine:
            out += [u"", heading] + [line for r in mine for line in _row_text(r)]
    if closed:
        out += [u"", u"closed: %s" % u", ".join(closed)]
    return u"\n".join(out)


def _row_text(r):
    """The lines of one session on the text board."""
    out = []
    state = r["state"] + (u" (%s)" % r["waiting_for"] if r["waiting_for"] else u"")
    extra = u""
    if r["waiting_since"] is not None:
        extra += u"  waiting %s" % _ago(r["waiting_since"], time.time())
    if r["held"]:
        extra += u"  [held: %s]" % r["held"]
    if r["orchestrator_said"]:
        extra += u"  [orchestrator: %s]" % r["orchestrator_said"]
    out.append(u"%s  %s  answer %s  ship %s%s" % (r["name"], state, work.on_off(r["answer"]), work.on_off(r["ship"]),
                                                  extra))
    if r.get("cut_off"):
        out.append(u"    ended in the middle of its work: oke resume %s" % r["name"])
    out.extend(u"    %s: %s" % (u"was at" if r.get("cut_off") else u"asks you", about) for about in r.get("asks") or ())
    if r["overlaps"]:
        out.append(u"    " + overlap.line(r["overlaps"]))
    if r["usage"]:
        out.append(u"    " + usage.line(r["usage"]))
    if r["memo"]:
        out.append(u"    memo: " + r["memo"].replace(u"\n", u"\n" + u" " * 10))
    out.extend(u"    " + line for line in r["message"].splitlines())  # the last message as it is
    return out
