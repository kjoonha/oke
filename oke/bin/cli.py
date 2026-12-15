"""OKe's orchestration commands (the new product). Python 3.8 or later."""
import argparse
import io
import json
import os
import sys

import core
import hooks
import inbox
import launch
import work

WORDS = ("sessions", "level", "handoff", "inbox", "start", "attach", "close", "clean", "hook")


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
        p.set_defaults(func=func)
    return parser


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
    data = work.load_work()
    rows = []
    for name in sorted(data["sessions"]):
        record = work.get_session(data, name)
        rows.append({"name": name, "request": record.get("request"), "level": work.level_of(data, name),
                     "handoff": work.handoff_of(data, name), "alive": work.alive(record),
                     "path": record.get("path"), "started": record.get("started")})
    orch = {"alive": work.orchestrator_alive(data)}
    if args.json:
        say(json.dumps({"orchestrator": orch, "defaults": data["defaults"], "sessions": rows},
                       ensure_ascii=False, indent=2))
        return 0
    say("orchestrator: %s" % ("running" if orch["alive"] else "none"))
    if not rows:
        say("no work sessions")
    for r in rows:
        say("%s  level %d  handoff %s  %s  %s" % (r["name"], r["level"], "on" if r["handoff"] else "off",
                                                   "running" if r["alive"] else "stopped", r["request"] or ""))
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


def inbox_wait(owner):
    seconds = core.load_config().get("inbox_wait_seconds", 86400)
    notes = inbox.wait(owner, float(seconds))
    if not notes:
        return 0
    data = inbox.render(notes).encode("utf-8")
    # The waking hook reads stderr bytes as UTF-8; print would garble Korean on a cp949 console.
    buf = getattr(sys.stderr, "buffer", None)
    if buf is not None:
        buf.write(data)
        buf.flush()
    else:
        sys.stderr.write(data.decode("utf-8"))
        sys.stderr.flush()
    return 2


def cmd_hook(args):
    if args.event == "wait-inbox":
        owner = hooks.wait_owner(hooks.read_input(), os.environ)
        return inbox_wait(owner) if owner else 0
    return hooks.run(args.event)


def cmd_start(args):
    request = args.request
    if args.request_file:
        try:
            with io.open(args.request_file, encoding="utf-8") as f:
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
    out = launch.clean(args.name, force_branch=args.force_branch)
    say("cleaned %s (worktree %s, branch %s)" % (
        args.name, "removed" if out["worktree_removed"] else "none",
        "deleted" if out["branch_deleted"] else ("kept: %s" % out["branch"] if out["branch"] else "none")))
    return 0


def main(argv):
    try:
        args = build_parser().parse_args(list(argv))
    except SystemExit as e:
        return 1 if e.code else 0
    if not getattr(args, "func", None):
        return fail("missing command")
    try:
        return args.func(args) or 0
    except work.WorkError as e:
        return fail(str(e))
