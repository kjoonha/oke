"""OKe's commands. Python 3.8 or later."""
import argparse
import io
import json
import os
import sys

import adopt
import after
import board
import config
import core
import decisions
import diff
import doctor
import hooks
import launch
import termbg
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
    sw = sub.add_parser("switch", help="whether the orchestrator answers a session (answer) and handles its handoff (ship)")
    sw.add_argument("words", nargs="*", metavar="[name] [answer|ship] [on|off]")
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
    group.add_argument("--now", action="store_true", help="start one that waits (--after), as it was given")
    st.add_argument("--after", metavar="NAME", help="start it only once the work of this session is merged")
    st.add_argument("--path", metavar="P")
    st.add_argument("--worktree", choices=launch.MODES, default="auto")
    st.add_argument("--answer", choices=("on", "off"), help="auto-answer: the orchestrator answers the session up to its handoff (default: the default)")
    st.add_argument("--ship", choices=("on", "off"), help="auto-ship: the orchestrator handles the handoff: merge, PR or leave it (default: the default)")
    st.set_defaults(func=cmd_start)
    ad = sub.add_parser("adopt", help="hand this Claude Code session to the orchestrator as a work session")
    ad.add_argument("name")
    note = ad.add_mutually_exclusive_group()
    note.add_argument("--note", metavar="TEXT")
    note.add_argument("--note-file", metavar="FILE", help="a file with the note; - reads stdin")
    ad.add_argument("--json", action="store_true")
    ad.set_defaults(func=cmd_adopt)
    for word, text, func in (("attach", "show a work session", cmd_attach),
                             ("resume", "go on with a work session that ended", cmd_resume),
                             ("close", "close a work session's place", cmd_close)):
        p = sub.add_parser(word, help=text)
        p.add_argument("name")
        p.set_defaults(func=func)
    rl = sub.add_parser("release", help="let a work session go: the orchestrator stops acting for it")
    rl.add_argument("name")
    rl.set_defaults(func=cmd_release)
    oc = sub.add_parser("orchestrate", help="record this Claude Code session as the orchestrator")
    oc.add_argument("--stop", action="store_true", help="end the role: no session is the orchestrator")
    oc.set_defaults(func=cmd_orchestrate)
    an = sub.add_parser("answer", help="answer a work session's held popup, or release it to the person")
    an.add_argument("name")
    an.add_argument("--ask", metavar="ID", help="the held ask (oke look <name> shows it)")
    an.add_argument("--json", action="store_true", help="the text is a JSON object of question: answer")
    an.add_argument("--release", action="store_true", help="show the session's own popup or dialog to the person")
    an.add_argument("text", nargs="*")
    an.set_defaults(func=cmd_answer)
    lv = sub.add_parser("leave", help="leave what a work session asks in its last message to the person")
    lv.add_argument("name")
    lv.set_defaults(func=cmd_leave)
    wa = sub.add_parser("watch", help="print one line per change of the watched sessions (run under Monitor)")
    wa.set_defaults(func=cmd_watch)
    lk = sub.add_parser("look", help="a work session's state, held popups and last message")
    lk.add_argument("name")
    lk.set_defaults(func=cmd_look)
    df = sub.add_parser("diff", help="everything a work session changed, as one commit")
    df.add_argument("name")
    df.add_argument("--json", action="store_true")
    what = df.add_mutually_exclusive_group()
    what.add_argument("--patch", action="store_true", help="the changed lines, not only the files")
    what.add_argument("--open", action="store_true", help="show it in config.json's diff_tool")
    what.add_argument("--note", action="store_true", help="note where the work stands, for a diff after its merge")
    df.add_argument("--file", action="append", metavar="PATH", help="with --patch: only this file (repeatable)")
    df.add_argument("--from", dest="start", metavar="COMMIT", help="with --patch: base of an earlier --json")
    df.add_argument("--to", metavar="TREE", help="with --patch: to of an earlier --json")
    df.set_defaults(func=cmd_diff)
    mm = sub.add_parser("memo", help="the person's own memo on a work session")
    mm.add_argument("name")
    mm.add_argument("--file", metavar="FILE", help="write it from a file (- reads stdin); an empty one deletes it")
    mm.set_defaults(func=cmd_memo)
    dc = sub.add_parser("decisions", help="what the orchestrator answered a work session, and to what")
    dc.add_argument("name", nargs="?", help="without it: every session, released ones included")
    dc.add_argument("--since", metavar="WHEN", help="2d, 8h, 30m, 23:00, 12-22 or 2026-12-22, a date also with a time")
    dc.add_argument("--json", action="store_true")
    dc.set_defaults(func=cmd_decisions)
    dr = sub.add_parser("doctor", help="whether what OKe needs is there, and how to put right what is not")
    dr.set_defaults(func=cmd_doctor)
    wh = sub.add_parser("where", help="where OKe keeps its files")
    wh.add_argument("--json", action="store_true")
    wh.set_defaults(func=cmd_where)
    tm = sub.add_parser("terminal", help="whether this terminal's background is light or dark")
    tm.add_argument("--json", action="store_true")
    tm.set_defaults(func=cmd_terminal)
    bd = sub.add_parser("board", help="one row per work session: its state, last message and switches")
    bd.add_argument("--json", action="store_true")
    bd.set_defaults(func=cmd_board)
    bn = sub.add_parser("band", help="one session's band: whether the orchestrator watches it")
    bn.add_argument("--session", required=True)
    bn.add_argument("--json", action="store_true")
    bn.set_defaults(func=cmd_band)
    return parser


