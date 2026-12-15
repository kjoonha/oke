"""The question hooks of a work session. Python 3.8 or later.

`oke hook <event>` reads the hook input JSON on stdin and writes the hook output JSON on stdout
(nothing at all to let Claude Code go on as usual). Questions and permission requests of a work
session at level 2 or 3 are held while the orchestrator answers; without a live orchestrator, at
level 1, or outside a work session they pass at once to the person. This module imports nothing of
team mode.
"""
import json
import os
import posixpath
import re
import subprocess
import sys
import time

import core
import inbox
import work

ASK_WAIT_MAX = 300  # hooks.json kills a hook at 360 s; never wait so long that close_ask is skipped
EVENTS = ("pre-tool-use", "permission-request", "stop", "stop-failure", "wait-inbox")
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
    if windows:
        return bool(re.match(r"^[a-z]:/", path)) or path.startswith("/")
    return path.startswith("/")


def outside_worktree(tool_name, tool_input, root, windows=None):
    """Whether a file tool reaches outside `root`. Bash and other tools are the orchestrator's call."""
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
        p = posixpath.normpath(p)
        if p != base and not p.startswith(base.rstrip("/") + "/"):
            return True
    return False


def _gate(hook_input, env):
    """The work session name whose questions the orchestrator answers, else None (pass at once)."""
    kind, name = work.caller(env, hook_input)
    if kind != "work":
        return None
    data = work.load_work()
    if work.level_of(data, name) < 2 or not work.orchestrator_alive(data):
        return None
    return name


def _ask(name, kind, payload, text):
    """Hold the hook until the orchestrator answers or ask_wait_seconds pass (then None)."""
    ask_id = inbox.open_ask(name, kind, payload)
    try:
        inbox.post("orchestrator", kind, text, name, ask=ask_id)
        seconds = min(float(core.load_config().get("ask_wait_seconds", 300)), ASK_WAIT_MAX)
        answer = inbox.wait_answer(name, ask_id, seconds)
    finally:
        inbox.close_ask(name, ask_id)
    return answer if isinstance(answer, dict) else None


def _question_text(questions):
    lines = []
    for q in questions if isinstance(questions, list) else []:
        if not isinstance(q, dict):
            continue
        lines.append(u"Q: %s%s" % (q.get("question") or "", " (pick any)" if q.get("multiSelect") else ""))
        for o in q.get("options") or []:
            if isinstance(o, dict):
                desc = o.get("description")
                lines.append(u"  - %s%s" % (o.get("label") or "", u": %s" % desc if desc else ""))
    return u"\n".join(lines)


def pre_tool_use(hook_input, env):
    if hook_input.get("tool_name", "AskUserQuestion") != "AskUserQuestion":
        return None
    name = _gate(hook_input, env)
    if name is None:
        return None
    tool_input = hook_input.get("tool_input") if isinstance(hook_input.get("tool_input"), dict) else {}
    questions = tool_input.get("questions")
    answer = _ask(name, "question", {"questions": questions}, _question_text(questions))
    answers = answer.get("answers") if answer else None
    if not isinstance(answers, dict) or not answers:
        return None
    flat = dict((k, u", ".join(str(x) for x in v) if isinstance(v, list) else str(v)) for k, v in answers.items())
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                   "updatedInput": {"questions": questions, "answers": flat}}}


def permission_request(hook_input, env):
    tool = hook_input.get("tool_name")
    if tool == "AskUserQuestion":
        return None  # PreToolUse already held this question; never wait twice
    name = _gate(hook_input, env)
    if name is None:
        return None
    tool_input = hook_input.get("tool_input") if isinstance(hook_input.get("tool_input"), dict) else {}
    record = (work.load_work().get("sessions") or {}).get(name) or {}
    wt = record.get("worktree") if isinstance(record.get("worktree"), dict) else {}
    if outside_worktree(tool, tool_input, wt.get("path") or record.get("cwd")):
        return None
    text = u"%s wants permission: %s" % (tool, json.dumps(tool_input, ensure_ascii=False))
    answer = _ask(name, "permission", {"tool_name": tool, "tool_input": tool_input}, text)
    behavior = answer.get("behavior") if answer else None
    if behavior not in ("allow", "deny"):
        return None
    decision = {"behavior": behavior}
    if isinstance(answer.get("message"), str) and answer["message"]:
        decision["message"] = answer["message"]
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}


def _write_last(name, kind, message):
    core.write_json_atomic(os.path.join(work.session_dir(name), "last.json"),
                           {"at": time.time(), "kind": kind, "message": message})


def _tell_orchestrator(name, kind, text):
    data = work.load_work()
    if work.level_of(data, name) >= 2 and work.orchestrator_alive(data):
        inbox.post("orchestrator", kind, text, name)


def stop(hook_input, env):
    kind, name = work.caller(env, hook_input)
    if kind != "work":
        return None
    message = hook_input.get("last_assistant_message")
    message = message if isinstance(message, str) else ""
    _write_last(name, "turn-end", message)
    macro = False
    with core.locked("work"):
        data = work.load_work()
        record = (data.get("sessions") or {}).get(name)
        if isinstance(record, dict) and record.get("macro_at") and record.get("macro_delivered_at"):
            record.pop("macro_at")
            record.pop("macro_delivered_at")
            work.save_work(data)
            macro = True
    if macro:
        post_macro_check(name)
    _tell_orchestrator(name, "turn-end", message)
    return None


def stop_failure(hook_input, env):
    kind, name = work.caller(env, hook_input)
    if kind != "work":
        return None
    parts = [hook_input.get(k) for k in ("error", "error_details", "last_assistant_message")]
    message = u": ".join(p for p in parts if isinstance(p, str) and p) or "the turn ended with an error"
    _write_last(name, "error", message)
    _tell_orchestrator(name, "error", message)
    return None


def post_macro_check(name):
    """A warning in the record when the worktree holds anything uncommitted after a macro."""
    record = work.get_session(work.load_work(), name)
    wt = record.get("worktree") if isinstance(record.get("worktree"), dict) else {}
    root = wt.get("path") or record.get("cwd")
    if not root or not os.path.isdir(root):
        return None
    try:
        out = subprocess.run(["git", "-c", "core.quotepath=false", "-C", root, "status", "--porcelain", "-uall"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    status = out.decode("utf-8", "replace").strip()
    if not status:
        return None
    warning = u"uncommitted changes after the macro:\n%s" % status
    with core.locked("work"):
        data = work.load_work()
        if name in data["sessions"]:
            data["sessions"][name]["warning"] = warning
            work.save_work(data)
    return warning


def wait_owner(hook_input, env):
    """Whose inbox the waking hook watches: the work name, "orchestrator", or None (exit at once)."""
    kind, name = work.caller(env, hook_input)
    if kind == "work":
        return name
    if kind == "orchestrator":
        return "orchestrator"
    return None


HANDLERS = {"pre-tool-use": pre_tool_use, "permission-request": permission_request,
            "stop": stop, "stop-failure": stop_failure}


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
