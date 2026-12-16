"""OKe's commands. Python 3.8 or later."""
import argparse
import io
import json
import os
import sys

import automate
import board
import core
import hooks
import inbox
import launch
import work

class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write("oke: %s\n" % message)
        raise SystemExit(2)


def build_parser():
    parser = Parser(prog="oke")
    sub = parser.add_subparsers(dest="cmd")
    s = sub.add_parser("sessions", help="the work sessions")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_sessions)
    lv = sub.add_parser("level", help="how much the orchestrator answers for a session (1, 2 or 3)")
    lv.add_argument("name", nargs="?")
    lv.add_argument("value", nargs="?")
    lv.add_argument("--default", metavar="LEVEL", help="the level of new sessions")
    lv.set_defaults(func=cmd_level)
    ho = sub.add_parser("handoff", help="whether the orchestrator also answers after the handoff (on or off)")
    ho.add_argument("name", nargs="?")
    ho.add_argument("value", nargs="?")
    ho.add_argument("--default", metavar="on|off", help="the setting of new sessions")
    ho.set_defaults(func=cmd_handoff)
    ib = sub.add_parser("inbox", help="a session's note inbox")
    ibs = ib.add_subparsers(dest="inbox_cmd")
    iw = ibs.add_parser("wait", help="wait for notes; print them to stderr and exit 2 (wakes the session)")
    iw.add_argument("owner", help="a work session name, or orchestrator")
    iw.set_defaults(func=cmd_inbox_wait)
    hk = sub.add_parser("hook", help="run one of the plugin's hooks (hook input JSON on stdin)")
    hk.add_argument("event", choices=hooks.EVENTS)
    hk.set_defaults(func=cmd_hook)
    st = sub.add_parser("start", help="start a work session")
    st.add_argument("name")
    group = st.add_mutually_exclusive_group(required=True)
    group.add_argument("--request", metavar="TEXT")
    group.add_argument("--request-file", metavar="FILE")
    st.add_argument("--path", metavar="P")
    st.add_argument("--worktree", choices=launch.MODES, default="auto")
    st.add_argument("--size", choices=launch.SIZES)
    st.add_argument("--level", choices=("1", "2", "3"))
    st.add_argument("--handoff", choices=("on", "off"))
    st.set_defaults(func=cmd_start)
    for word, text, func in (("attach", "show a work session", cmd_attach), ("close", "close a work session's place", cmd_close),
                             ("clean", "remove a work session, its worktree and its record", cmd_clean)):
        p = sub.add_parser(word, help=text)
        p.add_argument("name")
        if word == "clean":
            p.add_argument("--force-branch", action="store_true", help="delete the branch even if not merged")
            p.add_argument("--discard-ignored", action="store_true",
                           help="first delete the worktree's ignored files (yours to pass, never the orchestrator's)")
        p.set_defaults(func=func)
    sub.add_parser("orchestrate", help="record this Claude Code session as the orchestrator").set_defaults(
        func=cmd_orchestrate)
    an = sub.add_parser("answer", help="answer a work session's question, permission request or note")
    an.add_argument("name")
    an.add_argument("--ask", metavar="ID")
    an.add_argument("--json", action="store_true", help="the text is a JSON object of question: answer")
    an.add_argument("--basis", default="", metavar="TEXT")
    an.add_argument("--guess", action="store_true")
    an.add_argument("--pass", dest="pass_", action="store_true",
                    help="hand the held question (--ask ID) to the user at once: the popup or dialog shows")
    an.add_argument("text", nargs="*")
    an.set_defaults(func=cmd_answer)
    sd = sub.add_parser("send", help="send a note to a work session")
    sd.add_argument("name")
    sd.add_argument("--macro", action="store_true")
    sd.add_argument("--from", dest="sender", choices=work.SENDERS, metavar="user|orchestrator",
                    help="who speaks (default: orchestrator inside the orchestrator, else user); the user's words "
                         "are typed into a herdr session")
    sd.add_argument("text", nargs="*")
    sd.set_defaults(func=cmd_send)
    bd = sub.add_parser("board", help="one row per work session: its state, level and handoff")
    bd.add_argument("--json", action="store_true")
    bd.set_defaults(func=cmd_board)
    automate.add_parser(sub, automate.cmd)
    return parser


