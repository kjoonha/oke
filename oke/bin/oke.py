#!/usr/bin/env python3
"""OKe helper: fixed procedures for the orchestrator / PM skills.

Python 3.6 compatible, standard library only.
"""
import argparse
import contextlib
import glob
import errno
import hashlib
import hmac
import io
import json
import os
import re
import shlex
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


def shown_path(path, windows=None):
    """`path` (as normalize_path keeps it) spelled as the disk spells it: on Windows each name in the case
    the folder lists it, for what a person or a subagent reads (seen live: Claude Code started in a lower-cased
    folder said it was no git repository). Names the disk does not list stay as they are."""
    if windows is None:
        windows = os.name == "nt"
    if not windows or not path:
        return path
    p = native_path(path.replace("\\", "/"), windows)
    m = re.match(r"^([a-zA-Z]:)/?(.*)$", p)
    if not m:
        return p
    shown, parts = m.group(1).upper() + "/", [x for x in m.group(2).split("/") if x]
    for i, name in enumerate(parts):
        try:
            names = os.listdir(shown)
        except OSError:
            return shown + "/".join(parts[i:])
        found = [n for n in names if n.lower() == name.lower()]
        shown = shown + (name if name in names or not found else found[0]) + ("/" if i < len(parts) - 1 else "")
    return shown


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
        "models": {"pm": "opus", "reviewer": "opus"},
        "lean_launch": True,  # PMs skip the user's plugins, hooks and MCP servers
        "max_review_rounds": 5,  # a job's reviews stop there and the PM asks the user; null: no limit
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
    """Hold a lock around a read-modify-write of state.json: the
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
FIRST_PROMPT = ("You are OKe PM {agent}. Your oke:{role} skill and your standing assignment file {path} are in "
                "your system prompt already: do not load the skill or read that file. Act on the OKe inbox "
                "messages in this prompt as the skill says; with none, end your turn.")


def pm_system_prompt(folder):
    """The file a PM session's system prompt gets (`--append-system-prompt-file`): the oke:pm skill, with
    the plugin's folder written in, and the standing assignment as it is now. Rewritten at each start."""
    with io.open(os.path.join(plugin_root(), "skills", "pm", "SKILL.md"), encoding="utf-8") as f:
        skill = f.read().replace(u"\r\n", u"\n")
    if skill.startswith(u"---\n"):
        skill = skill.split(u"\n---\n", 1)[-1]  # the frontmatter is for the Skill tool
    skill = skill.replace(u"${CLAUDE_PLUGIN_ROOT}", plugin_root().replace("\\", "/")).strip()
    standing = os.path.join(folder, "assignment.md")
    with io.open(standing, encoding="utf-8") as f:
        assignment = f.read().strip()
    path = os.path.join(folder, "system.md")
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"%s\n\n# Your standing assignment (%s)\n\n%s\n" % (skill, standing.replace("\\", "/"), assignment))
    replace_file(path + ".tmp", path)
    return path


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
    args = launch_args(role, config, home, plugin_dir, resume, folder, header, extra)
    if role == "pm" and header and header.get("agent"):
        # the skill and the standing assignment in its system prompt: no turn to load them
        args = ["--append-system-prompt-file", pm_system_prompt(folder).replace("\\", "/")] + args
    return args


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
    # SendMessage: the PM continues a subagent of its own
    "pm": ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "Agent", "TaskStop",
           "TaskCreate", "TaskUpdate", "TaskList", "WebFetch", "WebSearch", "SendMessage"],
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
                    and latest_report(os.path.join(oke_home(), "jobs", args.job), r"-w\d*$"):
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
                    if start:  # the job's own work begins there: its reviews diff from it
                        mine["worktree"]["start"] = start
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
        tools = ROLE_TOOLS.get(role, ROLE_TOOLS["pm"])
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
    if config.get("autonomy") == "conservative":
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
    args += ["--disallowedTools"] + GIT_DENY_RULES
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
             u"You are PM %s." % name, u"",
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
    if role != "pm":
        return fail("bad role %r: OKe starts only PMs in panes" % role)
    config = load_config()

    state = load_state()
    if "job" in header:
        # a pre-slice-3 PM folder held one job's instruction here
        return fail("%s is an old per-job PM assignment; rewrite it as the standing assignment" % path)
    if agent not in state["pms"]:
        return fail("no PM %s: `$OKE pm add %s --about \"<what it is for>\"` first" % (agent, agent))
    key = agent

    if any(a.get("name") == agent for a in list_agents()):
        return fail("agent name in use: %s" % agent)

    # what the wikis hold as this session starts: frozen for the session
    if real_dir(os.path.dirname(path)) == real_dir(pm_dir(key)):
        write_pm_assignment(state, key, bump=False)
    end_subagents(key)  # a new session: the subagents of an earlier one are gone

    # A report left by an earlier run would satisfy the first `oke wait` at once.
    stale = os.path.join(os.path.dirname(path), "report.md")
    if os.path.exists(stale):
        os.remove(stale)

    pane = args.pane
    if not pane:
        pane = runtime().split(args.split_from, cwd)

    record = {"agent": agent, "pane": pane, "session": None, "seq": header["seq"], "role": role}

    def save_record():
        """Save the record; False when the PM was removed meanwhile."""
        with locked():
            current = load_state()
            if key not in current["pms"]:
                return False
            current["pms"][key]["pm"] = record
            save_state(current)
            return True

    def gone_pm(place):
        """The PM was removed while it started: close its new pane (best effort)."""
        try:
            runtime().close(place)
        except HerdrError:
            return fail("PM %s was removed while it started; close pane %s" % (agent, place))
        return fail("PM %s was removed while it started: closed it" % agent)

    def trusted_folder():
        """The trust dialog is answered only for the PM's own folder, and only when the pane
        really sits in it."""
        try:
            if real_dir(cwd) != real_dir(pm_dir(key)):
                return False
            return not args.pane or real_dir(runtime().place_cwd(pane)) == real_dir(pm_dir(key))
        except (ValueError, HerdrError, TypeError):
            return False

    cli_args = agent_command(role, config, oke_home(), plugin_root(), os.path.dirname(path), args.resume)
    lock = "deliver-" + agent
    with_mail = try_lock(lock)  # else a delivery runs: the mail is its
    try:
        prompt = FIRST_PROMPT.format(agent=agent, role=role, path=path)
        held = held_jobs(state, key)
        if held:  # a fresh PM never saw the hold notices of an earlier one
            prompt += (" The user put these jobs on hold: %s. Do not work on them until a message "
                       "says one is back." % ", ".join(held))
        mail = fit_mail(inbox_messages(agent)) if with_mail else []
        if mail:  # its first job (queued before it started): this turn works on it
            prompt += " OKe inbox: " + " | ".join(t for _, t in mail)
        info = runtime().start(agent, pane, cli_args, prompt, trusted_folder, save_record)
        mark_read(agent, mail)
    except DialogError as e:
        # The record stays (the user may answer the dialog); a revive closes the old
        # pane only when it knows this terminal.
        record["terminal"] = runtime().place_id(pane)
        if not save_record():
            return gone_pm(pane)
        return fail("agent %s is stopped at a dialog in pane %s:\n%s" % (agent, pane, e))
    except HerdrError as e:
        if e.code == "herdr_unavailable":
            raise
        return fail("spawn of %s failed in pane %s: %s" % (agent, pane, e))
    finally:
        if with_mail:
            unlock(lock)
    record["pane"] = info.get("pane_id", pane)
    record["session"] = session_of(info)
    record["terminal"] = runtime().place_id(record["pane"])  # lets a revive close this pane safely
    if not save_record():
        return gone_pm(record["pane"])
    print(json.dumps({"agent": agent, "pane": record["pane"], "session": record["session"]}))
    return 0


# ---------------------------------------------------------------- wait

FINAL_TYPES = ("done", "question", "blocked", "failed")
REPORT_TYPES = FINAL_TYPES + ("waiting",)
IDLE_CONFIRMATIONS = 3
BLOCKED_GRACE = 10
HERDR_RETRIES = 30  # consecutive herdr_unavailable polls (about a minute) before a wait gives up  # seconds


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
                 "`- <option>: <what happens if the user picks it>`, in the user's language (`(Recommended)` after "
                 "the option you advise)")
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
RECOMMENDED = re.compile(r"\(recommended\)", re.I)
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


def question_problem(report):
    """Why a PM's `question` report does not ask the user in the required form, or None."""
    text = text_section(report_body(report), "Questions")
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
    return None


def pm_question_problem(job):
    return question_problem(os.path.join(pm_job_dir(job), "report.md"))


def wait_target(header):
    return (header.get("on") or "").strip().strip("`").strip().lower()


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


def nudge(agent, said):
    """A PM's first idle_no_report or bad_report of a job: OKe tells the PM itself (the orchestrator did,
    with the same words). True when it did; a second one ("again") goes to the orchestrator."""
    parts = said.split(" ", 2)
    if parts[0] not in ("idle_no_report", "bad_report", "stalled") or len(parts) < 2 or parts[1] == "again":
        return False
    job = parts[1]
    if parts[0] == "idle_no_report":
        text = "Job %s: continue" % job
    elif parts[0] == "stalled":
        text = stalled_text(job)
    else:
        text = "Job %s: rewrite %s: %s" % (job, os.path.join(pm_job_dir(job), "report.md").replace("\\", "/"),
                                           parts[2] if len(parts) > 2 else "it is not a valid report")
    queue_mail(agent, "oke", text)
    return True


def stalled_text(job):
    """What a PM that waits on an ended subagent of `job` is told."""
    s = stalled_on(job, load_state()["jobs"].get(job) or {}) or {}
    return ("Job %s: your report waits on %s, which ended %d s ago; its answer did not reach you. %s Go on "
            "with the job from it (a review's findings go to the work subagent; a passing review: finish as "
            "references/finish.md says), or start that step again, and write your report." % (
                job, s.get("on") or "a subagent", s.get("ended_ago") or 0,
                "Its answer: %s." % s["answer"] if s.get("answer") else "OKe saved no answer of it."))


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
    (a `waiting`, or a final report in the required form): the warnings are spent."""
    if len(warned) < 3 or warned[2] == mtime or header.get("seq") != seq:
        return False
    kind = header.get("type")
    if kind == "question":
        return not pm_question_problem(name)
    return kind in REPORT_TYPES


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
    for name in sorted(open_jobs(state, key)):
        if state["jobs"][name].get("auto_note"):
            with locked():
                current = load_state()
                noted = (current["jobs"].get(name) or {}).pop("auto_note", None)
                failed = isinstance(noted, str) and noted.startswith("auto_failed: ")
                if failed:  # this says the plan's done report: no second word of it
                    current["jobs"][name]["seen"] = seen_mark(pm_job_report(name)[1])
                save_state(current)
            if failed:
                return ("report done %s (the user said not to ask for this job, but OKe could not give its PM the "
                        "work: %s)" % (name, noted[len("auto_failed: "):]))
            if noted:
                return ("auto_approved %s (the user said not to ask for this job: OKe approved its plan and gave "
                        "its PM the work)" % name)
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
        if answered or (header["type"] == "done" and is_answer(state["jobs"][name])
                         and state["jobs"][name].get("phase") not in ("done", "failed")):
            done, text = finish_by_code(name)
            if done:
                return "finished %s (an answer: OKe set it done and archived it; tell the user the answer from " \
                    "its report)\n%s" % (name, text)
            return "report done %s (an answer: OKe recorded it as one; run `$OKE job finish %s` now, " \
                "then tell the user the answer)" % (name, name)
        if header["type"] == "done" and state["jobs"][name].get("phase") in ("intake", "planning") \
                and not is_answer(state["jobs"][name]) \
                and os.path.isfile(os.path.join(oke_home(), "jobs", name, "plan.md")):
            try:
                moved = plan_to_approval(name)
            except (StateError, HerdrError, DialogError, IOError, OSError) as e:
                # the report is marked seen: this answer is the only word of it the orchestrator gets
                moved = str(e) or e.__class__.__name__
            if moved in ("back", "moved", "given"):
                # the PM has its plan back with the reasons, or its own `job planned` moved it a moment ago
                # (an approval it took says so on the next wait), or the orchestrator gave it something new
                # meanwhile: nothing for the orchestrator
                return None
            if moved == "approval":
                return "report done %s (its plan waits for the user's approval)" % name
            if moved == "auto":
                return ("auto_approved %s (the user said not to ask for this job: OKe approved its plan and gave "
                        "its PM the work)" % name)
            if moved.startswith("auto_failed: "):
                return ("report done %s (the user said not to ask for this job, but OKe could not give its PM the "
                        "work: %s)" % (name, moved[len("auto_failed: "):]))
            return "report done %s (OKe could not move its plan to awaiting_approval: %s)" % (name, moved)
        if header["type"] == "done" and state["jobs"][name].get("phase") in ("working", "reviewing") \
                and review_block(name, content=False) is None:
            # seen live: an orchestrator told the user a job was done and never ran `job phase done`
            # (a small job has no review: seen live, "its review passed" was said of one)
            how = ("its review passed" if latest_report(os.path.join(oke_home(), "jobs", name), r"-rv\d*$")
                   else "a small job with no review: its Check command passed"
                   if unreviewed(name, state["jobs"][name]) else "its PM reported it done")
            done, text = finish_by_code(name)
            if done:
                return "finished %s (%s: OKe set it done and archived it; tell the user from its report)\n%s" \
                    % (name, how, text)
            return "report done %s (%s: run `$OKE job finish %s` now, then tell the user)" % (name, how, name)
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
        stalled = stalled_on(name, state["jobs"][name]) if header.get("type") == "waiting" else None
        if stalled and stalled["ended_ago"] >= STALL_NUDGE:
            return "?stalled %s %s" % (name, stalled["id"])
        if not (header.get("seq") == seq and header.get("type") in REPORT_TYPES):
            report = os.path.join(pm_job_dir(name), "report.md")
            problem = report_problem(report, read_header(report))
            if problem:
                word, why = problem.split(" ", 1)
                return "?%s %s %s" % (word, name, why)
            return "?idle_no_report %s" % name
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
            # a wait that ended watches nothing: the mod starts the next one at once
            fresh = time.time() - os.path.getmtime(wait_mark(agent)) < WAIT_STALE \
                and not (read_json(wait_mark(agent), None) or {}).get("ended")
        except (OSError, AttributeError):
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
                        said = warn_job(result[1:])
                        if nudge(agent, said):
                            idle = 0  # told once: the next look delivers it
                            if poll:
                                time.sleep(poll)
                            continue
                        return said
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
    if not args.jobs:
        return fail("wait needs --jobs and a PM")
    state = load_state()
    keys = [k for k, r in state["pms"].items() if (r.get("pm") or {}).get("agent") == args.agent]
    if not keys:
        return fail(never_started(state, args.agent) or "--jobs needs a PM agent: %s is not one" % args.agent)
    return wait_said(args.agent, wait_loop(args.agent, None, None, poll=args.poll,
                                           after_blocked=args.after_blocked, jobs_key=keys[0],
                                           max_seconds=args.max_seconds))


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
REVIVE_PROMPT = ("You were restarted after a crash. Your oke:{role} skill and your standing assignment file {path} "
                 "are in your system prompt already: do not load the skill. Re-read your board.md, and continue.")


def pm_jobs_note(state, key, dead=False):
    """The job assignments a restarted or compacted PM has to re-read; `dead` (a restart): its
    subagents ended with its old session."""
    paths = [os.path.join(pm_job_dir(j), "assignment.md").replace("\\", "/")
             for j in sorted(open_jobs(state, key))]
    paths = [p for p in paths if os.path.exists(p)]
    note = (" Then re-read the assignment of each open job: %s." % ", ".join(paths)) if paths else ""
    held = held_jobs(state, key)
    if held:
        note += (" The user put these jobs on hold: %s. Do not work on them or start their agents "
                 "until a message says one is back." % ", ".join(held))
    def lost(info):  # the newest subagent of a type ended with a session: a newer one means the PM went on
        newest = {}
        for r in (info.get("subagents") or {}).values():
            if isinstance(r, dict) and (r.get("at") or 0) >= (newest.get(r.get("type"), {}).get("at") or 0):
                newest[r.get("type")] = r
        return any(r.get("gone") for r in newest.values())
    gone = sorted(j for j, info in state["jobs"].items() if pm_owns(info, key) and info.get("phase")
                  not in DONE_PHASES and lost(info))
    if dead and gone:
        note += (" Your work and review subagents ended with your old session (jobs %s): continue each such "
                 "job with a new one, as the restart reference says." % ", ".join(gone))
    return note


def pm_owns(job, key):
    """Job record `job` is PM `key`'s to work on."""
    return job.get("pm") == key


