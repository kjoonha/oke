"""What the orchestrator decided for one work session, and on what. Python 3.8 or later.

Two sources, joined by time: the answers to held popups (the session's log.jsonl) and the messages the orchestrator
sent the session (its transcript). Nothing is summed up: each question and answer is shown as it was.
"""
import json
import time

import transcript
import watch
import work

LINE_MAX = 200


def entries(name):
    """The decisions, oldest first: {"at", "kind": permission, question or message (None: not recorded), "about": one
    line or None, "text", "release": left to the person}."""
    record = work.get_session(work.load_work(), name)
    out = [{"at": e["at"], "kind": e.get("kind"), "about": e.get("about"), "text": e.get("text") or u"",
            "release": bool(e.get("release"))} for e in work.log_entries(name)]
    try:
        row = watch.row_of(record, watch.agent_rows())
    except work.LookError:
        row = None  # what runs is unknown: the record's own session id
    path = transcript.find(watch.session_id(record, row))
    for m in transcript.messages_from(path, work.ORCHESTRATOR_NAME):
        if m["at"] is not None:
            out.append({"at": m["at"], "kind": "message", "about": _line(m["after"], last=True) or None,
                        "text": m["text"], "release": False})
    return sorted(out, key=lambda e: e["at"])


def _line(text, last=False):
    """The first (`last`: the last) line of `text` that is not blank, cut to LINE_MAX, or ""."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return lines[-1 if last else 0][:LINE_MAX] if lines else u""


def _answer(entry):
    if entry["release"]:
        return u"left to you"
    if entry["kind"] == "question":
        try:
            values = json.loads(entry["text"])
        except ValueError:
            values = None
        if isinstance(values, dict):  # several questions answered at once (`oke answer --json`)
            flat = [x for v in values.values() for x in (v if isinstance(v, list) else [v])]
            return _line(u", ".join(str(x) for x in flat))
    return _line(entry["text"])


def text(found):
    if not found:
        return u"no decisions yet"
    return u"\n".join(u"%s  %-10s  %s -> %s" % (
        time.strftime("%m-%d %H:%M", time.localtime(e["at"])), e["kind"] or u"", e["about"] or u"(not recorded)",
        _answer(e)) for e in found)
