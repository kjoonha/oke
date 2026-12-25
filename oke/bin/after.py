"""Work sessions that start once another's work is merged (`oke start B --after A`). Python 3.8 or later.

B is a record with `queued` ({"after": A, "worktree": its mode, "done": whether A's work was seen merged, "base": the
branch it was merged into, "given": whether a switch was said with it, "failed": whether its start did, "gone": whether A was released before its merge}); nothing
of it runs. The watch sees the merge and says so, and the orchestrator starts B (`oke start B --now`): the watch itself
starts nothing, for a start takes up to minutes.
"""
import diff
import core
import launch
import runtime_herdr
import span
import work

TIMEOUT = 10  # seconds for one git command of a look


of = work.queued_of


def names(data):
    return [n for n in sorted(data["sessions"]) if of(data["sessions"][n])]


def merged_into(record):
    """The local base branch all commits of the session are in, or None: it made none, one is not there, a tracked
    file is changed and not committed, or git cannot tell."""
    branch = span.worktree(record).get("base_branch")
    if not record.get("repo") or not branch:
        return None
    try:
        folder, own = span.folder_of(record, TIMEOUT), span.worktree(record).get("branch")
        if folder is not None:
            if span.git(folder, "status", "--porcelain", "--untracked-files=no", timeout=TIMEOUT):
                return None
            base, head = span.committed(record, folder, "HEAD", TIMEOUT)
        elif own and span.attempt(record["repo"], "rev-parse", "--verify", "--quiet", "refs/heads/" + own, timeout=TIMEOUT):
            base, head = span.committed(record, record["repo"], "refs/heads/" + own, TIMEOUT)
        elif span.noted(record):
            base, head = span.noted(record)
        else:
            return None
        if base == head:
            return None
        return branch if span.git(record["repo"], "rev-list", "-n", "1", head, "^" + branch,
                                   timeout=TIMEOUT).strip() == "" else None
    except (work.WorkError, OSError):
        return None


def _same_repository(folder, other):
    mine, theirs = (runtime_herdr.main_checkout(f) if f else None for f in (folder, other))
    return bool(mine and theirs) and runtime_herdr.norm_path(mine) == runtime_herdr.norm_path(theirs)


def _base_for(path, first, branch):
    """The branch a session in `path` starts from after the work of `first` was merged into `branch`: that one, or
    None (as ever: the one checked out) in another repository."""
    return branch if _same_repository(path, first["repo"]) else None


def add(name, request, first, path=None, worktree="auto", answer=None, ship=None):
    """Queue session `name` after session `first`; started at once when that one's work is merged already. Returns the
    record; its `queued` is None when it was started."""
    path, _, switches = launch.check(name, request, path, worktree, answer, ship)
    data = work.load_work()
    before = work.get_session(data, first)
    where = of(before)
    if where:
        lands = where["worktree"] != "here" and launch.git_top(before["path"])
    else:
        lands = before.get("start") or before.get("repo") and span.worktree(before).get("base_branch")
    if not lands:
        raise work.WorkError("OKe cannot tell when the work of %s is merged: it has no worktree of OKe's. Start %s once "
                             "it is done" % (first, name))
    branch = None if where else merged_into(before)
    if branch:
        return launch.start(name, request, path, worktree, answer, ship, base=_base_for(path, before, branch))
    launch.refuse_taken(data, name)
    with core.locked("work"):
        data = work.load_work()
        work.get_session(data, first)
        if name in data["sessions"]:
            raise work.WorkError(launch.TAKEN % name)
        record = work.new_record(data, agent=name, request=request, path=path,
                                 queued={"after": first, "worktree": worktree, "done": False, "base": None,
                                         "given": bool(switches)})
        record.update(switches)
        data["sessions"][name] = record
        work.save_work(data)
    return record


def start(name):
    """Start queued session `name` now, whatever the one before it does."""
    record = work.get_session(work.load_work(), name)
    queued = of(record)
    if not queued:
        raise work.WorkError("%s does not wait to start" % name)
    return launch.start(name, record["request"], record["path"], queued["worktree"], base=queued.get("base"),
                        queued=True)


def look(data, name):
    """The watch's look: notes on the record that the work before it is merged. Returns whether it is."""
    queued = of(work.get_session(data, name))
    if queued["done"]:
        return True
    first = data["sessions"].get(queued["after"])
    if queued.get("gone") or not isinstance(first, dict) or of(first):
        return False
    branch = merged_into(first)
    if not branch:
        try:
            diff.note(queued["after"])  # its worktree and branch may be gone as soon as it is merged
        except (work.WorkError, OSError):
            pass
        return False
    base = _base_for(data["sessions"][name]["path"], first, branch)
    with core.locked("work"):
        now = work.load_work()
        mine = of(now["sessions"].get(name))
        if mine and mine["after"] == queued["after"]:
            mine.update(done=True, base=base)
            work.save_work(now)
    queued.update(done=True, base=base)
    return True


def _wait_for(data, first):
    return [n for n in names(data) if of(data["sessions"][n])["after"] == first and not of(data["sessions"][n])["done"]]


def look_last(first):
    """Before session `first` is released: whether its work is merged can be seen only while its record is there."""
    data = work.load_work()
    for name in _wait_for(data, first):
        if not of(data["sessions"][name]).get("gone"):
            look(data, name)


def let_go(data, first):
    """Session `first` leaves `data`: those that still wait for it wait for no later session of its name."""
    for name in _wait_for(data, first):
        queued = data["sessions"][name].get("queued") or data["sessions"][name]["waiting"]
        queued["gone"] = True


def stuck(data, name, runs):
    """Why `name` will not start by itself, or None. `runs(name, record)`: whether that session runs."""
    queued = of(data["sessions"][name])
    first = data["sessions"].get(queued["after"])
    if queued.get("failed"):
        return u"its start failed: oke start %s --now tries again" % name
    if queued["done"]:
        return None
    if queued.get("gone") or not isinstance(first, dict):
        return u"%s was released before its work was merged" % queued["after"]
    if of(first) or first.get("start") or first.get("undelivered") or runs(queued["after"], first):
        return None
    return u"%s ended before its work was merged" % queued["after"]


def line(data, name, why=None):
    queued = of(data["sessions"][name])
    if queued["done"] and not why:
        return u"can start: %s is merged" % queued["after"]
    return why or u"starts once %s is merged" % queued["after"]
