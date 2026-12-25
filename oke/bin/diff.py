"""Everything a work session changed, as one commit. Python 3.8 or later.

A diff is between two points, however many commits lie between: where the session's branch left its base branch, and
its files now, uncommitted and new ones included. Once that branch is merged there is nothing left to compare, and
its worktree may be gone, so OKe notes the two ends while the work is not merged (note(): the record's `span`).

Nothing of the session's is touched: its files become a git tree through an index of OKe's own, and what a program is
given to show (open_tool) is a commit on no branch, or a copy.
"""
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

import config
import core
import span
import work

PATCH_LIMIT = 100000  # characters: what Claude Code draws of a diff at once
NOTE_TIMEOUT = 10  # seconds for one git command of note(), which a popup waits on


def available(record):
    """Whether the session has a diff: it is in a git repository, and OKe knows where its work began (where OKe
    started it, or where an adopted session began)."""
    return bool(record.get("repo") and (record.get("start_commit") or span.worktree(record).get("base_branch")))


def _record(name):
    record = work.get_session(work.load_work(), name)
    if not available(record):
        raise work.WorkError("%s has no diff: OKe does not know where its work began (it is not in a git repository, "
                             "or it was adopted before OKe noted that: /oke:adopt it again)" % name)
    return record


def note(name):
    """Note in the record the two ends of the committed work of `name`, for when its worktree and branch are gone."""
    record = work.get_session(work.load_work(), name)
    if not available(record) or not span.worktree(record):
        return
    folder = span.folder_of(record, NOTE_TIMEOUT)
    if folder is None:
        return
    base, head = span.committed(record, folder, "HEAD", NOTE_TIMEOUT)
    if base == head or span.noted(record) == (base, head):
        return
    with core.locked("work"):
        data = work.load_work()
        now = data["sessions"].get(name)
        if isinstance(now, dict) and now.get("session") == record.get("session"):
            now["span"] = {"base": base, "head": head}
            work.save_work(data)


def _with_index(folder, tree, use):
    """use(git) with git commands that work on an index of OKe's own: the checkout's as it is, or `tree`."""
    tmp = tempfile.mkdtemp(prefix="oke-diff-")
    try:
        index = os.path.join(tmp, "index")

        def git(*args, **kw):
            return span.git(folder, *args, env={"GIT_INDEX_FILE": index}, **kw)
        own = os.path.join(folder, span.git(folder, "rev-parse", "--git-path", "index").strip())
        if tree:
            git("read-tree", tree)
        elif os.path.exists(own):
            shutil.copyfile(own, index)  # with what git knows of unchanged files: only the others are read
        return use(git)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _files_tree(folder):
    """(the tree of the files in `folder` as they are, new ones included, ignored ones not; the paths git cannot add:
    one it cannot read, or a repository without a commit)."""
    def use(git):
        def waiting(*which):
            return [p for p in git("ls-files", "-z", "--exclude-standard", *which).split("\0") if p]
        skip = [":(exclude,literal)" + p for p in waiting("-o") if p.endswith("/")
                and span.attempt(os.path.join(folder, p), "rev-parse", "--verify", "--quiet", "HEAD") is None]
        left = []
        try:
            git("add", "-A", "--ignore-errors", "--", ".", *skip)
        except work.WorkError:  # it added all the others
            left = sorted(set(waiting("-o", "-m")))
        return git("write-tree").strip(), left or [p[len(":(exclude,literal)"):] for p in skip]
    return _with_index(folder, None, use)


def _onto(folder, commit, head, tree):
    """The tree of `commit` with what differs between `head` and `tree` laid over it: the uncommitted files of a
    checkout that moved on from `commit`."""
    words = span.git(folder, "diff-tree", "-r", "-z", head, tree).split("\0")
    entries = u""
    for meta, path in zip(words[::2], words[1::2]):
        _, mode, _, blob, _ = meta.split(" ")
        entries += u"%s %s\t%s\0" % (mode, blob, path)  # mode 0 removes it

    def use(git):
        git("update-index", "-z", "--index-info", input=entries.encode("utf-8"))
        return git("write-tree").strip()
    return _with_index(folder, commit, use)


