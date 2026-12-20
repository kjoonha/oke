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
TOOLS = ("board", "gitk", "git gui")


# settings of the user's that would make a look fail, or leave files in the session's git folder
CONFIG = ("-c", "core.safecrlf=false", "-c", "core.splitIndex=false", "-c", "advice.addEmbeddedRepo=false",
          "-c", "log.showSignature=false", "-c", "diff.suppressBlankEmpty=false")


def _git(folder, *args, **kw):
    """The output of `git <args>` in `folder`; WorkError with what git said when it fails."""
    # no optional locks: a look must not stand in the way of the session's own git
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", **kw.pop("env", {}))
    code, out, err = core.git("-C", folder, *(CONFIG + args), env=env, **kw)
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


def _folder(record, timeout=core.GIT_TIMEOUT):
    """The session's checkout, or None when it is gone (a folder left there would be read as the repository above)."""
    folder = _worktree(record).get("path") or record["repo"]
    top = _try(folder, "rev-parse", "--show-toplevel", timeout=timeout) if os.path.isdir(folder) else None
    same = top and os.path.normcase(os.path.realpath(top)) == os.path.normcase(os.path.realpath(folder))
    return folder if same else None


def _ends(record, folder, tip, timeout=core.GIT_TIMEOUT):
    """(base, head) of the commits up to `tip`: where they left the base branch or the one it follows on a remote,
    whichever is closer (else the start commit), and `tip`. The same commit twice: all of them are merged, or there
    are none."""
    head = _git(folder, "rev-parse", "--verify", tip + "^{commit}", timeout=timeout).strip()
    branch = _worktree(record).get("base_branch")
    remote = branch and _try(folder, "rev-parse", "--verify", "--quiet", branch + "@{upstream}", timeout=timeout)
    for starts in ([branch, remote], [branch], [record.get("start_commit")]):
        base = _try(folder, "merge-base", head, *starts, timeout=timeout) if all(starts) else None
        if base:
            return base, head
    raise work.WorkError("neither the base branch nor the start commit of this session is there any more")


# how git's log of a checkout (reflog) names a step that made a commit there; a fast-forward or a reset makes none
MADE = re.compile(r"^(commit|cherry-pick|revert|am|rebase \((pick|continue|reword|edit|squash|fixup)\))\b")


def _own(folder, tip, head, timeout):
    """(base, last) of the commits made in this checkout that are still part of `head`: the last of them, and the
    commit the unbroken row up to it stands on. None when git's log of `tip` names none."""
    log = _try(folder, "log", "-g", "--format=%H %P%x09%gs", tip, "--", timeout=timeout) or ""
    made = []
    for line in log.split("\n"):
        commits, _, step = line.partition("\t")
        if MADE.match(step) or step.startswith("merge ") and len(commits.split()) > 2:
            made.append(commits.split()[0])
    last = next((c for c in made if _try(folder, "merge-base", c, head, timeout=timeout) == c), None)
    if last is None:
        return None
    row = _git(folder, "rev-list", "--first-parent", "-n", str(len(made) + 1), last, timeout=timeout).split()
    base = next((c for c in row if c not in made), None)
    return (base, last) if base else None


def _noted(record):
    span = record.get("span")
    return (span["base"], span["head"]) if isinstance(span, dict) else None


def _there(record, span):
    """`span`, once git is known to have both its commits."""
    for commit in span:
        if _try(record["repo"], "rev-parse", "--verify", "--quiet", commit + "^{commit}") is None:
            raise work.WorkError("git no longer has the commits of this session (%s)" % commit[:12])
    return span


def _committed(record, folder, tip, timeout=core.GIT_TIMEOUT):
    """(base, last commit) of the session's committed work, merged or not, from a checkout or branch that is there."""
    base, head = _ends(record, folder, tip, timeout)
    if base != head or not _worktree(record):
        return base, head
    own, noted = _own(folder, tip, head, timeout), _noted(record)
    if noted and (own is None or own[1] == noted[1]):
        return _there(record, noted)  # seen before the merge: exact also when the session had merged its base branch into its own
    return own or (head, head)


