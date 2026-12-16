"""The board: one row per work session, read from work.json, the asks, last.json and the log.

A row's state, first match wins: stopped (not alive, or idle after a turn that ended in an
error), waiting (an open ask, at a dialog, or idle after a message whose last line asks
something), done (idle), working. When the live sessions cannot be listed (herdr or `claude
agents` failed): waiting for an open ask, else unknown; the header's orchestrator is unknown.
"""
import io
import json
import os

import core
import inbox
import work

LINE_MAX = 80
QUESTION_MARKS = (u"?", u"？")
DIALOG_LINE = u"waiting at a dialog"


def _first_line(text):
    for line in (text or u"").splitlines():
        if line.strip():
            return line.strip()[:LINE_MAX]
    return u""


def _last_line(text):
    lines = [l.strip() for l in (text or u"").splitlines() if l.strip()]
    return lines[-1] if lines else u""


def _last(name):
    last = core.read_json(os.path.join(work.session_dir(name), "last.json"), {})
    return last if isinstance(last, dict) else {}


def _ask_line(ask):
    payload = ask.get("payload") if isinstance(ask.get("payload"), dict) else {}
    if ask.get("kind") == "permission":
        return _first_line(u"%s wants permission" % (payload.get("tool_name") or "a tool"))
    questions = payload.get("questions")
    for q in questions if isinstance(questions, list) else []:
        if isinstance(q, dict) and q.get("question"):
            return _first_line(q["question"])
    return u"a question"


def _answer_line(entry):
    if entry.get("pass"):
        return u"passed a question to you"
    text = entry.get("text") if isinstance(entry.get("text"), str) else u""
    return (u"guess: " if entry.get("guess") is True else u"") + (_first_line(text) or u"(empty)")


def _log(name):
    """(how many answers were guesses, the orchestrator's last answer in one line or None) from log.jsonl."""
    count, last = 0, None
    try:
        with io.open(os.path.join(work.session_dir(name), "log.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if entry.get("guess") is True:
                    count += 1
                if entry.get("by") == "orchestrator" and not entry.get("macro"):
                    last = _answer_line(entry)[:LINE_MAX]
    except (IOError, OSError):
        pass
    return count, last


UNKNOWN = object()  # in place of the live agents: they could not be listed


def _look():
    try:
        return work.live_sessions()
    except work.LookError:
        return UNKNOWN


def _agent(record, agents):
    return next((a for a in agents if work.same_agent(record, a)), None)


def _state(name, agent, last, known=True):
    """(state, line) by the rules in the module text."""
    message = last.get("message") if isinstance(last.get("message"), str) else u""
    if not known:
        asks = inbox.pending_asks(name)
        return ("waiting", _ask_line(asks[0])) if asks else ("unknown", u"")
    if agent is None:
        return "stopped", u""
    status = agent.get("agent_status")
    idle = status in ("idle", "done")
    if idle and last.get("kind") == "error":  # an error clears once the session runs again
        return "stopped", _first_line(message)
    asks = inbox.pending_asks(name)
    if asks:
        return "waiting", _ask_line(asks[0])
    if status == "blocked":  # at a dialog no one answered for it (a permission at level 1, or the wait ran out)
        return "waiting", DIALOG_LINE
    if idle:
        ask = _last_line(message)
        if ask.endswith(QUESTION_MARKS):
            return "waiting", ask[:LINE_MAX]
        return "done", _first_line(message)
    return "working", u""


def _row(data, name, agents):
    record = work.get_session(data, name)
    known = agents is not UNKNOWN
    state, line = _state(name, _agent(record, agents) if known else None, _last(name), known)
    warning = record.get("warning")
    guesses, last_answer = _log(name)
    return {"name": name, "state": state, "line": line, "level": work.level_of(data, name),
            "handoff": work.handoff_of(data, name), "warning": warning if isinstance(warning, str) else None,
            "runtime": record.get("runtime"), "guesses": guesses, "last_answer": last_answer}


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
        said = "alive" if _agent(orch, agents) is not None else "none"
    return {"orchestrator": said,
            "defaults": {"level": data["defaults"]["level"], "handoff": data["defaults"]["handoff"]}}


def board():
    """The header and the rows from one look at the live sessions."""
    data = work.load_work()
    agents = _look()
    return {"header": header(data, agents), "rows": rows(data, agents)}


def text(b):
    h = b["header"]
    out = [u"orchestrator: %s   defaults: level %d, handoff %s" % (
        h["orchestrator"], h["defaults"]["level"], "on" if h["defaults"]["handoff"] else "off")]
    if not b["rows"]:
        out.append(u"no work sessions")
    for r in b["rows"]:
        extra = u""
        if r["guesses"]:
            extra += u"  [%d guess%s]" % (r["guesses"], "" if r["guesses"] == 1 else "es")
        if r["warning"]:
            extra += u"  [warning: %s]" % _first_line(r["warning"])
        if r.get("last_answer"):
            extra += u"  [answered: %s]" % r["last_answer"]
        out.append(u"%s  %s  L%d  handoff %s  %s%s" % (r["name"], r["state"], r["level"],
                                                     "on" if r["handoff"] else "off", r["line"], extra))
    return u"\n".join(out)
