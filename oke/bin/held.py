"""Held popups. Python 3.8 or later.

While a work session's hook holds an AskUserQuestion or a permission request for the orchestrator, the question is
one JSON file in `work/<name>/held/<id>.json`; the orchestrator's answer is `<id>.answer.json` beside it. The hook
only records and waits: nothing is sent anywhere.
"""
import io
import json
import os
import random
import time

import core
import work

ASK_WAIT_MAX = 300  # the longest hold: well inside hooks.json's timeout, so close_ask runs (test_hooks checks)
# An ask older than this is closed, whatever its process: Claude Code has killed its hook by then (hooks.json's
# timeout is this, test_hooks checks).
ASK_STALE = ASK_WAIT_MAX + 60
_last = [0]


def held_dir(name):
    return os.path.join(work.session_dir(name), "held")


def _stamp():
    """An id that sorts in the order asks were made, even within one clock tick."""
    _last[0] = max(time.time_ns(), _last[0] + 1)
    return "%020d-%06x" % (_last[0], random.randrange(1 << 24))


def _read(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _ask_path(name, ask_id):
    return os.path.join(held_dir(name), ask_id + ".json")


def _answer_path(name, ask_id):
    return os.path.join(held_dir(name), ask_id + ".answer.json")


def open_ask(name, kind, payload, pid=None, parent=None):
    """Record a held question (`kind` question or permission) of the hook process `pid` (this one) started by
    `parent` (this one's parent); returns its id."""
    ask_id = _stamp()
    core.write_json_atomic(_ask_path(name, ask_id), {"id": ask_id, "kind": kind, "payload": payload,
                                                     "at": time.time(), "pid": pid or os.getpid(),
                                                     "parent": parent or os.getppid()})
    return ask_id


ABOUT_MAX = 200
PERMISSION_SUBJECT = ("command", "file_path", "notebook_path", "url", "path", "pattern")


def subjects(ask):
    """What the ask is about: a permission's tool and what it would run or touch, in one line; a question's
    questions, one line each."""
    payload = ask.get("payload") if isinstance(ask.get("payload"), dict) else {}
    if ask.get("kind") == "permission":
        tool = payload.get("tool_name") or "a tool"
        given = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        what = next((l for l in (core.first_line(given.get(k)) for k in PERMISSION_SUBJECT) if l), None)
        return [u"%s: %s" % (tool, what) if what else u"%s wants permission" % tool]
    questions = payload.get("questions") if isinstance(payload.get("questions"), list) else []
    lines = [core.first_line(q.get("question")) for q in questions if isinstance(q, dict)]
    return [l for l in lines if l] or [u"a question"]


def about(ask):
    """subjects(ask) in one line, as the log keeps it."""
    return u" / ".join(subjects(ask))[:ABOUT_MAX]


def about_all(asks):
    """subjects() of several asks in one line, None for none."""
    return u" / ".join(about(a) for a in asks)[:ABOUT_MAX] or None


def about_waiting(asks):
    """What a session waits on, in one line, None for nothing: its question, else its calls. Of several calls it may be
    at the dialog of any: the others may be running."""
    questions = [a for a in asks if a["kind"] == "question"]
    said = about_all(questions or asks)
    return u"one of " + said if said and not questions and len(asks) > 1 else said


def _stale(ask):
    """An ask no hook waits on: its hook process, or the one that started it, is gone (Esc kills the hook before it
    closes the ask; on Windows `sh bin/oke` stays as python's parent and may be the one killed), or it is older than
    any hold."""
    at = ask.get("at")
    if any(isinstance(ask.get(k), int) and not core.pid_alive(ask[k]) for k in ("pid", "parent")):
        return True
    return isinstance(at, (int, float)) and time.time() - at > ASK_STALE


def pending_asks(name):
    """The held asks with no answer yet, oldest first; an ask its killed hook left behind is closed here."""
    try:
        names = sorted(os.listdir(held_dir(name)))
    except OSError:
        return []
    out = []
    for n in names:
        if n.endswith(".json") and not n.endswith(".answer.json"):
            if os.path.exists(_answer_path(name, n[:-5])):
                continue
            ask = _read(os.path.join(held_dir(name), n))
            if isinstance(ask, dict):
                if _stale(ask):
                    close_ask(name, n[:-5])
                    continue
                out.append(ask)
    return out


def _ask_lock(name):
    """answer_ask and close_ask hold it: an answer is written only to an ask its hook has not closed yet, and the
    close hands the hook any answer written before it."""
    return core.locked("held-" + name)


def _remove_ask(name, ask_id):
    for path in (_ask_path(name, ask_id), _answer_path(name, ask_id)):
        try:
            os.remove(path)
        except OSError:
            pass


def answer_ask(name, ask_id, answer):
    """Write the answer; False (nothing written) when the ask is already closed, or stale. True means its hook
    gets it: from its wait, or from close_ask."""
    with _ask_lock(name):
        ask = _read(_ask_path(name, ask_id))
        if not isinstance(ask, dict) or _stale(ask):
            if isinstance(ask, dict):
                _remove_ask(name, ask_id)
            return False
        core.write_json_atomic(_answer_path(name, ask_id), answer)
        return True


def is_open(name, ask_id):
    """Whether the ask is still there (not closed by its hook or judged gone)."""
    return os.path.exists(_ask_path(name, ask_id))


def read_answer(name, ask_id):
    return _read(_answer_path(name, ask_id))


def close_ask(name, ask_id):
    """Close the ask; returns the answer written before it closed (one that came after the hook's last look), or
    None. No answer is taken after this."""
    with _ask_lock(name):
        answer = _read(_answer_path(name, ask_id))
        _remove_ask(name, ask_id)
    return answer
