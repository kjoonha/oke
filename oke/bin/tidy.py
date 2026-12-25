"""What `oke close` clears away: the worktree and the branch OKe made for a session, once its work is merged.

Only what is safe to lose goes: every commit is in the branch it started from, no file is changed or unknown to git, and
what git ignores is only what a build or an install makes again. Anything else stays, and the close says why. Never with
--force.
"""
import os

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


def _is_cache(path):
    return path.endswith(CACHE_FILES) or any(part in CACHES for part in path.rstrip("/").split("/"))


def _in_the_way(folder):
    """The files in `folder` that a removal would lose: changed, unknown to git, or ignored and no cache."""
    out = span.git(folder, "status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=normal")
    entries, found = iter(out.split("\0")), []
    for entry in entries:
        if not entry:
            continue
        state, path = entry[:2], entry[3:]
        if state[0] in "RC":
            next(entries, None)  # the name it had
        if state != "!!" or not _is_cache(path):
            found.append(path)
    return found


def _works_in(record, folder):
    """Whether another session or, in herdr, another tab is in `folder`; LookError when that cannot be told."""
    want = runtime_herdr.norm_path(folder)
    if any(runtime_herdr.path_inside(a.get("cwd"), want) and not work.same_agent(record, a) for a in work.live_sessions()):
        return True
    if record.get("runtime") == "herdr" and os.environ.get("HERDR_ENV") == "1":
        try:
            return any(runtime_herdr.path_inside(p.get("cwd"), want)
                       for p in runtime_herdr.herdr("pane", "list").get("panes", []))
        except runtime_herdr.HerdrError as e:
            raise work.LookError(str(e))
    return False


def after_close(name, record):
    """Clear away what session `name`, just closed, leaves of its merged work. Returns lines for the person."""
    import after  # it imports launch, which asks for this
    tree = span.worktree(record)
    path, branch, repo = tree.get("path"), tree.get("branch"), record.get("repo")
    if not (path and branch and repo) or not made_by_oke(path, branch) or not os.path.isdir(repo):
        return []
    here = os.path.isdir(path)
    has_branch = _has_branch(repo, branch)
    if not here and not has_branch:
        return []
    base = after.merged_into(record)
    if not base:
        return []
    keep = u"%s is merged into %s, and its worktree %s stays: " % (branch, base, path)
    try:
        if here:
            left = _in_the_way(path)
            if left:
                return [keep + u"it has files that are in no commit (%s%s)" % (
                    u", ".join(left[:SHOWN]), u" and %d more" % (len(left) - SHOWN) if len(left) > SHOWN else u"")]
            if _works_in(record, path):
                return [keep + u"another session works in it"]
        diff.note(name)  # its diff shows on from this
        main = runtime_herdr.main_checkout(repo) or repo
        if here:
            runtime_herdr.git_worktree_remove(path, main)
        gone = has_branch and _drop_branch(main, branch, base)
    except (work.WorkError, work.LookError, runtime_herdr.HerdrError, OSError) as e:
        return [keep + u"%s" % e] if os.path.isdir(path) else []
    what = [w for w, so in ((u"its worktree", here), (u"the branch %s" % branch, gone)) if so]
    return [u"removed %s: all of it is in %s." % (u" and ".join(what), base)] if what else []


def _has_branch(repo, branch):
    return runtime_herdr.git("-C", repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)[0] == 0


def _drop_branch(repo, branch, base):
    """Delete `branch` when all its commits are in `base` and no checkout has it."""
    if any(on == branch for _, on in runtime_herdr.worktree_list(repo)):
        return False
    code, out, _ = runtime_herdr.git("-C", repo, "rev-list", "-n", "1", "refs/heads/" + branch, "^refs/heads/" + base)
    return code == 0 and not out.strip() and runtime_herdr.git("-C", repo, "branch", "-D", branch)[0] == 0
