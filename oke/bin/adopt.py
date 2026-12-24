"""Adopt: hand the running Claude Code session over to OKe's orchestrator as a work session.

OKe's hooks and watch already know a work session by the `session` id in its record, so adopting only writes that
record and `request.md` (the note and what the person typed in the session so far).
"""
import os
import time

import core
import files
import launch
import runtime_app
import runtime_herdr
import transcript
import work

INBOUND_LINE = ("Warning: crossSessionInbound is set, and not to \"accept\", for this session, so the orchestrator's messages may "
                "wait for you to approve them. Set it to \"accept\" in your user settings to let them through.")
# unset, Claude Code goes by the two sessions' permission modes: both in bypass mode or neither, a message lands
UNSET_LINE = ("Note: if one of this session and the orchestrator runs in bypassPermissions mode and the other does not, the "
              "orchestrator's messages wait here for you to approve them. To let them through, set \"crossSessionInbound\": "
              "\"accept\" in your user settings.")
NOTE_HEADING = u"(OKe) What I said when I handed this session over:"
TYPED_HEADING = u"(OKe) What I typed in this session before handing it over, oldest first:"


def request_text(note, messages):
    """request.md: the note (when given) under its heading, then what the person typed, oldest first."""
    parts = []
    if note and note.strip():
        parts += [NOTE_HEADING, u"", note.strip(), u""]
    parts += [TYPED_HEADING, u""]
    parts.append(u"\n\n---\n\n".join(messages) if messages else u"(nothing typed yet)")
    return u"\n".join(parts)


def _taken(name):
    return "the name %s is taken (a record or a running session): pick another" % name


def _check_name(data, name, sid):
    """Refuse a name that is not free for session `sid`; True when a stopped adopted record of it will be replaced.
    Looks at the running sessions: never call it under the work lock."""
    record = data["sessions"].get(name)
    try:
        if isinstance(record, dict) and record.get("session") == sid:
            return False
        if record is not None:
            if not (isinstance(record, dict) and record.get("adopted")) or _runs_elsewhere(record, sid):
                raise work.WorkError(_taken(name))
            return True
        for a in work.live_sessions():
            if work.same_agent({"agent": name}, a) and runtime_herdr.session_of(a) != sid:
                raise work.WorkError(_taken(name))
    except work.LookError as e:
        raise work.WorkError("cannot tell whether a session named %s already runs (%s): try again" % (name, e))
    return False


def _runs_elsewhere(record, sid):
    """Whether a running session other than `sid` is the one of `record`. After /clear the same process runs on
    under the name the record gave it, with the new id `sid`: that one is not the record's any more."""
    return any(work.same_agent(record, a) and runtime_herdr.session_of(a) != sid
               for a in work.live_sessions())


def _in_background(sid):
    """Whether session `sid` is a `claude --bg` one, which has no terminal of its own: `claude agents` says so. Its
    HERDR_* variables are no sign either way: they are those of wherever it was started from."""
    try:
        rows = work.agent_rows()
    except work.LookError as e:
        raise work.WorkError("cannot tell whether this is a background session (%s): try again" % e)
    # a live row only: one stopped in the background may go on in a terminal under the same id
    return any(r.get("sessionId") == sid and r.get("kind") == "background" and work.row_live(r)
               for r in rows)


STRICT = ("accept", "hold", "refuse")  # crossSessionInbound's values, each stricter than the one before


def inbound(cwd):
    """The crossSessionInbound that holds for a session in `cwd`, or None when nothing sets it: the managed settings'
    or the user's; a project's own files only make it stricter (Claude Code ignores an "accept" there)."""
    managed, local, project, user = launch.settings_layers(cwd)
    rank = lambda v: STRICT.index(v) if v in STRICT else 1  # an unknown value: not known to let anything through
    got = managed.get("crossSessionInbound", user.get("crossSessionInbound"))
    for value in (local.get("crossSessionInbound"), project.get("crossSessionInbound")):
        if value is not None and rank(value) > (rank(got) if got is not None else 0):
            got = value
    return got


def _began_on(top, path):
    """The commit HEAD was at in `top` when the session of transcript `path` began; HEAD now when that is not known."""
    when = transcript.started_at(path)
    then = launch.commit_at(top, when) if when is not None else None
    return then or launch.start_commit(top, None)


def _earlier(top, noted, now):
    """Of the start noted before and the one found now, where both came from; `noted` when git cannot tell."""
    code, out, _ = runtime_herdr.git("-C", top, "merge-base", noted, now) if now else (1, "", "")
    return out.strip() if code == 0 and out.strip() else noted


