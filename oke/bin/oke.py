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


def path_aliases(paths):
    """[[real path, the path OKe names], ...] for each of `paths` a symbolic link leads elsewhere."""
    out = []
    for p in paths:
        if p and os.path.normcase(os.path.realpath(p)) != os.path.normcase(os.path.abspath(p)):
            out.append([os.path.realpath(p).replace("\\", "/"), p.replace("\\", "/")])
    return out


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
    if kind != "command" or not command or check_unfit(job):
        return None
    return command


def check_unfit(job):
    """Why the plan's Check command cannot be the reviewer's (a permission rule cannot hold
    parentheses or a line break), with what to do instead; else None."""
    kind, command = check_spec(job) if job else (None, None)
    if kind != "command" or not command or not re.search(r"[()\r\n]", command):
        return None
    return ("the plan's Check command `%s` holds %s: the reviewer may run only a one-line command without "
            "parentheses. Put a longer check in a script file (in the repository, or in the job folder "
            "%s) and name it as the Check command (`bash <script>`, `python <script>`)"
            % (re.sub(r"\s*[\r\n]+\s*", " ", command)[:200],
               "a line break" if re.search(r"[\r\n]", command) else "parentheses",
               native_path(os.path.join(oke_home(), "jobs", job)).replace("\\", "/")))

# The mod's GIT_DENIED as permission rules, which Claude Code enforces itself (the mod's
# check reads the command text only). shortcut: prefix rules miss `git -C <dir> push` and
# git run from a script; the mod's regex still catches the first.
# a plain `git push` is allowed; a push that rewrites or deletes what the remote has is not.
# A rule cannot name a `:ref` delete push (a rule ending in `:*` is a prefix rule, so `* :*`
# never matches): the mod's check denies it.
PUSH_DENY_RULES = ["Bash(git push %s:*)" % f for f in ("--force", "-f", "--force-with-lease", "--delete", "-d",
                                                      "--mirror", "--prune")] + \
                  ["Bash(git push *%s*)" % f for f in (" --force", " -f", " --delete", " -d", " --mirror", " --prune",
                                                      " +")]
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
            return fail("no PM %s: `$OKE pm add %s --about \"<what it is for>\"` first" % (args.pm, args.pm))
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
            if not (info.get("worktree") or {}).get("path") \
                    and latest_report(os.path.join(oke_home(), "jobs", args.job), r"-w\d+$"):
                # seen live: a PM made one for a job that worked in place, and the change it reviewed
                # was not there: it sat uncommitted in the user's checkout
                return fail("job %s works in place: its change is in %s, not on a branch. A new worktree would "
                            "hold none of it: go on in place" % (args.job, info.get("path")))
            start = None
            if args.start_from:  # the PM's word: its new branch oke/<job> starts there (another job's branch)
                code, start = git_out(checkout_dir(info), "rev-parse", "-q", "--verify",
                                      args.start_from + "^{commit}")
                if code != 0 or not start:
                    return fail("%s is no commit in %s (a branch merged and deleted?): start job %s from the "
                                "base branch, without --from" % (args.start_from, info.get("path"), args.job))
            # the branch name is fixed: `job clean` and the board look for oke/<job>
            # its tab opens in the PM's workspace: next to the PM's pane, else the caller's
            near = worktree_near(rt, info)
            out = rt.worktree_create(native_path(info["path"]), "oke/" + args.job, args.job,
                                     start=start, near=near)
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
                    save_state(state)
            if start:
                out["start"] = start  # its own work is after this commit: the review diff starts there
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


def pm_wiki_path(name):
    """Where PM `name`'s wiki lives: `<wiki_path>/pms/<name>`."""
    return os.path.join(load_config()["wiki_path"], "pms", name)


def wiki_dir(name):
    """The PM's wiki folder (one per PM), made if missing."""
    path = pm_wiki_path(name)
    if not os.path.isdir(path):
        os.makedirs(path)
    return path


def shared_wiki():
    """The shared wiki: the orchestrator writes it, everyone reads it."""
    path = os.path.join(load_config()["wiki_path"], "shared")
    if not os.path.isdir(path):
        os.makedirs(path)
    return path


def pm_dir(name):
    """A PM's own folder, also its session's working folder."""
    return os.path.join(oke_home(), "pms", name)


PM_NAME = re.compile(r"^[a-z][a-z0-9-]{0,23}$")


def about_problem(about):
    """Why `about` cannot be a PM's soul.md (the user's description of it), or None."""
    text = " ".join((about or "").split())
    if not text:
        return "say what this PM is for: --about \"<the user's words, at most %d characters>\"" % wiki.SOUL_CHARS
    if len(text) > wiki.SOUL_CHARS:
        return ("--about is %d characters; a PM's description is at most %d: shorten it with the user"
                % (len(text), wiki.SOUL_CHARS))
    return None


def pm_name_problem(name):
    """Why `name` cannot name a PM, or None."""
    if not PM_NAME.match(name or ""):
        return "bad PM name %r: lowercase letters, digits and -, at most 24, starting with a letter" % name
    if name in ("orchestrator", ORCH_NAME, "shared") or re.search(r"-(w\d+|rv\d*)$", name):
        return ("PM name %r is taken by OKe (the orchestrator, the shared wiki, or a worker or reviewer name)"
                % name)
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


def home_areas(state, me):
    """The folders under $OKE_HOME agent `me` may Edit or Write: its own folder, a PM's
    open jobs' folders (not held ones), and tmp/. Never state.json, config.json, another PM's folder,
    automations/ or the wikis."""
    role, name, pm, record = me
    out = [agent_folder(role, name, pm, record), os.path.join(oke_home(), "tmp")]
    if role == "pm":
        out += [os.path.join(oke_home(), "jobs", n) for n in open_jobs(state, pm)]  # not held ones
    return [real_dir(d) for d in out if d]


def memory_snapshot(pm, soul=False):
    """The wikis' snapshot a session of PM `pm`'s (its own with `soul`, else a worker's or
    reviewer's) gets in its assignment; `pm` None: the shared wiki only."""
    return wiki.snapshot(shared_wiki(), wiki_dir(pm) if pm else None, pm, soul)


def seal_snapshot(path, pm):
    """Write a fresh snapshot into the assignment at `path` (a worker's, reviewer's or a PM's
    job assignment) as its session starts or the assignment is handed over. Best effort."""
    try:
        return wiki.seal(path, memory_snapshot(pm))
    except (IOError, OSError, wiki.WikiError):
        return False


