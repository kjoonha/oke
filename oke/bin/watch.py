"""`oke watch`: the orchestrator's eyes. Python 3.8 or later.

The orchestrator runs it under the Monitor tool. It refreshes a heartbeat file while it runs: a work session's hooks
hold a popup only while the heartbeat is fresh (someone is watching).
"""
import os
import time

import core
import work

FRESH = 20.0  # seconds a heartbeat counts as fresh; the watch beats at every look (every few seconds)


def heartbeat_path():
    return os.path.join(work.orchestrator_dir(), "heartbeat.json")


def beat(session):
    """The watch of orchestrator session `session` runs now."""
    core.write_json_atomic(heartbeat_path(), {"at": time.time(), "session": session})


def watching(data=None):
    """Whether the registered orchestrator's watch beat within FRESH seconds."""
    data = work.load_work() if data is None else data
    orch = data.get("orchestrator")
    hb = core.read_json(heartbeat_path(), {})
    if not isinstance(orch, dict) or not isinstance(hb, dict) or not orch.get("session"):
        return False
    at = hb.get("at")
    return (hb.get("session") == orch["session"] and isinstance(at, (int, float))
            and 0 <= time.time() - at <= FRESH)