def _span(record):
    """{"base", "head": the two ends of the committed work, "to": `head`, or a tree with the uncommitted files too,
    "left_out": the files git could not read, "as_noted": only what note() saw last is left}."""
    out = {"left_out": [], "as_noted": False}
    folder, branch = span.folder_of(record), span.worktree(record).get("branch")
    if folder is not None:
        base, head = span.committed(record, folder, "HEAD")
        out.update(base=base, head=head, to=head)
        if span.git(folder, "status", "--porcelain", "--untracked-files=normal"):
            now = span.git(folder, "rev-parse", "HEAD").strip()
            tree, out["left_out"] = _files_tree(folder)
            out["to"] = tree if now == head else _onto(folder, head, now, tree)
    elif branch and span.attempt(record["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + branch):
        base, head = span.committed(record, record["repo"], "refs/heads/" + branch)
        out.update(base=base, head=head, to=head)
    elif span.noted(record):
        base, head = span.there(record, span.noted(record))
        out.update(base=base, head=head, to=head, as_noted=True)
    elif span.worktree(record):
        raise work.WorkError("its worktree is gone, and OKe noted no commit of it before")
    else:
        raise work.WorkError("git cannot read its folder %s" % record["repo"])
    return out


# plumbing, so that the user's settings (colors, prefixes, an external diff) change nothing
LITERAL = {"GIT_LITERAL_PATHSPECS": "1"}  # a name is no pattern
DIFF = ("diff-tree", "-r", "-M", "--no-ext-diff", "--no-textconv", "--no-color")


def _changes(repo, base, to, paths=()):
    """The files that differ, only those at or under `paths` when given: [{"path", "old": its name before or None, "status": git's letter, "added", "removed": lines (None: binary)}]"""
    words = span.git(repo, *(DIFF + ("--name-status", "-z", base, to, "--") + tuple(paths)), env=LITERAL).split("\0")
    out = []
    while len(words) > 1:
        status = words.pop(0)[:1]
        old = words.pop(0) if status in "RC" else None
        out.append({"path": words.pop(0), "old": old, "status": status, "added": None, "removed": None})
    words = span.git(repo, *(DIFF + ("--numstat", "-z", base, to, "--") + tuple(paths)), env=LITERAL).split("\0")
    for f in out:  # the same files in the same order
        added, removed, path = words.pop(0).split("\t", 2)
        if not path:  # renamed: both names follow
            del words[:2]
        if added != "-":
            f["added"], f["removed"] = int(added), int(removed)
    return out


def summary(name):
    """What _span says, and "files": what changed between its ends (_changes), each with "committed": whether its last
    change is in a commit."""
    record = _record(name)
    out = _span(record)
    loose = set()
    if out["to"] != out["head"]:
        loose = set(span.git(record["repo"], "diff-tree", "-r", "--name-only", "-z", out["head"], out["to"]).split("\0"))
    out["files"] = _changes(record["repo"], out["base"], out["to"])
    for f in out["files"]:
        f["committed"] = f["path"] not in loose and f["old"] not in loose
    return out


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _hunks(section):
    """The hunks of one file's section of a patch: [(first old line, first new line, its lines)]."""
    out = []
    for line in section.split("\n"):
        m = HUNK.match(line)
        if m:
            out.append((int(m.group(1)), int(m.group(3)), []))
        elif out and line:
            out[-1][2].append(work.CONTROL.sub(u"\ufffd", line))
    return out


def _hunk_text(old, new, lines):
    """One hunk whose header counts the lines it has: one cut short still parses."""
    removed = sum(1 for l in lines if l[0] in " -")
    added = sum(1 for l in lines if l[0] in " +")
    return u"@@ -%d,%d +%d,%d @@\n%s\n" % (old, removed, new, added, u"\n".join(lines))


HEADER_ROOM = 60  # characters: more than any hunk's header


def _fit(hunks, limit):
    """(the hunks as text, at most `limit` characters; whether some was left out)."""
    text = u""
    for old, new, lines in hunks:
        whole = _hunk_text(old, new, lines)
        if len(text) + len(whole) > limit:
            room, some = limit - len(text) - HEADER_ROOM, []
            for line in lines:
                room -= len(line) + 1
                if room < 0:
                    break
                some.append(line)
            return text + (_hunk_text(old, new, some) if some else u""), True
        text += whole
    return text, False


def patches(name, base, to, only=None, limit=PATCH_LIMIT):
    """[{"path", "patch": its hunks ("" when it has none: a binary, a new mode), "cut": whether lines are left out}]
    of the files between `base` and `to` (summary's), or of those named in `only`; at most `limit` characters in all."""
    repo = _record(name)["repo"]
    paths = []
    if only is not None:
        paths = [p for f in _changes(repo, base, to) if f["path"] in only for p in (f["old"], f["path"]) if p]
        if not paths:
            return []
    files = _changes(repo, base, to, paths)  # more than `only` when a folder has the name a file had
    text = span.git(repo, *(DIFF + ("-p", "-U3", "--inter-hunk-context=0", base, to, "--") + tuple(paths)), env=LITERAL)
    sections = re.split(r"^diff --git .*\n", text, flags=re.M)[1:]  # a line of a file starts with " ", + or -
    sizes = [2 if f["status"] == "T" else 1 for f in files]  # a file become a link: one section removes, one adds
    if len(sections) != sum(sizes):
        raise work.WorkError("git gave %d patches for %d files" % (len(sections), len(files)))
    out = []
    for f, size in zip(files, sizes):
        mine = [sections.pop(0) for _ in range(size)]
        if only is not None and f["path"] not in only:
            continue
        patch, cut = _fit([h for section in mine for h in _hunks(section)], limit)
        limit -= len(patch)
        out.append({"path": f["path"], "patch": patch, "cut": cut})
    return out


def text(s):
    lines = [] if s["files"] else [u"nothing changed"]
    for f in s["files"]:
        count = u"binary" if f["added"] is None else u"+%d -%d" % (f["added"], f["removed"])
        lines.append(u"%s %s%s  %s%s" % (f["status"], u"%s -> " % f["old"] if f["old"] else u"", f["path"], count,
                                         u"" if f["committed"] else u"  (not committed)"))
    return u"\n".join(lines + notices(s))


def notices(s):
    """What the person must know of a summary that does not show everything: a line each."""
    out = []
    if s["as_noted"]:
        out.append(u"as OKe last saw it: its worktree and branch are gone")
    if s["left_out"]:
        out.append(u"left out, git could not read: %s" % u", ".join(s["left_out"]))
    return out


def tool_of(settings):
    """(which, argv) of the settings' `diff_tool`: one of config.TOOLS with no argv, or "command" with its list."""
    value = settings["diff_tool"]
    return ("command", value) if isinstance(value, list) else (value, None)


def _one_commit(name, repo, base, head, to):
    """A commit on no branch with everything between `base` and `to`; the same work gives the same commit."""
    when = "@%s +0000" % span.git(repo, "show", "-s", "--format=%ct", head).strip()
    who = {"GIT_AUTHOR_NAME": "OKe", "GIT_AUTHOR_EMAIL": "oke@localhost", "GIT_AUTHOR_DATE": when,
           "GIT_COMMITTER_NAME": "OKe", "GIT_COMMITTER_EMAIL": "oke@localhost", "GIT_COMMITTER_DATE": when}
    return span.git(repo, "commit-tree", to + "^{tree}", "-p", base, "-m", "%s: all its work as one commit" % name,
                env=who).strip()


def _remove(folder):
    def writable(remove, path, _):
        os.chmod(path, stat.S_IWRITE)  # git's objects are read-only, which keeps Windows from removing them
        remove(path)
    try:
        shutil.rmtree(folder, onerror=writable)
    except OSError:
        pass  # still open in a program: the next copy clears it


def _copies(name):
    return os.path.join(work.session_dir(name), "git-gui")


def _pid_file(copy):
    return os.path.join(copy, ".git", "oke-pid")  # who has the copy open: the `oke` making it, then the program


def clear_copies(name):
    """Remove the copies of session `name` that no program has open."""
    folder = _copies(name)
    for copy in [os.path.join(folder, n) for n in os.listdir(folder)] if os.path.isdir(folder) else []:
        if not core.pid_alive(core.read_json(_pid_file(copy), None)):
            _remove(copy)


def staged_copy(name, base, to):
    """A small repository in the session's folder of ~/.oke where everything between `base` and `to` is staged on
    `base`: what git gui can show. It borrows the repository's objects and git knows of no link back, so nothing done
    in it reaches the session. Only the changed files are written out. Copies no program has open are removed."""
    repo = _record(name)["repo"]
    clear_copies(name)
    copy = os.path.join(_copies(name), "%d" % time.time_ns())
    core.write_json_atomic(_pid_file(copy), os.getpid())
    kind = span.attempt(repo, "rev-parse", "--show-object-format")
    span.git(copy, "init", "-q", "--template=", *(["--object-format=" + kind] if kind and kind != "sha1" else []))
    objects = os.path.join(repo, span.git(repo, "rev-parse", "--git-path", "objects").strip())
    info = os.path.join(copy, ".git", "objects", "info")
    os.makedirs(info, exist_ok=True)
    core.write_text_atomic(os.path.join(info, "alternates"), os.path.abspath(objects).replace("\\", "/") + u"\n")
    for key in ("core.autocrlf", "core.eol", "core.filemode", "core.symlinks"):  # how the files are written out
        value = span.attempt(repo, "config", key)
        if value:
            span.git(copy, "config", key, value)
    span.git(copy, "update-ref", "refs/heads/oke-diff", base)
    span.git(copy, "symbolic-ref", "HEAD", "refs/heads/oke-diff")
    span.git(copy, "read-tree", to)
    here = set(f["path"] for f in _changes(repo, base, to) if f["status"] != "D")
    there = [p for p in span.git(copy, "ls-files", "-z").split("\0") if p and p not in here]

    def names(paths):
        return u"".join(p + u"\0" for p in sorted(paths)).encode("utf-8")
    span.git(copy, "update-index", "-z", "--skip-worktree", "--stdin", input=names(there))
    span.git(copy, "checkout-index", "-q", "-f", "-z", "--stdin", input=names(here), env={"GIT_LFS_SKIP_SMUDGE": "1"})
    core.git("-C", copy, "update-index", "-q", "--refresh")  # exit 1 only says that some file differs
    return copy


START_WAIT = 1.0  # seconds in which a program that cannot start is expected to end


STILL_ACTIVE = 259  # Windows: the exit code so far of a program that runs


def has_screen():
    """Whether a window opened here could be seen: not from a Windows service (session 0: a Claude Code started by a
    scheduled task or over SSH), nor on Linux without a display."""
    if os.name == "nt":
        import ctypes
        session = ctypes.c_ulong()
        kernel = ctypes.windll.kernel32
        return not kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) or session.value != 0
    return sys.platform == "darwin" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _run(argv, cwd):
    """Start a program that outlives OKe; WorkError when it cannot start or fails at once. Returns its process id."""
    flags = {}
    if os.name == "nt":
        flags["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        flags["start_new_session"] = True
    try:
        p = subprocess.Popen([shutil.which(argv[0]) or argv[0]] + argv[1:], cwd=cwd, env=core.child_env(),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    except OSError as e:
        raise work.WorkError("%s did not start: %s" % (argv[0], e))
    try:
        code = p.wait(START_WAIT)
    except subprocess.TimeoutExpired:
        p.returncode = 0  # it runs on: no warning about a child left running
        return p.pid
    if code != 0 and not (os.name == "nt" and code == STILL_ACTIVE):  # gitk.exe leaves its window running and ends so
        raise work.WorkError("%s ended at once with exit %d" % (u" ".join(argv[:2]), code))
    return p.pid


def open_tool(name):
    """Show the diff in the program config.json's `diff_tool` names."""
    which, command = tool_of(config.load())
    if which == "board":
        raise work.WorkError("diff_tool in config.json names no program: the diff shows on the board")
    if which != "command" and not has_screen():
        raise work.WorkError("%s was not opened: Claude Code runs here with no screen to show a window on" % which)
    record = _record(name)
    repo = record["repo"]
    found = _span(record)
    base, head, to = found["base"], found["head"], found["to"]
    if which == "git gui":
        copy = staged_copy(name, base, to)
        pid = _run(["git", "gui"], copy)
        core.write_json_atomic(_pid_file(copy), pid)
        return
    commit = _one_commit(name, repo, base, head, to)
    argv = ["gitk", "--max-count=1", commit] if which == "gitk" else [
        x.replace("{base}", base).replace("{commit}", commit) for x in command]
    _run(argv, span.folder_of(record) or repo)
