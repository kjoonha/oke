#!/usr/bin/env python3
"""OKe helper: fixed procedures for the orchestrator / PM skills.

Python 3.6 compatible, standard library only.
"""
import argparse
import glob
import errno
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

import automate
import runtime_bg
import runtime_herdr
import wiki
from runtime_herdr import DialogError, HerdrError, herdr, herdr_text, replace_file, session_of, write_private  # noqa: F401 (tests)

PHASES = ("intake", "planning", "awaiting_approval", "working", "reviewing", "done", "failed")
OLD_PHASES = {"awaiting_merge": "reviewing", "merging": "reviewing"}  # state.json of an OKe that merged
EMPTY_STATE = {"orchestrator": {}, "pms": {}, "jobs": {}}


def fail(message):
    sys.stderr.write(message + "\n")
    return 1


# ---------------------------------------------------------------- files

def native_path(path, windows=None):
    """Turn a Git Bash style /c/x path into c:/x so Windows APIs accept it."""
    if windows is None:
        windows = os.name == "nt"
    if windows:
        m = re.match(r"^/([a-zA-Z])(/.*)?$", path)
        if m:
            return m.group(1) + ":" + (m.group(2) or "/")
    return path


def normalize_path(path, windows=None):
    if windows is None:
        windows = os.name == "nt"
    p = native_path(path.replace("\\", "/"), windows)
    if windows:
        p = p.lower()
    p = p.rstrip("/") or "/"
    if windows and re.match(r"^[a-z]:$", p):
        p += "/"  # "c:" alone is the current folder on drive c, not its root
    return p


def oke_home():
    home = os.environ.get("OKE_HOME") or os.path.join(os.path.expanduser("~"), ".oke")
    home = os.path.abspath(native_path(home))
    if not os.path.isdir(home):
        os.makedirs(home, 0o700)  # agents' settings copies hold the user's env tokens
    return home


def load_config():
    home = oke_home()
    config = {
        "autonomy": "balanced",
        "wiki_path": os.path.join(home, "wiki"),
        "models": {"pm": "opus", "worker": "opus", "reviewer": "opus"},
        "lean_launch": True,  # children skip the user's plugins, hooks and MCP servers
        "max_review_rounds": 3,  # a job's reviews stop there and the PM asks the user; null: no limit
        "merge_ignore_untracked": [".omc/"],  # other tools' untracked folders: never the job's work
        # effortLevel per role ("low" .. "max"); a lean child of a role left out uses the default
        "effort": {},
        "theme": "disco",  # the band's characters: disco (default), slime, mushroom, cute-dog, cute-cat, ... (README lists all)
        # a PM, worker or reviewer compacts at a task boundary only from this much context used
        "compact_min_percent": 30,
        "allowed_models": [],  # the models an assignment's `model:` may pick; empty: any
    }
    try:
        with io.open(os.path.join(home, "config.json"), encoding="utf-8") as f:
            user = json.load(f)
    except (IOError, OSError, ValueError):
        user = {}
    if isinstance(user, dict):
        models = user.pop("models", None)
        effort = user.pop("effort", None)
        config.update(user)
        if isinstance(effort, dict):
            config["effort"] = effort
        if isinstance(models, dict):
            config["models"].update(models)
    config["wiki_path"] = os.path.abspath(native_path(os.path.expanduser(config["wiki_path"])))
    return config


def read_header(path):
    """Return the `key: value` lines above the first `---`, or None."""
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except (IOError, OSError, UnicodeDecodeError):
        return None
    header = {}
    for line in lines:
        if line.strip() == "---":
            if "seq" in header:
                try:
                    header["seq"] = int(header["seq"])
                except ValueError:
                    pass
            return header
        if ":" in line:
            key, value = line.split(":", 1)
            header[key.strip()] = value.strip()
    return None


def write_json_atomic(path, obj):
    directory = os.path.dirname(path)
    if not os.path.isdir(directory):
        os.makedirs(directory)
    tmp = "%s.%d.tmp" % (path, os.getpid())  # two processes may write the same file
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))
        f.write(u"\n")
        f.flush()
        os.fsync(f.fileno())  # a crash must not leave state.json empty
    replace_file(tmp, path)


def read_json(path, default):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f)
    except (IOError, OSError, ValueError):
        return default


def state_path():
    return os.path.join(oke_home(), "state.json")


class StateError(Exception):
    pass


def load_state(recover=False):
    """Only `oke status` (run by the orchestrator, the single writer) passes
    recover=True and may set a broken state.json aside."""
    path = state_path()
    state = json.loads(json.dumps(EMPTY_STATE))
    if not os.path.exists(path):
        return state
    try:
        with io.open(path, encoding="utf-8") as f:
            text = f.read()
    except (IOError, OSError) as e:
        raise StateError("cannot read state.json right now: %s" % e)
    try:
        loaded = json.loads(text)
        if not isinstance(loaded, dict):
            raise ValueError("not an object")
    except ValueError:
        if not recover:
            raise StateError("state.json is unreadable: run `$OKE status` in the orchestrator")
        os.replace(path, path + ".bad")
        state["_recovered"] = True
        return state
    for key in EMPTY_STATE:
        if isinstance(loaded.get(key), dict):
            state[key] = loaded[key]
    for job in state["jobs"].values():
        if isinstance(job, dict) and job.get("phase") in OLD_PHASES:
            job["phase"] = OLD_PHASES[job["phase"]]
        if isinstance(job, dict) and "lane" in job:
            lane = job.pop("lane")
            if lane in OLD_LANES:
                job["size"] = OLD_LANES[lane]
    if loaded.get("runtime") in RUNTIMES:
        state["runtime"] = loaded["runtime"]
    # an OKe with one PM per repository wrote jobs with "repo" and no "pm": its finished
    # jobs stay, its PMs ("repos") go, its open jobs it must finish itself
    old = sorted(n for n, j in state["jobs"].items()
                 if isinstance(j, dict) and "repo" in j and not j.get("pm")
                 and j.get("phase") not in ("done", "failed"))
    if old:
        raise StateError("state.json is from an OKe with one PM per repository and still has open "
                         "jobs: %s. Finish or cancel them with that OKe, or move %s aside"
                         % (", ".join(old), path.replace("\\", "/")))
    for job in state["jobs"].values():  # finished jobs of that OKe: their key is "repo"
        if isinstance(job, dict) and "repo" in job and "git_key" not in job:
            job["git_key"] = job.pop("repo")
    return state


def save_state(state):
    write_json_atomic(state_path(), dict((k, v) for k, v in state.items() if k != "_recovered"))


def lock_path(name):
    return os.path.join(oke_home(), "locks", name)


_lock_fds = {}  # path -> fd of each lock this process holds


def try_lock(name):
    """An OS lock on $OKE_HOME/locks/<name>: the OS frees it when the holder dies,
    however long it held it. False when held, by another process or by this one."""
    path = lock_path(name)
    if path in _lock_fds:
        return False  # no nesting
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # byte 0 (fd is at offset 0); past EOF is allowed
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (IOError, OSError) as e:
        os.close(fd)
        if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK, errno.EDEADLK):
            return False  # held by another process (msvcrt says EACCES or EDEADLK)
        raise StateError("cannot lock %s (%s): OKE_HOME needs a file system with locks "
                         "(an NFS home without lockd fails here)" % (path, e))
    _lock_fds[path] = fd
    return True


def unlock(name):
    """Only our own lock; the file stays."""
    fd = _lock_fds.pop(lock_path(name), None)
    if fd is not None:
        if os.name == "nt":
            import msvcrt
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # closing frees it too, but not at a set time
            except OSError:
                pass
        os.close(fd)


class locked(object):
    """Hold a lock around a read-modify-write of state.json or children.json: the
    mods' ticks, waits, spawn and the orchestrator all write them now."""

    def __init__(self, name="records", timeout=30):
        self.name, self.timeout = name, timeout

    def __enter__(self):
        deadline = time.time() + self.timeout
        while not try_lock(self.name):
            if time.time() > deadline:
                raise StateError("lock %s is held by another OKe process" % self.name)
            time.sleep(0.05)

    def __exit__(self, *exc):
        unlock(self.name)


def events_path():
    return os.path.join(oke_home(), "events.log")


