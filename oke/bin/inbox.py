"""File inbox, watcher hand-over and asks. Python 3.8 or later.

A note is one JSON file in `<dir>/inbox/`; reading it is an atomic rename into `inbox/read/`, so
of several watchers only one delivers it. The newest watcher of an inbox takes over from older ones
(`inbox/.watcher` holds its token). An ask is a question a session holds a hook open for until
the orchestrator answers it. This module imports nothing of team mode.
"""
import io
import json
import os
import random
import time

import core
import files
import work

KINDS = ("say", "answer", "question", "permission", "turn-end", "error")
_last = [0]


def owner_dir(owner):
    return work.orchestrator_dir() if owner == "orchestrator" else work.session_dir(owner)


def inbox_dir(owner):
    return os.path.join(owner_dir(owner), "inbox")


def _stamp():
    """A name that sorts in the order notes were made, even within one clock tick."""
    now = time.time_ns() if hasattr(time, "time_ns") else int(time.time() * 1e9)
    _last[0] = max(now, _last[0] + 1)
    return "%020d-%06x" % (_last[0], random.randrange(1 << 24))


def _read(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def post(owner, kind, text, sender, ask=None, macro=False):
    """Put one note in `owner`'s inbox; returns its file name."""
    note = {"kind": kind, "text": text, "sender": sender, "ask": ask, "at": time.time()}
    if macro:
        note["macro"] = True
    name = _stamp() + ".json"
    core.write_json_atomic(os.path.join(inbox_dir(owner), name), note)
    return name


def take(owner):
    """The notes this caller claimed, oldest first. A note another watcher renamed first is skipped."""
    folder = inbox_dir(owner)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        return []
    read = os.path.join(folder, "read")
    if names and not os.path.isdir(read):
        os.makedirs(read, exist_ok=True)
    notes = []
    for name in names:
        dst = os.path.join(read, name)
        try:
            os.rename(os.path.join(folder, name), dst)
        except OSError:
            continue
        note = _read(dst)
        if isinstance(note, dict):
            notes.append(note)
    return notes


def _watcher_path(owner):
    return os.path.join(inbox_dir(owner), ".watcher")


def _mine(owner, token):
    saved = _read(_watcher_path(owner))
    return not isinstance(saved, dict) or saved.get("token") == token


def wait(owner, timeout, poll=1.0):
    """Wait for notes; `[]` on timeout or when a newer watcher took over."""
    token = "%d-%s" % (os.getpid(), _stamp())
    files.write_text_atomic(_watcher_path(owner), json.dumps({"pid": os.getpid(), "token": token}))
    deadline = time.time() + timeout
    while True:
        if not _mine(owner, token):
            return []
        notes = take(owner)
        if notes:
            return notes
        left = deadline - time.time()
        if left <= 0:
            return []
        time.sleep(min(poll, left))


def render(notes):
    data = None
    parts = []
    for n in notes:
        kind, text, sender, ask = n.get("kind"), n.get("text") or "", n.get("sender"), n.get("ask")
        if kind == "say" and sender == "orchestrator":
            parts.append("[OKe] Your user's delegate (the OKe orchestrator) says: %s" % text)
        elif kind == "say":
            parts.append("[OKe] The user sent this from the OKe board: %s" % text)
        elif kind == "answer":
            parts.append("[OKe] Your user's delegate (the OKe orchestrator) answers: %s" % text)
        else:
            if data is None:
                data = work.load_work()
            parts.append(u"[OKe] Session %s \u2014 %s%s:\n%s\nLevel %s, after-handoff %s. "
                         u"Answer: oke answer %s%s --basis \"...\" [--guess] -- \"<answer>\"" % (
                             sender, kind, " (ask %s)" % ask if ask else "", text,
                             work.level_of(data, sender), "on" if work.handoff_of(data, sender) else "off",
                             sender, " --ask %s" % ask if ask else ""))
    return "\n\n".join(parts)


def asks_dir(name):
    return os.path.join(work.session_dir(name), "asks")


def _ask_path(name, ask_id):
    return os.path.join(asks_dir(name), ask_id + ".json")


def _answer_path(name, ask_id):
    return os.path.join(asks_dir(name), ask_id + ".answer.json")


def open_ask(name, kind, payload):
    ask_id = _stamp()
    core.write_json_atomic(_ask_path(name, ask_id),
                           {"id": ask_id, "kind": kind, "payload": payload, "at": time.time()})
    return ask_id


def pending_asks(name):
    try:
        names = sorted(os.listdir(asks_dir(name)))
    except OSError:
        return []
    out = []
    for n in names:
        if n.endswith(".json") and not n.endswith(".answer.json"):
            if os.path.exists(_answer_path(name, n[:-5])):
                continue
            ask = _read(os.path.join(asks_dir(name), n))
            if isinstance(ask, dict):
                out.append(ask)
    return out


def answer_ask(name, ask_id, answer):
    """Write the answer; False (and no answer file left) when the ask is already closed."""
    if not os.path.exists(_ask_path(name, ask_id)):
        return False
    core.write_json_atomic(_answer_path(name, ask_id), answer)
    if not os.path.exists(_ask_path(name, ask_id)):
        try:
            os.remove(_answer_path(name, ask_id))
        except OSError:
            pass
        return False
    return True


def wait_answer(name, ask_id, timeout, poll=0.5):
    deadline = time.time() + timeout
    while True:
        answer = _read(_answer_path(name, ask_id))
        if answer is not None:
            return answer
        left = deadline - time.time()
        if left <= 0:
            return None
        time.sleep(min(poll, left))


def close_ask(name, ask_id):
    for path in (_ask_path(name, ask_id), _answer_path(name, ask_id)):
        try:
            os.remove(path)
        except OSError:
            pass
