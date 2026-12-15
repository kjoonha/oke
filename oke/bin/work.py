"""Work sessions: state, levels and identity.

One work session is one plain Claude Code session in its own worktree. This module keeps
`work.json` (the orchestrator, the defaults and the sessions) and tells who is who. It
imports nothing of team mode.
"""
import os
import re

import core
import runtime_bg
import runtime_herdr

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
LEVELS = (1, 2, 3)
RECORD_FIELDS = ("request", "path", "repo", "worktree", "size", "runtime", "pane", "session", "cwd",
                 "level", "handoff", "started")


class WorkError(Exception):
    pass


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


def live_sessions():
    """Agents in herdr's shape: herdr's own (inside herdr) and the `claude agents --json --all` rows."""
    found = []
    if os.environ.get("HERDR_ENV") == "1":
        try:
            found.extend(runtime_herdr.list_agents())
        except (runtime_herdr.HerdrError, ValueError, AttributeError):
            pass
    try:
        found.extend(runtime_bg.as_agent(row) for row in runtime_bg.BgRuntime().rows()
                     if isinstance(row, dict) and runtime_bg.status_of(row))
    except (runtime_herdr.HerdrError, ValueError):
        pass
    return found


def alive(record):
    return any(same_agent(record, a) for a in live_sessions())


def orchestrator_alive(data):
    orch = data.get("orchestrator")
    return isinstance(orch, dict) and alive(orch)