def rest(args):
    words = list(args.text)
    if words and words[0] == "--":
        words = words[1:]
    return u" ".join(words)


def cmd_orchestrate(args):
    say(json.dumps(work.orchestrate(), ensure_ascii=False, indent=2))
    return 0


def cmd_answer(args):
    text = rest(args)
    if args.pass_:
        if not args.ask:
            return fail("--pass needs --ask ID")
        work.pass_ask(args.name, args.ask, basis=args.basis)
        return 0
    if not text:
        return fail("answer needs the text after --")
    work.answer(args.name, text, ask=args.ask, basis=args.basis, guess=args.guess, as_json=args.json)
    return 0


def cmd_board(args):
    b = board.board()
    say(json.dumps(b, ensure_ascii=False) if args.json else board.text(b))
    return 0


def cmd_send(args):
    text = rest(args)
    if not text:
        return fail("send needs the text after --")
    typed = work.send(args.name, text, sender=args.sender or work.default_sender(), macro=args.macro)
    say("typed into %s" % args.name if typed else "sent to %s as a note" % args.name)
    return 0


def say(text):
    sys.stdout.write(text + u"\n")


def fail(text):
    sys.stderr.write(u"oke: %s\n" % text)
    return 1


def parse_level(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        raise work.WorkError("level must be 1, 2 or 3")


def parse_on_off(text):
    if text in ("on", "off"):
        return text == "on"
    raise work.WorkError("handoff must be on or off")


def cmd_sessions(args):
    """One row per session; `alive` is null (unknown) when the live sessions cannot be listed."""
    data = work.load_work()
    try:
        agents = work.live_sessions()  # one look for every row
    except work.LookError as e:
        agents = None
        sys.stderr.write(u"oke: %s\n" % e)

    def alive(record):
        return None if agents is None else work.alive(record, agents)
    rows = []
    for name in sorted(data["sessions"]):
        record = work.get_session(data, name)
        rows.append({"name": name, "request": record.get("request"), "level": work.level_of(data, name),
                     "handoff": work.handoff_of(data, name), "alive": alive(record),
                     "path": record.get("path"), "started": record.get("started")})
    orch = {"alive": None if agents is None else work.orchestrator_alive(data, agents)}
    if args.json:
        say(json.dumps({"orchestrator": orch, "defaults": data["defaults"], "sessions": rows},
                       ensure_ascii=False, indent=2))
        return 0
    say("orchestrator: %s" % {True: "running", False: "none", None: "unknown"}[orch["alive"]])
    if not rows:
        say("no work sessions")
    for r in rows:
        say("%s  level %d  handoff %s  %s  %s" % (r["name"], r["level"], "on" if r["handoff"] else "off",
                                                   {True: "running", False: "stopped", None: "unknown"}[r["alive"]],
                                                   r["request"] or ""))
    return 0


def cmd_level(args):
    if args.default is not None:
        if args.name is not None or args.value is not None:
            return fail("use either <name> <level> or --default <level>")
        work.set_level(None, parse_level(args.default))
        return 0
    if args.name is None:
        return fail("level needs a session name, or --default <1|2|3>")
    if args.value is None:
        data = work.load_work()
        work.get_session(data, args.name)
        say(str(work.level_of(data, args.name)))
        return 0
    work.set_level(args.name, parse_level(args.value))
    return 0


def cmd_handoff(args):
    if args.default is not None:
        if args.name is not None or args.value is not None:
            return fail("use either <name> <on|off> or --default <on|off>")
        work.set_handoff(None, parse_on_off(args.default))
        return 0
    if args.name is None:
        return fail("handoff needs a session name, or --default <on|off>")
    if args.value is None:
        data = work.load_work()
        work.get_session(data, args.name)
        say("on" if work.handoff_of(data, args.name) else "off")
        return 0
    work.set_handoff(args.name, parse_on_off(args.value))
    return 0


def cmd_inbox_wait(args):
    return inbox_wait(args.owner)


def owner_alive(owner, session_id=None):
    """Whether the inbox's owner still runs: the registered orchestrator (still this caller's session, when known),
    or the work session of that name."""
    def alive():
        data = work.load_work()
        if owner == "orchestrator":
            orch = data.get("orchestrator")
            if not isinstance(orch, dict) or (session_id and orch.get("session") != session_id):
                return False
            return work.orchestrator_alive(data)
        record = (data.get("sessions") or {}).get(owner)
        if not isinstance(record, dict):
            return False
        record.setdefault("name", owner)
        return work.alive(record)
    return alive


def inbox_wait(owner, session_id=None):
    seconds = core.load_config().get("inbox_wait_seconds", 86400)
    names = []
    notes = inbox.wait(owner, float(seconds), alive=owner_alive(owner, session_id), names_out=names)
    if not notes:
        return 0
    if owner != "orchestrator":
        try:
            work.mark_macro_delivered(owner, notes)
        except Exception as e:  # the notes are already taken: deliver them anyway
            sys.stderr.write(u"oke: could not stamp the macro delivery: %s\n" % e)
    try:
        data = inbox.render(notes).encode("utf-8")
        # The waking hook reads stderr bytes as UTF-8; print would garble Korean on a cp949 console.
        buf = getattr(sys.stderr, "buffer", None)
        if buf is not None:
            buf.write(data)
            buf.flush()
        else:
            sys.stderr.write(data.decode("utf-8"))
            sys.stderr.flush()
    except Exception:
        inbox.put_back(owner, names)  # not delivered: the next watcher takes them
        raise
    return 2


def cmd_hook(args):
    if args.event == "wait-inbox":
        hook_input = hooks.read_input()
        owner = hooks.wait_owner(hook_input, os.environ)
        if not owner:
            return 0
        try:
            return inbox_wait(owner, hook_input.get("session_id"))
        except Exception as e:  # never a traceback, never exit 2 without notes
            sys.stderr.write(u"oke hook wait-inbox: %s\n" % e)
            return 0
    return hooks.run(args.event)


def cmd_start(args):
    request = args.request
    if args.request_file:
        try:
            with io.open(args.request_file, encoding="utf-8-sig") as f:  # Notepad's UTF-8 starts with a BOM
                request = f.read()
        except (IOError, OSError, ValueError) as e:
            return fail("cannot read %s: %s" % (args.request_file, e))
    record = launch.start(args.name, request, path=args.path, worktree=args.worktree, size=args.size,
                          level=int(args.level) if args.level else None,
                          handoff=None if args.handoff is None else args.handoff == "on")
    say("started %s%s" % (args.name, " in %s" % record["cwd"] if record.get("cwd") else ""))
    return 0


def cmd_attach(args):
    hint = launch.attach(args.name)
    if hint:
        say(hint)
    return 0


def cmd_close(args):
    launch.close(args.name)
    return 0


def cmd_clean(args):
    out = launch.clean(args.name, force_branch=args.force_branch, discard_ignored=args.discard_ignored)
    say("cleaned %s (worktree %s, branch %s)" % (
        args.name, "removed" if out["worktree_removed"] else "none",
        "deleted" if out["branch_deleted"] else ("kept: %s" % out["branch"] if out["branch"] else "none")))
    return 0


def main(argv):
    argv = list(argv)
    # The words after `--` are the message, taken here: argparse before 3.12 mishandles `--` before a
    # nargs="*" positional inside a subcommand ("unrecognized arguments: -- x").
    tail = None
    if "--" in argv:
        cut = argv.index("--")
        argv, tail = argv[:cut], argv[cut + 1:]
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    if tail is not None:
        if not hasattr(args, "text"):
            return fail("this command takes no text after --")
        args.text = list(args.text or []) + tail
    if not getattr(args, "func", None):
        return fail("missing command")
    try:
        return args.func(args) or 0
    except (work.WorkError, core.LockError) as e:
        return fail(str(e))