def open_jobs(state, key=None):
    """Jobs with work left. A job the user put on hold (`job hold`) is not one: nothing
    revives or watches agents for it until `job unhold`."""
    return [n for n, j in state["jobs"].items()
            if j.get("phase") not in DONE_PHASES and not j.get("held") and (key is None or pm_owns(j, key))]


SUBAGENT_TYPES = ("oke:worker", "oke:reviewer")


def job_cwd(info):
    """Where a job's files are: its own worktree, else its path (None before it has one)."""
    where = (info.get("worktree") or {}).get("path") or info.get("path")
    return native_path(where).replace("\\", "/") if where else None


def job_subagents(state, key):
    """{id: {job, type, target[, ended]}} of PM `key`'s work and review subagents in its open jobs, for its
    mod: an ended one too (SendMessage resumes it, and after a mod reload only OKe knows whose it is), but
    none its old session took with it (`gone`: no new session resumes those)."""
    out = {}
    for job, info in state["jobs"].items():
        if not pm_owns(info, key) or info.get("phase") in DONE_PHASES:
            continue
        for sid, rec in (info.get("subagents") or {}).items():
            if isinstance(rec, dict) and not rec.get("gone"):
                out[sid] = {"job": job, "type": rec.get("type"), "target": rec.get("target")}
                if rec.get("ended"):
                    out[sid]["ended"] = True
    return out


STALL_WAKE, STALL_NUDGE, STALL_PENDING = 60, 180, 300  # seconds a PM waits on an ended subagent: its mod
# wakes it, then the orchestrator's wait tells it, then `pending` shows it to the orchestrator


def stalled_on(job, info, now=None):
    """{job, id, on, ended_ago, answer} when the job's PM report waits on a subagent that has ended (its end
    recorded, or an id OKe never saw while none of the job's subagents runs), else None. Seen live: a review
    subagent the mod started itself ended, its answer reached no one, and the PM waited ten minutes."""
    folder = pm_job_dir(job)
    header = read_header(os.path.join(folder, "report.md")) or {}
    if header.get("type") != "waiting" or info.get("phase") in DONE_PHASES or info.get("held"):
        return None
    on = wait_target(header)
    m = re.search(r"subagent\s+`?([A-Za-z0-9_-]+)", on)
    if not m:
        return None
    sid = m.group(1)
    subs = info.get("subagents") or {}
    rec = subs.get(sid)
    try:
        written = os.path.getmtime(os.path.join(folder, "report.md"))
    except OSError:
        return None
    if isinstance(rec, dict):
        if not rec.get("ended"):
            return None
        since = max(rec["ended"], written)
    elif any(isinstance(r, dict) and not r.get("ended") and not r.get("gone") for r in subs.values()):
        return None  # another of its subagents runs: the id may be a mistyped one of it
    else:
        since = written
    if isinstance(rec, dict) and rec.get("target"):
        answer = rec["target"]
    elif isinstance(rec, dict) and rec.get("type") == "oke:reviewer":
        answer = os.path.join(oke_home(), "jobs", job, job + "-rv", "report.md")
    else:
        answer = os.path.join(oke_home(), "jobs", job, job + "-w", "report.md")
    if not os.path.isfile(answer):
        answer = None  # its answer was not one OKe could save
    return {"job": job, "id": sid, "on": on, "ended_ago": int((now or time.time()) - since),
            "answer": answer.replace("\\", "/") if answer else None}


def stalled_jobs(state, key, after=0):
    """stalled_on for each open job of PM `key` that has waited `after` seconds or more."""
    out = []
    for job in open_jobs(state, key):
        s = stalled_on(job, state["jobs"][job])
        if s and s["ended_ago"] >= after:
            s["text"] = stalled_text(job)  # what the PM is told
            out.append(s)
    return out


def end_subagents(key):
    """A new session of PM `key`: the subagents of its old one ended with it."""
    with locked():
        state = load_state()
        changed = False
        for info in state["jobs"].values():
            if not pm_owns(info, key):
                continue
            for rec in (info.get("subagents") or {}).values():
                if isinstance(rec, dict) and not rec.get("ended"):
                    rec.update(ended=time.time(), gone=True)
                    changed = True
        if changed:
            save_state(state)


def record_subagent(args):
    """The mod, as a PM's work or review subagent starts (or ends: `--ended`)."""
    with locked():
        state = load_state()
        info = state["jobs"].get(args.slug)
        if info is None:
            return fail("no job %s" % args.slug)
        subs = info.setdefault("subagents", {})
        rec = subs.get(args.id)
        if args.ended:
            if isinstance(rec, dict) and not rec.get("ended"):
                rec["ended"] = time.time()
        else:
            if args.type not in SUBAGENT_TYPES:
                return fail("a job records only %s subagents" % " and ".join(SUBAGENT_TYPES))
            subs[args.id] = dict((k, v) for k, v in (("type", args.type), ("at", time.time()),
                                                     ("target", args.target)) if v)
        save_state(state)
    if args.type == "oke:worker":  # where OKe saves its answer
        folder = os.path.join(oke_home(), "jobs", args.slug, args.slug + "-w")
        if not os.path.isdir(folder):
            os.makedirs(folder)
    print(json.dumps({"job": args.slug, "id": args.id, "ended": bool(args.ended)}))
    return 0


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
    return out


def review_round(job):
    """The review round a job is in: the highest seq among its reviewers' assignments
    (each new review is a new seq)."""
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
    return ("job %s: review round %d is past its limit of %d: report `question` for job %s now, one block "
            "with the open findings and how the rounds went and the line `asks: review_cap`; the user may allow "
            "more" % (job, seq, limit, job))


def find_target(state, name):
    for role, n, key, rec in records(state):
        if n == name or (role == "orchestrator" and name == rec.get("agent")):
            return role, n, key, rec
    return None


def agent_folder(role, name, key, record):
    if role == "pm":
        return pm_dir(key)
    return None


