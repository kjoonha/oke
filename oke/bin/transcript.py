"""Reading a Claude Code session's transcript. Python 3.8 or later.

A session's transcript is `<claude config>/projects/<folder>/<session id>.jsonl`, one JSON entry per line. OKe reads
from it, as they are: the session's last message (the text of its last assistant message), the last message another
session sent it (a peer message: `origin.kind` "peer", the sender's name in `origin.name`), the calls it waits on, and
the ones its person refused.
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


BLOCK = 1 << 16  # bytes read at a time, from the end
PEER_SCAN_MAX = 8 << 20  # bytes a search for a peer's message reads back at most: older than that is stale news


def backwards(path, limit=None, sidechain=False):
    """The transcript's entries (dicts), last first, read from the end of the file in blocks; a line that is no JSON
    and a subagent's (sidechain) entry are skipped. Nothing when it cannot be read. `limit`: stop after reading
    about that many bytes. `sidechain`: `path` is a subagent's own transcript, whose entries are all marked so."""
    if not path:
        return
    try:
        f = io.open(path, "rb")
    except (IOError, OSError):
        return
    with f:
        try:
            pos = f.seek(0, os.SEEK_END)
        except (IOError, OSError):
            return
        rest = b""
        done = 0
        while pos > 0 and (limit is None or done < limit):
            size = min(BLOCK, pos)
            pos -= size
            f.seek(pos)
            chunk = f.read(size)
            done += len(chunk)
            lines = (chunk + rest).split(b"\n")
            rest = lines.pop(0)  # maybe the end of a line that started before this block
            for line in reversed(lines):
                e = _entry(line, sidechain)
                if e is not None:
                    yield e
        if pos == 0:
            e = _entry(rest, sidechain)
            if e is not None:
                yield e