def write_pm_assignment(state, name, bump=True):
    """The PM's standing assignment, which OKe keeps: who it is, its wiki, and the snapshot of
    its soul.md and the wikis' memory, written again at each start (`bump` False keeps its seq)."""
    folder = pm_dir(name)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, "assignment.md")
    old = (read_header(path) or {}).get("seq")
    if not bump and isinstance(old, int):
        old -= 1
    lines = [u"agent: %s" % name, u"role: pm", u"parent: orchestrator",
             u"cwd: %s" % folder.replace("\\", "/"),
             u"wiki: %s" % wiki_dir(name).replace("\\", "/"),
             u"shared_wiki: %s" % shared_wiki().replace("\\", "/"),
             u"seq: %d" % ((old + 1) if isinstance(old, int) else 1), u"---", u"## Goal",
             u"You are PM %s. Each job has one path, which you find while planning (the paths of your" % name,
             u"jobs so far are your places: `$OKE pm list`). Each job has its own assignment at",
             u"$OKE_HOME/jobs/<job>/pm/assignment.md and its own report at $OKE_HOME/jobs/<job>/pm/report.md.",
             u'New instructions arrive as messages that start with "OKe inbox:".', u"",
             memory_snapshot(name, soul=True)]
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines).rstrip(u"\n") + u"\n")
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
            entry = {"name": name, "about": wiki.soul_about(pm_wiki_path(name)),
                     "places": places, "alive": pm_alive(state, name),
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
            problem = about_problem(args.about)
            if problem:
                return fail(problem)
            try:
                about = wiki.write_soul(wiki_dir(args.name), args.name, args.about)
            except wiki.WikiError as e:
                return fail(str(e))
            state["pms"][args.name] = {"pm": {}, "places": []}
            save_state(state)
            write_pm_assignment(state, args.name)
            out = {"name": args.name, "about": about, "pm_dir": pm_dir(args.name).replace("\\", "/"),
                   "wiki": wiki_dir(args.name).replace("\\", "/")}
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.name not in state["pms"]:
            return fail("no PM %s" % args.name)
        if args.action == "soul":
            problem = about_problem(args.about)
            if problem:
                return fail(problem)
            try:
                about = wiki.write_soul(wiki_dir(args.name), args.name, args.about)
            except wiki.WikiError as e:
                return fail(str(e))
            wiki.log(wiki_dir(args.name), "user", "soul.md: " + about)
            # a running PM reads it at its next start (its session keeps the one it started with)
            print(json.dumps({"name": args.name, "about": about}, ensure_ascii=False))
            return 0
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
            old_wiki, new_wiki = pm_wiki_path(args.name), pm_wiki_path(args.new)
            if os.path.exists(new_wiki) and os.path.exists(old_wiki) and os.listdir(new_wiki):
                return fail("a wiki named %s exists already" % args.new)
            left = stop_pm(state, args.name)
            try:
                move_folders([(pm_dir(args.name), pm_dir(args.new)), (inbox_dir(args.name), inbox_dir(args.new)),
                              (old_wiki, new_wiki)])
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
            done = board_done()  # its finished cards carry over too
            if any(e.get("pm") == args.name for e in done.values()):
                for e in done.values():
                    if e.get("pm") == args.name:
                        e["pm"] = args.new
                write_json_atomic(board_done_path(), done)
            out = {"name": args.new, "pm_dir": pm_dir(args.new).replace("\\", "/")}
            try:
                wiki.rename_soul(new_wiki, args.new)  # its heading names the PM
            except (IOError, OSError) as e:
                out["soul_not_renamed"] = "soul.md still names %s in its heading: %s" % (args.name, e)
            write_pm_assignment(state, args.new)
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
            wiki_old = pm_wiki_path(args.name)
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
        done = board_done()  # its done cards go with it: a later PM of this name starts clean
        if any(e.get("pm") == args.name for e in done.values()):
            write_json_atomic(board_done_path(), dict((j, e) for j, e in done.items() if e.get("pm") != args.name))
        save_state(state)
    out = {"removed": args.name, "cancelled": busy, "archive": archive}
    if panes:
        out["not_closed"] = panes  # the runtime did not close them: the user closes them
    print(json.dumps(out))
    return 0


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
            return fail("no PM %s: `$OKE pm add %s --about \"<what it is for>\"` first" % (agent, agent))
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

    # what the wikis hold as this session starts: frozen for the session
    if role == "pm":
        if real_dir(os.path.dirname(path)) == real_dir(pm_dir(key)):
            write_pm_assignment(state, key, bump=False)
    else:
        seal_snapshot(path, key)

    # A report left by an earlier run would satisfy the first `oke wait` at once.
    stale = os.path.join(os.path.dirname(path), "report.md")
    if os.path.exists(stale):
        os.remove(stale)
    if role == "reviewer":  # what the review sees: done needs the files unchanged (else `job review` tells why)
        record_review_tree(header["job"])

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
                 "option at most 200 characters; `(Recommended)` after the option you advise)")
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
    picks = []
    for q in parse_questions(text):
        if q["asks"]:  # a review past its cap: never answered for the user
            return None
        marked = [o for o, _ in q["options"] if RECOMMENDED.search(o)]
        if len(marked) != 1:
            return None
        picks.append(marked[0])
    return picks or None


def question_problem(report, words=None):
    """Why a PM's `question` report does not ask the user in the required form, or None.
    `words`: the user's words for the job; when they are mostly Hangul, each question must be too."""
    text = text_section(report_body(report), "Questions")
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


REVIEW_TELL_GRACE = 900  # seconds a PM told to have its job reviewed gets before the orchestrator hears


def unreviewed_done(state, job, header):
    """Why a PM's done report for `job` comes too early, or None: the job works or is reviewed and has
    no passing review saved (once one is, the same report comes through). Seen live: a PM reported done while its reviewer still ran, never saved
    the reviewer's answer, and the orchestrator's `job phase done` was refused."""
    if header.get("type") != "done" or (state["jobs"].get(job) or {}).get("phase") not in ("working", "reviewing"):
        return None
    return review_block(job, content=False)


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
                      and not unreviewed_done(state, j[0], j[2])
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
            # seen live, again and again: a PM answered a question with a done report (its plan, if any,
            # changes nothing) and never ran `job answer`; the orchestrator could then end it no way
            answered = header["type"] == "done" and answered_by_report(current["jobs"][name], name)
            if answered:
                current["jobs"][name]["answer"] = True
            save_state(current)
            if header["type"] in ("done", "failed"):
                end_peer_talk(name)  # the plan (or the job) is settled: nobody waits for answers now
        if answered:
            return "report done %s (an answer: OKe recorded it as one; run `$OKE job phase %s done` now, " \
                "then tell the user the answer)" % (name, name)
        if header["type"] == "done" and state["jobs"][name].get("phase") in ("working", "reviewing"):
            # seen live: an orchestrator told the user a job was done and never ran `job phase done`
            return "report done %s (its review passed: run `$OKE job phase %s done` now, then tell the user)" \
                % (name, name)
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
            # its agents died (a crash took them with it): name them, or "continue" alone does not help
            gone = dead_children(state, key, name)
            return "?idle_no_report %s%s" % (name, (" its agents are gone: %s; revive each with "
                                                    "`$OKE revive <name>`, then wait on it" % ", ".join(gone))
                                             if gone else "")
        problem = None
        early = unreviewed_done(state, name, header)
        if early:
            tell = ("Job %s: your done report came before a passing review: %s. Have it reviewed (OKe saves an "
                    "oke:reviewer's answer there as it finishes), then write your done report again" % (name, early))
            told = state["jobs"][name].get("review_told") or [None, 0]
            if told[0] != seq:
                # seen live: the orchestrator passed this on as a `kind: answer` assignment, and the PM
                # took it for an answer and wrote done again: OKe tells the PM itself, once per seq
                with locked():
                    current = load_state()
                    if name in current["jobs"]:
                        current["jobs"][name]["review_told"] = [seq, time.time()]
                        save_state(current)
                queue_mail(agent, "oke", tell)
                continue
            if time.time() - told[1] < REVIEW_TELL_GRACE:
                continue  # told: its review takes a while (a free model's reviewer, minutes)
            problem = "bad_report %s" % tell.split(": ", 1)[1]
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
    """`wait_body`, then the wait's mark says it ended when it is still this wait's: the mod refuses
    a second wait only while one runs (seen live: an orchestrator started a wait each time the one it
    replaced ended, and never ended its turn). `unwatched` still counts the mark's time."""
    token = claim_wait(agent)
    try:
        return wait_body(agent, token, report, seq, poll, max_polls, after_blocked, jobs_key, max_seconds)
    finally:
        mark = read_json(wait_mark(agent), None)
        if isinstance(mark, dict) and mark.get("token") == token:
            try:
                write_json_atomic(wait_mark(agent), {"token": token, "ended": True})
            except (IOError, OSError):
                pass


def wait_body(agent, token, report, seq, poll, max_polls, after_blocked, jobs_key, max_seconds):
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


def dead_children(state, key, job=None):
    """The children of PM `key` (of `job` only, if given) that are gone while their open job
    still needs them: the newest of their role, their step not finished."""
    jobs = set(open_jobs(state, key))
    children = read_children(key)
    out = []
    for name, rec in sorted(children.items()):
        if rec.get("job") not in jobs or (job and rec.get("job") != job):
            continue
        if name not in newest_children(rec["job"], children) or step_finished(name, key, rec):
            continue  # a newer agent took its place, or it finished its step: nothing to revive
        try:
            if look_at(name, agent_folder(rec.get("role") or "worker", name, key, rec)) == "gone":
                out.append(name)
        except HerdrError:
            pass  # herdr is unreachable: the PM's own check decides
    return out


def dead_note(names):
    return (" These agents of your open jobs are gone and their work is not finished: %s. Revive each "
            "with `$OKE revive <name>`, then wait on it." % ", ".join(names)) if names else ""


def pm_jobs_note(state, key, dead=False):
    """The job assignments a restarted or compacted PM has to re-read; `dead`: also its
    children that died with it."""
    paths = [os.path.join(pm_job_dir(j), "assignment.md").replace("\\", "/")
             for j in sorted(open_jobs(state, key))]
    paths = [p for p in paths if os.path.exists(p)]
    note = (" Then re-read the assignment of each open job: %s." % ", ".join(paths)) if paths else ""
    held = held_jobs(state, key)
    if held:
        note += (" The user put these jobs on hold: %s. Do not work on them or start their agents "
                 "until a message says one is back." % ", ".join(held))
    if dead:
        note += dead_note(dead_children(state, key))
    return note


def pm_owns(job, key):
    """Job record `job` is PM `key`'s to work on."""
    return job.get("pm") == key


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
        if role == "pm":  # a new session: a fresh snapshot of the wikis
            write_pm_assignment(state, key, bump=False)
        else:
            seal_snapshot(path, key)
        prompt = REVIVE_PROMPT.format(role=role, path=path)
        if role == "pm":
            prompt += pm_jobs_note(state, key, dead=True)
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


