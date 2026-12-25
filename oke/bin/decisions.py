"""What the orchestrator decided for the work sessions, and on what. Python 3.8 or later.

Two sources, joined by time: the answers to held popups (the session's log.jsonl), and from its transcript the
messages the orchestrator sent the session and the calls the person refused. A released session has no record left: its ids were kept in its folder. Nothing is
summed up: each question and answer is shown as it was.
"""
import datetime
import re
import time

import core
import held
import transcript
import watch
import work

LINE_MAX = 200
AGO = re.compile(r"^(\d+)([dhm])$")
CLOCK = re.compile(r"^(\d{1,2}):(\d\d)$")
DAY = re.compile(r"^(?:(\d{4})-)?(\d\d)-(\d\d)(?: (\d{1,2}):(\d\d))?$")


def entries(name, since=None):
    """One session's decisions, oldest first: {"at", "kind": permission, question or message (None: not recorded),
    "about": one line or None, "text", "release": left to the person, "refused": only when the person refused it}. Of the session that has the name now, not of an
    earlier one; of every one when none has it. `since`: seconds; nothing earlier."""
    record = (work.load_work()["sessions"]).get(name)
    if not isinstance(record, dict) and not work.has_history(name):
        raise work.WorkError("unknown session: %s" % name)
    rows = _rows() if isinstance(record, dict) else []
    return _since(_entries(name, record, rows, set(), only=isinstance(record, dict)), since)


def all_entries(since=None):
    """Every session's decisions, released ones included, each with its "name"."""
    sessions = work.load_work()["sessions"]
    rows = _rows()
    read = set()  # a session id under two names (adopted again) is read once, for the name that is registered
    out = []
    for name in sorted(work.history_names(), key=lambda n: n not in sessions):
        out.extend(dict(e, name=name) for e in _entries(name, sessions.get(name), rows, read))
    return _since(sorted(out, key=lambda e: e["at"]), since)


def _rows():
    try:
        return work.agent_rows()
    except work.LookError:
        return []  # what runs is unknown: the record's own session id


def _entries(name, record, rows, read, only=False):
    """`only`: those of the session `record` names now."""
    out = [{"at": e["at"], "kind": e.get("kind"), "about": e.get("about"), "text": e.get("text") or u"",
            "release": bool(e.get("release"))} for e in work.log_entries(name, record if only else None)]
    ids = work.current_ids(name, record) if only else work.released_sessions(name)
    if isinstance(record, dict):
        record.setdefault("name", name)
        ids.append(watch.session_id(record, watch.row_of(record, rows)))
    for sid in ids:
        if sid in read:
            continue
        read.add(sid)
        path = transcript.find(sid)
        for r in transcript.refusals(path):
            if r["at"] is not None:
                out.append({"at": r["at"], "kind": r["ask"]["kind"], "about": held.about(r["ask"]), "text": r["said"],
                            "release": False, "refused": True})
        for m in transcript.messages_from(path, work.ORCHESTRATOR_NAME):
            if m["at"] is not None:
                out.append({"at": m["at"], "kind": "message", "about": core.last_line(m["after"])[:LINE_MAX] or None,
                            "text": m["text"], "release": False})
    return sorted(out, key=lambda e: e["at"])


def _since(found, since):
    return found if since is None else [e for e in found if e["at"] >= since]


def since(word, now=None):
    """The time (seconds) `--since word` means: 2d, 8h or 30m ago, the latest 23:00 that has passed, 12-22 or
    2026-12-22 at midnight or at a time. Local time."""
    now = time.time() if now is None else now
    try:
        found = _parse_since(word.strip(), now)
    except (ValueError, OverflowError, OSError):
        found = None
    if found is None or found < 0:
        raise work.WorkError("--since takes 2d, 8h, 30m, 23:00, 12-22, 2026-12-22, or a date with a time: "
                             "\"12-22 23:00\" (not %r)" % str(word))
    return found


def _parse_since(word, now):
    ago, clock, day = AGO.match(word), CLOCK.match(word), DAY.match(word)
    today = datetime.datetime.fromtimestamp(now)
    if ago:
        return now - int(ago.group(1)) * {"d": 86400, "h": 3600, "m": 60}[ago.group(2)]
    if clock:
        at = today.replace(hour=int(clock.group(1)), minute=int(clock.group(2)), second=0, microsecond=0)
        if at.timestamp() > now:
            at -= datetime.timedelta(days=1)
        return at.timestamp()
    if not day:
        return None
    year, month, date, hour, minute = (None if g is None else int(g) for g in day.groups())
    rest = (month, date, hour or 0, minute or 0)
    if year is not None:
        return datetime.datetime(year, *rest).timestamp()
    at = datetime.datetime(today.year, *rest)
    return (at if at.timestamp() <= now else datetime.datetime(today.year - 1, *rest)).timestamp()


def _answer(entry):
    if entry.get("refused"):
        said = core.first_line(entry["text"])[:LINE_MAX]
        return u"you refused it" + (u": " + said if said else u"")
    if entry["release"]:
        return u"left to you"
    return core.first_line(work.answer_text(entry))[:LINE_MAX]


def text(found, cut=None):
    """One line each; an entry with a "name" shows it. `cut`: the --since time."""
    if not found:
        return u"no decisions yet" if cut is None else u"no decisions since %s" % _stamp(cut)
    width = max(len(e.get("name", u"")) for e in found)
    return u"\n".join(u"%s  %s%-10s  %s -> %s" % (
        _stamp(e["at"]), u"%-*s  " % (width, e["name"]) if width else u"", e["kind"] or u"",
        e["about"] or u"(not recorded)", _answer(e)) for e in found)


def _stamp(at):
    return time.strftime("%m-%d %H:%M", time.localtime(at))
