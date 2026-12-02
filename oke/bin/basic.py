"""Basic mode: any Claude Code session works as a PM. `oke be` binds a session to a PM,
`oke hook session-start` hands a session its PM's snapshot, or the roster to choose from.
`oke` is the oke module itself (passed in: this file is imported by it)."""
import io
import json
import os
import subprocess
import sys
import time

TEAM_ENV = "OKE_TEAM"  # set in the settings of every agent OKe spawns (team mode)


def sessions_dir(oke):
    return os.path.join(oke.oke_home(), "sessions")


def session_path(oke, session):
    return os.path.join(sessions_dir(oke), "%s.json" % session)


def read_session(oke, session):
    try:
        with io.open(session_path(oke, session), encoding="utf-8") as f:
            rec = json.load(f)
        return rec if isinstance(rec, dict) else None
    except (IOError, OSError, ValueError):
        return None


def write_session(oke, session, rec):
    """Atomic, like the wikis' files: a hook and a command may write at the same time."""
    path = session_path(oke, session)
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path))
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False, indent=2) + "\n")
    oke.replace_file(tmp, path)


# subprocess.DETACHED_PROCESS is Python 3.7+
DETACHED_PROCESS = 0x00000008


def touch_session(oke, session, **fields):
    """Create the session's record or refresh the given fields; the rest is kept."""
    rec = read_session(oke, session) or {"pm": None, "transcript": None, "offset": 0, "seen": None,
                                         "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    rec.update(fields)
    write_session(oke, session, rec)
    return rec


def set_transcript(oke, session, path):
    """Record the session's transcript; a new file (resume, clear) is read from its start."""
    if not isinstance(path, str) or not path:
        return  # a hook without a transcript path keeps the one recorded
    old = read_session(oke, session)
    if old and old.get("transcript") != path:
        touch_session(oke, session, transcript=path, offset=0)
    else:
        touch_session(oke, session, transcript=path)


def roster(oke, state):
    return [(name, oke.wiki.soul_about(oke.pm_wiki_path(name)) or "") for name in sorted(state["pms"])]


def roster_text(rows):
    return "\n".join("- %s: %s" % (n, about) if about else "- %s" % n for n, about in rows)


def preamble(oke, pm):
    return ("You work as OKe's PM %s: its soul and memory follow. Work as yourself, with them.\n\n%s"
            % (pm, oke.memory_snapshot(pm, soul=True)))


def cmd_be(oke, args):
    if args.none:
        if args.pm or args.subagent or not args.session:
            return oke.fail("usage: oke be --none --session <id>")
        touch_session(oke, args.session, pm=None)
        print(json.dumps({"session": args.session, "pm": None}))
        return 0
    if not args.pm or bool(args.session) == bool(args.subagent):
        return oke.fail("usage: oke be <pm> --session <id> | oke be <pm> --subagent | oke be --none --session <id>")
    state = oke.load_state()
    if args.pm not in state["pms"]:
        rows = roster(oke, state)
        return oke.fail("no PM %s; the PMs: %s" % (args.pm, ", ".join(n for n, _ in rows) or "(none)"))
    if args.subagent:
        print(json.dumps({"pm": args.pm, "preamble": preamble(oke, args.pm)}, ensure_ascii=False))
        return 0
    touch_session(oke, args.session, pm=args.pm)
    print(json.dumps({"session": args.session, "pm": args.pm,
                      "snapshot": oke.memory_snapshot(args.pm, soul=True)}, ensure_ascii=False))
    return 0


def is_team_agent(oke, session):
    """A session OKe started with a role. Its settings carry OKE_TEAM; the sessions in state.json
    (the orchestrator, the PMs) count too, for a launch without those settings."""
    if os.environ.get(TEAM_ENV):
        return True
    state = oke.load_state()
    return any(rec.get("session") == session for _, _, _, rec in oke.records(state) if session)


def start_context(oke, session, source):
    """The text a session starts with, or None."""
    state = oke.load_state()
    bound = (read_session(oke, session) or {}).get("pm")
    if bound and bound in state["pms"]:
        return "You are working as OKe's PM %s (session start: %s).\n\n%s" % (
            bound, source, oke.memory_snapshot(bound, soul=True))
    rows = roster(oke, state)
    if not rows:
        return "OKe session id: %s" % session
    # the interpreter running this hook: `python3` may be a stub that fails (Windows Store alias)
    command = '"%s" "%s/bin/oke.py"' % (sys.executable.replace("\\", "/"), oke.plugin_root().replace("\\", "/"))
    return (
        "OKe PMs (each has a soul and a memory that grows):\n%s\n\n"
        "This session (id %s) is not bound to a PM. Judge from the nature of the user's request, "
        "never from the folder alone, which PM fits. Prefer an existing PM; hire none here. "
        "If one fits, before working run `%s be <pm> --session %s`, read the snapshot it prints and "
        "work with that soul and memory, and tell the user in one line, in the user's language, "
        "which PM you work as. If none fits, work as usual. "
        "When the user names another PM, run it as a subagent: `%s be <pm> --subagent` prints a "
        "preamble to put at the top of the Agent prompt."
        % (roster_text(rows), session, command, session, command))


def spawn_extract(oke, session):
    """`oke learn extract` for `session`, detached: the hook returns at once, the model call runs on."""
    cmd = [sys.executable, os.path.join(oke.plugin_root(), "bin", "oke.py"), "learn", "extract", "--session", session]
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":  # close_fds with redirected stdio raises on Windows before Python 3.7
        kw["creationflags"] = DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["close_fds"] = True
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


def cmd_hook(oke, args):
    try:
        if os.environ.get("OKE_LEARNER") == "1":
            return 0
        data = json.loads(oke.stdin_text() or "{}")
        session = data.get("session_id")
        if not isinstance(session, str) or not session or is_team_agent(oke, session):
            return 0
        if args.event != "session-start":  # pre-compact, session-end
            if isinstance(data.get("transcript_path"), str):
                set_transcript(oke, session, data["transcript_path"])
            spawn_extract(oke, session)
            return 0
        set_transcript(oke, session, data.get("transcript_path"))
        text = start_context(oke, session, str(data.get("source") or ""))
        if text:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": text}}, ensure_ascii=False))
    except Exception:  # a hook runs in every session; it must never break one
        pass
    return 0


def add_parser(sub, oke):
    be = sub.add_parser("be", help="bind a session to a PM (basic mode)")
    be.add_argument("pm", nargs="?")
    be.add_argument("--none", action="store_true", help="unbind the session")
    be.add_argument("--session")
    be.add_argument("--subagent", action="store_true", help="print the preamble to run the PM as a subagent")
    be.set_defaults(func=lambda args: cmd_be(oke, args))
    hook = sub.add_parser("hook", help="plugin hooks (basic mode)")
    hook.add_argument("event", choices=["session-start", "pre-compact", "session-end"])
    hook.set_defaults(func=lambda args: cmd_hook(oke, args))
    import learn  # imports this module: not at the top
    learn.add_parser(sub, oke)