def job_summary(job_dir):
    """The first line of a job's intake.md `## Desired result` ("" when there is none)."""
    try:
        with io.open(os.path.join(job_dir, "intake.md"), encoding="utf-8-sig") as f:
            text = f.read()
    except (IOError, OSError, UnicodeDecodeError):
        return ""
    for line in (text_section(text, "Desired result") or "").splitlines():
        if line.strip():
            return line.strip().lstrip("-* ").strip()
    return ""


# the steps of a job, as the board shows them, and the one each plain step is on
STEPS = ["plan", "approve", "work", "review", "done"]
ANSWER_STEPS = ["plan", "answer", "done"]
STEP_AT = {"taking the request": 0, "planning": 0, "awaiting approval": 1, "working": 2, "reviewing": 3}


def job_steps(step, answer=False):
    """([the job's steps], the index of the one it is on) for a plain step of job_step;
    `answer`: a job that ends with its PM's answer."""
    if step == "answering":
        return list(ANSWER_STEPS), 1
    steps = list(ANSWER_STEPS if answer else STEPS)
    return steps, len(steps) - 1 if step == "done" else STEP_AT.get(step, 0)


def job_step(job, info, pm_report):
    """Where the job is, in plain words, for the board."""
    phase = info.get("phase")
    if phase == "done":
        step = "done"
    elif phase == "failed":
        step = "stopped"
    elif is_answer(info):
        step = "answering"
    elif phase == "intake":
        step = "taking the request"
    elif phase == "planning":
        step = "planning"  # the planner subagent, or the PM itself for a small job
    elif phase == "awaiting_approval":
        step = "awaiting approval"
    else:
        on = wait_target(pm_report) if pm_report.get("type") == "waiting" else ""
        reviewing = phase == "reviewing" or on.startswith("review subagent") or bool(
            re.match(re.escape(job) + r"-rv", on))
        step = "reviewing" if reviewing else "working"
    return step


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


def newest_children(job, children):
    """The newest child of each role of `job` (`<job>-w2` after `-w1`, `-rv2` after `-rv`)."""
    best = {}
    for name, rec in children.items():
        if rec.get("job") != job or not name.startswith(job + "-"):
            continue
        m = re.match(r"^([a-z-]*?)(\d*)$", name[len(job) + 1:])
        kind, n = (m.group(1), int(m.group(2) or 1)) if m else (name, 1)
        if kind not in best or n > best[kind][0]:
            best[kind] = (n, name)
    return set(name for _, name in best.values())


def step_finished(name, key, rec):
    """The child reported a final type for its assignment's seq."""
    folder = agent_folder(rec.get("role") or "worker", name, key, rec)
    seq = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    report = read_header(os.path.join(folder, "report.md")) or {}
    return seq is not None and report.get("seq") == seq and report.get("type") in FINAL_TYPES


def board_tree(state, agents, only_key=None):
    tree = []
    done = board_done()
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
            newest = newest_children(job, children)
            for n in nodes:
                # the hold closed it, like the PM's "off": not hurt. Its cleared pane says so
                # after the unhold too, until the PM revives it. One a newer agent of its role
                # replaced, or that finished its step, is history: not hurt either (seen live:
                # a crash-killed w1 kept a job red while its w2 worked)
                if n["status"] == "dead" and (info.get("held") or not n["pane"] or n["agent"] not in newest
                                              or step_finished(n["agent"], key, children[n["agent"]])):
                    n["status"] = "off"
            waiting = pending_item(job, info)
            pm_report = read_header(os.path.join(pm_job_dir(job), "report.md")) or {}
            subagent = pm_report.get("type") == "waiting" and "subagent" in str(pm_report.get("on") or "")
            step = job_step(job, info, pm_report)
            steps, at = job_steps(step, is_answer(info))
            seq, _, report_at = pm_job_report(job)
            # when this step began: the PM's `waiting` report for it (planner, worker, review), else the phase
            since = report_at if pm_report.get("type") == "waiting" and pm_report.get("seq") == seq \
                and report_at else info.get("phase_at")
            jobs.append({"since": since, "auto": bool(info.get("auto")),
                         "job": job, "phase": info.get("phase"), "agents": nodes,
                         "words": users_words(os.path.join(oke_home(), "jobs", job)), "step": step,
                         "summary": job_summary(os.path.join(oke_home(), "jobs", job)), "steps": steps, "at": at,
                         "size": info.get("size"), "direct": bool(info.get("direct")),
                         "held": bool(info.get("held")), "subagent": subagent,
                         "pending": waiting["kind"] if waiting and not waiting["deferred"] else None,
                         # `job auto` answers it without the user: not counted as waiting for them
                         "auto_pending": bool(waiting and waiting.get("auto")),
                         "oke_rule": bool(waiting and waiting.get("oke_rule")),
                         # where it works: its worktree, or the path itself
                         "path": native_path((info.get("worktree") or {}).get("path") or info["path"])
                         if info.get("path") else "path?",
                         "peer_wait": sorted(peer_waiting(state, job))})
        jobs.extend(board_done_jobs(key, set(state["jobs"]), done))
        node = board_node("pm", pm["agent"], key, pm, agents) if pm and pm.get("agent") else None
        if node and node["status"] == "dead" and not open_jobs(state, key):
            node["status"] = "off"  # nothing for it to do (its jobs are done or on hold): not stuck
        tree.append({"name": key, "key": key, "jobs": jobs, "pm": node})
    return tree


def board_done_path():
    """The finished jobs the board still shows, until the user clears them: {job: {pm, folder}}."""
    return os.path.join(oke_home(), "board-done.json")


def board_done():
    done = read_json(board_done_path(), {})
    return dict((k, v) for k, v in done.items() if isinstance(v, dict)) if isinstance(done, dict) else {}


def board_done_jobs(key, live, done):
    """Cards of PM `key`'s archived done jobs the user has not cleared yet, newest first.
    `live`: the jobs in the state (a name in both is a new job: the state's wins); `done`: board_done()."""
    out = []
    for job, entry in done.items():
        folder = entry.get("folder") or ""
        if entry.get("pm") != key or job in live or not os.path.isdir(folder):
            continue
        info = read_json(os.path.join(folder, "job.json"), {})
        info = info if isinstance(info, dict) else {}
        steps, at = job_steps("done", is_answer(info))
        out.append({"since": None, "auto": False, "job": job, "phase": "done", "agents": [],
                    "words": users_words(folder), "step": "done", "summary": job_summary(folder),
                    "steps": steps, "at": at, "size": info.get("size"), "direct": bool(info.get("direct")),
                    "held": False, "subagent": False, "pending": None, "auto_pending": False,
                    "oke_rule": False, "archived": True, "peer_wait": [],
                    "path": native_path((info.get("worktree") or {}).get("path") or info["path"])
                    if info.get("path") else "path?", "_at": os.path.basename(folder)[-15:]})
    out.sort(key=lambda j: j["_at"], reverse=True)
    for j in out:
        del j["_at"]
    return out


def dismiss_job(job):
    """The user cleared a finished job's card (the board's X): it leaves the board; its archive stays."""
    with locked():
        done = board_done()
        if job not in done:
            return fail("job %s has no finished card on the board" % job)
        done.pop(job)
        write_json_atomic(board_done_path(), done)
    print(json.dumps({"dismissed": job}))
    return 0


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


def board_lines(tree, full=False):
    """The board as (depth, text) lines: what waits for the user, then per PM each open job: its
    name and where it is, its goal, the user's words and its steps, the one it is on in brackets
    (`full`: also its path, agents, cost and tasks)."""
    out = []
    cut = []  # some words were cut: one hint at the end names --full

    def said(words, job):
        """The user's words with their label (`full`: whole, else cut at WORDS_SHORT)."""
        if not words:
            return "(job %s)" % job
        shown = words if full else short_words(words, job)
        if shown != words:
            cut.append(job)
        return SAID + shown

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
        shown = [j for j in repo["jobs"] if j["phase"] != "failed"]  # a done job until the user clears it
        if not shown and not full:
            continue
        out.append((0, "PM %s" % repo["name"]))
        if full and repo["pm"]:
            agent(repo["pm"], 1)
        for job in shown:
            now = job.get("step") or job["phase"]
            if job.get("since") and job["phase"] != "done":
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
            out.append((1, "job %s: %s" % (job["job"], now)))
            if job.get("summary"):
                out.append((2, job["summary"]))
            if job.get("words"):  # no intake yet: its name is all there is
                out.append((2, said(job["words"], job["job"])))
            steps, at = job.get("steps") or STEPS, job.get("at") or 0
            out.append((2, u" › ".join("[%s]" % s if i == at else s for i, s in enumerate(steps))))
            if full:
                out.append((2, "at %s" % (job.get("path") or "path?")))
                for n in job["agents"]:
                    agent(n, 2)
    if not any(j["phase"] != "failed" for repo in tree for j in repo["jobs"]) and not any(repo["pm"] for repo in tree):
        return [(0, "no OKe agents yet")]
    if cut:
        out.append((0, FULL_HINT))
    return out


