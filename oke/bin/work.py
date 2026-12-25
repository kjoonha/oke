"""Work sessions: state, switches and identity.

One work session is one plain Claude Code session in its own worktree. This module keeps
`work.json` (the orchestrator, the defaults and the sessions) and tells who is who.
"""
import io
import json
import os
import re
import time

import core
import files
import runtime_bg
import runtime_herdr

NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
SWITCHES = ("answer", "ship")  # answer: the orchestrator answers a session up to its handoff; ship: the handoff
FORMER_SWITCHES = {"before": "answer", "after": "ship"}  # their names until 1.x, still read from work.json
ORCHESTRATOR_NAME = "oke-orchestrator"  # what work sessions know the orchestrator by; the board mod names it so
FORMER_NAME = "former-oke-orchestrator"  # what a replaced orchestrator takes, giving the name up
RECORD_FIELDS = ("request", "path", "repo", "worktree", "runtime", "session", "cwd", "answer", "ship",
                 "started", "memo", "start_commit", "span", "left", "undelivered", "queued", "closed")


class WorkError(Exception):
    pass


class LookError(WorkError):
    """The live sessions could not be listed (herdr or `claude agents` failed): whether one runs is unknown."""


HISTORY_FILES = ("log.jsonl", "released.jsonl")  # in a session's folder: what `oke decisions` reads after it is gone


def work_path():
    return os.path.join(core.oke_home(), "work.json")


def session_dir(name):
    return os.path.join(core.oke_home(), "work", name)


def orchestrator_dir():
    return os.path.join(core.oke_home(), "orchestrator")


def default_work():
    return {"orchestrator": None, "defaults": {"answer": False, "ship": False}, "sessions": {}}


def _saved_work():
    """What work.json holds; {} only when there is no file. WorkError when it is there but cannot be read: taken for
    empty, the next save would write over every session's record."""
    try:
        saved = json.loads(files.read_text(work_path()))
        if not isinstance(saved, dict) or not isinstance(saved.get("sessions", {}), dict):
            raise ValueError("not OKe's object of sessions")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:  # ValueError: not UTF-8 or not JSON
        raise WorkError("cannot read %s (%s): it was left as it is. Close what holds it, or repair or move it away, "
                        "then try again" % (work_path(), e))
    return saved


def load_work():
    data = default_work()
    data.update(_saved_work())
    for record in [data.get("defaults")] + list((data.get("sessions") or {}).values()):
        if isinstance(record, dict):
            for old, new in FORMER_SWITCHES.items():  # a file from before the rename; a new name already there wins
                was = record.pop(old, None)
                if new not in record and isinstance(was, bool):
                    record[new] = was
    defaults = default_work()["defaults"]
    if isinstance(data.get("defaults"), dict):
        defaults.update((k, v) for k, v in data["defaults"].items() if k in SWITCHES and isinstance(v, bool))
    data["defaults"] = defaults
    if not isinstance(data.get("sessions"), dict):
        data["sessions"] = {}
    return data


def save_work(data):
    core.write_json_atomic(work_path(), data)


def get_session(data, name):
    record = (data.get("sessions") or {}).get(name)
    if not isinstance(record, dict):
        raise WorkError("unknown session: %s" % name)
    record.setdefault("name", name)
    return record


def new_record(data, **fields):
    """A session record with every field, the switches from the defaults."""
    record = dict((k, None) for k in RECORD_FIELDS)
    for which in SWITCHES:
        record[which] = data["defaults"][which]
    record.update(fields)
    return record


def set_switch(name, which, on):
    """Switch `which` (answer: up to the handoff; ship: the handoff itself) of session `name`; `name=None`
    changes the default of new sessions."""
    if which not in SWITCHES:
        raise WorkError("a switch is answer or ship")
    if not isinstance(on, bool):
        raise WorkError("a switch is on or off")
    with core.locked("work"):
        data = load_work()
        if name is None:
            data["defaults"][which] = on
        else:
            get_session(data, name)[which] = on
        save_work(data)


MEMO_MAX = 4000  # characters
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")  # every control character but tab and newline


