"""Basic mode: any Claude Code session works as a PM. `oke be` binds a session to a PM,
`oke hook session-start` hands a session its PM's snapshot, or the roster to choose from.
`oke` is the oke module itself (passed in: this file is imported by it)."""
import io
import json
import re
import os
import subprocess
import sys
import time

TEAM_ENV = "OKE_TEAM"  # set in the settings of every agent OKe spawns (team mode)
LOCK_WAIT = 60  # seconds `oke be` waits for a running extraction of the session before it rebinds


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
    oke.write_text_atomic(path, json.dumps(rec, ensure_ascii=False, indent=2) + "\n")


# subprocess.DETACHED_PROCESS is Python 3.7+
DETACHED_PROCESS = 0x00000008


def touch_session(oke, session, **fields):
    """Create the session's record or refresh the given fields; the rest is kept."""
    rec = read_session(oke, session) or {"pm": None, "transcript": None, "offset": 0,
                                         "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    rec.update(fields)
    write_session(oke, session, rec)
    return rec


def set_transcript(oke, session, path):
    """Record the session's transcript; a new file (resume, clear) is read from its start."""
    if not isinstance(path, str) or not path:
        return  # a hook without a transcript path keeps the one recorded
    old = read_session(oke, session)
    if old and old.get("transcript") == path:
        return  # unchanged: no write, so a hook on every turn does not race the extractor's offset
    if old:
        touch_session(oke, session, transcript=path, offset=0, failed_at=None)
    else:
        touch_session(oke, session, transcript=path)


def rebind_sessions(oke, old, new):
    """Sessions bound to PM `old` follow it to `new` (a PM renamed). Best effort per file."""
    try:
        names = os.listdir(sessions_dir(oke))
    except OSError:
        return
    for fname in names:
        if not fname.endswith(".json"):
            continue
        session = fname[:-5]
        rec = read_session(oke, session)
        if rec and rec.get("pm") == old:
            try:
                touch_session(oke, session, pm=new)
            except (IOError, OSError):
                pass
    folders = read_folders(oke)
    if any(v.get("pm") == old for v in folders.values()):
        for v in folders.values():
            if v.get("pm") == old:
                v["pm"] = new
        try:
            oke.write_json_atomic(folders_path(oke), folders)
        except (IOError, OSError):
            pass


# ---------------------------------------------------------------- folders: the PM a folder's sessions work as

def folder_key(oke, path):
    """`path` as learn.exclude and the folder map compare it: absolute, ~ expanded, normalized."""
    return oke.normalize_path(os.path.abspath(os.path.expanduser(oke.native_path(str(path).strip()))))


def project_root(path):
    """The top of the git checkout `path` is in (the nearest folder holding `.git`), else `path`: a file
    check per level, no git process, so a session started in a subfolder finds its repository's PM."""
    here = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(here, ".git")):
            return here
        up = os.path.dirname(here)
        if up == here:
            return os.path.abspath(path)
        here = up


def folders_path(oke):
    return os.path.join(oke.oke_home(), "folders.json")


def read_folders(oke):
    """{folder: {"pm", "time"}}: the PM each folder's sessions last worked as."""
    try:
        with io.open(folders_path(oke), encoding="utf-8") as f:
            got = json.load(f)
    except (IOError, OSError, ValueError):
        return {}
    return dict((k, v) for k, v in got.items() if isinstance(v, dict)) if isinstance(got, dict) else {}


