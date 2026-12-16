"""Work sessions: state, levels and identity.

One work session is one plain Claude Code session in its own worktree. This module keeps
`work.json` (the orchestrator, the defaults and the sessions) and tells who is who.
"""
import io
import json
import os
import re
import time

import core
import runtime_bg
import runtime_herdr

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
LEVELS = (1, 2, 3)
RECORD_FIELDS = ("request", "path", "repo", "worktree", "runtime", "session", "cwd", "level", "handoff",
                 "started")


class WorkError(Exception):
    pass


class LookError(WorkError):
    """The live sessions could not be listed (herdr or `claude agents` failed): whether one runs is unknown."""


def work_path():
    return os.path.join(core.oke_home(), "work.json")


def session_dir(name):
    return os.path.join(core.oke_home(), "work", name)


def orchestrator_dir():
    return os.path.join(core.oke_home(), "orchestrator")


def default_work():
    return {"orchestrator": None, "defaults": {"level": 1, "handoff": False}, "sessions": {}}


def load_work():
    data = default_work()
    saved = core.read_json(work_path(), {})
    if isinstance(saved, dict):
        data.update(saved)
    defaults = default_work()["defaults"]
    if isinstance(data.get("defaults"), dict):
        defaults.update(data["defaults"])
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
    """A session record with every field, level and handoff from the defaults."""
    record = dict((k, None) for k in RECORD_FIELDS)
    record["level"] = data["defaults"]["level"]
    record["handoff"] = data["defaults"]["handoff"]
    record.update(fields)
    return record


def check_level(level):
    if isinstance(level, bool) or level not in LEVELS:
        raise WorkError("level must be 1, 2 or 3")
    return level


def set_level(name, level):
    """Level of session `name`; `name=None` changes the default for new sessions."""
    check_level(level)
    with core.locked("work"):
        data = load_work()
        if name is None:
            data["defaults"]["level"] = level
        else:
            get_session(data, name)["level"] = level
        save_work(data)


def set_handoff(name, on):
    if not isinstance(on, bool):
        raise WorkError("handoff must be on or off")
    with core.locked("work"):
        data = load_work()
        if name is None:
            data["defaults"]["handoff"] = on
        else:
            get_session(data, name)["handoff"] = on
        save_work(data)


def level_of(data, name):
    record = (data.get("sessions") or {}).get(name)
    level = record.get("level") if isinstance(record, dict) else None
    return level if level in LEVELS and not isinstance(level, bool) else data["defaults"]["level"]


def handoff_of(data, name):
    record = (data.get("sessions") or {}).get(name)
    on = record.get("handoff") if isinstance(record, dict) else None
    return on if isinstance(on, bool) else data["defaults"]["handoff"]


def same_agent(record, agent):
    """Pane ids come back after a herdr restart and herdr may not know a fresh
    session yet, so only the OKe name or an equal known session identify an agent."""
    mine_name = record.get("agent") or record.get("name")
    if mine_name and agent.get("name") == mine_name:
        return True
    mine = record.get("session")
    return bool(mine and runtime_herdr.session_of(agent) == mine)


def caller(env, hook_input):
    """Who runs this: ("work", name), ("orchestrator", None) or (None, None)."""
    name = (env or {}).get("OKE_WORK")
    if name:
        return "work", name
    sid = (hook_input or {}).get("session_id")
    if sid:
        data = load_work()
        for n, record in (data.get("sessions") or {}).items():
            if isinstance(record, dict) and record.get("session") == sid:
                return "work", n
        orch = data.get("orchestrator")
        if isinstance(orch, dict) and orch.get("session") == sid:
            return "orchestrator", None
    return None, None


def _row_live(row):
    """A background row is live by its state; an interactive row (state null) by its own status."""
    if row.get("kind") == "interactive":
        return bool(row.get("status"))
    return bool(runtime_bg.status_of(row))


def live_sessions():
    """Agents in herdr's shape: herdr's own (inside herdr) and the `claude agents --json --all` rows. LookError
    when either list cannot be had: a session missing from a failed look may well be running."""
    found = []
    if os.environ.get("HERDR_ENV") == "1":
        try:
            found.extend(runtime_herdr.list_agents())
        except (runtime_herdr.HerdrError, ValueError, AttributeError) as e:
            raise LookError("cannot tell which sessions run: herdr agent list failed (%s)" % e)
    try:
        found.extend(runtime_bg.as_agent(row) for row in runtime_bg.BgRuntime().rows()
                     if isinstance(row, dict) and _row_live(row))
    except (runtime_herdr.HerdrError, ValueError) as e:
        raise LookError("cannot tell which sessions run: claude agents failed (%s)" % e)
    return found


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
    import inbox
    env = os.environ if env is None else env
    sid = env.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        raise WorkError("run this from inside a Claude Code session")
    if env.get("OKE_WORK"):
        raise WorkError("this is OKe's work session %s: run /oke:orchestrate in a session of your own" % env["OKE_WORK"])
    pane = env.get("HERDR_PANE_ID") if env.get("HERDR_ENV") == "1" or env.get("HERDR_PANE_ID") else None
    runtime = "herdr" if pane else "bg"
    with core.locked("work"):
        data = load_work()
        data["orchestrator"] = {"session": sid, "pane": pane or None, "runtime": runtime, "at": _now()}
        save_work(data)
        inbox.hand_over("orchestrator")  # the old orchestrator's watcher quits; this one's starts at its turn end
    return {"orchestrator": data["orchestrator"], "sessions": [{"name": n, "level": level_of(data, n), "handoff": handoff_of(data, n)}
                                                       for n in sorted(data["sessions"])]}