def log_event(text):
    with io.open(events_path(), "a", encoding="utf-8", newline="\n") as f:
        f.write(u"%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), text))


def read_events(offset):
    """New complete lines after byte `offset` and the next offset. No offset: none, from the end."""
    try:
        size = os.path.getsize(events_path())
    except OSError:
        return [], 0
    if offset is None:
        return [], size
    if offset > size:  # the log was replaced
        offset = 0
    with io.open(events_path(), "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1
    return data[:end].decode("utf-8", "replace").splitlines(), offset + end


def repo_key(path):
    """Normalized git common dir: the same value from a checkout and its worktrees.
    A folder outside git gets `<folder>/.git`, where `git init` would put it: a direct job."""
    cwd = native_path(path)
    try:
        p = subprocess.Popen(["git", "rev-parse", "--git-common-dir"], cwd=cwd,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            out, err = p.communicate(timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise ValueError("git did not answer about %s" % path)
    except (OSError, ValueError):
        raise ValueError("not a folder: %s" % path)  # git missing, or no such folder
    if p.returncode != 0:
        if not os.path.isdir(cwd):
            raise ValueError("not a folder: %s" % path)
        up = os.path.realpath(cwd)
        while True:  # a repository git refuses (dubious ownership, a broken .git) is no plain folder
            if os.path.exists(os.path.join(up, ".git")):
                raise ValueError("git refuses %s: %s" % (path, err.decode("utf-8", "replace").strip()))
            if os.path.dirname(up) == up:
                break
            up = os.path.dirname(up)
        return normalize_path(os.path.join(os.path.realpath(cwd), ".git"))
    common = native_path(out.decode("utf-8", "replace").strip())
    if not os.path.isabs(common):
        common = os.path.join(cwd, common)
    return normalize_path(os.path.realpath(common))


def repo_dir(key):
    """The working folder of the repository whose git common dir is `key`; None for a bare one."""
    code, top = git_out(key, "rev-parse", "--show-toplevel")  # a submodule's git dir names it in core.worktree
    if code == 0 and top:  # git before 2.25 exits 0 with no output inside a .git folder
        return normalize_path(top)
    if git_out(key, "rev-parse", "--is-bare-repository")[1] == "true":
        return None
    return os.path.dirname(key)  # <checkout>/.git, or a direct job's folder


def slug(text, limit=24):
    s = re.sub(r"[^a-z0-9-]", "-", text.lower())
    s = re.sub(r"-+", "-", s).strip("-")
    if not s or not s[0].isalpha():
        s = "x" + s
    return s[:limit].rstrip("-")


# ---------------------------------------------------------------- runtime

RUNTIMES = {"herdr": runtime_herdr.HerdrRuntime, "bg": runtime_bg.BgRuntime}


def default_runtime():
    """herdr inside a herdr pane, else bg."""
    return "herdr" if os.environ.get("HERDR_ENV") == "1" else "bg"
_runtimes = {}


def runtime():
    """The runtime that runs OKe's agents: $OKE_RUNTIME, else the one state.json names,
    else default_runtime() (see docs/superpowers/specs/2026-11-15-oke-runtime-layer-design.md)."""
    state = read_json(state_path(), {})
    # before the first claim (seen live: a plain `oke status` outside herdr said "not inside")
    default = default_runtime()
    name = os.environ.get("OKE_RUNTIME") or (state.get("runtime") if isinstance(state, dict) else None) or default
    if name not in RUNTIMES:
        raise StateError("unknown runtime %r: use %s" % (name, " or ".join(sorted(RUNTIMES))))
    if name not in _runtimes:
        _runtimes[name] = RUNTIMES[name]()
    return _runtimes[name]


def list_agents():
    return runtime().agents()


# ---------------------------------------------------------------- spawn

AGENT_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# "Call the Skill tool" outright: seen live, a model told only "use the skill" read files and did the job itself
FIRST_PROMPT = ("Call the Skill tool with the oke:{role} skill. Do that first: read or change nothing before it. "
                "Your assignment file is {path}: then read it and follow it as the skill says.")


def folder_cost(folder):
    """What the agents that ran in `folder` cost: this session's figure (its mod rewrites
    usage.json after each turn) plus what earlier sessions there banked."""
    total = 0.0
    for name in ("usage.json", "usage-prev.json"):
        usage = read_json(os.path.join(folder, name), {})
        usd = usage.get("usd") if isinstance(usage, dict) else None
        if isinstance(usd, (int, float)):
            total += usd
    return round(total, 4)


def bank_usage(folder):
    """Before a new session starts in `folder`: its mod counts from zero again, so keep
    what the last one cost."""
    if not folder or not os.path.exists(os.path.join(folder, "usage.json")):
        return
    try:
        write_json_atomic(os.path.join(folder, "usage-prev.json"), {"usd": folder_cost(folder)})
        os.remove(os.path.join(folder, "usage.json"))
    except (IOError, OSError):
        pass  # the cost just reads lower


def agent_command(role, config, home, plugin_dir, folder, resume=None):
    """The claude arguments for one agent. A PM also reads the whole file system."""
    bank_usage(folder)
    header = read_header(os.path.join(folder, "assignment.md")) if folder else None
    extra = []
    if role == "pm" and header and header.get("agent"):
        extra = fs_roots()
    return launch_args(role, config, home, plugin_dir, resume, folder, header, extra)
REVIEWER_TOOLS = ["Read", "Grep", "Glob", "Skill", "Bash(git diff:*)", "Bash(git log:*)",
                  "Bash(git show:*)", "Bash(git status:*)"]
# shortcut: relies on `*` matching anywhere in a Bash rule (not probed live, see
# docs/probe-results.md); the PM's `git status` check after a review is the backstop.
REVIEWER_DENIED = ["Bash(git *--output*)"]


def reviewer_check(job):
    """The plan's Check command the reviewer of `job` runs itself, or None (no command, `none`,
    or one a permission rule cannot hold: parentheses or a line break)."""
    kind, command = check_spec(job) if job else (None, None)
    if kind != "command" or not command or re.search(r"[()\r\n]", command):
        return None
    return command

# The mod's GIT_DENIED as permission rules, which Claude Code enforces itself (the mod's
# check reads the command text only). shortcut: prefix rules miss `git -C <dir> push` and
# git run from a script; the mod's regex still catches the first.
# a plain `git push` is allowed; a push that rewrites or deletes what the remote has is not
PUSH_DENY_RULES = ["Bash(git push %s:*)" % f for f in ("--force", "-f", "--force-with-lease", "--delete", "-d",
                                                      "--mirror", "--prune")] +                   ["Bash(git push *%s*)" % f for f in (" --force", " -f", " --delete", " -d", " --mirror", " --prune",
                                                      " +", " :")]
GIT_DENY_RULES = PUSH_DENY_RULES + ["Bash(git reset --hard:*)", "Bash(git reset --merge:*)",
                  "Bash(git clean -f:*)", "Bash(git clean --force:*)", "Bash(git branch -D:*)",
                  "Bash(git branch --delete --force:*)", "Bash(git branch --force --delete:*)",
                  "Bash(git branch -d -f:*)",
                  "Bash(git checkout -f:*)", "Bash(git checkout --force:*)", "Bash(git stash drop:*)",
                  "Bash(git stash clear:*)", "Bash(git update-ref -d:*)", "Bash(git filter-branch:*)",
                  "Bash(git filter-repo:*)", "Bash(git worktree remove --force:*)", "Bash(git switch -f:*)",
                  "Bash(git switch --force:*)", "Bash(git switch --discard-changes:*)"]
# Workers and reviewers also may not throw away or hide uncommitted work (the user's files sit in
# the same checkout): no stash at all, no checkout/restore of the whole tree. The mod's
# AGENT_GIT_DENIED catches the forms these exact rules miss (`-C <dir>`, `./`, extra spaces).
AGENT_GIT_DENY_RULES = ["Bash(git stash:*)", "Bash(git checkout -- .)", "Bash(git checkout .)",
                        "Bash(git restore .)", "Bash(git restore -- .)",
                        "Bash(git checkout HEAD .)", "Bash(git checkout HEAD -- .)", "Bash(git checkout -- '*')",
                        "Bash(git checkout -- \"*\")", "Bash(git checkout -- :/)", "Bash(git checkout :/)",
                        "Bash(git restore -s HEAD .)", "Bash(git restore --source HEAD .)",
                        "Bash(git restore --source=HEAD .)", "Bash(git restore :/)", "Bash(git rm -r .)",
                        "Bash(git rm -rf .)", "Bash(git rm -r -- .)"]


def worker_deny_rules(folder):
    """Edit rules a worker may not have: the job's files that are not its own (plan, the
    reviewer's and the PM's folders). Its own folder stays writable.
    shortcut: Bash can still write them (`echo > ...`); the mod's workerDenied is the other layer."""
    job_dir = os.path.dirname(folder)
    if os.path.basename(os.path.dirname(job_dir)) != "jobs":
        return []
    rules = []
    # reviewer folders are <job>-rv[N]: a bare *-rv* would also match `fix-rv-w1`
    for tail in ("/*.md", "/*.json", "/*.log", "/pm/**", "/%s-rv*/**" % os.path.basename(job_dir)):
        rules += edit_rules(job_dir, tail=tail)
    return rules


def plugin_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def edit_rules(path, windows=None, tail="/**"):
    """Permission rules that let a session write under `path` only (see docs/probe-results.md).
    A symlinked path also gets rules for its resolved form: which one Claude Code matches is unverified."""
    if windows is None:
        windows = os.name == "nt"
    rules = []
    resolved = [os.path.realpath(path)] if os.path.exists(path) else []
    for one in [path] + resolved:
        p = native_path(one.replace("\\", "/"), windows).rstrip("/")
        if windows and re.match(r"^[a-zA-Z]:/", p):
            drive, rest = p[0], p[2:]
            new = ["Edit(//%s%s%s)" % (drive.lower(), rest, tail), "Edit(//%s:%s%s)" % (drive.upper(), rest, tail)]
        else:
            new = ["Edit(/%s%s)" % (p, tail)]
        rules += [r for r in new if r not in rules]
    return rules


def claude_config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def user_json(path):
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


def user_mcp_servers():
    """MCP servers the user configured (user scope), by name."""
    path = os.path.join(os.path.dirname(claude_config_dir()), ".claude.json")         if not os.environ.get("CLAUDE_CONFIG_DIR") else os.path.join(claude_config_dir(), ".claude.json")
    servers = user_json(path).get("mcpServers")
    return servers if isinstance(servers, dict) else {}


def user_plugins():
    """Plugins the user has enabled, as name@marketplace."""
    enabled = user_json(os.path.join(claude_config_dir(), "settings.json")).get("enabledPlugins") or {}
    return sorted(k for k, v in enabled.items() if v) if isinstance(enabled, dict) else []


def header_list(header, field):
    return [x.strip() for x in str((header or {}).get(field) or "").split(",") if x.strip()]


def write_lean_settings(folder, plugins=(), dirs=()):
    """Settings for a lean child: only the user's herdr hooks (herdr learns the session
    id from them, revive needs it), PreToolUse guards, deny rules, env, and the plugins
    its assignment asks for.
    Returns the file path, or None if unwritable."""
    user = user_json(os.path.join(claude_config_dir(), "settings.json"))
    hooks = {}
    for event, groups in (user.get("hooks") or {}).items():
        kept = [g for g in groups if isinstance(g, dict) and any(
            "herdr" in str(h.get("command", "")).lower() for h in g.get("hooks") or [] if isinstance(h, dict))]
        if kept:
            hooks[event] = kept
    env = dict(user.get("env") or {}, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
    env.pop("CLAUDE_CODE_PLUGIN_DIRS", None)  # the user's own mods would load in every child
    env["OKE_HOME"] = oke_home()  # the skills say $OKE_HOME; a herdr pane does not inherit it
    settings = {"hooks": hooks, "env": env}
    # the user's compaction setting holds in children too; effort does not (a user's max
    # would run every child at max): config `effort` sets it per role
    if "autoCompactWindow" in user:
        settings["autoCompactWindow"] = user["autoCompactWindow"]
    if plugins:
        settings["enabledPlugins"] = dict((p, True) for p in plugins)
    # the user's deny rules and PreToolUse guards hold in a lean child too; `ask` rules
    # are left out: under dontAsk they would refuse silently what the user only wanted to see
    perms = user.get("permissions") if isinstance(user.get("permissions"), dict) else {}
    deny = [r for r in perms.get("deny") or [] if isinstance(r, str)]
    guards = [g for g in (user.get("hooks") or {}).get("PreToolUse") or [] if isinstance(g, dict)]
    if guards:
        hooks["PreToolUse"] = guards  # the herdr groups of this event are among them
    if deny or dirs:
        settings["permissions"] = {}
    if deny:
        settings["permissions"]["deny"] = deny
    if dirs:
        # `--add-dir` stops every new session at a trust dialog for a folder never
        # trusted (seen live with a fresh OKe home); this settings key does not
        settings["permissions"]["additionalDirectories"] = list(dirs)
    path = os.path.join(folder, "lean-settings.json")
    try:
        write_private(path, json.dumps(settings, indent=2, ensure_ascii=False))
    except (IOError, OSError):
        return None
    return path


# Built-in tools a lean child gets; an assignment's `tools:` adds more. Measured: the
# full built-in set is about 28k tokens of a 41k start, this set about 3k.
ROLE_TOOLS = {
    # SendMessage: in bg mode the PM hands its children their mail (a `deliver` wait result)
    "pm": ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "Agent", "TaskStop",
           "TaskCreate", "TaskUpdate", "TaskList", "WebFetch", "WebSearch", "SendMessage"],
    "worker": ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "Agent", "TaskStop",
               "TaskCreate", "TaskUpdate", "TaskList", "WebFetch", "WebSearch"],
    # Edit and Write so a pane reviewer can write its report.md and board.md (seen live: it
    # could not); its permission rules still allow writes only under the OKe folders.
    # shortcut: a repo's own .claude settings allowing Edit would merge in (project,local
    # sources); the mod's reviewerDenied is then the guard. Add a deny rule for the repo
    # path to launch_args if a repo ever does that.
    "reviewer": ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "TaskCreate", "TaskUpdate",
                 "TaskList", "WebFetch", "WebSearch"],
}
# Always on, whatever the PM writes: built-in tools only (user's choice). MCP servers
# and plugins come only from the assignment header.


USAGE_FIELDS = ("input", "output", "cache_read", "cache_write")


def usage_totals(home):
    """Token totals per place from every usage.csv under `home` (the mod adds a line per
    turn): {place: {"turns", "input", "output", "cache_read", "cache_write", "models"}}.
    A place is a job (jobs/<job>, archive/<job>-<time>), a PM (pms/<name>), `old PMs` (an
    OKe with one PM per repository kept them under repos/) or the orchestrator."""
    out = {}
    for path in glob.glob(os.path.join(glob.escape(home), "**", "usage.csv"), recursive=True):
        parts = os.path.relpath(path, home).replace("\\", "/").split("/")
        if parts[0] in ("jobs", "archive", "pms"):
            place = "/".join(parts[:2])
        elif parts[0] == "repos":
            place = "old PMs"  # never the orchestrator's
        else:
            place = "orchestrator"
        row = out.setdefault(place, dict([("turns", 0), ("models", [])] + [(f, 0) for f in USAGE_FIELDS]))
        try:
            with io.open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (IOError, OSError):
            continue
        for line in lines[1:]:  # the first line names the columns
            cells = line.split(",")
            if len(cells) != 2 + len(USAGE_FIELDS):
                continue
            try:
                numbers = [int(c) for c in cells[2:]]
            except ValueError:
                continue
            row["turns"] += 1
            for name, n in zip(USAGE_FIELDS, numbers):
                row[name] += n
            if cells[1] and cells[1] not in row["models"]:
                row["models"].append(cells[1])
    return out


def cmd_cost(args):
    """Tokens per job, PM and orchestrator, from the per-turn usage.csv files."""
    totals = usage_totals(oke_home())
    if args.job:
        totals = dict((p, r) for p, r in totals.items() if p == "jobs/" + args.job
                      or re.match(r"archive/%s-\d{8}-\d{6}$" % re.escape(args.job), p))
    print(json.dumps(totals, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_extras(args):
    """What a PM may switch on for one child (`tools:`, `mcp:`, `plugins:` header lines)."""
    print(json.dumps({"default_tools": ROLE_TOOLS, "mcp": sorted(user_mcp_servers()),
                      "plugins": user_plugins()}, ensure_ascii=False))
    return 0


def cmd_rt(args):
    """Runtime actions the skills need, so they never call herdr (or claude) themselves."""
    rt = runtime()
    if args.rt == "agents":
        out = sorted(a.get("name") for a in rt.agents() if a.get("name"))
    elif args.rt == "read":
        sys.stdout.write(rt.screen(args.agent))
        return 0
    elif args.rt == "keys":
        rt.keys(args.agent, args.keys)
        out = {"agent": args.agent, "sent": args.keys}
    elif args.rt == "attach":
        hint = rt.attach(args.agent)
        # herdr shows the pane itself; a bg session needs the user to run the hint
        out = {"agent": args.agent, "attached": hint is None, "hint": hint}
    elif args.rt == "close":
        if len(args.place) == 1:
            rt.close(args.place[0])
            out = {"closed": args.place[0]}
        else:
            # a PM names the worker and the reviewer in one call (seen live): try each one,
            # so an "already closed" first one does not hide a second that stayed open
            closed, failed = [], {}
            for place in args.place:
                try:
                    rt.close(place)
                    closed.append(place)
                except HerdrError as e:
                    if e.code == "herdr_unavailable":
                        # say what closed before the outage: a retry would call it not found
                        print(json.dumps({"closed": closed, "failed": failed, "unavailable": e.message},
                                         ensure_ascii=False))
                        return 2
                    failed[place] = str(e)
            print(json.dumps({"closed": closed, "failed": failed}, ensure_ascii=False))
            return 1 if failed else 0
    elif args.rt == "place":
        if args.pm not in load_state()["pms"]:
            return fail("no PM %s: `$OKE pm add %s` first" % (args.pm, args.pm))
        folder = pm_dir(args.pm)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        out = {"place": rt.place_for_repo(folder, args.pm)}
    elif args.rt == "worktree":
        if args.remove:
            # herdr reuses tab and workspace ids after a restart: never another job's (--job), or
            # without --job (an older PM) one a job still works in
            owner = [n for n, j in load_state()["jobs"].items()
                     if (j.get("worktree") or {}).get("id") == args.remove
                     and (n != args.remove_job if args.remove_job
                          else j.get("phase") not in DONE_PHASES)]
            if owner:
                return fail("worktree %s is job %s's now, and that job still works in it: not removed"
                            % (args.remove, owner[0]))
            jobs = load_state()["jobs"]
            found = [(n, j) for n, j in jobs.items() if (j.get("worktree") or {}).get("id") == args.remove]
            if len(found) == 1 and found[0][1].get("git_key") and found[0][1]["worktree"].get("path"):
                # one job names it (never a guess between jobs): close what is open in its
                # checkout, found by its path (the stored id may be another's after a restart;
                # closing its last pane closed it already), then remove the checkout
                job, info = found[0]
                path = native_path(info["worktree"]["path"])
                repo = checkout_dir(info)
                # children may run outside the tab, in the checkout: on Windows git cannot
                # delete a folder a shell sits in (half deleted, then "Permission denied")
                close_children(job, info.get("pm"))
                close_worktree_places(rt, repo, path, own=own_places(info))
                rt.worktree_remove(path=path, repo=repo)
                left = path
            elif rt.name == "bg":
                rt.worktree_remove(args.remove)  # its id is its path: never another's
                left = args.remove
            else:
                # no single job names it: close it only when it is open in the worktree of the
                # job --job names, or without --job of a finished job; never in a job's that
                # still works (herdr reuses ids: w1:t4 may be another job's working tab now)
                mine = [jobs.get(args.remove_job) or {}] if args.remove_job else \
                    [j for j in jobs.values() if j.get("phase") in DONE_PHASES]
                known = [j for j in mine
                         if j.get("git_key") and (j.get("worktree") or {}).get("path")
                         and args.remove in rt.worktree_places(native_path(repo_dir(j["git_key"])),
                                                               native_path(j["worktree"]["path"]),
                                                               own=own_places(j))]
                gone = (jobs.get(args.remove_job) or {}).get("worktree") or {}
                if not known and gone.get("path") and not os.path.isdir(native_path(gone["path"])):
                    # its tab closed with its last pane, and its checkout is gone: done already
                    print(json.dumps({"removed": args.remove, "already": True}, ensure_ascii=False))
                    return 0
                if not known:
                    return fail("worktree %s is open in no worktree of %s (herdr reuses ids): nothing "
                                "closed or removed" % (args.remove, ("job " + args.remove_job) if args.remove_job
                                                       else "a finished job"))
                # one id, no single job naming it: close that tab only, never a guess at a folder
                rt.worktree_remove(args.remove)
                paths = [native_path(j["worktree"]["path"]) for j in known]
                left = next((p for p in paths if os.path.isdir(p)), paths[0])
            if os.path.isdir(native_path(left)):
                # its tab closed, its checkout still there: not removed (`job archive` removes a
                # finished job's checkout; git may refuse one with changes)
                print(json.dumps({"closed": args.remove, "checkout_left": left}, ensure_ascii=False))
                return 1
            out = {"removed": args.remove}
        else:
            if not args.job:
                return fail("worktree needs <job> (or --remove <id>)")
            info = load_state()["jobs"].get(args.job)
            if info is None:
                return fail("unknown job: %s" % args.job)
            if no_path(args.job, info):
                return fail(no_path(args.job, info))
            if info.get("direct"):
                return fail("job %s changes a folder outside git: no worktree" % args.job)
            if is_answer(info):
                return fail("job %s is an answer: it changes nothing, so it gets no worktree" % args.job)
            if info.get("phase") in SPLIT_PHASES and not (info.get("approved") or info.get("worked")):
                return fail("job %s is %s and its plan was never approved: its worktree comes with the work, "
                            "after the approval" % (args.job, info.get("phase")))
            if info.get("worked_in_main") and not (info.get("worktree") or {}).get("path") \
                    and latest_report(os.path.join(oke_home(), "jobs", args.job), r"-w\d+$"):
                # seen live: a PM made one for a job that worked in place, and the change it reviewed
                # was not there: it sat uncommitted in the user's checkout
                return fail("job %s works in place: its change is in %s, not on a branch. A new worktree would "
                            "hold none of it: go on in place" % (args.job, info.get("path")))
            other = plan_continues(args.job)
            start = None
            if other:  # its own branch oke/<job>, made at the tip of oke/<other>
                start = continue_start(args.job, info, other)
                if start is None:
                    return 1
            # the branch name is fixed: `job clean` and the board look for oke/<job>
            # its tab opens in the PM's workspace: next to the PM's pane, else the caller's
            near = worktree_near(rt, info)
            out = rt.worktree_create(native_path(info["path"]), "oke/" + args.job, args.job,
                                     start=start["commit"] if start else None, near=near)
            with locked():
                state = load_state()
                if args.job in state["jobs"]:  # for --remove once its id is gone
                    for j in state["jobs"].values():  # herdr reuses tab ids after a restart
                        if (j.get("worktree") or {}).get("id") == out["id"]:
                            j["worktree"] = dict(j["worktree"], id=None)  # its folder stays its own
                        if out["id"] in ((j.get("worktree") or {}).get("tabs") or []):
                            j["worktree"]["tabs"] = [t for t in j["worktree"]["tabs"] if t != out["id"]]
                    mine = state["jobs"][args.job]
                    before = mine.get("worktree") or {}
                    same = normalize_path(before.get("path") or "") == normalize_path(out["path"])
                    # every tab OKe opened there (a second `worktree <job>` opens a second): only
                    # these close with the job, never a tab the user opened in the checkout
                    tabs = []
                    for t in ((before.get("tabs") or []) + [before.get("id")] if same else []) + [out["id"]]:
                        if t and t not in tabs:
                            tabs.append(t)
                    mine["worktree"] = {"id": out["id"], "path": out["path"], "tabs": tabs}
                    if start:
                        mine.update(continues=other, start_commit=start["commit"], base=start["base"])
                    save_state(state)
            if start:
                out.update(continues=other, review_base=start["commit"], base=start["base"])
    print(json.dumps(out, ensure_ascii=False))
    return 0


EFFORTS = ("low", "medium", "high", "xhigh", "max")  # `claude --effort`


def launch_args(role, config, home, plugin_dir, resume=None, folder=None, header=None, extra_dirs=()):
    """`header` is the agent's assignment header: its `tools:`, `mcp:` and `plugins:`
    (comma separated) are what the PM switched on for this job."""
    model = (header or {}).get("model") or config["models"].get(role, "opus")
    allowed = [m for m in config.get("allowed_models") or [] if isinstance(m, str)]
    if allowed and model not in allowed:
        model = config["models"].get(role, "opus")  # a header's model outside the list: the role's own
    args = ["--model", model, "--plugin-dir", plugin_dir]
    # Measured: the user's plugins, hooks and MCP servers add about 36k tokens to every
    # child's context. Without a settings file, start as before so the herdr hook stays.
    folder = folder or home
    dirs = [home, config["wiki_path"]] + [d for d in extra_dirs if d not in (home, config["wiki_path"])]
    effort = (config.get("effort") or {}).get(role)
    if effort in EFFORTS:
        args += ["--effort", effort]  # config.json `effort`; a role left out keeps the user's setting
    settings = config.get("lean_launch", True) and write_lean_settings(folder, header_list(header, "plugins"), dirs)
    if not settings:
        for d in dirs:
            args += ["--add-dir", d]
    if settings:
        args += ["--setting-sources", "project,local", "--strict-mcp-config", "--settings", settings]
        tools = ROLE_TOOLS.get(role, ROLE_TOOLS["worker"])
        tools = tools + [t for t in header_list(header, "tools") if t not in tools]
        args += ["--tools", ",".join(tools)]
        known = user_mcp_servers()
        servers = dict((n, known[n]) for n in header_list(header, "mcp") if n in known)
        if servers:
            path = os.path.join(folder, "mcp.json")
            try:
                write_private(path, json.dumps({"mcpServers": servers}, indent=2, ensure_ascii=False))
                args += ["--mcp-config", path]
            except (IOError, OSError):
                pass  # the child starts without them
    if resume:
        args += ["--resume", resume]
    if role == "reviewer":
        # dontAsk denies everything not listed without stopping at a dialog.
        args += ["--permission-mode", "dontAsk", "--allowedTools"] + REVIEWER_TOOLS
        check = reviewer_check((header or {}).get("job"))
        if check:
            args.append("Bash(%s)" % check)  # the plan's Check command, exactly: the reviewer runs it
        args += edit_rules(home) + edit_rules(config["wiki_path"])
    elif config.get("autonomy") == "conservative":
        # Ask for everything except the agent's own OKe files; without this every
        # report and board write would be a dialog.
        args += ["--permission-mode", "manual", "--allowedTools", "Skill"]
        args += edit_rules(home) + edit_rules(config["wiki_path"])
        if role == "pm":
            # shortcut: the PM's coordination commands are allowed wholesale (python
            # included, for oke.py); narrow to exact commands if a PM ever misuses them.
            args += ["Bash(herdr:*)", "Bash(git:*)", "Bash(python3:*)", "Bash(python:*)"]
    elif settings:
        # A lean child does not read the user's bypass acceptance, so bypassPermissions
        # stops at its warning dialog on every start (seen live). dontAsk with the
        # agent's own tools allowed runs the same without it; --allowedTools goes last.
        args += ["--permission-mode", "dontAsk", "--allowedTools"] + tools
    else:
        args += ["--permission-mode", "bypassPermissions"]
    # deny rules beat allow rules and bypass mode; `git diff/log/show --output=<file>` writes a file
    denied = GIT_DENY_RULES + (REVIEWER_DENIED if role == "reviewer" else [])
    if role in ("worker", "reviewer"):
        denied = denied + AGENT_GIT_DENY_RULES
    if role == "worker" and folder and folder != home:
        denied = denied + worker_deny_rules(folder)
    args += ["--disallowedTools"] + denied
    return args


def repo_name(key):
    """Folder and agent-name part for a repository: readable name plus a hash of
    the key, so two repositories called `proj` (or two non-ASCII names) differ."""
    name = os.path.basename(key)
    if name == ".git":
        name = os.path.basename(os.path.dirname(key))
    if name.endswith(".git"):
        name = name[:-4]
    return "%s-%s" % (slug(name, 18), hashlib.sha1(key.encode("utf-8")).hexdigest()[:6])


def set_old_wiki_aside(name):
    """A wiki folder `name` left by an OKe with one PM per repository (its `.oke-repo`
    marker, or no log.md a PM wrote) is moved to `<name>.old-<time>`, unread. Returns
    the new place, or None."""
    path = os.path.join(load_config()["wiki_path"], name)
    if not os.path.isdir(path):
        return None
    if not os.path.exists(os.path.join(path, ".oke-repo")) and (
            os.path.exists(os.path.join(path, "log.md")) or not os.listdir(path)):
        return None
    aside = "%s.old-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    os.rename(path, aside)
    return aside


def wiki_dir(name):
    """The PM's wiki folder (one per PM), made if missing."""
    path = os.path.join(load_config()["wiki_path"], name)
    if not os.path.isdir(path):
        os.makedirs(path)
    return path


def pm_dir(name):
    """A PM's own folder, also its session's working folder."""
    return os.path.join(oke_home(), "pms", name)


PM_NAME = re.compile(r"^[a-z][a-z0-9-]{0,23}$")


def pm_name_problem(name):
    """Why `name` cannot name a PM, or None."""
    if not PM_NAME.match(name or ""):
        return "bad PM name %r: lowercase letters, digits and -, at most 24, starting with a letter" % name
    if name in ("orchestrator", ORCH_NAME) or re.search(r"-(w\d+|rv\d*)$", name):
        return "PM name %r is taken by OKe (the orchestrator, or a worker or reviewer name)" % name
    return None


def under(path, folder):
    path, folder = path.rstrip("/"), folder.rstrip("/")  # a drive root c:/ compares as c:
    return path == folder or path.startswith(folder + "/")


def real_dir(path):
    """`path` normalized with its links resolved, as git resolves a checkout's top, and on
    Windows its 8.3 short names (KNOWLE~1) made long."""
    return normalize_path(long_path(os.path.realpath(os.path.abspath(native_path(path)))))


def long_path(p):
    """On Windows, `p` with the short names of its longest existing part made long
    (Python 3.6's realpath leaves them); elsewhere `p`."""
    if os.name != "nt":
        return p
    head, tail = p, []
    while head and not os.path.exists(head):
        head, part = os.path.split(head)
        if not part:
            return p
        tail.insert(0, part)
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        buf = ctypes.create_unicode_buffer(32768)
        # the final path resolves junctions and links too (Python 3.6's realpath does not)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # no access needed, any sharing, FILE_FLAG_BACKUP_SEMANTICS so a folder opens too
        h = k32.CreateFileW(head, 0, 7, None, 3, 0x02000000, None)
        if h and h != wintypes.HANDLE(-1).value:
            try:
                n = k32.GetFinalPathNameByHandleW(h, buf, 32768, 0)
            finally:
                k32.CloseHandle(h)
            if 0 < n < 32768:
                final = buf.value
                if final.startswith("\\\\?\\UNC\\"):
                    final = "\\\\" + final[8:]
                elif final.startswith("\\\\?\\"):
                    final = final[4:]
                return os.path.join(final, *tail) if tail else final
        n = k32.GetLongPathNameW(head, buf, 32768)
        if 0 < n < 32768:
            head = buf.value
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    return os.path.join(head, *tail) if tail else head


SPLIT_PHASES = ("intake", "planning", "awaiting_approval")  # a job splits only before it works


def pm_job_dir(job):
    """The orchestrator-PM channel of one job: assignment.md and report.md."""
    return os.path.join(oke_home(), "jobs", job, "pm")


def path_facts(path):
    """(git_key, folder, direct) for a job path. git_key is OKe's private lock and git
    key: the git common dir, or `<folder>/.git` for a folder outside git. A file stands
    for its folder. Raises ValueError."""
    p = native_path(path)
    if os.path.isfile(p):
        p = os.path.dirname(os.path.abspath(p))
    key = repo_key(p)
    if os.path.exists(key):
        folder = repo_dir(key)
        # a linked worktree (`git worktree add`) the user named is the job's checkout, on its own branch
        code, top = git_out(p, "rev-parse", "--show-toplevel")
        git_dir = git_out(p, "rev-parse", "--absolute-git-dir")[1]
        if code == 0 and top and git_dir and normalize_path(os.path.realpath(native_path(git_dir))) != key:
            folder = top
        if folder is None:
            raise ValueError("%s is a bare repository (no working folder): give a checkout's folder" % path)
        return key, normalize_path(folder), False
    return key, normalize_path(os.path.dirname(key)), True


def set_job_path(state, name, path, branch_taken=None):
    """Give job `name` its one path (state is not saved): git or direct, one open direct
    job per folder, the PM's places. Returns the job. Raises ValueError; `branch_taken`
    is the advice when branch oke/<name> exists already (default: pick another name)."""
    job = state["jobs"][name]
    key, folder, direct = path_facts(path)
    if changes_now(job):
        problem = path_clash(state, name, folder, direct, branch_taken)
        if problem:
            raise ValueError(problem)
    # the branch the main checkout is on now: `job clean` counts a job's branch merged when this holds it
    base = None if direct else git_out(native_path(folder), "symbolic-ref", "-q", "--short", "HEAD")[1]
    job.update(path=folder, git_key=key, base=base or None)
    if direct:
        job["direct"] = True
    else:
        job.pop("direct", None)
    places = state["pms"][job["pm"]].setdefault("places", [])
    if folder in places:
        places.remove(folder)
    places.insert(0, folder)
    return job


def changes_now(job):
    """A job that may change its path: not an answer, and approved (or past planning) once. A job
    still investigating only reads, so it never clashes with another job's folder or branch; the
    clash is checked when its plan goes to the user (`job phase awaiting_approval`)."""
    if is_answer(job):
        return False
    return not (job.get("phase") in GATE_PHASES and not (job.get("approved") or job.get("worked")))


def holds_path(job):
    """A job whose folder another job may not change too: it may change it now, or its plan is with
    the user (an approval would let it)."""
    return changes_now(job) or job.get("phase") == "awaiting_approval" and not is_answer(job)


def path_clash(state, name, folder, direct, branch_taken=None):
    """Why job `name` cannot change `folder`: another open job changes the same files in place
    (no git, no undo), or branch oke/<name> exists already. None when it can."""
    if direct:
        # a folder inside another's, or holding it, is the same files
        busy = sorted(n for n, j in state["jobs"].items()
                      if n != name and j.get("direct") and j.get("path") and holds_path(j)
                      and j.get("phase") not in DONE_PHASES
                      and (under(folder, j["path"]) or under(j["path"], folder)))
        if busy:
            return ("job %s already changes %s in place (no git, no undo), which overlaps %s: "
                    "finish or archive it first" % (busy[0], state["jobs"][busy[0]]["path"], folder))
        return None
    if call_timed(["git", "-C", native_path(folder), "show-ref", "--verify", "--quiet",
                   "refs/heads/oke/" + name]) == 0:
        return (branch_taken % {"job": name, "checkout": folder} if branch_taken else
                "branch oke/%s already exists in %s (an earlier job): pick another job name" % (name, folder))
    return None


def checkout_busy(state, name):
    """The open job that has changed, or may change, job `name`'s checkout in place, or None.
    It counts from its start (it worked there) until it is done or failed, also back in
    planning or approval after a change request. A job in a worktree of its own never counts, nor one that waits for another itself (queued)."""
    path = normalize_path(state["jobs"][name].get("path") or "")
    if not path:
        return None
    for n, j in sorted(state["jobs"].items()):
        if n == name or j.get("phase") in DONE_PHASES or is_answer(j) or j.get("direct") \
                or normalize_path(j.get("path") or "") != path:
            continue
        if j.get("queued") and j.get("phase") in ("planning", "awaiting_approval"):
            continue  # it waits itself: two jobs back in planning must not wait for each other
        if (j.get("worktree") or {}).get("path"):
            continue
        started = j.get("worked_in_main") or j.get("phase") in ("working", "reviewing")
        if not started or (not j.get("worked_in_main") and plan_worktree(n)):
            continue
        return n
    return None


def pm_fields(pm, job):
    """What a job's PM assignment header needs, as `job new` prints it."""
    return {"pm_agent": pm, "pm_dir": pm_dir(pm).replace("\\", "/"),
            "pm_job_dir": pm_job_dir(job).replace("\\", "/"),
            "wiki": wiki_dir(pm).replace("\\", "/"),
            "shared_wiki": shared_wiki().replace("\\", "/")}


def no_path(name, info):
    """The refusal for a job that has no path yet, else None."""
    if info.get("path") and info.get("git_key"):
        return None
    return ("job %s has no path yet: its PM sets it while planning (`$OKE job path %s <path>`)" % (name, name))


def fs_roots():
    """The file system's roots: `/`, or on Windows every drive that exists. A PM's session
    reads all of them (it finds each job's path itself); writes stay with the guard."""
    if os.name != "nt":
        return ["/"]
    return [d + ":/" for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(d + ":/")]


def write_areas(state, role, pm, job=None):
    """Where an agent's Edit and Write may land in its jobs: [{"path", "direct"}]. A git
    job: its worktree, else its main checkout. A direct job: its folder."""
    names = [n for n, j in state["jobs"].items() if pm_owns(j, pm)] if role == "pm" else [job]
    out = []
    for n in names:
        j = state["jobs"].get(n) or {}
        if j.get("phase") in DONE_PHASES or not j.get("path") or is_answer(j) or j.get("held"):
            continue  # an answer changes nothing, a held job is not worked on: no write area
        if j.get("phase") in SPLIT_PHASES and not (j.get("approved") or j.get("worked")):
            continue  # nothing changes before the user approved the plan: investigating only reads
        if j.get("direct"):
            out.append({"path": j["path"], "direct": True})
        else:
            out.append({"path": normalize_path((j.get("worktree") or {}).get("path") or j["path"]), "direct": False})
    return out


def memory_dir(cwd):
    """The Claude Code memory folder of a session started in `cwd`."""
    folder = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(native_path(cwd)))
    return os.path.join(os.path.abspath(native_path(claude_config_dir())), "projects", folder, "memory")


def memory_dirs(cwd):
    """Every memory folder a session in `cwd` may use: the one named after `cwd`, and, in
    git, the one Claude Code shares across a repository's worktrees and subfolders, named
    after the main checkout's root (the folder that holds the git common dir)."""
    out = [memory_dir(cwd)]
    code, common = git_out(native_path(cwd), "rev-parse", "--git-common-dir")
    if code == 0 and common:
        common = os.path.normpath(os.path.join(native_path(cwd), native_path(common)))
        if os.path.basename(common) == ".git":  # a bare repository has no main checkout
            main = memory_dir(os.path.dirname(common))
            if main not in out:
                out.append(main)
    return out


def agent_cwd(me):
    folder = agent_folder(*me)
    return (read_header(os.path.join(folder, "assignment.md")) or {}).get("cwd") if folder else None


# files under $OKE_HOME only OKe writes, also inside a folder an agent may write: the interview,
# the peer talk, a PM's children and every agent's launch settings
GATE_FILE = re.compile(r"^(interview\.json|peers\.(json|md)|intake\.md|children\.json|(lean-|bg-)?settings\.json|"
                       r"mcp\.json)$")


def home_areas(state, me):
    """The folders under $OKE_HOME agent `me` may Edit or Write: its own folder, a PM's
    open jobs' folders (not held ones), and tmp/. Never state.json, config.json, another PM's folder,
    automations/ or the wikis."""
    role, name, pm, record = me
    out = [agent_folder(role, name, pm, record), os.path.join(oke_home(), "tmp")]
    if role == "pm":
        out += [os.path.join(oke_home(), "jobs", n) for n in open_jobs(state, pm)]  # not held ones
    return [real_dir(d) for d in out if d]


def next_step(me):
    """What an agent does about a write it may not make."""
    # seen live: a PM refused an Edit rewrote the file with a script and committed it itself
    return {"pm": "A PM never changes a repository itself, by any tool (no Bash, script or git commit either): "
                  "while the job plans, write its plan.md and report done; a worker makes the change once the "
                  "user approved it. If the job must change another folder: while it plans, set its path with "
                  "`$OKE job path`, or split a new job for that folder with `$OKE job split`; once it works, "
                  "report a question for it.",
            "worker": "If the job needs it changed, report a question to your PM.",
            "reviewer": "Reviewers change nothing: name it in your review."}.get(me[0], "")


def may_write(state, me):
    """The agent's write areas, for a refusal."""
    cwd = agent_cwd(me)
    places = [d.replace("\\", "/") for d in home_areas(state, me)]
    if cwd:
        places += [m.replace("\\", "/") for m in memory_dirs(cwd)]
    places += [a["path"] for a in write_areas(state, me[0], me[2], me[3].get("job"))]
    return ", ".join(places)


def write_problem(state, me, target):
    """Why the agent `me` may not Edit or Write `target`, or None. Every check uses the
    path with links and short names resolved, so neither leads past it."""
    role, name, pm, record = me
    raw = normalize_path(os.path.abspath(native_path(target)))
    p = real_dir(target)
    wikis = real_dir(load_config()["wiki_path"])
    if under(p, wikis) or under(raw, wikis):
        return "%s is in a wiki: change wiki pages with `$OKE wiki` (read it, then write it --from a file)" % target
    home = real_dir(oke_home())
    if under(p, home) or under(raw, home):
        if not any(under(p, d) for d in home_areas(state, me)):
            return ("%s is OKe's own file, not this agent's to write. It may write in: %s. %s"
                    % (target, may_write(state, me), next_step(me)))
        if GATE_FILE.match(os.path.basename(p)):
            return ("%s is written only by OKe (`oke` commands keep it): leave it. %s"
                    % (target, next_step(me)))
        return None
    cwd = agent_cwd(me)
    if cwd and any(under(p, real_dir(m)) for m in memory_dirs(cwd)):
        return None
    # allowed when any area allows it; else the most specific area's reason
    areas = sorted((a for a in write_areas(state, role, pm, record.get("job"))
                    if under(raw, a["path"]) or under(p, real_dir(a["path"]))), key=lambda a: -len(a["path"]))
    reasons = [area_problem(p, target, a) for a in areas]
    if areas:
        return None if None in reasons else reasons[0]
    return ("%s is outside what this agent may write. It may write in: %s. %s"
            % (target, may_write(state, me), next_step(me)))


def area_problem(p, target, area):
    """Why `target` (resolved: `p`) under `area` is not that job's to write, or None."""
    top = real_dir(area["path"])
    if not under(p, top):
        return ("%s leads outside the job's folder %s (a link to %s): not this job's to change; change it "
                "as its own job at %s" % (target, area["path"], p, p))
    if not area["direct"]:
        return None
    folder = os.path.dirname(p)
    while folder != top and under(folder, top):  # the resolved parents: a junction cannot skip one
        if os.path.exists(os.path.join(native_path(folder), ".git")):
            return ("%s is inside the git repository %s, which is not this job's folder %s: change it as "
                    "its own job at %s" % (target, folder, area["path"], folder))
        folder = os.path.dirname(folder)
    return None


def write_pm_assignment(state, name):
    """The PM's standing assignment, which OKe keeps: who it is and its wiki."""
    folder = pm_dir(name)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, "assignment.md")
    old = (read_header(path) or {}).get("seq")
    lines = [u"agent: %s" % name, u"role: pm", u"parent: orchestrator",
             u"cwd: %s" % folder.replace("\\", "/"),
             u"wiki: %s" % wiki_dir(name).replace("\\", "/"),
             u"shared_wiki: %s" % shared_wiki().replace("\\", "/"),
             u"seq: %d" % ((old + 1) if isinstance(old, int) else 1), u"---", u"## Goal",
             u"You are PM %s. Each job has one path, which you find while planning (the paths of your" % name,
             u"jobs so far are your places: `$OKE pm list`). Each job has its own assignment at",
             u"$OKE_HOME/jobs/<job>/pm/assignment.md and its own report at $OKE_HOME/jobs/<job>/pm/report.md.",
             u'New instructions arrive as messages that start with "OKe inbox:".']
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    replace_file(path + ".tmp", path)
    return path


def pm_alive(state, name):
    record = (state["pms"].get(name) or {}).get("pm") or {}
    try:
        return bool(record.get("agent") and live_agent(record, list_agents()))
    except HerdrError:
        return False


def stop_pm(state, name):
    """Close a PM's session (best effort). Returns its pane when it may still run (the runtime
    did not answer or did not close it), else None."""
    record = (state["pms"].get(name) or {}).get("pm") or {}
    if not record.get("pane") or not record.get("agent"):
        return None
    try:
        if not live_agent(record, list_agents()):
            return None
    except HerdrError:
        return record["pane"]  # the runtime did not say: it may still run
    try:
        runtime().close(record["pane"])
    except HerdrError as e:
        if e.code == "herdr_unavailable":
            raise
        return record["pane"]
    return None


def cancel_for_pm(name, jobs):
    """Cancel `jobs` of PM `name` (the user confirmed). Returns ([the jobs that could not be],
    [panes of the cancelled jobs the runtime did not close])."""
    refused, panes = [], []
    for job in jobs:
        out = io.StringIO()
        old, sys.stderr = sys.stderr, out
        try:
            with locked():
                code = job_locked(argparse.Namespace(action="cancel", slug=job))
        finally:
            sys.stderr = old
        if code:
            refused.append("%s (%s)" % (job, out.getvalue().strip()))
            continue
        try:
            _, left, kept = close_children(job, name)
            panes.extend(left + kept)
        except Exception:  # noqa: BLE001 - an outage: the cancel stands, the panes are named
            panes.append("the panes of %s" % job)
        drop_job_mail(job, name)
    return refused, panes


def cancel_problem(state, job):
    """Why `job cancel` refuses `job`, or None."""
    info = state["jobs"][job]
    if info.get("phase") == "done":
        return "job %s is done: nothing to cancel" % job
    return None


def move_folders(pairs):
    """Rename each (old, new) folder; an `old` already gone was moved by an earlier try.
    All or nothing: on a failure the ones moved here go back, and OSError names the folder."""
    done = []
    try:
        for old, new in pairs:
            if not os.path.isdir(old):
                continue
            if os.path.isdir(new) and not os.listdir(new):
                os.rmdir(new)
            if os.path.exists(new):
                raise OSError("%s exists already" % new.replace("\\", "/"))
            if not os.path.isdir(os.path.dirname(new)):
                os.makedirs(os.path.dirname(new))
            os.rename(old, new)
            done.append((old, new))
    except OSError as e:
        failed = old
        for back, moved in reversed(done):
            try:
                os.rename(moved, back)
            except OSError:
                pass
        raise OSError("could not move %s: %s" % (failed.replace("\\", "/"), e))


def pm_jobs(state, name):
    """Open and held jobs of PM `name`."""
    return sorted(n for n, j in state["jobs"].items() if pm_owns(j, name) and j.get("phase") not in DONE_PHASES)


def cmd_pm(args):
    if args.action == "list":
        state = load_state()
        want = real_dir(args.path) if args.path else None  # resolved, as places are
        out, best = [], (0, None)
        for name in sorted(state["pms"]):
            places = state["pms"][name].get("places") or []
            entry = {"name": name, "places": places, "alive": pm_alive(state, name),
                     "open_jobs": sorted(open_jobs(state, name)), "held_jobs": held_jobs(state, name),
                     "pm_dir": pm_dir(name).replace("\\", "/")}
            for place in places if want else []:
                if under(want, place) and len(place) > best[0]:
                    best = (len(place), name)
            out.append(entry)
        if want:  # the PM whose places hold the path the user said, most specific first
            fits = [e["name"] for e in out if any(under(want, p) for p in e["places"])]
            for entry in out:
                entry["recommended"] = entry["name"] == best[1]
                # the only PM that worked there: the orchestrator gives it the job without asking
                entry["only_fit"] = fits == [entry["name"]]
        print(json.dumps(out, ensure_ascii=False))
        return 0
    with locked():
        state = load_state()
        if args.action == "add":
            problem = pm_name_problem(args.name)
            if problem:
                return fail(problem)
            if args.name in state["pms"]:
                return fail("PM %s exists already" % args.name)
            try:
                aside = set_old_wiki_aside(args.name)
            except OSError as e:
                return fail("an old wiki named %s is in the way and could not be moved aside: %s. Close what "
                            "holds it and run this again" % (args.name, e))
            state["pms"][args.name] = {"pm": {}, "places": []}
            save_state(state)
            write_pm_assignment(state, args.name)
            out = {"name": args.name, "pm_dir": pm_dir(args.name).replace("\\", "/"),
                   "wiki": wiki_dir(args.name).replace("\\", "/")}
            if aside:
                out["old_wiki"] = aside.replace("\\", "/")  # an older OKe's wiki of this name, set aside
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.name not in state["pms"]:
            return fail("no PM %s" % args.name)
        if args.action == "rename":
            problem = pm_name_problem(args.new)
            if problem:
                return fail(problem)
            # a folder of the new name left by an earlier try is fine while the old one is gone
            if args.new in state["pms"] or (os.path.exists(pm_dir(args.new)) and os.path.exists(pm_dir(args.name))):
                return fail("PM %s exists already" % args.new)
            busy = pm_jobs(state, args.name)
            if busy:
                return fail("PM %s has open or held jobs: %s. Rename it when they are done or cancelled"
                            % (args.name, ", ".join(busy)))
            wikis = load_config()["wiki_path"]
            try:
                aside = set_old_wiki_aside(args.new)
            except OSError as e:
                return fail("an old wiki named %s is in the way and could not be moved aside: %s. Close what "
                            "holds it and run this again" % (args.new, e))
            if os.path.exists(os.path.join(wikis, args.new)) and os.path.exists(os.path.join(wikis, args.name)) \
                    and os.listdir(os.path.join(wikis, args.new)):
                return fail("a wiki named %s exists already" % args.new)
            left = stop_pm(state, args.name)
            try:
                move_folders([(pm_dir(args.name), pm_dir(args.new)), (inbox_dir(args.name), inbox_dir(args.new)),
                              (os.path.join(wikis, args.name), os.path.join(wikis, args.new))])
            except OSError as e:
                return fail("PM %s was not renamed, nothing changed: %s. Close what holds it and run this "
                            "again" % (args.name, e))
            entry = state["pms"].pop(args.name)
            entry["pm"] = {}  # a new name starts a new session
            state["pms"][args.new] = entry
            for j in state["jobs"].values():
                if j.get("pm") == args.name:
                    j["pm"] = args.new
            save_state(state)
            write_pm_assignment(state, args.new)
            out = {"name": args.new, "pm_dir": pm_dir(args.new).replace("\\", "/")}
            if aside:
                out["old_wiki"] = aside.replace("\\", "/")
            if left:
                out["not_closed"] = [left]  # the old session may still run: the user closes it
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.action != "remove":
            return fail("unknown action")
        busy = pm_jobs(state, args.name)
        if busy and not args.cancel:
            return fail("PM %s has open or held jobs: %s. Ask the user; with their yes, run this again "
                        "with --cancel (cancels them)" % (args.name, ", ".join(busy)))
        # all or nothing: a job that cannot be cancelled stops the remove before any cancel
        refused = [p for p in (cancel_problem(state, j) for j in busy) if p]
        if refused:
            return fail("cannot cancel every job of PM %s, so nothing was cancelled or removed: %s"
                        % (args.name, "; ".join(refused)))
    # cancels run outside this lock (they take it themselves)
    refused, panes = cancel_for_pm(args.name, busy)
    if refused:
        return fail("could not cancel: %s. Nothing was removed; jobs cancelled so far stay cancelled "
                    "(`$OKE pm remove` lists them under `archive` once it succeeds)%s"
                    % ("; ".join(refused), "; not closed: " + ", ".join(panes) if panes else ""))
    with locked():
        state = load_state()
        new = sorted(set(pm_jobs(state, args.name)) - set(busy))
        if new:  # the PM made them while its jobs were cancelled (a split)
            return fail("PM %s got new jobs meanwhile: %s. Nothing was removed; jobs cancelled so far stay "
                        "cancelled. Ask the user again, then run this again" % (args.name, ", ".join(new)))
        left = stop_pm(state, args.name)
        if left:
            panes.append(left)
        # a later PM of this name starts clean and gets none of this one's mail; the
        # folders move first, so a failed move leaves the PM as it was (run it again)
        gone = pm_dir(args.name) + ".removed-" + time.strftime("%Y%m%d-%H%M%S")
        try:
            wiki_old = os.path.join(load_config()["wiki_path"], args.name)
            move_folders([(pm_dir(args.name), gone), (inbox_dir(args.name), os.path.join(gone, "inbox")),
                          (wiki_old, wiki_old + gone[len(pm_dir(args.name)):])])  # <name>.removed-<time>
        except OSError as e:
            return fail("PM %s was not removed (its cancelled jobs stay cancelled): %s. Close what holds "
                        "it and run this again; it lists them under `archive` once it succeeds" % (args.name, e))
        # every job of this PM left unarchived as failed: this run's cancels and an earlier,
        # failed run's alike, so none is left behind
        archive = sorted(j for j, i in state["jobs"].items()
                         if i.get("pm") == args.name and i.get("phase") == "failed")
        state["pms"].pop(args.name, None)
        save_state(state)
    out = {"removed": args.name, "cancelled": busy, "archive": archive}
    if panes:
        out["not_closed"] = panes  # the runtime did not close them: the user closes them
    print(json.dumps(out))
    return 0


def cmd_path_check(args):
    """May the agent in `pane` Edit or Write `path`? See write_problem."""
    # the mod asks only for a PM, worker or reviewer: whatever goes wrong refuses
    try:
        state = load_state()
        me = whoami(state, args.pane, args.session)[0]
        if not me or me[0] not in ("pm", "worker", "reviewer"):
            problem = cannot_check("pane %s is no OKe PM, worker or reviewer OKe knows" % args.pane)
        elif me[2] not in state["pms"]:
            problem = cannot_check("PM %s is not in state.json" % me[2])
        else:
            problem = write_problem(state, me, args.path)
    except Exception as e:  # noqa: BLE001 - refuse, never allow by accident
        problem = cannot_check("%s: %s" % (type(e).__name__, e))
    print(json.dumps({"allow": problem is None, "reason": problem}, ensure_ascii=False))
    return 0


def cannot_check(reason):
    return ("OKe could not check this write (%s): try again; if it keeps failing, report a question"
            % reason)


def children_path(key):
    return os.path.join(pm_dir(key), "children.json") if key else os.path.join(oke_home(), "pms", ".none")


def read_children(key):
    """{agent: record}. Only spawn writes this file, but a PM once rewrote it as a list of records."""
    data = read_json(children_path(key), {}) if key else {}
    if isinstance(data, list):
        data = dict((r["agent"], r) for r in data if isinstance(r, dict) and r.get("agent"))
    return data if isinstance(data, dict) else {}


def cmd_spawn(args):
    path = os.path.abspath(native_path(args.assignment)).replace("\\", "/")
    header = read_header(path)
    if header is None:
        return fail("cannot read assignment header: %s" % path)
    for field in ("agent", "role", "cwd", "seq"):
        if field not in header:
            return fail("assignment is missing %r: %s" % (field, path))
    agent, role, cwd = header["agent"], header["role"], native_path(header["cwd"])
    if not AGENT_NAME.match(agent):
        return fail("bad agent name %r: must match %s" % (agent, AGENT_NAME.pattern))
    if role not in ("pm", "worker", "reviewer"):
        return fail("bad role %r" % role)
    config = load_config()

    state = load_state()
    git_key = None
    if role == "pm":
        if "job" in header:
            # a pre-slice-3 PM folder held one job's instruction here
            return fail("%s is an old per-job PM assignment; rewrite it as the standing assignment" % path)
        if agent not in state["pms"]:
            return fail("no PM %s: `$OKE pm add %s` first" % (agent, agent))
        key = agent
    else:
        job = state["jobs"].get(header.get("job"))
        if job is None:
            return fail("unknown job %r in assignment" % header.get("job"))
        if job.get("held"):
            return fail("job %s is on hold: start none of its agents" % header["job"])
        if job["phase"] not in ("working", "reviewing"):
            return fail("plan not approved: job %s is in phase %s" % (header["job"], job["phase"]))
        # a small job has no worker pane and a small or normal one no reviewer pane: their PM calls a
        # subagent (seen live: a PM spawned both for a one-line typo, and the job took half an hour)
        size = job.get("size")
        if role == "worker" and size == "small" or role == "reviewer" and size in ("small", "normal"):
            return fail("job %s is size %s: no %s pane. Call the Agent tool instead (%s), as the PM skill's "
                        "Job size says; if the job is bigger than planned, `$OKE job size %s %s` first"
                        % (header["job"], size, role,
                           "subagent_type: general-purpose, the work subagent" if role == "worker"
                           else "subagent_type: oke:reviewer, prompt `Review: %s`" % path,
                           header["job"], "normal" if size == "small" and role == "worker" else "large"))
        over = role == "reviewer" and over_rounds(header["job"], job, config, int(header["seq"]))
        if over:
            return fail(over)
        key, git_key = job.get("pm"), job.get("git_key")
        if not key:
            return fail("job %s has no PM" % header["job"])
        if no_path(header["job"], job):
            return fail(no_path(header["job"], job))

    if any(a.get("name") == agent for a in list_agents()):
        return fail("agent name in use: %s" % agent)

    # A report left by an earlier run would satisfy the first `oke wait` at once.
    stale = os.path.join(os.path.dirname(path), "report.md")
    if os.path.exists(stale):
        os.remove(stale)

    pane = args.pane
    if not pane:
        pane = runtime().split(args.split_from, cwd)

    record = {"agent": agent, "pane": pane, "session": None,
              "seq": header["seq"], "role": role, "job": header.get("job")}

    def save_record():
        """Save the record; False when its job went on hold or was cancelled meanwhile:
        that close_children may have run before this record existed."""
        with locked():
            current = load_state()
            if role == "pm":
                if key not in current["pms"]:
                    return False  # removed meanwhile
                current["pms"][key]["pm"] = record
                save_state(current)
                return True
            children = read_children(key)
            children[agent] = record
            write_json_atomic(children_path(key), children)
            now = current["jobs"].get(record["job"]) or {}
            return not now.get("held") and now.get("phase") in ("working", "reviewing")

    def gone_pm(place):
        """The PM was removed while it started: close its new pane (best effort)."""
        try:
            runtime().close(place)
        except HerdrError:
            return fail("PM %s was removed while it started; close pane %s" % (agent, place))
        return fail("PM %s was removed while it started: closed it" % agent)

    def stopped():
        close_children(record["job"], key)
        return fail("job %s went on hold or was cancelled while %s started: closed it"
                    % (record["job"], agent))

    def trusted_folder():
        """The trust dialog is answered only for a PM's own folder, or a child's job's
        folder (its checkout or worktree), and only when the pane really sits in it."""
        try:
            if role == "pm":
                if real_dir(cwd) != real_dir(pm_dir(key)):
                    return False
                return not args.pane or real_dir(runtime().place_cwd(pane)) == real_dir(pm_dir(key))
            if repo_key(cwd) != git_key:
                return False
            if args.pane:
                return repo_key(runtime().place_cwd(pane)) == git_key
        except (ValueError, HerdrError, TypeError):
            return False
        return True

    cli_args = agent_command(role, config, oke_home(), plugin_root(), os.path.dirname(path), args.resume)
    try:
        prompt = FIRST_PROMPT.format(role=role, path=path)
        held = held_jobs(state, key) if role == "pm" else []
        if held:  # a fresh PM never saw the hold notices of an earlier one
            prompt += (" The user put these jobs on hold: %s. Do not work on them until a message "
                       "says one is back." % ", ".join(held))
        info = runtime().start(agent, pane, cli_args, prompt, trusted_folder, save_record)
    except DialogError as e:
        # The record stays (the user may answer the dialog); a revive closes the old
        # pane only when it knows this terminal.
        record["terminal"] = runtime().place_id(pane)
        if not save_record():
            return stopped() if role != "pm" else gone_pm(pane)
        return fail("agent %s is stopped at a dialog in pane %s:\n%s" % (agent, pane, e))
    except HerdrError as e:
        if e.code == "herdr_unavailable":
            raise
        return fail("spawn of %s failed in pane %s: %s" % (agent, pane, e))
    record["pane"] = info.get("pane_id", pane)
    record["session"] = session_of(info)
    record["terminal"] = runtime().place_id(record["pane"])  # lets a revive close this pane safely
    if not save_record():
        if role == "pm":
            return gone_pm(record["pane"])
        return stopped()
    print(json.dumps({"agent": agent, "pane": record["pane"], "session": record["session"]}))
    return 0


# ---------------------------------------------------------------- wait

FINAL_TYPES = ("done", "question", "blocked", "failed")
REPORT_TYPES = FINAL_TYPES + ("waiting",)
IDLE_CONFIRMATIONS = 3
BLOCKED_GRACE = 10
HERDR_RETRIES = 30  # consecutive herdr_unavailable polls (about a minute) before a wait gives up  # seconds


def check_once(agent, report, seq):
    """One look at a child. Returns a result line, None to keep waiting, or a
    '?'-prefixed provisional verdict that only counts once the agent stays idle."""
    job_dir = os.path.dirname(os.path.dirname(report))
    job = load_state()["jobs"].get(os.path.basename(job_dir), {})
    archived = not job and (normalize_path(os.path.dirname(job_dir))
                            == normalize_path(os.path.join(oke_home(), "jobs")))
    if archived or job.get("cancelled"):
        return "cancelled"  # the user gave the job up: nothing about its children matters
    header = read_header(report)
    current = header is not None and header.get("seq") == seq
    look = None
    if not (current and header.get("type") in FINAL_TYPES):
        look = look_at(agent, os.path.dirname(report))
        if look and look.startswith("blocked"):
            # a report written while we looked beats the blocked read before it (check_pm_once)
            header = read_header(report)
            current = header is not None and header.get("seq") == seq
    if current and header.get("type") in FINAL_TYPES:
        return "report %s" % header["type"]
    if look != "idle":
        return look
    if current and header.get("type") == "waiting":
        return None
    return "?" + (report_problem(report, header) or "idle_no_report")


_sessions = {}


def remember_session(agent, info):
    """Record a child's session id when the runtime shows a new one (it can appear only
    after spawn, or change), so a revive resumes the session it really has."""
    session = session_of(info)
    if not session or _sessions.get(agent) == session:
        return
    found = find_target(load_state(), agent)
    if not found or found[0] not in ("worker", "reviewer"):
        return  # no record yet (spawn still starting): look again next time
    if found[3].get("session") != session:
        update_record(found[0], found[2], found[1], {"session": session})
    _sessions[agent] = session


def look_at(agent, folder):
    """herdr's view of an agent: 'gone', 'blocked\\n<screen>', 'idle' when it has
    nothing to do, '?deliver' when idle with mail, or None while it works."""
    try:
        info = runtime().agent(agent)
    except HerdrError as e:
        if e.code not in ("agent_not_found", "pane_not_found"):
            raise
        try:
            found = find_target(load_state(), agent)
            info = live_agent(found[3], list_agents()) if found else None
        except HerdrError:
            info = None  # the name lookup already said gone; the confirmations decide
        if not info:
            return "gone"
        # the runtime lost its name but its session still runs: judge that agent
        lost = True
    else:
        lost = False
    remember_session(agent, info)
    status = info.get("agent_status")
    if status == "blocked":
        try:
            return "blocked\n" + runtime().screen(agent)
        except HerdrError as e:
            if e.code in ("agent_not_found", "pane_not_found"):
                return "blocked\n(screen unreadable: open its pane)" if lost else "gone"
            raise
    if status not in ("idle", "done"):
        return None
    if retry_pending(os.path.join(folder, "api-retry.json")):
        return None  # its mod resubmits the turn after an API error
    if inbox_messages(agent):
        return "?deliver"  # idle with mail: deliver it, never call that "no report"
    return "idle"


def report_problem(report, header):
    """Why an existing report cannot be read, or None (also when there is none)."""
    if not os.path.exists(report):
        return None
    if header is None:
        return "bad_report no header (expected key: value lines, then ---)"
    if "type" not in header or "seq" not in header:
        return "bad_report header needs type and seq"
    if header["type"] not in REPORT_TYPES:
        return "bad_report unknown type %r" % header["type"]
    if not isinstance(header["seq"], int):
        return "bad_report seq is not a number"
    return None


def report_body(path):
    """The text below a report's first `---` line, or ""."""
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except (IOError, OSError, UnicodeDecodeError):
        return ""
    strip = [l.strip() for l in lines]
    return "\n".join(lines[strip.index("---") + 1:]) if "---" in strip else ""


def text_section(text, name):
    """The body of a `## <name>` section of a markdown text (to the next `## `), or None."""
    m = re.search(r"^## " + re.escape(name) + r"[^\n]*\n?(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else None


QUESTION_FORM = ("write each question as these lines: `job: <the user's own words for the job, short>` / "
                 "`decide: <what the user decides, one sentence>` / `options:` / then 2 to 4 lines "
                 "`- <option>: <what happens if the user picks it>`, in the user's language (`decide:` and each "
                 "option at most 200 characters; `(Recommended)` after the option you advise). The one exception: a "
                 "Questions section that starts with `no-change:` (the question to end a job with no change)")
# a line's lead-in a PM may add: a list mark (`-`, `*`, `1.`, `1)`), then bold or backticks
LEAD = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:\*\*|__|`)?")
KEY_LINE = re.compile(r"^(job|decide|options|asks)(?:\*\*|__|`)?\s*:(?:\*\*|__|`)?\s*(.*)$", re.I)
OPTION_LINE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+?)\s*(?:\*\*|`)?\s*:\s+(\S.*)$")


def question_key(line):
    """(key, value) of a `job:`, `decide:`, `options:` or `asks:` line, however it is marked up, or None."""
    m = KEY_LINE.match(LEAD.sub("", line, count=1))
    return (m.group(1).lower(), m.group(2).strip().strip("*`").strip()) if m else None


def parse_questions(text):
    """The questions of a `## Questions` section as [{"job", "decide", "options": [(option, effect)],
    "asks"}]; each starts at a `job:` line. `asks:` (one of QUESTION_ASKS: review_cap) names a
    question only the user answers, even for a job on `job auto`. Options are the list lines after its `options:` line only: a
    bullet of context elsewhere is not one."""
    out = []
    listing = False
    for line in (text or "").splitlines():
        key = question_key(line)
        if key:
            listing = key[0] == "options"
        if key and key[0] == "job":
            out.append({"job": key[1], "decide": "", "options": [], "asks": None})
        elif not out:
            continue
        elif key and key[0] == "decide":
            out[-1]["decide"] = key[1]
        elif key and key[0] == "asks":
            out[-1]["asks"] = key[1].lower()
        elif key:
            continue  # `options:`
        elif listing and OPTION_LINE.match(line):
            option, effect = OPTION_LINE.match(line).groups()
            out[-1]["options"].append((option.strip("*` "), effect.strip()))
    return out


def no_change_question(text):
    """A Questions section that asks to end the job with no change (`no-change:` first)."""
    return LEAD.sub("", (text or "").strip(), count=1).lower().startswith("no-change")


QUESTION_ASKS = ("review_cap",)  # `asks:` values: questions `job auto` never answers
QUESTION_CHARS = 200  # a `decide:` line, and each option with what happens, fit in a popup
RECOMMENDED = re.compile(r"\(recommended\)", re.I)
# what is not prose when the language of a text is judged: code, paths, file names, identifiers
NOT_PROSE = re.compile(r"`[^`]*`|\S*[\\/._:](?=[^\s.,:;!?)\]'\"])\S*|\S*\d\S*|\b[a-z]+[A-Z]\w*")
# (a word that only ends in `.` or `:` is prose: `합니다.`, `옵션:`)


def is_hangul(c):
    return u"가" <= c <= u"힣" or u"ᄀ" <= c <= u"ᇿ" or u"㄰" <= c <= u"㆏"


KOREAN_QUESTION = 0.3  # a question is in Korean when this part of its words hold Hangul


def hangul_share(text):
    """The part of a text's words (its prose: code and paths left out) that hold Hangul, or None when
    it has no words. A word is counted once: `commit합니다` is a Hangul word."""
    words = [w for w in NOT_PROSE.sub(" ", text or "").split() if any(c.isalpha() for c in w)]
    if not words:
        return None
    return len([w for w in words if any(is_hangul(c) for c in w)]) / float(len(words))


def recommended_picks(job):
    """The option marked `(Recommended)` of each question of a job's PM report, when every question has
    exactly one; else None. A job the user set to `job auto` takes them without asking."""
    text = text_section(report_body(os.path.join(pm_job_dir(job), "report.md")), "Questions")
    if no_change_question(text):
        return None
    picks = []
    for q in parse_questions(text):
        if q["asks"]:  # the user's own files, or a review past its cap: never answered for the user
            return None
        marked = [o for o, _ in q["options"] if RECOMMENDED.search(o)]
        if len(marked) != 1:
            return None
        picks.append(marked[0])
    return picks or None


def question_problem(report, words=None):
    """Why a PM's `question` report does not ask the user in the required form, or None. A
    Questions section that starts with `no-change:` asks whether to end the job with no change:
    the orchestrator words that one itself. `words`: the user's words for the job; when they are
    mostly Hangul, each question must be too."""
    text = text_section(report_body(report), "Questions")
    if no_change_question(text):
        return None
    korean = (hangul_share(words) or 0) > 0.5
    questions = parse_questions(text)
    if not questions:
        return "bad_report its Questions section holds no question: %s" % QUESTION_FORM
    for n, q in enumerate(questions, 1):
        missing = [what for what, ok in (("the user's words after `job:`", q["job"]),
                                         ("a `decide:` line", q["decide"]),
                                         ("2 or more options", len(q["options"]) >= 2)) if not ok]
        if missing:
            return "bad_report question %d lacks %s: %s" % (n, " and ".join(missing), QUESTION_FORM)
        if q["asks"] is not None and q["asks"] not in QUESTION_ASKS:
            return "bad_report question %d: `asks:` is %s, not %r" % (n, " or ".join(QUESTION_ASKS), q["asks"])
        if len(q["options"]) > 4:
            return "bad_report question %d has more than 4 options (the user picks from at most 4): %s" % (
                n, QUESTION_FORM)
        if len(q["decide"]) > QUESTION_CHARS:
            return ("bad_report question %d: its `decide:` line has %d characters; say it in at most %d"
                    % (n, len(q["decide"]), QUESTION_CHARS))
        long_ = [o for o, e in q["options"] if len(o) + len(e) > QUESTION_CHARS]
        if long_:
            return ("bad_report question %d: option %r and what happens with it are longer than %d characters: "
                    "say it shorter" % (n, long_[0][:40], QUESTION_CHARS))
        options = " ".join("%s %s" % (RECOMMENDED.sub("", o), e) for o, e in q["options"])  # the mark is frame
        if korean and any((hangul_share(t) or 0) < KOREAN_QUESTION for t in (q["decide"], options)):
            return ("bad_report question %d is not in the user's language: the user wrote in Korean, so write "
                    "its `decide:` line and its options in Korean" % n)
    return None


def pm_question_problem(job):
    return question_problem(os.path.join(pm_job_dir(job), "report.md"),
                            users_words(os.path.join(oke_home(), "jobs", job)))


# what a PM's `waiting` report may wait on (`on:`), besides one of the job's own agents (<job>-w1)
WAIT_FORMS = re.compile(r"^(?:(?:planner|work|review|research|explore) subagent|peer answers?"
                        r"|job [a-z][a-z0-9-]*)(?![a-z0-9-])")
WAIT_HINT = ("`on:` names what the job waits for: one of its agents (<job>-w1, <job>-rv), `planner`, `work`, "
             "`review`, `research` or `explore subagent <id>`, `peer answers` or "
             "`job <other job>`. A decision from the user is a `question` report, never `waiting`")
STUCK_GRACE = 60  # seconds a wait on something finished must last before the PM counts as stuck


def stuck_path():
    """When each job's wait was first seen stuck: kept on disk, so a restarted `oke wait` does not
    start the grace again."""
    return os.path.join(oke_home(), "waits", "stuck.json")


def wait_target(header):
    return (header.get("on") or "").strip().strip("`").strip().lower()


def wait_child(job, on):
    """The agent of job `job` a `waiting` report's `on:` names, or None."""
    m = re.match(re.escape(job) + r"-[a-z0-9]+(?:-[a-z0-9]+)*(?![a-z0-9-])", on)
    return m.group(0) if m else None


def waiting_problem(job, header):
    """Why a PM's `waiting` report for `job` does not say what it waits on, or None."""
    on = wait_target(header)
    if not on:
        return "bad_report it is waiting with no `on:`. %s" % WAIT_HINT
    if WAIT_FORMS.match(on) or wait_child(job, on):
        return None
    return "bad_report it is waiting on %r, which is none of these. %s" % (header.get("on"), WAIT_HINT)


def stuck_reason(state, key, job, header):
    """What a PM's `waiting` report for `job` waits on that will not come (one of the job's agents
    that finished or died, peer answers nobody owes, a job that closed), or None. A subagent cannot
    be seen from outside: never stuck here (`expect:` covers long ones)."""
    on = wait_target(header)
    if re.match(r"^peer answers?(?![a-z0-9-])", on):
        return None if peers_hold(state, job) else "peer answers, but no PM owes this job one now"
    m = re.match(r"^job ([a-z][a-z0-9-]*)", on)
    if m:
        other = state["jobs"].get(m.group(1))
        if other is None or other.get("phase") in DONE_PHASES:
            return "job %s, which is no longer open" % m.group(1)
        return None
    child = wait_child(job, on)
    if not child:
        return None
    record = read_children(key).get(child)
    if not record or record.get("job") != job:
        return "%s, which is not an agent of this job" % child
    folder = agent_folder(record.get("role") or "worker", child, key, record)
    seq = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    report = read_header(os.path.join(folder, "report.md")) or {}
    if seq is not None and report.get("seq") == seq and report.get("type") in FINAL_TYPES:
        return "%s, which already reported %s for seq %s" % (child, report["type"], seq)
    if look_at(child, folder) == "gone":
        return "%s, which is gone" % child
    return None


def stuck_wait(state, key, job, seq, header):
    """The `?stuck_wait` verdict for a PM idle on a wait that will not end, once it has lasted
    STUCK_GRACE (the PM's own wait may be about to wake it), or None."""
    reason = stuck_reason(state, key, job, header)
    # the grace starts once per wait: a report rewritten with the same seq, `on:` and reason keeps
    # it (a PM rewriting a stuck wait every minute is still stuck)
    mark = [seq, header.get("on"), reason]
    with locked("stuck"):  # every PM's wait writes this file
        seen = read_json(stuck_path(), {})
        seen = seen if isinstance(seen, dict) else {}
        kept = dict((name, entry) for name, entry in seen.items()  # jobs still open only
                    if name in state.get("jobs", {}) and state["jobs"][name].get("phase") not in DONE_PHASES)
        if not reason:
            kept.pop(job, None)
            entry = None
        else:
            entry = kept.get(job)
            if not isinstance(entry, dict) or entry.get("mark") != mark or \
                    not isinstance(entry.get("since"), (int, float)):
                entry = kept[job] = {"mark": mark, "since": time.time()}
        if kept != seen:
            write_json_atomic(stuck_path(), kept)
    if entry is None or time.time() - entry["since"] < STUCK_GRACE:
        return None
    return "?stuck_wait %s %s" % (job, reason)


SILENT_AFTER = 2  # warnings for one job and seq before the wait stops raising it


def warn_job(result):
    """Count an idle_no_report/bad_report of a job. The second one says "again"; after
    that the shared PM wait skips the job, and `pending` lists it as silent."""
    name = result.split(" ")[1]
    with locked():
        state = load_state()
        job = state["jobs"].get(name)
        if job is None:
            return result
        seq, header, mtime = pm_job_report(name)
        warned = job.get("warned") or [None, 0]
        count = warned[1] + 1 if warned[0] == seq and not rewritten_valid(name, warned, seq, header, mtime) else 1
        job["warned"] = [seq, count, mtime]  # the report it was warned about
        save_state(state)
    if count >= SILENT_AFTER:
        word, rest = result.split(" ", 1)
        return "%s again %s" % (word, rest)
    return result


def is_silent(name, job, seq):
    """The PM was warned twice about this seq, and has not written a valid report since."""
    warned = job.get("warned") or [None, 0]
    if not (warned[0] == seq and warned[1] >= SILENT_AFTER):
        return False
    _, header, mtime = pm_job_report(name)
    return not rewritten_valid(name, warned, seq, header, mtime)


def spend_warnings(name, job, seq, header, mtime):
    """The wait saw the PM recover (a valid report rewritten since its warnings): the count ends
    here, so a wait that gets stuck later is counted from one."""
    warned = job.get("warned") or [None, 0]
    if warned[0] != seq or not warned[1] or not rewritten_valid(name, warned, seq, header, mtime):
        return
    with locked():
        state = load_state()
        current = state["jobs"].get(name)
        if current is not None and current.get("warned") == warned:
            current["warned"] = [seq, 0, mtime]
            save_state(state)
    job["warned"] = [seq, 0, mtime]


def rewritten_valid(name, warned, seq, header, mtime):
    """The PM rewrote its report since its last warning, and the report is now valid for this seq
    (a `waiting` with a right `on:` on something that can still come, or a final report in the
    required form): the warnings are spent."""
    if len(warned) < 3 or warned[2] == mtime or header.get("seq") != seq:
        return False
    kind = header.get("type")
    if kind == "waiting":
        if waiting_problem(name, header):
            return False
        state = load_state()
        info = state["jobs"].get(name) or {}
        # a wait on what will not come is no recovery: the same stuck wait rewritten counts on
        return not stuck_reason(state, info.get("pm"), name, header)
    if kind == "question":
        return not pm_question_problem(name)
    return kind in FINAL_TYPES


def seen_mark(header):
    """A blocked report may follow a question at the same seq: both must come through."""
    return "%s:%s" % (header.get("type"), header.get("seq"))


def check_pm_once(agent, key):
    """One look at a PM and every open job of its repository (read fresh each time,
    so a job added later counts). A final report is returned once: `seen` remembers it."""
    state = load_state()
    if not open_jobs(state, key) and not inbox_messages(agent):
        return "no_jobs"  # nothing left to watch or deliver (a cancel goes in first)
    def reports():
        jobs = []
        for name in sorted(open_jobs(state, key)):
            seq, header, mtime = pm_job_report(name)
            if seq is not None:
                jobs.append((name, seq, header, mtime))
        # a question the user could not read goes back to the PM first (below), never to the user
        return jobs, [j for j in jobs if j[2].get("seq") == j[1] and j[2].get("type") in FINAL_TYPES
                      and state["jobs"][j[0]].get("seen") != seen_mark(j[2])
                      and not (j[2].get("type") == "question" and pm_question_problem(j[0]))]
    jobs, fresh = reports()
    look = None
    if not fresh:
        look = look_at(agent, pm_dir(key))
        if look and look.startswith("blocked"):
            # a report written while we looked beats the blocked read before it: read the
            # reports again
            jobs, fresh = reports()
    if fresh:
        name, seq, header, _ = min(fresh, key=lambda j: j[3] or 0)
        with locked():
            current = load_state()
            if name not in current["jobs"] or current["jobs"][name].get("seen") == seen_mark(header):
                return None  # another wait returned it a moment ago
            current["jobs"][name]["seen"] = seen_mark(header)
            save_state(current)
            if header["type"] in ("done", "failed"):
                end_peer_talk(name)  # the plan (or the job) is settled: nobody waits for answers now
        return "report %s %s" % (header["type"], name)
    if look != "idle":
        return look
    for name, seq, header, mtime in jobs:
        if state["jobs"][name].get("sent_seq") != seq:
            continue  # the orchestrator is still handing it over: the message is not sent yet
        if is_silent(name, state["jobs"][name], seq):
            continue  # the user was told twice; `pending` keeps it in view
        spend_warnings(name, state["jobs"][name], seq, header, mtime)
        if header.get("seq") == seq and header.get("type") == "question":
            # a question out of form goes back to the PM even while peers still owe answers:
            # it never reaches the user as it is
            problem = pm_question_problem(name)
            if problem:
                word, why = problem.split(" ", 1)
                return "?%s %s %s" % (word, name, why)
        if peers_hold(state, name):
            continue  # it waits for other PMs' answers (oke peer ask): not stopped short
        if not (header.get("seq") == seq and header.get("type") in REPORT_TYPES):
            report = os.path.join(pm_job_dir(name), "report.md")
            problem = report_problem(report, read_header(report))
            if problem:
                word, why = problem.split(" ", 1)
                return "?%s %s %s" % (word, name, why)
            return "?idle_no_report %s" % name
        problem = None
        if header.get("type") == "waiting":
            problem = waiting_problem(name, header)
            if not problem:
                stuck = stuck_wait(state, key, name, seq, header)
                if stuck:
                    return stuck
        if problem:
            word, why = problem.split(" ", 1)
            return "?%s %s %s" % (word, name, why)
    owed = owed_answers(state, agent)
    if owed:
        # idle with an empty inbox: the question went in, and no answer came
        return "?peer_idle %s" % owed[0][0]
    return None


DELIVER_TRIES = 3  # failed deliveries in a row before the wait says deliver_failed
_claims = [0]


def wait_mark(agent):
    return os.path.join(oke_home(), "waits", agent)


def claim_wait(agent):
    """The newest wait on an agent is the only one: two would report one dialog twice
    and deliver one message twice. Older waits see a foreign token and stop."""
    _claims[0] += 1
    token = "%.6f-%d-%d" % (time.time(), os.getpid(), _claims[0])
    write_json_atomic(wait_mark(agent), {"token": token})
    return token


def superseded(agent, token):
    mark = read_json(wait_mark(agent), None)
    try:
        os.utime(wait_mark(agent), None)  # each look: a wait is still running (`unwatched`)
    except OSError:
        pass
    return isinstance(mark, dict) and mark.get("token") not in (None, token)


WAIT_STALE = 90  # seconds since a wait's last look: no wait watches that agent any more


def unwatched(state):
    """The PM agents with open jobs that no running wait watches: no wait looked at them for
    WAIT_STALE seconds."""
    out = []
    for key, record in sorted(state["pms"].items()):
        agent = (record.get("pm") or {}).get("agent")
        if not agent or not (open_jobs(state, key) or inbox_messages(agent)):
            continue
        try:
            fresh = time.time() - os.path.getmtime(wait_mark(agent)) < WAIT_STALE
        except OSError:
            fresh = False
        if not fresh:
            out.append(agent)
    return out


def cmd_unwatched(args):
    """`unwatched`: the PMs the orchestrator's mod waits on itself, as no wait of its own does."""
    print(json.dumps({"pms": unwatched(load_state())}))
    return 0


RETRY_MARKER_GRACE = 120  # seconds past the marker's own delay


def retry_pending(marker):
    """A marker its mod failed to clear stops counting once its delay is long past."""
    try:
        age = time.time() - os.path.getmtime(marker)
    except OSError:
        return False
    delay = (read_json(marker, {}) or {}).get("delay") or 300
    return age < delay + RETRY_MARKER_GRACE


def wait_loop(agent, report, seq, poll=2, max_polls=None, after_blocked=False, jobs_key=None, max_seconds=None):
    """No time limit: a five hour simulation is a normal wait. A herdr state read
    right after input can be stale and a report can be mid-write, so an idle
    verdict needs IDLE_CONFIRMATIONS consecutive polls."""
    idle = gone = 0
    polls = 0
    outage = 0
    # after_blocked: a key was just sent to a dialog the caller already reported. Do not
    # report that dialog again while herdr still shows the old state. Only a short grace:
    # the agent may already be at its next dialog when this wait starts.
    armed = not after_blocked
    started = time.time()
    failed_deliveries = 0
    token = claim_wait(agent)
    while max_polls is None or polls < max_polls:
        polls += 1
        if superseded(agent, token):
            return "superseded"
        if max_seconds is not None and time.time() - started > max_seconds:
            return "still"  # nothing yet: the caller waits again
        try:
            if jobs_key is None:
                result = check_once(agent, report, seq)
            else:
                result = check_pm_once(agent, jobs_key)
            outage = 0
        except HerdrError as e:
            outage += 1
            if e.code != "herdr_unavailable" or outage > HERDR_RETRIES:
                raise
            result = None
        except (OSError, StateError):
            # Windows holds a file open for a moment, or state.json is locked a while:
            # the next poll reads it again. Only a lasting failure ends the wait.
            outage += 1
            if outage > HERDR_RETRIES:
                raise
            result = None
        if result is not None and result.startswith("blocked"):
            if not armed and time.time() - started < BLOCKED_GRACE:
                result = None
        else:
            armed = True
        gone = gone + 1 if result == "gone" else 0
        if result == "gone" and gone < GONE_CONFIRMATIONS:
            result = None
        try:
            no_jobs = result == "gone" and jobs_key is not None and not open_jobs(load_state(), jobs_key)
        except (OSError, StateError):
            no_jobs = False  # read again on the next poll, as above
        if no_jobs:
            # A dead PM without open jobs: nobody revives it, and the next PM of this
            # repository must not get its mail (a cancel notice).
            done = os.path.join(inbox_dir(agent), "read")
            os.makedirs(done, exist_ok=True)
            for path, _ in inbox_messages(agent):
                try:
                    os.replace(path, os.path.join(done, os.path.basename(path)))
                except OSError:
                    pass
            return "no_jobs"
        if result is None:
            idle = 0
        elif result.startswith("?"):
            idle += 1
            if idle >= IDLE_CONFIRMATIONS:
                if result.startswith("?peer_idle "):
                    if superseded(agent, token):
                        return "superseded"
                    job = result.split(" ", 1)[1]
                    nudged = peer_nudge(agent, job)
                    if nudged is not False:
                        idle = 0  # reminded: the next look delivers it. None: nothing owed now
                        if poll:
                            time.sleep(poll)
                        continue
                    return "peer_no_answer %s %s" % (job, agent)
                if result != "?deliver":
                    if superseded(agent, token):
                        return "superseded"
                    if jobs_key is not None:
                        return warn_job(result[1:])
                    return result[1:]
                try:
                    sent = deliver(agent)
                    if sent is False:  # the mail stays; the next round tries again
                        failed_deliveries += 1
                    else:
                        failed_deliveries = 0
                except HerdrError as e:
                    sent = None  # a passing outage: the next check_once counts it
                    if e.code != "herdr_unavailable":
                        failed_deliveries += 1  # refused (a lost name): never loop on it
                        try:  # the reason, for whoever reads deliver_failed later
                            log_event("deliver_refused %s: %s" % (agent, (str(e).strip().splitlines() or [""])[0]))
                        except (IOError, OSError):
                            pass
                except OSError:
                    sent = None
                if isinstance(sent, str):
                    # the caller sends it (SendMessage) and starts this wait again
                    return json.dumps({"deliver": {"to": agent, "text": sent}}, ensure_ascii=False)
                if failed_deliveries >= DELIVER_TRIES:
                    return "deliver_failed"  # never loop silently on mail that cannot go in
                idle = 0
        else:
            # A newer wait may have started while this one looked. A --jobs report is
            # already marked seen, so the newer wait would never return it: keep it.
            if jobs_key is not None and result.startswith("report "):
                return result
            return "superseded" if superseded(agent, token) else result
        if poll:
            time.sleep(poll)
    return None


def cmd_wait(args):
    if args.poll is None:  # a bg look runs a node program: not every 2 s
        args.poll = 2 if runtime().name == "herdr" else 10
    if args.jobs:
        state = load_state()
        keys = [k for k, r in state["pms"].items() if (r.get("pm") or {}).get("agent") == args.agent]
        if not keys:
            return fail(never_started(state, args.agent) or "--jobs needs a PM agent: %s is not one" % args.agent)
        return wait_said(args.agent, wait_loop(args.agent, None, None, poll=args.poll,
                                               after_blocked=args.after_blocked, jobs_key=keys[0],
                                               max_seconds=args.max_seconds))
    if args.report is None or args.seq is None:
        return fail("wait needs --report and --seq, or --jobs for a PM")
    return wait_said(args.agent, wait_loop(args.agent, native_path(args.report), args.seq, poll=args.poll,
                                           after_blocked=args.after_blocked))


WAIT_SUPERSEDED = 0  # a newer wait on the same agent replaced this one: nothing to do, not an error


def wait_said(agent, result):
    """Print a wait's result; a superseded wait says only that, in one line."""
    if result == "superseded":
        print("superseded: a newer wait on %s replaced this one; nothing to do" % agent)
        return WAIT_SUPERSEDED
    print(result)
    return 0


# ---------------------------------------------------------------- revive

DONE_PHASES = ("done", "failed")
GONE_CONFIRMATIONS = 3  # one failed look (a CLI hiccup) is not a death
ORCH_NAME = "oke-orch"
REVIVE_PROMPT = ("You were restarted after a crash. Call the Skill tool with the oke:{role} skill. Do that "
                 "first, then re-read your assignment file {path} and your board.md, and continue.")


def pm_jobs_note(state, key):
    """The job assignments a restarted or compacted PM has to re-read."""
    paths = [os.path.join(pm_job_dir(j), "assignment.md").replace("\\", "/")
             for j in sorted(open_jobs(state, key))]
    paths = [p for p in paths if os.path.exists(p)]
    note = (" Then re-read the assignment of each open job: %s." % ", ".join(paths)) if paths else ""
    held = held_jobs(state, key)
    if held:
        note += (" The user put these jobs on hold: %s. Do not work on them or start their agents "
                 "until a message says one is back." % ", ".join(held))
    return note


def pm_owns(job, key):
    """Job record `job` is PM `key`'s to work on. The orchestrator's own job (the shared wiki's
    curation, `job new --shared-wiki`) names a PM only for its wiki log: no PM works on it, waits
    for it, or sees it as its job."""
    return job.get("pm") == key and not job.get("orchestrator_job")


def open_jobs(state, key=None):
    """Jobs with work left. A job the user put on hold (`job hold`) is not one: nothing
    revives or watches agents for it until `job unhold`."""
    return [n for n, j in state["jobs"].items()
            if j.get("phase") not in DONE_PHASES and not j.get("held") and (key is None or pm_owns(j, key))]


def held_jobs(state, key=None):
    return sorted(n for n, j in state["jobs"].items()
                  if j.get("held") and j.get("phase") not in DONE_PHASES and (key is None or pm_owns(j, key)))


def all_keys(state):
    """Every PM name: those that exist, and those a job still names."""
    return sorted(set(state["pms"]) | set(j.get("pm") for j in state["jobs"].values() if j.get("pm")))


def records(state):
    """Every recorded OKe agent as (role, name, key, record)."""
    out = [("orchestrator", "orchestrator", None, state["orchestrator"])]
    for key in all_keys(state):
        pm = (state["pms"].get(key) or {}).get("pm")
        if pm and pm.get("agent"):
            out.append(("pm", pm["agent"], key, pm))
        for name, rec in sorted(read_children(key).items()):
            out.append((rec.get("role") or "worker", name, key, rec))
    return out


def review_round(job):
    """The review round a job is in: the highest seq among its reviewers' assignments
    (each new review, by a pane or a subagent, is a new seq)."""
    d = os.path.join(oke_home(), "jobs", job)
    seqs = [0]
    for name in os.listdir(d) if os.path.isdir(d) else []:
        if re.search(r"-rv\d*$", name):
            header = read_header(os.path.join(d, name, "assignment.md")) or {}
            if str(header.get("seq", "")).isdigit():
                seqs.append(int(header["seq"]))
    return max(seqs)


def over_rounds(job, info, config, seq):
    """The refusal when review round `seq` is past the job's limit, else None."""
    limit = info.get("review_rounds", config.get("max_review_rounds"))
    if limit is None or seq <= limit:
        return None
    return ("job %s: review round %d is past its limit of %d: report a question with the open "
            "findings; the user may allow more (`$OKE job rounds %s <n>`)" % (job, seq, limit, job))


def find_target(state, name):
    for role, n, key, rec in records(state):
        if n == name or (role == "orchestrator" and name == rec.get("agent")):
            return role, n, key, rec
    return None


def agent_folder(role, name, key, record):
    if role == "pm":
        return pm_dir(key)
    if role in ("worker", "reviewer") and record.get("job"):
        return os.path.join(oke_home(), "jobs", record["job"], name)
    return None


def should_be_alive(state, role, key, name, record):
    """Only agents with work left are revived: never a worker closed after its job is done."""
    if role == "orchestrator":
        return record.get("argv") is not None and bool(open_jobs(state))
    if role == "pm":
        return bool(open_jobs(state, key))
    job = state["jobs"].get(record.get("job"))
    if not job or job.get("phase") in DONE_PHASES or job.get("held"):
        return False
    folder = agent_folder(role, name, key, record)
    assignment = read_header(os.path.join(folder, "assignment.md")) or {}
    report = read_header(os.path.join(folder, "report.md")) or {}
    return not (report.get("type") in FINAL_TYPES and "seq" in assignment
                and report.get("seq") == assignment["seq"])


def same_agent(record, a):
    """Pane ids come back after a herdr restart and herdr may not know a fresh
    session yet, so only the OKe name or an equal known session identify an agent."""
    if record.get("agent") and a.get("name") == record["agent"]:
        return True
    mine = record.get("session")
    return bool(mine and session_of(a) == mine)


def live_agent(record, agents):
    for a in agents:
        if same_agent(record, a):
            return a
    return None


def strip_resume(argv):
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
            if not a.startswith("-"):
                continue
        if a in ("--resume", "-r"):
            skip = True
        elif a not in ("--continue", "-c") and not a.startswith("--resume="):
            out.append(a)
    return out


def update_record(role, key, name, fields):
    with locked():
        if role == "orchestrator":
            state = load_state()
            state["orchestrator"].update(fields)
            save_state(state)
        elif role == "pm":
            state = load_state()
            if key in state["pms"]:  # a PM removed meanwhile stays removed
                state["pms"][key].setdefault("pm", {}).update(fields)
            save_state(state)
        else:
            children = read_children(key)
            children.setdefault(name, {}).update(fields)
            write_json_atomic(children_path(key), children)


def report_mtime(folder):
    try:
        return os.path.getmtime(os.path.join(folder, "report.md"))
    except OSError:
        return None


def new_pane(state, role, key, cwd):
    """A pane next to the agent's parent; a new workspace when no parent pane is left."""
    if role == "orchestrator":
        parents = [(r.get("pm") or {}).get("pane") for r in state["pms"].values()]
    elif role == "pm":
        # its own place, labelled with its name, as `oke place` gives it: never beside the orchestrator
        return runtime().place_for_repo(cwd, key)
    else:
        parents = [((state["pms"].get(key) or {}).get("pm") or {}).get("pane")]
    return runtime().new_place(parents, cwd)


def relaunch(state, role, key, name, record, folder):
    """Start a dead agent again. It gets the mail queued while it was down with its start,
    under deliver's lock (a wait delivering at the same time would mail it twice); if a
    deliver holds the lock, the mail is left to that deliver."""
    lock = "deliver-" + name
    held = role != "orchestrator" and try_lock(lock)
    try:
        return start_again(state, role, key, name, record, folder, held)
    finally:
        if held:
            unlock(lock)


def start_again(state, role, key, name, record, folder, with_mail):
    mail = []
    if role == "orchestrator":
        agent, prompt, cwd = ORCH_NAME, "/oke:start", native_path(record.get("cwd") or oke_home())
        args = strip_resume(record["argv"])
    else:
        path = os.path.join(folder, "assignment.md").replace("\\", "/")
        cwd = native_path((read_header(path) or {}).get("cwd") or oke_home())
        agent = name
        prompt = REVIVE_PROMPT.format(role=role, path=path)
        if role == "pm":
            prompt += pm_jobs_note(state, key)
        mail = fit_mail(inbox_messages(name)) if with_mail else []
        if mail:
            prompt += "\n\nOKe inbox: " + " | ".join(t for _, t in mail)
        args = agent_command(role, load_config(), oke_home(), plugin_root(), folder, record.get("session"))
    if role == "orchestrator" and record.get("session"):
        args = args + ["--resume", record["session"]]
    # Never start in the old pane: a force-killed claude leaves terminal modes set, and
    # the start command herdr types into that shell arrives garbled (seen live).
    # Close it only while it is still that agent's terminal: after a herdr restart the
    # same pane id can be a user's shell. The user's own orchestrator pane stays.
    old = record.get("pane")
    if old and (role != "orchestrator" or record.get("agent") == ORCH_NAME):
        if record.get("terminal") and runtime().place_id(old) == record["terminal"]:
            try:
                runtime().close(old)
            except HerdrError as e:
                if e.code == "herdr_unavailable":
                    raise  # a worktree group root refuses to close: leave it
    pane = new_pane(state, role, key, cwd)
    # The folder was trusted when the agent first started; a trust dialog now is unexpected.
    try:
        info = runtime().start(agent, pane, args, prompt, lambda: False)
    except (HerdrError, DialogError):
        # herdr keeps the name of a start that failed; with the pane closed it is
        # gone again, so the next watcher round does not read it as alive.
        try:
            runtime().close(pane)
        except HerdrError:
            pass
        raise
    mark_read(agent, mail)
    return info


def revive(name, auto=False):
    """Bring a dead OKe agent back in its own session. Returns revived, alive, busy
    (another process is reviving it), not_needed, failed, unknown, or ask: `auto` (an
    orchestrator or PM resuming it unasked, autonomy full) after an automatic resume of
    it that it never reported since. Only a request revives: nothing in OKe restarts
    a dead agent by itself."""
    state = load_state()
    found = find_target(state, name)
    if found is None:
        return "unknown"
    lock = "revive-" + found[1]
    if not try_lock(lock):
        return "busy"
    try:
        if runtime().inside():
            forget_gone_tabs(runtime())  # a dead agent: herdr may have restarted
        return revive_locked(found[1], auto)
    finally:
        unlock(lock)


def revive_locked(name, auto=False):
    state = load_state()  # again, under the lock: another watcher may have revived it
    found = find_target(state, name)
    if found is None:
        return "unknown"
    role, name, key, record = found
    if not should_be_alive(state, role, key, name, record):
        return "not_needed"
    if live_agent(record, list_agents()):
        return "alive"
    folder = agent_folder(role, name, key, record)
    if role == "pm":  # a PM reports per job, in each job's pm folder
        mtime = max([m for m in (report_mtime(pm_job_dir(j)) for j in open_jobs(state, key))
                     if m is not None] or [None])
    else:
        mtime = report_mtime(folder) if folder else None
    revives = record.get("revives", 0)
    if folder and mtime != record.get("report_mtime"):
        revives = 0  # it reported since the last revive (the board shows the count)
    elif auto and record.get("auto_revived"):
        return "ask"  # its last automatic resume did not hold: never twice in a row, the user decides
    if folder:
        try:
            os.remove(os.path.join(folder, "api-retry.json"))  # the dead process's retry
        except OSError:
            pass
    # Counted before the start: a watcher killed during a slow start must not leave
    # the count unchanged and retry forever.
    update_record(role, key, name, {"revives": revives + 1, "report_mtime": mtime, "gave_up": False,
                                    "auto_revived": auto})
    fields = {}
    try:
        info = relaunch(state, role, key, name, record, folder)
    except (HerdrError, DialogError) as e:
        if isinstance(e, HerdrError) and e.code == "herdr_unavailable":
            # herdr was down, the agent did not crash again: do not count this try
            update_record(role, key, name, {"revives": revives, "auto_revived": record.get("auto_revived", False)})
            raise
        log_event("revive_failed %s: %s" % (name, (str(e).strip().splitlines() or [""])[0]))
        return "failed"
    fields.update(pane=info.get("pane_id"), session=session_of(info) or record.get("session"))
    fields["terminal"] = runtime().place_id(fields["pane"]) if fields["pane"] else None
    if role == "orchestrator":
        fields["agent"] = ORCH_NAME
    update_record(role, key, name, fields)
    if role in ("worker", "reviewer") and not should_be_alive(load_state(), role, key, name, record):
        # held or cancelled during the start: its close_children ran before this pane was recorded
        close_children(record.get("job"), key)
        log_event("revive_stopped %s: its job went on hold or ended" % name)
        return "not_needed"
    log_event("revived %s pane %s" % (name, fields["pane"]))
    return "revived"


def cmd_revive(args):
    if args.reset:  # a fresh start of the restart count the board shows
        found = find_target(load_state(), args.agent)
        if found:
            update_record(found[0], found[2], found[1], {"revives": 0, "gave_up": False})
    print(revive(args.agent, args.auto))
    return 0


def cmd_resume_all(args):
    """After a reboot: the orchestrator brings back each PM with work left; each PM
    restarts its own children when it comes back."""
    state = load_state()
    result = dict((name, revive(name)) for role, name, key, rec in records(state) if role == "pm")
    print(json.dumps(result, ensure_ascii=False))
    return 0


def whoami(state, pane, session=None):
    """(role, name, key, record) of the OKe agent in `pane`, or None. Pane ids come
    back after a herdr restart, so a recorded session has to match as well: herdr's, or
    `session`, the one the mod runs in (herdr knows none without its Claude hook)."""
    if pane and pane.startswith("session:"):
        # a session id is never reused: no need to ask the runtime who is there
        sid = pane[len("session:"):]
        mine = [r for r in records(state) if r[3].get("pane") == pane or r[3].get("session") == sid]
        return (mine[0] if mine else None), list_agents()
    mine = [r for r in records(state) if r[3].get("pane") == pane]
    if not mine:
        return None, []
    agents = list_agents()
    for r in mine:
        if session and r[3].get("session") == session:
            return r, agents
    here = [a for a in agents if a.get("pane_id") == pane]
    if not here:
        return None, agents
    for r in mine:
        if same_agent(r[3], here[0]):
            return r, agents
    return None, agents


def duration_seconds(text):
    """`2h`, `30m`, `90s` or `1h30m` in seconds; None when it is none of these."""
    m = re.match(r"^\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?\s*$", str(text or ""), re.I)
    if not m or not any(m.groups()):
        return None
    h, mins, s = (int(g or 0) for g in m.groups())
    return h * 3600 + mins * 60 + s


OVERDUE_FACTOR = 1.5  # a wait past 1.5x its `expect:` is shown to the user; nothing is stopped


def overdue(report_path, header):
    """The `expect:` of a `waiting` report whose wait has run past OVERDUE_FACTOR times it."""
    expect = duration_seconds((header or {}).get("expect"))
    if (header or {}).get("type") != "waiting" or not expect:
        return None
    try:
        waited = time.time() - os.path.getmtime(report_path)
    except OSError:
        return None
    return header["expect"] if waited > OVERDUE_FACTOR * expect else None


def users_words(job_dir):
    """The `## User's words` of a job's intake.md, on one line ("" when there are none)."""
    try:
        with io.open(os.path.join(job_dir, "intake.md"), encoding="utf-8-sig") as f:
            text = f.read()
    except (IOError, OSError, UnicodeDecodeError):
        return ""
    words = text_section(text, u"User's words") or ""
    return " ".join(words.split())


def first_summary_line(report):
    """The first line of a report's `## Summary`, or ""."""
    for line in (text_section(report_body(report), "Summary") or "").splitlines():
        if line.strip():
            return line.strip().lstrip("-* ").strip()
    return ""


# the plain steps of a job, as the board shows them, and what each leaves to come
STEP_LEFT = {
    "taking the request": ["planning", "an answer, or a plan for your approval"],
    "planning": ["an answer, or a plan for your approval"],
    "replanning": ["your approval", "work", "review"],
    "awaiting approval": ["your approval", "work", "review"],
    "working": ["review"],
    "reviewing": [],
    "answering": [],
    "done": [],
    "stopped": [],
}


def waits_for(state, name):
    """The job a queued job `name` waits for now (the one first in its way may have changed), or None."""
    queued = state["jobs"][name].get("queued")
    if not queued or state["jobs"][name].get("phase") != "awaiting_approval":
        return None
    return checkout_busy(state, name) or queued.get("for")


def job_step(job, info, pm_report, waiting_for=None):
    """(where the job is, in plain words, [what is left]) for the board."""
    phase = info.get("phase")
    if phase == "done":
        step = "done"
    elif phase == "failed":
        step = "stopped"
    elif is_answer(info) or info.get("no_change"):
        step = "answering"
    elif phase == "intake":
        step = "taking the request"
    elif phase == "planning":
        step = "planning"  # the planner subagent, or the PM itself for a small job
    elif phase == "awaiting_approval" and info.get("queued"):
        # approved; another job changes the same checkout first
        return "waiting for %s to finish" % (waiting_for or info["queued"].get("for")), ["work", "review"]
    elif phase == "awaiting_approval":
        step = "awaiting approval"
    else:
        on = wait_target(pm_report) if pm_report.get("type") == "waiting" else ""
        reviewing = phase == "reviewing" or on.startswith("review subagent") or bool(
            re.match(re.escape(job) + r"-rv", on))
        step = "reviewing" if reviewing else "working"
    replan = step == "planning" and os.path.exists(os.path.join(oke_home(), "jobs", job, "plan.md"))
    left = list(STEP_LEFT["replanning" if replan else step])  # a plan was made: an answer is past
    return step, left


RECENT_DONE = 5  # finished jobs the board lists


def recent_entry(name, info, d, at):
    """One finished job as the board's Done list shows it."""
    code = job_output(info) == "code" and info.get("phase") == "done"
    branch = job_branch(name, info) if code and info.get("git_key") and (info.get("worktree") or {}).get("path") \
        else None
    if branch and git_out(info["git_key"], "show-ref", "--verify", "--quiet", "refs/heads/" + branch)[0] != 0:
        branch = None  # merged and deleted, or `job clean` removed it: nothing left to merge
    return {"job": name, "pm": None if info.get("orchestrator_job") else info.get("pm"), "at": at, "words": users_words(d), "phase": info.get("phase"),
            "answer": is_answer(info) or bool(info.get("no_change")),
            "result": first_summary_line(os.path.join(d, "pm", "report.md")), "branch": branch}


def recent_index_path():
    return os.path.join(oke_home(), "recent-index.json")


def archive_index():
    """{archive folder name: its Done entry}. An archived job never changes, so each folder's
    files are read once, the first time a board sees it; the index keeps the entries."""
    root = os.path.join(oke_home(), "archive")
    try:
        names = [n for n in os.listdir(root) if re.match(r"^(.+)-(\d{8}-\d{6})$", n)]
    except OSError:
        names = []
    index = read_json(recent_index_path(), {})
    index = index if isinstance(index, dict) else {}
    kept = dict((n, e) for n, e in index.items() if n in names and isinstance(e, dict))
    for n in names:
        d = os.path.join(root, n)
        try:
            stamp = os.path.getmtime(os.path.join(d, "job.json"))
        except OSError:
            kept.pop(n, None)
            continue  # being moved in, or not a job: looked at again next time
        if n in kept and kept[n].get("mtime") == stamp:
            continue  # `job clean` rewrites job.json: then it is read again
        info = read_json(os.path.join(d, "job.json"), None)
        if not isinstance(info, dict) or not info.get("phase"):
            kept.pop(n, None)
            continue
        m = re.match(r"^(.+)-(\d{8}-\d{6})$", n)
        try:
            at = time.mktime(time.strptime(m.group(2), "%Y%m%d-%H%M%S"))
        except ValueError:
            at = 0
        kept[n] = dict(recent_entry(m.group(1), info, d, at), mtime=stamp)
    if kept != index:
        try:
            write_json_atomic(recent_index_path(), kept)
        except OSError:
            pass  # read again next time
    return kept


def recent_jobs(state, only_key=None):
    """The newest finished jobs of each PM (RECENT_DONE each), newest first: still in state (done
    or failed) or archived. `only_key`: that PM's only. Each entry names its PM (`pm`)."""
    found = []
    for name, info in state["jobs"].items():
        if info.get("phase") in DONE_PHASES:
            found.append(recent_entry(name, info, os.path.join(oke_home(), "jobs", name), info.get("phase_at") or 0))
    found.extend(e for e in archive_index().values() if e.get("job") and e.get("phase"))
    per_pm, out = {}, []
    for entry in sorted(found, key=lambda e: -(e.get("at") or 0)):
        if only_key and entry.get("pm") != only_key:
            continue
        per_pm[entry.get("pm")] = per_pm.get(entry.get("pm"), 0) + 1
        if per_pm[entry.get("pm")] <= RECENT_DONE:
            out.append(dict((k, v) for k, v in entry.items() if k not in ("at", "mtime")))
    return out


def board_node(role, name, key, record, agents):
    folder = agent_folder(role, name, key, record)
    a = live_agent(record, agents)
    # a PM reports per job; an old pm/report.md from before is not its state
    report = read_header(os.path.join(folder, "report.md")) if folder and role != "pm" else None
    try:
        with io.open(os.path.join(folder, "board.md"), encoding="utf-8") as f:
            board = f.read()
    except (IOError, OSError, TypeError, UnicodeDecodeError):
        board = ""
    # the agent's own task list, written by its OKe mod
    todos = read_json(os.path.join(folder, "todos.json"), []) if folder else []
    todos = [t for t in todos if isinstance(t, dict)] if isinstance(todos, list) else []
    # what the agent's session has cost so far, written by its OKe mod after each turn
    cost = folder_cost(folder) if folder and (os.path.exists(os.path.join(folder, "usage.json"))
                                              or os.path.exists(os.path.join(folder, "usage-prev.json"))) else None
    return {"agent": name, "role": role, "status": a.get("agent_status") if a else "dead",
            "pane": (a or {}).get("pane_id") or record.get("pane"),
            "report": (report or {}).get("type"), "board": board,
            "overdue": overdue(os.path.join(folder, "report.md"), report) if report else None,
            "revives": record.get("revives", 0),
            "cost": cost if isinstance(cost, (int, float)) else None,
            "todos": [{"content": str(t.get("content", "")), "status": str(t.get("status", "pending"))}
                      for t in todos]}


def board_tree(state, agents, only_key=None):
    tree = []
    for key in all_keys(state):
        if only_key and key != only_key:
            continue
        if key not in state["pms"] and not any(pm_owns(j, key) and j.get("phase") not in DONE_PHASES
                                               for j in state["jobs"].values()):
            continue  # a removed PM's closed jobs: no line for it
        entry = state["pms"].get(key) or {}
        pm = entry.get("pm")
        children = read_children(key)
        jobs = []
        for job in sorted(n for n, j in state["jobs"].items() if pm_owns(j, key)):
            nodes = [board_node(rec.get("role") or "worker", name, key, rec, agents)
                     for name, rec in sorted(children.items()) if rec.get("job") == job]
            info = state["jobs"][job]
            for n in nodes:
                # the hold closed it, like the PM's "off": not hurt. Its cleared pane says so
                # after the unhold too, until the PM revives it
                if n["status"] == "dead" and (info.get("held") or not n["pane"]):
                    n["status"] = "off"
            waiting = pending_item(job, info)
            pm_report = read_header(os.path.join(pm_job_dir(job), "report.md")) or {}
            subagent = pm_report.get("type") == "waiting" and "subagent" in str(pm_report.get("on") or "")
            step, left = job_step(job, info, pm_report, waits_for(state, job))
            seq, _, report_at = pm_job_report(job)
            # when this step began: the PM's `waiting` report for it (planner, worker, review), else the phase
            since = report_at if pm_report.get("type") == "waiting" and pm_report.get("seq") == seq \
                and report_at else info.get("phase_at")
            jobs.append({"since": since, "auto": bool(info.get("auto")),
                         "job": job, "phase": info.get("phase"), "agents": nodes,
                         "words": users_words(os.path.join(oke_home(), "jobs", job)), "step": step, "left": left,
                         "size": info.get("size"), "direct": bool(info.get("direct")), "output": job_output(info),
                         "held": bool(info.get("held")), "subagent": subagent,
                         "pending": waiting["kind"] if waiting and not waiting["deferred"] else None,
                         # `job auto` answers it without the user: not counted as waiting for them
                         "auto_pending": bool(waiting and waiting.get("auto")),
                         "oke_rule": bool(waiting and waiting.get("oke_rule")),
                         # where it works: its worktree, or the path itself
                         "path": native_path((info.get("worktree") or {}).get("path") or info["path"])
                         if info.get("path") else "path?",
                         "peer_wait": sorted(peer_waiting(state, job))})
        node = board_node("pm", pm["agent"], key, pm, agents) if pm and pm.get("agent") else None
        if node and node["status"] == "dead" and not open_jobs(state, key):
            node["status"] = "off"  # nothing for it to do (its jobs are done or on hold): not stuck
        tree.append({"name": key, "key": key, "jobs": jobs, "pm": node})
    return tree


TODO_MARKS = {"completed": "v", "in_progress": ">", "pending": "o"}


# `oke pending` kinds that wait on the user, as the board names them; the rest the orchestrator
# handles itself
APPROVAL_KINDS = ("plan",)
QUESTION_KINDS = ("question", "blocked", "failed", "peer", "silent")
WAITING_WORDS = {"plan": "your approval of the plan", "question": "your answer to a question",
                 "blocked": "your answer to a permission prompt", "failed": "your decision on a failure",
                 "peer": "your decision: another PM did not answer", "silent": "your decision: the PM is silent"}
WORDS_SHORT = 100  # characters of the user's words a folded job shows


SAID = "You said: "  # the frame's label for the user's own words
FULL_HINT = "(oke board --full shows everything)"


def step_elapsed(seconds):
    """How long a step runs, as the board says it: `12 min`, `2 h 5 min`."""
    m = max(0, int(seconds // 60))
    return "%d min" % m if m < 60 else "%d h %d min" % (m // 60, m % 60)


def short_words(words, job):
    words = words or "(job %s)" % job
    return words if len(words) <= WORDS_SHORT else words[:WORDS_SHORT].rstrip() + u"…"


def board_lines(tree, recent=None, full=False):
    """The board as (depth, text) lines: what waits for the user, then per PM each job in the
    user's words, where it is and what is left (`full`: also its PM, agents, cost and tasks), and
    the PM's last jobs done. Jobs done of a PM no longer on the board come last."""
    out = []
    recent = recent or []
    cut = []  # some words were cut: one hint at the end names --full

    def said(words, job):
        """The user's words with their label (`full`: whole, else cut at WORDS_SHORT)."""
        if not words:
            return "(job %s)" % job
        shown = words if full else short_words(words, job)
        if shown != words:
            cut.append(job)
        return SAID + shown

    def done(entries, depth):
        out.append((depth, "Done"))
        for r in entries:
            mark = u"✗" if r.get("phase") == "failed" else u"✓"
            what = "stopped" if r.get("phase") == "failed" else "answered" if r.get("answer") else "done"
            tail = [t for t in (r.get("result"), "branch %s" % r["branch"] if r.get("branch") else "") if t]
            out.append((depth + 1, u"%s %s  (%s, %s)%s" % (mark, said(r.get("words"), r.get("job") or "?"),
                                                          r.get("job") or "?",
                                                          what, ": " + " - ".join(tail) if tail else "")))

    def agent(n, depth):
        out.append((depth, "%s %s: %s%s%s%s" % (
            n["role"], n["agent"], n["status"], ", report " + n["report"] if n.get("report") else "",
            ", waiting past its expected %s" % n["overdue"] if n.get("overdue") else "",
            ", $%.2f" % n["cost"] if n.get("cost") else "")))
        for t in n.get("todos") or []:
            out.append((depth + 1, "%s %s" % (TODO_MARKS.get(t["status"], "o"), t["content"])))

    jobs = [j for repo in tree for j in repo["jobs"] if j["phase"] not in DONE_PHASES]
    asks = [j for j in jobs if not j.get("auto_pending")]  # `job auto` answers the rest without the user
    approvals = len([j for j in asks if j.get("pending") in APPROVAL_KINDS])
    questions = len([j for j in asks if j.get("pending") in QUESTION_KINDS])
    out.append((0, u"To do for you: %d approval%s · %d question%s" % (
        approvals, "" if approvals == 1 else "s", questions, "" if questions == 1 else "s")))
    for repo in tree:
        open_ = [j for j in repo["jobs"] if j["phase"] not in DONE_PHASES]
        finished = [r for r in recent if r.get("pm") == repo.get("key")]
        if not open_ and not finished and not full:
            continue
        out.append((0, "PM %s" % repo["name"]))
        if full and repo["pm"]:
            agent(repo["pm"], 1)
        for job in open_:
            if not job.get("words"):
                out.append((1, "job %s" % job["job"]))  # no intake yet: its name is all there is
            else:
                out.append((1, u"%s  (%s)" % (said(job["words"], job["job"]), job["job"])))
            now = job.get("step") or job["phase"]
            if job.get("since"):
                now += u" · %s" % step_elapsed(time.time() - job["since"])
            if job.get("auto"):
                now += ", approves without asking"
            if job.get("held"):
                now += ", on hold"
            if job.get("pending") == "blocked" and job.get("oke_rule"):
                now += ", blocked by an OKe rule"  # not a dialog: the orchestrator reports it
            elif job.get("pending") in WAITING_WORDS and not job.get("auto_pending"):
                now += ", waiting for %s" % WAITING_WORDS[job["pending"]]
            if job.get("peer_wait"):
                now += ", waiting for PM %s" % ", ".join(job["peer_wait"])
            out.append((2, "now: %s" % now))
            out.append((2, "left: %s" % (", ".join(job.get("left") or []) or "nothing")))
            if full:
                out.append((2, "at %s" % (job.get("path") or "path?")))
                for n in job["agents"]:
                    agent(n, 2)
        if finished:
            done(finished, 1)
    keys = set(repo.get("key") for repo in tree)
    others = [r for r in recent if r.get("pm") not in keys]
    if others:
        done(others, 0)
    if not jobs and not recent and not any(repo["pm"] for repo in tree):
        return [(0, "no OKe agents yet")]
    if cut:
        out.append((0, FULL_HINT))
    return out


def cmd_board(args):
    """The board for hosts that cannot draw the mod's pane (SDK hosts)."""
    state = load_state()
    lines = board_lines(board_tree(state, list_agents()), recent_jobs(state), full=args.full)
    dim = sys.stdout.isatty()  # the hint is dim on a terminal, plain when a program reads it
    text = "\n".join("  " * d + ("\x1b[2m%s\x1b[0m" % t if dim and t == FULL_HINT else t)
                     for d, t in lines) + "\n"
    out = getattr(sys.stdout, "buffer", None)
    if out is not None:  # the user's words may be in any language: never the console's code page
        out.write(text.encode("utf-8"))
        out.flush()
    else:
        sys.stdout.write(text)
    return 0


def cmd_tick(args):
    """One watcher round for a mod: who am I, revive what died, new events, the board."""
    state = load_state()
    events, offset = read_events(args.events_from)
    out = {"role": None, "agent": None, "events": events,
           "events_offset": offset, "board": None}
    me, agents = whoami(state, args.pane, args.session)
    if me is not None:
        role, name, key, record = me
        out["role"], out["agent"] = role, name
        out["folder"] = agent_folder(role, name, key, record)
        # the orchestrator writes only in OKe's home outside the wikis, and its own memory
        out["home"] = oke_home()
        config = load_config()
        out["wiki"], out["theme"] = config["wiki_path"], config["theme"]
        out["claude_dir"] = os.path.abspath(native_path(claude_config_dir()))
        if role in ("pm", "worker", "reviewer"):
            # what the mod allows without asking `oke path-check`: home (not the wikis), the
            # memory folder, the git write areas; under a direct one it asks
            out["write_areas"] = write_areas(state, role, key, record.get("job"))
            cwd = agent_cwd(me)
            # its cwd's memory folder and, in git, the repository's shared one (all its worktrees use it)
            out["memories"] = [m.replace("\\", "/") for m in memory_dirs(cwd)] if cwd else []
        if role in ("worker", "reviewer"):  # for the status line
            out["job"] = record.get("job")
            out["seq"] = (read_header(os.path.join(out["folder"], "assignment.md")) or {}).get("seq") \
                if out["folder"] else None
        if role == "reviewer":  # the one Bash command besides read-only git it may run
            out["check_command"] = reviewer_check(record.get("job"))
        if role == "orchestrator":
            targets = [r for r in records(state) if r[0] == "pm"]
            if not (state.get("orchestrator") or {}).get("ask_gate"):
                # a mod runs here: it counts popup answers, so user-only decisions need one
                with locked():
                    s = load_state()
                    s.setdefault("orchestrator", {})["ask_gate"] = True
                    save_state(s)
        elif role == "pm":
            targets = [r for r in records(state)
                       if (r[0] == "orchestrator" and runtime().owns_orchestrator)
                       or (r[2] == key and r[0] in ("worker", "reviewer"))]
        else:
            targets = []
        # A dead agent is not revived here: the user decides (`oke revive`), as in OMC.
        for t_role, t_name, t_key, t_rec in targets:
            a = live_agent(t_rec, agents)
            if a and not t_rec.get("session") and session_of(a):  # spawn could not see it yet
                update_record(t_role, t_key, t_name, {"session": session_of(a)})
        if args.board and role in ("orchestrator", "pm"):
            out["board"] = board_tree(state, agents, key if role == "pm" else None)
            out["recent"] = recent_jobs(state, key if role == "pm" else None)
    print(json.dumps(out, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- task boundary

def answered(folder):
    """The assignment seq the report in `folder` answers, or None while it owes one. A
    `waiting` report (a subagent or a wait still runs) has not answered it yet."""
    seq = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    report = read_header(os.path.join(folder, "report.md")) or {}
    if seq is None or report.get("seq") != seq or report.get("type") not in FINAL_TYPES:
        return None
    return seq


def assignment_goal(folder):
    """The first line of an assignment's body (past its header and headings), shortened."""
    try:
        with io.open(os.path.join(folder, "assignment.md"), encoding="utf-8-sig") as f:
            text = f.read()
    except (IOError, OSError, UnicodeDecodeError):
        return ""
    body = text.split("\n---\n", 1)[1] if "\n---\n" in text else text
    for line in body.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line[:160]
    return ""


def next_work(role, name, record, open_jobs):
    """What the agent will do after the task it just answered, in words, for the
    compaction at that boundary: its unread mail, a PM's jobs still open."""
    parts = []
    mail = [t for _, t in inbox_messages(name)][:3]
    if mail:
        parts.append("mail waiting: " + " | ".join(t[:300] for t in mail))
    if role == "pm":
        for job, phase, folder in open_jobs:
            goal = assignment_goal(folder)
            parts.append("job %s is open (%s)%s" % (job, phase, ": " + goal if goal else ""))
    elif record.get("job"):
        parts.append("the PM may come back on job %s: %s" % (record["job"], (
            "a new review round of the same assignment" if role == "reviewer"
            else "review findings or a new seq of the same assignment")))
    return "; ".join(parts)


def cmd_boundary(args):
    """The assignments this PM, worker or reviewer has answered, as `job:seq`. A new
    one since the mod last looked is a task boundary, where the mod compacts when the
    context is at least `min_percent` full, keeping what `next` needs."""
    state = load_state()
    me, _ = whoami(state, args.pane, args.session)
    out = {"role": None, "answered": [], "next": "", "min_percent": load_config().get("compact_min_percent", 30)}
    if me is not None:
        role, name, key, record = me
        out["role"] = role
        if role == "pm":
            jobs = sorted(n for n, j in state["jobs"].items() if pm_owns(j, key))
            channels = [(job, pm_job_dir(job)) for job in jobs]
        elif role in ("worker", "reviewer") and record.get("job"):
            channels = [(record["job"], agent_folder(role, name, key, record))]
        else:
            channels = []
        open_jobs = []
        for job, folder in channels:
            seq = answered(folder)
            if seq is not None:
                out["answered"].append("%s:%s" % (job, seq))
            info = state["jobs"].get(job, {})
            if info.get("phase") not in (None, "done", "failed") and not info.get("held"):
                # answered and still open: the next step of that job comes back to the PM
                open_jobs.append((job, info["phase"], folder))
        if role in ("pm", "worker", "reviewer"):
            out["next"] = next_work(role, name, record, open_jobs)
    print(json.dumps(out, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- api retry

RETRYABLE_ERRORS = ("rate_limit", "overloaded", "server_error", "unknown", "")
API_RETRY_LIMIT = 20
UNKNOWN_RETRY_LIMIT = 2  # an error with no kind may be permanent: do not resubmit it for an hour


def cmd_api_retry(args):
    """The mod reports an API-error turn (or a good turn with --clear); OKe decides
    whether to retry and after how long, and gives up with a failed report."""
    state = load_state()
    me, _ = whoami(state, args.pane, args.session)
    if me is None:
        print(json.dumps({"action": "none", "role": None}))
        return 0
    role, name, key, record = me
    folder = agent_folder(role, name, key, record)
    marker = os.path.join(folder, "api-retry.json") if folder else None
    limit = int(load_config().get("api_retry_limit", API_RETRY_LIMIT))
    out = {"role": role, "agent": name, "limit": limit}
    kind = args.error or ""
    if args.clear:
        out["action"] = "cleared"
    elif kind in RETRYABLE_ERRORS and args.attempt <= (
            min(limit, UNKNOWN_RETRY_LIMIT) if kind in ("unknown", "") else limit):
        out["action"], out["delay"] = "retry", 30 * 2 ** min(max(args.attempt, 1) - 1, 4)
        out["delay"] = min(out["delay"], 300)
        if marker:
            write_json_atomic(marker, {"attempt": args.attempt, "error": kind, "delay": out["delay"]})
        print(json.dumps(out))
        return 0
    else:
        out["action"] = "give_up"
        log_event("api_gave_up %s: %s after %d attempts" % (name, kind or "error", args.attempt))
        if role == "pm":
            # A PM reports per job. A final report of the current seq still waits on
            # the user (a plan to approve): leave it, fail only the jobs owing one.
            folders = []
            for job in sorted(open_jobs(state, key)):
                seq, header, _ = pm_job_report(job)
                if seq is not None and not (header.get("seq") == seq and header.get("type") in FINAL_TYPES):
                    folders.append(pm_job_dir(job))
        else:
            # a final report the child already wrote stands: the error came after its work
            seq = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq") if folder else None
            header = (read_header(os.path.join(folder, "report.md")) or {}) if folder else {}
            done = seq is not None and header.get("seq") == seq and header.get("type") in FINAL_TYPES
            folders = [folder] if folder and not done else []
        for f_dir in folders:
            seq = (read_header(os.path.join(f_dir, "assignment.md")) or {}).get("seq")
            report = os.path.join(f_dir, "report.md")
            with io.open(report + ".tmp", "w", encoding="utf-8", newline="\n") as f:  # a wait reads it
                f.write(u"type: failed\nseq: %s\n---\n## Summary\nAPI error %s: automatic retry stopped "
                        u"after %d attempts.\n" % (seq, kind or "unknown", args.attempt))
            replace_file(report + ".tmp", report)
    if marker and os.path.exists(marker):
        os.remove(marker)
    print(json.dumps(out))
    return 0


# ---------------------------------------------------------------- status

def find_agent(record, agents, folder):
    """Find a recorded PM among live ones: by name, then pane, then session.
    A match whose cwd is not the PM's folder is someone else's work."""
    tests = (
        lambda a: record.get("agent") and a.get("name") == record.get("agent"),
        lambda a: record.get("pane") and a.get("pane_id") == record.get("pane"),
        lambda a: record.get("session") and session_of(a) == record.get("session"),
    )
    for test in tests:
        for a in agents:
            if test(a):
                if a.get("cwd") and real_dir(a["cwd"]) == real_dir(folder):
                    return a
                return None
    return None


def cmd_status(args):
    # herdr calls are slow (seconds each): make them before taking the lock, so
    # spawn and the waits do not time out on it. The agent list may then be a few
    # seconds old: an agent that just started can show as dead until the next status.
    if args.claim and not os.environ.get("OKE_RUNTIME"):
        # one runtime per OKe home, chosen by where the orchestrator starts
        want = default_runtime()
        with locked():
            current = load_state()
            if current.get("runtime") != want:
                current["runtime"] = want
                save_state(current)
    if runtime().inside():
        herdr_info = (runtime().missing(), list_agents())
        forget_gone_tabs(runtime())
    else:
        # outside the runtime's terminals nothing can be claimed or started, but the
        # state still answers (as `oke board` does); liveness unknown if unreachable
        try:
            herdr_info = ([], list_agents())
        except HerdrError:
            herdr_info = ([], None)
    with locked():
        return status_locked(args, herdr_info)


def forget_gone_tabs(rt):
    """Drop the recorded worktree tabs herdr no longer has (it restarted, or the tab closed): herdr
    reuses ids, so a later tab with one of them, maybe the user's, is never taken for OKe's. Run
    at `oke status` (the orchestrator's start) and when a PM is revived."""
    try:
        jobs = load_state()["jobs"]
    except StateError:
        return  # unreadable: `oke status` recovers it, and tabs are checked at the next start
    if not any((j.get("worktree") or {}).get("tabs") or ":t" in ((j.get("worktree") or {}).get("id") or "")
               for j in jobs.values() if j.get("phase") not in DONE_PHASES):
        return  # no tab recorded: nothing to ask herdr
    try:
        present = rt.tab_ids()
    except HerdrError:
        return
    if present is None:
        return  # no tabs in this runtime
    with locked():
        state = load_state()
        changed = False
        for j in state["jobs"].values():
            wt = j.get("worktree") or {}
            tabs = wt.get("tabs")
            if tabs is None and wt.get("id") and ":t" in wt["id"]:
                tabs = [wt["id"]]  # an older record: its id is its tab
            if tabs is None:
                continue
            kept = [t for t in tabs if t in present or ":t" not in t]  # a workspace id is not a tab
            if kept != wt.get("tabs"):
                j["worktree"]["tabs"] = kept
                changed = True
        if changed:
            save_state(state)


def own_launch(pane, agents):
    """How the orchestrator in `pane` was started, so a watcher can start it again."""
    found = {}
    # without them the orchestrator just cannot be revived; the claim still stands
    for p in runtime().processes(pane):
        if "claude" in (p.get("name") or "").lower() and p.get("argv"):
            argv = p["argv"][1:]
            # shortcut: a node-run claude has its script as the next argument; other launchers unhandled
            if os.path.basename(p["argv"][0]).lower().startswith("node") and argv:
                argv = argv[1:]
            found["argv"], found["cwd"] = strip_resume(argv), p.get("cwd")
            break
    for a in agents:
        if a.get("pane_id") == pane and session_of(a):
            found["session"] = session_of(a)
    return found


def status_locked(args, herdr_info):
    state = load_state(recover=True)
    home = oke_home()
    result = {"herdr": {"inside": runtime().inside(), "missing": []},
              "state_recovered": bool(state.get("_recovered")),
              "orchestrator_conflict": None, "pms": {}, "jobs": {}, "orphan_job_dirs": [], "kept_worktrees": []}
    # every key above (and in each job below) is always there: empty, false or null when it has nothing
    jobs_dir = os.path.join(home, "jobs")
    if os.path.isdir(jobs_dir):
        result["orphan_job_dirs"] = sorted(d for d in os.listdir(jobs_dir) if d not in state["jobs"])

    result["herdr"]["missing"], agents = herdr_info
    dead = "dead" if agents is not None else "unknown"
    agents = agents or []
    names = set(a.get("name") for a in agents if a.get("name"))
    changed = False

    for key, repo in state["pms"].items():
        record = repo.setdefault("pm", {})
        found = find_agent(record, agents, pm_dir(key)) if record else None
        if found:
            name, pane = found.get("name") or record.get("agent"), found.get("pane_id")
            if (name, pane) != (record.get("agent"), record.get("pane")):
                record["agent"], record["pane"] = name, pane
                changed = True
            # the session id does not exist yet when spawn records a fresh agent
            if session_of(found) and session_of(found) != record.get("session"):
                record["session"] = session_of(found)
                changed = True
        result["pms"][key] = {"pm": "alive" if found else (dead if record.get("agent") else "never"),
                              "agent": record.get("agent") or key, "pane": record.get("pane"),
                              "session": record.get("session"),
                              "pm_dir": pm_dir(key).replace("\\", "/"),
                              "places": repo.get("places") or []}

    for name, job in state["jobs"].items():
        key = job.get("pm")
        children = read_children(key) if key else {}
        job_agents = dict((a, "alive" if a in names else dead)
                          for a, rec in children.items() if rec.get("job") == name)
        if job.get("phase") in DONE_PHASES and (not key or key not in state["pms"]):
            cls = "closed"  # nothing to resume: its PM is gone (or it is an old OKe's job)
        elif job.get("orchestrator_job"):
            cls = "orchestrator"  # the orchestrator's own (shared-wiki curation): no PM to resume or restart
            job_agents = {}
        elif job.get("held") and job.get("phase") not in DONE_PHASES:
            cls = "held"
        elif job.get("phase") == "awaiting_approval":
            cls = "awaiting_user"
        elif result["pms"].get(key, {}).get("pm") == "alive":
            cls = "alive"
        else:
            cls = "disconnected" if dead == "dead" else "unknown"
        result["jobs"][name] = {"phase": job.get("phase"), "class": cls, "agents": job_agents, "pm": key,
                                "path": job.get("path"),
                                "pm_seq": pm_job_report(name)[0],
                                "pm_job_dir": pm_job_dir(name).replace("\\", "/"),
                                "size": job.get("size"), "direct": bool(job.get("direct")), "output": job_output(job),
                                "held": job.get("held"), "base": job.get("base"),
                                "split_from": job.get("split_from"),
                                # where it works once approved: OKe chose it with the plan
                                "workspace": (("worktree" if plan_worktree(name) else "here")
                                              if job.get("git_key") and not job.get("direct") else None)}
        # `job triage`'s size from the user's words (the PM decides `size`), and the user's "do not ask again"
        result["jobs"][name].update(size_hint=job.get("size_hint"), auto=bool(job.get("auto")))
        # its branch starts at another job's branch: its own work is after that
        result["jobs"][name].update(continues=job.get("continues"),
                                    review_base=review_base(name, job) if job.get("continues") else None,
                                    waiting_for=waits_for(state, name))

    here = runtime().whoami()
    recorded = state["orchestrator"].get("pane")
    there = [a for a in agents if a.get("pane_id") == recorded]
    orch = state["orchestrator"]
    # pane ids come back after a herdr restart: with a known name or session, the
    # agent now in that pane must be the recorded orchestrator to count as a conflict
    # (herdr may not know a fresh session yet: an agent without one there still counts)
    if recorded and recorded != here and there and (
            not (orch.get("agent") or orch.get("session")) or same_agent(orch, there[0])
            or (not orch.get("agent") and not session_of(there[0]))):
        result["orchestrator_conflict"] = recorded

    code = 0
    if args.claim:
        if result["orchestrator_conflict"]:
            code = fail("another orchestrator is alive in pane %s" % recorded)
        elif here and result["herdr"]["inside"]:
            state["orchestrator"]["pane"] = here
            state["orchestrator"].update(own_launch(here, agents))
            if os.environ.get("CLAUDE_CODE_SESSION_ID"):  # the caller's own session, which herdr may not know yet
                state["orchestrator"]["session"] = os.environ["CLAUDE_CODE_SESSION_ID"]
            if not any(a.get("pane_id") == here and a.get("name") == ORCH_NAME for a in agents):
                state["orchestrator"].update(revives=0, gave_up=False, agent=None)
            changed = True
    if changed or state.get("_recovered"):
        save_state(state)
    result["kept_worktrees"] = kept_worktrees() or []
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


# ---------------------------------------------------------------- compact hook

def compact_message():
    pane = runtime().whoami()
    if not pane:
        return ""
    sid = pane[len("session:"):] if pane.startswith("session:") else None

    def mine(rec):
        # a bg child's place is its short id; its session id is what whoami knows
        return rec.get("pane") == pane or bool(sid and rec.get("session") == sid)

    home = oke_home()
    # Read-only on purpose: a hook must not rename or rewrite state files.
    state = read_json(state_path(), None)
    if not isinstance(state, dict):
        return ""
    if (state.get("orchestrator") or {}).get("pane") == pane:
        return ("OKe: context was compacted. Re-read %s and run oke status before continuing."
                % state_path().replace("\\", "/"))
    folder = None
    note = ""
    repos = state.get("pms") or {}
    keys = set(repos) | set(j.get("pm") for j in (state.get("jobs") or {}).values() if j.get("pm"))
    for key in sorted(keys):
        if mine((repos.get(key) or {}).get("pm") or {}):
            folder = pm_dir(key)
            note = pm_jobs_note({"jobs": state.get("jobs") or {}}, key)
            break
        for name, rec in read_children(key).items():
            if mine(rec) and rec.get("job"):
                folder = os.path.join(home, "jobs", rec["job"], name)
                break
        if folder:
            break
    if not folder:
        return ""
    folder = folder.replace("\\", "/")
    return ("OKe: context was compacted. Re-read %s/assignment.md and %s/board.md before continuing.%s"
            % (folder, folder, note))


def cmd_compact_hook(args):
    try:
        message = compact_message()
    except Exception:  # a hook runs in every session; it must never break one
        message = ""
    if message:
        print(message)
    return 0


# ---------------------------------------------------------------- job

# what the user decides on first, the steps last: a long brief is cut short in the popup
BRIEF_SECTIONS = ("Workspace", "Approach", "Acceptance criteria", "Check command",
                  "Impact elsewhere", "Questions for the user", "Steps")


def job_brief(job):
    """The plan as the user reads it before approving: the job's absolute path and plan file
    first, then the plan's main sections."""
    info = load_state()["jobs"].get(job)
    if info is None:
        raise StateError("no job " + job)
    kind, value = check_spec(job)
    checked = ("checked by: `%s` (the reviewer runs it)" % value if kind == "command" else
               "checked by review only (no command): %s. The reviewer grades each acceptance criterion; "
               "no test runs" % value if kind == "none" else
               "checked by: ? (the plan names no Check command)")
    lines = ["job: %s" % job, "path: %s" % (native_path(info["path"]) if info.get("path") else "path?"),
             "plan: %s" % native_path(os.path.join(oke_home(), "jobs", job, "plan.md")), checked]
    if experiment(info) and not plan_worktree(job) and info.get("git_key"):
        lines.append("result in your checkout: the run's edits stay uncommitted there after the job is done "
                     "(nothing is committed)")
    lines.append("")
    for name in BRIEF_SECTIONS:
        ours = workspace_lines(job) if name == "Workspace" else None
        if ours:
            lines += ["## Workspace"] + ours + [""]
            continue
        text = plan_section(job, name)
        if not text or (name in ("Impact elsewhere", "Questions for the user")
                        and text.lower().startswith("none")):
            continue
        lines += ["## " + name] + brief_lines(text) + [""]
    return "\n".join(lines).rstrip("\n")


BRIEF_LINES = 40  # lines of one plan section the brief shows
BRIEF_CHARS = 300  # characters of one line, and of one line's list of names


def brief_lines(text):
    """A plan section cut to what a person reads in a popup: at most BRIEF_LINES lines, each at
    most BRIEF_CHARS characters (a long comma list says how many more it names)."""
    out = []
    lines = text.splitlines()
    for line in lines[:BRIEF_LINES]:
        if len(line) > BRIEF_CHARS:
            names = line.split(",")
            kept = ""
            for n, part in enumerate(names):
                if len(kept) + len(part) > BRIEF_CHARS:
                    if not kept:  # one long name or sentence
                        line = part[:BRIEF_CHARS] + " ..." + (" and %d more" % (len(names) - 1) if n + 1 < len(names) else "")
                    else:
                        line = kept + " ... and %d more" % (len(names) - n)
                    break
                kept += ("," if n else "") + part
        out.append(line)
    if len(lines) > BRIEF_LINES:
        out.append("... %d more lines in plan.md" % (len(lines) - BRIEF_LINES))
    return out


def caller_is_orchestrator(state, save=True):
    """Is the caller the orchestrator OKe recorded: its Claude Code session, or the runtime's place of
    its record? A new session in the recorded pane (Claude Code restarted there, or /clear) is the
    orchestrator again when no other OKe agent is there: its record takes the new session (saved
    under the lock when `save`, else only in `state`, which the caller saves). Fails closed: an
    unknown caller, or a runtime that does not answer, is not."""
    orch = state.get("orchestrator") or {}
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if sid and (orch.get("session") == sid or orch.get("pane") == "session:" + sid):
        return True
    pane = runtime().whoami()
    if not pane:
        return False
    try:
        me, agents = whoami(state, pane)
    except HerdrError:
        return False
    if me:
        return me[0] == "orchestrator"
    if pane.startswith("session:") or pane != orch.get("pane"):
        return False
    here = [a for a in agents if a.get("pane_id") == pane]
    others = [r for r in records(state) if r[0] != "orchestrator"]
    if sid and any(r[3].get("session") == sid or r[3].get("pane") == "session:" + sid for r in others):
        return False
    if here and (any(same_agent(r[3], here[0]) for r in others)
                 or here[0].get("name") not in (None, ORCH_NAME, orch.get("agent"))):
        return False  # another agent in a pane id that came back after a herdr restart
    fresh = sid or (session_of(here[0]) if here else None)
    if fresh and fresh != orch.get("session"):
        state.setdefault("orchestrator", {})["session"] = fresh
        if save:
            with locked():
                s = load_state()
                if s["orchestrator"].get("pane") == pane:
                    s["orchestrator"]["session"] = fresh
                    save_state(s)
    return True


ORCHESTRATOR_ACTIONS = {
    "phase": "only the orchestrator sets a job's phase: write your report (`type: done`) and the orchestrator "
             "moves the job",
    "auto": "only the orchestrator turns `job auto` on or off, when the user asks for it",
}


def user_decision(state, args):
    """The user-only decision this `oke job` call records, or None: plan approval (`phase working`
    from awaiting_approval, unless the job is auto, autonomy is full or the user approved it
    already and it waited), `phase failed` (giving the job up, as `job cancel`) and `auto` on."""
    info = state["jobs"].get(getattr(args, "slug", None) or "") or {}
    if args.action == "phase":
        if args.phase == "failed":
            # giving a job up, as `job cancel` (seen live: refused a cancel, an orchestrator set failed)
            return "cancel"
        if args.phase != "working" or info.get("phase") != "awaiting_approval" or info.get("auto") \
                or info.get("user_approved") or load_config().get("autonomy") == "full":
            return None
        return "approve"
    if args.action == "auto":
        # the user's own words asked for it ("don't ask"): `job triage` read them in the intake
        return None if args.off or info.get("auto_asked") else "auto"
    return None


def user_answer_missing(state, slug, decision):
    """The refusal when the orchestrator records a user's decision with no popup answer for it, or
    None. Seen live: an orchestrator approved plans without asking. The mod counts AskUserQuestion answers (`oke answered`); without a mod
    (`ask_gate` never set) nothing is checked. One answer covers the calls of one kind for one job."""
    orch = state.get("orchestrator") or {}
    if not orch.get("ask_gate"):
        return None
    seq, spent = orch.get("answers", 0), orch.get("spent") or {}
    if seq > spent.get("seq", 0):
        return None
    if seq and spent.get("seq") == seq and spent.get("job") == slug and spent.get("what") == decision:
        return None
    return ("this records a decision only the user makes, and the user has answered no popup since OKe "
            "last took one: ask them with AskUserQuestion (a popup, not a chat question), then run this again "
            "with their answer. Never decide it for them")


def spend_user_answer(slug, decision, waited=False):
    """Mark the latest popup answer used for `decision` on `slug`; a plan approval that waited
    (exit 3) stays approved for when the job is released."""
    with locked():
        state = load_state()
        orch = state.setdefault("orchestrator", {})
        if orch.get("ask_gate"):
            orch["spent"] = {"seq": orch.get("answers", 0), "job": slug, "what": decision}
        info = state["jobs"].get(slug)
        if info is not None and decision == "approve":
            if waited:
                info["user_approved"] = True
            else:
                info.pop("user_approved", None)
        save_state(state)


def cmd_answered(args):
    """The mod: the orchestrator's user answered an AskUserQuestion popup."""
    with locked():
        state = load_state()
        me, _ = whoami(state, args.pane, args.session)
        if me is None or me[0] != "orchestrator":
            print(json.dumps({"counted": False}))
            return 0
        orch = state.setdefault("orchestrator", {})
        orch["ask_gate"] = True
        orch["answers"] = orch.get("answers", 0) + 1
        save_state(state)
    print(json.dumps({"counted": True}))
    return 0


def cmd_job(args):
    if args.action == "brief":
        if args.json:  # the mod: every job awaiting approval, for the approval popup's preview
            jobs = load_state()["jobs"]
            print(json.dumps({"briefs": [{"job": j, "path": native_path(info["path"]) if info.get("path") else "",
                                     "brief": job_brief(j)}
                                    for j, info in sorted(jobs.items())
                                    if info.get("phase") == "awaiting_approval"],
                              "jobs": sorted(jobs)}))
            return 0
        if not args.slug:
            return fail("name the job")
        try:
            text = job_brief(args.slug)
        except StateError as e:
            return fail(str(e))
        out = getattr(sys.stdout, "buffer", None)
        if out is not None:
            out.write((text + "\n").encode("utf-8"))
        else:
            print(text)
        return 0
    if args.action in ORCHESTRATOR_ACTIONS:
        # only the orchestrator moves a job: a PM's report does (seen live: a PM set its own job
        # done and never reported it, so nobody archived it). The others record the user's answer.
        state = load_state()
        if not caller_is_orchestrator(state):
            return fail(ORCHESTRATOR_ACTIONS[args.action])
        decision = user_decision(state, args)
        missing = decision and user_answer_missing(state, args.slug, decision)
        if missing:
            return fail(missing)
        args.decision = decision
    if args.action == "triage":
        return cmd_triage(args.slug)
    if args.action == "plan":  # the PM, after it wrote plan.md: is it short enough to show and check
        path = os.path.join(oke_home(), "jobs", args.slug, "plan.md")
        if not os.path.isfile(path):
            return fail("job %s has no plan.md yet" % args.slug)
        too = plan_too_big(args.slug)
        if too:
            return fail(too)
        print(json.dumps({"job": args.slug, "ok": True, "bytes": os.path.getsize(path)}))
        return 0
    if args.action == "cancel":
        # only the user gives a job up: seen live, an orchestrator that could not finish a job
        # cancelled it by itself and told the user it was done
        state = load_state()
        gated = bool((state.get("orchestrator") or {}).get("ask_gate")) and caller_is_orchestrator(state)
        missing = gated and user_answer_missing(state, args.slug, "cancel")
        if missing:
            return fail(missing)
        with locked():
            code = job_locked(args)
        if code:
            return code
        if gated:
            spend_user_answer(args.slug, "cancel")
        return cancel_children(args.slug, load_state()["jobs"][args.slug].get("pm"))
    if args.action == "hold":
        with locked():
            code = job_locked(args)
        if code:
            return code
        info = load_state()["jobs"][args.slug]
        # closes its agents, drops its queued mail but not the hold notice job_locked queued
        return cancel_children(args.slug, info.get("pm"))
    key = left = None
    if args.action in ("archive", "unhold"):
        key = (load_state()["jobs"].get(args.slug) or {}).get("pm")
    if args.action == "archive":
        open_phase = archive_refusal(args.slug, load_state())
        if open_phase:
            return fail(open_phase)
    if args.action == "archive" and key:
        # a PM can forget to close a finished job's worker (seen live): archive does it,
        # before the folder moves (its next write would bring the folder back) and outside
        # the state lock, like the mail drop. Best effort: the archive happens anyway.
        try:
            _, left, refused = close_children(args.slug, key)
            left = left + refused
        except Exception:  # noqa: BLE001 - cleanup only
            left = None
        drop_job_mail(args.slug, key)
    if args.action == "clean":  # runtime and git, and only a finished job: no state lock
        return clean_job(args.slug, args.force)
    with locked():
        code = job_locked(args)
    if code in (0, 3) and getattr(args, "decision", None):
        spend_user_answer(args.slug, args.decision, waited=code == 3)
    if code == 0 and getattr(args, "drop_worktree", None):
        # a job ended with no change: nothing in its worktree to keep (`job output --no-change` checked)
        dst, info_was = args.drop_worktree
        wt = info_was["worktree"]["path"]
        # checked again now (nothing may have changed since `--no-change`): clean means only
        # byproducts (caches, logs) are left, which a plain `git worktree remove` would refuse
        clean = os.path.isdir(native_path(wt)) and job_changes(args.slug, info_was) is None
        removed, branch_left = remove_kept_worktree(args.slug, info_was, force=clean)
        if removed:
            info_was["worktree_removed"] = True
            write_json_atomic(os.path.join(dst, "job.json"), info_was)
        else:
            print("kept_worktree: %s (could not remove it: remove it with `$OKE job clean %s` when the "
                  "user says so)" % (wt, args.slug))
        if branch_left:
            print("branch_left: %s" % branch_left)
    if code == 0 and key and args.action == "unhold":
        drop_job_mail(args.slug, key, HOLD_NOTICE.split(":")[0] % args.slug)  # if the PM has not read it
    if code == 0 and left:
        print("not_closed: %s (the runtime did not close them: tell the user to close them)" % ", ".join(left))
    return code


def latest_report(job_dir, pattern):
    """(mtime, path) of the newest report.md in the job's folders matching pattern."""
    found = []
    for name in os.listdir(job_dir):
        path = os.path.join(job_dir, name, "report.md")
        if re.search(pattern, name) and os.path.isfile(path):
            found.append((os.path.getmtime(path), path))
    return max(found) if found else None


def commit_step(report):
    """True when the worker report answers an assignment with `step: commit` in its header: the
    commit (or push) of reviewed work the user asked for, which is no new work to review."""
    header = read_header(os.path.join(os.path.dirname(report), "assignment.md")) or {}
    return header.get("step") == "commit"


def review_block(job):
    """Why job `job` has no passing review of its latest work, or None: its newest review report
    says `verdict: pass` (every criterion graded a pass), and no worker reported new work after it."""
    job_dir = os.path.join(oke_home(), "jobs", job)
    review = latest_report(job_dir, r"-rv\d*$") if os.path.isdir(job_dir) else None
    worker = latest_report(job_dir, r"-w\d+$") if os.path.isdir(job_dir) else None
    if not review:
        return "job %s has no review report: done comes after a passing review" % job
    if review_verdict(review[1]) != "pass":
        return "the last review of job %s did not pass: %s" % (job, review[1].replace("\\", "/"))
    if check_spec(job)[0] == "none" and graded_block(job, review[1]):
        return graded_block(job, review[1])
    if worker and worker[0] > review[0] and not commit_step(worker[1]):
        return ("the worker of job %s reported after the last review: give the reviewer a new instruction to "
                "review it first" % job)
    return None


def review_verdict(path):
    """The verdict on the first non-empty line after the header's `---`, or None.
    Only that line counts: a finding in the body may quote `verdict: pass`."""
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except (IOError, OSError, UnicodeDecodeError):
        return None
    if "---" not in [l.strip() for l in lines]:
        return None
    body = lines[[l.strip() for l in lines].index("---") + 1:]
    first = next((l.strip() for l in body if l.strip()), "")
    m = re.match(r"^verdict:\s*(pass|changes)\b", first)
    if not m:
        return None
    if m.group(1) == "pass" and any(g not in PASS_GRADES for g in review_grades(path).values()):
        return "changes"  # a criterion PARTIAL, MISSING or fail is never a pass
    return "pass" if m.group(1) == "pass" else "changes"


# a review's `## Acceptance criteria` lines: `- <n>: VERIFIED | PARTIAL | MISSING — <evidence>`
# (an older review: `- <n>: pass | fail — <evidence>`)
# `- <n>: VERIFIED - ...`, also `AC<n>:` or `#<n>:` and bold or backticks around the number or the
# grade. The grade is the word right after the colon, in capitals (`pass`/`fail` of older reviews in
# lowercase): a restated criterion (`1. Verified users can log in - MISSING`) is never read as one.
GRADE_LINE = re.compile(r"^\s*(?:[-*+]\s+)?[*_`]*(?:AC|#)?(\d+)[*_`]*\s*:[*_`]*\s*[*_`]*"
                        r"(VERIFIED|PARTIAL|MISSING|pass|fail)(?![\w-])")
GRADE_WORD = re.compile(r"^[*_`]*(VERIFIED|PARTIAL|MISSING|pass|fail)[*_`]*$")
TABLE_NUMBER = re.compile(r"^[*_`]*(?:AC|#)?(\d+)[*_`]*$")
GRADE_FORM = "`- <n>: VERIFIED | PARTIAL | MISSING - <evidence>`, one line per criterion under `## Acceptance criteria`"
PASS_GRADES = ("verified", "pass")
GRADE_RANK = {"verified": 0, "pass": 0, "partial": 1, "missing": 2, "fail": 2}


def grade_of(line):
    """(criterion number, grade (lowercase)) of one line of a review's Acceptance criteria, or None.
    A table row (`| 1 | Login works | PARTIAL | ... |`) gives its number in the first cell and its
    grade in a cell holding only the grade word."""
    if line.strip().startswith("|"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        number = TABLE_NUMBER.match(cells[0]) if cells else None
        grades = [GRADE_WORD.match(c).group(1).lower() for c in cells[1:] if GRADE_WORD.match(c)]
        if not number or not grades:
            return None
        return int(number.group(1)), max(grades, key=GRADE_RANK.get)
    m = GRADE_LINE.match(line)
    return (int(m.group(1)), m.group(2).lower()) if m else None


def review_grades(path):
    """{criterion number: grade (lowercase)} from a review report's Acceptance criteria section; a
    criterion graded twice keeps its worst grade."""
    out = {}
    for line in (text_section(report_body(path), "Acceptance criteria") or "").splitlines():
        graded = grade_of(line)
        if graded:
            n, grade = graded
            if n not in out or GRADE_RANK[grade] > GRADE_RANK[out[n]]:
                out[n] = grade
    return out


def plan_criteria(job):
    """The numbers of plan.md's Acceptance criteria (`1. ...` or `1) ...`)."""
    return [int(n) for n in re.findall(r"^\s*(\d+)[.)]\s+\S", plan_section(job, u"Acceptance criteria"), re.M)]


def graded_block(job, review):
    """With no Check command (`none (<why>)`) the review is the check: every acceptance criterion
    of the plan must be graded VERIFIED, with its evidence. Why not, or None."""
    grades = review_grades(review)
    criteria = plan_criteria(job)
    if not criteria:
        return "plan.md of %s has no numbered Acceptance criteria for the review to grade" % job
    open_ = [n for n in criteria if grades.get(n) != "verified"]
    if open_:
        return ("job %s has no Check command, so the review is its check: criteria %s are not graded VERIFIED "
                "with evidence in %s: give the reviewer a new instruction to grade every criterion as %s"
                % (job, ", ".join(str(n) for n in open_), review.replace("\\", "/"), GRADE_FORM))
    return None


GIT_TIMEOUT = 300  # seconds for one git command OKe runs itself
TIMED_OUT = 124  # the exit code OKe gives a command it stopped at its time limit


def run_timed(argv, timeout=GIT_TIMEOUT, input=None, **kw):
    """subprocess.run with a time limit: a command still running then is killed with everything it
    started and gets exit TIMED_OUT, with what it printed so far. Output goes through temporary
    files, not pipes: a process the command left running that holds them cannot stall OKe."""
    files = {}
    for name in ("stdout", "stderr"):
        if kw.get(name) == subprocess.PIPE:
            files[name] = kw[name] = tempfile.TemporaryFile()
    if input is not None:
        files["stdin"] = kw["stdin"] = tempfile.TemporaryFile()
        kw["stdin"].write(input)
        kw["stdin"].seek(0)
    if os.name != "nt":
        kw.setdefault("start_new_session", True)  # its own process group: kill_tree stops it, not OKe
    try:
        p = subprocess.Popen(argv, **kw)
        late = False
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p)
            code, late = TIMED_OUT, True
        out = {}
        for name in ("stdout", "stderr"):
            if name in files:
                files[name].seek(0)
                out[name] = files[name].read()
        if late and "stdout" in out:
            out["stdout"] += ("\n(OKe stopped it after %d s)" % timeout).encode("utf-8")
        return subprocess.CompletedProcess(argv, code, out.get("stdout"), out.get("stderr"))
    finally:
        for f in files.values():
            f.close()


def call_timed(argv, timeout=GIT_TIMEOUT, **kw):
    """subprocess.call with a time limit: TIMED_OUT when it ran over (it is killed)."""
    try:
        return subprocess.call(argv, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return TIMED_OUT


def git_out(cwd, *args):
    """(exit code, stripped stdout) of one git command."""
    p = run_timed(["git", "-C", cwd] + list(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return p.returncode, p.stdout.decode("utf-8", "replace").strip()


GATE_PHASES = ("intake", "planning", "awaiting_approval")  # before the job's work starts


def job_branch(job, info):
    """The branch of a code job's own worktree: oke/<job>."""
    return "oke/" + job


def job_record(job):
    """(info, archive folder) of a job: its state entry (folder None), else the job.json of its
    newest archive; (None, None) when OKe knows no such job."""
    info = load_state()["jobs"].get(job)
    if info is not None:
        return info, None
    folder = archived_dir(job)
    kept = read_json(os.path.join(folder, "job.json"), None) if folder else None
    return (kept, folder) if isinstance(kept, dict) and kept else (None, None)


# An untracked byproduct line of `git status --porcelain`: Python caches only.
# a cache folder, also each file in it (`git status -uall` lists files, not the folder)
BYPRODUCT = re.compile(r"^\?\? (.*/)?(?:(?:__pycache__|\.pytest_cache)(?:/.*)?|[^/]*\.py[co])$")

def byproduct(line):
    """An untracked line of `git status --porcelain` that is never the job's work: Python
    caches, or a folder config `merge_ignore_untracked` names (another tool's state)."""
    if not line.startswith("?? "):
        return False
    path = line[3:].strip('"')
    return bool(BYPRODUCT.match(line)) or any(
        path == p or path.startswith(p.rstrip("/") + "/") for p in load_config().get("merge_ignore_untracked") or [])


# ---------------------------------------------------------------- continue a finished job

def continue_start(job, info, other):
    """Where a job that continues finished job `other` starts: its own branch oke/<job> starts
    at the tip of oke/<other> (`other`'s worktree and branch are left alone), on `other`'s base.
    Returns {commit, base}, or None after printing why not."""
    if other == job:
        fail("job %s cannot continue itself: name another job in `from oke/<job>`" % job)
        return None
    was, _ = job_record(other)
    if was is None:
        fail("job %s continues job %s, which is no job OKe knows" % (job, other))
        return None
    if was.get("phase") != "done" or not_code(was):
        fail("job %s is %s: a job continues only a done code job (an open job takes the new request as new "
             "requirements)" % (other, was.get("phase") if was.get("phase") != "done" else "not a code job"))
        return None
    if was.get("git_key") != info.get("git_key"):
        fail("job %s worked in another checkout than job %s" % (other, job))
        return None
    main = checkout_dir(info)
    mine = "refs/heads/oke/" + job
    has_mine = git_out(main, "rev-parse", "-q", "--verify", mine)[0] == 0
    if has_mine and info.get("continues") == other and info.get("start_commit"):
        # made by an earlier run: oke/<other> may be merged and deleted since
        return {"commit": info["start_commit"], "base": info.get("base") or was.get("base")}
    code, tip = git_out(main, "rev-parse", "-q", "--verify", "refs/heads/oke/%s^{commit}" % other)
    if code != 0:
        fail("branch oke/%s of job %s is gone (merged and deleted?): plan job %s with its own worktree from "
             "the base branch, without `from oke/%s`" % (other, other, job, other))
        return None
    if has_mine:
        if git_out(main, "merge-base", "--is-ancestor", tip, mine)[0] != 0:
            fail("branch oke/%s exists and does not start at oke/%s: report a question" % (job, other))
            return None
    return {"commit": tip, "base": was.get("base")}


def review_base(job, info, tip=None):
    """Where a continuing job's own work starts below `tip` (default: its branch's tip): its
    start_commit while that is below the tip, else (a rebase by hand moved the branch) where the
    branch leaves its base branch. None for a job that continues nothing."""
    if not info.get("continues") or not info.get("git_key"):
        return None
    main = checkout_dir(info)
    tip = tip or git_out(main, "rev-parse", "-q", "--verify", "refs/heads/oke/%s^{commit}" % job)[1]
    start = info.get("start_commit")
    if not tip:
        return start
    if start and git_out(main, "merge-base", "--is-ancestor", start, tip)[0] == 0:
        return start
    if info.get("base"):
        code, fork = git_out(main, "merge-base", "refs/heads/" + info["base"], tip)
        if code == 0 and fork:
            return fork
    return start


def kill_tree(p):
    """Stop a process and everything it started."""
    try:
        if os.name == "nt":
            call_timed(["taskkill", "/F", "/T", "/PID", str(p.pid)], 60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        p.kill()
    except OSError:
        pass
    try:
        p.wait(60)
    except subprocess.TimeoutExpired:
        pass


def plan_section(job, name):
    try:
        with io.open(os.path.join(oke_home(), "jobs", job, "plan.md"), encoding="utf-8") as f:
            text = f.read()
    except (IOError, OSError, ValueError):
        return ""
    m = re.search(r"^## " + re.escape(name) + r"[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


# `none (<why>)`, `` `none` (<why>) `` or `` `none (<why>)` ``: no command checks the job
NO_CHECK = re.compile(r"^`?none(?![\w-])", re.I)  # a Check command section whose first line starts so


def check_spec(job):
    """("command", <the command>) for the first backticked span of plan.md's Check command
    section; ("none", <why>) when its first line is `none (<why>)`: the review alone checks the
    job; (None, None) when it names neither."""
    section = plan_section(job, u"Check command")
    first = next((l.strip() for l in section.splitlines() if l.strip()), "")
    if NO_CHECK.match(first):  # never a command, whatever its reason holds
        return "none", none_reason(first)
    m = re.search(r"`([^`]+)`", section)
    return ("command", m.group(1).strip()) if m else (None, None)


def none_reason(line):
    """The <why> of a `none (<why>)` line: what its first parentheses hold (backticks and nested
    parentheses kept); text after them is left out. "" when it gives none."""
    start = line.find("(")
    if start < 0:
        return ""
    depth = 0
    for i in range(start, len(line)):
        depth += {"(": 1, ")": -1}.get(line[i], 0)
        if depth == 0:
            return line[start + 1:i].strip()
    return line[start + 1:].strip().rstrip("`").strip()


def untracked_work(cwd):
    code, out = git_out(cwd, "status", "--porcelain")
    return [l[3:] for l in out.splitlines() if l.startswith("?? ") and not byproduct(l)] if code == 0 else []


def is_link(path):
    """A symbolic link, or on Windows a junction: never followed when OKe removes a folder."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def drop_link(path):
    """Remove a link itself, never what it points to."""
    try:
        os.rmdir(path)  # a junction or a folder link on Windows: rmdir removes only the link
    except OSError:
        os.unlink(path)


def safe_rmtree(top):
    """shutil.rmtree that never goes through a link or junction: a link inside is removed as a link."""
    if is_link(top):
        try:
            drop_link(top)
        except OSError:
            pass
        return
    if not os.path.isdir(top):
        return
    for name in os.listdir(top):
        path = os.path.join(top, name)
        try:
            if is_link(path):
                drop_link(path)
            elif os.path.isdir(path):
                safe_rmtree(path)
            else:
                try:
                    os.remove(path)
                except OSError:
                    os.chmod(path, 0o666)  # git's objects are read-only on Windows
                    os.remove(path)
        except OSError:
            pass
    try:
        os.rmdir(top)
    except OSError:
        pass


def worktree_admins(repo):
    """git's record folders of a repository's linked worktrees (<common dir>/worktrees/*)."""
    code, common = git_out(repo, "rev-parse", "--git-common-dir")
    if code != 0:
        return []
    common = native_path(common)
    if not os.path.isabs(common):
        common = os.path.join(repo, common)
    return glob.glob(os.path.join(common, "worktrees", "*"))


def forget_worktree(where, admins):
    """Remove git's record of the worktree at `where` once its folder is gone: only that one (never
    `git worktree prune`, which would forget the user's other worktrees on a drive not mounted now)."""
    if os.path.isdir(where):
        return
    mine = normalize_path(os.path.join(where, ".git"))
    for admin in admins:
        admin = native_path(admin)
        if os.path.basename(os.path.dirname(os.path.normpath(admin))) != "worktrees":
            continue
        try:
            with io.open(os.path.join(admin, "gitdir"), encoding="utf-8") as f:
                back = f.read().strip()
        except (IOError, OSError):
            continue
        if normalize_path(native_path(back)) == mine:
            safe_rmtree(admin)


PLAN_MAX_BYTES = 20000
PLAN_MAX_LINE = 2000


def plan_too_big(job):
    """Why plan.md is too big to show or check (over 20 KB, or a line over 2,000 characters), or None."""
    path = os.path.join(oke_home(), "jobs", job, "plan.md")
    try:
        size = os.path.getsize(path)
        with io.open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except (IOError, OSError):
        return None
    hint = "Shorten it: name folders or patterns instead of listing every file"
    if size > PLAN_MAX_BYTES:
        return "plan.md of %s is %d KB; a plan is at most %d KB. %s" % (job, size // 1000, PLAN_MAX_BYTES // 1000, hint)
    for n, line in enumerate(lines, 1):
        if len(line) > PLAN_MAX_LINE:
            return ("line %d of plan.md of %s has %d characters; a line is at most %d. %s"
                    % (n, job, len(line), PLAN_MAX_LINE, hint))
    return None


# Phases that pass a user gate may only be entered from the phase before that gate
# (or stay). Not proof of a user's approval, but a PM or an orchestrator slip cannot
# skip the approval step. Phases not listed here are free.
# Job sizes, which the PM decides while planning. small: a subagent does the work;
# normal: a worker pane, a review subagent; large: worker and reviewer panes
SIZES = ("small", "normal", "large")
# state.json from before the rename kept a "lane" with the old names
OLD_LANES = {"trivial": "small", "small": "normal", "normal": "large", "research": "research"}
# What a job hands over (its output), apart from where it works:
#   code    a git job's change, in its checkout or its own worktree
#   files   a direct job's folder (outside git), changed in place: no branch
#   result  an answer or a run's outputs: an answer (the PM investigated and nothing needs to
#           change: `job answer`, no plan, approval or worker), or an experiment in a worktree
#           whose edits never reach the main branch
OUTPUTS = ("code", "result")  # the ones `job output` sets: files comes from the path


def is_answer(info):
    """A job that ends with the PM's answer and changes nothing: `job answer`, or a job an older OKe
    saved with size research. Such a job stops being one when its PM plans a change for it: `job size`
    then replaces `research` with the planned size (and `job answer --undo` drops it)."""
    return bool(info.get("answer")) or info.get("size") == "research"


def job_output(info):
    """code, files or result. An answer -> result; jobs saved before outputs: direct -> files."""
    if is_answer(info):
        return "result"
    if info.get("direct"):
        return "files"
    return info.get("output") or "code"


def not_code(info):
    return job_output(info) != "code"


def experiment(info):
    """A result job with a worker: its result stays uncommitted where its plan's `## Workspace`
    puts it (not a job the user ended with no change: it made nothing to keep)."""
    return not is_answer(info) and job_output(info) == "result" and not info.get("no_change")


def experiment_none(job, info):
    """Why an experiment's plan cannot go on: its Check command is `none` (the command is the
    experiment's run), or None. Checked at every phase its plan is approved, worked or ended on."""
    if experiment(info) and check_spec(job)[0] == "none":
        return ("job %s is an experiment: its Check command is the run, so it cannot be `none`: give the PM "
                "`kind: plan` to name the command that runs it" % job)
    return None


def place_lines(job):
    """The `## Workspace` section without its Continues and Results lines (they name files, which
    may contain oke/<job> too), or None."""
    section = plan_place(job)
    if section is None:
        return None
    return "\n".join(l for l in section.splitlines() if not FILE_LINE.match(l))


def plan_own_worktree(job):
    """Does the job's plan give it its own worktree (its `## Workspace` section names its branch
    by its whole name: oke/fix is not in oke/fix-a)?"""
    return bool(re.search(r"oke/%s(?![a-z0-9-])" % re.escape(job), place_lines(job) or ""))


def plan_continues(job):
    """The finished job whose branch the plan's worktree starts from (`from oke/<name>` in its
    `## Workspace` section), or None."""
    m = CONTINUES.search(place_lines(job) or "")
    return m.group(1).lower() if m else None


def plan_worktree(job):
    """Does the job work in a worktree of its own? OKe's choice (`workspace.json`) when it made
    one, else what an older plan's `## Workspace` says."""
    chosen = read_json(workspace_path(job), None)
    if isinstance(chosen, dict) and chosen.get("mode") in WORKSPACE_MODES:
        return chosen["mode"] == "worktree" or bool(plan_continues(job))
    return plan_own_worktree(job)


WORKSPACE_MODES = ("here", "worktree")


def workspace_path(job):
    return os.path.join(oke_home(), "jobs", job, "workspace.json")


def choose_workspace(state, job):
    """Where git job `job` works, from facts: {"mode": "here" | "worktree", "why", "user_files"}.
    The user's own words win (`job new --workspace`, or their answer at the approval), then
    config `workspace`; a linked worktree the user named is worked in; a job that goes on from
    an earlier one, or one that shares its checkout with another open job, gets a worktree; a
    checkout with uncommitted files of the user's gets one too, and the approval asks (it may
    go on with them in place instead); a clean checkout is worked in."""
    info = state["jobs"][job]
    said = info.get("workspace_said")
    if said in WORKSPACE_MODES:
        files = sorted(set(p for _, p in dirty_paths(native_path(info["path"])) or [])) \
            if said == "here" and info.get("path") else []
        return {"mode": said, "why": "you said so", "user_files": files}
    if plan_continues(job):
        return {"mode": "worktree", "why": "it goes on from job %s's branch" % plan_continues(job),
                "user_files": []}
    main = repo_dir(info["git_key"]) if info.get("git_key") else None
    if main and normalize_path(info.get("path") or "") != normalize_path(main):
        return {"mode": "here", "why": "it is the linked worktree you named", "user_files": []}
    if load_config().get("workspace") == "worktree":
        return {"mode": "worktree", "why": "config.json `workspace` is worktree", "user_files": []}
    path = normalize_path(info.get("path") or "")
    others = sorted(n for n, j in state["jobs"].items()
                    if n != job and j.get("phase") not in DONE_PHASES and not is_answer(j) and not j.get("direct")
                    and normalize_path(j.get("path") or "") == path)
    if others:
        return {"mode": "worktree", "why": "job %s is open in the same checkout" % others[0], "user_files": []}
    dirty = dirty_paths(native_path(info["path"])) or []
    files = sorted(set(p for _, p in dirty))
    if files:
        return {"mode": "worktree", "why": "you have uncommitted files there", "user_files": files}
    return {"mode": "here", "why": "the checkout has no uncommitted files and no other open job",
            "user_files": []}


def record_workspace(state, job, choice=None):
    """Write the job's workspace.json: `choice` (the user's answer at the approval: here or
    worktree), else what choose_workspace finds. The answer `here` over the user's uncommitted
    files goes on with them: they become the job's Continues files."""
    found = choose_workspace(state, job)
    if choice in WORKSPACE_MODES and choice != found["mode"]:
        found = dict(found, mode=choice, why="you chose it at the approval")
    if choice == "here" and found["user_files"]:
        found["continues"] = found["user_files"]  # "continue here": the user's files are the job's too
    write_json_atomic(workspace_path(job), found)
    return found


def workspace_lines(job):
    """The brief's `## Workspace` from OKe's choice, or None (an older plan: its own section)."""
    chosen = read_json(workspace_path(job), None)
    if not isinstance(chosen, dict) or chosen.get("mode") not in WORKSPACE_MODES:
        return None
    files = chosen.get("user_files") or []
    shown = ", ".join(files[:10]) + (" and %d more" % (len(files) - 10) if len(files) > 10 else "")
    if plan_worktree(job):
        lines = ["new worktree (branch oke/%s): %s" % (job, chosen.get("why"))]
        if files:
            lines.append("your uncommitted files stay as they are: %s" % shown)
            lines.append("ask: approve as is, or `continue here` (the job works in your checkout and goes on "
                         "with these files)")
    else:
        lines = ["in place, in this checkout: %s" % chosen.get("why")]
        if chosen.get("continues"):
            lines.append("goes on with your uncommitted files: %s" % shown)
        elif files:
            lines.append("your uncommitted files stay yours (a commit you ask for holds only the job's own changes): %s" % shown)
            lines.append("ask: approve as is, or `continue here` (the job goes on with these files)")
    return lines


# a plan's worktree that starts from another job's branch: `new worktree (branch oke/b, from oke/a)`
CONTINUES = re.compile(r"\bfrom\s+`?oke/([a-z][a-z0-9-]{0,23})(?![a-z0-9-])`?", re.I)


# a plan's work-place section
PLACE_SECTION = re.compile(r"^## Workspace[^\n]*\n(.*?)(?=^## |\Z)", re.M | re.S)
# its lines naming files: the user's uncommitted work the job goes on with, the result files
FILE_LINE = re.compile(r"^\s*(Continues|Results)\s*:\s*(.*)$", re.M | re.I)


def plan_place(job):
    """The text of the job's `## Workspace` section, or None."""
    try:
        with io.open(os.path.join(oke_home(), "jobs", job, "plan.md"), encoding="utf-8") as f:
            section = PLACE_SECTION.search(f.read())
    except (OSError, ValueError):
        return None
    return section.group(1) if section else None


def plan_files(job, name):
    """The files or folders the plan's `## Workspace` line `<name>: <path>, <path>` names
    (`Continues` or `Results`), relative with forward slashes; [] for none or no such line.
    Continues: the user's files the job goes on with, when they chose that at the approval."""
    if name.lower() == "continues":
        chosen = read_json(workspace_path(job), None)
        if isinstance(chosen, dict) and chosen.get("mode") in WORKSPACE_MODES:
            return [rel_path(p) for p in chosen.get("continues") or []]
    for m in FILE_LINE.finditer(plan_place(job) or ""):
        if m.group(1).lower() == name.lower():
            value = m.group(2).strip()
            if value.lower().startswith("none") or not value:
                return []
            names = [rel_path(p.strip().strip("`\"'")) for p in value.split(",")]
            return [n for n in names if n]
    return []


def rel_path(p):
    """A path as OKe compares a job's files: forward slashes, no `./`, no slash at either end."""
    p = (p or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:].lstrip("/")
    return p.strip("/")


def path_key(p):
    """What two paths compare by: Windows file names do not differ by case."""
    return p.lower() if os.name == "nt" else p


def dirty_paths(cwd):
    """Every path `git status` shows changed in a checkout: tracked changes (both paths of a rename),
    each untracked file (ignored ones left out), as [(status, path)] relative with forward
    slashes; None when git fails."""
    try:
        p = run_timed(["git", "-C", cwd, "-c", "core.quotepath=off", "status", "--porcelain", "-z", "-uall"],
                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    if p.returncode != 0:
        return None
    fields, out, i = p.stdout.decode("utf-8", "replace").split("\0"), [], 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        out.append((entry[:2], entry[3:].rstrip("/")))
        if "R" in entry[:2] or "C" in entry[:2]:
            if i < len(fields) and fields[i]:
                out.append((entry[:2], fields[i].rstrip("/")))
            i += 1
    return out


def checkout_dir(info):
    """The checkout a git job's path names: the main checkout, or a linked worktree the user named.
    A job works there unless it has a worktree of its own."""
    if info.get("path") and not info.get("direct"):
        return native_path(info["path"])
    return native_path(repo_dir(info["git_key"]))


PHASE_FROM = {
    "planning": ("intake", "planning", "awaiting_approval", "working", "reviewing"),
    "working": ("awaiting_approval", "working", "reviewing"),
    "done": ("working", "reviewing", "done"),
}


# ---------------------------------------------------------------- interview

DIMENSIONS = (("goal", 0.40), ("constraints", 0.30), ("criteria", 0.30))
INTERVIEW_THRESHOLD = 0.2  # ambiguity at or below this ends the interview
INTERVIEW_MAX_ROUNDS = 10
STALL_ROUNDS, STALL_BAND = 3, 0.05
CHALLENGES = {3: "contrarian", 5: "simplifier"}  # round -> one-time challenge question


def interview_path(job):
    return os.path.join(oke_home(), "jobs", job, "interview.json")


def ambiguity(scores):
    return round(1 - sum(scores[name] * weight for name, weight in DIMENSIONS), 3)


def clarity(value):
    """An interview score: how clear one dimension of the request is, from 0 to 1."""
    try:
        score = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("%r is not a score: give how clear it is, a number from 0 (unknown) to 1 "
                                         "(clear), e.g. 0.3; the words go in the intake" % value)
    if not 0 <= score <= 1:
        raise argparse.ArgumentTypeError("%s is not between 0 and 1" % value)
    return score


def interview_problem(job):
    """Why job `job` may not start planning yet, or None."""
    data = read_json(interview_path(job), None)
    if not isinstance(data, dict) or not data.get("done"):
        return ("job %s has no finished interview: run `$OKE interview %s --goal <0..1> --constraints "
                "<0..1> --criteria <0..1>` (how clear each is, a score) until it says done" % (job, job))
    return None


def cmd_interview(args):
    """One round of the intake interview: record the orchestrator's clarity scores
    (and the question just answered), compute ambiguity, say what to ask next."""
    path = interview_path(args.job)
    if args.job != slug(args.job) or not os.path.isdir(os.path.dirname(path)):
        return fail("unknown job: %s (run `$OKE job new` first)" % args.job)
    scores = {}
    for name, _ in DIMENSIONS:
        value = getattr(args, name)
        if not 0.0 <= value <= 1.0:
            return fail("--%s must be between 0 and 1" % name)
        scores[name] = value
    config = load_config()
    try:
        threshold = float(config.get("interview_threshold", INTERVIEW_THRESHOLD))
        max_rounds = int(config.get("interview_max_rounds", INTERVIEW_MAX_ROUNDS))
    except (TypeError, ValueError):
        return fail("interview_threshold / interview_max_rounds in config.json must be numbers")
    data = read_json(path, None)
    if not isinstance(data, dict) or data.get("reason") in TRIAGE_SKIPS and not data.get("rounds"):
        data = {"rounds": [], "done": False}  # `job triage` skipped it, but the request is unclear after all
    if data.get("done"):
        return fail("the interview of %s is already done (%s)" % (args.job, data.get("reason")))
    number = len(data["rounds"])  # round 0 scores the user's first request, no question
    amb = ambiguity(scores)
    data["rounds"].append({"round": number, "scores": scores, "ambiguity": amb,
                           "question": args.question, "answer": args.answer})
    if amb <= threshold:
        reason = "clear"
    elif args.stop:
        reason = "user_stop"
    elif number >= max_rounds:
        reason = "round_cap"
    else:
        reason = None
    data.update(done=reason is not None, reason=reason, threshold=threshold)
    write_json_atomic(path, data)
    last = [r["ambiguity"] for r in data["rounds"][-STALL_ROUNDS:]]
    out = {"job": args.job, "round": number, "ambiguity": amb, "threshold": threshold,
           "scores": scores, "done": data["done"], "reason": reason,
           # the weakest dimension weighs most: it is what the next question is about
           "weakest": min(DIMENSIONS, key=lambda d: (scores[d[0]] - 1) * d[1])[0],
           "stalled": len(last) == STALL_ROUNDS and max(last) - min(last) <= STALL_BAND,
           "challenge": None if reason else CHALLENGES.get(number)}
    print(json.dumps(out, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- triage

# A first look at the user's words, so the orchestrator follows facts, not a judgement: how big the
# request looks (the PM may still choose another size) and whether it names something concrete.
SMALL_PREFIX = re.compile(r"^\s*(?:quick|simple|tiny|minor|small|just|only)\s*:", re.I)
LARGE_SIGNAL = re.compile(u"\\b(?:refactor\\w*|migrat\\w*|architect\\w*|redesign\\w*|rewrite)\\b|"
                          u"\\b(?:entire|whole) (?:codebase|code base|repo(?:sitory)?|project)\\b|"
                          u"리팩터|리팩토링|마이그레이션|아키텍처|재설계|전체|구조(?!체)", re.I)
SMALL_SIGNAL = re.compile(u"\\b(?:typos?|renam\\w*|one[- ]liner|one[- ]line)\\b|"
                          u"오타|이름\\s*(?:을|만)?\\s*바꿔|이름\\s*변경|한\\s*줄|간단히|간단한", re.I)
LARGE_WORDS, SMALL_WORDS = 200, 50
# a path: starts at the top, home, here or a drive letter, or has 2+ separators, or ends in a file name
PATH_LIKE = re.compile(r"(?<![\w.~:/\\-])(?:[A-Za-z]:[\\/]|~[\\/]|\.{1,2}[\\/]|[\\/])?[\w.~-]+(?:[\\/][\w.~-]*)+")
PATH_START = re.compile(r"^(?:[A-Za-z]:[\\/]|~[\\/]|\.{1,2}[\\/]|[\\/][\w.~-])")
NOT_PATHS = frozenset(["ui/ux", "client/server", "input/output", "read/write", "on/off", "and/or", "yes/no",
                       "i/o", "either/or", "w/o", "true/false", "front/back", "pros/cons", "tcp/ip"])
# a framework or product name, not a file the user means
NOT_FILES = frozenset(["node.js", "vue.js", "next.js", "nuxt.js", "react.js", "angular.js", "express.js",
                       "nest.js", "three.js", "chart.js", "ember.js", "backbone.js", "svelte.js", "deno.js",
                       "asp.net", "ado.net", "vb.net", "socket.io", "math.js", "moment.js", "d3.js"])
FILE_LIKE = re.compile(r"\b[A-Za-z_][\w-]+\.(?:[a-z]{2,5}|[ch]|[A-Z]{2,4})\b")


def path_anchor(words):
    for m in PATH_LIKE.finditer(words):
        text = m.group(0).rstrip(".,;:!?)")
        if text.lower() in NOT_PATHS or "://" in words[m.start():m.end() + 3]:
            continue
        parts = [s for s in re.split(r"[\\/]", text) if s]
        if PATH_START.match(text) or len(re.findall(r"[\\/]", text.rstrip("/\\"))) >= 2 \
                or re.search(r"\.\w{1,5}$", parts[-1] if parts else ""):
            return text
    return None


def file_anchor(words):
    for m in FILE_LIKE.finditer(words):
        if m.group(0).lower() not in NOT_FILES:
            return m.group(0)
    return None


ANCHORS = (  # (kind, pattern or function): something concrete the PM can start from
    ("path", path_anchor),
    ("file", file_anchor),
    # code, a call, camelCase with 2+ humps, snake_case, a::b
    ("symbol", re.compile(r"`[^`\n]+`|\b[A-Za-z_]\w*\(\)|\b[a-z]+(?:[A-Z][a-z0-9]+){2,}\b|"
                          r"\b\w*[A-Za-z]_[A-Za-z]\w*\b|\b\w+::\w+")),
    ("error", re.compile(r"\b\w*(?:Error|Exception)\b|Traceback|\berror:|\bE\d{3,5}\b|exit (?:code|status) \d+")),
    ("command", re.compile(r"\b(?:(?:npm|pnpm|yarn) (?:run|test|install|build|i)|npx \w+|pytest|cargo \w+|"
                           r"go (?:test|build|run|vet)|make (?:test|build|check|all|install|lint)|"
                           r"python3? (?:-m \w+|\S+\.py)|node \S+\.[cm]?js|(?:ba)?sh \S+\.sh|pip3? install|"
                           r"git (?:status|diff|log|commit|push|pull|merge|rebase|checkout|branch|clone|stash|"
                           r"reset|add|show|fetch|cherry-pick|bisect|blame)|mvn \w+|gradle \w+|dotnet \w+|"
                           r"docker \w+|kubectl \w+)\b")),
    ("url", re.compile(r"https?://\S+")),
    ("issue", re.compile(r"(?<![\w&])#\d+\b")),
)
NUMBERED_STEP = re.compile(r"^\s*\d+[.)]\s+\S", re.M)
# only the explicit phrases: "자동으로 저장되게" or "알아서 잘" asks for a feature or for care, not for no questions
# said to the agent: "확인 없이 삭제되는 버그" or "deletes files without asking" describes the program
AUTO_ASKED = re.compile(u"묻지\\s*말고|물어보지\\s*말고|확인\\s*없이\\s*(?:바로\\s*)?(?:진행|해|고쳐|처리)|승인\\s*없이\\s*(?:바로\\s*)?진행|"
                        u"\\bno need to ask\\b|\\bdon[’']?t ask me\\b|\\bdo not ask me\\b|"
                        u"\\bwithout asking me\\b", re.I)
TRIAGE_SKIPS = ("anchored", "small")  # interview.json reasons for an interview `job triage` skipped


def size_hint(words):
    """(small | normal | large, why) from the user's words alone: an escape prefix (quick:, just:, ...),
    large signals or more than LARGE_WORDS words, small signals or at most SMALL_WORDS words."""
    count = len(words.split())
    if SMALL_PREFIX.match(words):
        return "small", "starts with %s" % words.strip().split(":", 1)[0].lower() + ":"
    m = LARGE_SIGNAL.search(words)
    if m:
        return "large", "says %s" % m.group(0)
    if count > LARGE_WORDS:
        return "large", "%d words" % count
    m = SMALL_SIGNAL.search(words)
    if m:
        return "small", "says %s" % m.group(0)
    if count <= SMALL_WORDS:
        return "small", "%d words" % count
    return "normal", "%d words" % count


def anchors_in(words):
    """The concrete things the user's words name: [{"kind", "text"}], at most one per kind."""
    found = []
    for kind, pattern in ANCHORS:
        if callable(pattern):
            text = pattern(words)
        else:
            m = pattern.search(words)
            text = m.group(0) if m else None
        if text:
            found.append({"kind": kind, "text": text.strip()[:80]})
    if len(NUMBERED_STEP.findall(words)) >= 2:
        found.append({"kind": "steps", "text": "%d numbered steps" % len(NUMBERED_STEP.findall(words))})
    return found


def triage(words):
    hint, why = size_hint(words)
    anchors = anchors_in(words)
    return {"size_hint": hint, "why": why, "anchors": anchors,
            # an interview whenever the words name nothing concrete, whatever their size
            "interview": not anchors,
            "auto_asked": bool(AUTO_ASKED.search(words))}


def cmd_triage(job):
    """`job triage`: size hint and anchors from intake.md's User's words, recorded on the job. A
    request that needs no interview gets a finished one, so planning may start."""
    try:
        with io.open(os.path.join(oke_home(), "jobs", job, "intake.md"), encoding="utf-8-sig") as f:
            words = (text_section(f.read(), u"User's words") or "").strip()
    except (IOError, OSError, UnicodeDecodeError):
        words = ""
    if not words:
        return fail("job %s: write intake.md with the user's words under `## User's words` first" % job)
    out = dict(triage(words), job=job)
    with locked():
        state = load_state()
        if job not in state["jobs"]:
            return fail("unknown job: %s" % job)
        state["jobs"][job].update(size_hint=out["size_hint"], anchors=[a["kind"] for a in out["anchors"]],
                                  auto_asked=out["auto_asked"])
        save_state(state)
    data = read_json(interview_path(job), None)
    asked = isinstance(data, dict) and data.get("rounds")
    if not out["interview"] and not asked:
        write_json_atomic(interview_path(job), {"rounds": [], "done": True, "reason": "anchored"})
    elif out["interview"] and not asked and isinstance(data, dict) and data.get("reason") in TRIAGE_SKIPS:
        os.remove(interview_path(job))  # new words that name nothing concrete: the interview runs
    print(json.dumps(out, ensure_ascii=False))
    return 0


def archived_dirs(job):
    """The archive folders of `job`, oldest first."""
    return sorted(d for d in glob.glob(os.path.join(oke_home(), "archive", glob.escape(job) + "-*"))
                  if re.match(re.escape(job) + r"-\d{8}-\d{6}$", os.path.basename(d)))


def archived_dir(job):
    """The newest archive folder of `job`, or None."""
    found = archived_dirs(job)
    return found[-1] if found else None


def kept_worktree(kept):
    """The worktree an archived job left for the user (a code job's branch, an
    experiment's outputs, one a no-change end could not remove), or None."""
    wt = (kept.get("worktree") or {}).get("path") if isinstance(kept, dict) else None
    if wt and not kept.get("worktree_removed") and os.path.isdir(native_path(wt)):
        return wt
    return None


def kept_worktrees():
    """[{job, path, branch, done}] of archived jobs whose worktree is still there for the user
    (newest archive of a name wins). `branch`: oke/<job> while it exists (else None); `done`:
    the job finished (a cancelled job's worktree is kept too). A done code job with a branch is
    one a new request may continue."""
    out = {}
    for path in sorted(glob.glob(os.path.join(oke_home(), "archive", "*", "job.json")),
                       key=lambda p: os.path.basename(os.path.dirname(p))[-15:]):
        kept = read_json(path, {})
        wt = kept_worktree(kept)
        if not wt:
            continue
        job = re.sub(r"-\d{8}-\d{6}$", "", os.path.basename(os.path.dirname(path)))
        branch = None
        if kept.get("git_key") and not not_code(kept):
            main = native_path(repo_dir(kept["git_key"]))
            if git_out(main, "rev-parse", "-q", "--verify", "refs/heads/oke/" + job)[0] == 0:
                branch = "oke/" + job
        out[normalize_path(wt)] = {"job": job, "path": wt, "branch": branch, "done": kept.get("phase") == "done"}
    return sorted(out.values(), key=lambda k: k["job"])


def worktree_near(rt, info):
    """The pane whose workspace a job's worktree tab opens in: the caller's when it is the
    job's PM, else the PM's recorded pane while it is still the PM's (pane ids come back after
    a restart: its terminal must match the recorded one), else the caller's, else None."""
    here = rt.whoami() if rt.inside() else None
    state = load_state()
    try:
        me = whoami(state, here)[0] if here else None
    except HerdrError:
        me = None
    if me and me[0] == "pm" and me[2] == info.get("pm"):
        return here
    record = (state["pms"].get(info.get("pm")) or {}).get("pm") or {}
    stored = record.get("pane")
    try:
        if stored and (rt.place_id(stored) == record["terminal"] if record.get("terminal")
                       else rt.place_exists(stored)):
            return stored  # a terminal id is never reused: that pane is still the PM's
    except HerdrError:
        pass  # herdr did not answer: as if the pane were gone
    return here


def own_places(info):
    """The tab and workspace ids OKe opened for a job's worktree and herdr still had when OKe last
    looked (`tabs`; an older record without it: its `id`). A tab id dropped from `tabs` is never
    OKe's again, even when the stored `id` names it."""
    wt = info.get("worktree") or {}
    if "tabs" not in wt:
        return [wt["id"]] if wt.get("id") else []
    return [t for t in wt["tabs"] if t] + ([wt["id"]] if wt.get("id") and ":t" not in wt["id"] else [])


def close_worktree_places(rt, main, wt, own=()):
    """Close the tabs and the workspace OKe opened for the worktree at `wt` (ids in `own`, see
    own_places) whose panes all sit in it: a tab the user opened there stays, and so does one
    whose id herdr gave to another tab after a restart. The folder stays."""
    closed = rt.worktree_places(main, wt, own)
    for wid in closed:
        rt.worktree_remove(wid)
    return closed


def remove_kept_worktree(job, kept, force):
    """Remove a finished job's worktree (when it is still there) and its branch. With force (no
    change was checked, or the user said to throw it away, or the branch is in its base) the
    branch goes even when git calls it unmerged; otherwise only with -d. Returns (removed,
    branch_left)."""
    wt = native_path(kept["worktree"]["path"]) if (kept.get("worktree") or {}).get("path") else None
    main = native_path(repo_dir(kept["git_key"]))
    branch = job_branch(job, kept)
    if wt and os.path.isdir(wt):
        # through the runtime first: herdr closes the worktree's tab and the panes in it (on
        # Windows git cannot delete a folder a shell still sits in). Found by its path, never
        # by the stored id: herdr reuses ids, and that id may be another job's tab now. The
        # runtime removes the folder once the closed panes let go of it
        try:
            rt = runtime()
            close_worktree_places(rt, main, wt, own=own_places(kept))
            rt.worktree_remove(force=force, path=wt, repo=main)
        except HerdrError:
            pass  # herdr did not answer, or git refused: git is asked once more below
    if wt and os.path.isdir(wt):
        try:
            runtime_bg.git_worktree_remove(wt, main, force=force)
        except HerdrError:
            pass
    if wt:
        forget_worktree(wt, worktree_admins(main))
    if wt and os.path.isdir(wt):
        return False, None
    call_timed(["git", "-C", main, "branch", "-q", "-D" if force else "-d", branch],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    left = git_out(main, "rev-parse", "-q", "--verify", "refs/heads/" + branch)[0] == 0
    return True, branch if left else None


def clean_job(job, force=False):
    """`job clean <job>`: remove a finished job's worktree and branch (the user said so). An
    experiment's edits are thrown away; a code job's branch that is not in its base branch,
    or a worktree with uncommitted files, goes only with --force (the user agreed). What
    the user removed already counts as clean."""
    info, folder = job_record(job)
    if info is None:
        return fail("job %s is no job OKe knows" % job)
    for d in reversed(archived_dirs(job) if folder else []):  # the newest archive of that name that had a worktree
        kept = read_json(os.path.join(d, "job.json"), None)
        if isinstance(kept, dict) and (kept.get("worktree") or {}).get("path"):
            info, folder = kept, d
            break
    if folder is None and info.get("phase") not in DONE_PHASES:
        return fail("job %s is %s: clean only a finished job" % (job, info.get("phase")))
    if not info.get("git_key") or info.get("direct") or is_answer(info):
        return fail("job %s has no worktree or branch" % job)
    main = repo_dir(info["git_key"])
    if not main or not os.path.isdir(native_path(main)):
        return fail("the checkout of job %s is gone" % job)
    main = native_path(main)
    wt = (info.get("worktree") or {}).get("path")
    branch = job_branch(job, info)
    has_dir = bool(wt) and os.path.isdir(native_path(wt))
    has_branch = git_out(main, "rev-parse", "-q", "--verify", "refs/heads/" + branch)[0] == 0
    throwaway = not_code(info)  # an experiment's edits, a no-change end: nothing to keep
    if has_dir and not throwaway and not force:
        cwd = native_path(wt)
        code, dirty = git_out(cwd, "status", "--porcelain", "-uno")
        loose = untracked_work(cwd)
        if code != 0 or dirty or loose:
            return fail("the worktree %s has uncommitted files (%s): ask the user; `$OKE job clean %s --force` "
                        "deletes them" % (wt, ", ".join(([l[3:] for l in dirty.splitlines()] + loose)[:5]) or "git status failed",
                                         job))
    if has_branch and not throwaway and not force:
        base = info.get("base")
        merged = bool(base) and git_out(main, "merge-base", "--is-ancestor", "refs/heads/" + branch,
                                        "refs/heads/" + base)[0] == 0
        if not merged:
            return fail("branch %s has commits that are not in %s (not merged): ask the user; `$OKE job clean %s "
                        "--force` deletes it" % (branch, base or "its base branch", job))
    out = {"job": job}
    if not has_dir and not has_branch:
        if wt:
            forget_worktree(native_path(wt), worktree_admins(main))
        out["result"] = "already clean"
    else:
        # checked above: what goes is the user's call, or only byproducts and a merged branch
        removed, branch_left = remove_kept_worktree(job, info, force=True)
        if not removed:
            return fail("could not remove %s: close what still runs in it, then run this again" % wt)
        out.update(result="removed", worktree=wt if has_dir else None, branch=branch if has_branch else None)
        if branch_left:
            out["branch_left"] = branch_left
    if folder:
        info["worktree_removed"] = True
        write_json_atomic(os.path.join(folder, "job.json"), info)
    else:
        with locked():
            state = load_state()
            if job in state["jobs"]:
                state["jobs"][job]["worktree_removed"] = True
                save_state(state)
    print(json.dumps(out, ensure_ascii=False))
    return 0


def archive_refusal(job, state):
    """Why `job archive` must not take this job yet, or None: only a finished job moves to the
    archive (an open one would lose its state; seen live after a refused `job phase done`)."""
    info = state["jobs"].get(job)
    if info is None or not info:
        return None  # unknown (refused later) or a folder left behind with no state entry
    if info.get("phase") in ("done", "failed"):
        return None
    return ("job %s is %s, not done or failed: archive only a finished job (`job phase %s done` first, "
            "or cancel it)" % (job, info.get("phase"), job))


def job_locked(args):
    state = load_state()
    home = oke_home()
    if args.action == "archive" and args.slug not in state["jobs"]:
        # a directory left behind with no state entry (after a recovered state.json)
        if args.slug != slug(args.slug) or not os.path.isdir(os.path.join(home, "jobs", args.slug)):
            return fail("unknown job: %s" % args.slug)
        state["jobs"][args.slug] = {}
    if args.action == "new":
        if args.slug != slug(args.slug):
            return fail("bad job name %r: use %r" % (args.slug, slug(args.slug)))
        job_dir = os.path.join(home, "jobs", args.slug)
        if args.slug in state["jobs"] or os.path.exists(job_dir):
            return fail("job already exists: %s" % args.slug)
        if any(re.match(re.escape(args.slug) + r"-\d{8}-\d{6}$", os.path.basename(d))
               for d in glob.glob(os.path.join(home, "archive", glob.escape(args.slug) + "-*"))):
            # never a name again: `job clean` and the board read an archived job by its name
            return fail("job %s was archived before: pick another job name" % args.slug)
        if args.pm not in state["pms"]:
            return fail("no PM %s: pick one of %s, or `$OKE pm add` a new one"
                        % (args.pm, ", ".join(sorted(state["pms"])) or "(none yet)"))
        if args.shared_wiki and args.path:
            return fail("a shared-wiki curation changes no folder: no --path")
        if args.workspace and args.shared_wiki:
            return fail("a shared-wiki curation changes no folder: no --workspace")
        os.makedirs(job_dir)
        state["jobs"][args.slug] = {"pm": args.pm, "path": None, "phase": "intake", "worktree": None,
                                    "phase_at": time.time(), "created": time.time(), "base": None}
        if args.shared_wiki:
            state["jobs"][args.slug]["orchestrator_job"] = True
        if args.workspace:
            state["jobs"][args.slug]["workspace_said"] = args.workspace
        if args.path:
            try:
                set_job_path(state, args.slug, args.path)
            except ValueError as e:
                os.rmdir(job_dir)
                return fail(str(e))
        save_state(state)
        info = state["jobs"][args.slug]
        out = {"job_dir": job_dir.replace("\\", "/"), "path": info.get("path"),
               "direct": bool(info.get("direct")) if info.get("path") else None,
               "pm_job_dir": pm_job_dir(args.slug).replace("\\", "/"),
               "pm_dir": pm_dir(args.pm).replace("\\", "/"),
               "pm_agent": args.pm,
               "wiki": wiki_dir(args.pm).replace("\\", "/"),
               "shared_wiki": os.path.join(load_config()["wiki_path"], "_shared").replace("\\", "/")}
        if args.research:  # older instructions: the job starts like any other
            out["note"] = ("--research is gone: every job starts the same way. A job that only answers ends "
                           "with `job answer <job>` while it plans, then its done report")
        print(json.dumps(out, ensure_ascii=False))
        return 0
    if args.slug not in state["jobs"]:
        return fail("unknown job: %s" % args.slug)
    if args.action == "path":
        info = state["jobs"][args.slug]
        try:
            folder = path_facts(args.path)[1]
        except ValueError as e:
            return fail(str(e))
        if info.get("path") and normalize_path(folder) == normalize_path(info["path"]):
            # the same folder (case, slashes): nothing to do, and safe to call at any time
            print(json.dumps({"job": args.slug, "path": info["path"], "direct": bool(info.get("direct")),
                              "unchanged": True}, ensure_ascii=False))
            return 0
        research = is_answer(info) and not info.get("path") \
            and info.get("phase") not in DONE_PHASES  # an answer: it may find its path at any step
        started = info.get("worked") or info.get("worktree") or info.get("approved")
        if (info.get("phase") not in ("intake", "planning", "awaiting_approval") or started) and not research:
            if is_answer(info):
                return fail("job %s is an answer and has its path %s: it keeps its path; report a "
                            "question" % (args.slug, info.get("path")))
            if info.get("phase") in SPLIT_PHASES:
                return fail("job %s has worked in %s (or was approved): its path stays. For work in %s split a "
                            "new job: `$OKE job split %s <new job> --path %s`"
                            % (args.slug, info.get("path"), folder, args.slug, args.path))
            return fail("job %s has worked in %s and is past planning: its path stays, and it is too late to "
                        "split. Report a question: the user decides on work in %s"
                        % (args.slug, info.get("path"), folder))
        if info.get("held"):
            return fail("job %s is on hold: leave it until a message says it is back" % args.slug)
        if not info.get("pm") or info["pm"] not in state["pms"]:
            return fail("job %s has no PM" % args.slug)
        try:
            set_job_path(state, args.slug, args.path, branch_taken=(
                "report a question: branch oke/%(job)s already exists in %(checkout)s (an earlier job); the user "
                "decides: delete that branch, or cancel this job and start it under another name"))
        except ValueError as e:
            return fail(str(e))
        save_state(state)
        print(json.dumps({"job": args.slug, "path": info["path"], "direct": bool(info.get("direct"))},
                         ensure_ascii=False))
        return 0
    if args.action == "split":
        info = state["jobs"][args.slug]
        if is_answer(info):
            return fail("job %s is an answer: it is not split (it changes nothing)" % args.slug)
        new = args.new
        if new != slug(new):
            return fail("bad job name %r: use %r" % (new, slug(new)))
        new_dir = os.path.join(home, "jobs", new)
        if new in state["jobs"] or os.path.exists(new_dir) or any(
                re.match(re.escape(new) + r"-\d{8}-\d{6}$", os.path.basename(d))
                for d in glob.glob(os.path.join(home, "archive", glob.escape(new) + "-*"))):
            return fail("job %s exists already (or was archived): pick another name" % new)
        if info.get("phase") not in SPLIT_PHASES or info.get("held"):
            return fail("job %s is past planning (%s): split it only while planning" % (args.slug, info.get("phase")))
        try:
            folder = path_facts(args.path)[1]
        except ValueError as e:
            return fail(str(e))
        twins = sorted(n for n, j in state["jobs"].items() if j.get("split_from") == args.slug
                       and j.get("path") == folder and j.get("phase") not in DONE_PHASES)
        if twins:  # a revived or re-planning PM splits again: reuse the job it made
            print(json.dumps({"existing": twins[0], "path": folder}, ensure_ascii=False))
            return fail("job %s already split %s off as job %s: use that job" % (args.slug, folder, twins[0]))
        state["jobs"][new] = {"pm": info.get("pm"), "path": None, "phase": "intake", "worktree": None,
                              "phase_at": time.time(), "created": time.time(), "base": None,
                              "split_from": args.slug}
        try:
            set_job_path(state, new, args.path)
        except ValueError as e:
            return fail(str(e))
        os.makedirs(new_dir)
        src = os.path.join(home, "jobs", args.slug, "intake.md")
        intake = io.open(src, encoding="utf-8").read() if os.path.exists(src) else u""
        intake += u"\n## Split\nSplit from job %s by its PM: this job changes only %s.\n" % (
            args.slug, state["jobs"][new]["path"])
        with io.open(os.path.join(new_dir, "intake.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(intake)
        if os.path.exists(interview_path(args.slug)):
            shutil.copyfile(interview_path(args.slug), interview_path(new))
        save_state(state)
        out = {"job": new, "split_from": args.slug, "path": state["jobs"][new]["path"],
               "direct": bool(state["jobs"][new].get("direct"))}
        out.update(pm_fields(info.get("pm"), new))
        print(json.dumps(out, ensure_ascii=False))
        return 0
    if args.action == "phase":
        if state["jobs"][args.slug].get("held"):
            return fail("job %s is on hold: leave it until a message says it is back" % args.slug)
        if args.phase not in PHASES:
            return fail("bad phase %r: one of %s" % (args.phase, ", ".join(PHASES)))
        now = state["jobs"][args.slug].get("phase")
        allowed = PHASE_FROM.get(args.phase)
        info = state["jobs"][args.slug]
        if not_code(info) and args.phase == "done" and (info.get("no_change") or is_answer(info)):
            allowed = allowed + GATE_PHASES  # ended before it worked: the user agreed, or the PM answered
        if is_answer(info) and args.phase in ("awaiting_approval", "working", "reviewing") and now in GATE_PHASES:
            # an older research job that already works goes on as it was (a dialog sets working again)
            return fail("job %s is answered (`job answer`): it has no plan or work; it ends with `job phase %s "
                        "done` after its done report" % (args.slug, args.slug))
        if args.phase == "awaiting_approval" and now != "awaiting_approval" \
                and not os.path.isfile(os.path.join(oke_home(), "jobs", args.slug, "plan.md")):
            # seen live: a PM did the change while planning and reported done with no plan, and the
            # orchestrator took it for one and let the job work
            return fail("job %s has no plan.md: the user approves a plan, so there is none to show yet. A PM "
                        "plans, it never makes the change itself: give it its planning assignment again (or, if "
                        "it already changed files, tell the user what it did and ask whether to keep it)"
                        % args.slug)
        if args.phase == "working" and now in ("intake", "planning") and not is_answer(info):
            # the older research flow set working at once: a job works only on an approved plan
            return fail("job %s cannot go from %s to working: a job works only on an approved plan. If it only "
                        "answers a question, its PM runs `$OKE job answer %s` and reports done (then `job phase %s "
                        "done`); if it changes something, its plan goes to the user first (`job phase %s "
                        "awaiting_approval`)" % (args.slug, now, args.slug, args.slug, args.slug))
        if allowed is not None and now not in allowed:
            return fail("job %s cannot go from %s to %s: allowed only from %s"
                        % (args.slug, now, args.phase, ", ".join(allowed)))
        if args.phase == "working" and not is_answer(info) and no_path(args.slug, info):
            return fail(no_path(args.slug, info))
        if args.phase in ("awaiting_approval", "working") and not changes_now(info) and not is_answer(info) \
                and info.get("path"):
            # it read only so far: from now on it changes its path, so no other job may change the
            # same files, and its branch must be its own
            problem = path_clash(state, args.slug, info["path"], bool(info.get("direct")), branch_taken=(
                "branch oke/%(job)s already exists in %(checkout)s (an earlier job): ask the user: delete that "
                "branch, or cancel this job and start it under another name"))
            if problem:
                return fail(problem)
        if args.phase in ("awaiting_approval", "working", "reviewing", "done") and experiment_none(args.slug, info):
            return fail(experiment_none(args.slug, info))
        if args.phase in ("awaiting_approval", "working") and not is_answer(info) and plan_too_big(args.slug):
            return fail(plan_too_big(args.slug) + ". Give the PM `kind: plan` to shorten it")
        starts = args.phase == "working" and now == "awaiting_approval" and not is_answer(info)
        if getattr(args, "workspace", None):
            if not (starts and info.get("git_key") and not info.get("direct")):
                return fail("--workspace is the user's answer at a git job's approval: only with `job phase %s "
                            "working` from awaiting_approval" % args.slug)
            record_workspace(state, args.slug, args.workspace)
        in_checkout = bool(info.get("git_key")) and not info.get("direct") and not plan_worktree(args.slug)
        if starts and in_checkout:
            # two jobs changing one checkout in place would mix their files: the later one waits
            other = checkout_busy(state, args.slug)
            if other:
                info["queued"] = {"for": other, "at": time.time()}
                save_state(state)
                print(json.dumps({"job": args.slug, "result": "waiting", "waits_for": other,
                                  "note": "job %s works in the same checkout: this job starts when it is done, "
                                          "archived or stopped (`$OKE pending` lists it as `released`); write no "
                                          "execute assignment yet" % other}, ensure_ascii=False))
                return 3
        if args.phase == "done" and not (is_answer(info) or info.get("no_change")) and review_block(args.slug):
            # done tells the user the work is ready: seen live, a PM reported a job done that nobody reviewed
            return fail(review_block(args.slug))
        if args.phase == "done" and info.get("pm") and not any(
                wiki.logged(w, args.slug, wiki_since(info))  # the shared wiki: the orchestrator curated it
                for w in (wiki_dir(info["pm"]), shared_wiki())):
            return fail("job %s: the PM has not recorded what it taught. It writes the lessons with "
                        "`$OKE wiki write --job %s`, or `$OKE wiki log --job %s --note none`"
                        % (args.slug, args.slug, args.slug))
        if args.phase in ("planning", "working") and now == "intake":  # a re-plan needs no new interview
            problem = interview_problem(args.slug)
            if problem:
                return fail(problem)
        git_job = bool(info.get("git_key")) and not info.get("direct") and not is_answer(info)
        if git_job and args.phase == "awaiting_approval" and now != "awaiting_approval":
            record_workspace(state, args.slug)  # the brief shows it; the user approves it with the plan
        state["jobs"][args.slug].update(phase=args.phase, phase_at=time.time())
        if args.phase != "awaiting_approval":
            info.pop("queued", None)
        if args.phase == "working" and now not in ("working", "reviewing"):
            # set before its execute (curate) assignment is written: until a newer seq is,
            # whatever the PM reports is about the plan (or an answer to it), not the work.
            # Set after it (a research start, a misordered approval): no mark.
            seq = pm_job_report(args.slug)[0]
            if assignment_kind(args.slug) not in WORK_KINDS:
                state["jobs"][args.slug]["start_seq"] = seq
            else:
                state["jobs"][args.slug].pop("start_seq", None)
        if args.phase == "working":
            info["worked"] = True  # a later re-plan does not undo the edits already made
            if not plan_worktree(args.slug):
                info["worked_in_main"] = True  # its edits may sit in the main checkout, whatever a re-plan says
            else:
                info.setdefault("worked_in_main", False)  # new state: never read as an old job's
        if args.phase not in ("intake", "planning", "awaiting_approval", "failed"):
            info["approved"] = True  # past its approval once: its path stays
        save_state(state)
        return 0
    if args.action == "rounds":
        info = state["jobs"][args.slug]
        if args.n is not None:
            if args.n < 1:
                return fail("a review round limit is 1 or more")
            info["review_rounds"] = args.n
            save_state(state)
        print(json.dumps({"job": args.slug, "round": review_round(args.slug),
                          "limit": info.get("review_rounds", load_config().get("max_review_rounds"))}))
        return 0
    if args.action == "auto":
        info = state["jobs"][args.slug]
        if info.get("phase") in DONE_PHASES:
            return fail("job %s is finished: nothing left to approve" % args.slug)
        if args.off:
            info.pop("auto", None)
        else:
            info["auto"] = True
        save_state(state)
        print(json.dumps({"job": args.slug, "auto": bool(info.get("auto"))}))
        return 0
    if args.action == "output":
        return set_output(state, args)
    if args.action == "answer":
        return answer_job(state, args.slug, undo=args.undo)
    if args.action == "size":
        info = state["jobs"][args.slug]
        if info.get("answer"):
            return fail("job %s is an answer: it has no size (`job answer %s --undo` while it plans, if it needs a "
                        "change after all)" % (args.slug, args.slug))
        if info.get("size") == "research":
            # an older research job its PM planned as a change (`kind: research` read as `kind: plan`): the
            # size it records makes it a job with a plan, no longer an answer. It changed nothing (an answer
            # has no write area), so the flags an older OKe set when it started working go: its plan
            # needs the user's approval before anything is written, and it plans again if it was working
            if info.get("phase") not in GATE_PHASES + ("working",):
                return fail("job %s is an answer: it has no size" % args.slug)
            replan = info.get("phase") == "working"
            for flag in ("approved", "worked", "worked_in_main", "start_seq"):
                info.pop(flag, None)
            info["size"] = args.size
            if replan:
                info.update(phase="planning", phase_at=time.time())
            save_state(state)
            print(json.dumps({"job": args.slug, "size": args.size, "phase": info["phase"]}))
            return 0
        if args.size == "small" and experiment(info):
            return fail("job %s is an experiment: it is normal or large (only a worker pane waits for a long "
                        "run)" % args.slug)
        grows = SIZES.index(args.size) > SIZES.index(info.get("size") if info.get("size") in SIZES else "large")
        if info.get("phase") not in ("intake", "planning", "awaiting_approval") and not (
                grows and info.get("phase") in ("working", "reviewing")):
            return fail("job %s: in phase %s a size can only grow, while it works"
                        % (args.slug, info.get("phase")))
        state["jobs"][args.slug]["size"] = args.size
        save_state(state)
        return 0
    if args.action == "defer":
        item = pending_item(args.slug, state["jobs"][args.slug])
        if item is None:
            return fail("job %s has nothing waiting for the user" % args.slug)
        state["jobs"][args.slug]["deferred"] = item["key"]
        save_state(state)
        return 0
    if args.action == "hold":
        info = state["jobs"][args.slug]
        if info.get("held"):
            return 0  # held already: cmd_job only retries the closes; no second notice, same held_at
        if info.get("phase") in DONE_PHASES:
            return fail("job %s is %s: only an open job can go on hold" % (args.slug, info.get("phase")))
        early = is_answer(info) or (
            info.get("phase") in ("intake", "planning", "awaiting_approval") and not info.get("worked"))
        if info.get("direct") and not early:
            return fail("job %s changes its folder in place (no git): cancel it, or let it finish, not hold it"
                        % args.slug)
        main = native_path(os.path.dirname(info.get("git_key") or ""))
        # a plan with a worktree names its branch: main's changes are the user's, not this job's
        uses_worktree = plan_worktree(args.slug)
        if not early and not uses_worktree and info.get("git_key") \
                and git_out(main, "rev-parse", "-q", "--verify", "refs/heads/" + job_branch(args.slug, info))[0] != 0:
            # no branch: its edits (a worker's or the PM's own) sit uncommitted in the main
            # checkout, in every other job's way. Not judged by main's state: a PM subagent the
            # hold cannot close may still write there after it
            return fail("job %s works in the main checkout (no branch oke/%s): cancel it, or let it "
                        "finish, not hold it" % (args.slug, args.slug))
        pm = (state["pms"].get(info.get("pm")) or {}).get("pm") or {}
        if pm.get("agent"):
            # queued before held is saved: a PM wait that sees the job gone sees this mail
            # and does not end with no_jobs. Not "Job X:", so the mail drop keeps it.
            queue_mail(pm["agent"], "oke", HOLD_NOTICE % args.slug)
        info.update(held=args.reason or "the user", held_at=time.time())
        save_state(state)
        return 0
    if args.action == "unhold":
        info = state["jobs"][args.slug]
        if not info.get("held"):
            return fail("job %s is not on hold" % args.slug)
        seq, header, mtime = pm_job_report(args.slug)
        if mtime and mtime > info.get("held_at", 0) and header.get("type") in ("question", "blocked", "failed"):
            # written while held (a child the hold closed looked "gone" to the PM): stale,
            # so neither a PM wait nor `pending` asks the user about it after the unhold
            report = os.path.join(pm_job_dir(args.slug), "report.md")
            replace_file(report, os.path.join(pm_job_dir(args.slug), "report-while-held.md"))
        info.pop("held", None)
        info.pop("held_at", None)
        info.pop("deferred", None)  # what it waits on the user for is asked again
        save_state(state)
        pm = (state["pms"].get(info.get("pm")) or {}).get("pm") or {}
        print(json.dumps({"job": args.slug, "pm": pm.get("agent"),
                          "pm_job_dir": pm_job_dir(args.slug).replace("\\", "/")}))
        return 0
    if args.action == "cancel":
        info = state["jobs"][args.slug]
        if cancel_problem(state, args.slug):
            return fail(cancel_problem(state, args.slug))
        pm = (state["pms"].get(info.get("pm")) or {}).get("pm") or {}
        if pm.get("agent"):
            # queued before the phase changes: the PM's wait delivers it before it can say no_jobs
            queue_mail(pm["agent"], "oke", "Job %s was cancelled by the user. Forget it, close what is "
                       "left of it, and write no report for it." % args.slug)
        info.update(phase="failed", phase_at=time.time(), cancelled=True)
        save_state(state)  # nothing may start for this job from here on
        return 0
    if args.action == "archive" and archive_refusal(args.slug, state):
        return fail(archive_refusal(args.slug, state))
    if args.action == "archive":
        src = os.path.join(home, "jobs", args.slug)
        dst = os.path.join(home, "archive", "%s-%s" % (args.slug, time.strftime("%Y%m%d-%H%M%S")))
        key = state["jobs"][args.slug].get("pm")
        # a removed PM has no wiki to count in or curate: none is made again for it
        hint = record_wiki_use(src, key) if key in state["pms"] and os.path.isdir(src) else None
        if os.path.isdir(src):
            if not os.path.isdir(os.path.dirname(dst)):
                os.makedirs(os.path.dirname(dst))
            shutil.move(src, dst)
            # the children's settings copies hold the user's env tokens: no need to keep them
            for name in ("lean-settings.json", "bg-settings.json", "mcp.json"):
                for path in glob.glob(os.path.join(glob.escape(dst), "**", name), recursive=True):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            try:  # what it was (its worktree and branch): `job clean` and a job continuing it ask
                write_json_atomic(os.path.join(dst, "job.json"), state["jobs"][args.slug])
            except (IOError, OSError):
                pass
        info_was = state["jobs"].pop(args.slug)
        save_state(state)
        if key:  # a later job of the same name must not inherit its agents
            children = read_children(key)
            kept = dict((n, r) for n, r in children.items() if r.get("job") != args.slug)
            if kept != children:
                write_json_atomic(children_path(key), kept)
        print(dst)
        wt = (info_was.get("worktree") or {}).get("path")
        if info_was.get("no_change") and wt and info_was.get("git_key"):
            args.drop_worktree = (dst, info_was)  # removed after the state lock: runtime and git are slow
        elif experiment(info_was) and wt:
            print("kept_worktree: %s (the experiment's outputs: remove it with `$OKE job clean %s` when the user "
                  "says so)" % (wt, args.slug))
        elif job_output(info_was) == "code" and wt and not info_was.get("worktree_removed"):
            why = "for the user to merge" if info_was.get("phase") == "done" else "the cancelled job's work"
            print("kept_worktree: %s (branch %s, %s: remove it with `$OKE job clean %s` when "
                  "the user says so)" % (wt, job_branch(args.slug, info_was), why, args.slug))
        if hint:
            print(hint)
        return 0
    return fail("unknown action")


CURATE_EVERY = 10  # jobs logged in a wiki since its last curation


def cancel_children(job, key):
    """After `job cancel` closed the job: close its children's panes and drop its mail,
    outside the state lock (runtime calls and the delivery lock can be slow)."""
    closed, left, refused = close_children(job, key)
    print(json.dumps({"job": job, "closed": closed, "not_closed": left, "refused": refused,
                      "dropped_messages": drop_job_mail(job, key) if key else 0}))
    return 0


def close_children(job, key):
    """Close the panes of `job`'s children that are still theirs: ([closed], [not closed:
    the runtime did not answer], [refused to close: a retry does not help])."""
    closed, left, refused = [], [], []
    for name, rec in sorted(read_children(key).items() if key else []):
        if rec.get("job") != job or not rec.get("pane"):
            continue
        try:
            # a pane id comes back after a herdr restart: close it only while it is still this child's
            terminal = runtime().place_id(rec["pane"]) if rec.get("terminal") else None
            if terminal and terminal == rec["terminal"]:
                try:
                    runtime().close(rec["pane"])
                except HerdrError as e:
                    if e.code == "registry_locked":
                        left.append(name)  # a passing lock: a retry closes it
                        continue
                    if e.code in ("herdr_unavailable", "agent_not_found", "pane_not_found"):
                        raise  # an outage, or it went away meanwhile: handled below
                    # it is still there and refused: keep its record
                    refused.append(name)
                    continue
                closed.append(name)
            elif rec.get("terminal") and not terminal:
                # herdr's place_id answers None in an outage too: ask once more, so an
                # outage keeps the record (place_exists raises it) and a closed pane drops it
                runtime().place_exists(rec["pane"])
        except HerdrError as e:
            if e.code == "herdr_unavailable":
                left.append(name)  # keep its record: `job cancel` again closes it later
                continue
        except OSError:
            pass  # already gone
        update_record(rec.get("role") or "worker", key, name, {"pane": None, "terminal": None})
    return closed, left, refused


HOLD_NOTICE = ("Job %s is on hold: the user put it on hold. Stop working on it, start none of its "
               "agents, leave its worktree, and write no report for it until a message says it is back.")


def drop_job_mail(job, key, also=None):
    """Move the queued messages about `job` out of its PM's and children's inboxes, so a
    later agent never acts on a closed job (OMC deletes a finished team's mailboxes)."""
    names = [key] + [n for n, r in read_children(key).items() if r.get("job") == job]
    mark = ("Job %s:" % job,) + ((also,) if also else ())
    dropped = 0
    for agent in names:
        lock = "deliver-" + agent
        for _ in range(50):
            if try_lock(lock):
                break
            time.sleep(0.1)
        else:
            continue  # a delivery holds it: what it delivers is gone from the inbox anyway
        try:
            for path, text in inbox_messages(agent):
                if text.split(": ", 1)[-1].startswith(mark) or agent != names[0]:
                    done = os.path.join(inbox_dir(agent), "read")
                    os.makedirs(done, exist_ok=True)
                    try:
                        os.replace(path, os.path.join(done, os.path.basename(path)))
                        dropped += 1
                    except OSError:
                        pass  # delivered a moment ago
        finally:
            unlock(lock)
    return dropped


def shared_wiki():
    path = os.path.join(load_config()["wiki_path"], "_shared")
    if not os.path.isdir(path):
        os.makedirs(path)
    return path


def record_wiki_use(job_dir, key):
    """Count what the job's reports said about wiki pages (`## wiki`); a page is the
    PM's if its wiki has one by that name, else the shared wiki's. Says when the PM's
    wiki is due for a curation."""
    entries = []
    for name in sorted(os.listdir(job_dir)):
        try:
            with io.open(os.path.join(job_dir, name, "report.md"), encoding="utf-8") as f:
                entries += wiki.report_entries(f.read())
        except (IOError, OSError, UnicodeDecodeError):
            pass
    repo, shared = wiki_dir(key), shared_wiki()
    wiki.record(repo, [e for e in entries if os.path.isfile(os.path.join(repo, e[0]))])
    wiki.record(shared, [e for e in entries if not os.path.isfile(os.path.join(repo, e[0]))])
    try:
        with io.open(os.path.join(repo, "log.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (IOError, OSError, UnicodeDecodeError):
        return None
    jobs = set()
    for line in reversed(lines):
        m = re.match(r"^\S+ (\S+): (curated)?", line)
        if not m:
            continue
        if m.group(1) == "curate" or m.group(2):  # a curation job logs "curated: .."
            break
        jobs.add(m.group(1))
    if len(jobs) >= CURATE_EVERY:
        return ("curate: the wiki of PM %s took %d jobs since its last curation: give it `kind: curate`"
                % (key, len(jobs)))
    return None


def wiki_since(info):
    """From when a wiki log line counts for the job: its start, or after its answer was undone
    (`job answer --undo`), since lessons logged for the answer do not cover the change."""
    undone = info.get("answer_undone")
    return max(info.get("created") or 0, undone + 1) if undone else info.get("created")


def answer_job(state, job, undo=False):
    """`job answer <job>`: the PM investigated and nothing needs to change, so the job ends with
    its answer (the done report): no plan, approval, worktree or review. `--undo`, while
    the job still plans: the investigation found a change after all, and the job goes on to a plan
    (state is under the lock)."""
    info = state["jobs"][job]
    if undo:
        if not is_answer(info):
            print(json.dumps({"job": job, "answer": False, "unchanged": True}))
            return 0
        if info.get("phase") not in ("intake", "planning"):
            return fail("job %s is %s: an answer goes back to a plan only while its PM investigates it"
                        % (job, info.get("phase")))
        info.pop("answer", None)
        info["answer_undone"] = time.time()  # what it logged as an answer is not the change's lessons
        if info.get("size") == "research":
            info.pop("size")  # an older research job: from now on a job with a plan
        save_state(state)
        print(json.dumps({"job": job, "answer": False}))
        return 0
    if is_answer(info):
        print(json.dumps({"job": job, "answer": True, "unchanged": True}))
        return 0
    if info.get("held"):
        return fail("job %s is on hold: leave it until a message says it is back" % job)
    if info.get("phase") != "planning":
        return fail("job %s is %s: a job is answered only while its PM investigates it (phase planning)"
                    % (job, info.get("phase")))
    if info.get("worked") or info.get("worktree") or info.get("approved"):
        return fail("job %s was approved and has worked: it does not end as an answer. If it needs no change, "
                    "undo what it changed and report the no-change question" % job)
    info["answer"] = True
    save_state(state)
    print(json.dumps({"job": job, "answer": True}))
    return 0


def set_output(state, args):
    """`job output <job> code|result [--no-change]` (state is under the lock)."""
    info = state["jobs"][args.slug]
    if info.get("held"):
        return fail("job %s is on hold: leave it until a message says it is back" % args.slug)
    if is_answer(info):
        return fail("job %s is an answer: its output is its answer (result)" % args.slug)
    # the output needs no path: the planner names both at once, and the PM may record either first
    if info.get("direct") and not args.no_change:
        return fail("job %s changes a folder outside git: its output is the files" % args.slug)
    phase = info.get("phase")
    if not args.no_change:
        if args.output == job_output(info):  # the same output again (every plan records it)
            out = {"job": args.slug, "output": args.output}
            if args.output == "result" and info.get("size") == "small":
                info["size"] = out["size"] = "normal"  # an experiment's run needs a worker pane
                save_state(state)
            print(json.dumps(out))
            return 0
        # a replan may change it while nothing was made yet that the other output cannot use
        if phase not in GATE_PHASES or ((info.get("worked") or info.get("worktree")) and job_changes(args.slug, info)):
            return fail("job %s has worked on its plan (%s): its output stays %s. Report a question: the user "
                        "decides (cancel it and start a new job)" % (args.slug, phase, job_output(info)))
        if args.output == "result" and phase == "awaiting_approval" and \
                experiment_none(args.slug, dict(info, output="result")):
            return fail(experiment_none(args.slug, dict(info, output="result")))
        info["output"] = args.output
        out = {"job": args.slug, "output": args.output}
        if args.output == "result" and info.get("size") == "small":
            info["size"] = out["size"] = "normal"  # an experiment's run needs a worker pane
        save_state(state)
        print(json.dumps(out))
        return 0
    # the user ends a job that changed nothing: only the orchestrator, on the user's answer
    if not caller_is_orchestrator(state, save=False):
        return fail("only the orchestrator ends a job with no change, on the user's answer: report a "
                    "question")
    if args.output != "result":
        return fail("--no-change ends the job with output result")
    if phase in DONE_PHASES:
        return fail("job %s is %s: too late to end it with no change" % (args.slug, phase))
    # a folder outside git has nothing to compare with: the user's word is the check
    changed = None if info.get("direct") or not info.get("git_key") else job_changes(args.slug, info)
    if changed:
        return fail("job %s changed something (%s): it does not end with no change; finish it, or cancel it"
                    % (args.slug, changed))
    if info.get("pm") in state["pms"] and not wiki.logged(wiki_dir(info["pm"]), args.slug, wiki_since(info)):
        # the user ended it: `job phase done` needs a wiki line, and a job that changed nothing
        # rarely taught one. Written here, so done never has to go back to the PM
        wiki.log(wiki_dir(info["pm"]), args.slug, "ended with no change")
    info["no_change"] = True
    if not info.get("direct"):  # a git job, or one that never found its path
        info["output"] = "result"
    pm = (state["pms"].get(info.get("pm")) or {}).get("pm") or {}
    if pm.get("agent"):
        queue_mail(pm["agent"], "oke", "Job %s ended with no change (the user agreed): it is closed. Close what "
                   "is left of it, drop it from your board, and write no report for it." % args.slug)
    save_state(state)
    print(json.dumps({"job": args.slug, "output": job_output(info), "no_change": True}))
    return 0


def job_changes(job, info):
    """What a git job changed so far, in words, or None: uncommitted files (caches left out) in
    its worktree, or in the checkout when it worked there (every uncommitted file there counts:
    a checkout with the user's own uncommitted files gives a job a worktree), or commits on its
    branch that change files."""
    wt = (info.get("worktree") or {}).get("path")
    main = checkout_dir(info)
    # the main checkout counts only when the job worked there (a job from before the flag:
    # it worked without a worktree in its plan); otherwise its changes are the user's or another job's
    in_main = info.get("worked_in_main") or (
        "worked_in_main" not in info and info.get("worked") and not wt and not plan_worktree(job))
    if not wt and not in_main:
        return None  # it never worked, or its work belongs in a worktree it does not have yet
    cwd = native_path(wt) if wt else main
    for where in ([cwd, main] if wt and in_main else [cwd]):
        entries = dirty_paths(where)
        if entries is None:
            return "git status failed in %s" % where
        files = [p for xy, p in entries if not (xy == "??" and byproduct("?? " + p))]
        if files:
            return "changed files%s: " % (" in the checkout" if where != cwd else "") + ", ".join(files[:5])
    if not wt:
        return None
    start = info.get("start_commit")
    if not start and info.get("base"):
        start = git_out(cwd, "merge-base", "HEAD", "refs/heads/" + info["base"])[1]
    # the tree counts, not the commits: a reverted change leaves commits but no change
    if start and call_timed(["git", "-C", cwd, "diff", "--quiet", start, "HEAD"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
        return "commits on its branch change files"
    return None


def wiki_verified(job, info):
    """Lessons count only from work that was checked (Hermes: learning from unchecked
    sessions taught wrong rules): an answer, an end with no change, or a passing review."""
    if is_answer(info) or info.get("no_change"):
        return True
    return review_block(job) is None


def cmd_wiki(args):
    if args.action == "read":
        return wiki_locked(args)
    with locked():  # .usage.json is read-modify-write, and `job archive` writes it too
        return wiki_locked(args)


def wiki_locked(args):
    state = load_state()
    label = "curate"
    if args.job:
        if args.job not in state["jobs"]:
            return fail("unknown job: %s" % args.job)
        label = args.job
    if args.shared:
        where = shared_wiki()
    elif args.job:
        if not state["jobs"][args.job].get("pm"):
            return fail("job %s has no PM" % args.job)
        where = wiki_dir(state["jobs"][args.job]["pm"])
    elif args.pm:
        if args.pm not in state["pms"]:
            return fail("no PM %s" % args.pm)
        where = wiki_dir(args.pm)
    else:
        return fail("name the wiki: --job <job>, --pm <name> or --shared")
    try:
        if args.action == "read":
            out = wiki.read(where, args.page)
            text = out.pop("text")
            print(json.dumps(out))
            if text:
                sys.stdout.write(text if text.endswith("\n") else text + "\n")
            return 0
        if args.action == "write":
            if args.job and args.page != "index.md" and not wiki_verified(args.job, state["jobs"][args.job]):
                return fail("job %s is not checked yet (a passing review of its latest work, an answer (`job "
                            "answer`), or an end with no change): write its lessons after that" % args.job)
            with io.open(args.source, encoding="utf-8-sig") as f:
                text = f.read()
            if args.shared:
                low = text.replace("\\", "/").lower()
                for checkout in set(j["path"].lower() for j in state["jobs"].values()
                                    if j.get("path") and j.get("phase") not in DONE_PHASES):
                    bash = re.sub(r"^([a-z]):/", r"/\1/", checkout)  # c:/x as Git Bash writes it: /c/x
                    if len(checkout) > 3 and (checkout in low or bash in low):
                        return fail("the shared wiki holds what is true beyond one PM: drop the "
                                    "path %s" % checkout)
            print(json.dumps(wiki.write(where, args.page, text, args.base, label, args.note, args.dup_ok,
                                        merging=args.merging or ())))
            return 0
        if args.action == "log":
            wiki.log(where, label, args.note)
            return 0
        if args.action == "status":
            print(json.dumps(wiki.status(where), ensure_ascii=False, indent=1))
            return 0
        if args.action == "prune":
            print(json.dumps({"archived" if args.apply else "due": wiki.prune(where, args.apply)}))
            return 0
        if args.action == "archive":
            wiki.archive(where, args.page, args.reason, label)
            return 0
        if args.action in ("pin", "unpin"):
            wiki.pin(where, args.page, args.action == "pin")
            return 0
    except (wiki.WikiError, IOError, OSError) as e:
        return fail(str(e))
    return fail("unknown action")


# ---------------------------------------------------------------- inbox

_sent = [0]


def inbox_dir(agent):
    return os.path.join(oke_home(), "inbox", agent)


def inbox_messages(agent):
    """[(path, text)] oldest first. Names start with a fixed-width time, so they sort."""
    d = inbox_dir(agent)
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".txt"))
    except OSError:
        return []
    out = []
    for n in names:
        try:
            with io.open(os.path.join(d, n), encoding="utf-8") as f:
                out.append((os.path.join(d, n), f.read().strip()))
        except (IOError, OSError, UnicodeDecodeError):
            pass  # moved away by a delivery in another process
    return out


def queue_mail(agent, sender, text):
    d = inbox_dir(agent)
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    _sent[0] += 1
    path = os.path.join(d, "%.6f-%d-%d.txt" % (time.time(), os.getpid(), _sent[0]))
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"%s: %s\n" % (sender, text))
    os.replace(path + ".tmp", path)
    set_mail_flag(agent, True)


# The agent's mod looks only for this file (no python every tick): it exists while the
# inbox may hold mail. A stale one costs one `take-mail` call, which removes it.
MAIL_FLAG = ".new"


def lower_mail_flag(agent):
    """Off when the inbox is empty. Off first, then look: a send in between (it writes
    its message before the flag) raises it again, or this look sees its message."""
    if inbox_messages(agent):
        return
    set_mail_flag(agent, False)
    if inbox_messages(agent):
        set_mail_flag(agent, True)


def set_mail_flag(agent, on):
    flag = os.path.join(inbox_dir(agent), MAIL_FLAG)
    try:
        if on:
            io.open(flag, "a").close()
        elif os.path.exists(flag):
            os.remove(flag)
    except (IOError, OSError):
        pass  # on: the waits still deliver; off: one more take-mail look


def never_started(state, agent):
    """What to do when `agent` names a PM OKe knows that was never started, else None."""
    if agent not in state["pms"] or (state["pms"][agent].get("pm") or {}).get("agent"):
        return None
    return ("PM %s was never started, so it has no inbox yet: start it first (`$OKE place %s` prints a place, "
            "then `$OKE spawn %s --pane <place>`), then send again. Never do the job yourself"
            % (agent, agent, os.path.join(pm_dir(agent), "assignment.md").replace("\\", "/")))


def cmd_send(args):
    text = " ".join(" ".join(args.text).split())
    if not text:
        return fail("empty message")
    if text.startswith("/"):
        return fail("a message must not start with '/': Git Bash rewrites it into a Windows path")
    state = load_state()
    found = find_target(state, args.agent)
    if found is None:
        return fail(never_started(state, args.agent) or "unknown agent: %s" % args.agent)
    if found[0] == "orchestrator":
        return fail("the orchestrator has no inbox: a PM reports to it instead")
    child_job = state["jobs"].get(found[3].get("job")) if found[0] == "reviewer" else None
    if child_job is not None:
        header = read_header(os.path.join(agent_folder(*found), "assignment.md")) or {}
        seq = int(header["seq"]) if str(header.get("seq", "")).isdigit() else 0
        over = over_rounds(found[3]["job"], child_job, load_config(), seq)
        if over:
            return fail(over)
    sender = "user"
    pane = runtime().whoami()
    if pane:
        try:
            me, _ = whoami(state, pane)
        except HerdrError:
            me = None
        # a pane OKe does not know is not proof of the user: say so, never "user"
        sender = me[1] if me else "unverified (pane %s)" % pane
    if args.job:
        # From now on the PM owes this job a report for this seq (see check_pm_once).
        # Recorded before the message: a crash in between leaves an idle_no_report
        # nudge, never a job nobody waits for.
        with locked():
            current = load_state()
            if args.job not in current["jobs"]:
                return fail("unknown job: %s" % args.job)
            seq = pm_job_report(args.job)[0]
            if current["jobs"][args.job].get("sent_seq") != seq:
                current["jobs"][args.job].pop("warned", None)  # a nudge keeps the count
            current["jobs"][args.job]["sent_seq"] = seq
            save_state(current)
    queue_mail(found[1], sender, text)
    print(json.dumps({"agent": found[1], "queued": True}))
    return 0


# ---------------------------------------------------------------- peers

ANSWER_HINT = "oke peer answer %s <no impact | impact: ...>"


def peers_path(job):
    return os.path.join(oke_home(), "jobs", job, "peers.json")


def read_peers(job):
    data = read_json(peers_path(job), {})
    return data if isinstance(data, dict) else {}


def peer_waiting(state, job):
    """The PMs that still owe `job` an answer. Left out: a PM that has no open
    job left (done, archived, cancelled or held: nothing revives or watches it), and one
    the user was asked about already (nudged 2: its late answer still counts)."""
    waiting = read_peers(job).get("waiting") or {}
    return dict((pm, e) for pm, e in waiting.items()
                if isinstance(e, dict) and e.get("nudged", 0) < 2 and not e.get("closed")
                and open_jobs(state, e.get("pm")))


def peer_ruling(state, job):
    """The asked PMs the user must rule on for `job`: they never answered, and the job's PM
    has had no new assignment since (ruled at its current seq). `pending` lists them."""
    seq = state["jobs"].get(job, {}).get("sent_seq")
    return sorted(pm for pm, e in (read_peers(job).get("waiting") or {}).items()
                  if isinstance(e, dict) and not e.get("closed") and "ruled_seq" in e and e["ruled_seq"] == seq
                  and open_jobs(state, e.get("pm")))


def peers_hold(state, job):
    """The asking PM is waiting, not stopped short: an answer is still owed, or the user is
    being asked about a missing one."""
    return bool(peer_waiting(state, job) or peer_ruling(state, job))


def end_peer_talk(job):
    """Nobody waits for these answers any more; a late one is still logged and mailed."""
    data = read_peers(job)
    if data.get("waiting"):
        for e in data["waiting"].values():
            if isinstance(e, dict):
                e["closed"] = True
        write_json_atomic(peers_path(job), data)


def owed_answers(state, agent):
    """[(job, round)] of every open job that waits on an answer from `agent`."""
    return [(job, read_peers(job).get("round", 1)) for job in sorted(open_jobs(state))
            if agent in peer_waiting(state, job)]


def peer_nudge(agent, job):
    """True: `agent` was reminded of the answer it owes `job` (first time). False: it was
    reminded already, so the user is asked (once: nudged 2 takes it off `owed_answers`).
    None: nothing is owed any more (it answered, or a new round replaced the list)."""
    with locked():
        data = read_peers(job)
        entry = (data.get("waiting") or {}).get(agent)
        if not isinstance(entry, dict) or entry.get("nudged", 0) >= 2:
            return None
        first = not entry.get("nudged")
        entry["nudged"] = 1 if first else 2
        if not first:
            entry["ruled_seq"] = (load_state()["jobs"].get(job) or {}).get("sent_seq")
        write_json_atomic(peers_path(job), data)
        if first:
            queue_mail(agent, "oke", "Answer the peer ask of job %s (round %d): %s"
                       % (job, data.get("round", 1), ANSWER_HINT % job))
    return first


def peer_log(job, line):
    with io.open(os.path.join(oke_home(), "jobs", job, "peers.md"), "a", encoding="utf-8", newline="\n") as f:
        f.write(line + u"\n")


def cmd_peer(args):
    text = " ".join(" ".join(args.text).split())
    if not text and args.action != "status":
        return fail("empty message")
    if text.startswith("/"):
        return fail("a message must not start with '/': Git Bash rewrites it into a Windows path")
    state = load_state()
    info = state["jobs"].get(args.job)
    if info is None:
        return fail("unknown job: %s" % args.job)
    if args.action == "status":
        raw = read_peers(args.job).get("waiting") or {}
        waiting = peer_waiting(state, args.job)
        ruling = set(peer_ruling(state, args.job))  # the user has not decided yet
        ruled = set(pm for pm, e in raw.items()
                    if isinstance(e, dict) and (e.get("nudged", 0) >= 2 or e.get("closed"))) - ruling
        print(json.dumps({"round": read_peers(args.job).get("round", 0), "waiting": sorted(waiting),
                          "ruling": sorted(ruling), "dropped": sorted(set(raw) - set(waiting) - ruled - ruling),
                          "no_answer": sorted(ruled)}))
        return 0
    if info.get("phase") in DONE_PHASES:
        return fail("job %s is closed (%s): nothing to ask or answer" % (args.job, info.get("phase")))
    pane = runtime().whoami()
    me = whoami(state, pane)[0] if pane else None
    if not me or me[0] != "pm":
        return fail("only a PM can use oke peer")
    name = me[1]
    with locked():
        state = load_state()
        if args.action == "ask":
            if me[2] != info.get("pm"):
                return fail("job %s belongs to another PM" % args.job)
            n = read_peers(args.job).get("round", 0) + 1
            waiting = {}
            for key in all_keys(state):
                pm = (state["pms"].get(key) or {}).get("pm") or {}
                if key != me[2] and pm.get("agent") and open_jobs(state, key):
                    waiting[pm["agent"]] = {"pm": key, "nudged": 0}
            write_json_atomic(peers_path(args.job), {"round": n, "asker": name, "waiting": waiting})
            peer_log(args.job, u"## round %d (%s)" % (n, time.strftime("%Y-%m-%d %H:%M")))
            peer_log(args.job, u"- ask (%s): %s" % (name, text))
            for pm in sorted(waiting):
                queue_mail(pm, name, "peer ask (job %s, round %d): %s. Answer with: %s"
                           % (args.job, n, text, ANSWER_HINT % args.job))
            print(json.dumps({"round": n, "asked": sorted(waiting)}))
            return 0
        if not isinstance((read_peers(args.job).get("waiting") or {}).get(name), dict):
            return fail("%s was not asked about job %s (or answered already)" % (name, args.job))
        data = read_peers(args.job)
        data["waiting"].pop(name, None)
        write_json_atomic(peers_path(args.job), data)
        peer_log(args.job, u"- answer (%s): %s" % (name, text))
        asker = data.get("asker") or ((state["pms"].get(info.get("pm")) or {}).get("pm") or {}).get("agent")
        if asker:
            queue_mail(asker, name, "Job %s: peer answer from %s (round %d): %s"
                       % (args.job, name, data.get("round", 1), text))
        print(json.dumps({"waiting": sorted(peer_waiting(state, args.job))}))
        return 0


def deliver(agent):
    """Type the queued messages into `agent`, which the caller saw idle. They leave the
    inbox only after herdr took them, so a failed prompt loses nothing. A runtime that
    cannot type (bg) answers "ask_caller": the text is returned for the waiting Claude
    session to send with SendMessage."""
    if not inbox_messages(agent):
        return None
    lock = "deliver-" + agent
    if not try_lock(lock):
        return None  # another wait delivers right now
    try:
        msgs = inbox_messages(agent)
        if not msgs:
            return None
        msgs = fit_mail(msgs) or msgs[:1]  # the rest goes on the next delivery
        text = "OKe inbox: " + " | ".join(t for _, t in msgs)
        took = runtime().prompt(agent, text)
        if not took:
            return False
        # shortcut: with ask_caller the mail counts as read once handed out; a caller
        # compacted before its SendMessage loses it (the file stays in read/)
        mark_read(agent, msgs)
        return text if took == "ask_caller" else True
    finally:
        unlock(lock)


MAIL_CHARS = 16000  # one delivery's text: a command line (Windows: 32k) must hold it


def fit_mail(msgs):
    """The oldest messages whose text fits in one delivery (none when the first is too long)."""
    out, size = [], 0
    for m in msgs:
        size += len(m[1]) + 3
        if size > MAIL_CHARS:
            break
        out.append(m)
    return out


def mark_read(agent, msgs):
    """Move delivered inbox messages to read/ (kept a week, for a look back)."""
    if not msgs:
        return
    done = os.path.join(inbox_dir(agent), "read")
    os.makedirs(done, exist_ok=True)
    for path, _ in msgs:
        try:
            if os.path.exists(path):
                replace_file(path, os.path.join(done, os.path.basename(path)))
        except OSError:
            pass  # moved already (a job cancel drops its mail): the delivery still happened
    lower_mail_flag(agent)
    for old in os.listdir(done):
        try:
            if os.path.getmtime(os.path.join(done, old)) < time.time() - 7 * 86400:
                os.remove(os.path.join(done, old))
        except OSError:
            pass


def cmd_take_mail(args):
    """The agent's own mod takes its inbox after a turn ended, while the runtime may
    still call the agent working (a background subagent or task runs). Prints
    {"text": ..., "names": [...]} or {"text": null}. --give-back puts taken mail back
    when the mod could not submit it."""
    state = load_state()
    found = find_target(state, args.agent)
    rec = found[3] if found else {}
    if not found or found[0] == "orchestrator" or not args.pane or \
            args.pane not in (rec.get("pane"), "session:%s" % rec.get("session")):
        print(json.dumps({"text": None, "why": "not this pane's agent"}))
        return 0
    if args.give_back:
        done = os.path.join(inbox_dir(args.agent), "read")
        for name in args.give_back:
            if os.path.basename(name) != name or not name.endswith(".txt"):
                continue
            try:
                replace_file(os.path.join(done, name), os.path.join(inbox_dir(args.agent), name))
            except OSError:
                pass
        set_mail_flag(args.agent, True)
        print(json.dumps({"text": None, "given_back": len(args.give_back)}))
        return 0
    if retry_pending(os.path.join(agent_folder(*found), "api-retry.json")):
        print(json.dumps({"text": None, "why": "api retry pending"}))
        return 0
    lock = "deliver-" + args.agent
    if not try_lock(lock):
        print(json.dumps({"text": None, "why": "another delivery runs"}))
        return 0
    try:
        msgs = inbox_messages(args.agent)
        if not msgs:
            lower_mail_flag(args.agent)
            print(json.dumps({"text": None}))
            return 0
        msgs = fit_mail(msgs) or msgs[:1]  # the rest on the next look
        mark_read(args.agent, msgs)  # clears the flag when nothing is left
        print(json.dumps({"text": "OKe inbox: " + " | ".join(t for _, t in msgs),
                          "names": [os.path.basename(p) for p, _ in msgs]}, ensure_ascii=False))
        return 0
    finally:
        unlock(lock)


# ---------------------------------------------------------------- pending

# an assignment written (an approval or an answer acted on) but not sent yet comes before anything else:
# the user's answer is never pushed back by other jobs' reports
PENDING_RANKS = {"unsent": -1, "unassigned": -1, "split": 0, "report_done": 0, "answer": 0, "no_change": 0, "silent": 1,
                 "question": 1, "blocked": 1, "failed": 1, "peer": 1, "plan": 2, "released": 0}
ASKING_PHASES = ("planning", "working", "reviewing")


WORK_KINDS = ("execute", "research", "curate")  # assignments that start a job's work


def assignment_kind(job):
    """The `kind:` of a job's current PM assignment (its first line under `## Instruction`), or None."""
    try:
        with io.open(os.path.join(pm_job_dir(job), "assignment.md"), encoding="utf-8") as f:
            text = f.read()
    except (IOError, OSError, ValueError):
        return None
    body = text.split("\n---", 1)[1] if "\n---" in text else ""
    m = re.search(r"^kind:\s*([a-z]+)", body, re.M)
    return m.group(1) if m else None


def pm_job_report(job):
    """(assignment seq, report header, report mtime) of a job's PM channel."""
    folder = pm_job_dir(job)
    seq = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    report = os.path.join(folder, "report.md")
    try:
        mtime = os.path.getmtime(report)
    except OSError:
        mtime = None
    return seq, read_header(report) or {}, mtime


def pending_item(name, job):
    """What job `name` waits on the user (or the orchestrator) for, or None. The key
    names this very item, so a deferral ends by itself when seq or phase moves on."""
    phase = job.get("phase")
    if phase in DONE_PHASES or job.get("held"):
        return None  # a held job asks nothing until `job unhold`
    seq, report, mtime = pm_job_report(name)
    rtype = report.get("type") if seq is not None and report.get("seq") == seq else None
    ruling = peer_ruling(load_state(), name) if os.path.exists(peers_path(name)) else []
    if job.get("no_change"):
        # the user ended it with no change and a compaction came before `job phase done`
        kind, since, mark = "no_change", job.get("phase_at"), "end"
    elif phase == "working" and "start_seq" in job and job["start_seq"] == seq:
        # phase set first (approval, a curate start), its assignment never
        # written: the report is not the work's, and this job must not look done
        kind, since, mark = "unassigned", job.get("phase_at"), seq
    elif seq is None and phase == "intake" and job.get("split_from"):
        kind, since, mark = "split", job.get("phase_at"), job.get("split_from")  # a PM split it off
    elif seq is not None and job.get("sent_seq") != seq:
        kind, since, mark = "unsent", job.get("phase_at"), seq  # written, never sent
    elif rtype == "question" and pm_question_problem(name) and not is_silent(name, job, seq) and not ruling:
        return None  # the PM's wait sends it back to the PM to ask in the required form
    elif rtype in ("question", "blocked", "failed") and not (rtype == "question" and pm_question_problem(name)):
        kind, since, mark = rtype, mtime, seq
    elif rtype not in FINAL_TYPES and is_silent(name, job, seq) or rtype == "question" and not ruling:
        # no report, a bad one, or a wait the PM was told twice will not end
        kind, since, mark = "silent", mtime, seq
    elif ruling:
        # the PMs are in the mark: a later missing answer is a new item, even after a deferral
        kind, since, mark = "peer", os.path.getmtime(peers_path(name)), "%s:%s" % (job.get("sent_seq"), ",".join(ruling))
    elif rtype == "done" and (phase in ASKING_PHASES or phase == "intake" and is_answer(job)):
        # an older research job may report done still in intake: it is an answer too
        # an answer (`job answer`) ends with its report: no plan to show, nothing to review
        kind, since, mark = "answer" if is_answer(job) else "report_done", mtime, seq
    elif phase == "awaiting_approval" and job.get("queued"):
        # approved, waiting for another job in the same checkout: released once that one is out of the way
        if checkout_busy(load_state(), name):
            return None
        kind, since, mark = "released", job["queued"].get("at"), job["queued"].get("for")
    elif phase == "awaiting_approval":
        kind, since, mark = "plan", job.get("phase_at"), job.get("phase_at")
    else:
        return None
    key = "%s:%r" % (kind, mark)
    item = {"job": name, "kind": kind, "rank": PENDING_RANKS[kind], "since": since or 0,
            "key": key, "deferred": job.get("deferred") == key}
    if ruling and kind in ("peer", "question", "blocked", "failed"):
        item["peers"] = ruling  # the answer that settles this item must settle these too
    if job.get("auto") and not ruling:  # the user said not to ask again for this job (`job auto`)
        if kind == "plan":
            item["auto"] = "approve"
        elif kind == "question":
            picks = recommended_picks(name)
            if picks:
                item.update(auto="recommended", picks=picks)
    if kind == "blocked" and report.get("rule"):
        item["oke_rule"] = report["rule"]  # an OKe rule stops the work, not a dialog: a bug for OKe's maintainer
    if kind == "no_change":
        item["text"] = ("job %s ended with no change (the user agreed): do not ask again; finish it as the "
                        "Flow row says (wiki, `job phase done`, archive)" % name)
    if kind == "unassigned":
        item["text"] = ("job %s is in phase working but its assignment for that (execute or curate) "
                        "was never written: write and send it now" % name)
    if kind == "released":
        item["text"] = ("job %s was approved and waited for job %s in the same checkout, which is out of the "
                        "way now: run `$OKE job phase %s working`, then give the PM `kind: execute` (no question)"
                        % (name, job["queued"].get("for"), name))
    if kind == "report_done" and phase in ("working", "reviewing") and not is_answer(job) and review_block(name):
        # seen live: a PM reported a small job done with no review; the orchestrator, with nothing
        # to do, tried to commit it itself
        item["text"] = ("PM %s reported job %s done, but no passing review covers its latest work: never commit "
                        "it yourself. Give the PM `kind: answer`: \"Have it reviewed (the reviewer, or the review "
                        "subagent for a small job), then report done again.\"" % (job.get("pm"), name))
    if kind == "answer":
        item["text"] = ("job %s is answered: nothing changes. Tell the user the report's Summary, then "
                        "`job phase %s done` and `job archive %s`" % (name, name, name))
    if kind == "split":
        item["text"] = "PM %s split job %s: new job %s (%s)" % (job.get("pm"), job["split_from"], name,
                                                                job.get("path"))
        item.update(pm_fields(job.get("pm"), name))  # for the new job's PM assignment header
    return item


def cmd_pending(args):
    """The user queue, computed from state and files, so compaction loses nothing."""
    state = load_state()
    items = [i for i in (pending_item(n, j) for n, j in state["jobs"].items()) if i]
    items.sort(key=lambda i: (i["rank"], i["since"], i["job"]))
    for i in items:
        i["pm_job_dir"] = pm_job_dir(i["job"]).replace("\\", "/")
    print(json.dumps({"items": items}, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- main

def build_parser():
    parser = argparse.ArgumentParser(prog="oke")
    sub = parser.add_subparsers(dest="command")
    sub.required = True

    job = sub.add_parser("job")
    job_sub = job.add_subparsers(dest="action")
    job_sub.required = True
    new = job_sub.add_parser("new")
    new.add_argument("slug")
    new.add_argument("--pm", required=True, help="the PM the user picked")
    new.add_argument("--path", help="the folder the job changes, only when the user said it")
    new.add_argument("--workspace", choices=WORKSPACE_MODES,
                     help="only when the user said where: here (their checkout) or worktree (a new one)")
    new.add_argument("--research", action="store_true", help=argparse.SUPPRESS)  # older instructions: ignored
    new.add_argument("--shared-wiki", action="store_true",
                     help="the orchestrator's own job, curating the shared wiki: --pm only for its wiki log, no PM "
                          "works on it")
    ja = job_sub.add_parser("answer", help="the PM investigated and nothing needs to change: the job ends with "
                            "its done report (no plan, approval or review)")
    ja.add_argument("slug")
    ja.add_argument("--undo", action="store_true", help="while it still plans: the job needs a change after all")
    jb = job_sub.add_parser("brief", help="the plan as the user reads it before approving")
    jb.add_argument("slug", nargs="?")
    jb.add_argument("--json", action="store_true", help="every job awaiting approval, as JSON")
    jp = job_sub.add_parser("path", help="the PM sets the job's one path while planning")
    jp.add_argument("slug")
    jp.add_argument("path")
    sp = job_sub.add_parser("split", help="the PM splits work on another path into a new job")
    sp.add_argument("slug")
    sp.add_argument("new")
    sp.add_argument("--path", required=True)
    phase = job_sub.add_parser("phase")
    phase.add_argument("slug")
    phase.add_argument("phase")
    phase.add_argument("--workspace", choices=WORKSPACE_MODES,
                       help="with working: the user's answer at the approval (`continue here`: here)")
    job_sub.add_parser("cancel", help="the user gave the job up: close it, its children and its mail").add_argument("slug")
    hold = job_sub.add_parser("hold", help="the user sets the job aside: its agents close, nothing revives them")
    hold.add_argument("slug")
    hold.add_argument("--reason")
    job_sub.add_parser("unhold", help="bring a held job back").add_argument("slug")
    archive = job_sub.add_parser("archive")
    archive.add_argument("slug")
    defer = job_sub.add_parser("defer")
    defer.add_argument("slug")
    rounds = job_sub.add_parser("rounds", help="show a job's review round and limit, or set the limit")
    rounds.add_argument("slug")
    rounds.add_argument("n", nargs="?", type=int)
    output = job_sub.add_parser("output", help="what the job hands over: code (its branch) or result "
                                "(an answer or a run's outputs)")
    output.add_argument("slug")
    output.add_argument("output", choices=OUTPUTS)
    output.add_argument("--no-change", action="store_true",
                        help="the orchestrator, on the user's answer: end a job that changed nothing")
    clean = job_sub.add_parser("clean", help="remove a finished job's worktree and branch (the user said so)")
    clean.add_argument("slug")
    clean.add_argument("--force", action="store_true",
                       help="the user agreed: also an unmerged branch or uncommitted files")
    size = job_sub.add_parser("size", help="the job's size, which the PM decides while planning")
    size.add_argument("slug")
    size.add_argument("size", choices=SIZES)
    job_sub.add_parser("plan", help="the PM, after writing plan.md: refuses a plan too big to show or check"
                       ).add_argument("slug")
    job_sub.add_parser("triage", help="size hint and anchors from intake.md's User's words; says whether to "
                       "interview").add_argument("slug")
    jauto = job_sub.add_parser("auto", help="the user said: do not ask again for this job (approvals, questions "
                               "with a recommended option)")
    jauto.add_argument("slug")
    jauto.add_argument("--off", action="store_true", help="ask again")
    job.set_defaults(func=cmd_job)

    wk = sub.add_parser("wiki", help="read and write a wiki: capped pages, read before write, a log line per job")
    wk_sub = wk.add_subparsers(dest="action")
    wk_sub.required = True
    for name in ("read", "write", "log", "status", "prune", "archive", "pin", "unpin"):
        p = wk_sub.add_parser(name)
        if name in ("read", "write", "archive", "pin", "unpin"):
            p.add_argument("page")
        p.add_argument("--job", help="the wiki of the job's PM; with write and log, the job the lines are for")
        p.add_argument("--pm", help="the wiki of this PM (curation)")
        p.add_argument("--shared", action="store_true", help="the shared wiki (only the orchestrator writes it)")
        if name == "write":
            p.add_argument("--from", dest="source", required=True, help="a file holding the whole new page")
            p.add_argument("--base", required=True, help="the base `oke wiki read` printed (new for a new page)")
            p.add_argument("--note", required=True, help="what changed, for log.md")
            p.add_argument("--dup-ok", action="store_true", help="lines that only look like another page's")
            p.add_argument("--merging", action="append", help="a page merged into this one (archived next)")
        if name == "log":
            p.add_argument("--note", required=True)
        if name == "prune":
            p.add_argument("--apply", action="store_true", help="move them; without it only list them")
        if name == "archive":
            p.add_argument("--reason", required=True)
    wk.set_defaults(func=cmd_wiki)

    spawn = sub.add_parser("spawn")
    spawn.add_argument("assignment")
    where = spawn.add_mutually_exclusive_group()  # neither: next to the caller
    where.add_argument("--pane")
    where.add_argument("--split-from")
    spawn.add_argument("--resume")
    spawn.set_defaults(func=cmd_spawn)

    sub.add_parser("unwatched", help="PMs with open jobs that no wait watches (the mod)").set_defaults(
        func=cmd_unwatched)
    wait = sub.add_parser("wait")
    wait.add_argument("agent")
    wait.add_argument("--report")
    wait.add_argument("--seq", type=int)
    wait.add_argument("--jobs", action="store_true")
    wait.add_argument("--poll", type=float, default=None)
    wait.add_argument("--after-blocked", action="store_true")
    wait.add_argument("--for", dest="max_seconds", type=float, default=None,
                      help="give up after this many seconds with `still` (the mod's own waits)")
    wait.set_defaults(func=cmd_wait)

    status = sub.add_parser("status")
    status.add_argument("--claim", action="store_true")
    status.set_defaults(func=cmd_status)

    revive_p = sub.add_parser("revive")
    revive_p.add_argument("agent")
    revive_p.add_argument("--reset", action="store_true")
    revive_p.add_argument("--auto", action="store_true")  # autonomy full: refuses a second one in a row
    revive_p.set_defaults(func=cmd_revive)

    resume_all = sub.add_parser("resume-all")
    resume_all.set_defaults(func=cmd_resume_all)

    tick = sub.add_parser("tick")
    tick.add_argument("--pane", required=True)
    tick.add_argument("--session", help="the session the mod runs in")
    tick.add_argument("--board", action="store_true")
    tick.add_argument("--events-from", type=int)
    tick.set_defaults(func=cmd_tick)

    answered = sub.add_parser("answered", help="the orchestrator's user answered a popup (mod)")
    answered.add_argument("--pane", required=True)
    answered.add_argument("--session")
    answered.set_defaults(func=cmd_answered)

    take = sub.add_parser("take-mail", help="the agent's mod takes its inbox after a turn (mod)")
    take.add_argument("--agent", required=True)
    take.add_argument("--pane", required=True)
    take.add_argument("--give-back", nargs="+", metavar="NAME")
    take.set_defaults(func=cmd_take_mail)

    boundary = sub.add_parser("boundary", help="the assignments this agent has answered (mod)")
    boundary.add_argument("--pane", required=True)
    boundary.add_argument("--session", help="the session the mod runs in")
    boundary.set_defaults(func=cmd_boundary)
    retry = sub.add_parser("api-retry")
    retry.add_argument("--pane", required=True)
    retry.add_argument("--session", help="the session the mod runs in")
    retry.add_argument("--attempt", type=int, default=1)
    retry.add_argument("--error", default="")
    retry.add_argument("--clear", action="store_true")
    retry.set_defaults(func=cmd_api_retry)

    interview = sub.add_parser("interview")
    interview.add_argument("job")
    for name, _ in DIMENSIONS:
        # seen live: an orchestrator passed the goal's text and got only "invalid float value"
        interview.add_argument("--" + name, type=clarity, required=True, metavar="0..1",
                               help="how clear the user's %s is, a score from 0 to 1, never its text" % name)
    interview.add_argument("--question")
    interview.add_argument("--answer")
    interview.add_argument("--stop", action="store_true", help="the user chose to stop asking")
    interview.set_defaults(func=cmd_interview)

    pending = sub.add_parser("pending")
    pending.set_defaults(func=cmd_pending)

    sub.add_parser("extras", help="what a child's assignment may switch on").set_defaults(func=cmd_extras)
    cost = sub.add_parser("cost", help="tokens per job, PM and orchestrator, from the usage.csv files")
    cost.add_argument("job", nargs="?")
    cost.set_defaults(func=cmd_cost)

    for name, helptext in (("agents", "names of the running agents"),
                           ("read", "the agent's screen"), ("keys", "press keys in the agent"),
                           ("attach", "show the agent to the user"), ("close", "close a place"),
                           ("place", "a place for a PM that never ran"),
                           ("worktree", "create or remove a job's worktree")):
        p = sub.add_parser(name, help=helptext)
        p.set_defaults(func=cmd_rt, rt=name)
        if name in ("read", "keys", "attach"):
            p.add_argument("agent")
        if name == "keys":
            p.add_argument("keys", nargs="+")
        if name == "close":
            p.add_argument("place", nargs="+")
        if name == "place":
            p.add_argument("pm", help="the PM's name")
        if name == "worktree":
            p.add_argument("job", nargs="?")
            p.add_argument("--remove", metavar="ID")
            p.add_argument("--job", dest="remove_job", help="with --remove: the job the worktree is for")

    pm = sub.add_parser("pm", help="the PMs: named roles, each with its own wiki")
    pm_sub = pm.add_subparsers(dest="action")
    pm_sub.required = True
    pm_sub.add_parser("add").add_argument("name")
    pl = pm_sub.add_parser("list")
    pl.add_argument("--path", help="mark the PM whose places hold this path as recommended")
    p = pm_sub.add_parser("rename")
    p.add_argument("name")
    p.add_argument("new")
    p = pm_sub.add_parser("remove")
    p.add_argument("name")
    p.add_argument("--cancel", action="store_true", help="the user agreed: cancel its open and held jobs")
    pm.set_defaults(func=cmd_pm)

    pc = sub.add_parser("path-check", help="may this agent write the file (mod)")
    pc.add_argument("--pane", required=True)
    pc.add_argument("--session", help="the session the mod runs in")
    pc.add_argument("--path", required=True)
    pc.set_defaults(func=cmd_path_check)

    board = sub.add_parser("board", help="the board as text, for hosts without the mod pane")
    board.add_argument("--full", action="store_true", help="also each job's PM, agents, cost and tasks")
    board.set_defaults(func=cmd_board)

    send = sub.add_parser("send")
    send.add_argument("agent")
    send.add_argument("text", nargs="+")
    send.add_argument("--job")
    send.set_defaults(func=cmd_send)

    peer = sub.add_parser("peer", help="PMs ask each other about the impact of a change")
    peer.add_argument("action", choices=["ask", "answer", "status"])
    peer.add_argument("job")
    peer.add_argument("text", nargs="*")
    peer.set_defaults(func=cmd_peer)

    hook = sub.add_parser("compact-hook")
    hook.set_defaults(func=cmd_compact_hook)

    automate.add_parser(sub, lambda args: automate.cmd(args, oke_home(), native_path))
    return parser


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    try:
        return args.func(args)
    except StateError as e:
        return fail(str(e))
    except HerdrError as e:
        if e.code != "herdr_unavailable":
            try:
                who = runtime().name
            except Exception:  # noqa: BLE001 - only the message's first word
                who = "runtime"
            return fail("%s error: %s" % (who, e))
        # exit 2: the runtime itself is unreachable. Callers must not read this as "agent gone".
        try:
            who = runtime().name
        except Exception:  # noqa: BLE001 - only the message's first word
            who = "runtime"
        sys.stderr.write("%s unavailable: %s\n" % (who, e.message))
        return 2


if __name__ == "__main__":
    # Screen text contains characters a legacy locale (cp949, C) cannot encode.
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
