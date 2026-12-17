"""OKe's commands. Python 3.8 or later."""
import argparse
import io
import json
import os
import sys

import adopt
import automate
import board
import core
import hooks
import launch
import watch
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
    sw = sub.add_parser("switch", help="whether the orchestrator acts for a session before / after its handoff")
    sw.add_argument("words", nargs="*", metavar="[name] [before|after] [on|off]")
    sw.add_argument("--default", action="store_true", help="the switches of new sessions")
    sw.set_defaults(func=cmd_switch)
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
    st.add_argument("--before", choices=("on", "off"), help="the before-handoff switch (default: the default)")
    st.add_argument("--after", choices=("on", "off"), help="the after-handoff switch (default: the default)")
    st.set_defaults(func=cmd_start)
    ad = sub.add_parser("adopt", help="hand this Claude Code session to the orchestrator as a work session")
    ad.add_argument("name")
    note = ad.add_mutually_exclusive_group()
    note.add_argument("--note", metavar="TEXT")
    note.add_argument("--note-file", metavar="FILE", help="a file with the note; - reads stdin")
    ad.add_argument("--json", action="store_true")
    ad.set_defaults(func=cmd_adopt)
    for word, text, func in (("attach", "show a work session", cmd_attach),
                             ("close", "close a work session's place", cmd_close)):
        p = sub.add_parser(word, help=text)
        p.add_argument("name")
        p.set_defaults(func=func)
    rl = sub.add_parser("release", help="let a work session go: the orchestrator stops acting for it")
    rl.add_argument("name")
    rl.set_defaults(func=cmd_release)
    sub.add_parser("orchestrate", help="record this Claude Code session as the orchestrator").set_defaults(
        func=cmd_orchestrate)
    an = sub.add_parser("answer", help="answer a work session's held popup, or release it to the person")
    an.add_argument("name")
    an.add_argument("--ask", metavar="ID", help="the held ask (oke look <name> shows it)")
    an.add_argument("--json", action="store_true", help="the text is a JSON object of question: answer")
    an.add_argument("--release", action="store_true", help="show the session's own popup or dialog to the person")
    an.add_argument("text", nargs="*")
    an.set_defaults(func=cmd_answer)
    wa = sub.add_parser("watch", help="print one line per change of the watched sessions (run under Monitor)")
    wa.set_defaults(func=cmd_watch)
    lk = sub.add_parser("look", help="a work session's state, held popups and last message")
    lk.add_argument("name")
    lk.set_defaults(func=cmd_look)
    wh = sub.add_parser("where", help="where OKe keeps its files")
    wh.add_argument("--json", action="store_true")
    wh.set_defaults(func=cmd_where)
    bd = sub.add_parser("board", help="one row per work session: its state, last message and switches")
    bd.add_argument("--json", action="store_true")
    bd.set_defaults(func=cmd_board)
    bn = sub.add_parser("band", help="one session's band: whether the orchestrator watches it")
    bn.add_argument("--session", required=True)
    bn.add_argument("--json", action="store_true")
    bn.set_defaults(func=cmd_band)
    automate.add_parser(sub, automate.cmd)
    return parser


def rest(args):
    """The text after `--` (main took it from argv), as one string."""
    return u" ".join(args.text)


def cmd_orchestrate(args):
    got = work.orchestrate()
    # the plugin's monitor starts `oke watch` as /oke:orchestrate runs: say whether it beats for this session
    got["watching"] = watch.wait_watching(got["orchestrator"]["session"])
    say(json.dumps(got, ensure_ascii=False, indent=2))
    return 0


def cmd_answer(args):
    text = rest(args)
    if not args.ask:
        return fail("answer needs --ask ID: it answers a held popup. A plain question or instruction goes to the "
                    "session with SendMessage")
    if args.release:
        if text:
            return fail("--release takes no text")
        work.release(args.name, args.ask)
        return 0
    if not text:
        return fail("answer needs the text after --")
    work.answer(args.name, args.ask, text, as_json=args.json)
    return 0


def cmd_watch(args):
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        return fail("run oke watch inside the orchestrator's Claude Code session")
    return watch.run(sid)