def remember_folder(oke, cwd, pm):
    """The folder of `cwd` (its repository's top) works as `pm` from now on; None forgets it. Best effort."""
    if not isinstance(cwd, str) or not cwd.strip():
        return
    try:
        key = folder_key(oke, project_root(cwd))
        folders = read_folders(oke)
        if pm:
            if (folders.get(key) or {}).get("pm") == pm:
                return
            folders[key] = {"pm": pm, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
        elif key in folders:
            folders.pop(key)
        else:
            return
        oke.write_json_atomic(folders_path(oke), folders)
    except (IOError, OSError, ValueError):
        pass


def folder_pm(oke, state, cwd):
    """The PM the folder of `cwd` works as (its own entry, else the nearest folder above it with one), or None."""
    if not isinstance(cwd, str) or not cwd.strip():
        return None
    folders = read_folders(oke)
    if not folders:
        return None
    here = folder_key(oke, project_root(cwd))
    best = None
    for key, v in folders.items():
        if v.get("pm") in state["pms"] and oke.under(here, key) and (best is None or len(key) > len(best)):
            best = key
    return folders[best]["pm"] if best else None


PEEK_INDEX_LINES = 12  # of each other PM's index.md a bound session starts with


def roster(oke, state):
    return [(name, oke.wiki.soul_about(oke.pm_wiki_path(name)) or "") for name in sorted(state["pms"])]


def roster_text(rows):
    return "\n".join("- %s: %s" % (n, about) if about else "- %s" % n for n, about in rows)


PREAMBLE = "You work as OKe's PM %s: its soul and memory follow. Work as yourself, with them."
PREAMBLE_RE = re.compile(r"You work as OKe's PM ([^\s:]+): its soul and memory follow\.")


NO_WIKI_EDITS = "OKe files what you learn into the wikis after you finish: do not edit the wiki files yourself."


def bound_note(command):
    """What a session bound to a PM is told beside its snapshot."""
    return (NO_WIKI_EDITS + " When the user names a different PM, run it as a subagent: `%s be <pm> --subagent` "
            "prints a preamble; put it, as printed, at the top of the Agent prompt." % command)


def oke_command(oke):
    # the interpreter running this: `python3` may be a stub that fails (Windows Store alias)
    return '"%s" "%s/bin/oke.py"' % (sys.executable.replace("\\", "/"), oke.plugin_root().replace("\\", "/"))


def preamble(oke, pm):
    return (PREAMBLE % pm) + " " + NO_WIKI_EDITS + "\n\n" + oke.memory_snapshot(pm, soul=True)


def file_before_switch(oke, session, rec):
    """What the session did as its old PM is extracted (as `oke learn extract --session`) before it
    is bound to another PM, so the old PM's wiki gets it. An extraction of the session that runs
    already is waited for (up to LOCK_WAIT seconds), then this one runs under its lock: what the old
    PM learned is never filed under the new one. A failure leaves the offset: not fatal."""
    held = False
    try:
        if os.path.getsize(rec.get("transcript") or "") <= int(rec.get("offset") or 0):
            return
        import learn  # imports this module: not at the top
        name = "learn-" + session
        deadline = time.time() + LOCK_WAIT
        held = oke.try_lock(name)
        while not held and time.time() < deadline:
            time.sleep(0.2)
            held = oke.try_lock(name)
        if held:
            learn.extract_locked(oke, session)
    except Exception:
        pass
    finally:
        if held:
            oke.unlock("learn-" + session)


def cmd_be(oke, args):
    if args.none:
        if args.pm or args.subagent or not args.session:
            return oke.fail("usage: oke be --none --session <id>")
        rec = touch_session(oke, args.session, pm=None, auto=False)
        remember_folder(oke, rec.get("cwd"), None)  # this folder's next session is not bound by itself either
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
    rec = read_session(oke, args.session) or {}
    if rec.get("pm") and rec["pm"] != args.pm:
        file_before_switch(oke, args.session, rec)
    rec = touch_session(oke, args.session, pm=args.pm, auto=False)
    remember_folder(oke, rec.get("cwd"), args.pm)  # this folder's next session starts as this PM
    print(json.dumps({"session": args.session, "pm": args.pm, "note": bound_note(oke_command(oke)),
                      "snapshot": oke.memory_snapshot(args.pm, soul=True)}, ensure_ascii=False))
    return 0


def is_team_agent(oke, session):
    """A session OKe started with a role. Its settings carry OKE_TEAM; the sessions in state.json
    (the orchestrator, the PMs) count too, for a launch without those settings."""
    if os.environ.get(TEAM_ENV):
        return True
    state = oke.load_state()
    return any(rec.get("session") == session for _, _, _, rec in oke.records(state) if session)


def child_role(environ=None):
    """"worker" or "reviewer" for a job's worker or reviewer session (its launch names its job folder,
    `<job>-w` or `<job>-rv`), else None. A worker's wikis are in its system prompt; a reviewer gets none."""
    folder = (environ if environ is not None else os.environ).get("OKE_FOLDER") or ""
    name = os.path.basename(folder.replace("\\", "/").rstrip("/"))
    if re.search(r"-rv\d*$", name):
        return "reviewer"
    return "worker" if re.search(r"-w\d*$", name) else None


def is_orchestrator(oke, session):
    """Whether `session` is the team's orchestrator (state.json's record)."""
    orch = oke.load_state().get("orchestrator") or {}
    return bool(session) and (orch.get("session") == session or orch.get("pane") == "session:" + session)


def team_pm(oke, session):
    """The PM a team-mode session belongs to: a PM's pane session, which its work and review subagents
    share (they report under the PM's session id). None for the orchestrator and for a session state
    does not know."""
    state = oke.load_state()
    for role, _, key, rec in oke.records(state):
        if role == "pm" and key in state["pms"] and rec.get("session") == session:
            return key
    return None


def start_context(oke, session, source):
    """The text a session starts with, or None."""
    state = oke.load_state()
    rec = read_session(oke, session) or {}
    bound = rec.get("pm")
    rows = roster(oke, state)
    command = oke_command(oke)
    if bound and bound in state["pms"] and rec.get("auto"):
        auto = ("\n\nOKe bound this session to PM %s by itself: this folder's sessions work as it. If the user's "
                "request clearly belongs to another PM's area, switch with `%s be <pm> --session %s` (or "
                "`%s be --none --session %s` when no PM fits) before working. Tell the user in one line, in the "
                "user's language, which PM you work as." % (bound, command, session, command, session))
    else:
        auto = ""
    if bound and bound in state["pms"]:
        others = [(n, oke.pm_wiki_path(n)) for n, _ in rows if n != bound]
        peek = ("\n\n%s\nWhen the user's request reaches another PM's area, read the pages of its index that fit "
                "(`%s wiki read <page> --wiki <pm>`), read-only: never edit another PM's wiki. Tell the user in "
                "one line, in the user's language, which PM's page you read." % (
                    oke.wiki.pm_wikis_block(others, limit=PEEK_INDEX_LINES).strip(), command)) if others else ""
        return ("You are working as OKe's PM %s (session id %s, session start: %s).\n\n%s\n\n"
                "OKe PMs:\n%s%s\n\n"
                "When the user names a different PM, run it as a subagent: `%s be <pm> --subagent` prints "
                "a preamble to put at the top of the Agent prompt.%s" % (
                    bound, session, source, oke.memory_snapshot(bound, soul=True), roster_text(rows), peek,
                    command, auto))
    if not rows:
        return "OKe session id: %s" % session
    return (
        "OKe PMs (each has a soul and a memory that grows):\n%s\n\n"
        "This session (id %s) is not bound to a PM. Judge from the nature of the user's request, "
        "never from the folder alone, which PM fits. Prefer an existing PM; hire none here. "
        "If one fits, before working run `%s be <pm> --session %s`, read the note and snapshot it prints "
        "and work with that soul and memory, and tell the user in one line, in the user's language, "
        "which PM you work as. If none fits, work as usual. "
        "If the user asks you to work as a PM, bind it with `%s be <pm> --session %s`."
        % (roster_text(rows), session, command, session, command, session))


def spawn_extract(oke, session):
    """`oke learn extract` for `session`, detached: the hook returns at once, the model call runs on."""
    cmd = [sys.executable, os.path.join(oke.plugin_root(), "bin", "oke.py"), "learn", "extract", "--session", session]
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":  # close_fds with redirected stdio raises on Windows before Python 3.7
        for fd in (0, 1, 2):  # the hook's stdout pipe must not stay open in the detached extractor
            try:
                os.set_inheritable(fd, False)
            except OSError:
                pass
        kw["creationflags"] = DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["close_fds"] = True
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


def grown_enough(oke, session):
    """Whether the transcript holds `learn.every_kb` KB or more past the extracted offset: a stat, no model."""
    import learn  # imports this module: not at the top
    rec = read_session(oke, session) or {}
    try:
        size = os.path.getsize(rec.get("transcript") or "")
    except OSError:
        return False
    offset = int(rec.get("offset") or 0)
    if size < offset:  # the file was replaced: it is read from its start
        offset = 0
    cfg = learn.settings(oke)
    # nothing read yet: the first extraction comes sooner, so a session sees what OKe keeps while it runs
    need = float(cfg["first_kb"] if offset == 0 and cfg.get("first_kb") else cfg["every_kb"]) * 1024
    failed = int(rec.get("failed_at") or 0)  # the size a call that answered nothing useful was made at
    if 0 < failed <= size and size - failed < need:
        return False  # it would read nearly what failed before: not paid for again every turn
    return size - offset >= need


PROMPT_FACTS = 10  # the newest facts one prompt carries


def seen_path(oke, session):
    return os.path.join(sessions_dir(oke), "%s.seen" % session)


def read_seen(oke, session):
    """The learned.log offset the session's prompts have shown up to, or None. A file of its own:
    the prompt hook writes it on every prompt, apart from the record the extractor writes."""
    try:
        with io.open(seen_path(oke, session), encoding="utf-8") as f:
            return int(f.read().strip())
    except (IOError, OSError, ValueError):
        return None


def write_seen(oke, session, offset):
    path = seen_path(oke, session)
    oke.write_text_atomic(path, "%d\n" % offset)


def prompt_context(oke, session):
    """Print what the session's PM learned in other sessions since this session last looked. A session
    that has not looked yet starts at the end of the log."""
    import learn  # imports this module: not at the top
    rec = read_session(oke, session) or {}
    pm = rec.get("pm")
    if not pm or is_team_agent(oke, session) or pm not in oke.load_state()["pms"] or child_role() == "reviewer":
        return
    seen, size = read_seen(oke, session), learn.learned_size(oke)
    if seen is None or seen > size:  # not looked yet, or the log was cut: start at its end
        write_seen(oke, session, size)
        return
    lines, end = learn.read_learned(oke, seen)
    if end == seen:
        return
    write_seen(oke, session, end)
    own = (session, session + "-agent-")  # this session and its own subagents
    mine = [r for r in lines
            if r.get("pm") == pm and not (r.get("session") == own[0] or str(r.get("session") or "").startswith(own[1]))]
    facts = [r["text"] for r in mine if r.get("action") != "remove"]
    gone = [r["text"][len("removed: "):] if r["text"].startswith("removed: ") else r["text"]
            for r in mine if r.get("action") == "remove"]
    if facts or gone:
        parts = []
        if facts:
            parts.append("OKe: your PM %s learned this in another session:\n%s" % (
                pm, "\n".join("- %s" % t for t in facts[-PROMPT_FACTS:])))
        if gone:  # a removal is no rule: it says a line was dropped as untrue
            parts.append("OKe: no longer true, removed from your PM %s's wiki in another session:\n%s" % (
                pm, "\n".join("- %s" % t for t in gone[-PROMPT_FACTS:])))
        text = "\n".join(parts)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "additionalContext": text}}, ensure_ascii=False))