def cmd_board(args):
    """The board for hosts that cannot draw the mod's pane (SDK hosts)."""
    state = load_state()
    lines = board_lines(board_tree(state, list_agents()), full=args.full)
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
        # a folder reached through a symbolic link has a second name (seen live: ~/.oke a link to
        # another disk): the mod reads a path under either as the one above
        out["aliases"] = path_aliases([out["home"], out["wiki"], out["claude_dir"]])
        if role in ("pm", "worker", "reviewer"):
            # where the mod lets it write under OKe's home (its own folder, tmp/, a PM's open jobs')
            out["home_areas"] = [d.replace("\\", "/") for d in home_areas(state, me)]
            cwd = agent_cwd(me)
            # its cwd's memory folder and, in git, the repository's shared one (all its worktrees use it)
            out["memories"] = [m.replace("\\", "/") for m in memory_dirs(cwd)] if cwd else []
        if role == "pm":
            # only a small job's work subagent writes a repository or commits, while the job works
            out["small_working"] = sorted(n for n in open_jobs(state, key)
                                          if state["jobs"][n].get("size") == "small"
                                          and state["jobs"][n].get("phase") == "working")
        if role in ("worker", "reviewer"):  # for the status line
            out["job"] = record.get("job")
            out["seq"] = (read_header(os.path.join(out["folder"], "assignment.md")) or {}).get("seq") \
                if out["folder"] else None
        if role == "reviewer":  # the one Bash command besides read-only git it may run
            out["check_command"] = reviewer_check(record.get("job"))
            out["check_unfit"] = check_unfit(record.get("job"))  # why the mod refuses the plan's command
        if role == "orchestrator":
            daily_wiki_cleanup()  # at most once a day: pages nobody read for 30 days go to .archive/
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
                                "size": job.get("size"), "direct": bool(job.get("direct")),
                                "held": job.get("held"), "base": job.get("base"),
                                "split_from": job.get("split_from"),
                                # its own worktree, once the PM made one
                                "worktree": (job.get("worktree") or {}).get("path")}
        # `job triage`'s size from the user's words (the PM decides `size`), and the user's "do not ask again"
        result["jobs"][name].update(size_hint=job.get("size_hint"), auto=bool(job.get("auto")))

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
    state = load_state()
    info = state["jobs"].get(job)
    if info is None:
        raise StateError("no job " + job)
    kind, value = check_spec(job)
    checked = ("checked by: `%s` (the reviewer runs it)" % value if kind == "command" else
               "checked by review only (no command): %s. The reviewer grades each acceptance criterion; "
               "no test runs" % value if kind == "none" else
               "checked by: ? (the plan names no Check command)")
    lines = ["job: %s" % job, "path: %s" % (native_path(info["path"]) if info.get("path") else "path?"),
             "plan: %s" % native_path(os.path.join(oke_home(), "jobs", job, "plan.md")), checked]
    others = in_place_others(state, job)
    if others:
        lines.append("also open in place in this folder: job %s. If this job works here in place too, their "
                     "edits count in its review; a worktree keeps them apart" % ", ".join(
                         "%s (%s)" % (n, state["jobs"][n].get("phase")) for n in others))
    lines.append("")
    for name in BRIEF_SECTIONS:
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
    from awaiting_approval, unless the job is auto or autonomy is full), `phase failed` (giving the
    job up, as `job cancel`) and `auto` on."""
    info = state["jobs"].get(getattr(args, "slug", None) or "") or {}
    if args.action == "phase":
        if args.phase == "failed":
            # giving a job up, as `job cancel` (seen live: refused a cancel, an orchestrator set failed)
            return "cancel"
        if args.phase != "working" or info.get("phase") != "awaiting_approval" or info.get("auto") \
                or load_config().get("autonomy") == "full":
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


def spend_user_answer(slug, decision):
    """Mark the latest popup answer used for `decision` on `slug`."""
    with locked():
        state = load_state()
        orch = state.setdefault("orchestrator", {})
        if orch.get("ask_gate"):
            orch["spent"] = {"seq": orch.get("answers", 0), "job": slug, "what": decision}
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
    if args.action == "dismiss":  # the user's click on the board's X
        return dismiss_job(args.slug)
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
    if args.action == "review":  # the PM, right before each review: what the files are now
        out, why = record_review_tree(args.slug)
        if why:
            return fail(why)
        print(json.dumps(out))
        return 0
    if args.action == "plan":  # the PM, after it wrote plan.md: is it short enough to show and check
        path = os.path.join(oke_home(), "jobs", args.slug, "plan.md")
        if not os.path.isfile(path):
            return fail("job %s has no plan.md yet" % args.slug)
        too = plan_too_big(args.slug) or check_unfit(args.slug)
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
    if code == 0 and getattr(args, "decision", None):
        spend_user_answer(args.slug, args.decision)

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


def tree_fingerprint(folder):
    """(git tree hash, None) of a folder's files as they are now: tracked, changed and untracked
    ones, not ignored ones and not untracked byproducts (`byproduct`: caches a check run leaves);
    else (None, why). Staged in a temporary copy of the index, so the real index is never touched.
    A commit leaves it as it was: the files are the same."""
    code, index = git_out(folder, "rev-parse", "--path-format=absolute", "--git-path", "index")
    if code != 0 or not index:
        return None, "%s is no git checkout" % folder.replace("\\", "/")
    fd, tmp = tempfile.mkstemp(prefix="oke-index-")
    os.close(fd)
    try:
        if os.path.isfile(index):
            shutil.copy2(index, tmp)  # its stat cache and its time (git then rehashes racily clean files)
        else:
            os.remove(tmp)
        env = dict(os.environ, GIT_INDEX_FILE=tmp)
        code, top = git_out(folder, "rev-parse", "--show-toplevel")
        if code == 0 and top:
            folder = top  # the paths below are the whole checkout's, as `git add -A` takes them
        p = run_timed(["git", "-C", folder, "ls-files", "-z", "--others", "--exclude-standard"],
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        if p.returncode != 0:
            return None, "git ls-files in %s failed: %s" % (folder.replace("\\", "/"),
                                                          p.stderr.decode("utf-8", "replace").strip()[:300])
        ignore = load_config().get("merge_ignore_untracked") or []
        untracked = [f for f in p.stdout.decode("utf-8", "replace").split("\0")
                     if f and not byproduct("?? " + f, ignore)]
        steps = [(["add", "-u"], None)]
        if untracked:
            steps.append((["--literal-pathspecs", "add", "--pathspec-from-file=-", "--pathspec-file-nul"],
                          "\0".join(untracked).encode("utf-8")))
        steps.append((["write-tree"], None))
        for argv, data in steps:
            p = run_timed(["git", "-C", folder] + argv, input=data, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env)
            if p.returncode != 0 and data is not None:
                # an untracked file went away after the listing (a running check's temporary file):
                # once more with the ones still there
                left = [f for f in untracked if os.path.lexists(os.path.join(folder, f))]
                if not left:
                    continue
                p = run_timed(["git", "-C", folder] + argv, input="\0".join(left).encode("utf-8"),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            if p.returncode != 0:
                return None, "git %s in %s failed: %s" % (" ".join(argv), folder.replace("\\", "/"),
                                                         p.stderr.decode("utf-8", "replace").strip()[:300])
        return p.stdout.decode("utf-8", "replace").strip(), None
    finally:
        for f in (tmp, tmp + ".lock"):
            try:
                os.remove(f)
            except OSError:
                pass


def review_folder(info):
    """The folder a git job's review sees: its own worktree, else its path; None for a folder job
    (no fingerprint)."""
    if info.get("direct") or not info.get("path"):
        return None
    wt = (info.get("worktree") or {}).get("path")
    return native_path(wt or info["path"])


def review_key(report_or_assignment):
    """`<reviewer folder>#<seq>`: one review round, as its assignment and its report both name it."""
    header = read_header(report_or_assignment) or {}
    return "%s#%s" % (os.path.basename(os.path.dirname(report_or_assignment)), header.get("seq"))


def record_review_tree(job):
    """Record what the job's files are as a review starts: the newest reviewer assignment's round
    and the folder's fingerprint. ({...}, None) or (None, why)."""
    info = load_state()["jobs"].get(job)
    if info is None:
        return None, "job %s is no open job" % job
    job_dir = os.path.join(oke_home(), "jobs", job)
    found = [(os.path.getmtime(os.path.join(job_dir, n, "assignment.md")), os.path.join(job_dir, n, "assignment.md"))
             for n in (os.listdir(job_dir) if os.path.isdir(job_dir) else [])
             if re.search(r"-rv\d*$", n) and os.path.isfile(os.path.join(job_dir, n, "assignment.md"))]
    if not found:
        return None, ("job %s has no reviewer assignment: write %s/%s-rv/assignment.md first"
                      % (job, job_dir.replace("\\", "/"), job))
    key = review_key(max(found)[1])
    folder = review_folder(info)
    if folder is None:
        return {"job": job, "review": key, "tree": None, "why": "a folder job: no fingerprint"}, None
    tree, why = tree_fingerprint(folder)
    if why:
        return None, why
    with locked():
        state = load_state()
        now = state["jobs"].get(job)
        if now is None:
            return None, "job %s is no open job" % job
        now.setdefault("review_trees", {})[key] = tree
        save_state(state)
    return {"job": job, "review": key, "folder": folder.replace("\\", "/"), "tree": tree}, None