def set_memo(name, text):
    """Keep the person's own memo on session `name`, its lines as typed; a blank one deletes it."""
    memo = CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).rstrip()
    if len(memo) > MEMO_MAX:
        raise WorkError("a memo is at most %d characters, this one has %d: it was not saved" % (MEMO_MAX, len(memo)))
    with core.locked("work"):
        data = load_work()
        get_session(data, name)["memo"] = memo or None
        save_work(data)


def memo_of(record):
    return record.get("memo") if isinstance(record.get("memo"), str) else None


def on_off(on):
    """A switch as the person reads and types it."""
    return "on" if on else "off"


def switch_of(data, name, which):
    record = (data.get("sessions") or {}).get(name)
    on = record.get(which) if isinstance(record, dict) else None
    return on if isinstance(on, bool) else data["defaults"][which]


def queued_of(record):
    """What `oke start --after` noted of a session that has yet to start (after.py), or None. A start of it that was
    cut off (its process is gone, its reservation is still there) counts as one that failed."""
    record = record if isinstance(record, dict) else {}
    if isinstance(record.get("queued"), dict):
        return record["queued"]
    waiting = record.get("waiting")
    if record.get("start") and isinstance(waiting, dict) and not core.pid_alive(waiting.get("pid")):
        return dict(((k, v) for k, v in waiting.items() if k != "pid"), failed=True)
    return None


def folder_of(data, name):
    """The folder session `name` works in, which its permissions are not to reach out of: its worktree, else where it
    runs; None when not known."""
    record = (data.get("sessions") or {}).get(name)
    record = record if isinstance(record, dict) else {}
    tree = record.get("worktree") if isinstance(record.get("worktree"), dict) else {}
    return tree.get("path") or record.get("cwd")


def any_switch(data, name):
    """Whether the orchestrator acts for session `name` at all: a known session with a switch on."""
    if not isinstance((data.get("sessions") or {}).get(name), dict):
        return False
    return any(switch_of(data, name, which) for which in SWITCHES)


def offer_due(data, sid):
    """Whether the user of orchestrator session `sid` is still to be asked, once, if it should answer their sessions:
    never asked before, and no switch was turned on by themselves."""
    return bool(not data.get("offered") and sid and sid in orchestrator_ids(data) and not any(data["defaults"].values())
                and not any(any_switch(data, n) for n in data["sessions"]))


def same_agent(record, agent):
    """Pane ids come back after a herdr restart and herdr may not know a fresh
    session yet, so only the OKe name or an equal known session identify an agent."""
    mine_name = record.get("agent") or record.get("name")
    if mine_name and agent.get("name") == mine_name:
        return True
    mine = record.get("session")
    return bool(mine and runtime_herdr.session_of(agent) == mine)


def still_started(data, started_as, sid):
    """Whether session `sid` still is the work session `oke start` made as `started_as` (its OKE_WORK, which it keeps
    after a release): that record is there, and this session was not the one released from the name."""
    record = data["sessions"].get(started_as)
    return (isinstance(record, dict) and not record.get("adopted")
            and sid not in released_sessions(started_as, cleared=False))


def caller(env, hook_input):
    """Who runs this: ("work", name), ("orchestrator", None) or (None, None). A record of this session id, or the
    orchestrator's, goes before OKE_WORK: a released session keeps the variable and may be adopted under another name, or orchestrate; the
    variable of a released session names nothing."""
    name = (env or {}).get("OKE_WORK")
    sid = (hook_input or {}).get("session_id")
    data = load_work() if sid else {}
    for n, record in (data.get("sessions") or {}).items():
        if isinstance(record, dict) and record.get("session") == sid:
            return "work", n
    orch = data.get("orchestrator")
    if sid and isinstance(orch, dict) and orch.get("session") == sid:
        return "orchestrator", None
    if name and sid not in released_sessions(name, cleared=False):
        return "work", name
    return None, None


CLEAR_FRESH = 60  # seconds: the SessionStart of a /clear follows its SessionEnd at once; a file older is not its


CLEARED_KEPT = 10  # ids of its own an orchestrator's record keeps


def orchestrator_ids(data):
    """The orchestrator's session id, then those its /clears left behind; [] when there is no orchestrator."""
    orch = data.get("orchestrator")
    if not isinstance(orch, dict) or not orch.get("session"):
        return []
    return [orch["session"]] + (orch["cleared"] if isinstance(orch.get("cleared"), list) else [])