def subagent_pm(path):
    """The PM a subagent works as: named by the `oke be --subagent` preamble opening its first prompt."""
    try:
        with io.open(path, encoding="utf-8") as f:
            for raw in f:
                try:
                    msg = json.loads(raw).get("message") or {}
                except ValueError:
                    continue
                if msg.get("role") != "user":
                    continue
                content = msg.get("content")
                if isinstance(content, list):
                    content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
                m = PREAMBLE_RE.search(content if isinstance(content, str) else "")
                return m.group(1) if m else None  # the first user message decides
    except (IOError, OSError):
        pass
    return None


def subagent_stop(oke, session, data, team=None):
    """A subagent that worked as a PM learns into that PM, under a session record of its own.
    `team`: the PM whose session the subagent belongs to in team mode."""
    path, agent = data.get("agent_transcript_path"), data.get("agent_id")
    if not isinstance(path, str) or not path or not isinstance(agent, str) or not agent:
        return
    if team:  # in team mode no subagent learns: the PM's own session and its worker sessions do
        return
    pm = subagent_pm(path)
    if not pm or pm not in oke.load_state()["pms"]:
        return
    sub = "%s-agent-%s" % (session, agent)
    touch_session(oke, sub, pm=pm, agent=True)
    set_transcript(oke, sub, path)
    spawn_extract(oke, sub)


