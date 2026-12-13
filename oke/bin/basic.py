"""Basic mode: any Claude Code session works as a PM. `oke be` binds a session to a PM,
`oke hook session-start` hands a session its PM's snapshot, or the roster to choose from."""
import io
import json
import re
import os
import subprocess
import sys
import time

import core
import files

TEAM_ENV = "OKE_TEAM"  # set in the settings of every agent OKe spawns (team mode)
LOCK_WAIT = 60  # seconds `oke be` waits for a running extraction of the session before it rebinds


def sessions_dir():
    return os.path.join(core.oke_home(), "sessions")


def session_path(session):
    return os.path.join(sessions_dir(), "%s.json" % session)


def read_session(session):
    rec = core.read_json(session_path(session), None)
    return rec if isinstance(rec, dict) else None


def write_session(session, rec):
    """Atomic, like the wikis' files: a hook and a command may write at the same time."""
    path = session_path(session)
    files.write_text_atomic(path, json.dumps(rec, ensure_ascii=False, indent=2) + "\n")


def touch_session(session, **fields):
    """Create the session's record or refresh the given fields; the rest is kept."""
    rec = read_session(session) or {"pm": None, "transcript": None, "offset": 0,
                                         "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    rec.update(fields)
    write_session(session, rec)
    return rec


def set_transcript(session, path):
    """Record the session's transcript; a new file (resume, clear) is read from its start."""
    if not isinstance(path, str) or not path:
        return  # a hook without a transcript path keeps the one recorded
    old = read_session(session)
    if old and old.get("transcript") == path:
        return  # unchanged: no write, so a hook on every turn does not race the extractor's offset
    if old:
        touch_session(session, transcript=path, offset=0, failed_at=None)
    else:
        touch_session(session, transcript=path)


def rebind_sessions(old, new):
    """Sessions bound to PM `old` follow it to `new` (a PM renamed). Best effort per file."""
    try:
        names = os.listdir(sessions_dir())
    except OSError:
        return
    for fname in names:
        if not fname.endswith(".json"):
            continue
        session = fname[:-5]
        rec = read_session(session)
        if rec and rec.get("pm") == old:
            try:
                touch_session(session, pm=new)
            except (IOError, OSError):
                pass


def folder_key(path):
    """`path` as learn.exclude compares it: absolute, ~ expanded, normalized."""
    return core.normalize_path(os.path.abspath(os.path.expanduser(core.native_path(str(path).strip()))))


PEEK_INDEX_LINES = 12  # of each other PM's index.md a bound session starts with


def roster(state):
    return [(name, core.wiki.soul_about(core.pm_wiki_path(name)) or "") for name in sorted(state["pms"])]


def roster_text(rows):
    return "\n".join("- %s: %s" % (n, about) if about else "- %s" % n for n, about in rows)


PREAMBLE = "You work as OKe's PM %s: its soul and memory follow. Work as yourself, with them."
PREAMBLE_RE = re.compile(r"You work as OKe's PM ([^\s:]+): its soul and memory follow\.")


NO_WIKI_EDITS = "OKe files what you learn into the wikis after you finish: do not edit the wiki files yourself."


def recall_note(command):
    """How a session searches what OKe keeps beyond its snapshot."""
    return ("When the snapshot does not answer something the PMs may know (a page you were not given, another PM's "
            "area, what earlier sessions did and left open), search before asking the user: `%s recall <words>` "
            "prints the matching memory entries, page lines and sessions' journal, read-only. Search with the words the "
            "wiki would use (identifiers, commands, file names, and English terms when it is written in English); "
            "`--since 7d` keeps what was learned or done in the last 7 days." % command)


def bound_note(command):
    """What a session bound to a PM is told beside its snapshot."""
    return (NO_WIKI_EDITS + " When the user names a different PM, run it as a subagent: `%s be <pm> --subagent` "
            "prints a preamble; put it, as printed, at the top of the Agent prompt. " % command) + recall_note(command)


def oke_command():
    # the interpreter running this: `python3` may be a stub that fails (Windows Store alias)
    return '"%s" "%s/bin/oke.py"' % (sys.executable.replace("\\", "/"), core.plugin_root().replace("\\", "/"))


def preamble(pm):
    return (PREAMBLE % pm) + " " + NO_WIKI_EDITS + "\n\n" + core.memory_snapshot(pm, soul=True, cwd=os.getcwd())


def file_before_switch(session, rec):
    """What the session did as its old PM is extracted (as `oke learn extract --session`) before it
    is bound to another PM, so the old PM's wiki gets it. An extraction of the session that runs
    already is waited for (up to LOCK_WAIT seconds), then this one runs under its lock: what the old
    PM learned is never filed under the new one. A failure leaves the offset: not fatal."""
    try:
        size = os.path.getsize(rec.get("transcript") or "")
    except OSError:
        return  # no transcript (never one, or Claude Code's cleanup took it): nothing to extract
    held = False
    try:
        if size <= int(rec.get("offset") or 0):
            return
        import learn  # imports this module: not at the top
        name = "learn-" + session
        held = core.wait_lock(name, LOCK_WAIT)
        if held:
            learn.extract_locked(session)
    except Exception as e:  # noqa: BLE001 - the rebind goes on; the failure is kept as feedback
        core.log_crash("extraction before a PM switch", e)
    finally:
        if held:
            core.unlock("learn-" + session)


def cmd_be(args):
    if args.none:
        if args.pm or args.subagent or not args.session:
            return core.fail("usage: oke be --none --session <id>")
        touch_session(args.session, pm=None)
        print(json.dumps({"session": args.session, "pm": None}))
        return 0
    if not args.pm or bool(args.session) == bool(args.subagent):
        return core.fail("usage: oke be <pm> --session <id> | oke be <pm> --subagent | oke be --none --session <id>")
    state = core.load_state()
    if args.pm not in state["pms"]:
        rows = roster(state)
        return core.fail("no PM %s; the PMs: %s" % (args.pm, ", ".join(n for n, _ in rows) or "(none)"))
    if args.subagent:
        print(json.dumps({"pm": args.pm, "preamble": preamble(args.pm)}, ensure_ascii=False))
        return 0
    rec = read_session(args.session) or {}
    if rec.get("pm") and rec["pm"] != args.pm:
        file_before_switch(args.session, rec)
    touch_session(args.session, pm=args.pm)
    print(json.dumps({"session": args.session, "pm": args.pm, "note": bound_note(oke_command()),
                      "snapshot": core.memory_snapshot(args.pm, soul=True, cwd=rec.get("cwd") or os.getcwd())},
                     ensure_ascii=False))
    return 0


def is_team_agent(session, state=None):
    """A session OKe started with a role. Its settings carry OKE_TEAM; the sessions in state.json
    (the orchestrator, the PMs) count too, for a launch without those settings. `state`: read already."""
    if os.environ.get(TEAM_ENV):
        return True
    state = state or core.load_state()
    return any(rec.get("session") == session for _, _, _, rec in core.records(state) if session)


def is_orchestrator(session, state=None):
    """Whether `session` is the team's orchestrator (state.json's record)."""
    orch = (state or core.load_state()).get("orchestrator") or {}
    return bool(session) and (orch.get("session") == session or orch.get("pane") == "session:" + session)


def team_pm(session, state=None):
    """The PM (the role) a team-mode session belongs to: a job PM's session (`jobs[job]["session"]`) learns
    into its job's role; its worker and reviewer subagents share the session id and never learn. None for
    the orchestrator and for a session state does not know."""
    state = state or core.load_state()
    for role, _, key, rec in core.records(state):
        if role == "pm" and key in state["pms"] and rec.get("session") == session:
            return key
    return None


def start_context(session, source, state=None):
    """The text a session starts with, or None."""
    state = state or core.load_state()
    bound = (read_session(session) or {}).get("pm")
    rows = roster(state)
    command = oke_command()
    if bound and bound in state["pms"]:
        others = [(n, core.pm_wiki_path(n)) for n, _ in rows if n != bound]
        peek = ("\n\n%s\nWhen the user's request reaches another PM's area, read the pages of its index that fit "
                "(`%s wiki read <page> --wiki <pm>`), read-only: never edit another PM's wiki. Tell the user in "
                "one line, in the user's language, which PM's page you read." % (
                    core.wiki.pm_wikis_block(others, limit=PEEK_INDEX_LINES).strip(), command)) if others else ""
        return ("You are working as OKe's PM %s (session id %s, session start: %s).\n\n%s\n\n"
                "OKe PMs:\n%s%s\n\n"
                "When the user names a different PM, run it as a subagent: `%s be <pm> --subagent` prints "
                "a preamble to put at the top of the Agent prompt. %s%s" % (
                    bound, session, source,
                    core.memory_snapshot(bound, soul=True, cwd=(read_session(session) or {}).get("cwd"), rules=False),
                    roster_text(rows), peek,
                    command, recall_note(command), ("\n\n" + core.rules_block(bound)) if core.rules_block(bound) else ""))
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


def spawn_extract(session):
    """`oke learn extract` for `session`, detached: the hook returns at once, the model call runs on."""
    cmd = [sys.executable, os.path.join(core.plugin_root(), "bin", "oke.py"), "learn", "extract", "--session", session]
    # close_fds: the hook's stdout pipe must not stay open in the detached extractor
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


def grown_enough(session):
    """Whether the transcript holds `learn.every_kb` KB or more past the extracted offset: a stat, no model."""
    import learn  # imports this module: not at the top
    rec = read_session(session) or {}
    try:
        size = os.path.getsize(rec.get("transcript") or "")
    except OSError:
        return False
    offset = int(rec.get("offset") or 0)
    if size < offset:  # the file was replaced: it is read from its start
        offset = 0
    cfg = learn.settings()
    # nothing read yet: the first extraction comes sooner, so a session sees what OKe keeps while it runs
    need = float(cfg["first_kb"] if offset == 0 and cfg.get("first_kb") else cfg["every_kb"]) * 1024
    failed = int(rec.get("failed_at") or 0)  # the size a call that answered nothing useful was made at
    if 0 < failed <= size and size - failed < need:
        return False  # it would read nearly what failed before: not paid for again every turn
    return size - offset >= need


PROMPT_FACTS = 10  # the newest facts one prompt carries


def seen_path(session):
    return os.path.join(sessions_dir(), "%s.seen" % session)


def read_seen(session):
    """The learned.log offset the session's prompts have shown up to, or None. A file of its own:
    the prompt hook writes it on every prompt, apart from the record the extractor writes."""
    try:
        with io.open(seen_path(session), encoding="utf-8") as f:
            return int(f.read().strip())
    except (IOError, OSError, ValueError):
        return None


def write_seen(session, offset):
    path = seen_path(session)
    files.write_text_atomic(path, "%d\n" % offset)


def prompt_context(session):
    """Print what the session's PM learned in other sessions since this session last looked. A session
    that has not looked yet starts at the end of the log."""
    import learn  # imports this module: not at the top
    rec = read_session(session) or {}
    pm = rec.get("pm")
    if not pm:
        return
    state = core.load_state()  # once: a prompt hook runs before every prompt
    if is_team_agent(session, state) or pm not in state["pms"]:
        return
    seen, size = read_seen(session), learn.learned_size()
    if seen is None or seen > size:  # not looked yet, or the log was cut: start at its end
        write_seen(session, size)
        return
    lines, end = learn.read_learned(seen)
    if end == seen:
        return
    write_seen(session, end)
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


FIRST_CHARS = 1500  # of the wiki lines a session's first prompt brings beside it
FIRST_LINES = 8
FIRST_MIN = 0.3  # words alone: a line's confidence (recall.Lexical) below this is not brought
FIRST_MIN_FUSED = 0.5  # with embeddings: only a line both rankings found (first in one alone is 0.5)
FIRST_UNCACHED = 0.1  # with more of the lines than this not encoded yet, the first prompt uses words alone
FIRST_QUERY = 2000  # characters of the prompt searched with


def first_prompt_context(session, prompt):
    """On a bound session's first prompt, print the lines of its PM's wiki (and the shared wiki) that fit the
    prompt and that its snapshot did not show: memory.md has no cap, so the snapshot shows only part of it,
    and agents seldom search by themselves. Once per session (its record keeps `first_recall`). The user's rules
    come first, next to the request: measured on MemoryCode, sessions kept rules given beside the task far more
    often than the same rules given only in the session's start text."""
    import learn  # imports this module: not at the top
    rec = read_session(session) or {}
    pm = rec.get("pm")
    text = " ".join(str(prompt or "").split())[:FIRST_QUERY]
    if not pm or rec.get("first_recall") or not text:
        return
    state = core.load_state()
    if is_team_agent(session, state) or pm not in state["pms"]:
        return
    touch_session(session, first_recall=True)
    w = core.wiki
    shown = set()
    for folder in (core.pm_wiki_path(pm), core.shared_wiki()):
        shown.update(" ".join(l[2:].split()) for l in w.memory_shown(folder, rec.get("cwd"))[0])
    docs = [d for d in learn.recall_docs([pm], journal=False, standing=False) if d.text not in shown]
    import recall  # the prompt waits for this hook: encoding the wiki here would hold it for seconds
    fused = False
    try:
        import embed
        fused = embed.available() and embed.uncached([recall.passage_text(d) for d in docs]) <= FIRST_UNCACHED * len(docs)
    except Exception as e:  # noqa: BLE001 - words alone then
        core.log_crash("first prompt: embeddings", e)
    words_only = (lambda texts, kind: None) if not fused else None
    lines, used = [], 0
    for i, conf in (recall.hybrid(docs, text, FIRST_LINES, encoder=words_only) if docs else []):
        if conf <= FIRST_MIN_FUSED if fused else conf < FIRST_MIN:
            continue
        line = "- %s: %s" % (docs[i].rel, docs[i].text)
        if used + len(line) > FIRST_CHARS:
            continue
        lines.append(line)
        used += len(line) + 1
    parts = [core.rules_block(pm)] if core.rules_block(pm) else []
    if lines:
        parts.append("OKe: lines of PM %s's wikis that may fit this request, beyond the snapshot (a page whole: "
                     "`wiki read <page> --wiki <pm>`):\n%s" % (pm, "\n".join(lines)))
    if parts:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "additionalContext": "\n".join(parts)}}, ensure_ascii=False))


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


