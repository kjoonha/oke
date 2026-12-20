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

import core
import work

PATCH_LIMIT = 100000  # characters: what Claude Code draws of a diff at once
NOTE_TIMEOUT = 10  # seconds for one git command of note(), which a popup waits on
TOOLS = ("board", "gitk", "git-gui")


def _git(folder, *args, **kw):
    """The output of `git <args>` in `folder`; WorkError with what git said when it fails."""
    # no optional locks: a look must not stand in the way of the session's own git
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", **kw.pop("env", {}))
    code, out, err = core.git("-C", folder, *args, env=env, **kw)
    if code != 0:
        raise work.WorkError("git %s failed: %s" % (args[0], err.strip() or "exit %d" % code))
    return out


def _try(folder, *args, **kw):
    """_git's output without its last newline, or None when it fails."""
    try:
        return _git(folder, *args, **kw).strip() or None
    except work.WorkError:
        return None


def _worktree(record):
    return record.get("worktree") if isinstance(record.get("worktree"), dict) else {}


def available(record):
    """Whether the session has a diff: OKe started it, in a git repository."""
    return bool(not record.get("adopted") and record.get("repo")
                and (record.get("start_commit") or _worktree(record).get("base_branch")))


def _record(name):
    record = work.get_session(work.load_work(), name)
    if not available(record):
        raise work.WorkError("%s has no diff: OKe does not know where its work began (it was adopted, or it is not in "
                             "a git repository)" % name)
    return record


def _folder(record):
    """The session's checkout, or None when it is gone (a folder left there would be read as the repository above)."""
    folder = _worktree(record).get("path") or record["repo"]
    top = _try(folder, "rev-parse", "--show-toplevel") if os.path.isdir(folder) else None
    same = top and os.path.normcase(os.path.realpath(top)) == os.path.normcase(os.path.realpath(folder))
    return folder if same else None


def _ends(record, folder, tip, timeout=core.GIT_TIMEOUT):
    """(base, head) of the commits up to `tip`: where they left the base branch (else the start commit), and `tip`."""
    head = _git(folder, "rev-parse", "--verify", tip + "^{commit}", timeout=timeout).strip()
    for start in (_worktree(record).get("base_branch"), record.get("start_commit")):
        base = _try(folder, "merge-base", start, head, timeout=timeout) if start else None
        if base:
            return base, head
    raise work.WorkError("neither the base branch nor the start commit of this session is there any more")


def note(name):
    """Note in the record the two ends of the work of `name`, while its branch has commits that are not merged."""
    record = work.get_session(work.load_work(), name)
    if not available(record) or not _worktree(record):
        return
    folder = _folder(record)
    if folder is None:
        return
    base, head = _ends(record, folder, "HEAD", timeout=NOTE_TIMEOUT)
    span = {"base": base, "head": head}
    if base == head or record.get("span") == span:
        return
    with core.locked("work"):
        data = work.load_work()
        now = data["sessions"].get(name)
        if isinstance(now, dict) and now.get("session") == record.get("session"):
            now["span"] = span
            work.save_work(data)


