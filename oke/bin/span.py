"""Where the work of a session begins and ends, in commits. Python 3.8 or later.

diff.py shows what lies between, after.py asks whether it is merged, overlap.py which sessions meet in a file. Nothing
of the session's is touched.
"""
import os
import re

import core
import work

# settings of the user's that would make a look fail, or leave files in the session's git folder
CONFIG = ("-c", "core.safecrlf=false", "-c", "core.splitIndex=false", "-c", "advice.addEmbeddedRepo=false",
          "-c", "log.showSignature=false", "-c", "diff.suppressBlankEmpty=false")


def git(folder, *args, **kw):
    """The output of `git <args>` in `folder`; WorkError with what git said when it fails."""
    # no optional locks: a look must not stand in the way of the session's own git
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", **kw.pop("env", {}))
    code, out, err = core.git("-C", folder, *(CONFIG + args), env=env, **kw)
    if code != 0:
        raise work.WorkError("git %s failed: %s" % (args[0], err.strip() or "exit %d" % code))
    return out


def attempt(folder, *args, **kw):
    """git's output without its last newline, or None when it fails."""
    try:
        return git(folder, *args, **kw).strip() or None
    except work.WorkError:
        return None


def worktree(record):
    return record.get("worktree") if isinstance(record.get("worktree"), dict) else {}


def folder_of(record, timeout=core.GIT_TIMEOUT):
    """The session's checkout, or None when it is gone (a folder left there would be read as the repository above)."""
    folder = worktree(record).get("path") or record["repo"]
    top = attempt(folder, "rev-parse", "--show-toplevel", timeout=timeout) if os.path.isdir(folder) else None
    same = top and os.path.normcase(os.path.realpath(top)) == os.path.normcase(os.path.realpath(folder))
    return folder if same else None


def ends(record, folder, tip, timeout=core.GIT_TIMEOUT):
    """(base, head) of the commits up to `tip`: where they left the base branch or the one it follows on a remote,
    whichever is closer (else the start commit), and `tip`. The same commit twice: all of them are merged, or there
    are none."""
    head = git(folder, "rev-parse", "--verify", tip + "^{commit}", timeout=timeout).strip()
    branch = worktree(record).get("base_branch")
    remote = branch and attempt(folder, "rev-parse", "--verify", "--quiet", branch + "@{upstream}", timeout=timeout)
    for starts in ([branch, remote], [branch], [record.get("start_commit")]):
        base = attempt(folder, "merge-base", head, *starts, timeout=timeout) if all(starts) else None
        if base:
            return base, head
    raise work.WorkError("neither the base branch nor the start commit of this session is there any more")


# how git's log of a checkout (reflog) names a step that made a commit there; a fast-forward or a reset makes none
MADE = re.compile(r"^(commit|cherry-pick|revert|am|rebase \((pick|continue|reword|edit|squash|fixup)\))\b")


def _own(folder, tip, head, timeout):
    """(base, last) of the commits made in this checkout that are still part of `head`: the last of them, and the
    commit the unbroken row up to it stands on. None when git's log of `tip` names none."""
    log = attempt(folder, "log", "-g", "--format=%H %P%x09%gs", tip, "--", timeout=timeout) or ""
    made = []
    for line in log.split("\n"):
        commits, _, step = line.partition("\t")
        if MADE.match(step) or step.startswith("merge ") and len(commits.split()) > 2:
            made.append(commits.split()[0])
    last = next((c for c in made if attempt(folder, "merge-base", c, head, timeout=timeout) == c), None)
    if last is None:
        return None
    row = git(folder, "rev-list", "--first-parent", "-n", str(len(made) + 1), last, timeout=timeout).split()
    base = next((c for c in row if c not in made), None)
    return (base, last) if base else None


def noted(record):
    span = record.get("span")
    return (span["base"], span["head"]) if isinstance(span, dict) else None


def there(record, span):
    """`span`, once git is known to have both its commits."""
    for commit in span:
        if attempt(record["repo"], "rev-parse", "--verify", "--quiet", commit + "^{commit}") is None:
            raise work.WorkError("git no longer has the commits of this session (%s)" % commit[:12])
    return span


def committed(record, folder, tip, timeout=core.GIT_TIMEOUT):
    """(base, last commit) of the session's committed work, merged or not, from a checkout or branch that is there."""
    base, head = ends(record, folder, tip, timeout)
    if base != head or not worktree(record):
        return base, head
    own, before = _own(folder, tip, head, timeout), noted(record)
    if before and (own is None or own[1] == before[1]):
        return there(record, before)  # seen before the merge: exact also when the session had merged its base branch into its own
    return own or (head, head)