def auto_bind(oke, session, cwd):
    """An unbound session in a folder whose sessions work as a PM starts as that PM, with no model call and no
    command to allow; the session may still switch (start_context says how). The band says it once."""
    rec = read_session(oke, session) or {}
    if rec.get("pm") or rec.get("agent") or rec.get("orchestrator"):
        return None
    state = oke.load_state()
    pm = folder_pm(oke, state, cwd)
    if not pm:
        return None
    touch_session(oke, session, pm=pm, auto=True)
    import learn  # imports this module: not at the top
    learn.tell(oke, session, "working as %s, this folder's PM: %s" % (pm, oke.wiki.soul_about(oke.pm_wiki_path(pm)) or ""))
    return pm


def cmd_hook(oke, args):
    try:
        if os.environ.get("OKE_LEARNER") == "1":
            return 0
        data = json.loads(oke.stdin_text() or "{}")
        session = data.get("session_id")
        if not isinstance(session, str) or not session:
            return 0
        mode = data.get("permission_mode")
        cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else None
        if isinstance(mode, str) and mode:
            rec = read_session(oke, session)
            if rec is None or rec.get("permission_mode") != mode:
                # the orchestrator's children start in its permission class (oke.orchestrator_bypasses)
                touch_session(oke, session, permission_mode=mode)
        if args.event == "prompt":  # every prompt of every session: the cheap checks first, in there
            prompt_context(oke, session)
            return 0
        team = is_team_agent(oke, session)
        pm = None
        own = read_session(oke, session) or {}
        if cwd and not team and own.get("cwd") != cwd:
            own = touch_session(oke, session, cwd=cwd)  # where it works: learn.exclude and the folder's PM
        orch = is_orchestrator(oke, session)
        if orch:
            # it learns into the shared wiki, also when this session worked as a PM before /oke:team
            if not own.get("orchestrator") or own.get("pm") or own.get("agent"):
                touch_session(oke, session, orchestrator=True, agent=False, pm=None)
        elif own.get("orchestrator"):
            touch_session(oke, session, orchestrator=False)  # no longer the orchestrator: it learns as any session
        if team and not orch:
            # a PM stopped by `pm rename` is gone from state's records; its own record still names it
            pm = team_pm(oke, session) or (own.get("pm") if own.get("pm") in oke.load_state()["pms"] else None)
            if pm and (own.get("pm") != pm or not own.get("agent")):
                touch_session(oke, session, pm=pm, agent=True)  # the PM's own session learns into that PM
        if orch and args.event in ("session-start", "subagent-stop"):
            return 0  # no roster for it: /oke:team gives it the PMs
        if team and not orch and (pm is None or args.event == "session-start"):
            return 0  # no roster for a team agent
        if args.event == "subagent-stop":
            subagent_stop(oke, session, data, pm)
            return 0
        if args.event != "session-start":  # pre-compact, session-end, stop
            if isinstance(data.get("transcript_path"), str):
                set_transcript(oke, session, data["transcript_path"])
            import learn  # imports this module: not at the top
            if learn.learning_off(oke, cwd or own.get("cwd")):
                return 0  # paused, or an excluded folder: no extractor starts at all
            if args.event != "stop" or grown_enough(oke, session):
                spawn_extract(oke, session)
            return 0
        set_transcript(oke, session, data.get("transcript_path"))
        if child_role():
            return 0  # a worker has its wikis in its system prompt; a reviewer gets none
        if not team:
            auto_bind(oke, session, cwd or own.get("cwd"))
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
    hook.add_argument("event", choices=["session-start", "pre-compact", "session-end", "stop", "prompt", "subagent-stop"])
    hook.set_defaults(func=lambda args: cmd_hook(oke, args))
    import learn  # imports this module: not at the top
    learn.add_parser(sub, oke)