def rest(args):
    """The text after `--` (main took it from argv), as one string."""
    return u" ".join(args.text)


def cmd_orchestrate(args):
    if args.stop:
        say("no session orchestrates now" if work.stop_orchestrating() else "no session was the orchestrator")
        return 0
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


def cmd_diff(args):
    if args.note:
        diff.note(args.name)
    elif args.open:
        diff.open_tool(args.name)
    elif args.patch:
        ends = (args.start, args.to)
        if not all(ends):
            s = diff.summary(args.name)
            ends = (s["base"], s["to"])
        found = diff.patches(args.name, ends[0], ends[1], args.file)
        say(json.dumps(found, ensure_ascii=False) if args.json else u"\n".join(
            u"%s%s\n%s" % (p["path"], u" (cut)" if p["cut"] else u"", p["patch"]) for p in found))
    else:
        s = diff.summary(args.name)
        say(json.dumps(dict(s, notices=diff.notices(s)), ensure_ascii=False) if args.json else diff.text(s))
    return 0


def cmd_memo(args):
    if args.file:
        work.set_memo(args.name, read_file(args.file))
        return 0
    say(work.memo_of(work.get_session(work.load_work(), args.name)) or u"no memo")
    return 0


def cmd_decisions(args):
    cut = None if args.since is None else decisions.since(args.since)
    found = decisions.all_entries(cut) if args.name is None else decisions.entries(args.name, cut)
    say(json.dumps(found, ensure_ascii=False) if args.json else decisions.text(found, cut))
    return 0


def cmd_doctor(args):
    found = doctor.checks()
    say(doctor.text(found))
    return 1 if any(level == "FAIL" for level, _, _ in found) else 0


def cmd_where(args):
    paths = {"home": core.oke_home(), "work": work.work_path(), "orchestrator_name": work.ORCHESTRATOR_NAME,
             "former_name": work.FORMER_NAME}
    say(json.dumps(paths) if args.json else "\n".join("%s: %s" % kv for kv in sorted(paths.items())))
    return 0


def cmd_terminal(args):
    b = termbg.background()
    say(json.dumps({"background": b}) if args.json else b or "unknown")


def cmd_band(args):
    b = board.band(args.session)
    say(json.dumps(b, ensure_ascii=False) if args.json else u"%(role)s %(state)s" % b)


def cmd_board(args):
    b = board.board()
    say(json.dumps(b, ensure_ascii=False) if args.json else board.text(b))
    return 0


def say(text):
    sys.stdout.write(text + u"\n")