def _files_tree(folder):
    """The tree of the files in `folder` as they are, new ones included, ignored ones not."""
    tmp = tempfile.mkdtemp(prefix="oke-diff-")
    try:
        index = os.path.join(tmp, "index")
        own = os.path.join(folder, _git(folder, "rev-parse", "--git-path", "index").strip())
        if os.path.exists(own):
            shutil.copyfile(own, index)  # with what git knows of unchanged files: only the others are read
        env = {"GIT_INDEX_FILE": index}
        _git(folder, "-c", "advice.addEmbeddedRepo=false", "add", "-A", env=env)
        return _git(folder, "write-tree", env=env).strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _span(record):
    """(base, head, to): the two ends, `to` being `head` or the tree of the files when some are not committed."""
    folder = _folder(record)
    noted = record.get("span") if isinstance(record.get("span"), dict) else None
    if folder is not None:
        base, head = _ends(record, folder, "HEAD")
        changed = bool(_git(folder, "status", "--porcelain"))
        if base == head and _worktree(record):  # merged, or nothing committed yet
            if noted and not changed:
                return _there(record, noted["base"], noted["head"])
            start = noted["base"] if noted else record.get("start_commit")
            base = (_try(folder, "merge-base", start, head) if start else None) or base
        return base, head, _files_tree(folder) if changed else head
    if noted:
        return _there(record, noted["base"], noted["head"])
    branch = _worktree(record).get("branch")
    if branch and _try(record["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + branch):
        base, head = _ends(record, record["repo"], "refs/heads/" + branch)
        return base, head, head
    raise work.WorkError("its worktree is gone, and OKe noted no commit of it before")


def _there(record, base, head):
    for commit in (base, head):
        if _try(record["repo"], "rev-parse", "--verify", "--quiet", commit + "^{commit}") is None:
            raise work.WorkError("git no longer has the commits of this session (%s)" % commit[:12])
    return base, head, head


# plumbing, so that the user's settings (colors, prefixes, an external diff) change nothing
DIFF = ("diff-tree", "-r", "-M", "--no-ext-diff", "--no-textconv", "--no-color")


def _changes(repo, base, to):
    """[{"path", "old": its name before or None, "status": git's letter, "added", "removed": lines (None: binary)}]"""
    words = _git(repo, *(DIFF + ("--name-status", "-z", base, to))).split("\0")
    out = []
    while len(words) > 1:
        status = words.pop(0)[:1]
        old = words.pop(0) if status in "RC" else None
        out.append({"path": words.pop(0), "old": old, "status": status, "added": None, "removed": None})
    words = _git(repo, *(DIFF + ("--numstat", "-z", base, to))).split("\0")
    for f in out:  # the same files in the same order
        added, removed, path = words.pop(0).split("\t", 2)
        if not path:  # renamed: both names follow
            del words[:2]
        if added != "-":
            f["added"], f["removed"] = int(added), int(removed)
    return out


def summary(name):
    """{"base", "head", "to", "files"}: the two ends and what changed between them (_changes), each file with
    "committed": whether its last change is in a commit."""
    record = _record(name)
    base, head, to = _span(record)
    files = _changes(record["repo"], base, to)
    loose = set()
    if to != head:
        loose = set(_git(record["repo"], "diff-tree", "-r", "--name-only", "-z", head, to).split("\0"))
    for f in files:
        f["committed"] = f["path"] not in loose and f["old"] not in loose
    return {"base": base, "head": head, "to": to, "files": files}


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
    files = [f for f in _changes(repo, base, to) if only is None or f["path"] in only]
    if not files:
        return []
    paths = [] if only is None else [p for f in files for p in (f["old"], f["path"]) if p]
    text = _git(repo, "--literal-pathspecs", *(DIFF + ("-p", "-U3", "--inter-hunk-context=0", base, to, "--")
                                               + tuple(paths)))
    sections = re.split(r"^diff --git .*\n", text, flags=re.M)[1:]  # a line of a file starts with " ", + or -
    out = []
    for f in files:
        hunks = []
        for _ in range(2 if f["status"] == "T" else 1):  # a file become a link: one section removes, one adds
            hunks += _hunks(sections.pop(0)) if sections else []
        patch, cut = _fit(hunks, limit)
        limit -= len(patch)
        out.append({"path": f["path"], "patch": patch, "cut": cut})
    return out


def text(s):
    if not s["files"]:
        return u"nothing changed"
    lines = []
    for f in s["files"]:
        count = u"binary" if f["added"] is None else u"+%d -%d" % (f["added"], f["removed"])
        lines.append(u"%s %s%s  %s%s" % (f["status"], u"%s -> " % f["old"] if f["old"] else u"", f["path"], count,
                                         u"" if f["committed"] else u"  (not committed)"))
    return u"\n".join(lines)


def tool_of(config):
    """(which, argv) of config.json's `diff_tool`: one of TOOLS with no argv, or "command" with its list. Anything
    else is the board."""
    value = config.get("diff_tool")
    if isinstance(value, list) and value and all(isinstance(x, str) and x for x in value):
        return "command", value
    return (value if value in TOOLS else "board") if isinstance(value, str) else "board", None


def _one_commit(name, repo, base, head, to):
    """A commit on no branch with everything between `base` and `to`; the same work gives the same commit."""
    when = "@%s +0000" % _git(repo, "show", "-s", "--format=%ct", head).strip()
    who = {"GIT_AUTHOR_NAME": "OKe", "GIT_AUTHOR_EMAIL": "oke@localhost", "GIT_AUTHOR_DATE": when,
           "GIT_COMMITTER_NAME": "OKe", "GIT_COMMITTER_EMAIL": "oke@localhost", "GIT_COMMITTER_DATE": when}
    return _git(repo, "commit-tree", to + "^{tree}", "-p", base, "-m", "%s: all its work as one commit" % name,
                env=who).strip()


def _remove(folder):
    def writable(remove, path, _):
        os.chmod(path, stat.S_IWRITE)  # git's objects are read-only, which keeps Windows from removing them
        remove(path)
    try:
        shutil.rmtree(folder, onerror=writable)
    except OSError:
        pass  # still open in a program: the next copy clears it


def staged_copy(name, base, to):
    """A small repository in the session's folder of ~/.oke where everything between `base` and `to` is staged on
    `base`: what git gui can show. It borrows the repository's objects and git knows of no link back, so nothing done
    in it reaches the session. Only the changed files are written out. Copies no program has open are removed."""
    repo = _record(name)["repo"]
    copies = os.path.join(work.session_dir(name), "git-gui")
    for old in os.listdir(copies) if os.path.isdir(copies) else []:
        if not core.pid_alive(core.read_json(os.path.join(copies, old, ".git", "oke-pid"), None)):
            _remove(os.path.join(copies, old))
    copy = os.path.join(copies, "%d" % time.time_ns())
    os.makedirs(copy)
    _git(copy, "init", "-q", "--template=", "--object-format=%s" % (_try(repo, "rev-parse", "--show-object-format")
                                                                 or "sha1"))
    objects = os.path.join(repo, _git(repo, "rev-parse", "--git-path", "objects").strip())
    info = os.path.join(copy, ".git", "objects", "info")
    os.makedirs(info, exist_ok=True)
    core.write_text_atomic(os.path.join(info, "alternates"), os.path.abspath(objects).replace("\\", "/") + u"\n")
    for key in ("core.autocrlf", "core.eol", "core.filemode", "core.symlinks"):  # how the files are written out
        value = _try(repo, "config", key)
        if value:
            _git(copy, "config", key, value)
    _git(copy, "update-ref", "refs/heads/oke-diff", base)
    _git(copy, "symbolic-ref", "HEAD", "refs/heads/oke-diff")
    _git(copy, "read-tree", to)
    here = set(f["path"] for f in _changes(repo, base, to) if f["status"] != "D")
    there = [p for p in _git(copy, "ls-files", "-z").split("\0") if p and p not in here]

    def names(paths):
        return u"".join(p + u"\0" for p in sorted(paths)).encode("utf-8")
    _git(copy, "update-index", "-z", "--skip-worktree", "--stdin", input=names(there))
    _git(copy, "checkout-index", "-q", "-f", "-z", "--stdin", input=names(here), env={"GIT_LFS_SKIP_SMUDGE": "1"})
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
    which, command = tool_of(core.load_config())
    if which == "board":
        raise work.WorkError("diff_tool in config.json names no program: the diff shows on the board")
    if which != "command" and not has_screen():
        raise work.WorkError("%s was not opened: Claude Code runs here with no screen to show a window on" % which)
    record = _record(name)
    repo = record["repo"]
    base, head, to = _span(record)
    if which == "git-gui":
        copy = staged_copy(name, base, to)
        pid = _run(["git", "gui"], copy)
        core.write_json_atomic(os.path.join(copy, ".git", "oke-pid"), pid)
        return
    commit = _one_commit(name, repo, base, head, to)
    argv = ["gitk", "--max-count=1", commit] if which == "gitk" else [
        x.replace("{base}", base).replace("{commit}", commit) for x in command]
    _run(argv, _folder(record) or repo)