def _entry(line, sidechain=False):
    """The entry in `line`, None when it is none or a subagent's. Its message is a dict and its content text or a list,
    whatever the line says."""
    if not line.strip():
        return None
    try:
        e = json.loads(line.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(e, dict) or e.get("isSidechain") and not sidechain:
        return None
    if "message" in e and not isinstance(e["message"], dict):
        e["message"] = {}
    if e.get("message") and not isinstance(e["message"].get("content"), (str, list, type(None))):
        e["message"]["content"] = None
    return e


def _texts(entry):
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return [content]
    return [b.get("text") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"
            and isinstance(b.get("text"), str)]


# What Claude Code itself writes as a user entry marked origin human: a typed slash command (`<command-name>`, with
# `<command-message>` and `<command-args>`), a local command's output or caveat, and a `!` shell line and its output.
COMMAND_RECORD = re.compile(r"^\s*<(command-(name|message|args)|local-command-[a-z-]+|bash-[a-z-]+)>")

INTERRUPTED = "[Request interrupted by user"


def typed_messages(path):
    """What the person typed in the session, oldest first: the text of each user entry whose origin is missing (a
    session run with `claude -p` or in the background writes typed prompts with no origin) or `origin.kind` "human"
    (an interactive session). Not an entry of another origin kind (peer, task-notification, ...), a tool result, a
    skill expansion (isMeta), a compact summary, a transcript-only entry (isVisibleInTranscriptOnly), a subagent's
    entry, an interruption marker ("[Request interrupted by user..."), nor a record of a slash command, local
    command or `!` shell line. [] when unreadable."""
    out = []
    try:
        with open(path, "rb") as f:
            for line in f:
                e = _entry(line)
                if not e or e.get("type") != "user" or e.get("isMeta") or e.get("isCompactSummary") \
                        or e.get("isVisibleInTranscriptOnly"):
                    continue
                origin = e.get("origin")
                if origin is not None and not (isinstance(origin, dict) and origin.get("kind") == "human"):
                    continue
                t = u"\n\n".join(x for x in _texts(e) if x.strip())
                if t and not (COMMAND_RECORD.match(t) or u"<command-name>" in t
                              or t.lstrip().startswith(INTERRUPTED)):
                    out.append(t)
    except (OSError, TypeError):
        return []
    return out


def started_at(path):
    """When the session began: the time (seconds) of its transcript's first entry that has one, or None."""
    try:
        with open(path, "rb") as f:
            for line in f:
                at = _seconds((_entry(line) or {}).get("timestamp"))
                if at is not None:
                    return at
    except (OSError, TypeError):
        pass
    return None


def _peer_message(entry, sender):
    """What session `sender` sent in `entry`, or None when it is no message of its."""
    origin = entry.get("origin")
    if not (isinstance(origin, dict) and origin.get("kind") == "peer" and origin.get("name") == sender):
        return None
    body = origin.get("body")
    return body if isinstance(body, str) else u""


def messages_from(path, sender):
    """Every message session `sender` sent this session, oldest first: {"at": its time in seconds or None, "text",
    "after": the text of the session's last assistant message before it, or ""}. [] when unreadable."""
    out = []
    mid, parts = None, []
    try:
        with open(path, "rb") as f:
            for line in f:
                e = _entry(line)
                if not e:
                    continue
                if e.get("type") == "assistant" and _texts(e):
                    this = (e.get("message") or {}).get("id")
                    if this is None or this != mid:
                        mid, parts = this, []
                    parts.extend(_texts(e))
                said = _peer_message(e, sender)
                if said is not None:
                    out.append({"at": _seconds(e.get("timestamp")), "text": said, "after": u"\n\n".join(parts)})
    except (OSError, TypeError):
        return []
    return out


def _interruption(entry):
    """Whether `entry` marks that the person interrupted the session."""
    return entry.get("type") == "user" and any(t.lstrip().startswith(INTERRUPTED) for t in _texts(entry))


# What Claude Code writes as an assistant entry of model "<synthetic>" when there was nothing to answer, such as on a
# resume: the session said nothing, so it did not stop anew.
NO_RESPONSE = "No response requested."


def _stop(entry):
    """Whether the session stopped at `entry`: an assistant entry of its own, or the person's interruption."""
    if entry.get("type") != "assistant":
        return _interruption(entry)
    return not ((entry.get("message") or {}).get("model") == "<synthetic>" and _texts(entry) == [NO_RESPONSE])


def read(path, sender=None):
    """One pass from the end of the transcript: {"message": the text of the session's last assistant message that
    has any, its text blocks joined as written; "said", "said_at": the last message `sender` sent this session and
    its time (seconds), or None; "stopped_at": when the session stopped: the time of its last assistant entry (text
    or tool call), or of a later interruption by the person, or None}."""
    out = {"message": u"", "said": None, "said_at": None, "stopped_at": None}
    mid, parts, message_done = None, [], False
    for e in backwards(path, PEER_SCAN_MAX if sender else None):
        if not message_done and e.get("type") == "assistant":
            this = (e.get("message") or {}).get("id")
            if mid is None and _texts(e):
                mid, parts = this, list(reversed(_texts(e)))
                if mid is None:
                    message_done = True
            elif mid is not None:
                if this == mid:
                    parts.extend(reversed(_texts(e)))
                else:
                    message_done = True
        if out["stopped_at"] is None and _stop(e):
            out["stopped_at"] = _seconds(e.get("timestamp"))
        said = _peer_message(e, sender) if sender and out["said"] is None else None
        if said is not None:
            out["said"], out["said_at"] = said, _seconds(e.get("timestamp"))
        if message_done and (not sender or out["said"] is not None):
            break
    out["message"] = u"\n\n".join(reversed(parts))
    return out


def answered(path):
    """When (seconds) another session last sent this one a message, once this one said something after it; None before
    that, or when there is no such message. Any session: the orchestrator writes under its old name until the board
    mod renamed it. A subagent's hand-back is no such message."""
    spoke = False
    for e in backwards(path, PEER_SCAN_MAX):
        origin = e.get("origin")
        if isinstance(origin, dict) and origin.get("kind") == "peer" and not origin.get("senderTaskId") \
                and not origin.get("handback"):
            return _seconds(e.get("timestamp")) if spoke else None
        spoke = spoke or (e.get("type") == "assistant" and any(t.strip() for t in _texts(e)))
    return None


def _blocks(entry, kind):
    content = (entry.get("message") or {}).get("content")
    return [b for b in content if isinstance(b, dict) and b.get("type") == kind
            and isinstance(b.get("tool_use_id" if kind == "tool_result" else "id"), (str, type(None)))
            ] if isinstance(content, list) else []


def _ask(call):
    """A tool call in the shape of a held popup (held.py): what held.subjects reads."""
    given = call.get("input") if isinstance(call.get("input"), dict) else {}
    if call.get("name") == "AskUserQuestion":
        return {"kind": "question", "payload": {"questions": given.get("questions")}}
    return {"kind": "permission", "payload": {"tool_name": call.get("name"), "tool_input": given}}


def _is_word(entry):
    """Whether user entry `entry` is a message or a tool result, not one of Claude Code's own records."""
    if entry.get("type") != "user" or entry.get("isCompactSummary") or entry.get("isVisibleInTranscriptOnly"):
        return False
    if isinstance(entry.get("origin"), dict) and entry["origin"].get("kind") == "peer":
        return True  # marked isMeta too
    return not entry.get("isMeta") and not any(COMMAND_RECORD.match(t) or u"<command-name>" in t for t in _texts(entry))


def open_calls(path):
    """The tool calls of the session's last message that have no result, in its order, as held popups (_ask): what a
    waiting session waits on (one of them; the others may be running), or what an ended one was in the middle of. For
    a subagent at a call of its own, that call."""
    out = []
    for at, call in _open(path):
        inside = _open_inside(path, at) if call.get("name") in ("Agent", "Task") else []
        out.extend(c for c in inside or [call] if c not in out)
    return [_ask(c) for c in out]


def _open(path, sidechain=False):
    """[(when it was made, the call)] of the last message's calls without a result."""
    out, have, mid = [], set(), None
    for e in backwards(path, PEER_SCAN_MAX, sidechain):
        if e.get("type") == "assistant":
            this = (e.get("message") or {}).get("id")
            if mid is not None and this != mid:
                break
            mid = this
            out.extend((_seconds(e.get("timestamp")), c) for c in reversed(_blocks(e, "tool_use"))
                       if c.get("id") not in have)
        elif _is_word(e):
            results = _blocks(e, "tool_result")
            if not results:
                break  # said something since: nothing is open
            have.update(r.get("tool_use_id") for r in results)
    return out[::-1]


def _open_inside(path, since):
    """The open calls of the session's subagents that wrote after `since` (seconds, or None)."""
    out = []
    for sub in sorted(glob.glob(os.path.join(glob.escape(path[:-len(".jsonl")]), "subagents", "*.jsonl"))):
        try:
            if since is None or os.path.getmtime(sub) >= since:
                out.extend(c for _, c in _open(sub, sidechain=True))
        except OSError:
            pass
    return out


# how Claude Code tells the session that its person refused a call (seen live, 2.1.358); a refusal of auto mode's own
# check, and a command that failed, read otherwise
REFUSED = "The user doesn't want to proceed with this tool use."
REFUSED_WORDS = "the user said:"


def _refusal(result):
    """What the person said as they refused the call `result` answers ("" for nothing), None when it is no refusal."""
    content = result.get("content")
    if isinstance(content, list):
        content = u"\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    if not result.get("is_error") or not isinstance(content, str) or not content.startswith(REFUSED):
        return None
    return content.partition(REFUSED_WORDS)[2].strip()


def _same(one, other):
    """Whether two calls ask for the same thing: Claude words a command's description anew each time."""
    def bare(ask):
        payload = dict(ask["payload"])
        if isinstance(payload.get("tool_input"), dict):
            payload["tool_input"] = {k: v for k, v in payload["tool_input"].items() if k != "description"}
        return ask["kind"], payload
    return bare(one) == bare(other)


def refusals(path):
    """The calls the session's person refused, oldest first: {"at": seconds or None, "ask": the call as a held popup,
    "said": their words or "", "allowed_later": whether the same call ran after that}. [] when unreadable."""
    calls, out = {}, []
    try:
        with open(path, "rb") as f:
            for line in f:
                e = _entry(line)
                if not e:
                    continue
                for c in _blocks(e, "tool_use"):
                    calls[c.get("id")] = _ask(c)
                for r in _blocks(e, "tool_result"):
                    ask, said = calls.pop(r.get("tool_use_id"), None), _refusal(r)
                    if ask and said is not None:
                        out.append({"at": _seconds(e.get("timestamp")), "ask": ask, "said": said, "allowed_later": False})
                    elif ask and not r.get("is_error"):
                        for was in out:
                            was["allowed_later"] = was["allowed_later"] or _same(was["ask"], ask)
    except (OSError, TypeError):
        return []
    return out


def cut_off(path):
    """Whether the session's transcript ends in the middle of a turn: at a call without a result, or at a message or
    a result it has not answered, or at an API error. Not at what its person interrupted or refused."""
    for e in backwards(path, PEER_SCAN_MAX):
        if e.get("type") == "assistant":
            return e.get("isApiErrorMessage") is True or bool(_open(path))
        if _is_word(e):
            return not _interruption(e) and all(_refusal(r) is None for r in _blocks(e, "tool_result"))
    return False


def last_message(path):
    """The text of the session's last assistant message that has any, its text blocks joined, as written."""
    return read(path)["message"]


def _seconds(stamp):
    """An ISO time of the transcript (2026-12-16T02:05:00.250Z) in seconds since the epoch, its fraction kept, or
    None."""
    try:
        whole = float(calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")))
    except (TypeError, ValueError):
        return None
    m = re.match(r"\.(\d+)", stamp[19:])
    return whole + (float("0." + m.group(1)) if m else 0.0)