def read_file(path):
    """The UTF-8 text of `path`, a BOM (Notepad's) dropped; `-` is stdin, whatever the console's code page.
    WorkError when it cannot be read."""
    try:
        if path == "-":
            return sys.stdin.buffer.read().decode("utf-8-sig")
        with io.open(path, encoding="utf-8-sig") as f:
            return f.read()
    except (OSError, ValueError) as e:
        raise work.WorkError("cannot read %s: %s" % (path, e))


def fail(text):
    sys.stderr.write(u"oke: %s\n" % text)
    return 1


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
        say(", ".join("%s %s" % (w, work.on_off(v)) for w, v in zip(work.SWITCHES, values)))
        return 0
    if len(words) != 2:
        return fail("use: switch <name> answer|ship on|off, or switch --default answer|ship on|off")
    which, value = words
    if which not in work.SWITCHES:
        return fail("a switch is answer or ship")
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
        rows.append({"name": name, "request": record.get("request"), "answer": work.switch_of(data, name, "answer"),
                     "ship": work.switch_of(data, name, "ship"), "alive": alive(record),
                     "path": record.get("path"), "started": record.get("started"),
                     "after": (after.of(record) or {}).get("after")})
    orch = {"alive": None if agents is None else work.orchestrator_alive(data, agents)}
    if args.json:
        say(json.dumps({"orchestrator": orch, "defaults": data["defaults"], "sessions": rows},
                       ensure_ascii=False, indent=2))
        return 0
    say("orchestrator: %s" % {True: "running", False: "none", None: "unknown"}[orch["alive"]])
    if not rows:
        say("no work sessions")
    for r in rows:
        say("%s  answer %s  ship %s  %s  %s" % (r["name"], work.on_off(r["answer"]), work.on_off(r["ship"]),
                                                   "waits for " + r["after"] if r["after"] else
                                                   {True: "running", False: "stopped", None: "unknown"}[r["alive"]],
                                                   r["request"] or ""))
    return 0


def cmd_hook(args):
    return hooks.run(args.event)


def cmd_start(args):
    if args.now:
        if args.after or args.path or args.answer or args.ship or args.worktree != "auto":
            return fail("--now starts it as it was given: it takes nothing else")
        return started(args.name, after.start(args.name))
    request = args.request
    if args.request_file:
        request = read_file(args.request_file)
    how = dict(path=args.path, worktree=args.worktree, answer=None if args.answer is None else args.answer == "on",
               ship=None if args.ship is None else args.ship == "on")
    if not args.after:
        return started(args.name, launch.start(args.name, request, **how))
    record = after.add(args.name, request, args.after, **how)
    if not after.of(record):
        return started(args.name, record)
    say("%s waits: it starts once the work of %s is merged" % (args.name, args.after))
    return 0


OFFER = ("their first session: auto-answer is off, so nobody answers it but the user. Ask them now, once, whether you should "
         "(\"The first session\" in the orchestrate skill). You are not told this again")


def started(name, record):
    say("started %s%s" % (name, " in %s" % record["cwd"] if record.get("cwd") else ""))
    way = launch.way_in(name, record)
    if way:
        say(way)
    if record.get("offer"):
        say(OFFER)
    return 0


def cmd_adopt(args):
    note = args.note
    if args.note_file:
        note = read_file(args.note_file)
    got = adopt.adopt(args.name, note)
    if args.json:
        say(json.dumps(got, ensure_ascii=False))
        return 0
    say("adopted %s (boundary: %s)" % (got["name"], got["boundary"]))
    if got["inbound"] != "accept":
        say(adopt.UNSET_LINE if got["inbound"] is None else adopt.INBOUND_LINE)
    return 0


def cmd_attach(args):
    hint = launch.attach(args.name)
    if hint:
        say(hint)
    return 0


def cmd_resume(args):
    record = launch.resume(args.name)
    say("resumed %s in %s" % (args.name, record["cwd"]))
    way = launch.way_in(args.name, record)
    if way:
        say(way)
    return 0


def cmd_leave(args):
    watch.leave(args.name)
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
    if sys.stderr.isatty():  # a person's terminal: the board reads stderr as why a command failed
        for line in config.problems():
            sys.stderr.write(line + u"\n")
    try:
        return args.func(args) or 0
    except (work.WorkError, core.LockError) as e:
        return fail(str(e))