def review_block(job, content=True):
    """Why job `job` cannot be done, or None: its newest review report says `verdict: pass` (every
    criterion graded a pass), and, for a git job (with `content`), its files are still what that
    review saw, as OKe recorded them when the review started (`job review`, `spawn`): the whole
    folder's tree (its own worktree, else its path). A commit after the review leaves the files as
    they were; an edit or a new file, also the user's own in the same folder, does not."""
    job_dir = os.path.join(oke_home(), "jobs", job)
    review = latest_report(job_dir, r"-rv\d*$") if os.path.isdir(job_dir) else None
    if not review:
        # seen live: a PM reviewed with a prompt of its own and wrote its verdict elsewhere
        return ("job %s has no review report: done comes after a passing review, in %s/%s-rv/report.md "
                "(the PM writes %s-rv/assignment.md and calls oke:reviewer with `Review: <that path>`)"
                % (job, job_dir.replace("\\", "/"), job, job))
    if review_verdict(review[1]) != "pass":
        return "the last review of job %s did not pass: %s" % (job, review[1].replace("\\", "/"))
    if check_spec(job)[0] == "none" and graded_block(job, review[1]):
        return graded_block(job, review[1])
    info = load_state()["jobs"].get(job) or {}
    gone = user_lines_gone(info) if content else None
    if gone:
        return ("job %s took out lines the user had in %s, uncommitted, before the job began (the user's, not "
                "the job's): %s. Put them back; `git diff %s -- %s` shows the job's own changes only"
                % (job, gone[0], "; ".join(repr(l) for l in gone[1][:3]), info["user_base"], gone[0]))
    folder = review_folder(info) if content else None
    if folder is None:
        return None
    key = review_key(review[1])
    seen = (info.get("review_trees") or {}).get(key)
    if not seen:
        return ("job %s: OKe recorded no fingerprint of the files for review %s: run `$OKE job review %s` "
                "right before each review, then ask for a new review" % (job, key, job))
    tree, why = tree_fingerprint(folder)
    if why:
        return "job %s: cannot compare its files with what the review saw: %s" % (job, why)
    if tree != seen:
        others = in_place_others(load_state(), job)
        return ("job %s: the files in %s changed after the review (%s): ask for a new review%s"
                % (job, folder.replace("\\", "/"), key,
                   (". Job%s %s also work%s in place in this folder: %s edits count too; give such a job its "
                    "own worktree (`$OKE worktree <job>`) to keep them apart"
                    % ("s" if len(others) > 1 else "", ", ".join(others), "" if len(others) > 1 else "s",
                       "their" if len(others) > 1 else "its")) if others else ""))
    return None


def checkout_top(info):
    """The top folder of the checkout a git job's path is in (normalized), else its path."""
    code, top = git_out(native_path(info["path"]), "rev-parse", "--show-toplevel")
    return normalize_path(top if code == 0 and top else info["path"])


def record_user_base(info):
    """For a git job working in place, the user's uncommitted edits as its work starts: a commit
    `git stash create` makes (the tree is left as it is), in `user_base`; none when the tree is clean.
    Seen live: a review read the user's own line as the job's, and the job took it out."""
    if info.get("direct") or not info.get("path") or (info.get("worktree") or {}).get("path"):
        return
    code, sha = git_out(native_path(info["path"]), "stash", "create")
    if code == 0 and re.match(r"^[0-9a-f]{7,64}$", sha):
        info["user_base"] = sha