def adopt(name, note=None, env=None, cwd=None):
    env = os.environ if env is None else env
    sid = env.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        raise work.WorkError("run /oke:adopt inside the Claude Code session to hand over")
    if not isinstance(name, str) or not work.NAME.match(name):
        raise work.WorkError("a session name is lower-case letters, digits and dashes (at most 40)")
    note = (note or u"").strip() or None  # a note of only whitespace is no note
    cwd = os.path.abspath(cwd or os.getcwd())
    top = launch.git_top(cwd)
    boundary = top or cwd
    data = work.load_work()
    if work.still_started(data, env.get("OKE_WORK"), sid):
        raise work.WorkError("this already is the work session %s" % env["OKE_WORK"])
    orch = data.get("orchestrator")
    if isinstance(orch, dict) and orch.get("session") == sid:
        raise work.WorkError("this session is the orchestrator: the orchestrator cannot be adopted")
    _same_id_elsewhere(data, name, sid)
    seen = data["sessions"].get(name)
    replaced = _check_name(data, name, sid)  # outside the work lock: it looks at the running sessions
    path = transcript.find(sid)
    messages = transcript.typed_messages(path)
    began = _began_on(top, path) if top else None
    text = request_text(note, messages)
    background = _in_background(sid)
    pane = env.get("HERDR_PANE_ID")
    herdr = not background and (env.get("HERDR_ENV") == "1" or bool(pane))
    app = runtime_app.here(env) if not background and not herdr else None
    if app:
        try:
            runtime_app.mark(app[0], name)
        except runtime_herdr.HerdrError:
            app = None  # `oke attach` and `oke close` could not find its tab: a terminal of the person's own
    with core.locked("work"):
        data = work.load_work()
        _same_id_elsewhere(data, name, sid)
        if data["sessions"].get(name) != seen:
            raise work.WorkError(_taken(name) + " (it changed meanwhile)")
        fields = dict(adopted=True, session=sid, agent=name, request=note or "(adopted)", path=boundary,
                      cwd=boundary, repo=top, worktree=None,
                      runtime="bg" if background else "herdr" if herdr else "herdr-app" if app else "interactive",
                      started=time.strftime("%Y-%m-%dT%H:%M:%S"),
                      start_commit=began)  # where its diff begins
        if herdr:
            fields["pane"] = pane
        elif app:
            fields["pane"] = app[0]
        record = work.new_record(data, **fields)
        if isinstance(seen, dict) and seen.get("session") == sid:
            for which in work.SWITCHES:
                if isinstance(seen.get(which), bool):
                    record[which] = seen[which]
            if seen.get("start_commit") and seen.get("repo") == top:
                record["start_commit"] = _earlier(top, seen["start_commit"], began)  # never later than noted before
        if isinstance(seen, dict):
            record["memo"] = work.memo_of(seen)  # the person's own note on this name: also after a /clear (a new id)
        data["sessions"][name] = record
        work.save_work(data)
        os.makedirs(work.session_dir(name), exist_ok=True)
        files.write_text_atomic(os.path.join(work.session_dir(name), "request.md"), text)
    if isinstance(seen, dict) and seen.get("session") != sid:
        work.log_release(name, [seen.get("session")])  # the replaced session's decisions stay listed
    return {"name": name, "boundary": boundary, "inbound": inbound(cwd),
            "replaced": replaced}


def release_session(name):
    """Let the session go: its held popups show to the person, its record is deleted (files stay). Returns how
    many popups it released."""
    import after
    import diff
    import held
    import watch
    record = work.get_session(work.load_work(), name)
    after.look_last(name)
    try:
        row = watch.row_of(record, work.agent_rows())
    except work.LookError:
        row = None  # what runs is unknown: the record's own session id
    let_go = work.released_sessions(name, cleared=False)
    cleared = [i for i in work.released_sessions(name) if i not in let_go]  # released now too
    work.log_release(name, [record.get("session"), watch.session_id(record, row)] + cleared)
    diff.clear_copies(name)
    released = 0
    for ask in held.pending_asks(name):
        if held.answer_ask(name, ask["id"], {"release": True}):
            work.log_answer(name, ask, "", True)
            released += 1
    with core.locked("work"):
        data = work.load_work()
        data["sessions"].pop(name, None)
        after.let_go(data, name)
        work.save_work(data)
    return released


def _same_id_elsewhere(data, name, sid):
    for other, record in data["sessions"].items():
        if other != name and isinstance(record, dict) and record.get("session") == sid:
            raise work.WorkError("this session is already adopted as %s" % other)
