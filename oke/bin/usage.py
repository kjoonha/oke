"""The tokens a work session used, from its transcripts. Python 3.8 or later.

Claude Code writes each answer's usage on every entry of that answer: an answer is counted once, by its id. The
subagents' transcripts (`<session id>/subagents/`) count too. A transcript only grows and is long, so what was counted
is kept in the session's folder and only what was added since is read.
"""
import glob
import json
import os

import core
import transcript
import work

# our name -> what Claude Code calls it
FIELDS = {"out": ("output_tokens",), "in": ("input_tokens", "cache_creation_input_tokens"),
          "cached": ("cache_read_input_tokens",)}
RECENT = 20  # answers whose entries may still come: kept apart, so that a later entry replaces its count


def _files(ids):
    for sid in dict.fromkeys(ids):
        path = transcript.find(sid)
        if path:
            yield path
            for sub in sorted(glob.glob(os.path.join(glob.escape(path[:-len(".jsonl")]), "subagents", "**", "*.jsonl"),
                                        recursive=True)):
                yield sub


def _count(path, kept):
    """What was counted of `path`: `kept` (or None), with what was added since."""
    size = os.path.getsize(path)
    if not isinstance(kept, dict) or kept.get("read", 0) > size:
        kept = {"read": 0, "sum": dict.fromkeys(FIELDS, 0), "recent": []}
    if kept["read"] == size:
        return kept
    total, recent = dict(kept["sum"]), dict((i, n) for i, n in kept["recent"])
    read = kept["read"]
    with open(path, "rb") as f:
        f.seek(read)
        for line in f:
            if not line.endswith(b"\n"):  # still being written
                break
            read += len(line)
            if b'"usage"' not in line:
                continue
            try:
                message = json.loads(line.decode("utf-8", "replace")).get("message")
                used, mid = message["usage"], message["id"]
                now = dict((k, sum(int(used.get(f) or 0) for f in fields)) for k, fields in FIELDS.items())
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            recent.pop(mid, None)
            recent[mid] = now
            if len(recent) > RECENT:
                done = recent.pop(next(iter(recent)))
                for k in FIELDS:
                    total[k] += done[k]
    return {"read": read, "sum": total, "recent": [[i, n] for i, n in recent.items()]}


def of(name, record, sid=None):
    """{"out": tokens written, "in": read, "cached": read from the cache} of session `name`, those before a /clear
    included; None when it used none. `sid`: the id it runs under, when known."""
    if not record.get("session"):
        return None
    path = os.path.join(work.session_dir(name), "usage.json")
    kept = core.read_json(path, None)
    kept = kept if isinstance(kept, dict) else {}
    now = {}
    for f in _files(work.current_ids(name, record) + [sid]):
        try:
            now[f] = _count(f, kept.get(f))
        except (OSError, KeyError, TypeError, ValueError):
            continue
    if now != kept:
        try:
            core.write_json_atomic(path, now)
        except OSError:
            pass
    out = dict.fromkeys(FIELDS, 0)
    for got in now.values():
        for k in FIELDS:
            out[k] += got["sum"][k] + sum(n[k] for _, n in got["recent"])
    return out if any(out.values()) else None


def _short(n):
    for unit, size in (("M", 1000000), ("k", 1000)):
        if n >= size:
            return u"%.1f%s" % (n / float(size), unit) if n < 10 * size else u"%d%s" % (n // size, unit)
    return u"%d" % n


def line(used):
    return u"%s tokens written, %s read (+%s from the cache)" % tuple(_short(used[k]) for k in ("out", "in", "cached"))