def cmd_look(args):
    say(watch.look(args.name))
    return 0


def cmd_where(args):
    paths = {"home": core.oke_home(), "work": work.work_path(), "orchestrator_name": work.ORCHESTRATOR_NAME,
             "former_name": work.FORMER_NAME}
    say(json.dumps(paths) if args.json else "\n".join("%s: %s" % kv for kv in sorted(paths.items())))
    return 0


def cmd_band(args):
    b = board.band(args.session)
    say(json.dumps(b, ensure_ascii=False) if args.json else u"%(role)s %(state)s" % b)


def cmd_board(args):
    b = board.board()
    say(json.dumps(b, ensure_ascii=False) if args.json else board.text(b))
    return 0


def say(text):
    sys.stdout.write(text + u"\n")


def fail(text):
    sys.stderr.write(u"oke: %s\n" % text)
    return 1


def on_off(on):
    return "on" if on else "off"


def cmd_switch(args):
    words = list(args.words)
    name = None if args.default else (words.pop(0) if words else None)
    if not args.default and name is None:
        return fail("switch needs a session name, or --default")
    if not words:
        data = work.load_work()
        if name is None:
            values = [data["defaults"][w] for w in work.SWITCHES]
        else:
            work.get_session(data, name)
            values = [work.switch_of(data, name, w) for w in work.SWITCHES]
        say(", ".join("%s %s" % (w, on_off(v)) for w, v in zip(work.SWITCHES, values)))
        return 0
    if len(words) != 2:
        return fail("use: switch <name> before|after on|off, or switch --default before|after on|off")
    which, value = words
    if which not in work.SWITCHES:
        return fail("a switch is before or after")
    if value not in ("on", "off"):
        return fail("a switch is on or off")
    work.set_switch(name, which, value == "on")
    return 0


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
        rows.append({"name": name, "request": record.get("request"), "before": work.switch_of(data, name, "before"),
                     "after": work.switch_of(data, name, "after"), "alive": alive(record),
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
        say("%s  before %s  after %s  %s  %s" % (r["name"], on_off(r["before"]), on_off(r["after"]),
                                                   {True: "running", False: "stopped", None: "unknown"}[r["alive"]],
                                                   r["request"] or ""))
    return 0


def cmd_hook(args):
    return hooks.run(args.event)


def cmd_start(args):
    request = args.request
    if args.request_file:
        try:
            with io.open(args.request_file, encoding="utf-8-sig") as f:  # Notepad's UTF-8 starts with a BOM
                request = f.read()
        except (IOError, OSError, ValueError) as e:
            return fail("cannot read %s: %s" % (args.request_file, e))
    record = launch.start(args.name, request, path=args.path, worktree=args.worktree,
                          before=None if args.before is None else args.before == "on",
                          after=None if args.after is None else args.after == "on")
    say("started %s%s" % (args.name, " in %s" % record["cwd"] if record.get("cwd") else ""))
    return 0


def cmd_adopt(args):
    note = args.note
    if args.note_file:
        try:
            if args.note_file == "-":
                note = sys.stdin.buffer.read().decode("utf-8-sig")
            else:
                with io.open(args.note_file, encoding="utf-8-sig") as f:
                    note = f.read()
        except (IOError, OSError, ValueError) as e:
            return fail("cannot read %s: %s" % (args.note_file, e))
    got = adopt.adopt(args.name, note)
    if args.json:
        say(json.dumps(got, ensure_ascii=False))
        return 0
    say("adopted %s (boundary: %s)" % (got["name"], got["boundary"]))
    if got["inbound"] not in (None, "accept"):  # unset: local sessions' messages land
        say(adopt.INBOUND_LINE)
    return 0


def cmd_attach(args):
    hint = launch.attach(args.name)
    if hint:
        say(hint)
    return 0


def cmd_close(args):
    text = launch.close(args.name)
    if text:
        say(text)
    return 0


def cmd_release(args):
    n = adopt.release_session(args.name)
    say("released %s" % args.name + (" (%d held popup(s) shown to you)" % n if n else ""))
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
