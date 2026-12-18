"""The board: one row per work session. Python 3.8 or later.

A row shows what is there, judged by nothing else: the state and what it waits for as `claude agents` reports it
(busy, idle, waiting; stopped when the session does not run; unknown when the sessions cannot be listed), the
session's last message as it is (from its transcript), a held popup, the two switches, the orchestrator's last
message to it (a message it sent, or an answer to a held popup, whichever came last) and how to go to it.
"""
import io
import json
import os

import core
import held
import transcript
import watch
import work

LINE_MAX = 80


def _first_line(text):
    for line in (text or u"").splitlines():
        if line.strip():
            return line.strip()[:LINE_MAX]
    return u""


def _last_line(text):
    lines = [l.strip() for l in (text or u"").splitlines() if l.strip()]
    return lines[-1][:LINE_MAX] if lines else u""


PERMISSION_SUBJECT = ("command", "file_path", "notebook_path", "url", "path", "pattern")


def _held_line(ask):
    payload = ask.get("payload") if isinstance(ask.get("payload"), dict) else {}
    if ask.get("kind") == "permission":
        tool = payload.get("tool_name") or "a tool"
        given = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        for key in PERMISSION_SUBJECT:  # what it would run or touch, so the line says what is asked
            if isinstance(given.get(key), str) and given[key].strip():
                return _first_line(u"%s: %s" % (tool, _first_line(given[key])))
        return _first_line(u"%s wants permission" % tool)
    for q in payload.get("questions") if isinstance(payload.get("questions"), list) else []:
        if isinstance(q, dict) and q.get("question"):
            return _first_line(q["question"])
    return u"a question"