def carry_clear(pid, sid, started_as=None):
    """Move the work record of the session Claude Code process `pid` just cleared to its new id `sid`. bin/clear-end
    kept the old id at SessionEnd; without that file, or with a stale or broken one, nothing changes. A session
    released from `started_as` (its OKE_WORK) stays released under the new id. The orchestrator stays the orchestrator
    too. Returns the name and the record it moved (the name None: the orchestrator's), else None."""
    if not sid or not (pid or "").isdigit():
        return
    path = os.path.join(core.oke_home(), "clear", pid)
    try:
        fresh = _now() - os.path.getmtime(path) < CLEAR_FRESH
        text = files.read_text(path)
        os.remove(path)
        old = json.loads(text)["session_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return
    if not fresh or not isinstance(old, str) or not old:
        return
    if started_as and NAME.match(started_as) and old in released_sessions(started_as, cleared=False):
        log_release(started_as, [sid])
    import watch
    with core.locked("work"):
        data = load_work()
        orch = data.get("orchestrator")
        if isinstance(orch, dict) and orch.get("session") == old:
            # the ids before: the watch that runs under one goes on under the new one
            orch.update(session=sid, cleared=(orchestrator_ids(data)[1:] + [old])[-CLEARED_KEPT:])
            save_work(data)
            return None, orch
        for name, record in data["sessions"].items():
            if isinstance(record, dict) and record.get("session") == old:
                break
        else:
            return
        if record.get("undelivered") and not watch.pending(record):
            record["undelivered"] = None  # it reached the session, whose new transcript is empty
        record["session"] = sid
        save_work(data)
    log_release(name, [old], cleared=True)  # `oke decisions` still reads what was said before the /clear
    return name, record


def row_live(row):
    """A background row is live by its state; an interactive row (state null) by its own status."""
    if row.get("kind") == "interactive":
        return bool(row.get("status"))
    return bool(runtime_bg.status_of(row))


def agent_rows():
    """The `claude agents --json --all` rows; LookError when they cannot be had."""
    try:
        return [r for r in runtime_bg.BgRuntime().rows() if isinstance(r, dict)]
    except (runtime_herdr.HerdrError, ValueError) as e:
        raise LookError("cannot list the sessions: claude agents failed (%s)" % e)


def live_sessions():
    """Agents in herdr's shape: herdr's own (inside herdr) and the `claude agents --json --all` rows. LookError
    when either list cannot be had: a session missing from a failed look may well be running."""
    found = []
    if os.environ.get("HERDR_ENV") == "1":
        try:
            found.extend(runtime_herdr.list_agents())
        except (runtime_herdr.HerdrError, ValueError, AttributeError) as e:
            raise LookError("cannot tell which sessions run: herdr agent list failed (%s)" % e)
    return found + [runtime_bg.as_agent(row) for row in agent_rows() if row_live(row)]


def alive(record, agents=None):
    """Whether the session of `record` runs, among `agents` (else a fresh look; LookError when that fails)."""
    return any(same_agent(record, a) for a in (live_sessions() if agents is None else agents))


def orchestrator_alive(data, agents=None):
    orch = data.get("orchestrator")
    return isinstance(orch, dict) and alive(orch, agents)


def _now():
    return time.time()


def orchestrate(env=None):
    """Record the calling Claude Code session as the one orchestrator (replaces any earlier one)."""
    env = os.environ if env is None else env
    sid = env.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        raise WorkError("run this from inside a Claude Code session")
    pane = env.get("HERDR_PANE_ID") or None
    runtime = "herdr" if pane else "bg"
    with core.locked("work"):
        data = load_work()
        if still_started(data, env.get("OKE_WORK"), sid):
            raise WorkError("this is OKe's work session %s: run /oke:orchestrate in a session of your own"
                            % env["OKE_WORK"])
        for n, record in data["sessions"].items():
            if isinstance(record, dict) and record.get("session") == sid:
                raise WorkError("this session is OKe's work session %s: release it first (oke release %s)" % (n, n))
        ids = orchestrator_ids(data)
        data["orchestrator"] = {"session": sid, "pane": pane, "runtime": runtime, "at": _now()}
        if ids[:1] == [sid]:  # again in the same session: its watch may still have to follow a /clear
            data["orchestrator"]["cleared"] = ids[1:]
        save_work(data)
    return {"orchestrator": data["orchestrator"],
            "sessions": [dict([("name", n)] + [(w, switch_of(data, n, w)) for w in SWITCHES])
                         for n in sorted(data["sessions"])]}


def stop_orchestrating():
    """End the orchestrator's role, whichever session has it; False when none has. Work sessions go on."""
    with core.locked("work"):
        data = load_work()
        had = bool(data.get("orchestrator"))
        data["orchestrator"] = None
        save_work(data)
    return had


def log_event(name, entry):
    """Append `entry` to the log of `name`, with the session id the name has now: the log outlives the session, and
    the name may be used again."""
    path = os.path.join(session_dir(name), "log.jsonl")
    with core.locked("work"):
        try:
            record = load_work()["sessions"].get(name)
        except WorkError:  # the popup is answered already: the entry goes without a session, not lost
            record = None
        sid = record.get("session") if isinstance(record, dict) else None
        line = json.dumps(dict({"session": sid}, **entry), ensure_ascii=False) + u"\n"
        os.makedirs(session_dir(name), exist_ok=True)
        with io.open(path, "a", encoding="utf-8") as f:
            f.write(line)


def current_ids(name, record):
    """The session ids of the session `record` names now, not of an earlier one under its name: its own, and those
    each /clear left behind."""
    let_go = released_sessions(name, cleared=False)
    return [i for i in released_sessions(name) if i not in let_go] + [record.get("session")]


def _of_session(entry, record, ids):
    """Whether the log entry is of the session `record` names now. An entry from before the log named the session goes
    by time: written since this record was started."""
    if entry.get("session"):
        return entry["session"] in ids
    try:
        return entry["at"] >= time.mktime(time.strptime(record.get("started"), "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError, OverflowError):
        return True


def log_entries(name, record=None):
    """log.jsonl's entries in the order written, each with a time; a broken line is skipped. [] when there is none.
    With `record`, only those of the session it names now."""
    out = []
    ids = current_ids(name, record) if record else ()
    for line in core.read_text(os.path.join(session_dir(name), "log.jsonl")).split("\n"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("at"), (int, float)) and (not record or _of_session(e, record, ids)):
            out.append(e)
    return out


def log_release(name, ids, cleared=False):
    """Keep the session ids of a session being released: its record, which names them, is about to be deleted.
    `cleared`: an id a /clear left behind: not released, the person may /resume it."""
    at = _now()
    mark = {"cleared": True} if cleared else {}
    lines = u"".join(json.dumps(dict({"at": at, "session": i}, **mark)) + u"\n" for i in dict.fromkeys(ids) if i)
    if not lines:  # one that never started
        return
    with core.locked("work"):
        os.makedirs(session_dir(name), exist_ok=True)
        with io.open(os.path.join(session_dir(name), "released.jsonl"), "a+b") as f:
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":  # a line cut short, or edited by hand: ours starts on its own
                    lines = u"\n" + lines
            f.write(lines.encode("utf-8"))


def released_sessions(name, cleared=True):
    """The session ids kept for `name`, oldest first, each once; a broken line is skipped. Not `cleared`: only those
    let go, without the ones a /clear left behind."""
    out = []
    try:
        with io.open(os.path.join(session_dir(name), "released.jsonl"), encoding="utf-8-sig", errors="replace") as f:
            kept = f.read().split("\n")
    except OSError:
        return out
    for line in kept:
        try:
            e = json.loads(line)
            sid = e["session"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(sid, str) and sid not in out and (cleared or not e.get("cleared")):
            out.append(sid)
    return out


def has_history(name):
    """Whether `name` is a session name whose folder holds a log or a release."""
    return bool(NAME.match(name)) and any(os.path.isfile(os.path.join(session_dir(name), f)) for f in HISTORY_FILES)


def history_names():
    """Every work session's name, released ones included, sorted."""
    try:
        folders = os.listdir(os.path.join(core.oke_home(), "work"))
    except OSError:
        folders = []
    return sorted(set(load_work()["sessions"]).union(n for n in folders if has_history(n)))


def log_answer(name, ask, text, release):
    """Log the answer `text` to held ask `ask` (its dict), or that it was left to the person (`release`)."""
    import held
    log_event(name, {"at": _now(), "ask": ask.get("id"), "kind": ask.get("kind"), "about": held.about(ask),
                     "text": text, "release": release})


def answer_text(entry):
    """The answer of a log entry as a person reads it: the values alone of several questions answered at once."""
    text = entry.get("text") or u""
    if entry.get("kind") == "question":
        try:
            values = json.loads(text)
        except ValueError:
            return text
        if isinstance(values, dict):
            return u", ".join(str(x) for v in values.values() for x in (v if isinstance(v, list) else [v]))
    return text


def _question_answer(ask, text, as_json):
    questions = (ask.get("payload") or {}).get("questions")
    texts = [q.get("question") for q in questions if isinstance(q, dict)] if isinstance(questions, list) else []
    if as_json:
        try:
            obj = json.loads(text)
        except ValueError:
            raise WorkError("--json needs a JSON object of question: answer")
        if not isinstance(obj, dict) or not obj:
            raise WorkError("--json needs a JSON object of question: answer")
        if any(v is None or (isinstance(v, list) and any(x is None for x in v)) for v in obj.values()):
            raise WorkError("--json answers cannot be null: give each question its answer text")
        bad = [k for k in obj if k not in texts]
        if bad:
            raise WorkError("not a question of this ask: %s; the questions are: %s" % (
                ", ".join(repr(k) for k in bad), "; ".join(repr(t) for t in texts)))
        missing = [t for t in texts if t not in obj]
        if missing:
            raise WorkError("--json answers every question of the ask; missing: %s" % (
                "; ".join(repr(t) for t in missing)))
        return {"answers": dict((k, ", ".join(str(x) for x in v) if isinstance(v, list) else str(v))
                                for k, v in obj.items())}
    if len(texts) != 1:
        raise WorkError("this ask has %d questions; answer with --json (an object of question: answer)" % len(texts))
    return {"answers": {texts[0]: text}}


def permission_word(text):
    """allow or deny, of a permission's answer ("deny: use npm")."""
    return text.partition(":")[0].strip().lower()


def _permission_answer(text):
    word, message = permission_word(text), text.partition(":")[2]
    if word not in ("allow", "deny"):
        raise WorkError("a permission answer is allow or deny[: message]")
    out = {"behavior": word}
    if word == "deny" and message.strip():
        out["message"] = message.strip()
    return out


def closed_ask(name, ask):
    return WorkError("ask %s of %s is no longer held (answered, released, or the hook let it go): nothing was sent. "
                     "Look again: oke look %s" % (ask, name, name))


def _open_ask(name, ask):
    import held
    with core.locked("work"):
        get_session(load_work(), name)
    found = next((a for a in held.pending_asks(name) if a.get("id") == ask), None) if ask else None
    if found is None:
        raise closed_ask(name, ask)
    return found


def _check_allow(name, ask, found):
    """Refuse an allow of what is the person's (guard.reason). The hook holds no such dialog, but a switch may have
    changed since."""
    import guard
    data, asked = load_work(), found.get("payload") or {}
    why = guard.reason(asked.get("tool_name"), asked.get("tool_input"), folder_of(data, name),
                       switch_of(data, name, "ship"))
    if why:
        raise WorkError("this permission is the user's (%s): nothing was sent. Show it to them: oke answer %s --ask %s "
                        "--release" % (why, name, ask))


def answer(name, ask, text, as_json=False):
    """Answer held ask `ask` of session `name`: a permission takes allow or deny[: message], a question its answer
    (several questions: a JSON object of question: answer)."""
    import held
    found = _open_ask(name, ask)
    if found.get("kind") == "permission":
        payload = _permission_answer(text)
        if payload["behavior"] == "allow":
            _check_allow(name, ask, found)
    else:
        payload = _question_answer(found, text, as_json)
    if not held.answer_ask(name, ask, payload):
        raise closed_ask(name, ask)
    log_answer(name, found, text, False)


def release(name, ask):
    """Let held ask `ask` go: the session's own popup or dialog shows to the person at once."""
    import held
    found = _open_ask(name, ask)
    if not held.answer_ask(name, ask, {"release": True}):
        raise closed_ask(name, ask)
    log_answer(name, found, "", True)
