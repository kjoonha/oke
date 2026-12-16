"""Reading a Claude Code session's transcript. Python 3.8 or later.

A session's transcript is `<claude config>/projects/<folder>/<session id>.jsonl`, one JSON entry per line. OKe reads
two things from it, as they are: the session's last message (the text of its last assistant message), and the last
message another session sent it (a peer message: `origin.kind` "peer", the sender's name in `origin.name`).
"""
import calendar
import glob
import io
import json
import os
import re
import time

import core

SESSION_ID = re.compile(r"^[A-Za-z0-9-]+$")


def find(session_id):
    """The transcript of `session_id`, or None."""
    if not isinstance(session_id, str) or not SESSION_ID.match(session_id):
        return None
    found = glob.glob(os.path.join(glob.escape(core.claude_config_dir()), "projects", "*", session_id + ".jsonl"))
    return max(found, key=os.path.getmtime) if found else None


def entries(path):
    """The transcript's entries (dicts), a line that is no JSON skipped; [] when it cannot be read."""
    if not path:
        return []
    try:
        with io.open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except (IOError, OSError):
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and not e.get("isSidechain"):
            out.append(e)
    return out


def _texts(entry):
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return [content]
    return [b.get("text") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"
            and isinstance(b.get("text"), str)]


def last_message(path):
    """The text of the session's last assistant message that has any, its text blocks joined, as written."""
    found = entries(path)
    for i in range(len(found) - 1, -1, -1):
        e = found[i]
        if e.get("type") != "assistant" or not _texts(e):
            continue
        mid = (e.get("message") or {}).get("id")
        parts = []
        for other in found:
            if other.get("type") == "assistant" and mid is not None and (other.get("message") or {}).get("id") == mid:
                parts.extend(_texts(other))
        return u"\n\n".join(parts or _texts(e))
    return u""


def _seconds(stamp):
    """An ISO time of the transcript (2026-12-16T02:05:00.000Z) in seconds since the epoch, or None."""
    try:
        return float(calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")))
    except (TypeError, ValueError):
        return None


def last_from(path, sender):
    """(text, time in seconds) of the last message session `sender` sent this session, or (None, None)."""
    for e in reversed(entries(path)):
        origin = e.get("origin")
        if isinstance(origin, dict) and origin.get("kind") == "peer" and origin.get("name") == sender:
            body = origin.get("body")
            return (body if isinstance(body, str) else u""), _seconds(e.get("timestamp"))
    return None, None