def _last_answer(name):
    """(time, one line) of the orchestrator's last answer to a held popup, or (None, None)."""
    last = (None, None)
    try:
        with io.open(os.path.join(work.session_dir(name), "log.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and isinstance(e.get("at"), (int, float)):
                    said = (u"released a held popup to you" if e.get("release")
                            else u"answered a held popup: %s" % _first_line(e.get("text")))
                    last = (e["at"], said[:LINE_MAX])
    except (IOError, OSError):
        pass
    return last


def _orchestrator_said(name, sent, sent_at):
    """(one line, when) of the later, by full time, of the orchestrator's last message to the session and its last
    popup answer; (None, None) when it said neither."""
    answered_at, answered = _last_answer(name)
    if answered is not None and (sent is None or (sent_at or 0) <= answered_at):
        return answered, float(answered_at)
    return (_first_line(sent), float(sent_at) if sent_at is not None else None) if sent is not None else (None, None)


def _group(data, name, status, asks):
    """Whose turn it is: needs_you (only the person will answer), orchestrator (a switch is on, the watch runs and
    the session waits on it: a held popup, or an ended turn), working (busy), done (not running)."""
    if status == "stopped":
        return "done"
    if status in ("busy", "unknown"):
        return "working"
    if asks:
        return "orchestrator"  # a popup is held only for a watching orchestrator
    if status == "idle" and work.any_switch(data, name) and watch.watching(data):
        return "orchestrator"
    return "needs_you"  # a popup shown to the person, or an ended turn nobody else answers


UNKNOWN = object()  # in place of the rows: the sessions could not be listed


def _look():
    try:
        return watch.agent_rows()
    except work.LookError:
        return UNKNOWN


def _row(data, name, rows):
    record = work.get_session(data, name)
    agent = watch.row_of(record, rows) if rows is not UNKNOWN else None
    state = watch.status_of(agent) if rows is not UNKNOWN else None
    if rows is UNKNOWN:
        status, waiting = "unknown", None
    elif state is None:
        status, waiting = "stopped", None
    else:
        status, waiting = state
    sid = agent.get("sessionId") if state is not None else None
    got = transcript.read(transcript.find(sid or record.get("session")), work.ORCHESTRATOR_NAME)
    message = got["message"]
    asks = held.pending_asks(name)
    said, said_at = _orchestrator_said(name, got["said"], got["said_at"])
    return {"name": name, "state": status, "group": _group(data, name, status, asks), "waiting_for": waiting, "message": message,
            "line": _last_line(message), "held": _held_line(asks[0]) if asks else None,
            "answer": work.switch_of(data, name, "answer"), "ship": work.switch_of(data, name, "ship"),
            "adopted": record.get("adopted") is True,
            "orchestrator_said": said, "said_at": said_at, "runtime": record.get("runtime")}


def rows(data=None, agents=None):
    data = work.load_work() if data is None else data
    agents = _look() if agents is None else agents
    return [_row(data, name, agents) for name in sorted(data["sessions"])]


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
    config = core.load_config()
    return {"orchestrator": said, "watching": watch.watching(data), "defaults": dict(data["defaults"]),
            "theme": theme_of(config), "mascot": mascot_of(config)}


def theme_of(config):
    return config.get("theme") if config.get("theme") in THEMES else "default"


def mascot_of(config):
    return config.get("band_mascot") if config.get("band_mascot") in MASCOTS else "cat"


def board():
    """The header and the rows from one look at the sessions."""
    data = work.load_work()
    agents = _look()
    return {"header": header(data, agents), "rows": rows(data, agents)}


BAND_SIZES = ("small", "medium", "large", "off")
# hooks/theme.ts colors them
THEMES = ("default", "claude", "mascot", "plain", "light")
# hooks/band.ts draws them
MASCOTS = ("cat", "slime", "ghost", "bunny", "heart", "star", "moon", "coffee",
           "campfire", "rocket", "tulip", "sprout", "crown", "house", "umbrella", "icecream",
           "bell", "raincloud", "note", "robot", "gift", "tree", "mushroom")


def band(session_id):
    """One session's band: who it is to the orchestrator and whether it is watched. Reads work.json and the watch
    heartbeat only (every session's mod asks every few seconds), never `claude agents`."""
    data = work.load_work()
    config = core.load_config()
    size = config.get("band_size")
    out = {"role": None, "name": None, "adopted": False, "state": None, "answer": False, "ship": False,
           "watched": 0, "size": size if size in BAND_SIZES else "medium",
           "mascot": mascot_of(config), "theme": theme_of(config)}
    if not session_id:
        return out
    beating = watch.watching(data)
    orch = data.get("orchestrator")
    if isinstance(orch, dict) and orch.get("session") == session_id:
        watched = sum(1 for n in data["sessions"] if work.any_switch(data, n))
        out.update(role="orchestrator", watched=watched,
                   state=("watching" if watched else "resting") if beating else "unwatched")
        return out
    for name in sorted(data["sessions"]):
        record = data["sessions"][name]
        if isinstance(record, dict) and record.get("session") == session_id:
            out.update(role="work", name=name, adopted=record.get("adopted") is True,
                       answer=work.switch_of(data, name, "answer"), ship=work.switch_of(data, name, "ship"))
            out["state"] = ("resting" if not work.any_switch(data, name)
                            else "watching" if beating else "unwatched")
            break
    return out


def _on_off(on):
    return "on" if on else "off"


def text(b):
    h = b["header"]
    out = [u"orchestrator: %s (%s)   new sessions: answer %s, ship %s" % (
        h["orchestrator"], "watching" if h["watching"] else "not watching",
        _on_off(h["defaults"]["answer"]), _on_off(h["defaults"]["ship"]))]
    if not b["rows"]:
        out.append(u"no work sessions")
    for r in b["rows"]:
        state = r["state"] + (u" (%s)" % r["waiting_for"] if r["waiting_for"] else u"")
        extra = u""
        if r["held"]:
            extra += u"  [held: %s]" % r["held"]
        if r["orchestrator_said"]:
            extra += u"  [orchestrator: %s]" % r["orchestrator_said"]
        out.append(u"%s  %s  answer %s  ship %s%s" % (r["name"], state, _on_off(r["answer"]), _on_off(r["ship"]),
                                                      extra))
        out.extend(u"    " + line for line in r["message"].splitlines())  # the last message as it is
    return u"\n".join(out)