def note(name):
    """Note in the record the two ends of the committed work of `name`, for when its worktree and branch are gone."""
    record = work.get_session(work.load_work(), name)
    if not available(record) or not _worktree(record):
        return
    folder = _folder(record, NOTE_TIMEOUT)
    if folder is None:
        return
    base, head = _committed(record, folder, "HEAD", NOTE_TIMEOUT)
    if base == head or _noted(record) == (base, head):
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
            return _git(folder, *args, env={"GIT_INDEX_FILE": index}, **kw)
        own = os.path.join(folder, _git(folder, "rev-parse", "--git-path", "index").strip())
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
                and _try(os.path.join(folder, p), "rev-parse", "--verify", "--quiet", "HEAD") is None]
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
    words = _git(folder, "diff-tree", "-r", "-z", head, tree).split("\0")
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
    folder, branch = _folder(record), _worktree(record).get("branch")
    if folder is not None:
        base, head = _committed(record, folder, "HEAD")
        out.update(base=base, head=head, to=head)
        if _git(folder, "status", "--porcelain", "--untracked-files=normal"):
            now = _git(folder, "rev-parse", "HEAD").strip()
            tree, out["left_out"] = _files_tree(folder)
            out["to"] = tree if now == head else _onto(folder, head, now, tree)
    elif branch and _try(record["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + branch):
        base, head = _committed(record, record["repo"], "refs/heads/" + branch)
        out.update(base=base, head=head, to=head)
    elif _noted(record):
        base, head = _there(record, _noted(record))
        out.update(base=base, head=head, to=head, as_noted=True)
    elif _worktree(record):
        raise work.WorkError("its worktree is gone, and OKe noted no commit of it before")
    else:
        raise work.WorkError("git cannot read its folder %s" % record["repo"])
    return out


# plumbing, so that the user's settings (colors, prefixes, an external diff) change nothing
LITERAL = {"GIT_LITERAL_PATHSPECS": "1"}  # a name is no pattern
DIFF = ("diff-tree", "-r", "-M", "--no-ext-diff", "--no-textconv", "--no-color")


def _changes(repo, base, to, paths=()):
    """The files that differ, only those at or under `paths` when given: [{"path", "old": its name before or None, "status": git's letter, "added", "removed": lines (None: binary)}]"""
    words = _git(repo, *(DIFF + ("--name-status", "-z", base, to, "--") + tuple(paths)), env=LITERAL).split("\0")
    out = []
    while len(words) > 1:
        status = words.pop(0)[:1]
        old = words.pop(0) if status in "RC" else None
        out.append({"path": words.pop(0), "old": old, "status": status, "added": None, "removed": None})
    words = _git(repo, *(DIFF + ("--numstat", "-z", base, to, "--") + tuple(paths)), env=LITERAL).split("\0")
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
        loose = set(_git(record["repo"], "diff-tree", "-r", "--name-only", "-z", out["head"], out["to"]).split("\0"))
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
    text = _git(repo, *(DIFF + ("-p", "-U3", "--inter-hunk-context=0", base, to, "--") + tuple(paths)), env=LITERAL)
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
    kind = _try(repo, "rev-parse", "--show-object-format")
    _git(copy, "init", "-q", "--template=", *(["--object-format=" + kind] if kind and kind != "sha1" else []))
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
    span = _span(record)
    base, head, to = span["base"], span["head"], span["to"]
    if which == "git gui":
        copy = staged_copy(name, base, to)
        pid = _run(["git", "gui"], copy)
        core.write_json_atomic(_pid_file(copy), pid)
        return
    commit = _one_commit(name, repo, base, head, to)
    argv = ["gitk", "--max-count=1", commit] if which == "gitk" else [
        x.replace("{base}", base).replace("{commit}", commit) for x in command]
    _run(argv, _folder(record) or repo)
