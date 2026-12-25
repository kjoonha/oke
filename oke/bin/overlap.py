"""Work sessions that change the same files: what will meet at their merges. Python 3.8 or later.

Two sessions of one repository overlap in a file when both changed it since they left their base, and since the last
commit they share (what one merged, the other has or will get as it is). Whether the lines conflict is not judged.
"""
import os
import time

import core
import diff
import runtime_herdr
import span
import work

FRESH = 30  # seconds a session's list of files is kept: the board looks every 10 s
TIMEOUT = 10  # seconds for one git command of a look
FILES_MAX = 20  # files told of one pair


def _names(folder, *args):
    return [p for p in span.git(folder, *args, timeout=TIMEOUT).split("\0") if p]


def _since(folder, base):
    """The files of checkout `folder` that differ from commit `base`, new ones included, ignored ones not."""
    return set(_names(folder, "diff", "--name-only", "--no-renames", "--no-ext-diff", "-z", base, "--")
               + _names(folder, "ls-files", "-o", "--exclude-standard", "-z"))


def _look(record):
    """{"folder", "head", "files"} of the session's work that is not merged; None when it has no checkout or none."""
    if not diff.available(record):
        return None
    folder = span.folder_of(record, TIMEOUT)
    if folder is None:
        return None
    base, head = span.ends(record, folder, "HEAD", TIMEOUT)
    files = sorted(_since(folder, base))
    return {"folder": folder, "head": head, "files": files} if files else None


def _touched(name, record):
    """_look, kept for FRESH seconds in the session's folder."""
    path = os.path.join(work.session_dir(name), "touched.json")
    kept = core.read_json(path, None)
    if isinstance(kept, dict) and kept.get("session") == record.get("session") \
            and isinstance(kept.get("at"), (int, float)) and 0 <= time.time() - kept["at"] < FRESH:
        return kept.get("look")
    try:
        look = _look(record)
    except work.WorkError:  # git cannot tell now
        look = None
    try:
        core.write_json_atomic(path, {"at": time.time(), "session": record.get("session"), "look": look})
    except OSError:
        pass
    return look


def _common(a, b):
    """The files both looks changed, since the last commit the two share too."""
    both = set(a["files"]) & set(b["files"])
    if not both:
        return []
    fork = span.attempt(a["folder"], "merge-base", a["head"], b["head"], timeout=TIMEOUT)
    if fork is None:
        return []
    try:
        return sorted(both & _since(a["folder"], fork) & _since(b["folder"], fork))
    except work.WorkError:
        return []


def _key(path):
    return runtime_herdr.norm_path(path)


def of(data):
    """{name: [{"name": another session, "files": what both changed}]}, for the sessions that overlap. Sessions in
    one folder are left out: their changes cannot be told apart."""
    groups = {}
    for name, record in sorted(data["sessions"].items()):
        if isinstance(record, dict) and diff.available(record):
            repo = _key(runtime_herdr.main_checkout(record["repo"]) or record["repo"]) \
                if os.path.isdir(record["repo"]) else _key(record["repo"])
            groups.setdefault(repo, []).append((name, record))
    out = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        looks = [(n, _touched(n, r)) for n, r in group]
        looks = [(n, l) for n, l in looks if l]
        for i, (name, look) in enumerate(looks):
            for other, theirs in looks[i + 1:]:
                if _key(look["folder"]) == _key(theirs["folder"]):
                    continue
                files = _common(look, theirs)
                if files:
                    out.setdefault(name, []).append({"name": other, "files": files[:FILES_MAX]})
                    out.setdefault(other, []).append({"name": name, "files": files[:FILES_MAX]})
    return out


def line(found):
    """One session's overlaps in a line: "same files as b: a.py, c.py +3; c: d.py"."""
    parts = []
    for o in found:
        more = len(o["files"]) - 2
        parts.append(u"%s: %s%s" % (o["name"], u", ".join(o["files"][:2]), u" +%d" % more if more > 0 else u""))
    return u"same files as " + u"; ".join(parts)
