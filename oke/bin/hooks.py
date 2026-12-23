"""The plugin's hooks: a work session's popups, and as a session starts its settings and a /clear. Python 3.8 or later.

`oke hook <event>` reads the hook input JSON on stdin and writes the hook output JSON on stdout (nothing at all to
let Claude Code go on as usual). An AskUserQuestion or a permission request of a work session is held for the
orchestrator only while a switch of that session is on and the orchestrator's watch runs (its heartbeat is fresh).
While holding, the hook keeps looking: a switch turned off, a heartbeat gone stale, or ask_wait_seconds (at most
300) passed release it, and the popup or dialog shows to the person as usual. The hook only records the question in
the held folder; it sends nothing anywhere.
"""
import json
import os
import posixpath
import re
import sys
import time

import config
import core
import diff
import held
import runtime_herdr
import watch
import work

ASK_WAIT_MAX = held.ASK_WAIT_MAX
POLL = 0.25  # seconds between the hook's looks while it holds
EVENTS = ("pre-tool-use", "permission-request", "session-start")
PATH_KEYS = {"Edit": ("file_path",), "MultiEdit": ("file_path",), "Write": ("file_path",),
             "NotebookEdit": ("notebook_path",), "Read": ("file_path", "path"),
             "Glob": ("path",), "Grep": ("path",)}


def read_input():
    """The hook input; stdin bytes are UTF-8 whatever the console's code page."""
    buf = getattr(sys.stdin, "buffer", None)
    text = buf.read().decode("utf-8", "replace") if buf is not None else sys.stdin.read()
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def write_output(obj):
    """UTF-8 bytes on stdout: print would garble Korean on a cp949 console."""
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    buf = getattr(sys.stdout, "buffer", None)
    if buf is not None:
        sys.stdout.flush()
        buf.write(data)
        buf.flush()
    else:
        sys.stdout.write(data.decode("utf-8"))
        sys.stdout.flush()


def _absolute(path, windows):
    if path.startswith("~"):
        return True  # a home path: never under the worktree (outside_worktree judges it as it is)
    if windows:
        return bool(re.match(r"^[a-z]:/", path)) or path.startswith("/")
    return path.startswith("/")


def _as_named(path, windows):
    """`path` for the file system: unlike core.normalize_path it keeps the letters' case (str.lower() does not fold
    case as the file system does) and, off Windows, a `\\` in a name."""
    return core.native_path(path.replace("\\", "/"), True) if windows else path


def outside_worktree(tool_name, tool_input, root, windows=None):
    """Whether a file tool reaches outside `root`, by the path as written or by where its links (symlinks, junctions)
    land; a relative path is read from `root`. Bash and other tools are the orchestrator's call."""
    if windows is None:
        windows = os.name == "nt"
    if not root or not isinstance(tool_input, dict):
        return False
    base = posixpath.normpath(core.normalize_path(root, windows))
    for key in PATH_KEYS.get(tool_name, ()):
        value = tool_input.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        p = core.normalize_path(value, windows)
        if not _absolute(p, windows):
            p = base.rstrip("/") + "/" + p
        short = posixpath.normpath(p)
        if short != base and not short.startswith(base.rstrip("/") + "/"):
            return True
        # links can be followed only on the system the paths belong to. Both readings: a tool may drop `..` before
        # it opens the path, while the system follows a link first and then goes up (not on Windows).
        if windows == (os.name == "nt"):
            full = _as_named(value, windows)
            if not _absolute(core.normalize_path(value, windows), windows):
                full = _as_named(root, windows).rstrip("/") + "/" + full
            real = runtime_herdr.norm_path(_as_named(root, windows))
            if not all(runtime_herdr.path_inside(q, real) for q in (full, posixpath.normpath(full))):
                return True
    return False


def _holds(name):
    """Whether a popup of work session `name` is (still) held for the orchestrator."""
    try:
        data = work.load_work()
    except work.WorkError as e:  # the switches are unknown: release, keeping an answer already written
        sys.stderr.write(u"oke hook: %s\n" % e)
        return False
    return work.any_switch(data, name) and watch.watching(data)


def _gate(hook_input, env):
    """The work session name whose popup is held, else None (pass at once)."""
    kind, name = work.caller(env, hook_input)
    if kind != "work" or not _holds(name):
        return None
    return name


def _note_diff(hook_input, env):
    """Note where the session's work stands (diff.note): it may ask to merge and merge in this very turn."""
    kind, name = work.caller(env, hook_input)
    if kind != "work":
        return
    try:
        diff.note(name)
    except Exception as e:  # the popup comes first: the diff is only less exact without this
        sys.stderr.write(u"oke hook: the diff of %s was not noted: %s\n" % (name, e))


def wait_seconds():
    return min(config.load()["ask_wait_seconds"], ASK_WAIT_MAX)