def subagent_stop(session, data, team=None, state=None):
    """A subagent that worked as a PM learns into that PM, under a session record of its own.
    `team`: the PM whose session the subagent belongs to in team mode."""
    path, agent = data.get("agent_transcript_path"), data.get("agent_id")
    if not isinstance(path, str) or not path or not isinstance(agent, str) or not agent:
        return
    if team:  # in team mode no subagent learns (a job PM's workers and reviewers): the job PM's own session does
        return
    pm = subagent_pm(path)
    if not pm or pm not in (state or core.load_state())["pms"]:
        return
    sub = "%s-agent-%s" % (session, agent)
    touch_session(sub, pm=pm, agent=True)
    set_transcript(sub, path)
    spawn_extract(sub)


def cmd_hook(args):
    try:
        if os.environ.get("OKE_LEARNER") == "1":
            return 0
        data = json.loads(core.stdin_text() or "{}")
        session = data.get("session_id")
        if not isinstance(session, str) or not session:
            return 0
        mode = data.get("permission_mode")
        cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else None
        if isinstance(mode, str) and mode:
            rec = read_session(session)
            if rec is None or rec.get("permission_mode") != mode:
                # the orchestrator's children start in its permission class (team.launcher_bypasses)
                touch_session(session, permission_mode=mode)
        if args.event == "prompt":  # every prompt of every session: the cheap checks first, in there
            prompt_context(session)
            return 0
        if args.event == "first-prompt":  # the mod calls it once per bound session, with the prompt's text
            first_prompt_context(session, data.get("prompt"))
            return 0
        state = core.load_state()  # read once: nothing below writes it (touch_session writes the session's own file)
        team = is_team_agent(session, state)
        pm = None
        own = read_session(session) or {}
        if cwd and not team and own.get("cwd") != cwd:
            own = touch_session(session, cwd=cwd)  # where it works: learn.exclude reads it
        orch = is_orchestrator(session, state)
        if orch:
            # it learns into the shared wiki, also when this session worked as a PM before /oke:team
            if not own.get("orchestrator") or own.get("pm") or own.get("agent"):
                touch_session(session, orchestrator=True, agent=False, pm=None)
        elif own.get("orchestrator"):
            touch_session(session, orchestrator=False)  # no longer the orchestrator: it learns as any session
        if team and not orch:
            # a PM stopped by `pm rename` is gone from state's records; its own record still names it
            pm = team_pm(session, state) or (own.get("pm") if own.get("pm") in state["pms"] else None)
            if pm and (own.get("pm") != pm or not own.get("agent")):
                touch_session(session, pm=pm, agent=True)  # the PM's own session learns into that PM
        if orch and args.event in ("session-start", "subagent-stop"):
            return 0  # no roster for it: /oke:team gives it the PMs
        if team and not orch and (pm is None or args.event == "session-start"):
            return 0  # no roster for a team agent
        if args.event == "subagent-stop":
            subagent_stop(session, data, pm, state)
            return 0
        if args.event != "session-start":  # pre-compact, session-end, stop
            if isinstance(data.get("transcript_path"), str):
                set_transcript(session, data["transcript_path"])
            import learn  # imports this module: not at the top
            if learn.learning_off(cwd or own.get("cwd")):
                return 0  # paused, or an excluded folder: no extractor starts at all
            if args.event != "stop" or grown_enough(session):
                spawn_extract(session)
            return 0
        set_transcript(session, data.get("transcript_path"))
        import learn  # imports this module: not at the top
        learn.migrate_quietly(state)  # once: the user's own memory.md entries become rules.md
        text = start_context(session, str(data.get("source") or ""), state)
        if text:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": text}}, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001 - a hook runs in every session; it must never break one
        core.log_crash("oke hook %s" % args.event, e)
    return 0


def add_parser(sub):
    be = sub.add_parser("be", help="bind a session to a PM (basic mode)")
    be.add_argument("pm", nargs="?")
    be.add_argument("--none", action="store_true", help="unbind the session")
    be.add_argument("--session")
    be.add_argument("--subagent", action="store_true", help="print the preamble to run the PM as a subagent")
    be.set_defaults(func=lambda args: cmd_be(args))
    hook = sub.add_parser("hook", help="plugin hooks (basic mode)")
    hook.add_argument("event", choices=["session-start", "pre-compact", "session-end", "stop", "prompt", "first-prompt", "subagent-stop"])
    hook.set_defaults(func=lambda args: cmd_hook(args))
    import learn  # imports this module: not at the top
    learn.add_parser(sub)