def user_lines_gone(info):
    """(file, lines) of the lines the user had added, uncommitted, before an in-place job began
    (`user_base`) and that are no longer in the file; None when none is gone."""
    base = info.get("user_base")
    if not base or (info.get("worktree") or {}).get("path") or not info.get("path"):
        return None
    folder = native_path(info["path"])
    code, names = git_out(folder, "diff", "--name-only", base + "^1", base)
    for name in (names.splitlines() if code == 0 else []):
        code, diff = git_out(folder, "diff", "-U0", base + "^1", base, "--", name)
        added = [l[1:].strip() for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
        try:
            with io.open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
                now = set(l.strip() for l in f.read().splitlines())
        except OSError:
            now = set()
        gone = [l for l in added if l and l not in now]
        if gone:
            return name, gone
    return None


def in_place_others(state, job):
    """The other open jobs that work in place in the same checkout as job `job` (none when `job`
    has its own worktree or is a folder job): their edits there change what `job`'s review sees."""
    def in_place(info):
        return (info.get("path") and not info.get("direct") and not (info.get("worktree") or {}).get("path")
                and info.get("phase") not in DONE_PHASES and not is_answer(info))
    info = state["jobs"].get(job) or {}
    if not in_place(info):
        return []
    others = [n for n, j in sorted(state["jobs"].items())
              if n != job and in_place(j) and j.get("git_key") == info.get("git_key")]
    if not others:
        return []
    mine = checkout_top(info)
    return [n for n in others if checkout_top(state["jobs"][n]) == mine]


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

def byproduct(line, ignore=None):
    """An untracked line of `git status --porcelain` that is never the job's work: Python
    caches, or a folder config `merge_ignore_untracked` names (another tool's state; `ignore` is
    that list when the caller read it already)."""
    if not line.startswith("?? "):
        return False
    path = line[3:].strip('"')
    if ignore is None:
        ignore = load_config().get("merge_ignore_untracked") or []
    return bool(BYPRODUCT.match(line)) or any(path == p or path.startswith(p.rstrip("/") + "/") for p in ignore)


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


def no_change_plan(path):
    """True when plan.md at `path` changes nothing: a `change: none` line, a Changes or Steps section
    that says none, or "answer only". Such a plan is an answer (`job answer`), not one to approve."""
    with io.open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return bool(re.search(r"(?im)^change:\s*none", text)
                or re.search(r"(?im)^##\s*(Changes|Steps)\s*\n+\s*[-*]?\s*none\b", text)
                or re.search(r"(?i)\banswer only\b", text))


def is_answer(info):
    """A job that ends with the PM's answer and changes nothing: `job answer`, or a job an older OKe
    saved with size research. Such a job stops being one when its PM plans a change for it: `job size`
    then replaces `research` with the planned size (and `job answer --undo` drops it)."""
    return bool(info.get("answer")) or info.get("size") == "research"


def checkout_dir(info):
    """The checkout a git job's path names: the main checkout, or a linked worktree the user named.
    A job works there unless it has a worktree of its own."""
    if info.get("path") and not info.get("direct"):
        return native_path(info["path"])
    return native_path(repo_dir(info["git_key"]))


PHASE_FROM = {
    "planning": ("intake", "planning", "awaiting_approval", "working", "reviewing"),
    "working": ("awaiting_approval", "working", "reviewing"),
    # seen live: an orchestrator set a planning job reviewing to get past done's refusal; no work, no review
    "reviewing": ("working", "reviewing"),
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
    """The worktree an archived job left for the user, or None."""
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
        if kept.get("git_key") and not kept.get("direct"):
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
    """`job clean <job>`: remove a finished job's worktree and branch (the user said so). A
    branch that is not in its base branch, or a worktree with uncommitted files, goes only with
    --force (the user agreed). What the user removed already counts as clean."""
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
    if has_dir and not force:
        cwd = native_path(wt)
        code, dirty = git_out(cwd, "status", "--porcelain", "-uno")
        loose = untracked_work(cwd)
        if code != 0 or dirty or loose:
            return fail("the worktree %s has uncommitted files (%s): ask the user; `$OKE job clean %s --force` "
                        "deletes them" % (wt, ", ".join(([l[3:] for l in dirty.splitlines()] + loose)[:5]) or "git status failed",
                                         job))
    if has_branch and not force:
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
            return fail("no PM %s: pick one of %s, or `$OKE pm add <name> --about \"<what it is for>\"` a new one"
                        % (args.pm, ", ".join(sorted(state["pms"])) or "(none yet)"))
        os.makedirs(job_dir)
        state["jobs"][args.slug] = {"pm": args.pm, "path": None, "phase": "intake", "worktree": None,
                                    "phase_at": time.time(), "created": time.time(), "base": None}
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
               "shared_wiki": shared_wiki().replace("\\", "/")}
        if wiki.soul_about(pm_wiki_path(args.pm)) is None:
            out["no_soul"] = ("PM %s has no soul.md (who it is). Ask the user once for a short description of what "
                              "this PM is for (at most %d characters, their words), then `$OKE pm soul %s --about "
                              "\"<it>\"`; the PM works without one until then" % (args.pm, wiki.SOUL_CHARS, args.pm))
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
        if is_answer(info) and args.phase == "done":
            allowed = allowed + GATE_PHASES  # the PM answered before any plan or work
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
        plan_md = os.path.join(oke_home(), "jobs", args.slug, "plan.md")
        if args.phase == "awaiting_approval" and now != "awaiting_approval" and os.path.isfile(plan_md) \
                and no_change_plan(plan_md):
            # seen live: a PM answered a question as a plan, and the user was asked to approve it
            return fail("job %s: its plan.md changes nothing, so it is an answer, not a plan to approve. Tell "
                        "the PM (`$OKE send %s --job %s`): run `$OKE job answer %s` and report done with the "
                        "answer; then `job phase %s done`" % (args.slug, info.get("pm") or "<pm>", args.slug,
                                                              args.slug, args.slug))
        if args.phase == "working" and now in ("intake", "planning") and not is_answer(info):
            # the older research flow set working at once: a job works only on an approved plan
            return fail("job %s cannot go from %s to working: a job works only on an approved plan. If it only "
                        "answers a question, its PM runs `$OKE job answer %s` and reports done (then `job phase %s "
                        "done`); if it changes something, its plan goes to the user first (`job phase %s "
                        "awaiting_approval`)" % (args.slug, now, args.slug, args.slug, args.slug))
        if args.phase == "done" and now in ("intake", "planning") and not is_answer(info):
            # seen live: a PM answered a question with a done report but never ran `job answer`, and the
            # orchestrator tried every phase and gave up
            return fail("job %s cannot go from %s to done: it never worked, and its PM ran no `job answer`. If "
                        "the PM's done report answers a question, tell the PM (`$OKE send %s --job %s`): run "
                        "`$OKE job answer %s`, then report done again. If it is a plan, set `job phase %s "
                        "awaiting_approval`" % (args.slug, now, info.get("pm") or "<pm>", args.slug, args.slug,
                                                args.slug))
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
        if args.phase in ("awaiting_approval", "working") and not is_answer(info) and plan_too_big(args.slug):
            return fail(plan_too_big(args.slug) + ". Give the PM `kind: plan` to shorten it")
        if args.phase == "awaiting_approval" and now != "awaiting_approval" and not is_answer(info) \
                and check_unfit(args.slug):
            return fail("job %s: %s. Give the PM `kind: plan` with this message" % (args.slug, check_unfit(args.slug)))
        if args.phase == "done" and not is_answer(info) and review_block(args.slug):
            # done tells the user the work is ready: seen live, a PM reported a job done that nobody reviewed
            return fail(review_block(args.slug))
        if args.phase in ("planning", "working") and now == "intake":  # a re-plan needs no new interview
            problem = interview_problem(args.slug)
            if problem:
                return fail(problem)
        state["jobs"][args.slug].update(phase=args.phase, phase_at=time.time())
        if args.phase == "working" and now not in ("working", "reviewing"):
            # set before its execute (curate) assignment is written: until a newer seq is,
            # whatever the PM reports is about the plan (or an answer to it), not the work.
            # Set after it (a research start, a misordered approval): no mark.
            seq = pm_job_report(args.slug)[0]
            if assignment_kind(args.slug) not in WORK_KINDS:
                state["jobs"][args.slug]["start_seq"] = seq
            else:
                state["jobs"][args.slug].pop("start_seq", None)
        if args.phase == "working" and not info.get("worked"):
            record_user_base(info)
        if args.phase == "working":
            info["worked"] = True  # a later re-plan does not undo the edits already made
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
            # changes nothing), so the flags an older OKe set when it started working go: its plan
            # needs the user's approval before anything is written, and it plans again if it was working
            if info.get("phase") not in GATE_PHASES + ("working",):
                return fail("job %s is an answer: it has no size" % args.slug)
            replan = info.get("phase") == "working"
            for flag in ("approved", "worked", "start_seq"):
                info.pop(flag, None)
            info["size"] = args.size
            if replan:
                info.update(phase="planning", phase_at=time.time())
            save_state(state)
            print(json.dumps({"job": args.slug, "size": args.size, "phase": info["phase"]}))
            return 0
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
        # a job in its own worktree: main's changes are the user's, not this job's
        uses_worktree = bool((info.get("worktree") or {}).get("path"))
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
        # a removed PM has no wiki to count in: none is made again for it
        if key in state["pms"] and os.path.isdir(src):
            record_wiki_use(src, key)
        cleaned = clean_wikis([key] if key in state["pms"] else [])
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
            if state["jobs"][args.slug].get("phase") == "done" and key in state["pms"]:
                done = board_done()  # the board shows it as done until the user clears it
                done[args.slug] = {"pm": key, "folder": dst}
                write_json_atomic(board_done_path(), done)
        info_was = state["jobs"].pop(args.slug)
        save_state(state)
        if key:  # a later job of the same name must not inherit its agents
            children = read_children(key)
            kept = dict((n, r) for n, r in children.items() if r.get("job") != args.slug)
            if kept != children:
                write_json_atomic(children_path(key), kept)
        print(dst)
        wt = (info_was.get("worktree") or {}).get("path")
        if wt and info_was.get("git_key") and not info_was.get("worktree_removed"):
            why = "for the user to merge" if info_was.get("phase") == "done" else "the cancelled job's work"
            print("kept_worktree: %s (branch %s, %s: remove it with `$OKE job clean %s` when "
                  "the user says so)" % (wt, job_branch(args.slug, info_was), why, args.slug))
        for name, gone in sorted(cleaned.items()):  # pages nobody read for 30 days
            print("wiki_archived: %s: %s" % (name, ", ".join(gone)))
        return 0
    return fail("unknown action")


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


def clean_wikis(names, now=None):
    """Hermes' curator, mechanical: in the shared wiki and the wikis of PMs `names`, pages no
    report marked as read and nobody wrote for 30 days go to .archive/ (pinned ones never), each
    with a log.md line. memory.md and user.md are not aged: their caps make writers merge. Returns
    {wiki: [archived pages]}."""
    out = {}
    for name, path in [("shared", shared_wiki())] + [(n, pm_wiki_path(n)) for n in names]:
        if os.path.isdir(path):
            try:
                gone = wiki.prune(path, True, now)
            except (wiki.WikiError, IOError, OSError) as e:
                log_event("wiki_cleanup_failed %s: %s" % (name, e))
                continue
            if gone:
                out[name] = gone
    return out


CLEANUP_STAMP = ".cleanup"  # in wiki_path, else in OKe's home: when OKe last cleaned every wiki
_cleaned = [None]  # this process's last cleanup, when no stamp could be written


def _stamp(path, now):
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    io.open(path, "a").close()
    os.utime(path, (now, now))


def daily_wiki_cleanup(now=None):
    """Clean every wiki at most once a day (the orchestrator's tick runs it). A cleanup that
    fails never fails the tick: it goes to the events log and is tried again the next day. When the
    wiki folder takes no stamp, OKe's home keeps it, so a failure is logged once a day, not each tick."""
    now = time.time() if now is None else now
    try:
        stamps = [os.path.join(load_config()["wiki_path"], CLEANUP_STAMP), os.path.join(oke_home(), CLEANUP_STAMP)]
        last = [_cleaned[0] or 0]
        for stamp in stamps:
            try:
                last.append(os.path.getmtime(stamp))
            except OSError:
                pass
        if now - max(last) < 86400:
            return None
        with locked():
            try:
                out = clean_wikis(sorted(load_state()["pms"]), now)
            finally:  # done for today, also when it failed: one events line a day, not one a tick
                try:
                    _stamp(stamps[0], now)
                except (IOError, OSError) as e:
                    log_event("wiki_cleanup_failed: no stamp in the wiki folder: %s" % e)
                    try:
                        _stamp(stamps[1], now)
                    except (IOError, OSError):
                        _cleaned[0] = now
                        raise
        return out
    except Exception as e:  # noqa: BLE001 -- the tick goes on
        try:
            log_event("wiki_cleanup_failed: %s" % ((str(e).strip().splitlines() or [type(e).__name__])[0]))
        except (IOError, OSError):
            pass
        return None


def record_wiki_use(job_dir, key):
    """Count what the job's reports (its PM's, workers' and reviewers') said about wiki pages
    (`## wiki`). A line with a path counts in the wiki it names (`shared/pages/x.md`,
    `pms/<pm>/pages/x.md`, the same as a full path under the wiki root); a bare page name in the
    PM's wiki if that has one by that name, else in the shared wiki. A removed PM's wiki, an archived
    page and any other path count for nothing."""
    entries, root = [], load_config()["wiki_path"]
    for name in sorted(os.listdir(job_dir)):
        try:
            with io.open(os.path.join(job_dir, name, "report.md"), encoding="utf-8") as f:
                entries += wiki.report_entries(f.read(), root)
        except (IOError, OSError, UnicodeDecodeError):
            pass
    own, shared, pms = wiki_dir(key), shared_wiki(), load_state()["pms"]
    counts = {}
    for where, page, verdict, why in entries:
        other = where[4:] if where and where.startswith("pms/") else None
        if where == "shared":
            folder = shared
        elif other == key:
            folder = own
        elif other:
            if other not in pms or not os.path.isdir(pm_wiki_path(other)):
                continue  # a removed PM's wiki
            folder = pm_wiki_path(other)
        elif os.path.isfile(wiki.page_path(own, page)):
            folder = own
        else:
            folder = shared
        counts.setdefault(folder, []).append((page, verdict, why))
    for folder, said in sorted(counts.items()):
        wiki.record(folder, said)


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
                    "have the review confirm that and report done saying so" % job)
    info["answer"] = True
    save_state(state)
    print(json.dumps({"job": job, "answer": True}))
    return 0