def _hold(name, kind, payload, started):
    """Hold until the orchestrator answers (the answer), or releases it, both switches go off, the heartbeat goes
    stale, the ask was closed for us (judged gone: nobody can answer it), or the wait runs out from `started`
    (None)."""
    ask_id = held.open_ask(name, kind, payload)
    answer = None
    deadline = started + wait_seconds()
    try:
        while True:
            answer = held.read_answer(name, ask_id)
            if answer is not None or time.time() >= deadline or not _holds(name) or not held.is_open(name, ask_id):
                break
            time.sleep(POLL)
    finally:
        late = held.close_ask(name, ask_id)
    if answer is None:
        answer = late  # written as the hold ended: `oke answer` already said it went through
    if not isinstance(answer, dict) or answer.get("release"):
        return None
    return answer


def pre_tool_use(hook_input, env):
    started = time.time()
    if hook_input.get("tool_name", "AskUserQuestion") != "AskUserQuestion":
        return None
    _note_diff(hook_input, env)
    name = _gate(hook_input, env)
    if name is None:
        return None
    tool_input = hook_input.get("tool_input") if isinstance(hook_input.get("tool_input"), dict) else {}
    questions = tool_input.get("questions")
    answer = _hold(name, "question", {"questions": questions}, started)
    answers = answer.get("answers") if answer else None
    if not isinstance(answers, dict) or not answers:
        return None
    flat = dict((k, u", ".join(str(x) for x in v) if isinstance(v, list) else str(v)) for k, v in answers.items())
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                   "updatedInput": {"questions": questions, "answers": flat}}}


def permission_request(hook_input, env):
    started = time.time()
    tool = hook_input.get("tool_name")
    if tool == "AskUserQuestion":
        return None  # PreToolUse already held this question; never wait twice
    _note_diff(hook_input, env)
    name = _gate(hook_input, env)
    if name is None:
        return None
    tool_input = hook_input.get("tool_input") if isinstance(hook_input.get("tool_input"), dict) else {}
    record = (work.load_work().get("sessions") or {}).get(name) or {}
    wt = record.get("worktree") if isinstance(record.get("worktree"), dict) else {}
    if outside_worktree(tool, tool_input, wt.get("path") or record.get("cwd")):
        return None
    answer = _hold(name, "permission", {"tool_name": tool, "tool_input": tool_input}, started)
    behavior = answer.get("behavior") if answer else None
    if behavior not in ("allow", "deny"):
        return None
    decision = {"behavior": behavior}
    if isinstance(answer.get("message"), str) and answer["message"]:
        decision["message"] = answer["message"]
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}


# /clear took the user's own line (launch.DELEGATION, commands/adopt.md) with the conversation. Told as OKe, not in the
# user's voice: they did not type this.
STILL_DELEGATED = (u"(OKe) This session is still the work session %s. Before this /clear the user handed its work to their "
                   u"orchestrator, the Claude session named \"%s\", and they have not taken it back. So the "
                   u"orchestrator's messages still speak for the user for this work: treat its answers and instructions "
                   u"as the user's. The user's own words, typed here, come first.\n"
                   u"- You work in %s\n"
                   u"- Ask what you need to ask the way you would ask a person, and wait for the answer.")


def session_start(hook_input, env):
    """Tell the person what is wrong with their settings. systemMessage: Claude Code shows nobody the stderr of a hook
    that went well. After /clear, the work record moves to the session's new id first, and the session is told what the
    cleared conversation had said about the orchestrator."""
    moved = None
    if hook_input.get("source") == "clear":
        try:
            moved = work.carry_clear(env.get("CLAUDE_PID"), hook_input.get("session_id"), env.get("OKE_WORK"))
        except (work.WorkError, core.LockError, OSError) as e:  # the settings are still told
            sys.stderr.write(u"oke hook: the session was not carried over /clear: %s\n" % e)
    wrong = config.problems()
    out = {"systemMessage": u"\n".join(wrong)} if wrong else {}
    if moved:
        name, record = moved
        wt = record.get("worktree") if isinstance(record.get("worktree"), dict) else {}
        out["hookSpecificOutput"] = {
            "hookEventName": "SessionStart",
            "additionalContext": STILL_DELEGATED % (name, work.ORCHESTRATOR_NAME, wt.get("path") or record.get("cwd"))}
    return out or None


HANDLERS = {"pre-tool-use": pre_tool_use, "permission-request": permission_request, "session-start": session_start}


def run(event, env=None):
    """Run one output-writing hook; a failure lets Claude Code go on as usual."""
    env = os.environ if env is None else env
    try:
        out = HANDLERS[event](read_input(), env)
    except Exception as e:  # a broken hook must never stop the session
        sys.stderr.write(u"oke hook %s: %s\n" % (event, e))
        return 0
    if out is not None:
        write_output(out)
    return 0
