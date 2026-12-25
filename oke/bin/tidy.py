"""What `oke close` clears away: the worktree and the branch OKe made for a session, once its work is merged.

Only what is safe to lose goes: every commit is in the branch it started from, no file is changed or unknown to git, and
what git ignores is only what a build or an install makes again. Anything else stays, and the close says why. Never with
--force.
"""
import os
import shutil
import time

import diff
import runtime_herdr
import span
import work

# folders git ignores that a build, an install or a test run makes again
CACHES = frozenset((
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".venv", "venv", "dist", "build",
    "target", "coverage", ".next", ".gradle", ".turbo", ".parcel-cache"))
CACHE_FILES = (".pyc", ".pyo", ".tsbuildinfo", ".DS_Store")
SHOWN = 3  # files named in a line


def made_by_oke(path, branch):
    """Whether OKe made the worktree at `path` for `branch`, by where it is: a checkout the user made elsewhere is
    theirs."""
    parent = os.path.dirname(os.path.normpath(path))
    inside = runtime_herdr.norm_path(parent).endswith("/.claude/worktrees")
    beside = runtime_herdr.norm_path(os.path.dirname(parent)) == runtime_herdr.norm_path(runtime_herdr.WORKTREES_ROOT)
    return (inside or beside) and os.path.basename(os.path.normpath(path)) == branch.replace("/", "-")


LET_GO = 5  # seconds an ending process may take to leave the folder


def _is_cache(folder, path):
    """Whether what git ignores at `path` is a build's: in a folder named like one that has no file of the repository."""
    if path.endswith(CACHE_FILES):
        return True
    parts = path.rstrip("/").split("/")
    if path.endswith("/") and parts[-1] in CACHES:
        return True  # ignored as a whole: git has no file in it
    # the deepest first: `build/` may be the repository's, and `build/node_modules/` still a cache
    return any(part in CACHES and not span.git(folder, "ls-files", "-z", "--", ":(top,literal)" + "/".join(parts[:i + 1]))
               for i, part in reversed(list(enumerate(parts))))


def _overlooked(folder):
    """The files there that git was told not to look at (skip-worktree, assume-unchanged): it would not say what changed
    in them."""
    out = span.git(folder, "ls-files", "-v", "-z").split("\0")
    return [e[2:] for e in out if e and (e[0] == "S" or e[0].islower()) and os.path.lexists(os.path.join(folder, e[2:]))]


def _in_the_way(folder):
    """The files in `folder` that a removal would lose: changed, unknown to git, or ignored and no cache."""
    out = span.git(folder, "status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=normal")
    entries, found = iter(out.split("\0")), _overlooked(folder)
    for entry in entries:
        if not entry:
            continue
        state, path = entry[:2], entry[3:]
        if state[0] in "RC":
            next(entries, None)  # the name it had
        if state != "!!" or not _is_cache(folder, path):
            found.append(path)
    return found


def _works_in(name, record, folder):
    """Who else works in `folder`: another work session, running or not (`oke resume` needs its folder), any other
    session or, in herdr, another tab. None for nobody, LookError when that cannot be told."""
    want = runtime_herdr.norm_path(folder)
    for other, theirs in sorted(work.load_work()["sessions"].items()):
        if other != name and isinstance(theirs, dict) and any(
                p and runtime_herdr.path_inside(p, want) for p in (
                    theirs.get("cwd"), theirs.get("path"), span.worktree(theirs).get("path"))):
            return other
    if any(runtime_herdr.path_inside(a.get("cwd"), want) and not work.same_agent(record, a) for a in work.live_sessions()):
        return u"another session"
    if record.get("runtime") == "herdr" and os.environ.get("HERDR_ENV") == "1":
        try:
            if any(runtime_herdr.path_inside(p.get("cwd"), want)
                   for p in runtime_herdr.herdr("pane", "list").get("panes", [])):
                return u"another tab"
        except runtime_herdr.HerdrError as e:
            raise work.LookError(str(e))
    return None


def _remove(path, main):
    """git's removal of the worktree at `path`. An ending process may hold a file in it: git has then forgotten the
    worktree and left a part of the folder, which goes here once the process let go."""
    try:
        runtime_herdr.git_worktree_remove(path, main)
    except runtime_herdr.HerdrError:
        want, deadline = runtime_herdr.norm_path(path), time.time() + LET_GO
        known = [runtime_herdr.norm_path(p) for p, _ in runtime_herdr.worktree_list(main)]
        if not known or want in known:  # git refused it, or cannot say
            raise
        while os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
            if os.path.isdir(path):
                if time.time() >= deadline:
                    raise
                time.sleep(0.25)


def _all_in(repo, commit, base):
    """Whether every commit of `commit` is in the local branch `base`."""
    code, out, _ = runtime_herdr.git("-C", repo, "rev-list", "-n", "1", commit, "^refs/heads/" + base, "--")
    return code == 0 and not out.strip()


def after_close(name, record):
    """Clear away what session `name`, just closed, leaves of its merged work. Returns lines for the person."""
    tree = span.worktree(record)
    path, branch, base, repo = tree.get("path"), tree.get("branch"), tree.get("base_branch"), record.get("repo")
    if not (path and branch and base and repo) or not made_by_oke(path, branch) or not os.path.isdir(repo):
        return []
    here, has_branch = os.path.isdir(path), _has_branch(repo, branch)
    if not here and not has_branch:
        return []
    stays = u" and ".join([u"its worktree %s" % path] * here + [u"the branch %s" % branch] * has_branch) + (
        u" stay: " if here and has_branch else u" stays: ")
    main = runtime_herdr.main_checkout(repo) or repo
    if not _has_branch(main, base):
        return [stays + u"%s is no branch any more, or it started from no branch." % base[:12]]
    if has_branch and not _all_in(main, "refs/heads/" + branch, base) or here and not _all_in(path, "HEAD", base):
        return [stays + u"not all of its commits are in %s." % base]
    gone = False
    try:
        if here:
            left = _in_the_way(path)
            if left:
                return [stays + u"files there are in no commit (%s%s)." % (
                    u", ".join(left[:SHOWN]), u" and %d more" % (len(left) - SHOWN) if len(left) > SHOWN else u"")]
            who = _works_in(name, record, path)
            if who:
                return [stays + u"%s works in it." % who]
        try:
            diff.note(name)  # its diff shows on from this
        except work.WorkError:
            pass  # it has none
        if here:
            _remove(path, main)
        gone = has_branch and _drop_branch(main, branch, base)
    except (work.WorkError, work.LookError, runtime_herdr.HerdrError, OSError) as e:
        return [stays + u"%s" % e] if os.path.isdir(path) else []
    what = [w for w, so in ((u"its worktree", here), (u"the branch %s" % branch, gone)) if so]
    return [u"removed %s: all of it is in %s." % (u" and ".join(what), base)] if what else []


def _has_branch(repo, branch):
    return runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)[0] == 0


def _drop_branch(repo, branch, base):
    """Delete `branch` when all its commits are in `base` and no checkout has it."""
    if any(on == branch for _, on in runtime_herdr.worktree_list(repo)):
        return False
    return _all_in(repo, "refs/heads/" + branch, base) and runtime_herdr.git("-C", repo, "branch", "-D", branch)[0] == 0