def answered_by_report(info, job):
    """True when a PM's done report for `job` can only be an answer: the job plans, was never approved
    or worked, is no answer yet, and its plan.md changes nothing (no plan.md: a plan report still to come)."""
    if is_answer(info) or info.get("phase") != "planning" or info.get("held") \
            or info.get("worked") or info.get("worktree") or info.get("approved"):
        return False
    plans = [p for p in (os.path.join(oke_home(), "jobs", job, "plan.md"),
                         os.path.join(pm_job_dir(job), "plan.md")) if os.path.isfile(p)]
    return bool(plans) and all(no_change_plan(p) for p in plans)


def wiki_verified(job, info, live=True):
    """Lessons count only from work that was checked (Hermes: learning from unchecked
    sessions taught wrong rules): an answer, or a passing review. An archived job counts
    when it ended done (done needs one of the two)."""
    if not live:
        return info.get("phase") == "done"
    if is_answer(info):
        return True
    return review_block(job, content=False) is None


def archived_job(job):
    """The record `job archive` kept of `job` (its job.json in the newest archive folder), or None."""
    found = sorted(d for d in glob.glob(os.path.join(glob.escape(os.path.join(oke_home(), "archive")),
                                                     glob.escape(job) + "-*"))
                   if re.match(re.escape(job) + r"-\d{8}-\d{6}$", os.path.basename(d)))
    info = read_json(os.path.join(found[-1], "job.json"), None) if found else None
    return info if isinstance(info, dict) else None


def wiki_job(state, job):
    """(record, open) of `job` for a wiki write: an open job, or one archived meanwhile (a PM's
    learning fork may write after the orchestrator archived the job)."""
    if job in state["jobs"]:
        return state["jobs"][job], True
    return archived_job(job), False


def cmd_wiki(args):
    if args.action == "snapshot":
        return wiki_snapshot(args)
    if args.action == "read":
        return wiki_locked(args)
    with locked():  # .usage.json is read-modify-write, and `job archive` writes it too
        return wiki_locked(args)


def wiki_snapshot(args):
    """`oke wiki snapshot --wiki <pm>|shared [--soul]`: the snapshot as JSON {"text": ...}."""
    state = load_state()
    if args.wiki and args.wiki != "shared" and args.wiki not in state["pms"]:
        return fail("no PM %s" % args.wiki)
    pm = None if args.wiki in (None, "shared") else args.wiki
    print(json.dumps({"text": memory_snapshot(pm, soul=bool(args.soul and pm))}, ensure_ascii=False))
    return 0


def wiki_locked(args):
    state = load_state()
    label, info = "oke", None
    if getattr(args, "job", None):
        info, live = wiki_job(state, args.job)
        if info is None:
            return fail("unknown job: %s" % args.job)
        label = args.job
    name = args.wiki or (info or {}).get("pm")
    if not name:
        return fail("name the wiki: --wiki <pm> or --wiki shared (or --job <job> for the job's PM's wiki)")
    shared = name == "shared"
    if not shared and name not in state["pms"]:
        return fail("no PM %s (a wiki is `shared` or a PM's name)" % name)
    if not shared and info is not None and info.get("pm") != name:
        return fail("job %s is PM %s's: its lessons go into that PM's wiki (or the shared one)" % (args.job, info.get("pm")))
    where = shared_wiki() if shared else wiki_dir(name)
    writes = args.action in ("write", "patch", "memory")
    try:
        if args.action == "read":
            out = wiki.read(where, args.page)
            text = out.pop("text")
            print(json.dumps(out))
            if text:
                sys.stdout.write(text if text.endswith("\n") else text + "\n")
            return 0
        if writes and info is not None and not wiki_verified(args.job, info, live):
            return fail("job %s is not checked yet (a passing review, or an answer (`job answer`)): "
                        "write its lessons after that" % args.job)
        if args.action == "memory" and args.target == "user" and not shared:
            return fail("user.md lives only in the shared wiki: --wiki shared")
        text = None
        if args.action == "write":
            with io.open(args.source, encoding="utf-8-sig") as f:
                text = f.read()
        elif args.action == "patch":
            text = args.new
        elif args.action == "memory" and args.op != "remove":
            text = args.text
        if shared and text:
            problem = shared_path_problem(state, text)
            if problem:
                return fail(problem)
        if args.action == "write":
            print(json.dumps(wiki.write(where, args.page, text, args.base, label, args.note, args.dup_ok,
                                        merging=args.merging or ())))
            return 0
        if args.action == "patch":
            print(json.dumps(wiki.patch(where, args.page, args.old, args.new, label, args.note, args.dup_ok)))
            return 0
        if args.action == "memory":
            if args.op == "add":
                if args.text is None:
                    return fail("memory add needs --text")
                out = wiki.memory_add(where, args.target, args.text, label, args.dup_ok)
            elif args.op == "patch":
                if args.old is None or args.text is None:
                    return fail("memory patch needs --old (a piece of the entry) and --text (the new entry)")
                out = wiki.memory_patch(where, args.target, args.old, args.text, label, args.dup_ok)
            else:
                if args.old is None:
                    return fail("memory remove needs --old (a piece of the entry)")
                out = wiki.memory_remove(where, args.target, args.old, label)
            print(json.dumps(out, ensure_ascii=False))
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