def log_event(name, entry):
    path = os.path.join(session_dir(name), "log.jsonl")
    line = json.dumps(entry, ensure_ascii=False) + u"\n"
    with core.locked("work"):
        os.makedirs(session_dir(name), exist_ok=True)
        with io.open(path, "a", encoding="utf-8") as f:
            f.write(line)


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


def _permission_answer(text):
    word, sep, message = text.partition(":")
    word = word.strip().lower()
    if word not in ("allow", "deny"):
        raise WorkError("a permission answer is allow or deny[: message]")
    out = {"behavior": word}
    if word == "deny" and message.strip():
        out["message"] = message.strip()
    return out


def closed_ask(name, ask):
    return WorkError("ask %s of %s is no longer open (answered, passed to the user, or its wait ran out): nothing "
                     "was sent. The question is with the user now; to tell the session something, answer without "
                     "--ask" % (ask, name))


def pass_ask(name, ask, basis=""):
    """Hand a held question to the person at once: the empty answer makes the hook let the popup or dialog show."""
    import inbox
    with core.locked("work"):
        get_session(load_work(), name)
    if not ask or not any(a.get("id") == ask for a in inbox.pending_asks(name)) or not inbox.answer_ask(name, ask, {}):
        raise closed_ask(name, ask)
    log_event(name, {"at": _now(), "by": "orchestrator", "ask": ask, "pass": True, "text": "", "basis": basis,
                     "guess": False})


def answer(name, text, ask=None, basis="", guess=False, as_json=False):
    import inbox
    with core.locked("work"):
        get_session(load_work(), name)
    if ask:
        open_ask = next((a for a in inbox.pending_asks(name) if a.get("id") == ask), None)
        if open_ask is None:
            raise closed_ask(name, ask)
        if open_ask.get("kind") == "permission":
            payload = _permission_answer(text)
        else:
            payload = _question_answer(open_ask, text, as_json)
        if not inbox.answer_ask(name, ask, payload):
            raise closed_ask(name, ask)
    else:
        inbox.post(name, "answer", text, "orchestrator")
    log_event(name, {"at": _now(), "by": "orchestrator", "ask": ask, "text": text, "basis": basis,
                     "guess": bool(guess)})


SENDERS = ("user", "orchestrator")


def default_sender(env=None):
    """orchestrator when the registered orchestrator runs this, else user (the board passes --from user)."""
    env = os.environ if env is None else env
    kind, _ = caller({}, {"session_id": env.get("CLAUDE_CODE_SESSION_ID")})
    return "orchestrator" if kind == "orchestrator" else "user"


def type_into(record, text):
    """Type the user's own words into the session's herdr pane and submit them, as the user would: Claude Code
    shows text a hook delivers as an automated event, not as the user's input. True when typed. A background
    session, one herdr does not list, a herdr error or text of several lines (Enter would cut it) give False."""
    if record.get("runtime") != "herdr" or "\n" in text or "\r" in text:
        return False
    try:
        agent = next((a for a in runtime_herdr.list_agents() if same_agent(record, a)), None)
    except (runtime_herdr.HerdrError, ValueError, AttributeError, TypeError):
        return False
    if not agent or not agent.get("pane_id"):
        return False
    if agent.get("agent_status") == "blocked":
        # Enter would answer the dialog on screen (it may pick "Yes"): the person answers it first
        raise WorkError("%s is waiting at a dialog: answer it in its tab first, then send again"
                        % record.get("agent", "the session"))
    try:
        runtime_herdr.herdr_text("pane", "send-text", agent["pane_id"], text)
    except (runtime_herdr.HerdrError, ValueError, AttributeError, TypeError):
        return False
    try:  # the words are in its prompt box now: a note as well would bring them twice
        time.sleep(runtime_herdr.TYPE_PAUSE)
        runtime_herdr.herdr_text("pane", "send-keys", agent["pane_id"], "enter")
    except (runtime_herdr.HerdrError, ValueError, AttributeError, TypeError):
        pass
    return True


def send(name, text, sender="user", macro=False):
    """The user's words are typed into a herdr session; everything else (and the user's words where nothing can be
    typed) goes as a note. Returns True when typed."""
    import inbox
    if sender not in SENDERS:
        raise WorkError("--from is user or orchestrator")
    with core.locked("work"):
        data = load_work()
        record = dict(get_session(data, name))
        if macro:
            data["sessions"][name]["macro_at"] = _now()
            data["sessions"][name].pop("macro_delivered_at", None)
            data["sessions"][name].pop("warning", None)  # a new macro: the last one's warning is old news
            save_work(data)
    try:
        typed = sender == "user" and type_into(record, text)
    except WorkError:
        if macro:  # refused: no macro is under way
            with core.locked("work"):
                data = load_work()
                data["sessions"].get(name, {}).pop("macro_at", None)
                save_work(data)
        raise
    if typed and macro:
        with core.locked("work"):
            data = load_work()
            rec = data["sessions"].get(name)
            if isinstance(rec, dict) and rec.get("macro_at"):
                rec["macro_delivered_at"] = _now()
                save_work(data)
    if not typed:
        inbox.post(name, "say", text, sender, macro=macro)
    if macro:
        log_event(name, {"at": _now(), "by": sender, "macro": True, "text": text, "typed": typed})
    return typed


def mark_macro_delivered(name, notes):
    """A macro note reached the session: its next Stop is the end of the macro's turn."""
    if not any(isinstance(n, dict) and n.get("macro") for n in notes):
        return
    with core.locked("work"):
        data = load_work()
        record = (data.get("sessions") or {}).get(name)
        if isinstance(record, dict) and record.get("macro_at"):
            record["macro_delivered_at"] = _now()
            save_work(data)