def should_be_alive(state, role, key, name, record):
    """Only agents with work left are revived."""
    if role == "orchestrator":
        return record.get("argv") is not None and bool(open_jobs(state))
    return bool(open_jobs(state, key))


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
        else:
            state = load_state()
            if key in state["pms"]:  # a PM removed meanwhile stays removed
                state["pms"][key].setdefault("pm", {}).update(fields)
            save_state(state)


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
        write_pm_assignment(state, key, bump=False)  # a new session: a fresh snapshot of the wikis
        prompt = REVIVE_PROMPT.format(role=role, path=path) + pm_jobs_note(load_state(), key, dead=True)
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
        mtime = None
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
    if role == "pm":
        end_subagents(key)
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
    continues its jobs when it comes back."""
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


LANGUAGE_SCRIPTS = ((u"Korean", u"가-힣ᄀ-ᇿ㄰-㆏"), (u"Japanese", u"぀-ヿ"),
                    (u"Chinese", u"一-鿿"), (u"Russian", u"Ѐ-ӿ"), (u"Greek", u"Ͱ-Ͽ"),
                    (u"Arabic", u"؀-ۿ"), (u"Hebrew", u"֐-׿"), (u"Thai", u"฀-๿"))


def user_language(words):
    """The language of the user's words when their script tells it (Korean, Japanese, ...), else None: a
    named language is followed where a quoted line of the words was not (seen live: a review in English for a
    user who wrote Korean)."""
    for name, chars in LANGUAGE_SCRIPTS:  # Japanese before Chinese: kana tell it, Han characters do not
        if re.search(u"[%s]" % chars, words or u""):
            return name
    return None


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


def subagent_nodes(job, info, folder=None):
    """The board's nodes for a job's work and review subagents: each one running, and the last
    of each type that ended (its answer is the job's newest of that kind). `folder`: an archived job's
    folder, where its reports are now (its subagents all ended with it)."""
    subs = [(r.get("at") or 0, i, r) for i, r in (info.get("subagents") or {}).items() if isinstance(r, dict)]
    last = {}
    for at, sid, rec in sorted(subs):
        last[rec.get("type")] = sid
    nodes = []
    for at, sid, rec in sorted(subs):
        if rec.get("ended") and last.get(rec.get("type")) != sid:
            continue
        worker = rec.get("type") == "oke:worker"
        report = (os.path.join(oke_home(), "jobs", job, job + "-w", "report.md") if worker else
                  os.path.join(os.path.dirname(native_path(rec["target"])), "report.md") if rec.get("target") else None)
        if folder and report:  # archived: the same file in the job's archive folder
            report = os.path.join(folder, os.path.basename(os.path.dirname(report)), "report.md")
        ended = rec.get("ended") or folder
        nodes.append({"agent": "%s-%s-%s" % (job, "worker" if worker else "reviewer", sid[:6]),
                      "role": "worker" if worker else "reviewer", "id": sid,
                      "status": "off" if ended else "working", "pane": None,
                      "report": (read_header(report) or {}).get("type") if report and ended else None,
                      "board": "", "overdue": None, "revives": 0, "cost": None, "todos": []})
    return nodes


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
        jobs = []
        for job in sorted(n for n, j in state["jobs"].items() if pm_owns(j, key)):
            info = state["jobs"][job]
            nodes = subagent_nodes(job, info)
            waiting = pending_item(job, info)
            pm_report = read_header(os.path.join(pm_job_dir(job), "report.md")) or {}
            subagent = any(n["status"] == "working" for n in nodes) or (
                pm_report.get("type") == "waiting" and "subagent" in str(pm_report.get("on") or ""))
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
        out.append({"since": None, "auto": False, "job": job, "phase": "done",
                    "agents": subagent_nodes(job, info, folder),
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
        if role == "pm":
            # where the mod lets it write under OKe's home (its own folder, tmp/, its open jobs')
            out["home_areas"] = [d.replace("\\", "/") for d in home_areas(state, me)]
            cwd = agent_cwd(me)
            # its cwd's memory folder and, in git, the repository's shared one (all its worktrees use it)
            out["memories"] = [m.replace("\\", "/") for m in memory_dirs(cwd)] if cwd else []
        if role == "pm":
            # its work and review subagents, and what their rules need: where each job works, its phase
            # and the plan's Check command (the one command besides read-only git a reviewer runs)
            out["subagents"] = job_subagents(state, key)
            out["job_info"] = dict((n, {"cwd": shown_path(job_cwd(state["jobs"][n])),
                                        "phase": state["jobs"][n].get("phase"),
                                        "check": dict([check_spec(n)]).get("command")})
                                   for n in open_jobs(state, key))
            out["reviewer_model"] = config["models"].get("reviewer", "opus")  # every review subagent's
            # jobs whose PM waits on a subagent that ended: the mod wakes the PM once for each
            out["stalled"] = stalled_jobs(state, key, STALL_WAKE)
        if role == "orchestrator":
            # the mod learns whether oke.py holds its token: a fresh one it made goes on asking until then
            out["token"] = register_user_token(args.session, new=args.new_token)
            daily_wiki_cleanup()  # at most once a day: pages nobody read for 30 days go to .archive/
            targets = [r for r in records(state) if r[0] == "pm"]
            if not (state.get("orchestrator") or {}).get("ask_gate"):
                # a mod runs here: it counts popup answers, so user-only decisions need one
                with locked():
                    s = load_state()
                    s.setdefault("orchestrator", {})["ask_gate"] = True
                    save_state(s)
        elif role == "pm":
            targets = [r for r in records(state) if r[0] == "orchestrator" and runtime().owns_orchestrator]
        else:
            targets = []
        # A dead agent is not revived here: the user decides (`oke revive`), as in OMC.
        for t_role, t_name, t_key, t_rec in targets:
            a = live_agent(t_rec, agents)
            if a and not t_rec.get("session") and session_of(a):  # spawn could not see it yet
                update_record(t_role, t_key, t_name, {"session": session_of(a)})
        if args.board and role in ("orchestrator", "pm"):
            out["board"] = board_tree(state, agents, key if role == "pm" else None)
        if role == "orchestrator":
            out["approvals"] = panel_plans(state, config)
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
    for job, phase, folder in open_jobs:
        goal = assignment_goal(folder)
        parts.append("job %s is open (%s)%s" % (job, phase, ": " + goal if goal else ""))
    return "; ".join(parts)


def cmd_boundary(args):
    """The assignments this PM has answered, as `job:seq`. A new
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
        if role == "pm":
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
        # A PM reports per job. A final report of the current seq still waits on the user
        # (a plan to approve): leave it, fail only the jobs owing one. The orchestrator has none.
        folders = []
        for job in sorted(open_jobs(state, key)) if role == "pm" else []:
            seq, header, _ = pm_job_report(job)
            if seq is not None and not (header.get("seq") == seq and header.get("type") in FINAL_TYPES):
                folders.append(pm_job_dir(job))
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
        result["jobs"][name] = {"phase": job.get("phase"), "class": cls, "pm": key,
                                "path": job.get("path"),
                                "pm_seq": pm_job_report(name)[0],
                                "pm_job_dir": pm_job_dir(name).replace("\\", "/"),
                                "size": job.get("size"), "direct": bool(job.get("direct")),
                                "held": job.get("held"), "base": job.get("base"),
                                "split_from": job.get("split_from"),
                                # its own worktree, once the PM made one
                                "worktree": (job.get("worktree") or {}).get("path"),
                                # its work and review subagents: id, type, live or ended
                                "subagents": dict((i, {"type": r.get("type"), "live": not r.get("ended")})
                                                  for i, r in (job.get("subagents") or {}).items()
                                                  if isinstance(r, dict))}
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
        # a bg PM's place is its short id; its session id is what whoami knows
        return rec.get("pane") == pane or bool(sid and rec.get("session") == sid)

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
# what the plan changes for other code first: a short view (the panel's) must not cut it off
BRIEF_SECTIONS = ("Impact elsewhere", "Workspace", "Approach", "Acceptance criteria", "Check command",
                  "Questions for the user", "Steps")


def job_brief(job):
    """The plan as the user reads it before approving: the job's absolute path and plan file
    first, then the plan's main sections."""
    state = load_state()
    info = state["jobs"].get(job)
    if info is None:
        raise StateError("no job " + job)
    kind, value = check_spec(job)
    small = info.get("size") == "small" or plan_size(job) == "small"
    checked = ("checked by: `%s` (%s)" % (value, "the work subagent runs it: a small job has no review unless its "
                                          "change adds a file or more than %d lines" % SMALL_CHANGE_LINES if small
                                          else "the work subagent and the reviewer run it")
               if kind == "command" else
               "checked by review only (no command): %s. The reviewer grades each acceptance criterion; "
               "no test runs" % value if kind == "none" else
               "checked by: ? (the plan names no Check command)")
    lines = ["job: %s" % job, "path: %s" % (shown_path(info["path"]) if info.get("path") else "path?"),
             "plan: %s" % native_path(os.path.join(oke_home(), "jobs", job, "plan.md")), checked]
    if info.get("direct"):
        lines.append("direct: the folder is not in git: its files change in place, with no branch and no undo")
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


def calling_agent(state):
    """(role, name, key, record) of the OKe agent running this command (its Claude Code session, else its
    runtime place), or None: the user's own terminal, or a runtime that does not answer."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if sid:
        for r in records(state):
            if r[3].get("session") == sid or r[3].get("pane") == "session:" + sid:
                return r
    try:
        pane = runtime().whoami()
        return whoami(state, pane, sid)[0] if pane else None
    except HerdrError:
        return None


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


def review_limit(info):
    """A job's review round limit: its own, else the config's."""
    return info.get("review_rounds", load_config().get("max_review_rounds"))


def user_decision(state, args):
    """The user-only decision this `oke job` call records, or None: plan approval (`phase working`
    from awaiting_approval, unless the job is auto or autonomy is full), `phase failed` (giving the
    job up, as `job cancel`), `auto` on and a review round limit raised (`rounds`)."""
    info = state["jobs"].get(getattr(args, "slug", None) or "") or {}
    if args.action == "rounds":
        # more review rounds than the job has: the user allowed them (`asks: review_cap`)
        limit = review_limit(info)
        return "rounds" if args.n is not None and limit is not None and args.n > limit else None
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
    (`ask_gate` never set) nothing is checked. One answer covers the calls of one kind for one job. A plan
    approval needs a popup that showed that plan (`answered --plans`), unchanged since."""
    orch = state.get("orchestrator") or {}
    if not orch.get("ask_gate"):
        return None
    if decision == "approve":
        shown = (orch.get("plan_answers") or {}).get(slug)
        try:
            same = bool(shown) and shown == plan_sum(slug)
        except StateError:
            same = False
        if same:
            return None
        return ("the user has answered no popup that showed job %s's plan as it is now: ask them the plan "
                "approval question with AskUserQuestion, naming job %s in the question (OKe shows its plan "
                "there), then run this again with their answer. Never decide it for them" % (slug, slug))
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
            if decision == "approve":
                (orch.get("plan_answers") or {}).pop(slug, None)
            else:
                orch["spent"] = {"seq": orch.get("answers", 0), "job": slug, "what": decision}
        save_state(state)


USER_TOKEN_ENV = "OKE_USER_TOKEN"
_user_token = [None]  # the orchestrator's mod's token, taken out of the environment by main()
MOD_ONLY = ("only OKe's mod runs this, when the user answers in a popup or presses a button in the OKe panel: "
            "ask the user with AskUserQuestion (the orchestrator), or report a question")


def take_user_token():
    """The token the orchestrator's mod passes to its own oke calls (env OKE_USER_TOKEN) leaves the
    environment at once: no process OKe starts (an agent's shell) inherits it."""
    _user_token[0] = os.environ.pop(USER_TOKEN_ENV, None) or None


def token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def from_the_mod(state):
    """Did the orchestrator's mod run this (its token, whose hash its tick recorded)? Records the user's
    own decisions: a model's shell has no token."""
    token = _user_token[0]
    known = ((state.get("orchestrator") or {}).get("user_token") or {}).get("hash")
    return bool(token and known) and hmac.compare_digest(token_hash(token), known)


def register_user_token(session, new=False):
    """The orchestrator's tick: record the hash of its mod's token; True when the token recorded is this
    one. A session keeps the first token it recorded (the mod keeps it across a reload), unless `new`: the
    mod made this token itself at its start, finding none (Claude Code started again, `--resume` keeps the
    session id). A new session of the orchestrator records its own."""
    token = _user_token[0]
    if not token or len(token) < 32:
        return False
    digest = token_hash(token)
    with locked():
        state = load_state()
        orch = state.setdefault("orchestrator", {})
        now = orch.get("user_token") or {}
        if now.get("hash") == digest:
            return True
        if now.get("hash") and (not session or now.get("session") == session and not new):
            return False
        orch["user_token"] = {"hash": digest, "session": session}
        save_state(state)
    return True


SAID_KEPT = 3  # the user's latest prompts a don't-ask phrase counts from


def cmd_user_said(args):
    """The orchestrator's mod: a prompt the user typed (stdin). OKe keeps the ones that say not to ask,
    so `job triage` takes a don't-ask phrase only when the user said it, not when an intake made it up."""
    text = stdin_text()
    with locked():
        state = load_state()
        me, _ = whoami(state, args.pane, args.session)
        if me is None or me[0] != "orchestrator" or not from_the_mod(state):
            return fail(MOD_ONLY)
        said = state["orchestrator"].setdefault("said", {"n": 0, "auto": []})
        said["n"] = said.get("n", 0) + 1
        if AUTO_ASKED.search(text or ""):
            said["auto"] = [a for a in said.get("auto") or [] if a.get("n", 0) > said["n"] - SAID_KEPT] + [
                {"n": said["n"], "text": text[:4000]}]
        save_state(state)
    print(json.dumps({"recorded": True}))
    return 0


def plain_words(text):
    return re.sub(r"\s+", " ", text or "").strip().lower()


SAID_SHARE = 0.5  # of the intake's words a prompt holds to be the one the intake took them from


def word_share(words, text):
    """The share of the distinct words of `words` that `text` holds too (1 when `words` has none)."""
    mine = set(re.findall(r"\w+", plain_words(words), re.U))
    return len(mine & set(re.findall(r"\w+", plain_words(text), re.U))) / float(len(mine)) if mine else 1.0


def user_said_it(state, phrase, words):
    """Is the don't-ask phrase `phrase` in one of the user's own latest prompts, the one the intake's
    `words` (its `## User's words`) come from? A phrase said for an earlier request does not count. Without
    the orchestrator's mod (no token recorded) OKe has no prompts to look at, and takes the intake's words."""
    orch = state.get("orchestrator") or {}
    if not orch.get("user_token"):
        return True
    said = orch.get("said") or {}
    return any(a.get("n", 0) > said.get("n", 0) - SAID_KEPT and plain_words(phrase) in plain_words(a.get("text"))
               and word_share(words, a.get("text")) >= SAID_SHARE for a in said.get("auto") or [])


def cmd_answered(args):
    """The mod: the orchestrator's user answered an AskUserQuestion popup; `--plans`: the jobs whose
    plans it showed (an approval of each, as the plan is now)."""
    shown = {}
    for job in sorted(set(j.strip() for j in (args.plans or "").split(",") if j.strip())):
        try:
            shown[job] = plan_sum(job)
        except StateError:
            pass  # no such job: nothing to approve
    with locked():
        state = load_state()
        me, _ = whoami(state, args.pane, args.session)
        if me is None or me[0] != "orchestrator":
            print(json.dumps({"counted": False}))
            return 0
        if not from_the_mod(state):
            return fail(MOD_ONLY)
        orch = state.setdefault("orchestrator", {})
        orch["ask_gate"] = True
        orch["answers"] = orch.get("answers", 0) + 1
        if shown:
            orch.setdefault("plan_answers", {}).update(shown)
        save_state(state)
    print(json.dumps({"counted": True}))
    return 0


JOB_COMMANDS = {}  # actions with a function of their own (filled after their definitions)


def cmd_job(args):
    if args.action in JOB_COMMANDS:
        return JOB_COMMANDS[args.action](args)
    if args.action == "dismiss":  # the user's click on the board's X
        return dismiss_job(args.slug)
    if args.action == "subagent":
        return record_subagent(args)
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
    if args.action == "rounds" and args.n is not None:
        state = load_state()
        if not caller_is_orchestrator(state):
            # a PM never raises its own review cap: the user allows more rounds, the orchestrator sets them
            return fail("only the orchestrator sets a job's review round limit, once the user allowed more rounds")
        decision = user_decision(state, args)
        missing = decision and user_answer_missing(state, args.slug, decision)
        if missing:
            return fail(missing)
        args.decision = decision
    if args.action == "triage":
        return cmd_triage(args.slug)
    if args.action == "new" and getattr(args, "intake", None):
        return new_with_intake(args)
    if args.action == "review":  # the mod, as each review subagent starts: what the files are now
        info = load_state()["jobs"].get(args.slug)
        over = info is not None and over_rounds(args.slug, info, load_config(), review_round(args.slug))
        if over:
            return fail(over)
        out, why = record_review_tree(args.slug)
        if why:
            return fail(why)
        print(json.dumps(out))
        return 0
    if args.action == "cancel":
        # only the user gives a job up: seen live, an orchestrator that could not finish a job
        # cancelled it by itself and told the user it was done
        state = load_state()
        me = calling_agent(state)
        if me and me[0] != "orchestrator":
            return fail("only the user gives a job up, through the orchestrator: report `question` (or "
                        "`blocked`) for the job and the user decides")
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
        return drop_mail_out(args.slug, load_state()["jobs"][args.slug].get("pm"))
    if args.action == "hold":
        with locked():
            code = job_locked(args)
        if code:
            return code
        info = load_state()["jobs"][args.slug]
        # drops its queued mail but not the hold notice job_locked queued
        return drop_mail_out(args.slug, info.get("pm"))
    return move_job(args)


def move_job(args):
    """The rest of `oke job`: past the orchestrator's gate (code that finishes a job calls it itself)."""
    key = None
    if args.action in ("archive", "unhold"):
        key = (load_state()["jobs"].get(args.slug) or {}).get("pm")
    if args.action == "archive":
        open_phase = archive_refusal(args.slug, load_state())
        if open_phase:
            return fail(open_phase)
    if args.action == "archive" and key:
        drop_job_mail(args.slug, key)  # before the folder moves, outside the state lock
    if args.action == "clean":  # runtime and git, and only a finished job: no state lock
        return clean_job(args.slug, args.force)
    with locked():
        code = job_locked(args)
    if code == 0 and getattr(args, "decision", None):
        spend_user_answer(args.slug, args.decision)

    if code == 0 and key and args.action == "unhold":
        drop_job_mail(args.slug, key, HOLD_NOTICE.split(":")[0] % args.slug)  # if the PM has not read it
    return code


# ---------------------------------------------------------------- routine steps in one command

def quietly(fn, args):
    """(exit code, stdout) of a command function run inside another command."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(args)
    return code, buf.getvalue()


def stdin_text():
    """What a caller piped in (`-`), read as UTF-8 whatever the console's code page is."""
    data = getattr(sys.stdin, "buffer", sys.stdin).read()
    return data.decode("utf-8-sig", "replace") if isinstance(data, bytes) else data


# the phase a kind of assignment moves its job to (other kinds leave the phase alone)
GIVE_PHASE = {"plan": "planning", "execute": "working"}
GIVE_KINDS = ("plan", "execute", "answer", "curate")
APPROVED_ALREADY = ("job %s was approved already (the user approved it in the OKe panel) and its PM has its "
                    "work: nothing to do for it")
UNSENT_WORK = ("job %s was approved, but its PM never got the work (the hand-off failed): once the PM runs, "
               "send it again with `$OKE job give %s execute`")


def work_sent(job, info):
    """Did the PM get the job's current work assignment (an execute that went out)?"""
    return assignment_kind(job) in WORK_KINDS and info.get("sent_seq") == pm_job_report(job)[0]


def give_assignment(job, kind, text):
    """Write the PM's assignment of `job` with the next seq; returns (seq, path)."""
    state = load_state()
    info = state["jobs"][job]
    pm = info.get("pm")
    path = os.path.join(pm_job_dir(job), "assignment.md")
    old = (read_header(path) or {}).get("seq")
    seq = old + 1 if isinstance(old, int) else 1
    intake = os.path.join(oke_home(), "jobs", job, "intake.md")
    try:
        goal = text_section(io.open(intake, encoding="utf-8-sig").read(), u"Desired result") or u""
    except (IOError, OSError, ValueError):
        goal = u""
    details = []
    if kind == "plan":
        details.append(u"intake: %s" % intake.replace("\\", "/"))
    if kind == "execute":
        details.append(u"size: %s" % (info.get("size") or "normal"))
    if text and text.strip():
        details.append(text.strip())
    lines = [u"agent: %s" % pm, u"role: pm", u"job: %s" % job,
             u"wiki: %s" % wiki_dir(pm).replace("\\", "/"),
             u"shared_wiki: %s" % shared_wiki().replace("\\", "/"),
             u"seq: %d" % seq, u"---", u"## Goal", goal.strip() or u"Job %s" % job,
             u"## Instruction", u"kind: %s" % kind] + details
    if not os.path.isdir(pm_job_dir(job)):
        os.makedirs(pm_job_dir(job))
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    replace_file(path + ".tmp", path)
    if text and asks_commit(text):  # a commit asked for later: the PM, not OKe, finishes the job
        with locked():
            st = load_state()
            if job in st["jobs"]:
                st["jobs"][job]["commit_asked"] = True
                save_state(st)
    return seq, path


def pm_running(pm):
    """Make sure PM `pm` runs: alive, revived, or started in a new place. Returns how; raises
    StateError with what to tell the user."""
    if pm_alive(load_state(), pm):
        return "alive"
    how = revive(pm)
    if how in ("revived", "alive", "busy"):
        return how
    if how == "unknown":  # never started: a place for it, then its session
        if not os.path.isdir(pm_dir(pm)):
            os.makedirs(pm_dir(pm))
        place = runtime().place_for_repo(pm_dir(pm), pm)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _ = quietly(cmd_spawn, argparse.Namespace(
                assignment=os.path.join(pm_dir(pm), "assignment.md"), pane=place, split_from=None, resume=None))
        if code:
            raise StateError("PM %s could not be started: %s" % (pm, err.getvalue().strip() or "spawn failed"))
        return "spawned"
    try:
        with io.open(events_path(), encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except (IOError, OSError):
        lines = []
    raise StateError("PM %s could not be revived (%s): %s" % (pm, how, lines[-1] if lines else "no event"))


def give_lock(job):
    """The lock one hand-off of `job` holds from its checks to its message: a second Approve press, or the
    orchestrator's `job give` at the same moment, sees what the first one did."""
    return locked("give-%s" % job, timeout=120)


def give_job(job, kind, text, gated=True):
    """Hand `kind` of `job` to its PM: the phase the kind belongs to, its assignment with the next seq,
    the PM running, and the message. `gated` False: the user's own click (the panel), or OKe itself."""
    with give_lock(job):
        return give_job_locked(job, kind, text, gated)


INSTRUCTION_IN_MESSAGE = 300  # characters of an assignment's Instruction its message carries itself
INTAKE_IN_MESSAGE = 1500  # characters of a plan's intake its message carries itself


def hand_off_message(job, seq, path, kind, text):
    """The PM's message for a new assignment. A short Instruction rides in it, so a PM it is typed into
    (no files below it) need not read the assignment for it."""
    message = "Job %s: assignment updated (seq %d). Re-read %s." % (job, seq, path)
    try:
        with io.open(native_path(path), encoding="utf-8-sig") as f:
            instruction = text_section(f.read(), u"Instruction") or u""
    except (IOError, OSError, ValueError):
        return message
    flat = u"; ".join(" ".join(line.split()) for line in instruction.splitlines() if line.strip())
    if flat.startswith(u"kind: %s" % kind) and len(flat) <= INSTRUCTION_IN_MESSAGE:
        message += u" Its Instruction: %s" % flat
    if kind == "plan":
        message += intake_in_message(job)
    return message


def intake_in_message(job):
    """What a plan's message says of the job's intake, path and size guess: the intake itself when short
    (the planner needs it first), else where it is."""
    intake = os.path.join(oke_home(), "jobs", job, "intake.md")
    try:
        with io.open(intake, encoding="utf-8-sig") as f:
            text = f.read()
    except (IOError, OSError, ValueError):
        text = None
    # below its header, when it has one
    body = None if text is None else (report_body(intake) if re.search(r"^---\s*$", text, re.M) else text)
    info = load_state()["jobs"].get(job) or {}
    known = u" Its path: %s; direct: %s; size_hint: %s." % (
        (info.get("path") or "none").replace("\\", "/"), bool(info.get("direct")), info.get("size_hint") or "none")
    if body is None:
        return known
    flat = u"; ".join(" ".join(line.split()) for line in body.splitlines() if line.strip())
    if len(flat) <= INTAKE_IN_MESSAGE:
        return u" Its intake: %s." % flat + known
    return u" Its intake is long: read %s." % intake.replace("\\", "/") + known


def give_job_locked(job, kind, text, gated=True, session=None):
    """give_job, its caller holding give_lock(job). `session`: the caller's Claude session, when the mod
    runs it (the message names who sent it)."""
    state = load_state()
    info = state["jobs"].get(job)
    if info is None:
        return fail("unknown job: %s" % job)
    if kind not in GIVE_KINDS:
        return fail("kind is one of %s" % ", ".join(GIVE_KINDS))
    if kind in ("answer", "curate") and not (text or "").strip():
        return fail("kind %s needs its text (--text, or --text - with it on stdin)" % kind)
    if not info.get("pm") or info["pm"] not in state["pms"]:
        return fail("job %s has no PM" % job)
    if kind == "execute" and info.get("phase") in ("working", "reviewing") and work_sent(job, info):
        return fail(APPROVED_ALREADY % job)
    phase = GIVE_PHASE.get(kind)
    old = (read_header(os.path.join(pm_job_dir(job), "assignment.md")) or {}).get("seq")
    kinds = send_kinds(phase or info.get("phase"), old + 1 if isinstance(old, int) else 1, info.get("sent_seq"))
    if kinds is not None and kind not in kinds:
        # checked before anything is written: an assignment its message cannot carry would sit unsent
        return fail("job %s (phase %s) takes %s now, not `kind: %s`: nothing written" % (
            job, info.get("phase"), " or ".join("`kind: %s`" % k for k in kinds if k) or "no assignment", kind))
    if phase and info.get("phase") != phase:
        if gated:
            code = cmd_job(argparse.Namespace(action="phase", slug=job, phase=phase))
        else:
            with locked():
                code = job_locked(argparse.Namespace(action="phase", slug=job, phase=phase))
        if code:
            return code  # refused (the reason is on stderr): nothing written
    if kind == "execute" and "approved the plan" not in (text or ""):
        # every execute follows an approval: the PM reads who gave it
        text = approval_line(info) + ("\n" + text.strip() if text and text.strip() else "")
    seq, path = give_assignment(job, kind, text)
    shown = path.replace("\\", "/")
    message = hand_off_message(job, seq, shown, kind, text)
    first = never_started(load_state(), info["pm"]) is not None
    if first:  # queued before it starts: its first prompt carries it
        code, _ = quietly(cmd_send, argparse.Namespace(agent=info["pm"], job=job, text=[message], session=session,
                                                       unstarted=True, handoff=True))
        if code:
            return code
    try:
        started = pm_running(info["pm"])
    except (StateError, HerdrError, DialogError) as e:
        if first:
            return fail("job %s's assignment is written (seq %d) and its message waits in PM %s's inbox, but %s. "
                        "Tell the user; the PM gets it as it starts" % (job, seq, info["pm"], e))
        return fail("job %s's assignment is written (seq %d), but %s. Tell the user; once the PM runs: "
                    "`$OKE send %s --job %s \"%s\"`" % (job, seq, e, info["pm"], job, message))
    if not first:
        code, _ = quietly(cmd_send, argparse.Namespace(agent=info["pm"], job=job, text=[message], session=session,
                                                       handoff=True))
        if code:
            return code
    print(json.dumps({"job": job, "kind": kind, "seq": seq, "phase": load_state()["jobs"][job].get("phase"),
                      "pm": info["pm"], "pm_started": started, "assignment": shown}, ensure_ascii=False))
    return 0


def cmd_give(args):
    """`job give`: the orchestrator's whole hand-off of one step to the job's PM."""
    if not caller_is_orchestrator(load_state()):
        return fail("only the orchestrator gives a job to its PM")
    text = stdin_text() if args.text == "-" else args.text
    return give_job(args.slug, args.kind, text)


def cmd_approve(args):
    """`job approve`: the user pressed Approve in the orchestrator's OKe panel (only the mod runs it;
    a model's Bash is refused it). The job goes to work as an approval in a popup makes it go."""
    state = load_state()
    me, _ = whoami(state, args.pane, args.session)
    if me is None or me[0] != "orchestrator" or not from_the_mod(state):
        return fail("only the user approves a plan, from the orchestrator's OKe panel")
    with give_lock(args.slug):  # a second press waits, then finds the work given
        return approve_locked(args)


def approve_locked(args):
    info = load_state()["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    if info.get("phase") != "awaiting_approval":
        if info.get("phase") in ("working", "reviewing"):
            if work_sent(args.slug, info):
                return fail(APPROVED_ALREADY % args.slug)
            return fail(UNSENT_WORK % (args.slug, args.slug))
        return fail("job %s has no plan waiting for approval (phase %s)" % (args.slug, info.get("phase")))
    if info.get("held"):
        return fail("job %s is on hold" % args.slug)
    if args.seen:
        try:
            now = plan_sum(args.slug)
        except (StateError, IOError, OSError, ValueError):
            now = None
        if now != args.seen:
            return fail("the plan of job %s changed since the panel showed it: read it again in the panel"
                        % args.slug)
    code = give_job_locked(args.slug, "execute", "The user approved the plan.", gated=False, session=args.session)
    if code == 0:
        log_event("approved %s in the panel" % args.slug)
    return code


def panel_plans(state, config):
    """The plans the orchestrator's panel offers the user to approve: each job awaiting approval that the
    user decides (not `job auto`, not autonomy full, not held), with its brief."""
    if config.get("autonomy") == "full":
        return []
    out = []
    for job, info in sorted(state["jobs"].items()):
        if info.get("phase") != "awaiting_approval" or info.get("auto") or info.get("held"):
            continue
        try:
            brief, sum_ = job_brief(job), plan_sum(job)
        except (StateError, IOError, OSError, ValueError):
            continue
        out.append({"job": job, "brief": brief, "sum": sum_})
    return out


def plan_sum(job):
    """A short fingerprint of what the user approves: the job's plan.md as a whole, its path and how it is
    checked. The panel's Approve names the one it showed; other jobs' phases are no part of it."""
    info = load_state()["jobs"].get(job)
    if info is None:
        raise StateError("no job " + job)
    try:
        with io.open(os.path.join(oke_home(), "jobs", job, "plan.md"), "rb") as f:
            plan = f.read()
    except (IOError, OSError):
        plan = b""  # none (yet): written later, it is another plan
    h = hashlib.sha1(plan)
    h.update(json.dumps([info.get("path"), list(check_spec(job))], ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()[:16]


def cmd_finish(args):
    """`job finish`: a finished job's phase done, then its archive (only once done took)."""
    code = cmd_job(argparse.Namespace(action="phase", slug=args.slug, phase="done"))
    if code:
        return code
    return cmd_job(argparse.Namespace(action="archive", slug=args.slug))


def finish_by_code(job):
    """A done job's `job finish`, run by OKe for the orchestrator: (True, the report's text) or
    (False, why). Only for a job `job phase done` takes: its review passed, or it is an answer."""
    body = report_body(os.path.join(pm_job_dir(job), "report.md")).strip()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code, _ = quietly(move_job, argparse.Namespace(action="phase", slug=job, phase="done", decision=None))
        if code == 0:
            code, _ = quietly(move_job, argparse.Namespace(action="archive", slug=job, decision=None))
    return (True, body) if code == 0 else (False, err.getvalue().strip() or "refused")


def write_pm_report(job, kind, seq, summary, on=None, wiki_lines=None, unless=None):
    """A PM report OKe writes for the PM; the `## wiki` lines of the report it replaces stay. `unless`: a
    look at the report there right before it is replaced; true leaves that report as it is (returns None)."""
    report = os.path.join(pm_job_dir(job), "report.md")
    kept = (text_section(report_body(report), u"wiki") or "").strip() if os.path.exists(report) else ""
    lines = [u"type: %s" % kind, u"seq: %d" % seq] + ([u"on: %s" % on] if on else []) + [
        u"---", u"## Summary", summary.strip(), u"## wiki", (wiki_lines or u"").strip() or kept or u"none"]
    with io.open(report + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    if unless is not None and unless():
        os.remove(report + ".tmp")
        return None
    replace_file(report + ".tmp", report)
    return report


WAIT_ON = re.compile(r"^(planner|work|review|research|explore) subagent \S+$")


def cmd_waiting(args):
    """`job waiting`: the PM's mod, after the PM started (or wrote to) a subagent for the job: the job's
    report says the PM waits on it."""
    if not WAIT_ON.match(args.on or ""):
        return fail("--on is `<planner|work|review|research|explore> subagent <id>`")
    state = load_state()
    info = state["jobs"].get(args.slug)
    me, _ = whoami(state, args.pane, args.session)
    if info is not None and (me is None or me[0] != "pm" or not pm_owns(info, me[2])):
        # a subagent another PM started (a peer answer naming the asking job) leaves this job's report alone
        return fail("job %s is not this PM's: its report stays" % args.slug)
    seq, header, _ = pm_job_report(args.slug)
    if info is None or info.get("phase") in DONE_PHASES or info.get("held") or not isinstance(seq, int) \
            or header.get("seq") == seq and header.get("type") in FINAL_TYPES:
        # nothing to wait for, or the PM has answered this assignment: its report stays
        print(json.dumps({"job": args.slug, "written": False}))
        return 0
    kind, sid = args.on.split(" ")[0], args.on.split(" ")[-1]

    def answered():
        # the PM may write its final report while OKe writes this one: look again right before
        now, header, _ = pm_job_report(args.slug)
        return now != seq or header.get("seq") == seq and header.get("type") in FINAL_TYPES
    if write_pm_report(args.slug, "waiting", seq, u"Waiting for the %s subagent %s." % (kind, sid),
                       on=args.on, unless=answered) is None:
        print(json.dumps({"job": args.slug, "written": False}))
        return 0
    print(json.dumps({"job": args.slug, "written": True, "seq": seq, "on": args.on}))
    return 0


def plan_header_path(job):
    """The first `path:` line of plan.md's header (above its first ---), or None."""
    try:
        with io.open(os.path.join(oke_home(), "jobs", job, "plan.md"), encoding="utf-8-sig") as f:
            text = f.read()
    except (IOError, OSError, ValueError):
        return None
    head = text.split("\n---", 1)[0] if "\n---" in text else ""
    m = re.search(r"^path:\s*(\S.*?)\s*$", head, re.M)
    path = m.group(1).strip("`") if m else None
    return path if path and path.lower() not in ("unknown", "none") else None


def plan_size(job):
    m = re.match(r"\s*`?size:\s*`?(small|normal|large)\b", plan_section(job, u"Approach"), re.I)
    return m.group(1).lower() if m else None


def plan_problems(job, state):
    """What keeps plan.md from going to the user for approval (fixed reasons), or []."""
    info = state["jobs"][job]
    if not os.path.isfile(os.path.join(oke_home(), "jobs", job, "plan.md")):
        return ["there is no plan.md"]
    out = []
    if check_spec(job)[0] is None:
        out.append("its `## Check command` section names neither a command in backticks nor `none (<why>)` "
                   "on its first line")
    if not plan_criteria(job) and not plan_section(job, u"Acceptance criteria").strip():
        out.append("its `## Acceptance criteria` section is empty")
    if not info.get("path"):
        out.append("the job has no path (`path:` in plan.md's header, or `$OKE job path %s <path>`)" % job)
    impact = plan_section(job, u"Impact elsewhere").strip()
    others = [n for n, j in state["jobs"].items() if n != job and j.get("pm") != info.get("pm")
              and j.get("phase") not in DONE_PHASES and not j.get("held")]
    if impact and not impact.lower().lstrip("`*- ").startswith("none") and others \
            and not read_peers(job).get("round"):
        out.append("code outside the job's path may use what changes (`## Impact elsewhere`) and no other PM "
                   "was asked: ask them first (`$OKE peer ask`)")
    return out


def cmd_planned(args):
    """`job planned`: the PM wrote plan.md. OKe records its path (the header's `path:`) and size (Approach's
    first line), checks it as it checks every plan before the user sees it, and writes the PM's `done`
    report for it."""
    info = load_state()["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    if info.get("phase") not in ("intake", "planning"):
        return fail("job %s is past planning (phase %s): `job planned` is for a plan the PM was asked for"
                    % (args.slug, info.get("phase")))
    if not os.path.isfile(os.path.join(oke_home(), "jobs", args.slug, "plan.md")):
        return fail("write $OKE_HOME/jobs/%s/plan.md first" % args.slug)
    seq = pm_job_report(args.slug)[0]
    if not isinstance(seq, int):
        return fail("job %s has no assignment" % args.slug)
    path = plan_header_path(args.slug)
    if path:
        with locked():
            code, _ = quietly(job_locked, argparse.Namespace(action="path", slug=args.slug, path=path))
        if code:
            return code
    size = plan_size(args.slug)
    if size is None:
        return fail("plan.md's `## Approach` starts with `size: <small|normal|large>`: add it, then run this again")
    if size != info.get("size"):
        with locked():
            code, _ = quietly(job_locked, argparse.Namespace(action="size", slug=args.slug, size=size))
        if code:
            return code
    state = load_state()
    problems = plan_problems(args.slug, state)
    if problems:
        return fail("job %s: plan.md cannot go to the user yet: %s. Fix it, then run this again"
                    % (args.slug, "; ".join(problems)))
    out = {"job": args.slug, "seq": seq, "size": size, "path": state["jobs"][args.slug].get("path")}
    questions = plan_section(args.slug, u"Questions for the user").strip()
    if questions and not questions.lower().lstrip("`*- ").startswith("none"):
        out.update(reported=False, note="its Questions for the user are not none: report `question` with them")
    else:
        now = load_state()["jobs"].get(args.slug) or {}
        auto = now.get("auto") and not now.get("held") and not peers_hold(load_state(), args.slug)
        unread = queued_job_mail(now.get("pm"), args.slug) if auto else []
        if unread:
            # an approval now would write the job's execute over an assignment the PM has not read yet
            out.update(reported=False, note=(
                "a message about job %s waits in your inbox (it comes as this turn ends): act on it first, then "
                "run `$OKE job planned %s` again" % (args.slug, args.slug)))
        else:
            summary = (plan_section(args.slug, u"Approach").splitlines() or [u"ready"])[0]
            write_pm_report(args.slug, "done", seq, u"Plan: %s" % summary, wiki_lines=args.wiki)
            out["reported"] = True
            if auto:
                out.update(auto_now(args.slug, now.get("pm")))
    print(json.dumps(out, ensure_ascii=False))
    return 0


def queued_job_mail(key, job):
    """The messages about `job` still in its PM's inbox (`Job <job>: ...`): the PM has not read them."""
    if not key:
        return []
    return [t for _, t in inbox_messages(key) if t.split(": ", 1)[-1].startswith("Job %s:" % job)]


def auto_now(job, key):
    """A plan the user said not to ask about, approved as its PM reports it: the PM goes on in this turn.
    Its execute message is taken out of the PM's inbox (it would only wake the PM again), and the
    orchestrator's wait says OKe approved it."""
    moved = plan_to_approval(job)
    if moved.startswith("auto_failed: "):
        # the plan waits as approved with no work given: the orchestrator's wait says why, and it hands it over
        with locked():
            state = load_state()
            if job in state["jobs"]:
                state["jobs"][job]["auto_note"] = moved
                save_state(state)
        return {"auto_failed": moved[len("auto_failed: "):]}
    if moved != "auto":
        return {}
    if key:
        drop_job_mail(job, key, only="Job %s: assignment updated (seq %s)." % (job, pm_job_report(job)[0]))
    with locked():
        state = load_state()
        if job in state["jobs"]:
            state["jobs"][job]["auto_note"] = True
            save_state(state)
    seq, header, _ = pm_job_report(job)
    path = os.path.join(pm_job_dir(job), "assignment.md").replace("\\", "/")
    return {"auto": True, "next": (
        "OKe approved the plan without asking (the user said not to ask for this job) and wrote its `kind: execute` "
        "assignment (seq %s, %s): no message comes for it. Start the work subagent now, in this turn "
        "(kind: execute)." % (seq, path))}


def plan_to_approval(job):
    """A planning job's PM reported its plan done: OKe moves the job to awaiting_approval, or, when the plan
    cannot go to the user, gives the PM its plan back with the reasons. A job the user said not to ask about
    (`job auto`, not held) then goes to work at once, its PM given the work as an approval does. Returns
    "approval", "auto", "auto_failed: <why>", "back", "moved" (another caller moved it a moment ago: the
    job is past planning), "given" (the PM's done is no longer its report on its newest assignment: the
    orchestrator gave it something new meanwhile), or why it did neither."""
    with give_lock(job):  # `job planned` and an orchestrator's wait may both see the plan's done report
        return plan_to_approval_locked(job)


def plan_to_approval_locked(job):
    info = load_state()["jobs"].get(job) or {}
    if info.get("phase") not in ("intake", "planning"):
        return "moved"
    seq, header, _ = pm_job_report(job)
    if header.get("seq") != seq or header.get("type") != "done":
        return "given"
    problems = plan_problems(job, load_state())
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        if problems:
            code, _ = quietly(lambda a: give_job_locked(job, "plan", a, gated=False), (
                "Your plan cannot go to the user yet: %s. Fix plan.md (`$OKE job planned %s` checks it), then "
                "report done again." % ("; ".join(problems), job)))
            return "back" if code == 0 else "%s (%s)" % ("; ".join(problems), err.getvalue().strip())
        with locked():
            code = 0
            if info.get("phase") == "intake":
                code = job_locked(argparse.Namespace(action="phase", slug=job, phase="planning"))
            if code == 0:
                code = job_locked(argparse.Namespace(action="phase", slug=job, phase="awaiting_approval"))
        if code:
            return err.getvalue().strip() or "refused"
        now = load_state()["jobs"].get(job) or {}
        if not now.get("auto") or now.get("held"):
            return "approval"
        err.truncate(0)
        err.seek(0)
        code, _ = quietly(lambda a: give_job_locked(job, "execute", AUTO_APPROVED, gated=False), None)
    if code:
        return "auto_failed: %s" % (err.getvalue().strip().splitlines() or ["refused"])[-1]
    log_event("approved %s without asking (the user said not to ask for this job)" % job)
    return "auto"


# the execute assignment of a job the user said not to ask about: its plan was approved in advance
AUTO_APPROVED = "The user approved the plan: they said not to ask for this job."


def approval_line(info):
    """The line an execute assignment starts its Instruction with: who approved the plan."""
    if info.get("auto"):
        return AUTO_APPROVED
    if load_config().get("autonomy") == "full":
        return "OKe approved the plan without asking (autonomy full)."
    return "The user approved the plan."


def new_with_intake(args):
    """`job new --intake -`: the new job, its intake.md from stdin, and `job triage` on it, in one call."""
    text = stdin_text() if args.intake == "-" else args.intake
    if not re.search(r"^## User's words\s*$", text or "", re.M):
        return fail("the intake needs its `## User's words` section (the user's words, verbatim)")
    with locked():
        code, out = quietly(job_locked, args)
    if code:
        return code
    made = json.loads(out.strip().splitlines()[-1])
    again = "never `job new` again: job %s exists" % args.slug
    try:
        with io.open(os.path.join(made["job_dir"], "intake.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(text.rstrip("\n") + "\n")
    except (IOError, OSError) as e:
        return fail("job %s is made, but its intake.md could not be written (%s): write it, then run "
                    "`$OKE job triage %s`; %s" % (args.slug, e, args.slug, again))
    code, out = quietly(lambda a: cmd_triage(args.slug), None)
    if code:
        return fail("job %s and its intake.md are made, but its triage failed (above): once that is fixed, run "
                    "`$OKE job triage %s`; %s" % (args.slug, args.slug, again))
    made.update(json.loads(out.strip().splitlines()[-1]))
    print(json.dumps(made, ensure_ascii=False))
    return 0


def untracked_files(cwd, below=False):
    """The untracked files of a checkout that can be work (no caches, nothing config ignores), as
    paths from its top; with `below`, only those under `cwd`, as paths from `cwd`."""
    code, out = git_out(cwd, "status", "--porcelain", "-z", "--untracked-files=all")
    if code != 0:
        return []
    prefix = git_out(cwd, "rev-parse", "--show-prefix")[1] if below else ""
    ignore = load_config().get("merge_ignore_untracked") or []
    found = []
    for e in out.split("\0"):
        if e.startswith("?? ") and not byproduct(e, ignore) and e[3:].startswith(prefix):
            found.append(e[3:][len(prefix):])
    return found


def changed_files(cwd):
    """The files under `cwd` that differ from HEAD (changed, staged, deleted or untracked; no caches, nothing
    config ignores), as paths from `cwd`."""
    # not git_out: its strip would cut the first entry's leading status space
    p = run_timed(["git", "-C", cwd, "status", "--porcelain", "-z", "--untracked-files=all"],
                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if p.returncode != 0:
        return []
    prefix = git_out(cwd, "rev-parse", "--show-prefix")[1]
    ignore = load_config().get("merge_ignore_untracked") or []
    found, entries = [], p.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        if e[0] in "RC":
            i += 1  # a rename's or copy's source path follows
        if not byproduct(e, ignore) and e[3:].startswith(prefix):
            found.append(e[3:][len(prefix):])
    return found


def same_file_path(path):
    """A path as git names it: forward slashes, `.` and `..` resolved, no leading `./`."""
    norm = os.path.normpath(path.replace("\\", "/")).replace("\\", "/")
    return "" if norm == "." else norm


def review_prompt_parts(text):
    """(files, earlier findings) a PM's reviewer prompt names: its `Files:` line, and what follows
    `Earlier findings:`."""
    files, earlier = [], u""
    lines = (text or u"").splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"\s*Earlier findings\s*:\s*(.*)$", line, re.I)
        if m:
            earlier = u"\n".join([m.group(1)] + lines[i + 1:]).strip()
            break
        m = re.match(r"\s*Files\s*:\s*(.*)$", line, re.I)
        if m and not files:
            # a name with a space or a comma in backticks or double quotes; the others split at either
            for quoted, dquoted, bare in re.findall(r"`([^`]+)`|\"([^\"]+)\"|([^\s,`\"]+)", m.group(1)):
                f = (quoted or dquoted).strip() or bare.strip(u"',;")
                if f:
                    files.append(f)
    return files, earlier


def cmd_reviewer(args):
    """`job reviewer`: the PM's next review round. OKe writes the review assignment (header, the next seq,
    the diff to review, the new files, the earlier findings) and refuses a round past the job's limit."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    cwd = shown_path(job_cwd(info))  # the reviewer's commands run there: as the disk spells it
    if not cwd:
        return fail("job %s has no path yet" % args.slug)
    folder = os.path.join(oke_home(), "jobs", args.slug, args.slug + "-rv")
    round_ = review_round(args.slug)
    asked = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    told = (read_header(os.path.join(folder, "report.md")) or {}).get("seq")
    if not (round_ and str(asked) == str(round_) and str(told) != str(round_)):
        round_ += 1  # else this round's review never reported (its Agent call refused, or a retry): it again
    over = over_rounds(args.slug, info, load_config(), round_)
    if over:
        return fail(over)
    if args.prompt is not None:  # the PM's mod: the PM named the files and earlier findings in its prompt
        named, told_earlier = review_prompt_parts(stdin_text() if args.prompt == "-" else args.prompt)
        args.files = args.files or named
        if args.earlier is None and told_earlier:
            args.earlier = told_earlier
    files = [f.replace("\\", "/") for f in (args.files or [])]
    wt = info.get("worktree") or {}
    base = info.get("base") or "HEAD"
    others = []
    if info.get("direct"):
        if not files:
            return fail("job %s changes a folder outside git: name the files it changed (--files, or a "
                        "`Files: <file> <file>` line in the reviewer's prompt; a name with a space in backticks)" % args.slug)
        what = ["Read these files whole (the folder is not in git, so there is no diff):"] + \
            ["- %s" % f for f in files]
        new = []
    elif wt.get("path"):
        what = ["Review `git -C %s diff %s` (the job's own worktree, uncommitted work included)."
                % (shlex.quote(cwd), wt.get("start") or base)]
        new = untracked_files(native_path(cwd))
    else:
        if not files:
            return fail("job %s works in place: name the files it changed (--files, or a `Files: <file> <file>` "
                        "line in the reviewer's prompt; a name with a space in backticks), so the review sees only the job's change" % args.slug)
        what = ["Review `git -C %s diff HEAD -- %s` (the job works in place: only these files are its change)."
                % (shlex.quote(cwd), " ".join(shlex.quote(f) for f in files))]
        # --files and the listing are both paths from the job's folder (a subfolder of the checkout too)
        mine = set(same_file_path(f) for f in files)
        new = [f for f in untracked_files(native_path(cwd), below=True)
               if same_file_path(f) in mine or any(same_file_path(f).startswith(m + "/") for m in mine if m)]
        # a file the job changed and the PM did not name would go unreviewed, and done would still pass
        others = [f for f in changed_files(native_path(cwd))
                  if not (same_file_path(f) in mine or any(same_file_path(f).startswith(m + "/") for m in mine if m))]
    if new:
        what += ["New files (not in the diff: read each whole):"] + ["- %s" % f for f in new]
    if others:
        what += ["Other files changed in this folder, not named as the job's change (the user's own, or a "
                 "change the job made and nobody named). Look at each (`git -C %s status --short`, "
                 "`git -C %s diff HEAD -- <file>`): one the job changed is part of the review, and a "
                 "finding when the PM did not name it:" % (cwd, cwd)] + ["- %s" % f for f in others]
    earlier = (stdin_text() if args.earlier == "-" else args.earlier or "").strip()
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, "assignment.md")
    lines = [u"agent: %s-rv" % args.slug, u"role: reviewer", u"job: %s" % args.slug, u"seq: %d" % round_,
             u"cwd: %s" % cwd, u"base: %s" % base, u"---", u"## Instruction"] + what + [
        u"## Earlier findings", earlier or u"none"]
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    replace_file(path + ".tmp", path)
    shown = path.replace("\\", "/")
    with locked():  # the files the job changed: OKe's done report names them
        st = load_state()
        if args.slug in st["jobs"]:
            st["jobs"][args.slug]["review_files"] = files
            save_state(st)
    print(json.dumps({"job": args.slug, "assignment": shown, "seq": round_,
                      "limit": review_limit(info),
                      "prompt": "Review: %s" % shown, "other_changes": others}, ensure_ascii=False))
    return 0


# the user asked for a commit or a push: the PM has its work subagent commit after the review
# (a pull request too: \ucee4\ubc0b, \ud478\uc2dc, \ud478\uc26c, PR, \uae43\ud5c8\ube0c/\uae43\ud5d9/github\uc5d0 \uc62c\ub824)
COMMIT_WORDS = re.compile(u"\\b(?:commit|push)\\w*|\\bpull[ -]?requests?\\b|\\bPRs?\\b|\ucee4\ubc0b|\ud478\uc2dc|"
                          u"\ud478\uc26c|(?:\uae43\ud5c8\ube0c|\uae43\ud5d9|github)\\S*\\s*\uc62c\ub824", re.I)


# a commit word that asks for nothing: negated before it ("don't commit", "without pushing", 미커밋) or,
# in Korean, after it (커밋되지 않은, 커밋하지 마, 커밋 전), or a state, not a request ("committed", 커밋된)
COMMIT_NOT_BEFORE = re.compile(u"(?:\\b(?:not|no|don'?t|never|without|nor|isn'?t|aren'?t|wasn'?t|nothing to)"
                               u"(?:\\s+\\w+){0,2}\\s+|미\\s*)$", re.I)
COMMIT_NOT_AFTER = re.compile(u"^\\s*(?:되|됐|돼|된|됨|안|전|없이|하지|"
                              u"[은는]\\s*(?:하지|말|안))")


def asks_commit(text):
    """Do the words ask for a commit, a push or a pull request: a commit word that no negation or state reads
    (seen live: an orchestrator's re-plan said that an earlier job's change was not committed yet, and the job
    was left to its PM for a commit nobody asked for)?"""
    text = text or u""
    for m in COMMIT_WORDS.finditer(text):
        word = m.group(0).lower()
        if word in ("committed", "pushed"):
            continue
        if COMMIT_NOT_BEFORE.search(text[max(0, m.start() - 40):m.start()]):
            continue
        if re.search(u"[^\\x00-\\x7f]", word) and COMMIT_NOT_AFTER.match(text[m.end():m.end() + 12]):
            continue
        return True
    return False


def commit_asked(job, info):
    """Did the user ask for a commit or a push for `job`: in their words for it, or in an assignment of it?"""
    return bool(info.get("commit_asked") or asks_commit(users_words(os.path.join(oke_home(), "jobs", job))))


def section_or_none(text, name):
    found = (text_section(text, name) or u"").strip()
    return u"none" if not found or found.lower().strip("`*. ") == "none" else found


def where_changes(job, info):
    """(lines, why): where a finished job's changes are, as its done report names them: the folder, the
    branch, the files changed and whether they are committed; or (None, why) when OKe cannot say."""
    cwd = job_cwd(info)
    if not cwd:
        return None, "the job has no folder"
    native = native_path(cwd)
    code, branch = git_out(native, "rev-parse", "--abbrev-ref", "HEAD")
    if code:
        return None, "%s is no git checkout" % cwd
    wt = info.get("worktree") or {}
    if wt.get("path"):
        status = git_out(native, "status", "--short", keep_lead=True)[1]
        start = wt.get("start") or info.get("base") or "HEAD"
        commits = git_out(native, "log", "--oneline", "%s..HEAD" % start)[1]
    else:
        files = info.get("review_files")
        if not files:
            files, why = job_files(job, info)
            if files is None:
                return None, why
        status = git_out(native, "status", "--short", "--", *files, keep_lead=True)[1] if files else ""
        commits = ""
    status = "\n".join(l for l in status.splitlines() if not byproduct(l, load_config().get("merge_ignore_untracked")))
    if not status.strip() and not commits.strip():
        return None, "the job changed no file"
    lines = [u"- folder: %s" % shown_path(cwd), u"- branch: %s" % branch,
             u"- files changed:"] + [u"  %s" % l for l in status.splitlines() if l.strip()]
    if commits.strip():
        lines += [u"- commits on the branch (not pushed by OKe):"] + [u"  %s" % l for l in commits.splitlines()]
    lines.append(u"- committed: no, the job's changes are uncommitted" if status.strip() else
                 u"- committed: yes")
    return lines, None


def file_marks(native, files):
    """{file: the hash of its content, or "-" when it is gone} for `files`, paths from the folder `native`."""
    marks = {}
    for f in files:
        h = hashlib.sha1()
        try:
            with open(os.path.join(native, f), "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            marks[f] = h.hexdigest()
        except (IOError, OSError):
            marks[f] = "-"
    return marks


def workbase_refusal(job, info):
    """Why OKe records no folder for `job` as its work subagent starts, or None."""
    cwd = job_cwd(info)
    if not cwd or info.get("direct") or (info.get("worktree") or {}).get("path"):
        return "the job does not work in place"
    if (info.get("work_base") or {}).get("cwd") == cwd:
        return "recorded as its work started"
    job_dir = os.path.join(oke_home(), "jobs", job)
    if os.path.isfile(os.path.join(job_dir, job + "-w", "report.md")) or (
            os.path.isdir(job_dir) and any(re.search(r"-rv\d*$", n) for n in os.listdir(job_dir))):
        # it worked before (an older OKe, a hold): its own edits would count as from before it
        return "the job worked before OKe recorded its folder"
    return None


def cmd_workbase(args):
    """`job workbase`: the PM's mod, as a work subagent of the job starts. For a job that works in place,
    OKe records the folder's changed files as they are before the job's work (the first record stays; none
    for a job that worked already), so it can tell the job's files from the user's own later (`job_files`).
    The other jobs in place in the same checkout that work while it does are recorded with each one's record:
    their edits are in the same folder, also once they are finished."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    # the other jobs in place in the same checkout (read outside the lock: git takes long): from now on this
    # job's edits there are in their folder too, and theirs in this job's
    others = in_place_others(state, args.slug)
    with locked():
        state = load_state()
        marked = [base for base in ((state["jobs"].get(o) or {}).get("work_base") for o in others)
                  if base and args.slug not in (base.get("shared") or [])]
        for base in marked:
            base["shared"] = sorted(set(base.get("shared") or []) | {args.slug})
        if marked:
            save_state(state)
    why = workbase_refusal(args.slug, info)
    if why is None:
        cwd = job_cwd(info)
        native = native_path(cwd)
        files = file_marks(native, changed_files(native))  # read outside the lock: git and the files take long
        with locked():
            state = load_state()
            now = state["jobs"].get(args.slug)
            if now is None:
                return fail("unknown job: %s" % args.slug)
            why = workbase_refusal(args.slug, now) or (None if job_cwd(now) == cwd else "the job's folder changed")
            if why is None:
                now["work_base"] = {"cwd": cwd, "files": files}
                working = [o for o in others if (state["jobs"].get(o) or {}).get("phase") in ("working", "reviewing")]
                if working:  # their edits since are in the same folder
                    now["work_base"]["shared"] = working
                save_state(state)
    if why:
        print(json.dumps({"job": args.slug, "recorded": False, "why": why}))
        return 0
    print(json.dumps({"job": args.slug, "recorded": True}))
    return 0


def job_files(job, info):
    """(files, None): the files job `job` changed, as paths from its folder: in its own worktree every
    changed one, in place those git shows changed since its work started (`job workbase`) and not changed
    before it, or changed before it and changed again since; or (None, why) when OKe cannot tell: another open
    job works in place in the same checkout (or one worked there since its work started), no record from before
    the work, or a file changed before the work that is now as HEAD has it."""
    cwd = job_cwd(info)
    if not cwd or info.get("direct"):
        return None, "the job has no git folder"
    native = native_path(cwd)
    if (info.get("worktree") or {}).get("path"):
        return changed_files(native), None
    others = in_place_others(load_state(), job)
    if others:  # their edits since are in the same folder: OKe cannot tell whose a file is
        return None, "other open jobs work in place in %s too: %s" % (cwd, ", ".join(others))
    base = info.get("work_base") or {}
    if base.get("cwd") != cwd:
        return None, "OKe has no record of %s from before the job's work" % cwd
    if base.get("shared"):  # finished since, perhaps: their edits are still in the folder
        return None, "other jobs worked in place in %s too since the job's work started: %s" % (
            cwd, ", ".join(base["shared"]))
    now = changed_files(native)
    marks = file_marks(native, now)
    before = base.get("files") or {}
    again = sorted(f for f, mark in before.items() if marks.get(f, "clean") != mark)
    # a file changed before the work whose content changed since (its content then is known by its hash) is
    # the job's, as one with no change before it; one that is now as HEAD has it is not one git shows
    gone = [f for f in again if f not in marks]
    if gone:
        return None, ("files changed before the job's work are now as the last commit has them (the user's or "
                      "the job's doing): %s" % ", ".join(gone))
    return [f for f in now if f not in before or f in again], None


def carried_files(job, info):
    """The job's files (`job_files`) that held uncommitted changes from before its work started: their diff
    from HEAD holds those changes too."""
    files, _ = job_files(job, info)
    before = (info.get("work_base") or {}).get("files") or {}
    return sorted(f for f in files or [] if f in before)


def work_mark(job):
    """The hash of the job's work subagent's saved answer (`<job>-w/report.md`), or None when it has none."""
    try:
        with open(os.path.join(oke_home(), "jobs", job, job + "-w", "report.md"), "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()
    except (IOError, OSError):
        return None


SMALL_CHANGE_LINES = 20  # a small job that adds and removes more lines than this is reviewed after all


def small_outgrown(job, info):
    """Why a small job's change is more than a small one, so that its review runs after all, or None: it adds a
    file, or it adds and removes more than SMALL_CHANGE_LINES lines in its files (as `job_files` tells them;
    None when OKe cannot tell them, and the PM decides). Seen live: a new CLI planned small would have gone
    unreviewed, and its review found a real bug."""
    cwd = job_cwd(info)
    if not cwd or info.get("direct"):
        return None
    files, _ = job_files(job, info)
    if not files:
        return None
    native = native_path(cwd)
    wt = info.get("worktree") or {}
    base = (wt.get("start") or info.get("base") or "HEAD") if wt.get("path") else "HEAD"
    there = (info.get("work_base") or {}).get("files") or {}  # files changed before the work: not new by it
    untracked = git_out(native, "ls-files", "--others", "--exclude-standard", "--", *files)[1].splitlines()
    added = git_out(native, "diff", "--relative", "--name-only", "--diff-filter=A", base, "--", *files)[1]
    new = sorted(set(f.strip() for f in untracked + added.splitlines()
                     if f.strip() and there.get(f.strip(), "-") == "-"))
    if new:
        return "it adds a file (%s)" % ", ".join(new)
    lines = 0
    for row in git_out(native, "diff", "--relative", "--numstat", base, "--", *files)[1].splitlines():
        cols = row.split("\t")
        if len(cols) >= 3:
            lines += sum(int(c) if c.isdigit() else SMALL_CHANGE_LINES + 1 for c in cols[:2])
    for f in untracked:  # untracked before the work too: each line counts
        try:
            with io.open(os.path.join(native, f.strip()), encoding="utf-8", errors="replace") as fh:
                lines += sum(1 for _ in fh)
        except (IOError, OSError):
            pass
    if lines > SMALL_CHANGE_LINES:
        return "it changes %d lines (a small job changes at most %d)" % (lines, SMALL_CHANGE_LINES)
    return None


def unreviewed(job, info):
    """A job that is done with no review: one recorded as it went to work as a small job (not direct) whose
    plan has a Check command (the work subagent runs it), while that Check command is still the plan's, no
    review of it started and its change stays small (`small_outgrown`)."""
    return (bool(info.get("no_review")) and not info.get("direct")
            and list(check_spec(job)) == (info.get("no_review") or {}).get("check")
            and not latest_report(os.path.join(oke_home(), "jobs", job), r"-rv\d*$")
            and not os.path.isdir(os.path.join(oke_home(), "jobs", job, job + "-rv"))
            and small_outgrown(job, info) is None)


def small_work_problem(job, info):
    """Why a small job with no review is not done yet, or None: its work subagent answered `done` since the
    job went to work, with Check output that shows the command passing."""
    work = os.path.join(oke_home(), "jobs", job, job + "-w", "report.md")
    if (read_header(work) or {}).get("type") != "done":
        return "its work subagent's last answer is not done"
    if work_mark(job) == (info.get("no_review") or {}).get("work"):
        return "its work subagent has not answered since the job went to work"
    output = text_section(report_body(work), u"Check output") or u""
    if not output.strip():
        return "its work subagent's answer has no Check output"
    if not check_passed(output):
        return "its work subagent's Check output does not show the command passing (`exit code: 0`)"
    return None


# a Check output that shows a failure: the PM reads it (a failure the change did not cause is the PM's call)
CHECK_FAILED = re.compile(r"Traceback|^\s*(?:FAIL|ERROR)\b|\b[1-9]\d*\s+(?:failed|failures?|errors?)\b"
                          r"|\b(?:failures|errors)=[1-9]", re.I | re.M)


def check_passed(output):
    """Does a work subagent's Check output show the command passing: its last line `exit code: 0` (as
    worker.md asks), and no failure in it?"""
    lines = [l.strip().strip("`*") for l in (output or u"").splitlines() if l.strip()]
    return bool(lines) and re.match(r"exit code:\s*0$", lines[-1], re.I) is not None \
        and not CHECK_FAILED.search(output)


def code_done_refusal(job, state):
    """Why OKe leaves a job whose review (a small job: whose work subagent) just answered to its PM, or None:
    then OKe reports it done itself."""
    info = state["jobs"].get(job)
    if info is None or info.get("phase") not in ("working", "reviewing") or info.get("held"):
        return "job %s is not working" % job
    if info.get("direct"):
        return "a direct job: its PM finishes it"
    small = unreviewed(job, info)
    seq, header, _ = pm_job_report(job)
    if not (header.get("seq") == seq and header.get("type") == "waiting"
            and str(header.get("on") or "").startswith("work subagent" if small else "review subagent")):
        return "its PM's report does not wait on the %s" % ("work subagent" if small else "review")
    if commit_asked(job, info):
        return "the user asked for a commit or a push: the PM has it made"
    if peers_hold(state, job):
        return "other PMs still owe answers about it"
    work = os.path.join(oke_home(), "jobs", job, job + "-w", "report.md")
    if (read_header(work) or {}).get("type") != "done":
        return "its work subagent's last answer is not done"
    if no_change_answer(work):
        return "its work subagent says no change was needed: its PM reports that"
    if small:
        problem = small_work_problem(job, info)
        if problem:
            return problem
        return None if (info.get("worktree") or {}).get("path") else job_files(job, info)[1]
    return review_block(job)


def no_change_answer(work):
    """Does the work subagent's answer (its report.md) say the job needed no change (its Summary starts
    `no change needed`, as no-change.md has the PM ask for)?"""
    summary = (text_section(report_body(work), u"Summary") or u"").strip().lstrip("`*- ")
    return summary.lower().startswith(u"no change needed")


def cmd_reviewed(args):
    """`job reviewed`: the PM's mod, once a review subagent's answer is saved. A passing review of a job with
    nothing else to do (no commit asked, changes made, no peer answers owed): OKe writes the PM's `done`
    report itself, so the PM need not wake for it. Prints {"done": true|false, "why"}."""
    state = load_state()
    why = code_done_refusal(args.slug, state)
    where = None
    if why is None:
        where, why = where_changes(args.slug, state["jobs"][args.slug])
    if why:
        print(json.dumps({"job": args.slug, "done": False, "why": why}, ensure_ascii=False))
        return 0
    job_dir = os.path.join(oke_home(), "jobs", args.slug)
    small = unreviewed(args.slug, state["jobs"][args.slug])
    review = None if small else latest_report(job_dir, r"-rv\d*$")[1]
    rv = report_body(review) if review else u""
    work = report_body(os.path.join(job_dir, args.slug + "-w", "report.md"))
    findings = [l.strip() for l in (text_section(rv, u"Findings") or u"").splitlines()
                if re.search(r"\[(suggest|pre-existing)\]", l, re.I)]
    wiki = [l for l in (section_or_none(work, u"wiki").splitlines() + section_or_none(rv, u"wiki").splitlines())
            if l.strip() and l.strip().lower() != "none"]
    seq = pm_job_report(args.slug)[0]
    if small:
        said = [u"Review: none, a small job (OKe wrote this report from the work subagent's answer.)",
                u"## Check output", section_or_none(work, u"Check output"),
                u"## Acceptance criteria", u"not graded: a small job has no review"]
    else:
        said = [u"Review: passed in round %s. %s (OKe wrote this report from the work and review answers.)" % (
                    (read_header(review) or {}).get("seq"), section_or_none(rv, u"Summary")),
                u"## Check output", section_or_none(rv, u"Check command"),
                u"## Acceptance criteria", section_or_none(rv, u"Acceptance criteria")]
    lines = [u"type: done", u"seq: %d" % seq, u"---", u"## Summary",
             section_or_none(work, u"Summary")] + said + [
             u"## Findings", u"\n".join(findings) or u"none",
             u"## Where the changes are"] + where + [
             u"## Questions", u"none",
             u"## Learned", section_or_none(work, u"Learned"),
             u"## Learned (shared)", u"none",
             u"## wiki", u"\n".join(wiki) or u"none"]
    report = os.path.join(pm_job_dir(args.slug), "report.md")

    def answered():
        now, header, _ = pm_job_report(args.slug)
        return now != seq or header.get("type") != "waiting"
    with io.open(report + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    if answered():  # the PM wrote its own report meanwhile: that one stays
        os.remove(report + ".tmp")
        print(json.dumps({"job": args.slug, "done": False, "why": "its PM reported meanwhile"}))
        return 0
    replace_file(report + ".tmp", report)
    log_event("reported %s done for its PM (%s)" % (args.slug, "a small job" if small else "the review passed"))
    print(json.dumps({"job": args.slug, "done": True, "report": report.replace("\\", "/")}, ensure_ascii=False))
    return 0


def auto_review_refusal(job, state):
    """Why OKe leaves the review of `job` to its PM as its work subagent answers, or None: then OKe starts the
    review itself (`job autoreview`). The job needs its review: it works, not direct, not a small job with a
    Check command, its PM waits on the work subagent, whose answer is `done` (with Check output when the plan
    has a Check command), and its last review did not pass (a work answer after a passing review is the
    answer to a commit)."""
    info = state["jobs"].get(job)
    if info is None or info.get("phase") not in ("working", "reviewing") or info.get("held"):
        return "job %s is not working" % job
    if info.get("direct"):
        return "a direct job: its PM names the files to review"
    if unreviewed(job, info):
        return "a small job with a Check command: no review"
    seq, header, _ = pm_job_report(job)
    if not (header.get("seq") == seq and header.get("type") == "waiting"
            and str(header.get("on") or "").startswith("work subagent")):
        return "its PM's report does not wait on the work subagent"
    work = os.path.join(oke_home(), "jobs", job, job + "-w", "report.md")
    if (read_header(work) or {}).get("type") != "done":
        return "its work subagent's last answer is not done"
    if no_change_answer(work):
        return "its work subagent says no change was needed: its PM has that checked"
    if check_spec(job)[0] == "command" and not (text_section(report_body(work), u"Check output") or u"").strip():
        return "its work subagent's answer has no Check output"
    rv = latest_report(os.path.join(oke_home(), "jobs", job), r"-rv\d*$")
    if rv and review_block(job, content=False) is None:
        return "its last review passed: the work answer is for its PM (a commit)"
    return None


def earlier_findings(job):
    """The `Earlier findings:` of the job's next review round: the earlier rounds' own, the last review's
    findings and failed criteria, and the work subagent's answer to them; empty before the first review."""
    job_dir = os.path.join(oke_home(), "jobs", job)
    rv = latest_report(job_dir, r"-rv\d*$")
    if not rv:
        return u""
    folder = os.path.dirname(rv[1])
    before = section_or_none(report_body(os.path.join(folder, "assignment.md")), u"Earlier findings")
    body = report_body(rv[1])
    found = [l.strip() for l in (text_section(body, u"Findings") or u"").splitlines()
             if l.strip() and l.strip().lower() != u"none"]
    found += [l.strip() for l in (text_section(body, u"Acceptance criteria") or u"").splitlines()
              if re.search(r"\b(PARTIAL|MISSING)\b", l)]
    answer = section_or_none(report_body(os.path.join(job_dir, job + "-w", "report.md")), u"Summary")
    parts = [] if before == u"none" else [before]
    parts += [u"Round %s:" % (read_header(rv[1]) or {}).get("seq")] + (found or [u"none"])
    parts += [u"The work subagent's answer to them:", answer]
    return u"\n".join(parts)


def cmd_autoreview(args):
    """`job autoreview`: the PM's mod, once a work subagent's `done` is saved. For a job that needs its review,
    OKe writes the next review round as the PM's `Review job <job>.` call would (the files git shows the job
    changed, the earlier findings; the round limit holds) and records the files it sees. Prints {"review":
    true, "prompt", "seq", "files"} (the mod starts the review subagent with that prompt), else {"review":
    false, "why"}: the work answer then goes to the PM as before."""
    job = args.slug

    def no(why):
        print(json.dumps({"job": job, "review": False, "why": why}, ensure_ascii=False))
        return 0
    state = load_state()
    why = auto_review_refusal(job, state)
    if why:
        return no(why)
    info = state["jobs"][job]
    files, why = job_files(job, info)
    if files is None:
        return no(why)
    native = native_path(job_cwd(info))
    wt = info.get("worktree") or {}
    committed = wt.get("path") and git_out(native, "log", "--oneline", "%s..HEAD" % (
        wt.get("start") or info.get("base") or "HEAD"))[1].strip()
    if not files and not committed:
        return no("the job changed no file: its PM decides (nothing needed changing?)")
    text = u"Review job %s." % job
    if not wt.get("path"):
        text += u"\nFiles: %s" % u" ".join(u"`%s`" % f for f in files)
        carried = [f for f in files if f in ((info.get("work_base") or {}).get("files") or {})]
        if carried:
            text += (u"\nThese files held uncommitted changes from before this job's work, from earlier work: %s. "
                     u"Their diff from HEAD holds those too: review what this job changed (its work subagent's "
                     u"answer, %s, says what)." % (u" ".join(u"`%s`" % f for f in carried), os.path.join(
                         oke_home(), "jobs", job, job + "-w", "report.md").replace("\\", "/")))
    words = users_words(os.path.join(oke_home(), "jobs", job))
    language = user_language(words)
    if language:
        text += u"\nWrite your answer's prose in %s, the language of the user's words." % language
    elif words:
        text += u"\nWrite your answer's prose in the language of the user's words: %s" % (
            words if len(words) <= 200 else words[:200] + u"...")
    earlier = earlier_findings(job)
    if earlier:
        text += u"\nEarlier findings:\n%s" % earlier
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        # the files as OKe found them, never read back from the prompt (a name may hold a space)
        code = cmd_reviewer(argparse.Namespace(slug=job, files=None if wt.get("path") else files,
                                               earlier=earlier or None, prompt=None))
    if code:
        return no(err.getvalue().strip() or "the review assignment could not be written")
    written = json.loads(out.getvalue().strip().splitlines()[-1])
    _, why = record_review_tree(job)
    if why:
        return no(why)
    # seen live: an answer that began at `verdict:` was no report OKe could read
    text += (u"\nYour answer is your report: its first three lines are exactly `type: done`, `seq: %d` and "
             u"`---`, then `verdict: pass` or `verdict: changes` and the sections (agents/reviewer.md step 5)."
             % written["seq"])
    print(json.dumps({"job": job, "review": True, "seq": written["seq"], "files": files,
                      "prompt": u"%s\n\n%s" % (written["prompt"], text)}, ensure_ascii=False))
    return 0


LEARN_PROMPT = (u"Learn from job {job}. Read {root}/skills/pm/references/wiki.md and do what it says: from the "
                u"job's reports (its folder {home}/jobs/{job}/, or {home}/archive/{job}-<time>/ once it was "
                u"archived), their Learned and the pages they marked wrong, change your wiki only with $OKE wiki "
                u"... --job {job}. Write no other file except page drafts under {home}/tmp/. Answer with one line "
                u"per change, or none. ($OKE is `python3 \"{root}/bin/oke.py\"`.)")


def learned_something(job_dir):
    """Does a report of the job (its PM's, its work subagent's, its reviews') hold a Learned or Learned (shared)
    line, or a wiki page it marked wrong? Else the learning fork has nothing to do."""
    for path in glob.glob(os.path.join(glob.escape(job_dir), "*", "report.md")):
        body = report_body(path)
        for name in (u"Learned", u"Learned (shared)"):
            if section_or_none(body, name) != u"none":
                return True
        if any(re.search(r":\s*wrong\b", l, re.I) for l in (text_section(body, u"wiki") or u"").splitlines()):
            return True
    return False


def cmd_learn(args):
    """`job learn`: the PM's mod, once a job's `done` report is written. Prints {"learn": true, "prompt"} once per
    job when the job is finished and learned something (the mod starts the PM's learning fork with that
    prompt), else {"learn": false, "why"}."""
    job = args.slug

    def say(learn, why=None, prompt=None):
        out = {"job": job, "learn": learn}
        out.update({"why": why} if why else {"prompt": prompt})
        print(json.dumps(out, ensure_ascii=False))
        return 0
    with locked():
        state = load_state()
        info = state["jobs"].get(job)
        job_dir = os.path.join(oke_home(), "jobs", job)
        if info is None:
            info = archived_job(job)
            job_dir = archived_dir(job)  # its own archive, never another job's whose name starts so
            if info is None or job_dir is None:
                return say(False, "no job %s" % job)
        if info.get("learned"):
            return say(False, "its learning fork already started")
        header = read_header(os.path.join(job_dir, "pm", "report.md")) or {}
        # a done report while it works counts once its review passed (a small job: its work answered done)
        finished = header.get("type") == "done" and (
            is_answer(info) or info.get("phase") == "done"
            or (info.get("phase") in ("working", "reviewing") and job in state["jobs"]
                and review_block(job, content=False) is None))
        if not finished:
            return say(False, "job %s is not finished" % job)
        if not learned_something(job_dir):
            return say(False, "its reports learned nothing")
        if job in state["jobs"]:
            state["jobs"][job]["learned"] = True
            save_state(state)
    return say(True, prompt=LEARN_PROMPT.format(job=job, root=plugin_root().replace("\\", "/"),
                                                home=oke_home().replace("\\", "/")))

JOB_COMMANDS.update(give=cmd_give, approve=cmd_approve, finish=cmd_finish, waiting=cmd_waiting,
                    planned=cmd_planned, reviewer=cmd_reviewer, reviewed=cmd_reviewed,
                    learn=cmd_learn, workbase=cmd_workbase, autoreview=cmd_autoreview)

def latest_report(job_dir, pattern):
    """(mtime, path) of the newest report.md in the job's folders matching pattern."""
    found = []
    for name in os.listdir(job_dir):
        path = os.path.join(job_dir, name, "report.md")
        if re.search(pattern, name) and os.path.isfile(path):
            found.append((os.path.getmtime(path), path))
    return max(found) if found else None


def tree_fingerprint(folder):
    """(hash, None) of the files of the checkout `folder` is in, as they are now: each tracked or
    untracked file by its content, ignored files and untracked byproducts (`byproduct`: caches a
    check leaves) left out; else (None, why). A commit leaves it as it was: the files are the same.
    Read without git's optional locks: the real index is never written."""
    code, top = git_out(folder, "rev-parse", "--show-toplevel")
    if code != 0 or not top:
        return None, "%s is no git checkout" % folder.replace("\\", "/")

    def git(*argv, **kw):
        p = run_timed(["git", "--no-optional-locks", "-C", top] + list(argv), stdout=subprocess.PIPE,
                      stderr=subprocess.PIPE, **kw)
        if p.returncode != 0:
            raise OSError("git %s in %s failed: %s" % (argv[0], top, p.stderr.decode("utf-8", "replace").strip()[:300]))
        return p.stdout.decode("utf-8", "replace")
    try:
        # the index's blob of each tracked file; the files status names differ from it, or are untracked
        files = {}
        for e in git("ls-files", "-z", "-s").split("\0"):
            if "\t" in e:
                files[e.split("\t", 1)[1]] = e.split()[1]
        ignore = load_config().get("merge_ignore_untracked") or []
        changed = []
        for e in git("status", "--porcelain", "-z", "--untracked-files=all", "--no-renames").split("\0"):
            if len(e) > 3 and not byproduct(e, ignore):
                files.pop(e[3:], None)
                if os.path.isfile(os.path.join(top, e[3:])):
                    changed.append(e[3:])
        blobs = git("hash-object", "--stdin-paths", input="\n".join(changed).encode("utf-8")).split() if changed else []
        files.update(zip(changed, blobs))
    except OSError as e:
        return None, str(e)
    text = "\n".join("%s %s" % kv for kv in sorted(files.items()))
    return hashlib.sha1(text.encode("utf-8")).hexdigest(), None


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
        # a round keeps the files it first saw: a second call (a review started again, or after the
        # review passed) must not take in an edit made since; a new round needs a new assignment
        trees = now.setdefault("review_trees", {})
        if key in trees:
            tree = trees[key]
        else:
            trees[key] = tree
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
    info = load_state()["jobs"].get(job) or {}
    if not review and unreviewed(job, info):
        # a small job: its work subagent ran the Check command, and no review runs
        problem = small_work_problem(job, info)
        return None if problem is None else (
            "job %s is a small job with no review: done comes after its work subagent's done, and %s"
            % (job, problem))
    if not review:
        # seen live: a PM reviewed with a prompt of its own and wrote its verdict elsewhere
        grown = small_outgrown(job, info) if info.get("no_review") else None
        return ("job %s has no review report%s: done comes after a passing review, in %s/%s-rv/report.md "
                "(the PM calls oke:reviewer with `Review job %s.`)" % (
                    job, " (a small job whose change outgrew one: %s)" % grown if grown else "",
                    job_dir.replace("\\", "/"), job, job))
    if review_verdict(review[1]) != "pass":
        return "the last review of job %s did not pass: %s" % (job, review[1].replace("\\", "/"))
    if check_spec(job)[0] == "none" and graded_block(job, review[1]):
        return graded_block(job, review[1])
    info = load_state()["jobs"].get(job) or {}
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
        return ("job %s: the files in %s changed after the review (%s): ask for a new review"
                % (job, folder.replace("\\", "/"), key))
    return None


def checkout_top(info):
    """The top folder of the checkout a git job's path is in (normalized), else its path."""
    code, top = git_out(native_path(info["path"]), "rev-parse", "--show-toplevel")
    return normalize_path(top if code == 0 and top else info["path"])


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
    if m.group(1) == "pass" and important_findings(body):
        return "changes"  # an [important] finding must be fixed: a [suggest] or [pre-existing] one may stay
    return "pass" if m.group(1) == "pass" else "changes"


# a finding line under `## Findings`: `[important]`, `[suggest]` or `[pre-existing]` first, after a
# list mark and bold or backticks, or after the place it names (`- a.py:12 [important] ...`)
FINDING_LINE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?[*_`]*(?:[^\s\[\]]*[.:/][^\s\[\]]*\s+[*_`]*)?"
                          r"\[(important|suggest|pre-existing)\]", re.I)


def important_findings(body):
    """The `[important]` lines of a review body's `## Findings` section, its subsections (`### a.py`)
    included."""
    out, level = [], None  # level: the Findings heading's, while inside it
    for line in body:
        h = re.match(r"^\s*(#+)\s", line)
        if h:
            if level is not None and len(h.group(1)) > level:
                continue  # a subsection of Findings
            found = re.match(r"^\s*#+\s*Findings(?![\w-])", line, re.I)
            level = len(h.group(1)) if found else None
            continue
        m = FINDING_LINE.match(line) if level is not None else None
        if m and m.group(1).lower() == "important":
            out.append(line.strip())
    return out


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


def git_out(cwd, *args, **kw):
    """(exit code, stdout) of one git command: stripped, or with `keep_lead` only its trailing space cut (a
    status line's first column may be a space)."""
    p = run_timed(["git", "-C", cwd] + list(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = p.stdout.decode("utf-8", "replace")
    return p.returncode, (out.rstrip() if kw.get("keep_lead") else out.strip())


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


# Phases that pass a user gate may only be entered from the phase before that gate
# (or stay). Not proof of a user's approval, but a PM or an orchestrator slip cannot
# skip the approval step. Phases not listed here are free.
# Job sizes, which the PM decides while planning: how deep it plans and how much the review reads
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
                          u"오타|이름\\s*(?:을|만)?\\s*바꿔|이름\\s*변경|한\\s*줄", re.I)
LARGE_WORDS = 200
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
AUTO_ASKED = re.compile(
    u"묻지\\s*말고|물어보지\\s*말고|확인\\s*없이\\s*(?:바로\\s*)?(?:진행|해|고쳐|처리)|승인\\s*없이\\s*(?:바로\\s*)?진행|"
    # "자동 승인" only as an instruction of its own: "자동 승인해주는 버튼" asks for a feature
    u"자동\\s*승인으로\\s*(?:진행|해|가|처리)|(?:^|[,;]\\s*)자동\\s*승인\\s*[.!]?\\s*$|"
    # a quoted phrase is a label in the program ("a 'don't ask me again' checkbox")
    u"\\bno need to ask\\b|(?<![\"'\u201c\u2018])\\bdon[\u2019']?t ask me\\b|\\bdo not ask me\\b|"
    u"\\bwithout asking me\\b|"
    # "auto-approve" only as an instruction about this work: "PRs auto-approve" asks for a feature
    u"\\bauto[- ]?approve (?:the|this|my) (?:plans?|jobs?)\\b|(?:^|[,;]\\s*)auto[- ]?approve\\s*[.!]?\\s*$",
    re.I | re.M)
# interview.json reasons for an interview `job triage` skipped
TRIAGE_SKIPS = ("anchored", "small", "auto_asked")


def size_hint(words):
    """(small | normal | large, why) from the user's words alone: an escape prefix (quick:, just:, ...),
    large signals or more than LARGE_WORDS words, small signals (a typo, a rename, one line), else normal."""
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
    # few words are no small change (seen live: "a simple CLI" in a short request was a new file and interface)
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
    auto = bool(AUTO_ASKED.search(words))
    return {"size_hint": hint, "why": why, "anchors": anchors,
            # an interview whenever the words name nothing concrete, whatever their size, unless
            # they said not to ask: then nobody is there to answer, and the PM plans from the words
            "interview": not anchors and not auto,
            "auto_asked": auto}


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
        phrase = AUTO_ASKED.search(words)
        if phrase and not user_said_it(state, phrase.group(0), words):
            # the intake says it, the user's own latest prompts do not: OKe asks as usual
            out.update(auto_asked=False, interview=not out["anchors"],
                       note="`%s` is not in the user's own latest prompts: the user is asked as usual"
                       % phrase.group(0))
        state["jobs"][job].update(size_hint=out["size_hint"], anchors=[a["kind"] for a in out["anchors"]],
                                  auto_asked=out["auto_asked"])
        save_state(state)
    data = read_json(interview_path(job), None)
    asked = isinstance(data, dict) and data.get("rounds")
    if not out["interview"] and not asked:
        write_json_atomic(interview_path(job), {"rounds": [], "done": True,
                                                "reason": "anchored" if out["anchors"] else "auto_asked"})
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
        if is_answer(info) and args.phase in ("awaiting_approval", "working", "reviewing"):
            # an answer has no plan or work (an older research job that already works goes on as it was)
            allowed = tuple(p for p in allowed or PHASES if p not in GATE_PHASES)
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
        if args.phase == "done" and not is_answer(info) and review_block(args.slug):
            # done tells the user the work is ready: seen live, a PM reported a job done that nobody reviewed
            return fail(review_block(args.slug))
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
            # a small job with a Check command has no review: decided by the plan as approved (its size and
            # its Check command, which must stay the same), never by a size or a Check command written later.
            # Its work subagent's answer from before does not count
            if not is_answer(info) and not info.get("direct") and info.get("size") == "small" \
                    and plan_size(args.slug) == "small" and check_spec(args.slug)[0] == "command":
                info["no_review"] = {"work": work_mark(args.slug), "check": list(check_spec(args.slug))}
            else:
                info.pop("no_review", None)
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
                          "limit": review_limit(info)}))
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
        if args.size == "small" and info.get("size") != "small" and info.get("approved"):
            return fail("job %s was approved as a %s job: it stays one that its review checks (a job that grows "
                        "is `normal` or `large`)" % (args.slug, info.get("size") or "normal"))
        info["size"] = args.size
        if args.size != "small":
            info.pop("no_review", None)  # bigger than planned: it is reviewed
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
            # written while held (a subagent the hold stopped failed): stale,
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


def drop_mail_out(job, key):
    """After `job cancel` or `job hold` closed the job: drop its queued mail, outside the state lock
    (the delivery lock can be slow)."""
    print(json.dumps({"job": job, "dropped_messages": drop_job_mail(job, key) if key else 0}))
    return 0


HOLD_NOTICE = ("Job %s is on hold: the user put it on hold. Stop working on it, start none of its "
               "agents, leave its worktree, and write no report for it until a message says it is back.")


def drop_job_mail(job, key, also=None, only=None):
    """Move the queued messages about `job` out of its PM's inbox, so the PM never acts on a
    closed job (OMC deletes a finished team's mailboxes). `only`: just the messages that start so."""
    mark = (only,) if only else ("Job %s:" % job,) + ((also,) if also else ())
    dropped = 0
    lock = "deliver-" + key
    held = False
    for _ in range(50):
        held = try_lock(lock)
        if held:
            break
        time.sleep(0.1)
    # still held (a PM's start holds it through its dialogs): drop them all the same. What a delivery or
    # the start took already goes in anyway (it finds its file moved and counts it delivered); the rest
    # would come later, for a job that is closed
    try:
        for path, text in inbox_messages(key):
            if text.split(": ", 1)[-1].startswith(mark):
                done = os.path.join(inbox_dir(key), "read")
                os.makedirs(done, exist_ok=True)
                try:
                    os.replace(path, os.path.join(done, os.path.basename(path)))
                    dropped += 1
                except OSError:
                    pass  # delivered a moment ago
    finally:
        if held:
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
        info, _ = wiki_job(state, args.job)
        if info is None:
            return fail("unknown job: %s" % args.job)
        label = args.job
    name = args.wiki or (info or {}).get("pm")
    if not name:
        return fail("name the wiki: --wiki <pm> or --wiki shared (or --job <job> for the job's PM's wiki)")
    shared = name == "shared"
    if not shared and name not in state["pms"]:
        return fail("no PM %s (a wiki is `shared` or a PM's name)" % name)
    where = shared_wiki() if shared else wiki_dir(name)
    try:
        if args.action == "read":
            out = wiki.read(where, args.page)
            text = out.pop("text")
            print(json.dumps(out))
            if text:
                sys.stdout.write(text if text.endswith("\n") else text + "\n")
            return 0
        text = None
        if args.action == "write":
            with io.open(args.source, encoding="utf-8-sig") as f:
                text = f.read()
        elif args.action == "patch":
            text = args.new
        elif args.action == "memory" and args.op != "remove":
            text = args.text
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


# the assignment kinds a job takes: a new job's first (seq 1, not sent yet), then by phase (None: no `kind:` line)
SEND_KINDS = {
    "new": (None, "plan", "curate"),
    "intake": (),
    "planning": (None, "plan", "research", "curate", "answer", "cancel"),
    "awaiting_approval": (None, "plan", "research", "curate", "answer", "cancel"),
    "working": (None, "execute", "research", "curate", "answer", "cancel"),
    "reviewing": (None, "execute", "research", "curate", "answer", "cancel"),
}


def send_kinds(phase, seq, sent_seq):
    """The assignment kinds a job's message carries at `seq` in `phase` (None: any)."""
    return SEND_KINDS.get("new" if seq == 1 and phase != "intake" and sent_seq != 1 else phase)


def sender_name(state, session=None):
    """Who sends mail from here: the OKe agent of this Claude session (`session`, which the mod passes for its
    own runs, else the session this command runs in), else of this runtime place; the orchestrator also when
    herdr knows no session for its pane (a clean config), as `job give` takes it; `user` outside any place.
    A place OKe does not know is not proof of the user: `unverified (pane <id>)`, never `user`."""
    sid = session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if sid:
        for r in records(state):
            if r[3].get("session") == sid or r[3].get("pane") == "session:" + sid:
                return r[1]
    pane = runtime().whoami()
    if not pane:
        return "user"
    try:
        me, _ = whoami(state, pane, sid)
        if me is None and caller_is_orchestrator(state, save=False):
            me = records(state)[0]
    except HerdrError:
        me = None
    return me[1] if me else "unverified (pane %s)" % pane


def cmd_send(args):
    text = " ".join(" ".join(args.text).split())
    if not text:
        return fail("empty message")
    if text.startswith("/"):
        return fail("a message must not start with '/': Git Bash rewrites it into a Windows path")
    state = load_state()
    found = find_target(state, args.agent)
    if found is None and getattr(args, "unstarted", False) and never_started(state, args.agent):
        found = ("pm", args.agent, args.agent, {})  # a job given to a PM before it starts: its first prompt
    if found is None:
        return fail(never_started(state, args.agent) or "unknown agent: %s" % args.agent)
    if found[0] == "orchestrator":
        return fail("the orchestrator has no inbox: a PM reports to it instead")
    sender = sender_name(state, getattr(args, "session", None))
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
            phase = current["jobs"][args.job].get("phase")
            kinds = send_kinds(phase, seq, current["jobs"][args.job].get("sent_seq"))
            if kinds is not None and assignment_kind(args.job) not in kinds:
                return fail("job %s (phase %s, seq %d) takes %s, not `kind: %s`: %s" % (
                    args.job, phase, seq, " or ".join("`kind: %s`" % k for k in kinds if k) or "no assignment",
                    assignment_kind(args.job), "rewrite its assignment, then send" if kinds
                    else "run `$OKE job phase %s planning` first" % args.job))
            if current["jobs"][args.job].get("sent_seq") != seq:
                current["jobs"][args.job].pop("warned", None)  # a nudge keeps the count
            current["jobs"][args.job]["sent_seq"] = seq
            if not getattr(args, "handoff", False) and asks_commit(text.replace(args.job, "")):
                # a commit or a push asked for in a message: the PM, not OKe, finishes the job
                # (`job give`'s own hand-off says so in the assignment it writes)
                current["jobs"][args.job]["commit_asked"] = True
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
        return with_files(text) if took == "ask_caller" else True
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


REREAD = re.compile(r"Re-read (\S+assignment\.md)\.?")


def with_files(text):
    """Delivered mail with the files it names: each job assignment it says to re-read, and for a
    `kind: plan` its intake and the job's path, so the PM need not read them first. Only while the whole
    text stays one delivery."""
    home = os.path.realpath(oke_home())
    parts, state = [], None
    for path in sorted(set(REREAD.findall(text))):
        native = native_path(path)
        if not os.path.realpath(native).startswith(home.rstrip(os.sep) + os.sep) or not os.path.isfile(native):
            continue
        try:
            with io.open(native, encoding="utf-8-sig") as f:
                body = f.read().strip()
        except (IOError, OSError, ValueError):
            continue
        parts.append(u"--- %s ---\n%s" % (path, body))
        job = (read_header(native) or {}).get("job")
        if re.search(r"^kind:\s*plan\b", body, re.M) and job \
                and not re.search(r"Job %s: [^\n|]*? Its path: " % re.escape(job), text):
            intake = os.path.join(oke_home(), "jobs", job, "intake.md")
            try:  # the mail is taken already: a file it cannot read stays out, the mail goes as it is
                with io.open(intake, encoding="utf-8-sig") as f:
                    parts.append(u"--- %s ---\n%s" % (intake.replace("\\", "/"), f.read().strip()))
            except (IOError, OSError, ValueError):
                pass
            state = state or load_state()
            info = state["jobs"].get(job) or {}
            parts.append(u"--- job %s in `$OKE status` ---\npath: %s\ndirect: %s\nsize_hint: %s" % (
                job, info.get("path") or "none", bool(info.get("direct")), info.get("size_hint") or "none"))
    if not parts:
        return text
    full = text + u"\n\nThe files these messages name, as they are now:\n\n" + u"\n\n".join(parts)
    return full if len(full) <= MAIL_CHARS else text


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
        text = with_files("OKe inbox: " + " | ".join(t for _, t in msgs))  # built before the mail is read
        mark_read(args.agent, msgs)  # clears the flag when nothing is left
        print(json.dumps({"text": text,
                          "names": [os.path.basename(p) for p, _ in msgs]}, ensure_ascii=False))
        return 0
    finally:
        unlock(lock)


# ---------------------------------------------------------------- pending

# an assignment written (an approval or an answer acted on) but not sent yet comes before anything else:
# the user's answer is never pushed back by other jobs' reports
PENDING_RANKS = {"unsent": -1, "unassigned": -1, "split": 0, "report_done": 0, "answer": 0, "stalled": 0,
                 "silent": 1,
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
    elif rtype == "waiting" and (stalled_on(name, job) or {}).get("ended_ago", -1) >= STALL_PENDING:
        # its PM waits on a subagent that ended: the mod and the wait told it, and it still waits
        kind, since, mark = "stalled", mtime, "%s:%s" % (seq, stalled_on(name, job)["id"])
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
    if kind == "report_done" and phase in ("intake", "planning") and job.get("seen") != seen_mark(report):
        return None  # a plan report the wait has not looked at yet: it moves it on (or back to the PM)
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
                        "was never given: `$OKE job give %s execute`" % (name, name))
    if kind == "report_done" and phase in ("working", "reviewing") and not is_answer(job) and review_block(name):
        # seen live: a PM reported a small job done with no review; the orchestrator, with nothing
        # to do, tried to commit it itself
        item["text"] = ("PM %s reported job %s done, but %s. Never commit it yourself. Give the PM "
                        "`kind: answer`: \"Have it reviewed (the reviewer, or the review subagent for a small "
                        "job), then report done again.\"" % (job.get("pm"), name, review_block(name)))
    if kind == "report_done" and phase in ("intake", "planning") and not is_answer(job):
        # the wait moves a plan report to awaiting_approval (or back to the PM): this one it could not
        item["text"] = ("PM %s reported the plan of job %s, and OKe could not move it to awaiting_approval: run "
                        "`$OKE job phase %s awaiting_approval` (set `planning` first if it is in intake) and tell "
                        "the user what it refuses" % (job.get("pm"), name, name))
    if kind == "stalled":
        item["text"] = ("PM %s waits on a subagent of job %s that has ended, and was told so: give the PM "
                        "`kind: answer`: \"%s\" (no question to the user)"
                        % (job.get("pm"), name, stalled_text(name)))
    if kind == "answer":
        item["text"] = ("job %s is answered: nothing changes. Tell the user the report's Summary, then "
                        "`job finish %s`" % (name, name))
    if kind == "split":
        item["text"] = "PM %s split job %s: new job %s (%s)" % (job.get("pm"), job["split_from"], name,
                                                                job.get("path"))
        item.update(pm_fields(job.get("pm"), name))  # for the new job's PM assignment header
    return item


REPORT_CHARS = 4000  # of a PM report the orchestrator's prompt carries


def cmd_pending(args):
    """The user queue, computed from state and files, so compaction loses nothing."""
    state = load_state()
    items = [i for i in (pending_item(n, j) for n, j in state["jobs"].items()) if i]
    items.sort(key=lambda i: (i["rank"], i["since"], i["job"]))
    for i in items:
        i["pm_job_dir"] = pm_job_dir(i["job"]).replace("\\", "/")
        if getattr(args, "full", False):  # the mod's prompt: what the orchestrator would read next
            if i["kind"] == "plan":
                try:
                    i["brief"] = job_brief(i["job"])
                except StateError:
                    pass
            elif i["kind"] in ("report_done", "answer", "question", "blocked", "failed"):
                body = report_body(os.path.join(pm_job_dir(i["job"]), "report.md")).strip()
                i["report"] = body if len(body) <= REPORT_CHARS else body[:REPORT_CHARS] + "\n... (cut: read %s)" % (
                    os.path.join(i["pm_job_dir"], "report.md"))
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
    new.add_argument("--intake", help="the job's intake.md (- reads it from stdin): written, then `job triage` "
                     "runs on it")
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
    jsub = job_sub.add_parser("subagent", help="the mod: a PM's work or review subagent of the job started (or ended)")
    jsub.add_argument("slug")
    jsub.add_argument("id")
    jsub.add_argument("--type", choices=SUBAGENT_TYPES)
    jsub.add_argument("--target", help="a reviewer's assignment.md")
    jsub.add_argument("--ended", action="store_true")
    job_sub.add_parser("cancel", help="the user gave the job up: close it and drop its mail").add_argument("slug")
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

    jg = job_sub.add_parser("give", help="the orchestrator hands one step of a job to its PM: the phase, the "
                            "PM's assignment with the next seq, the PM running, the message")
    jg.add_argument("slug")
    jg.add_argument("kind", choices=GIVE_KINDS)
    jg.add_argument("--text", help="the instruction's details (an answer's text); - reads them from stdin")
    jap = job_sub.add_parser("approve", help="the user pressed Approve in the orchestrator's panel (mod)")
    jap.add_argument("slug")
    jap.add_argument("--pane", required=True)
    jap.add_argument("--session")
    jap.add_argument("--seen", help="the `sum` of the brief the panel showed: a plan changed since is refused")
    job_sub.add_parser("finish", help="a finished job: phase done, then its archive").add_argument("slug")
    jw = job_sub.add_parser("waiting", help="the PM's mod: the PM waits on a subagent for the job")
    jw.add_argument("slug")
    jw.add_argument("--on", required=True, help="<planner|work|review|research|explore> subagent <id>")
    jw.add_argument("--pane", required=True, help="the PM's pane (its mod's)")
    jw.add_argument("--session")
    jpl = job_sub.add_parser("planned", help="the PM wrote plan.md: its path and size are recorded, it is "
                             "checked, and the PM's done report is written")
    jpl.add_argument("slug")
    jpl.add_argument("--wiki", help="the report's `## wiki` lines (the pages the planning opened)")
    jrv = job_sub.add_parser("reviewer", help="the PM's next review round: OKe writes its review assignment")
    jrv.add_argument("slug")
    jrv.add_argument("--files", nargs="+", help="the files the job changed or made (required in place)")
    jrv.add_argument("--earlier", help="the earlier findings with the work subagent's answers; - reads stdin")
    jrv.add_argument("--prompt", help="the PM's mod: the PM's Agent prompt (`Review job <job>.`, a `Files:` line, "
                     "`Earlier findings:` and what follows); - reads stdin")
    job_sub.add_parser("reviewed", help="the PM's mod: a review answered; a passing one with nothing else to do "
                       "is reported done by OKe").add_argument("slug")
    job_sub.add_parser("learn", help="the PM's mod: whether a finished job learned something for the PM's "
                       "wiki, and the learning fork's prompt").add_argument("slug")
    job_sub.add_parser("autoreview", help="the PM's mod, as a work subagent answers done: the job's next "
                       "review round, which the mod starts itself").add_argument("slug")
    job_sub.add_parser("workbase", help="the PM's mod, as a work subagent starts: the job's folder as it is "
                       "before the job's work").add_argument("slug")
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
    tick.add_argument("--new-token", action="store_true",
                      help="the mod made its token at its start, finding none: it replaces its session's")
    tick.set_defaults(func=cmd_tick)

    said = sub.add_parser("user-said", help="a prompt the orchestrator's user typed, on stdin (mod)")
    said.add_argument("--pane", required=True)
    said.add_argument("--session")
    said.set_defaults(func=cmd_user_said)

    answered = sub.add_parser("answered", help="the orchestrator's user answered a popup (mod)")
    answered.add_argument("--pane", required=True)
    answered.add_argument("--session")
    answered.add_argument("--plans", help="the jobs whose plans the popup showed, comma-separated")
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
    pending.add_argument("--full", action="store_true", help="with each item's report or plan brief (the mod)")
    pending.set_defaults(func=cmd_pending)

    sub.add_parser("extras", help="the extra tools, MCP servers and plugins there are").set_defaults(func=cmd_extras)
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
    take_user_token()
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