def shared_path_problem(state, text):
    """Why `text` may not go into the shared wiki: it names the path of an open job."""
    low = text.replace("\\", "/").lower()
    for checkout in set(j["path"].lower() for j in state["jobs"].values()
                        if j.get("path") and j.get("phase") not in DONE_PHASES):
        bash = re.sub(r"^([a-z]):/", r"/\1/", checkout)  # c:/x as Git Bash writes it: /c/x
        if len(checkout) > 3 and (checkout in low or bash in low):
            return "the shared wiki holds what is true beyond one PM: drop the path %s" % checkout
    return None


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
            if not isinstance(seq, int):
                # no assignment: the PM's report could never match it, so no wait would see it
                return fail("job %s has no assignment with a seq: write %s first (`seq: 1` for a new job, "
                            "else its seq + 1), then send" % (
                                args.job, os.path.join(pm_job_dir(args.job), "assignment.md").replace("\\", "/")))
            if current["jobs"][args.job].get("phase") == "intake":
                # seen live: a job sent in intake; its PM could not run `job answer` (planning only) and
                # its done report matched no phase the orchestrator moves on from
                return fail("job %s is still in intake: run `$OKE job phase %s planning` first, then send"
                            % (args.job, args.job))
            if seq == 1 and assignment_kind(args.job) not in (None, "plan", "curate"):
                # seen live: a question job's first assignment said `kind: answer`; its PM answered without
                # `job answer` and the job sat in planning with no plan
                return fail("job %s: a new job's first assignment is `kind: plan` (a question too: the PM "
                            "investigates and answers it), not `kind: %s`. Rewrite it, then send"
                            % (args.job, assignment_kind(args.job)))
            if assignment_kind(args.job) == "execute" \
                    and current["jobs"][args.job].get("phase") not in ("working", "reviewing"):
                # seen live: an orchestrator rewrote a planning job's assignment to `kind: execute`; its PM's
                # work subagent was refused again and again, and the job never got its approval
                return fail("job %s is %s: `kind: execute` comes only once the user approved its plan (`job "
                            "phase %s working` after the approval popup). While it plans, its assignment stays "
                            "`kind: plan`: wait for the PM's plan report" % (args.job,
                            current["jobs"][args.job].get("phase"), args.job))
            if current["jobs"][args.job].get("phase") == "working" and assignment_kind(args.job) == "plan" \
                    and current["jobs"][args.job].get("sent_seq") == seq:
                # seen live: after approval the plan assignment went out again; the PM's done for it
                # was already seen, so no wait ever woke
                return fail("job %s is approved (phase working) but its assignment is still the plan (seq %d): "
                            "write `kind: execute` with `seq: %d` and the size, then send" % (args.job, seq, seq + 1))
            if current["jobs"][args.job].get("sent_seq") != seq:
                current["jobs"][args.job].pop("warned", None)  # a nudge keeps the count
            current["jobs"][args.job]["sent_seq"] = seq
            save_state(current)
            if current["jobs"][args.job].get("pm"):  # the job's assignment carries the wikis' snapshot
                seal_snapshot(os.path.join(pm_job_dir(args.job), "assignment.md"), current["jobs"][args.job]["pm"])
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
PENDING_RANKS = {"unsent": -1, "unassigned": -1, "split": 0, "report_done": 0, "answer": 0, "silent": 1,
                 "question": 1, "blocked": 1, "failed": 1, "peer": 1, "plan": 2}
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
    if phase == "working" and "start_seq" in job and job["start_seq"] == seq:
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
    elif rtype == "done" and (phase in ASKING_PHASES or phase == "intake" and (
            is_answer(job) or os.path.isfile(os.path.join(oke_home(), "jobs", name, "plan.md")))):
        # an older research job may report done still in intake: it is an answer too
        # seen live: an orchestrator never set planning, so a PM's plan report asked nobody
        # an answer (`job answer`) ends with its report: no plan to show, nothing to review
        kind, since, mark = "answer" if is_answer(job) else "report_done", mtime, seq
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
    if kind == "unassigned":
        item["text"] = ("job %s is in phase working but its assignment for that (execute or curate) "
                        "was never written: write and send it now" % name)
    if kind == "report_done" and phase in ("working", "reviewing") and not is_answer(job) and review_block(name):
        # seen live: a PM reported a small job done with no review; the orchestrator, with nothing
        # to do, tried to commit it itself
        item["text"] = ("PM %s reported job %s done, but %s. Never commit it yourself. Give the PM "
                        "`kind: answer`: \"Have it reviewed (the reviewer, or the review subagent for a small "
                        "job), then report done again.\"" % (job.get("pm"), name, review_block(name)))
    if kind == "report_done" and phase == "intake" and not is_answer(job):
        item["text"] = ("PM %s reported the plan of job %s, which is still in phase intake: `job phase %s planning`, "
                        "check the plan, `job phase %s awaiting_approval`, then ask the user with AskUserQuestion "
                        "(the approval popup)" % (job.get("pm"), name, name, name))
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
    new.add_argument("--research", action="store_true", help=argparse.SUPPRESS)  # older instructions: ignored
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
    job_sub.add_parser("dismiss", help="the user cleared a finished job's card from the board").add_argument("slug")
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
    clean = job_sub.add_parser("clean", help="remove a finished job's worktree and branch (the user said so)")
    clean.add_argument("slug")
    clean.add_argument("--force", action="store_true",
                       help="the user agreed: also an unmerged branch or uncommitted files")
    size = job_sub.add_parser("size", help="the job's size, which the PM decides while planning")
    size.add_argument("slug")
    size.add_argument("size", choices=SIZES)
    job_sub.add_parser("plan", help="the PM, after writing plan.md: refuses a plan too big to show or check"
                       ).add_argument("slug")
    job_sub.add_parser("review", help="the PM, right before each review round: OKe records the files' "
                       "fingerprint, and done needs them unchanged").add_argument("slug")
    job_sub.add_parser("triage", help="size hint and anchors from intake.md's User's words; says whether to "
                       "interview").add_argument("slug")
    jauto = job_sub.add_parser("auto", help="the user said: do not ask again for this job (approvals, questions "
                               "with a recommended option)")
    jauto.add_argument("slug")
    jauto.add_argument("--off", action="store_true", help="ask again")
    job.set_defaults(func=cmd_job)

    wk = sub.add_parser("wiki", help="read and write a wiki (shared, or a PM's): memory entries, pages with a "
                        "`when:` line, caps, read before write, a log line per change")
    wk_sub = wk.add_subparsers(dest="action")
    wk_sub.required = True
    for name in ("read", "write", "patch", "memory", "status", "prune", "archive", "pin", "unpin"):
        p = wk_sub.add_parser(name)
        if name == "memory":
            p.add_argument("op", choices=["add", "patch", "remove"])
        elif name in ("read", "write", "patch", "archive", "pin", "unpin"):
            p.add_argument("page", help="a page name such as build.md (read: also memory.md, user.md, soul.md, "
                                        "index.md, log.md)")
        p.add_argument("--wiki", help="`shared`, or a PM's name; without it the wiki of --job's PM")
        p.add_argument("--job", help="the job the lines come from (refused until its work is checked)")
        if name == "memory":
            p.add_argument("--target", required=True, choices=["memory", "user"],
                           help="memory.md, or user.md (only in the shared wiki)")
            p.add_argument("--text", help="add: the entry; patch: the new entry")
            p.add_argument("--old", help="patch, remove: a piece of text only that entry holds")
        if name == "write":
            p.add_argument("--from", dest="source", required=True, help="a file holding the whole new page")
            p.add_argument("--base", required=True, help="the base `oke wiki read` printed (new for a new page)")
            p.add_argument("--note", required=True, help="what changed, for log.md")
            p.add_argument("--merging", action="append", help="a page merged into this one (archived next)")
        if name == "patch":
            p.add_argument("--old", required=True, help="text that stands once in the page")
            p.add_argument("--new", required=True, help="what replaces it")
            p.add_argument("--note", help="what changed, for log.md")
        if name in ("write", "patch", "memory"):
            p.add_argument("--dup-ok", action="store_true", help="lines that only look like ones the wiki holds")
        if name == "prune":
            p.add_argument("--apply", action="store_true", help="move them; without it only list them")
        if name == "archive":
            p.add_argument("--reason", required=True)
    snap = wk_sub.add_parser("snapshot", help="what a session's assignment gets from the wikis (the mod adds it to "
                             "a PM's subagent prompts)")
    snap.add_argument("--wiki", help="a PM's name, or shared")
    snap.add_argument("--soul", action="store_true", help="with the PM's soul.md (the PM's own)")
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
            p.add_argument("--from", dest="start_from", metavar="REF",
                           help="the new branch oke/<job> starts at this branch or commit (another job's "
                                "branch oke/<job>), else at the checkout's HEAD")

    pm = sub.add_parser("pm", help="the PMs: named roles, each with its own wiki")
    pm_sub = pm.add_subparsers(dest="action")
    pm_sub.required = True
    pa = pm_sub.add_parser("add")
    pa.add_argument("name")
    pa.add_argument("--about", required=True,
                    help="what this PM is for, in the user's words (at most 200 characters): its soul.md")
    ps = pm_sub.add_parser("soul", help="change a PM's soul.md (only when the user asks)")
    ps.add_argument("name")
    ps.add_argument("--about", required=True)
    pl = pm_sub.add_parser("list")
    pl.add_argument("--path", help="mark the PM whose places hold this path as recommended")
    p = pm_sub.add_parser("rename")
    p.add_argument("name")
    p.add_argument("new")
    p = pm_sub.add_parser("remove")
    p.add_argument("name")
    p.add_argument("--cancel", action="store_true", help="the user agreed: cancel its open and held jobs")
    pm.set_defaults(func=cmd_pm)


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
