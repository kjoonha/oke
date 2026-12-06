#!/usr/bin/env python3
"""OKe helper: fixed procedures for the orchestrator / PM skills.

Python 3.6 compatible, standard library only.
"""
import argparse
import contextlib
import glob
import errno
import hashlib
import uuid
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
import basic
import runtime_bg
import runtime_herdr
import wiki
from runtime_herdr import DialogError, HerdrError, herdr, herdr_text, replace_file, session_of, write_private  # noqa: F401 (tests)

PHASES = ("intake", "planning", "working", "reviewing", "done", "failed")
# state.json of an older OKe: a merge phase, and a plan that waited for approval
OLD_PHASES = {"awaiting_merge": "reviewing", "merging": "reviewing", "awaiting_approval": "planning"}
EMPTY_STATE = {"orchestrator": {}, "pms": {}, "jobs": {}}


CURRENT_COMMAND = []  # the running command's first words, for the feedback log (set by main)


def fail(message):
    sys.stderr.write(message + "\n")
    if CURRENT_COMMAND:
        log_feedback("cli", "%s: %s" % (CURRENT_COMMAND[0], message))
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
        "wiki_path": os.path.join(home, "wiki"),
        "models": {"pm": "opus", "reviewer": "opus"},
        "lean_launch": True,  # PMs skip the user's plugins, hooks and MCP servers
        # effortLevel per role ("low" .. "max"); a lean child of a role left out uses the default
        "effort": {},
        "theme": "disco",  # the band's characters: disco (default), slime, mushroom, cute-dog, cute-cat, ... (README lists all)
        "statusline": True,  # OKe's row on the status line, under the user's own statusLine command
        "icons": "emoji",  # its icons: emoji, nerd (a Nerd Font's Font Awesome glyphs), plain (characters any font has)
        # a PM, worker or reviewer compacts at a task boundary only from this much context used
        "compact_min_percent": 30,
        # the board says `quiet Nm` for a PM with open work and no sign of life for this many minutes
        "quiet_minutes": 10,
        "allowed_models": [],  # the models an assignment's `model:` may pick; empty: any
        # basic mode's learning: the model that reads a session at compact and end, and the KB a
        # transcript grows by before the Stop hook extracts mid-session
        "learn": {"model": "sonnet", "every_kb": 200},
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
        if isinstance(job, dict):
            job.pop("lane", None)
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
    """Where a job's places (worktrees, their tabs) open: herdr inside a herdr pane, else bg (plain git
    worktrees)."""
    return "herdr" if os.environ.get("HERDR_ENV") == "1" else "bg"
_runtimes = {}


def runtime():
    """The runtime that runs OKe's agents (its PMs): the one the orchestrator claimed (state.json's
    `runtime`): herdr tabs beside the orchestrator's inside herdr, else background sessions
    (`claude --bg`); $OKE_RUNTIME overrides it (tests)."""
    return places()


def places():
    """The runtime that opens a job's places (worktrees, their tabs): $OKE_PLACES or $OKE_RUNTIME, else the
    one state.json names (the orchestrator claims it where it starts), else default_runtime()."""
    state = read_json(state_path(), {})
    for _ in range(3):
        if state or not os.path.exists(state_path()):
            break
        time.sleep(0.05)  # seen on Windows: a read while the file is replaced fails; it is there again
        state = read_json(state_path(), {})
    name = os.environ.get("OKE_PLACES") or os.environ.get("OKE_RUNTIME") \
        or (state.get("runtime") if isinstance(state, dict) else None) or default_runtime()
    return runtime_named(name)


def runtime_named(name):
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
# check reads the command text only). Only the orchestrator is launched with them (see launch_args).
# shortcut: prefix rules miss `git -C <dir> push` and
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


def mcp_rule_name(name):
    """A server name as Claude Code writes it in tool names: `.`, spaces and the like become `_`."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def plugin_json(path):
    """A plugin's JSON file as a dict ({} when missing or unreadable; a BOM from a Windows editor is fine)."""
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (IOError, OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def plugin_mcp_servers(folder):
    """Names of the MCP servers of the plugin installed at `folder`: plugin.json `mcpServers` (servers, a
    file of them, or a list of either) and `.mcp.json`."""
    servers = set()

    def add(found):
        if isinstance(found, dict):
            found = found.get("mcpServers", found)
        if isinstance(found, str):
            found = plugin_json(os.path.join(folder, found))
            found = found.get("mcpServers", found)
        if isinstance(found, list):
            for item in found:
                add(item)
        elif isinstance(found, dict):
            servers.update(n for n, v in found.items() if isinstance(v, dict))

    add(plugin_json(os.path.join(folder, ".claude-plugin", "plugin.json")).get("mcpServers"))
    add(plugin_json(os.path.join(folder, ".mcp.json")))
    return servers


def plugin_mcp_rules(plugins):
    """Allow rules for the MCP servers of plugins `plugins` (name@marketplace), from every folder Claude
    Code installed them in (which one loads depends on the folder; an extra rule does no harm): Claude
    Code names a plugin's server `plugin_<plugin>_<server>`. A dontAsk agent refuses a tool no rule
    allows, without asking."""
    installed = plugin_json(os.path.join(claude_config_dir(), "plugins", "installed_plugins.json")).get("plugins")
    rules = []
    for plugin in plugins:
        entries = (installed or {}).get(plugin) if isinstance(installed, dict) else None
        servers = set()
        for entry in entries if isinstance(entries, list) else []:
            folder = entry.get("installPath") if isinstance(entry, dict) else None
            if isinstance(folder, str) and os.path.isdir(folder):
                servers |= plugin_mcp_servers(folder)
        name = mcp_rule_name(plugin.split("@")[0])
        rules += ["mcp__plugin_%s_%s__*" % (name, mcp_rule_name(n)) for n in sorted(servers)]
    return rules


def user_plugins():
    """Plugins the user has enabled, as name@marketplace."""
    enabled = user_json(os.path.join(claude_config_dir(), "settings.json")).get("enabledPlugins") or {}
    return sorted(k for k, v in enabled.items() if v) if isinstance(enabled, dict) else []


def header_list(header, field):
    return [x.strip() for x in str((header or {}).get(field) or "").split(",") if x.strip()]


def launcher_bypasses():
    """Whether the session that starts an agent runs in bypassPermissions, as its last hook said: the
    caller's own session (the orchestrator starting a PM, a PM its worker, a worker its reviewer), else
    the orchestrator's. Claude Code holds a message from a session of another permission class (bypass
    or prompting) until its user approves it, so an agent starts in the class of the one that talks to it."""
    mod = sys.modules[__name__]
    for sid in (os.environ.get("CLAUDE_CODE_SESSION_ID"), (load_state().get("orchestrator") or {}).get("session")):
        rec = basic.read_session(mod, sid) if sid else None
        if rec and rec.get("permission_mode"):
            return rec["permission_mode"] == "bypassPermissions"
    return False


def write_lean_settings(folder, plugins=(), dirs=(), team=True, bypass=False, allow=(), deny=()):
    """Settings for a lean child: only the user's herdr hooks (herdr learns the session
    id from them), PreToolUse guards, deny rules, env, and the plugins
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
    env.update(CHILD_ENV)
    # basic mode's hooks skip a team agent; a worker and a reviewer get their PM's memory: empty, over the
    # OKE_TEAM=1 of the PM whose command starts them
    env["OKE_TEAM"] = "1" if team else ""
    if not team:
        env["OKE_FOLDER"] = folder  # a worker's or reviewer's mod keeps its task list there, for the board
    env["OKE_HOME"] = oke_home()  # the skills say $OKE_HOME; a herdr pane does not inherit it
    settings = {"hooks": hooks, "env": env}
    if bypass:
        # the user accepted bypass mode for the orchestrator; a lean child does not read that acceptance
        settings["skipDangerousModePermissionPrompt"] = True
    # the user's compaction setting holds in children too; effort does not (a user's max
    # would run every child at max): config `effort` sets it per role
    if "autoCompactWindow" in user:
        settings["autoCompactWindow"] = user["autoCompactWindow"]
    if plugins:
        settings["enabledPlugins"] = dict((p, True) for p in plugins)
    # the user's deny rules and PreToolUse guards hold in a lean child too; `ask` rules
    # are left out: under dontAsk they would refuse silently what the user only wanted to see
    perms = user.get("permissions") if isinstance(user.get("permissions"), dict) else {}
    own = [r for r in perms.get("deny") or [] if isinstance(r, str)]
    deny = own + [r for r in deny if r not in own]
    guards = [g for g in (user.get("hooks") or {}).get("PreToolUse") or [] if isinstance(g, dict)]
    if guards:
        hooks["PreToolUse"] = guards  # the herdr groups of this event are among them
    settings.update(CHILD_SETTINGS)
    if deny or dirs or allow:
        settings["permissions"] = {}
    if allow:
        settings["permissions"]["allow"] = list(allow)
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


ICON_SETS = ("emoji", "nerd", "plain")


# Every child: no grey prompt suggestion in its input row (OKe would read it as text the user is typing
# there and hold the agent's mail: seen live)
CHILD_SETTINGS = {"promptSuggestionEnabled": False}
# ... and in its env: CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION beats promptSuggestionEnabled, and the user's settings
# or shell (a herdr pane inherits it) may set it true; a flag settings file's env comes last
CHILD_ENV = {"CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION": "false"}


def write_dirs_settings(folder, dirs, child=False, allow=(), deny=()):
    """Settings for a child started without lean_launch: the folders it may read beyond its own and its
    allow and deny rules, laid over the user's settings (which it reads as usual). Returns the file path,
    or None if unwritable."""
    path = os.path.join(folder, "dirs-settings.json")
    settings = dict(CHILD_SETTINGS, permissions={"additionalDirectories": list(dirs)})
    if allow:
        settings["permissions"]["allow"] = list(allow)
    if deny:
        settings["permissions"]["deny"] = list(deny)
    # as a lean child's: a herdr pane does not inherit OKE_HOME, and without it the agent's mod looked
    # its job up in ~/.oke ("unknown job": seen live); basic mode's hooks skip a team agent
    settings["env"] = dict(CHILD_ENV, OKE_HOME=oke_home(), OKE_TEAM="" if child else "1")
    if child:
        settings["env"]["OKE_FOLDER"] = folder  # its mod keeps its task list there, for the board
    try:
        write_private(path, json.dumps(settings, indent=2, ensure_ascii=False))
    except (IOError, OSError):
        return None
    return path


# Built-in tools a lean child gets; an assignment's `tools:` adds more. Measured 2026-12-04 (sonnet,
# /context): a lean PM starts at 21.8k tokens, 14.2k of them these tools; a full launch at 41.4k.
ROLE_TOOLS = {
    # SendMessage: the PM continues a subagent of its own. PowerShell on Windows: a Windows job's
    # commands, which Git Bash mangles (the work subagent's own list names it too)
    "pm": ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "Agent", "TaskStop",
           "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "WebFetch", "WebSearch", "SendMessage"]
          + (["PowerShell"] if os.name == "nt" else []),
}
# a job's worker and reviewer, each its own session (`job work`, `job review`): the PM's extras come on top
ROLE_TOOLS["worker"] = ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "SendMessage", "Agent",
                        "TaskCreate", "TaskUpdate", "TaskList"] + (["PowerShell"] if os.name == "nt" else [])
# read-only: no Edit or Write; its commands run the job's checks
ROLE_TOOLS["reviewer"] = ["Bash", "Read", "Glob", "Grep", "SendMessage", "TaskCreate", "TaskUpdate",
                          "TaskList"] + (["PowerShell"] if os.name == "nt" else [])
CHILD_ROLES = ("worker", "reviewer")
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


FEEDBACK_KINDS = ("agent", "cli", "deny", "dead", "blocked", "noack", "moved")
FEEDBACK_REPEAT = 600  # seconds: the same line of the same kind within this is counted once


def feedback_path():
    return os.path.join(oke_home(), "feedback.jsonl")


def log_feedback(kind, text, who=None, job=None):
    """One line of OKe feedback (a problem or wish about OKe itself) into ~/.oke/feedback.jsonl, local only.
    The same kind and text within FEEDBACK_REPEAT is skipped. Never raises: a log must not stop the work."""
    text = " ".join(str(text or "").split())[:500]
    if not text:
        return False
    try:
        path = feedback_path()
        now = time.time()
        if os.path.exists(path):
            with io.open(path, encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-50:]
            for line in tail:
                try:
                    old = json.loads(line)
                except ValueError:
                    continue
                if isinstance(old, dict) and old.get("kind") == kind and old.get("text") == text \
                        and isinstance(old.get("ts"), (int, float)) and now - old["ts"] < FEEDBACK_REPEAT:
                    return False
        entry = {"ts": round(now), "at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
                 "kind": kind, "text": text}
        if who:
            entry["from"] = who
        if job:
            entry["job"] = job
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with io.open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except Exception:  # noqa: BLE001 - a torn or hand-edited log line must never stop a command
        return False


def read_feedback():
    entries = []
    try:
        with io.open(feedback_path(), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    entries.append(e)
    except (IOError, OSError):
        pass
    return entries


def cmd_feedback(args):
    """`oke feedback "<one line>"` logs a problem or wish about OKe itself; `oke feedback list` groups the log."""
    words = list(args.text or [])
    if words == ["list"] or args.list:
        groups = {}
        for e in read_feedback():
            key = (e.get("kind"), e.get("text"))
            g = groups.setdefault(key, {"kind": key[0], "text": key[1], "count": 0, "last": "", "from": [], "jobs": []})
            g["count"] += 1
            g["last"] = max(g["last"], e.get("at", ""))
            for field, into in (("from", "from"), ("job", "jobs")):
                if e.get(field) and e[field] not in g[into]:
                    g[into].append(e[field])
        out = sorted(groups.values(), key=lambda g: g["last"], reverse=True)
        if args.kind:
            out = [g for g in out if g["kind"] == args.kind]
        if args.json:
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if not out:
            print("no feedback yet (%s)" % feedback_path())
            return 0
        for g in out:
            extra = " ".join(x for x in (", ".join(g["from"]), ", ".join(g["jobs"])) if x)
            print("%s  %-7s x%-3d %s%s" % (g["last"], g["kind"], g["count"], g["text"], ("  [" + extra + "]") if extra else ""))
        return 0
    text = " ".join(words)
    if text.strip() == "-":
        text = stdin_text()
    if not text.strip():
        return fail('usage: oke feedback "<one line about OKe itself>"  |  oke feedback list')
    kind = args.auto or "agent"
    log_feedback(kind, text, args.by, args.job)
    print(json.dumps({"logged": True, "file": feedback_path()}))
    return 0


def cmd_rt(args):
    """Runtime actions the skills need, so they never call herdr (or claude) themselves."""
    rt = runtime() if args.rt in ("agents", "read", "keys", "attach", "place") else places()
    if args.rt == "agents":
        out = sorted(a.get("name") for a in rt.agents() if a.get("name"))
    elif args.rt == "read":
        sys.stdout.write(rt.screen(args.agent))
        return 0
    elif args.rt == "keys":
        rt.keys(args.agent, args.keys)
        out = {"agent": args.agent, "sent": args.keys}
    elif args.rt == "attach":
        for info in load_state()["jobs"].values():  # a job's worker or reviewer: in its own runtime
            for role in ("worker", "reviewer"):
                rec = info.get(role)
                if isinstance(rec, dict) and rec.get("agent") == args.agent:
                    rt = runtime_named(rec.get("runtime") or "bg")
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
        out = {"place": rt.place_for_pm(folder, args.pm, orchestrator_pane(load_state()))}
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
            if info.get("phase") in ("intake", "planning") and not (info.get("approved") or info.get("worked")):
                return fail("job %s is %s and has no plan yet: its worktree comes with the work, after "
                            "`job planned`" % (args.job, info.get("phase")))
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
            # it opens under its repository's workspace (opened first when there is none)
            base = start
            if not base:  # the branch starts at the checkout's HEAD: the job's own work is after it
                code, head = git_out(checkout_dir(info), "rev-parse", "-q", "--verify", "HEAD^{commit}")
                base = head if code == 0 and head else None
            out = rt.worktree_create(native_path(info["path"]), "oke/" + args.job, args.job, start=start)
            start = base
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
                    mine["worktree"] = {"id": out["id"], "path": out["path"], "tabs": tabs,
                                        "place": out.get("place")}
                    if start:  # the job's own work begins there: its reviews diff from it
                        mine["worktree"]["start"] = start
                    save_state(state)
            if start and args.start_from:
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
    bypass = launcher_bypasses()
    lean = config.get("lean_launch", True)
    tools = ROLE_TOOLS.get(role, ROLE_TOOLS["pm"])
    tools = tools + [t for t in header_list(header, "tools") if t not in tools]
    servers = {}
    if lean:
        known = user_mcp_servers()
        servers = dict((n, known[n]) for n in header_list(header, "mcp") if n in known)
        # the servers it gets, its own and its plugins', are allowed by name: dontAsk refuses the rest
        allow = tools + ["mcp__" + mcp_rule_name(n) for n in sorted(servers)]             + plugin_mcp_rules(header_list(header, "plugins"))
    else:
        # the user's settings load too: its skills, the user's MCP servers and enabled plugins' servers
        # (an allow rule names each server: Claude Code takes no mcp__* there)
        allow = tools + ["Skill"] + ["mcp__" + mcp_rule_name(n) for n in sorted(user_mcp_servers())]             + plugin_mcp_rules(user_plugins())
    allow = sorted(set(allow), key=allow.index)
    # deny rules beat allow rules and bypass mode, and reach the session's subagents too: only a role
    # with none that need git gets them. A PM's work subagent runs destructive git when the job needs
    # it, so the mod's gitDenied refuses it to the PM itself instead (never to its subagents).
    deny = GIT_DENY_RULES if role != "pm" else []
    # The rules go in the settings file, not on the command line: herdr types the command into the pane,
    # and 40 rules took minutes to type on a busy machine (agents timed out starting: seen live)
    plain = None
    settings = lean and write_lean_settings(folder, header_list(header, "plugins"), dirs,
                                            team=role not in CHILD_ROLES, bypass=bypass, allow=allow, deny=deny)
    if settings:
        args += ["--setting-sources", "project,local", "--strict-mcp-config", "--settings", settings,
                 "--tools", ",".join(tools)]
        if servers:
            path = os.path.join(folder, "mcp.json")
            try:
                write_private(path, json.dumps({"mcpServers": servers}, indent=2, ensure_ascii=False))
                args += ["--mcp-config", path]
            except (IOError, OSError):
                pass  # the child starts without them
    else:
        # `--add-dir` stops a new session at the folder-trust dialog for a folder never trusted (a PM's `/`
        # on every start: seen on a user's machine, where Esc on it ended the PM); the settings key does not
        plain = write_dirs_settings(folder, dirs, child=role in CHILD_ROLES, allow=allow, deny=deny)
        if plain:
            args += ["--settings", plain]
        else:  # unwritable: on the command line
            for d in dirs:
                args += ["--add-dir", d]
    if resume:
        args += ["--resume", resume]
    # in the starting session's permission class, or each message between them waits for the user's
    # approval (seen live): bypass (its settings skip bypass mode's warning dialog), else dontAsk with
    # the agent's own tools allowed
    args += ["--permission-mode", "bypassPermissions" if bypass else "dontAsk"]
    if not settings and not plain:
        # these take every argument after them: last
        args += (["--disallowedTools"] + list(deny) if deny else []) + ["--allowedTools"] + allow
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
    """A job that may change its path: not an answer, and past planning once. A job still investigating
    only reads, so it never clashes with another job's folder or branch; the clash is checked when
    its plan is recorded (`job planned`, which starts the work)."""
    if is_answer(job):
        return False
    return not (job.get("phase") in ("intake", "planning") and not (job.get("approved") or job.get("worked")))


def holds_path(job):
    """A job whose folder another job may not change too: it may change it now."""
    return changes_now(job)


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


def agent_cwd(me):
    folder = agent_folder(*me)
    return (read_header(os.path.join(folder, "assignment.md")) or {}).get("cwd") if folder else None


def memory_snapshot(pm, soul=False, orchestrator=False):
    """The wikis' snapshot a session of PM `pm`'s (its own with `soul`, else a worker's or
    reviewer's) gets in its assignment; `pm` None: the shared wiki only, and for the `orchestrator`
    every PM's soul line and page index as well."""
    pms = [(n, pm_wiki_path(n)) for n in sorted(load_state()["pms"])] if orchestrator else None
    return wiki.snapshot(shared_wiki(), wiki_dir(pm) if pm else None, pm, soul, pms=pms)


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


def record_runtime(record):
    """The runtime a PM record's place belongs to: herdr for a pane id (`w1:p3`), bg for a background
    session's id (or `session:<id>`), None without a place."""
    pane = record.get("pane") or ""
    if not pane:
        return None
    return "herdr" if ":" in pane and not pane.startswith("session:") else "bg"


def other_era(record):
    """A PM record whose session runs in another runtime than OKe's now (the orchestrator moved into or
    out of herdr, or an OKe update changed where PMs run)."""
    there = record_runtime(record)
    return bool(there) and there != runtime().name


def close_other_pm(record, pm):
    """Stop a PM session that runs in another runtime than OKe's now, so it comes back here resuming its
    conversation: one copy of it, never two. The caller clears the record's pane; the record keeps its
    session, for `--resume`. A move, not a death: logged as `moved`."""
    there = record_runtime(record)
    try:
        rt = runtime_named(there)
        if not live_agent(record, rt.agents()):
            return True  # not running there: nothing to stop
        if there == "bg":
            runtime_bg.run_claude(["stop", record["pane"]])  # stop, never rm: its conversation resumes
        else:
            rt.close(record["pane"])
        log_feedback("moved", "PM %s ran in %s (%s): stopped it there, to resume it in %s"
                     % (pm, there, record["pane"], runtime().name), pm)
        return True
    except HerdrError as e:
        if e.code == "herdr_unavailable" and there == "herdr":
            return True  # herdr is gone: its panes went with it
        return False  # it may still run: never a second copy
    except Exception:  # noqa: BLE001 - unknown: keep it as it is
        return False


def retire_other_pm(pm):
    """Stop PM `pm` where it ran before (another runtime), then forget that place: True when it is
    stopped (or was not there), False when it may still run there."""
    state = load_state()
    record = (state["pms"].get(pm) or {}).get("pm") or {}
    if not other_era(record):
        return True
    if not close_other_pm(dict(record), pm):
        return False
    with locked():
        state = load_state()
        now = (state["pms"].get(pm) or {}).get("pm") or {}
        if now.get("pane") == record.get("pane"):
            now["pane"] = None
            save_state(state)
    return True


def agent_named(name):
    try:
        return any(a.get("name") == name for a in list_agents())
    except HerdrError:
        return False


def place_holds_agent(place, name):
    """Does an agent run in `place` or under `name`? None when the runtime cannot say."""
    try:
        return any(a.get("pane_id") == place or a.get("name") == name for a in runtime().agents())
    except HerdrError:
        return None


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
    if other_era(record):
        close_other_pm(record, name)
        return None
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
    """Open jobs of PM `name`."""
    return sorted(n for n, j in state["jobs"].items() if pm_owns(j, name) and j.get("phase") not in DONE_PHASES)


def cmd_pm(args):
    if args.action == "revive":
        # a PM whose session died: back with its last conversation while it has an open job
        if args.name not in load_state()["pms"]:
            return fail("no PM %s" % args.name)
        try:
            started = pm_running(args.name)
        except (StateError, HerdrError, DialogError) as e:
            return fail(str(e))
        if started != "alive":
            wake_other_jobs(args.name, None)
        print(json.dumps({"pm": args.name, "pm_started": started}))
        return 0
    if args.action == "list":
        state = load_state()
        want = real_dir(args.path) if args.path else None  # resolved, as places are
        out, best = [], (0, None)
        try:
            import learn  # imports basic: not at the top
            learned = learn.newest_learned(sys.modules[__name__], 3)
        except Exception:  # the list shows without it
            learned = {}
        for name in sorted(state["pms"]):
            places = state["pms"][name].get("places") or []
            entry = {"name": name, "about": wiki.soul_about(pm_wiki_path(name)),
                     "places": places, "alive": pm_alive(state, name),
                     "open_jobs": sorted(open_jobs(state, name)),
                     "pm_dir": pm_dir(name).replace("\\", "/"),
                     "memory_lines": len(wiki._rows(wiki._lines(pm_wiki_path(name), "memory"))),
                     "learned": learned.get(name, [])}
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
    if args.action in ("export", "import"):
        import learn  # imports basic: not at the top
        return (learn.cmd_export if args.action == "export" else learn.cmd_import)(sys.modules[__name__], args)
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
                wiki.scan(args.about)  # before wiki_dir() makes the folder: a refused soul leaves none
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
            busy = pm_jobs(state, args.name)  # only team-mode jobs hold a rename; a basic-mode PM has none
            if busy:
                return fail("PM %s has open jobs: %s. Rename it when they are done or cancelled"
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
            # sessions bound to it follow, and so do its learned.log lines
            basic.rebind_sessions(sys.modules[__name__], args.name, args.new)
            try:
                import learn  # imports basic: not at the top
                learn.rename_pm_in_log(sys.modules[__name__], args.name, args.new)
            except Exception:
                pass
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
            return fail("PM %s has open jobs: %s. Ask the user; with their yes, run this again "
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
        if new:  # the PM made them while its jobs were cancelled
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
    if runtime().name != "bg":
        cli_args = ["--name", agent] + cli_args  # the name the orchestrator and its workers SendMessage to (bg adds it)
    lock = "deliver-" + agent
    with_mail = try_lock(lock)  # else a delivery runs: the mail is its
    try:
        prompt = FIRST_PROMPT.format(agent=agent, role=role, path=path)
        mail = fit_mail(inbox_messages(agent)) if with_mail else []
        if mail:  # its first job (queued before it started): this turn works on it
            prompt += " OKe inbox: " + " | ".join(t for _, t in mail)
        info = runtime().start(agent, pane, cli_args, prompt, trusted_folder, save_record)
        mark_read(agent, mail)
    except DialogError as e:
        # The record stays: the user may answer the dialog.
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
    record["terminal"] = runtime().place_id(record["pane"])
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


MAIL_FALLBACK = 180  # seconds a herdr PM may sit idle with mail before the wait types it in


def mail_idle_clear(folder):
    try:
        os.remove(os.path.join(folder, "idle-mail.json"))
    except OSError:
        pass


def prompt_box_empty(screen):
    """Whether the last prompt line (`>` or a box-drawn `❯`) of a screen read holds no text; None when the
    screen shows none."""
    last = None
    for line in screen.splitlines():
        m = re.match(r"^[\s│|]*[>❯]\s?(.*?)[\s│|]*$", line)
        if m:
            last = m.group(1).strip()
    if last is None:
        return None
    return not last or last.startswith(u"Try ")


def mail_overdue(agent, folder):
    """A herdr PM idle with mail for MAIL_FALLBACK seconds, whose own mod did not type it: True when the wait
    may. Unless its prompt box holds a draft (when herdr will not show it, deliver anyway)."""
    marker = os.path.join(folder, "idle-mail.json")
    now = time.time()
    since = (read_json(marker, {}) or {}).get("since")
    if not isinstance(since, (int, float)) or since > now:
        write_json_atomic(marker, {"since": now})
        return False
    if now - since < MAIL_FALLBACK:
        return False
    try:
        empty = prompt_box_empty(runtime().screen(agent))
    except (HerdrError, OSError):
        empty = None
    if empty is False:
        return False  # the person is typing: not over a draft
    if empty is None:
        try:
            log_event("deliver_unchecked %s: its prompt box could not be read" % agent)
        except (IOError, OSError):
            pass
    return True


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
        mail_idle_clear(folder)
        return None
    if retry_pending(os.path.join(folder, "api-retry.json")):
        return None  # its mod resubmits the turn after an API error
    if inbox_messages(agent):
        if isinstance(runtime(), runtime_bg.BgRuntime):
            return "?deliver"  # the caller types it: idle with mail is never "no report"
        # a herdr PM's own mod types it once its prompt box is empty (not over the user's draft); a mod that
        # never does (not loaded, crashed, a turn it never saw end) is covered after MAIL_FALLBACK seconds
        return "?deliver" if mail_overdue(agent, folder) else None
    mail_idle_clear(folder)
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
KEY_LINE = re.compile(r"^(job|decide|options)(?:\*\*|__|`)?\s*:(?:\*\*|__|`)?\s*(.*)$", re.I)
OPTION_LINE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+?)\s*(?:\*\*|`)?\s*:\s+(\S.*)$")


def question_key(line):
    """(key, value) of a `job:`, `decide:` or `options:` line, however it is marked up, or None."""
    m = KEY_LINE.match(LEAD.sub("", line, count=1))
    return (m.group(1).lower(), m.group(2).strip().strip("*`").strip()) if m else None


def parse_questions(text):
    """The questions of a `## Questions` section as [{"job", "decide", "options": [(option, effect)]}];
    each starts at a `job:` line. Options are the list lines after its `options:` line only: a
    bullet of context elsewhere is not one."""
    out = []
    listing = False
    for line in (text or "").splitlines():
        key = question_key(line)
        if key:
            listing = key[0] == "options"
        if key and key[0] == "job":
            out.append({"job": key[1], "decide": "", "options": []})
        elif not out:
            continue
        elif key and key[0] == "decide":
            out[-1]["decide"] = key[1]
        elif key:
            continue  # `options:`
        elif listing and OPTION_LINE.match(line):
            option, effect = OPTION_LINE.match(line).groups()
            out[-1]["options"].append((option.strip("*` "), effect.strip()))
    return out


RECOMMENDED = re.compile(r"\(recommended\)", re.I)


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
        if len(q["options"]) > 4:
            return "bad_report question %d has more than 4 options (the user picks from at most 4): %s" % (
                n, QUESTION_FORM)
    return None


def pm_question_problem(job):
    return question_problem(os.path.join(pm_job_dir(job), "report.md"))


def wait_target(header):
    return (header.get("on") or "").strip().strip("`").strip().lower()


SILENT_AFTER = 2  # misses of one job and seq before the wait stops nudging: the orchestrator is told


def warn_job(result):
    """Count an idle_no_report/bad_report of a job and its assignment. The second one says "again";
    after that the PM's wait skips the job, and `pending` lists it as silent."""
    name = result.split(" ")[1]
    with locked():
        state = load_state()
        job = state["jobs"].get(name)
        if job is None:
            return result
        seq = pm_job_report(name)[0]
        warned = job.get("warned") or [None, 0]
        count = warned[1] + 1 if warned[0] == seq else 1
        job["warned"] = [seq, count]
        save_state(state)
    if count >= SILENT_AFTER:
        word, rest = result.split(" ", 1)
        return "%s again %s" % (word, rest)
    return result


def nudge(agent, said):
    """A PM's first idle_no_report or bad_report of an assignment: OKe tells the PM itself. True when it
    did; a second one ("again") goes to the orchestrator."""
    parts = said.split(" ", 2)
    if parts[0] not in ("idle_no_report", "bad_report") or len(parts) < 2 or parts[1] == "again":
        return False
    job = parts[1]
    if parts[0] == "idle_no_report":
        text = "Job %s: continue" % job
    else:
        text = "Job %s: rewrite %s: %s" % (job, os.path.join(pm_job_dir(job), "report.md").replace("\\", "/"),
                                           parts[2] if len(parts) > 2 else "it is not a valid report")
    queue_mail(agent, "oke", text)
    return True


def is_silent(name, job, seq):
    """The PM was warned twice about this assignment, and has no valid report for it now."""
    warned = job.get("warned") or [None, 0]
    if not (warned[0] == seq and warned[1] >= SILENT_AFTER):
        return False
    header = pm_job_report(name)[1]
    if header.get("seq") != seq:
        return True
    if header.get("type") == "question":
        return bool(pm_question_problem(name))
    return header.get("type") not in REPORT_TYPES


def stale_waiting(job, header):
    """A `waiting` report on a subagent that no longer exists: every subagent OKe knows of for the job went
    with a PM session that ended, so nothing will answer it."""
    if header.get("type") != "waiting" or "subagent" not in str(header.get("on") or ""):
        return False
    recs = [r for r in (job.get("subagents") or {}).values() if isinstance(r, dict)]
    return bool(recs) and all(r.get("gone") for r in recs)


def seen_mark(header):
    """A blocked report may follow a question at the same seq: both must come through."""
    return "%s:%s" % (header.get("type"), header.get("seq"))


def check_pm_once(agent, key, with_reports=True):
    """One look at a PM and every open job of its repository (read fresh each time,
    so a job added later counts). A final report is returned once: `seen` remembers it."""
    state = load_state()
    if not open_jobs(state, key) and not inbox_messages(agent):
        return "no_jobs"  # nothing left to watch or deliver (a cancel goes in first)
    jobs, fresh = fresh_reports(state, key)
    unsent = fresh
    if not with_reports:
        # the PM's own session sends them (report_out) as its turn ends: the wait passes on only one it could
        # not send (its mod not running), once it is old enough
        fresh = [j for j in fresh if time.time() - (j[3] or 0) > REPORT_SEND_GRACE]
    look = None
    if not fresh and other_era((state["pms"].get(key) or {}).get("pm") or {}):
        try:
            pm_running(key)  # moved here with its conversation (logged as moved): not a death
        except StateError:
            pass
        return None
    if not fresh:
        look = look_at(agent, pm_dir(key))
        if look and look.startswith("blocked") and with_reports:
            # a report written while we looked beats the blocked read before it: read the
            # reports again
            jobs, fresh = fresh_reports(state, key)
    if not fresh and unsent and look == "gone":
        fresh = unsent  # a PM that died right after its report: OKe says it, the death comes next
    if fresh:
        name, seq, header, _ = min(fresh, key=lambda j: j[3] or 0)
        return pass_on_report(state, name, header)
    if look != "idle":
        return look
    for name, seq, header, mtime in jobs:
        if state["jobs"][name].get("sent_seq") != seq:
            continue  # the orchestrator is still handing it over: the message is not sent yet
        if is_silent(name, state["jobs"][name], seq):
            continue  # the user was told twice; `pending` keeps it in view
        if header.get("seq") == seq and header.get("type") == "question":
            # a question out of form goes back to the PM:
            # it never reaches the user as it is
            problem = pm_question_problem(name)
            if problem:
                word, why = problem.split(" ", 1)
                return "?%s %s %s" % (word, name, why)
        if not (header.get("seq") == seq and header.get("type") in REPORT_TYPES) \
                or header.get("seq") == seq and stale_waiting(state["jobs"][name], header):
            report = os.path.join(pm_job_dir(name), "report.md")
            problem = report_problem(report, read_header(report))
            if problem:
                word, why = problem.split(" ", 1)
                return "?%s %s %s" % (word, name, why)
            return "?idle_no_report %s" % name
    return None


REPORT_SEND_GRACE = 120  # seconds a PM's own session has to send its report before OKe's wait does


def fresh_reports(state, key):
    """([(job, seq, header, mtime)] of PM `key`'s open jobs with a report, [those whose final report was not
    passed on yet])."""
    jobs = []
    for name in sorted(open_jobs(state, key)):
        seq, header, mtime = pm_job_report(name)
        if seq is not None:
            jobs.append((name, seq, header, mtime))
    # a question the user could not read goes back to the PM first, never to the user
    return jobs, [j for j in jobs if j[2].get("seq") == j[1] and j[2].get("type") in FINAL_TYPES
                  and state["jobs"][j[0]].get("seen") != seen_mark(j[2])
                  and not (j[2].get("type") == "done" and note_block(j[0], state["jobs"][j[0]]))
                  and not (j[2].get("type") == "question" and pm_question_problem(j[0]))]


def pass_on_report(state, name, header):
    """The line for the orchestrator about job `name`'s final report, once: `seen` remembers it. None when
    another look passed it on a moment ago."""
    with locked():
        current = load_state()
        if name not in current["jobs"] or current["jobs"][name].get("seen") == seen_mark(header):
            return None
        current["jobs"][name]["seen"] = seen_mark(header)
        # seen live, again and again: a PM answered a question with a done report (its plan, if any,
        # changes nothing) and never ran `job answer`; the orchestrator could then end it no way
        answered = header["type"] == "done" and answered_by_report(current["jobs"][name], name)
        if answered:
            current["jobs"][name]["answer"] = True
        save_state(current)
    if answered or (header["type"] == "done" and is_answer(state["jobs"][name])
                     and state["jobs"][name].get("phase") not in ("done", "failed")):
        done, text = finish_by_code(name)
        if done:
            return "finished %s (an answer: OKe set it done and archived it; tell the user the answer from " \
                "its report)\n%s" % (name, text)
        return "report done %s (an answer: OKe recorded it as one; run `$OKE job finish %s` now, " \
            "then tell the user the answer)" % (name, name)
    if header["type"] == "done" and (state["jobs"][name].get("plan_waits") and
                                     state["jobs"][name].get("phase") == "planning"):
        return "report plan %s (its plan waits for the user's approval: run the queue)" % name
    return "report %s %s" % (header["type"], name)


# ---------------------------------------------------------------- PM to orchestrator

def orch_mail_dir():
    return os.path.join(oke_home(), "orch-mail")


def post_orch_mail(sender, text):
    """A message from PM `sender` for the orchestrator; its mod takes it at its next tick."""
    folder = orch_mail_dir()
    os.makedirs(folder, exist_ok=True)
    name = "%.6f-%s.json" % (time.time(), re.sub(r"[^A-Za-z0-9_-]", "_", sender))
    tmp = os.path.join(folder, "." + name)
    with io.open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps({"from": sender, "text": text}, ensure_ascii=False))
    os.replace(tmp, os.path.join(folder, name))


def take_orch_mail():
    """[{name, from, text}] the PMs sent the orchestrator, oldest first, moved to read/ as they are handed out
    (a mod reload never gets one twice; the queue, `oke pending`, still lists what a lost one was about)."""
    folder = orch_mail_dir()
    done = os.path.join(folder, "read")
    out = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not name.endswith(".json") or name.startswith("."):
            continue
        path = os.path.join(folder, name)
        msg = read_json(path, None)
        try:
            os.makedirs(done, exist_ok=True)
            os.replace(path, os.path.join(done, name))
        except OSError:
            continue  # held a moment (Windows): the next tick takes it
        if isinstance(msg, dict) and msg.get("text"):
            out.append({"name": name, "from": msg.get("from") or "?", "text": msg["text"]})
    return out


def report_out(agent, key):
    """PM `agent` tells the orchestrator itself: each final report not passed on yet goes to the
    orchestrator's mail, oldest first. The lines sent."""
    state = load_state()
    _, fresh = fresh_reports(state, key)
    sent = []
    for name, _, header, _ in sorted(fresh, key=lambda j: j[3] or 0):
        text = pass_on_report(state, name, header)
        if not text:
            continue
        try:
            post_orch_mail(agent, text)
        except (IOError, OSError):
            with locked():  # not sent: the next turn's end sends it again
                current = load_state()
                if current["jobs"].get(name, {}).get("seen") == seen_mark(header):
                    current["jobs"][name].pop("seen", None)
                    save_state(current)
            raise
        sent.append(text)
    return sent


def session_live(sid):
    """Is Claude Code session `sid` running on this machine (interactive or in the background)?"""
    try:
        rows = runtime_bg.BgRuntime().rows()
    except Exception:  # noqa: BLE001 - unknown: not a conflict
        return False
    for row in rows:
        if isinstance(row, dict) and row.get("sessionId") == sid:
            return bool(row.get("status") if row.get("kind") == "interactive" else runtime_bg.status_of(row))
    return False


def orchestrator_name(state):
    """The name other sessions message the orchestrator by (SendMessage): its Claude Code session's name in
    `claude agents`, or None when that session is not listed or has no name."""
    sid = (state.get("orchestrator") or {}).get("session")
    if not sid:
        return None
    try:
        rows = runtime_bg.BgRuntime().rows()  # every Claude Code session on this machine
    except Exception:  # noqa: BLE001 - no name: the PM's mail goes as a file instead
        return None
    for row in rows:
        if isinstance(row, dict) and row.get("sessionId") == sid and row.get("name"):
            return row["name"]
    return None


def cmd_job_tell(args):
    """A PM's final report for job `slug`, ready for the PM to send the orchestrator itself: {"to", "text"}
    for its SendMessage. When the orchestrator has no name to message (or --mail), OKe posts it to the
    orchestrator's mail instead ({"sent": "mail"}). Once per report: a second call has nothing to send."""
    state = load_state()
    job = state["jobs"].get(args.slug)
    if not job:
        return fail("unknown job %s" % args.slug)
    me = calling_agent(state)
    sender = (me[2] if me and me[0] == "pm" else None) or job.get("pm") or "?"
    if args.mail_text is not None:
        # the PM's mod: the line `job tell` gave was never sent with SendMessage by the turn's end
        text = stdin_text() if args.mail_text == "-" else args.mail_text
        if text.strip():
            post_orch_mail(sender, text)
        print(json.dumps({"sent": "mail"}))
        return 0
    if args.sent is not None:
        # the PM's mod: its SendMessage carried this job's line
        with locked():
            state = load_state()
            j = state["jobs"].get(args.slug) or {}
            if (j.get("told") or {}).get("seq") == args.sent:
                j.pop("told", None)
                save_state(state)
        print(json.dumps({"sent": "message"}))
        return 0
    seq, header, _ = pm_job_report(args.slug)
    if header.get("seq") != seq or header.get("type") not in FINAL_TYPES:
        return fail("job %s has no final report for its seq %s yet: write report.md first" % (args.slug, seq))
    # what the queue holds back, job tell holds back too
    if header.get("type") == "done" and note_block(args.slug, job):
        return fail(note_block(args.slug, job))
    if header.get("type") == "question" and pm_question_problem(args.slug):
        return fail("this question cannot go to the user as it is: %s. Rewrite report.md, then run job tell "
                    "again" % pm_question_problem(args.slug))
    text = pass_on_report(state, args.slug, header)
    if not text:
        print(json.dumps({"text": None, "why": "this report was passed on already"}))
        return 0
    to = None if args.mail else orchestrator_name(load_state())
    if not to:
        post_orch_mail(sender, text)
        print(json.dumps({"sent": "mail"}))
        return 0
    line = "[%s #%s] %s" % (args.slug, seq, text)
    with locked():
        # kept until the PM's SendMessage sends it: a PM that dies first, or ends its turn without sending
        # it, has it mailed (flush_told)
        state = load_state()
        if args.slug in state["jobs"]:
            state["jobs"][args.slug]["told"] = {"seq": seq, "text": line, "pm": sender, "at": int(time.time())}
            save_state(state)
    print(json.dumps({"to": to, "text": line}, ensure_ascii=False))
    return 0


WORKER_PROMPT = ("You are OKe's worker for job {job} (PM {pm}). Your assignment is {path}: read it now and do "
                 "what it says.")
REVIEWER_PROMPT = ("You are OKe's reviewer for job {job} (PM {pm}, worker {worker}). Your review assignment is "
                   "{path}: read it now and review as it says.")
REVIEW_ROUNDS = 3  # rounds of changes before the reviewer hands the job to the PM


def child_name(job, role):
    return job[:29] + ("-rv" if role == "reviewer" else "")


def child_alive(rec):
    """The runtime's agent for a worker or reviewer record, or None."""
    if not isinstance(rec, dict) or not rec.get("agent"):
        return None
    try:
        return live_agent(rec, runtime_named(rec.get("runtime") or "bg").agents())
    except (HerdrError, StateError):
        return None


def child_place(rt, info, role, label, cwd):
    """Where a job's worker or reviewer starts. herdr: the worker in its worktree's first pane (when no agent
    runs there), else a new tab named `label` next to the worker's (the reviewer) or in the workspace of a
    pane in the job's folder; a background session: the folder."""
    if rt.name != "herdr":
        return cwd
    wt = info.get("worktree") or {}
    if role == "worker" and wt.get("place") and rt.place_exists(wt["place"]) \
            and not any(a.get("pane_id") == wt["place"] for a in rt.agents()):
        return wt["place"]
    near = (info.get("worker") or {}).get("pane") if role == "reviewer" else wt.get("place")
    return rt.new_tab(cwd, label, near)


def start_child(job, role, assignment, label):
    """Start job `job`'s worker or reviewer session (or resume its last one), with its PM's soul and memory.
    Returns its record, with "alive": True when it already runs. One start at a time per child."""
    with locked("child-%s-%s" % (job, role), timeout=120):
        rec = (load_state()["jobs"].get(job) or {}).get(role) or {}
        if child_alive(rec):
            return dict(rec, alive=True)
        if rec.get("session"):
            try:
                return start_child_once(job, role, assignment, label, rec["session"])
            except StateError as e:
                # its conversation is gone (it never had a turn: stopped at a dialog): a fresh session
                log_feedback("dead", "the %s of job %s could not be resumed (%s): started fresh" % (role, job, e),
                             role, job)
        return start_child_once(job, role, assignment, label, None)


def start_child_once(job, role, assignment, label, resume):
    state = load_state()
    info = state["jobs"][job]
    pm = info.get("pm")
    cwd = native_path(job_cwd(info))
    rt = places()
    name = child_name(job, role)
    if not AGENT_NAME.match(name):
        raise StateError("job name %s does not make an agent name" % job)
    if any(a.get("name") == name for a in rt.agents()):
        raise StateError("agent name in use: %s" % name)
    folder = os.path.dirname(assignment)
    header = read_header(assignment) or {}
    config = load_config()
    args = launch_args(role, config, oke_home(), plugin_root(), resume, folder, header, [cwd])
    sid = None
    if not resume:
        sid = str(uuid.uuid4())  # bound to its PM before it starts: basic mode gives it the PM's memory
        args = ["--session-id", sid] + args
        basic.touch_session(sys.modules[__name__], sid, pm=pm)
    prompt = (WORKER_PROMPT if role == "worker" else REVIEWER_PROMPT).format(
        job=job, pm=pm, worker=child_name(job, "worker"), path=assignment.replace("\\", "/"))
    place = child_place(rt, info, role, label, cwd)
    made = place not in (cwd, (info.get("worktree") or {}).get("place"))  # a tab of its own
    if rt.name != "bg":
        args = ["--name", name] + args  # the name the PM, the worker and the reviewer SendMessage to (bg adds it)
    record = {"agent": name, "pane": place, "session": sid or resume, "runtime": rt.name, "role": role}

    def save_record():
        with locked():
            current = load_state()
            if job in current["jobs"]:
                current["jobs"][job][role] = record
                save_state(current)

    try:
        got = rt.start(name, place, args, prompt, lambda: True, save_record)
    except DialogError as e:
        save_record()  # the user may answer it
        raise StateError("the %s of job %s is stopped at a dialog in %s:\n%s" % (role, job, place, e))
    except HerdrError as e:
        if made:
            try:
                rt.close(place)
            except HerdrError:
                pass
        raise StateError("the %s of job %s did not start: %s" % (role, job, e))
    record["pane"] = got.get("pane_id", place)
    session = session_of(got)
    if session and session != record["session"]:
        basic.touch_session(sys.modules[__name__], session, pm=pm)  # a resume runs under a new id
        record["session"] = session
    save_record()
    return record


def stop_children(job):
    """Close job `job`'s worker and reviewer sessions (best effort)."""
    info = load_state()["jobs"].get(job) or {}
    for role in CHILD_ROLES:
        rec = info.get(role) or {}
        if child_alive(rec):
            try:
                runtime_named(rec.get("runtime") or "bg").close(rec["pane"])
            except (HerdrError, StateError):
                pass


def worker_assignment(job, info, extras):
    """The worker's assignment file: who it is, where it works, what to do, how it reports."""
    folder = os.path.join(oke_home(), "jobs", job, job + "-w")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    cmd = basic.oke_command(sys.modules[__name__])
    jdir = os.path.join(oke_home(), "jobs", job).replace("\\", "/")
    pm = info.get("pm")
    worker = child_name(job, "worker")
    reviewer = child_name(job, "reviewer")
    in_place = not (info.get("worktree") or {}).get("path") and not info.get("direct")
    head = [u"agent: %s" % worker, u"role: worker", u"job: %s" % job, u"pm: %s" % pm,
            u"cwd: %s" % shown_path(job_cwd(info))]
    for k in ("tools", "mcp", "plugins"):
        if extras.get(k):
            head.append(u"%s: %s" % (k, extras[k]))
    lines = head + [
        u"---",
        u"## The job",
        u"- The user's words and the result wanted: %s/intake.md" % jdir,
        u"- The plan (its Approach, with the size and the mode, and its Steps): %s/plan.md" % jdir,
        u"- Work in `%s` only. Change nothing outside the job." % shown_path(job_cwd(info)),
        u"## How you work",
        u"- Keep your steps as tasks (TaskCreate, then TaskUpdate as each starts and ends): the user's board shows "
        u"them on the job's card, the one in progress as what the job does now.",
        u"- Keep `%s/board.md` up to date whenever one of these changes (rewrite the file; `none` when empty): "
        u"`## Decision needed` (a decision someone must make: who, and the question), `## Blocked` (what stops "
        u"you), `## To check` (what the user should check before taking the change, and why: a test you could "
        u"not run, a mock, an assumption). The job's card and its handover question show them; drop a line "
        u"once it no longer holds." % folder.replace("\\", "/"),
        u"1. Do the plan's steps. A `normal` or `large` job is test first: for each step that changes "
        u"behaviour, write the failing test, run it and see it fail as expected, make the change, run it and see "
        u"it pass. Skip the test first only where the plan says so (a throwaway prototype, generated code, config "
        u"files, with the user's permission). Mode `subagent-driven`: give each step to a fresh subagent (Agent) "
        u"with the step, the plan's path and `cwd`, and have each step reviewed before the next (step 2 with "
        u"`--step <k>/<n>`: that step only); after the last step, the final review (no `--step`) covers the whole "
        u"change. Mode `native`: do the steps yourself, and one final review covers them all.",
        u"2. Ask for a review (a `small` job has none: go to step 4): `%s job review %s%s`. It starts your reviewer "
        u"`%s`, or says it already runs: then tell it with SendMessage `[%s rN] ready: <what you changed, the tests you ran and their result>` "
        u"(N: the round it printed). Then wait for its message: never review the change yourself or with a "
        u"subagent of your own. Only a final review's pass (no `--step`) lets the job be done."
        % (cmd, job, u" --files <each file you changed>" if in_place else u"", reviewer, job),
        u"3. The reviewer sends you its findings. Fix each one you agree with, run the tests again, and tell "
        u"the reviewer what you changed and why you left any finding as it is. Repeat from step 2.",
        u"4. When the work is done (and its last review passed), run the project's full test suite in `cwd`. "
        u"Any failure: no done; report `question` with the failures and whether your change caused them (step 5). "
        u"All pass: write your report: `%s job worked %s` with the report on stdin (`--text -`): `type: done`, "
        u"`---`, then `## Summary` (what changed, the files) and `## Test output` (the suite's command, the end of "
        u"its output and a last line `exit code: <n>`, from a run made now: never a claim without that output). "
        u"Then SendMessage your PM `%s`: `[%s w] done`." % (cmd, job, pm, job),
        u"5. Only the user can decide something: write the report as `type: question` (the question and 2 to 4 "
        u"options under `## Question`) the same way, SendMessage `%s` `[%s w] question`, and wait for its "
        u"answer. Cannot go on at all: `type: failed`, the same way." % (pm, job),
        u"- Your PM may message you (new words from the user, a change of plan): read them and go on.",
        u"- Commit only when your PM tells you to. Push only when your PM tells you to (never force).",
        feedback_line(cmd)]
    path = os.path.join(folder, "assignment.md")
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    replace_file(path + ".tmp", path)
    return path


def feedback_line(cmd):
    return (u"- OKe itself got in your way (a command that failed, a tool you needed and lacked)? Log it in one "
            u"line with `%s feedback --from <your role> --job <job> \"<what happened>\"` and go on." % cmd)


def cmd_job_work(args):
    """`job work <job>` (the PM): start the job's worker session (or resume it), which works, gets its own
    reviewer and reports back to the PM with SendMessage."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s" % args.slug)
    if not job_cwd(info):
        return fail("job %s has no path yet: plan it first" % args.slug)
    if info.get("plan_waits"):
        return fail("job %s's plan waits for the user's approval: start no work until the orchestrator sends it "
                    "(report done with the plan and `job tell`, if you have not)" % args.slug)
    extras = {"tools": args.tools, "mcp": args.mcp, "plugins": args.plugins}
    path = worker_assignment(args.slug, info, extras)
    try:
        rec = start_child(args.slug, "worker", path, args.slug)
    except (StateError, HerdrError) as e:
        with locked():
            state = load_state()
            if args.slug in state["jobs"]:
                state["jobs"][args.slug]["work_failed"] = time.time()  # the PM may use a work subagent
                save_state(state)
        log_feedback("cli", "job work %s failed: %s" % (args.slug, str(e)[:200]), info.get("pm"), args.slug)
        return fail(str(e))
    with locked():
        state = load_state()
        if args.slug in state["jobs"] and state["jobs"][args.slug].get("phase") in ("intake", "planning"):
            state["jobs"][args.slug]["phase"] = "working"
            save_state(state)
    out = {"worker": rec["agent"], "where": rec.get("pane"), "runtime": rec.get("runtime")}
    if rec.get("alive"):
        out["alive"] = True
        out["tell"] = "it runs already: SendMessage %s what changed" % rec["agent"]
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_job_review(args):
    """`job review <job>` (the worker): write the next review round's assignment and start the reviewer
    session (or say it runs, for the worker to message)."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s" % args.slug)
    if info.get("phase") in DONE_PHASES:
        return fail("job %s is %s: no review now (a change the user asks for opens it again)"
                    % (args.slug, info.get("phase")))
    code, out = quietly(cmd_reviewer, argparse.Namespace(slug=args.slug, files=args.files, earlier=None,
                                                         prompt=None))
    if code:
        return code
    made = json.loads(out)
    path = native_path(made["assignment"])
    if args.files:
        with locked():
            state = load_state()
            if args.slug in state["jobs"]:
                state["jobs"][args.slug]["review_files"] = [f.replace("\\", "/") for f in args.files]
                save_state(state)
            info = state["jobs"].get(args.slug) or info
    step = getattr(args, "step", None)
    if step and not re.match(r"^\d+/\d+$", step):
        return fail("--step is <k>/<n>: the plan's step k of n (subagent-driven)")
    with locked():
        state = load_state()
        if args.slug in state["jobs"]:
            if step:
                state["jobs"][args.slug]["review_step"] = step
            else:
                state["jobs"][args.slug].pop("review_step", None)
            save_state(state)
    rounds = review_rounds_failed(args.slug)
    with io.open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(review_how(args.slug, info, rounds, step))
    try:
        rec = start_child(args.slug, "reviewer", path, args.slug + "-review")
    except StateError as e:
        return fail(str(e))
    with locked():
        state = load_state()
        if args.slug in state["jobs"]:
            state["jobs"][args.slug]["phase"] = "reviewing"
            save_state(state)
    res = {"reviewer": rec["agent"], "round": made["seq"], "assignment": made["assignment"]}
    if rec.get("alive"):
        res["alive"] = True
        res["tell"] = "SendMessage %s `[%s r%s] ready: <what changed>`" % (rec["agent"], args.slug, made["seq"])
    else:
        res["started"] = True
    # seen live: a worker also ran a review subagent of its own, so the round was reviewed twice
    res["next"] = "wait for the reviewer's findings (it sends them with SendMessage); do not review it yourself"
    print(json.dumps(res, ensure_ascii=False))
    return 0


def review_rounds_failed(job):
    return int((load_state()["jobs"].get(job) or {}).get("review_changes") or 0)


def review_how(job, info, failed, step=None):
    cmd = basic.oke_command(sys.modules[__name__])
    worker = child_name(job, "worker")
    pm = info.get("pm")
    if step:
        scope = [u"- This round reviews step %s of the plan only (mode subagent-driven): grade that step's change and "
                 u"the tests run so far, nothing a later step will do. The plan's acceptance criteria are for the "
                 u"final review, not this one." % step]
        tell = u"- Then SendMessage the worker `%s`: `[%s rN] changes: <findings>`, or `[%s rN] pass`." % (
            worker, job, job)
    else:
        scope = []
        tell = (u"- Then SendMessage the worker `%s`: `[%s rN] changes: <findings>`, or `[%s rN] pass`. On pass, "
                u"also SendMessage the PM `%s`: `[%s rN] review pass`." % (worker, job, job, pm, job))
    return u"\n".join([
        u"", u"## How you review (OKe)"] + scope + [
        u"- Review critically: look for what is wrong, missing or unproven, not for reasons to pass. Check the "
        u"change against the user's words and the plan (%s)." % (
            os.path.join(oke_home(), "jobs", job).replace("\\", "/") + "/intake.md and plan.md"),
        u"- What the worker says is a claim, never proof: its Test output (nobody ran it again: check that it fits "
        u"the diff), its report and its messages. Check each acceptance criterion against the code you read "
        u"(name the file:line), never against the worker's word.",
        u"- Run read-only commands to look (git diff, git log, git show, grep); not the tests: their result is the "
        u"worker's Test output above.",
        u"- Read only: change no file, commit nothing.",
        u"- Keep the review's steps as tasks (TaskCreate, TaskUpdate): the user's board shows them on the job's card.",
        u"- What the user should check before taking the change (what you could not verify, and why): end your "
        u"verdict's text with `## To check` and one line each (the job's card and its handover question show "
        u"them).",
        u"- Record each round's verdict: `%s job verdict %s pass` or `%s job verdict %s changes`, with your "
        u"findings on stdin (`--text -`: numbered, each with file:line and why)." % (cmd, job, cmd, job),
        tell,
        u"- The worker answers with what it changed: review the new diff (run `%s job review %s` is the "
        u"worker's; you get its message) and record the next round. A reason it gives for leaving a finding "
        u"unfixed (not a problem, out of scope, not worth it) is a claim too: keep the finding unless the code "
        u"or the plan shows the reason holds." % (cmd, job),
        u"- %d rounds of changes and no pass: SendMessage the PM `%s` `[%s] review stuck: <what is left>` and "
        u"stop. Rounds of changes so far: %d." % (REVIEW_ROUNDS, pm, job, failed),
        feedback_line(cmd), u""])


def job_diff_hash(info):
    """A fingerprint of the job's change as it is now (its diff and its new files), or None."""
    cwd = native_path(job_cwd(info) or "")
    if not cwd or info.get("direct") or not os.path.isdir(cwd):
        return None
    wt = (info.get("worktree") or {}).get("path")
    if wt:
        # its own worktree: every file changed since its start, tracked or new (a commit changes none of them)
        base = (info.get("worktree") or {}).get("start") or info.get("base") or "HEAD"
        code, names = git_names(cwd, "diff", "--name-only", base)
        if code != 0:
            return None
        code2, new = git_names(cwd, "ls-files", "--others", "--exclude-standard")
        files = set(names) | set(new if code2 == 0 else [])
    else:
        # in place: only the files the job named are its change (the user's own edits are not)
        files = set(info.get("review_files") or [])
    files = sorted(f for f in files if f.strip())
    if not files:
        return None
    h = hashlib.sha1()
    for name in files:
        h.update(b"\n--file--\n" + name.encode("utf-8", "replace") + b"\n")
        try:
            with open(os.path.join(cwd, native_path(name)), "rb") as f:
                h.update(f.read(8 * 1024 * 1024))
        except (IOError, OSError):
            h.update(b"(missing)")
    return h.hexdigest()


def cmd_job_verdict(args):
    """`job verdict <job> pass|changes` (the reviewer): the round's review report, and the change's
    fingerprint: a pass holds only while the change stays as it was reviewed."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s" % args.slug)
    folder = os.path.join(oke_home(), "jobs", args.slug, args.slug + "-rv")
    round_ = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    if not round_:
        return fail("job %s has no review assignment: the worker runs `job review %s` first" % (args.slug, args.slug))
    text = (stdin_text() if args.text == "-" else args.text or "").strip() or u"(no findings)"
    report = u"agent: %s\nrole: reviewer\njob: %s\nseq: %s\ntype: done\n---\nverdict: %s\n%s\n" % (
        child_name(args.slug, "reviewer"), args.slug, round_, args.verdict, text)
    path = os.path.join(folder, "report.md")
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(report)
    replace_file(path + ".tmp", path)
    stamp = job_diff_hash(info)
    failed = 0
    with locked():
        state = load_state()
        j = state["jobs"].get(args.slug)
        if j is not None:
            j["reviewed"] = {"round": round_, "verdict": args.verdict, "hash": stamp}
            if j.get("review_step"):
                j["reviewed"]["step"] = j["review_step"]  # one step's pass is not the job's
            if args.verdict == "changes":
                j["review_changes"] = int(j.get("review_changes") or 0) + 1
            failed = int(j.get("review_changes") or 0)
            if args.verdict == "pass":
                j.pop("review_changes", None)  # the next review cycle counts from 0
            save_state(state)
    out = {"job": args.slug, "round": round_, "verdict": args.verdict, "report": path.replace("\\", "/")}
    if args.verdict == "changes" and failed >= REVIEW_ROUNDS:
        out["escalate"] = "%d rounds of changes: SendMessage the PM %s that the review is stuck" % (
            failed, info.get("pm"))
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_job_worked(args):
    """`job worked <job>` (the worker): its report, to `<job>-w/report.md`."""
    state = load_state()
    if args.slug not in state["jobs"]:
        return fail("unknown job %s" % args.slug)
    text = (stdin_text() if args.text == "-" else args.text or "").strip()
    if not re.match(r"^type:\s*(done|question|failed)\b", text) or not re.search(r"^---\s*$", text, re.M):
        return fail("a work report starts `type: done` (or question, failed), then a `---` line, then the body")
    folder = os.path.join(oke_home(), "jobs", args.slug, args.slug + "-w")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, "report.md")
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(text + u"\n")
    replace_file(path + ".tmp", path)
    print(json.dumps({"job": args.slug, "report": path.replace("\\", "/")}))
    return 0


def flush_told(pm, why):
    """Mail the orchestrator every line PM `pm` got from `job tell` and never sent (`why`: its turn ended, or
    it died), and log each as OKe feedback. Returns how many."""
    with locked():
        state = load_state()
        lines = []
        for name, job in sorted(state["jobs"].items()):
            told = job.get("told")
            if job.get("pm") == pm and isinstance(told, dict):
                lines.append((name, told))
                job.pop("told", None)
        if lines:
            save_state(state)
    for name, told in lines:
        post_orch_mail(told.get("pm") or pm, told.get("text") or "")
        log_feedback("noack", "PM %s did not send its line for %s itself (%s): OKe mailed it" % (pm, name, why),
                     pm, name)
    return len(lines)


def cmd_job_flush(args):
    """`job tell --flush`: the calling PM's turn ended; mail what it was told to send and did not."""
    state = load_state()
    sid = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    me = [r for r in records(state) if sid and r[0] == "pm"
          and (r[3].get("session") == sid or r[3].get("pane") == "session:" + sid)]
    me = me[0] if me else calling_agent(state)
    if not me or me[0] != "pm":
        return fail("only a PM's session flushes its lines")
    print(json.dumps({"mailed": flush_told(me[2], "its turn ended")}))
    return 0


def watched_pms(state):
    """The PM agents with an open job or queued mail: the orchestrator's mod waits on each."""
    out = []
    for key, record in sorted(state["pms"].items()):
        agent = (record.get("pm") or {}).get("agent")
        if agent and (open_jobs(state, key) or inbox_messages(agent)):
            out.append(agent)
    return out


RETRY_MARKER_GRACE = 120  # seconds past the marker's own delay


def retry_pending(marker):
    """A marker its mod failed to clear stops counting once its delay is long past."""
    try:
        age = time.time() - os.path.getmtime(marker)
    except OSError:
        return False
    delay = (read_json(marker, {}) or {}).get("delay") or 300
    return age < delay + RETRY_MARKER_GRACE


def wait_loop(agent, report, seq, poll=2, max_polls=None, after_blocked=False, jobs_key=None, max_seconds=None,
              with_reports=True):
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
    refused = None
    while max_polls is None or polls < max_polls:
        polls += 1
        if max_seconds is not None and time.time() - started > max_seconds:
            return "still"  # nothing yet: the caller waits again
        try:
            result = check_pm_once(agent, jobs_key, with_reports)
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
            # A dead PM without open jobs: nothing starts it again, and the next PM of this
            # repository must not get its mail (a cancel notice).
            done = os.path.join(inbox_dir(agent), "read")
            os.makedirs(done, exist_ok=True)
            for path, _ in inbox_messages(agent):
                try:
                    os.replace(path, os.path.join(done, os.path.basename(path)))
                except OSError:
                    pass
            return "no_jobs"
        if result == "gone":
            log_feedback("dead", "PM %s died%s" % (agent, " with an open job" if jobs_key else ""), agent)
        elif result is not None and result.startswith("blocked"):
            # the dialog is at the bottom of the screen; the lines above it change from one look to the next
            bottom = [l.strip() for l in result[len("blocked"):].splitlines() if l.strip()][-3:]
            log_feedback("blocked", "PM %s stopped at a dialog: %s" % (agent, " / ".join(bottom)[:200]), agent)
        if result is None:
            idle = 0
        elif result.startswith("?"):
            idle += 1
            if idle >= IDLE_CONFIRMATIONS:
                if result != "?deliver":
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
                except HerdrError as e:
                    sent = None  # a passing outage: the next check_once counts it
                    if e.code != "herdr_unavailable":
                        why = (str(e).strip().splitlines() or [""])[0]
                        if why != refused:  # refused (a lost name): the next round tries again
                            refused = why
                            try:
                                log_event("deliver_refused %s: %s" % (agent, why))
                            except (IOError, OSError):
                                pass
                except OSError:
                    sent = None
                if isinstance(sent, str):
                    # the caller sends it (SendMessage) and starts this wait again
                    return json.dumps({"deliver": {"to": agent, "text": sent}}, ensure_ascii=False)
                idle = 0
        else:
            return result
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
    print(wait_loop(args.agent, None, None, poll=args.poll, after_blocked=args.after_blocked, jobs_key=keys[0],
                    max_seconds=args.max_seconds, with_reports=not args.no_reports))
    return 0


# ---------------------------------------------------------------- agents

DONE_PHASES = ("done", "failed")
GONE_CONFIRMATIONS = 3  # one failed look (a CLI hiccup) is not a death
ORCH_NAME = "oke-orch"
ORCH_TAB = "oke"  # the herdr tab of the orchestrator; PM tabs beside it carry the PM names


def pm_owns(job, key):
    """Job record `job` is PM `key`'s to work on."""
    return job.get("pm") == key


def open_jobs(state, key=None):
    """Jobs with work left."""
    return [n for n, j in state["jobs"].items()
            if j.get("phase") not in DONE_PHASES and (key is None or pm_owns(j, key))]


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
        cwd = job_cwd(info)
        if not args.ended and args.type == "oke:worker" and not info.get("rules_base") and cwd:
            # REVIEW.md is read at this commit: a copy the worker rewrites and commits is not the rules
            code, sha = git_out(native_path(cwd), "rev-parse", "-q", "--verify", "HEAD")
            if code == 0 and sha:
                info["rules_base"] = {"commit": sha, "prefix": git_out(native_path(cwd), "rev-parse", "--show-prefix")[1]}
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


def find_target(state, name):
    for role, n, key, rec in records(state):
        if n == name or (role == "orchestrator" and name == rec.get("agent")):
            return role, n, key, rec
    return None


def agent_folder(role, name, key, record):
    if role == "pm":
        return pm_dir(key)
    return None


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
    if not mine and session:
        # an orchestrator in a herdr pane is recorded by its session (its agents run as bg sessions):
        # its mod still names its herdr pane
        mine = [r for r in records(state) if r[3].get("session") == session]
        if mine:
            return mine[0], list_agents()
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


RESULT_MAX = 2000  # characters of a done job's result the board gets


def job_result(job_dir):
    """The `## Summary` of a done job's PM report: its result on the board ("" when there is none)."""
    try:
        with io.open(os.path.join(job_dir, "pm", "report.md"), encoding="utf-8-sig") as f:
            text = f.read()
    except (IOError, OSError, UnicodeDecodeError):
        return ""
    return (text_section(text, "Summary") or "").strip()[:RESULT_MAX]


LIST_MARK = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)")
CHILD_NOTES = (("Decision needed", "decide"), ("Blocked", "blocked"), ("To check", "check"))


def child_folder(job, role):
    return os.path.join(oke_home(), "jobs", job, job + ("-w" if role == "worker" else "-rv"))


def job_flow(job, step):
    """(flow, notes) of a job's own sessions. flow: the task list its worker keeps (its reviewer's while it
    reviews), {by, tasks: [{content, status}], at}, or None; notes: [[kind, text, by]] from the board.md each
    keeps in its folder (`decide`, `blocked`, `check`). They go with the job: an archived job shows none."""
    def fresh(path, role):
        """`path` was written in the round its session works now: after its assignment."""
        try:
            return os.path.getmtime(path) >= os.path.getmtime(os.path.join(child_folder(job, role), "assignment.md"))
        except OSError:
            return os.path.exists(path)

    flows = {}
    for role in CHILD_ROLES:
        path = os.path.join(child_folder(job, role), "todos.json")
        if not fresh(path, role):
            continue
        todos = read_json(path, [])
        todos = [{"content": str(t.get("content") or "").strip(), "status": str(t.get("status") or "pending")}
                 for t in (todos if isinstance(todos, list) else []) if isinstance(t, dict)]
        todos = [t for t in todos if t["content"]]
        if todos:
            try:
                at = os.path.getmtime(path)
            except OSError:
                at = None
            flows[role] = {"by": role, "tasks": todos, "at": at}
    flow = (flows.get("reviewer") if step == "reviewing" else None) or flows.get("worker") or flows.get("reviewer")
    notes = []
    try:
        with io.open(decided_path(job), encoding="utf-8") as f:
            for line in f.read().splitlines():
                line = LIST_MARK.sub("", line).strip()
                if line and not any(n[1] == line for n in notes):
                    notes.append(["decided", line, "orchestrator"])
    except (IOError, OSError):
        pass
    for role in CHILD_ROLES:
        path = os.path.join(child_folder(job, role), "board.md" if role == "worker" else "report.md")
        if not fresh(path, role):
            continue
        try:
            with io.open(path, encoding="utf-8") as f:
                text = f.read()
        except (IOError, OSError):
            continue
        for title, kind in CHILD_NOTES:
            for line in (text_section(text, title) or "").splitlines():
                line = LIST_MARK.sub("", line).strip()  # only the list mark: `__init__` stays as written
                if line and line.lower() not in ("none", "-") and not any(n[1] == line for n in notes):
                    notes.append([kind, line, role])
    return flow, notes


def flow_now(flow):
    """The task the job's session is on now, or ""."""
    for t in (flow or {}).get("tasks") or []:
        if t["status"] == "in_progress":
            return t["content"]
    return ""


def job_now(job, pm, pm_report, alone):
    """What an open job does now, on one line ("" when nothing says): the PM's task in progress that
    names the job, then what its `waiting` report waits on, then its PM's board.md `## Now` line that names
    it. `alone`: it is the PM's only open job, so a task or Now line that names no job is its own."""
    def mine(line):
        return alone or re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(job), line)
    for t in (pm or {}).get("todos") or []:
        if t.get("status") == "in_progress" and t.get("content") and mine(t["content"]):
            return t["content"].strip()
    if pm_report.get("type") == "waiting" and (pm_report.get("on") or "").strip():
        return "waits on " + pm_report["on"].strip().strip("`")
    for line in (text_section((pm or {}).get("board") or "", "Now") or "").splitlines():
        line = LEAD.sub("", line).strip().rstrip("*_`").strip()
        if line and line.lower() not in ("none", "-") and mine(line):
            return re.sub(r"^%s\s*[:\-—]\s*" % re.escape(job), "", line)
    return ""


# the steps of a job, as the board shows them, and the one each plain step is on
STEPS = ["plan", "work", "review", "done"]
ANSWER_STEPS = ["plan", "answer", "done"]
STEP_AT = {"taking the request": 0, "planning": 0, "working": 1, "reviewing": 2}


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
        step = ("design" if os.path.isfile(os.path.join(oke_home(), "jobs", job, "design.md"))
                or info.get("design_waits") else "taking the request")
    elif phase == "planning":
        step = "planning"
    else:
        on = wait_target(pm_report) if pm_report.get("type") == "waiting" else ""
        reviewing = phase == "reviewing" or on.startswith("review subagent") or bool(
            re.match(re.escape(job) + r"-rv", on))
        step = "reviewing" if reviewing else "working"
    return step


def pm_quiet(state, key, now=None):
    """Whole minutes PM `key` has made no sign of life while it has an open job (the newest change of its
    report, board, usage and todo files, and its open jobs' reports), once that reaches the config's
    `quiet_minutes` (default 10); else None."""
    jobs = open_jobs(state, key)
    if not jobs:
        return None
    folder = pm_dir(key)
    paths = [os.path.join(folder, n) for n in ("report.md", "board.md", "usage.csv", "todos.json")]
    paths += [os.path.join(pm_job_dir(j), "report.md") for j in jobs]
    newest = 0
    for p in paths:
        try:
            newest = max(newest, os.path.getmtime(p))
        except OSError:
            pass
    if not newest:
        return None
    try:
        limit = float(load_config()["quiet_minutes"])
    except (TypeError, ValueError):
        limit = 10
    age = (time.time() if now is None else now) - newest
    return int(age // 60) if age >= limit * 60 else None


def quiet_words(minutes):
    """A quiet PM in the status text."""
    return ", quiet %dm" % minutes if minutes else ""


def board_node(role, name, key, record, agents, state=None):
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
            "quiet": pm_quiet(state or load_state(), key) if role == "pm" else None,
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
                      "board": "", "overdue": None, "cost": None, "todos": []})
    return nodes


def child_nodes(info, live):
    """The board's nodes for a job's worker and reviewer sessions: [{role, agent, alive, runtime}].
    `live`: {runtime name: its agents}, filled as needed (one agents call per runtime)."""
    out = []
    for role in ("worker", "reviewer"):
        rec = info.get(role)
        if not isinstance(rec, dict) or not rec.get("agent"):
            continue
        name = rec.get("runtime") or "bg"
        if name not in live:
            try:
                live[name] = runtime_named(name).agents()
            except (HerdrError, StateError):
                live[name] = []
        out.append({"role": role, "agent": rec["agent"], "runtime": name,
                    "alive": live_agent(rec, live[name]) is not None})
    return out


def board_tree(state, agents, only_key=None):
    tree = []
    done = board_done()
    live = {runtime().name: agents}  # the list in hand: no second call for the same runtime
    for key in all_keys(state):
        if only_key and key != only_key:
            continue
        if key not in state["pms"] and not any(pm_owns(j, key) and j.get("phase") not in DONE_PHASES
                                               for j in state["jobs"].values()):
            continue  # a removed PM's closed jobs: no line for it
        entry = state["pms"].get(key) or {}
        pm = entry.get("pm")
        node = board_node("pm", pm["agent"], key, pm, agents, state) if pm and pm.get("agent") else None
        alone = len(open_jobs(state, key)) == 1
        jobs = []
        for job in sorted(n for n, j in state["jobs"].items() if pm_owns(j, key)):
            info = state["jobs"][job]
            nodes = subagent_nodes(job, info)
            waiting = (pending_items(job, info) or [None])[0]
            pm_report = read_header(os.path.join(pm_job_dir(job), "report.md")) or {}
            subagent = any(n["status"] == "working" for n in nodes) or (
                pm_report.get("type") == "waiting" and "subagent" in str(pm_report.get("on") or ""))
            step = job_step(job, info, pm_report)
            steps, at = job_steps(step, is_answer(info))
            flow, notes = job_flow(job, step)
            now = "" if info.get("phase") in DONE_PHASES else job_now(job, node, pm_report, alone)
            if step in ("working", "reviewing") and flow_now(flow):
                now = flow_now(flow)  # what the worker (or reviewer) does, in its own words
            seq, _, report_at = pm_job_report(job)
            # when this step began: the PM's `waiting` report for it (planner, worker, review), else the phase
            since = report_at if pm_report.get("type") == "waiting" and pm_report.get("seq") == seq \
                and report_at else info.get("phase_at")
            jobs.append({"since": since,
                         "job": job, "phase": info.get("phase"), "agents": nodes,
                         "words": users_words(os.path.join(oke_home(), "jobs", job)), "step": step,
                         "summary": job_summary(os.path.join(oke_home(), "jobs", job)), "steps": steps, "at": at,
                         "now": now, "flow": flow, "notes": notes,
                         "result": job_result(os.path.join(oke_home(), "jobs", job))
                         if info.get("phase") == "done" else "",
                         "size": info.get("size"), "direct": bool(info.get("direct")),
                         "auto": bool(info.get("auto")),
                         "subagent": subagent,
                         "sessions": child_nodes(info, live),
                         "handover": info.get("handover") if info.get("phase") == "done" else None,
                         "pending": waiting["kind"] if waiting else None,
                         "note": info.get("note_at"),
                         "oke_rule": bool(waiting and waiting.get("oke_rule")),
                         # where it works: its worktree, or the path itself
                         "path": native_path((info.get("worktree") or {}).get("path") or info["path"])
                         if info.get("path") else "path?"})
        jobs.extend(board_done_jobs(key, set(state["jobs"]), done))
        if node and node["status"] == "dead" and not open_jobs(state, key):
            node["status"] = "off"  # nothing for it to do (its jobs are done): not stuck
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
        out.append({"since": None, "job": job, "phase": "done",
                    "agents": subagent_nodes(job, info, folder),
                    "words": users_words(folder), "step": "done", "summary": job_summary(folder),
                    "now": "", "result": job_result(folder),
                    "steps": steps, "at": at, "size": info.get("size"), "direct": bool(info.get("direct")),
                    "subagent": False, "pending": None,
                    "oke_rule": False, "archived": True,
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


QUESTION_KINDS = ("question", "blocked", "failed", "silent")
WAITING_WORDS = {"question": "your answer to a question",
                 "blocked": "your answer to a permission prompt", "failed": "your decision on a failure",
                 "silent": "your decision: the PM is silent"}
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


LEARNED_SHORT = 80  # characters of one learned fact the board shows


def board_lines(tree, full=False, learned=None):
    """The board as (depth, text) lines: what waits for the user, then per PM what it learned lately
    (`learned`: {pm: newest texts}) and each open job: its name and where it is, its goal, the
    user's words and its steps, the one it is on in brackets (`full`: also its path, agents, cost
    and tasks)."""
    learned = learned or {}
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
        out.append((depth, "%s %s: %s%s%s%s%s" % (
            n["role"], n["agent"], n["status"], ", report " + n["report"] if n.get("report") else "",
            ", waiting past its expected %s" % n["overdue"] if n.get("overdue") else "",
            quiet_words(n.get("quiet")),
            ", $%.2f" % n["cost"] if n.get("cost") else "")))
        for t in n.get("todos") or []:
            out.append((depth + 1, "%s %s" % (TODO_MARKS.get(t["status"], "o"), t["content"])))

    jobs = [j for repo in tree for j in repo["jobs"] if j["phase"] not in DONE_PHASES]
    questions = len([j for j in jobs if j.get("pending") in QUESTION_KINDS])
    out.append((0, u"To do for you: %d question%s" % (questions, "" if questions == 1 else "s")))
    for repo in tree:
        shown = [j for j in repo["jobs"] if j["phase"] != "failed"]  # a done job until the user clears it
        facts = learned.get(repo["name"])
        if not shown and not full and not facts:
            continue
        out.append((0, "PM %s" % repo["name"]))
        if facts:
            out.append((1, u"learned: %s" % u" · ".join(
                t if len(t) <= LEARNED_SHORT else t[:LEARNED_SHORT].rstrip() + u"…" for t in facts)))
        if full and repo["pm"]:
            agent(repo["pm"], 1)
        for job in shown:
            now = job.get("step") or job["phase"]
            if job.get("since") and job["phase"] != "done":
                now += u" · %s" % step_elapsed(time.time() - job["since"])
            if job.get("pending") == "blocked" and job.get("oke_rule"):
                now += ", blocked by an OKe rule"  # not a dialog: the orchestrator reports it
            elif job.get("pending") in WAITING_WORDS:
                now += ", waiting for %s" % WAITING_WORDS[job["pending"]]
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
    if not any(j["phase"] != "failed" for repo in tree for j in repo["jobs"]) and not any(repo["pm"] for repo in tree) \
            and not any(learned.get(repo["name"]) for repo in tree):
        return [(0, "no OKe agents yet")]
    if cut:
        out.append((0, FULL_HINT))
    return out


def cmd_board(args):
    """The board for hosts that cannot draw the mod's pane (SDK hosts)."""
    state = load_state()
    try:
        import learn  # imports basic: not at the top
        learned = learn.newest_learned(sys.modules[__name__], 3)
    except Exception:  # the board shows without it
        learned = {}
    lines = board_lines(board_tree(state, list_agents()), full=args.full, learned=learned)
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
    """One watcher round for a mod: who am I, new events, the board."""
    state = load_state()
    events, offset = read_events(args.events_from)
    out = {"role": None, "agent": None, "events": events,
           "events_offset": offset, "board": None}
    me, agents = whoami(state, args.pane, args.session)
    if me is not None:
        role, name, key, record = me
        out["role"], out["agent"] = role, name
        out["folder"] = agent_folder(role, name, key, record)
        out["home"] = oke_home()
        config = load_config()
        out["wiki"], out["theme"] = config["wiki_path"], config["theme"]
        out["statusline"] = config.get("statusline") is not False
        out["icons"] = config.get("icons") if config.get("icons") in ICON_SETS else "emoji"
        # a folder reached through a symbolic link has a second name (seen live: ~/.oke a link to
        # another disk): the mod reads a path under either as the one above
        out["aliases"] = path_aliases([out["home"], out["wiki"]])
        if role == "pm":
            # its work and review subagents, and what their rules need: where each job works and its phase
            out["subagents"] = job_subagents(state, key)
            out["job_info"] = dict((n, {"cwd": shown_path(job_cwd(state["jobs"][n])),
                                        "phase": state["jobs"][n].get("phase")})
                                   for n in open_jobs(state, key))
            out["reviewer_model"] = config["models"].get("reviewer", "opus")  # every review subagent's
            try:  # the status line's memory and learned-today of this PM; the tick goes on without them
                import learn  # imports basic: not at the top
                out["self"] = {"memory": learn.memory_use(sys.modules[__name__], name),
                               "today": learn.learned_today(sys.modules[__name__], name)}
            except Exception:
                out["self"] = None
        if role == "pm" and args.report_out:
            # the PM's own session tells the orchestrator (its turn ended)
            try:
                out["sent"] = report_out(name, key)
            except (OSError, StateError):
                out["sent"] = []  # the next turn's end sends it
        if role == "orchestrator":
            out["mail"] = take_orch_mail()  # what the PMs sent
            out["watch"] = watched_pms(state)  # the PMs its mod waits on
            daily_wiki_cleanup()  # at most once a day: pages nobody read for 30 days go to .archive/
            targets = [r for r in records(state) if r[0] == "pm"]
        elif role == "pm":
            targets = [r for r in records(state) if r[0] == "orchestrator" and runtime().owns_orchestrator]
        else:
            targets = []
        for t_role, t_name, t_key, t_rec in targets:
            a = live_agent(t_rec, agents)
            if a and not t_rec.get("session") and session_of(a):  # spawn could not see it yet
                update_record(t_role, t_key, t_name, {"session": session_of(a)})
        if args.board and role in ("orchestrator", "pm"):
            out["board"] = board_tree(state, agents, key if role == "pm" else None)
    elif args.board:
        # a plain session's board: every PM's jobs. whoami lists no agents for a pane it has no record of,
        # and without them every PM would read dead
        out["board"] = board_tree(state, agents or list_agents())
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
            if info.get("phase") not in (None, "done", "failed"):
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
        # (a question for the user): leave it, fail only the jobs owing one. The orchestrator has none.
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
        forget_gone_tabs(places())
    else:
        # outside the runtime's terminals nothing can be claimed or started, but the
        # state still answers (as `oke board` does); liveness unknown if unreachable
        try:
            herdr_info = ([], list_agents())
        except HerdrError:
            herdr_info = ([], None)
    with locked():
        code, result = status_locked(args, herdr_info)
    tab = result.pop("_name_tab", None)
    if tab and hasattr(runtime(), "name_tab"):
        try:
            runtime().name_tab(tab, ORCH_TAB)
        except HerdrError:
            pass  # only its name: the orchestrator works without it
    for key in result.pop("_move", []):
        # one copy of each PM: stopped where it ran, then resumed here (an open job) with its conversation
        try:
            how = pm_running(key) if open_jobs(load_state(), key) else ("moved" if retire_other_pm(key) else None)
            result["pms"][key]["pm"] = "alive" if how in ("alive", "resumed", "spawned") else how or "dead"
        except StateError as e:
            result["pms"][key]["pm"] = "dead"
            result["pms"][key]["why"] = str(e)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


def forget_gone_tabs(rt):
    """Drop the recorded worktree tabs and workspaces herdr no longer has (it restarted, or they
    closed): herdr reuses ids, so a later tab or workspace with one of them, maybe the user's, is
    never taken for OKe's. Run at `oke status` (the orchestrator's start)."""
    try:
        jobs = load_state()["jobs"]
    except StateError:
        return  # unreadable: `oke status` recovers it, and tabs are checked at the next start
    if not any((j.get("worktree") or {}).get("tabs") or (j.get("worktree") or {}).get("id")
               for j in jobs.values() if j.get("phase") not in DONE_PHASES):
        return  # no tab or workspace recorded: nothing to ask herdr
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
            if wt.get("id") and ":t" not in wt["id"] and wt["id"] not in present:
                j["worktree"]["id"] = None  # a workspace gone; its folder stays the job's
                changed = True
            if tabs is None:
                continue
            kept = [t for t in tabs if t in present]
            if kept != wt.get("tabs"):
                j["worktree"]["tabs"] = kept
                changed = True
        if changed:
            save_state(state)


def own_session(pane, agents):
    """The Claude Code session of the orchestrator in `pane`, as herdr knows it."""
    found = {}
    for a in agents:
        if a.get("pane_id") == pane and session_of(a):
            found["session"] = session_of(a)
    return found


def status_locked(args, herdr_info):
    state = load_state(recover=True)
    result = {"herdr": {"inside": runtime().inside(), "missing": []},
              "state_recovered": bool(state.get("_recovered")),
              "orchestrator_conflict": None, "pms": {}, "jobs": {}, "kept_worktrees": []}
    # every key above (and in each job below) is always there: empty, false or null when it has nothing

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
        elif result["pms"].get(key, {}).get("pm") == "alive":
            cls = "alive"
        else:
            cls = "disconnected" if dead == "dead" else "unknown"
        result["jobs"][name] = {"phase": job.get("phase"), "class": cls, "pm": key,
                                "path": job.get("path"),
                                "pm_seq": pm_job_report(name)[0],
                                "pm_job_dir": pm_job_dir(name).replace("\\", "/"),
                                "size": job.get("size"), "direct": bool(job.get("direct")),
                                "base": job.get("base"),
                                # its own worktree, once the PM made one
                                "worktree": (job.get("worktree") or {}).get("path"),
                                # its work and review subagents: id, type, live or ended
                                "subagents": dict((i, {"type": r.get("type"), "live": not r.get("ended")})
                                                  for i, r in (job.get("subagents") or {}).items()
                                                  if isinstance(r, dict))}

    here = runtime().whoami()
    recorded = state["orchestrator"].get("pane")
    orch = state["orchestrator"]
    theirs = orch.get("session") or (recorded[len("session:"):] if (recorded or "").startswith("session:") else None)
    mine = os.environ.get("CLAUDE_CODE_SESSION_ID")
    # this session's own places: its runtime place, its session, and the herdr pane it runs in (a record
    # from before PMs ran in the background holds that pane; its session id may differ after /clear or a
    # resume). An orchestrator recorded at one of them is this one, never another.
    own = set(p for p in (here, "session:" + mine if mine else None, os.environ.get("HERDR_PANE_ID")) if p)
    if theirs and mine and theirs != mine and recorded not in own and session_live(theirs):
        result["orchestrator_conflict"] = recorded
    there = [a for a in agents if a.get("pane_id") == recorded and recorded not in own]
    # herdr pane ids come back after a herdr restart: with a known name or session, the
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
            state["orchestrator"].update(own_session(here, agents))
            if os.environ.get("CLAUDE_CODE_SESSION_ID"):  # the caller's own session, which herdr may not know yet
                state["orchestrator"]["session"] = os.environ["CLAUDE_CODE_SESSION_ID"]
            if not any(a.get("pane_id") == here and a.get("name") == ORCH_NAME for a in agents):
                state["orchestrator"]["agent"] = None
            changed = True
            result["_name_tab"] = here  # its tab is named oke, after the lock (a slow call)
        for key in sorted(state["pms"]) if not code else []:
            if other_era((state["pms"][key] or {}).get("pm") or {}):
                result.setdefault("_move", []).append(key)  # moved after the lock (slow calls)
                result["pms"][key]["pm"] = "moved"  # not dead: it comes back here with its conversation
                for name, j in result["jobs"].items():
                    if j.get("pm") == key and j.get("class") in ("disconnected", "unknown"):
                        j["class"] = "alive"
    if changed or state.get("_recovered"):
        save_state(state)
    result["kept_worktrees"] = kept_worktrees() or []
    return code, result


# ---------------------------------------------------------------- job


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


JOB_COMMANDS = {}  # actions with a function of their own (filled after their definitions)


def cmd_job(args):
    if args.action in JOB_COMMANDS:
        return JOB_COMMANDS[args.action](args)
    if args.action == "tell":
        return cmd_job_flush(args) if args.flush else cmd_job_tell(args)
    if args.action == "handover":
        return cmd_job_handover(args)
    if args.action == "subagent-ok":
        info = load_state()["jobs"].get(args.slug) or {}
        print(json.dumps({"job": args.slug, "ok": bool(info.get("work_failed"))}))
        return 0
    if args.action in ("work", "review", "verdict", "worked"):
        return {"work": cmd_job_work, "review": cmd_job_review, "verdict": cmd_job_verdict,
                "worked": cmd_job_worked}[args.action](args)
    if args.action == "dismiss":  # the user's click on the board's X
        return dismiss_job(args.slug)
    if args.action == "subagent":
        return record_subagent(args)
    if args.action == "new" and getattr(args, "intake", None):
        return new_with_intake(args)
    if args.action == "cancel":
        # only the user gives a job up: seen live, an orchestrator that could not finish a job
        # cancelled it by itself and told the user it was done
        state = load_state()
        me = calling_agent(state)
        if me and me[0] != "orchestrator":
            return fail("only the user gives a job up, through the orchestrator: report `question` (or "
                        "`blocked`) for the job and the user decides")
        with locked():
            code = job_locked(args)
        if code:
            return code
        return drop_mail_out(args.slug, load_state()["jobs"][args.slug].get("pm"))
    return move_job(args)


def move_job(args):
    """The rest of `oke job` (code that finishes a job calls it itself)."""
    key = None
    if args.action == "archive":
        key = (load_state()["jobs"].get(args.slug) or {}).get("pm")
    if args.action == "archive":
        open_phase = archive_refusal(args.slug, load_state())
        if open_phase:
            return fail(open_phase)
    if args.action == "archive" and key:
        drop_job_mail(args.slug, key)  # before the folder moves, outside the state lock
    if args.action == "archive" or (args.action == "clean" and (
            load_state()["jobs"].get(args.slug) or {}).get("phase") in DONE_PHASES):
        stop_children(args.slug)
    if args.action == "clean":  # runtime and git, and only a finished job: no state lock
        return clean_job(args.slug, args.force)
    with locked():
        code = job_locked(args)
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
GIVE_PHASE = {"plan": "planning"}
GIVE_KINDS = ("design", "plan", "answer", "curate")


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
    if kind in ("design", "plan"):
        details.append(u"intake: %s" % intake.replace("\\", "/"))
        design = os.path.join(oke_home(), "jobs", job, "design.md")
        if os.path.isfile(design):
            details.append(u"design: %s" % design.replace("\\", "/"))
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
    return seq, path


def orchestrator_pane(state):
    """The orchestrator's herdr pane (PM tabs open in its workspace), or None."""
    pane = (state.get("orchestrator") or {}).get("pane") or ""
    if ":" in pane and not pane.startswith("session:"):
        return pane
    return None


def pm_running(pm):
    """Make sure PM `pm` runs: alive, or started again: with its last session's conversation (`--resume`)
    while it has an open job, else a fresh session (its first prompt and inbox). Returns how; raises
    StateError with what to tell the user."""
    state = load_state()
    if other_era((state["pms"].get(pm) or {}).get("pm") or {}):
        if not retire_other_pm(pm):
            raise StateError("PM %s still runs in %s and could not be stopped there: stop it, then try again"
                             % (pm, record_runtime((state["pms"].get(pm) or {}).get("pm") or {})))
        state = load_state()
    if pm_alive(state, pm):
        return "alive"
    flush_told(pm, "it died")
    old = (state["pms"].get(pm) or {}).get("pm") or {}
    old_pane, old_terminal = old.get("pane"), old.get("terminal")
    last = ((state["pms"].get(pm) or {}).get("pm") or {}).get("session")
    resume = last if last and open_jobs(state, pm) else None
    if not os.path.isdir(pm_dir(pm)):
        os.makedirs(pm_dir(pm))
    try:
        os.remove(os.path.join(pm_dir(pm), "api-retry.json"))  # the dead process's retry
    except OSError:
        pass
    place = runtime().place_for_pm(pm_dir(pm), pm, orchestrator_pane(state))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code, _ = quietly(cmd_spawn, argparse.Namespace(
            assignment=os.path.join(pm_dir(pm), "assignment.md"), pane=place, split_from=None, resume=resume))
    if code and resume:
        if "agent name in use" in err.getvalue() or agent_named((
                (load_state()["pms"].get(pm) or {}).get("pm") or {}).get("agent") or pm):
            # another hand-off started it, or the resumed session showed up late: never a second copy
            return "alive" if "agent name in use" in err.getvalue() else "resumed"
        log_feedback("dead", "PM %s could not be resumed (%s): started fresh" % (pm, err.getvalue().strip()[:200]), pm)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _ = quietly(cmd_spawn, argparse.Namespace(
                assignment=os.path.join(pm_dir(pm), "assignment.md"), pane=place, split_from=None, resume=None))
        resume = None
    if code:
        said = err.getvalue()
        held = place_holds_agent(place, ((load_state()["pms"].get(pm) or {}).get("pm") or {}).get("agent") or pm)
        if "stopped at a dialog" not in said and "removed while it started" not in said and held is False:
            # the place was made for this start (place_for_pm makes a new tab, pane or workspace every
            # time): a failed claude left in it piles up tabs (seen live: four calcpm tabs). It stays at a
            # dialog, for the user to answer, and when an agent runs there or under the PM's name (the start
            # only looked failed) or the runtime cannot say (a closed PM is worse than a spare tab)
            try:
                runtime().close(place)
            except HerdrError:
                pass
        if pm_alive(load_state(), pm):  # another hand-off started it meanwhile
            return "alive"
        raise StateError("PM %s could not be started: %s" % (pm, err.getvalue().strip() or "spawn failed"))
    close_dead_place(old_pane, old_terminal, place)
    return "resumed" if resume else "spawned"


def close_dead_place(pane, terminal, new):
    """A dead PM's old tab, once it runs again elsewhere (a new tab, as a killed claude leaves its shell
    unusable): closed when it is still that PM's terminal (herdr gives pane ids out again, a terminal id
    never) and no agent runs in it (best effort)."""
    rt = runtime()
    if not pane or not terminal or pane == new or rt.name != "herdr":
        return
    try:
        if rt.place_exists(pane) and rt.place_id(pane) == terminal                 and not any(a.get("pane_id") == pane for a in rt.agents()):
            rt.close(pane)
    except HerdrError:
        pass


def give_lock(job):
    """The lock one hand-off of `job` holds from its checks to its message: a second `job give` at the same
    moment sees what the first one did."""
    return locked("give-%s" % job, timeout=120)


def give_job(job, kind, text):
    """Hand `kind` of `job` to its PM: the phase the kind belongs to, its assignment with the next seq,
    the PM running, and the message."""
    with give_lock(job):
        return give_job_locked(job, kind, text)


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
    if kind in ("design", "plan"):
        message += intake_in_message(job)
    return message


def intake_in_message(job):
    """What a plan's message says of the job's intake and path: the intake itself when short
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
    known = u" Its path: %s; direct: %s." % (
        (info.get("path") or "none").replace("\\", "/"), bool(info.get("direct")))
    if body is None:
        return known
    flat = u"; ".join(" ".join(line.split()) for line in body.splitlines() if line.strip())
    if len(flat) <= INTAKE_IN_MESSAGE:
        return u" Its intake: %s." % flat + known
    return u" Its intake is long: read %s." % intake.replace("\\", "/") + known


def wake_other_jobs(pm, job):
    """A PM started again for `job`: its other open jobs lost their subagents with the old session, and
    their `waiting` reports wait on nothing. Each gets `continue`."""
    state = load_state()
    for name in sorted(open_jobs(state, pm)):
        if name == job:
            continue
        seq, header, _ = pm_job_report(name)
        if seq is None or state["jobs"][name].get("sent_seq") != seq:
            continue  # nothing handed over yet: its own hand-off tells the PM
        if header.get("seq") == seq and header.get("type") in FINAL_TYPES:
            continue
        queue_mail(pm, "oke", "Job %s: continue" % name)


def give_job_locked(job, kind, text):
    """give_job, its caller holding give_lock(job)."""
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
    phase = GIVE_PHASE.get(kind)
    old = (read_header(os.path.join(pm_job_dir(job), "assignment.md")) or {}).get("seq")
    kinds = send_kinds(phase or info.get("phase"), old + 1 if isinstance(old, int) else 1, info.get("sent_seq"))
    if kinds is not None and kind not in kinds:
        # checked before anything is written: an assignment its message cannot carry would sit unsent
        return fail("job %s (phase %s) takes %s now, not `kind: %s`: nothing written" % (
            job, info.get("phase"), " or ".join("`kind: %s`" % k for k in kinds if k) or "no assignment", kind))
    if phase and info.get("phase") != phase:
        with locked():
            code = job_locked(argparse.Namespace(action="phase", slug=job, phase=phase))
        if code:
            return code  # refused (the reason is on stderr): nothing written
    waits = ("plan_waits", "plan_later") + (("design_waits", "design_later") if kind in ("plan", "design") else ())
    if any(info.get(k) for k in waits):  # a new step: the plan (the design) waits no more
        with locked():
            current = load_state()
            for k in waits:
                current["jobs"][job].pop(k, None)
            save_state(current)
    seq, path = give_assignment(job, kind, text)
    shown = path.replace("\\", "/")
    message = hand_off_message(job, seq, shown, kind, text)
    first = never_started(load_state(), info["pm"]) is not None
    if first:  # queued before it starts: its first prompt carries it
        code, _ = quietly(cmd_send, argparse.Namespace(agent=info["pm"], job=job, text=[message], session=None,
                                                       unstarted=True))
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
        code, _ = quietly(cmd_send, argparse.Namespace(agent=info["pm"], job=job, text=[message], session=None))
        if code:
            return code
    if started in ("spawned", "resumed"):
        wake_other_jobs(info["pm"], job)
    print(json.dumps({"job": job, "kind": kind, "seq": seq, "phase": load_state()["jobs"][job].get("phase"),
                      "pm": info["pm"], "pm_started": started, "assignment": shown}, ensure_ascii=False))
    return 0


def cmd_give(args):
    """`job give`: the orchestrator's whole hand-off of one step to the job's PM."""
    text = stdin_text() if args.text == "-" else args.text
    return give_job(args.slug, args.kind, text)


def cmd_finish(args):
    """`job finish`: a finished job's phase done, then its archive (only once done took). A job that changed
    code in git waits for the user's handover choice instead (`job handover`); once the change it was given
    back for is delivered (a PR, a merge, a commit), it is archived."""
    info = load_state()["jobs"].get(args.slug) or {}
    code = cmd_job(argparse.Namespace(action="phase", slug=args.slug, phase="done"))
    if code:
        return code
    kind = info.get("handover")
    if hands_over(info) and kind in (None, "waiting", "later", "revise", "pr"):
        with locked():
            state = load_state()
            if args.slug in state["jobs"]:
                state["jobs"][args.slug]["handover"] = "waiting"
                save_state(state)
        out = handover_choices(args.slug, load_state()["jobs"][args.slug])
        print(json.dumps({"job": args.slug, "phase": "done", "handover": out}, ensure_ascii=False))
        return 0
    st = branch_state(args.slug, info) if kind in ("merge", "merge-reviewed", "pr-merge") else None
    code = cmd_job(argparse.Namespace(action="archive", slug=args.slug))
    if code == 0 and st and st.get("branch"):
        # merged: its worktree and branch go. A squash merge leaves the branch unmerged in git's eyes: it is
        # deleted when main holds every file the branch changed as the branch has it
        wt = native_path((info.get("worktree") or {}).get("path") or "")
        force = not st.get("uncommitted") and not (wt and os.path.isdir(wt) and worktree_changed(wt)) \
            and squash_merged(native_path(info.get("path") or ""), st["main"], st["branch"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            done, _ = quietly(lambda job: clean_job(job, force), args.slug)
        print(json.dumps({"job": args.slug, "cleaned": done == 0,
                          "why": err.getvalue().strip() or None}, ensure_ascii=False))
    return code


def squash_merged(cwd, main, branch):
    """Does `main` hold every file `branch` changed, as the branch has it?"""
    if not cwd or not main or not branch:
        return False
    code, base = git_out(cwd, "merge-base", main, branch)
    if code != 0 or not base.strip():
        return False
    code, names = git_names(cwd, "diff", "--name-only", base.strip(), branch)
    if code != 0 or not names:
        return False
    # every name as a literal path: a pathspec that matches nothing would compare nothing
    return git_out(cwd, "--literal-pathspecs", "diff", "--quiet", main, branch, "--", *names)[0] == 0


def hands_over(info):
    """Does a finished job wait for the user's handover choice: it changed code in git (not an answer, not a
    folder outside git)?"""
    return bool(info.get("git_key")) and not info.get("direct") and not is_answer(info)


HANDOVER_KEYS = ("revise", "pr", "merge", "merge-reviewed", "commit", "commit-push", "pr-view", "pr-merge",
                 "clean", "later")
HANDOVER_LABELS = {
    "revise": "Ask for changes (same job and worker, reviewed again)",
    "pr": "Commit, push and open a pull request (the worktree stays until it merges)",
    "merge": "Commit and merge into main now (then push, and clean the worktree)",
    "merge-reviewed": "Merge main into the job first, review again, then merge into main",
    "commit": "Commit the job's files here",
    "commit-push": "Commit the job's files here and push",
    "pr-view": "Show the pull request",
    "pr-merge": "Merge the pull request",
    "clean": "Clean up (worktree, branch, sessions)",
    "later": "Decide later (the job stays waiting; nothing is asked again)",
}
HANDOVER_TEXT = {
    "revise": "The user wants changes to the finished job: {text}\nSend them to the job's worker (it still runs, or "
              "`$OKE job work {job}` resumes it). It works and gets its review as before. Report done again.",
    "pr": "The user chose: open a pull request. Have the job's worker commit the job's changes (only the job's files; "
          "the author is the repository's git identity, and with none report `question` asking the user for one), "
          "push branch oke/{job} (never force), and open a pull request with `gh pr create` (title and body from the "
          "job's done report). Keep the worktree. Report done with the pull request's URL.",
    "merge": "The user chose: merge into main now. Have the job's worker commit the job's changes (only the job's "
             "files; the author is the repository's git identity, none: report `question`), then squash-merge "
             "oke/{job} into the main branch without disturbing the user's checkout: when the checkout is on the main "
             "branch and clean, merge there; else update the remote's main only and say so in the report. Push the "
             "main branch (never force). Before the push, run the project's full test suite on the merged result: "
             "any failure, stop (push nothing, keep the worktree and the branch) and report `question` with the "
             "failures. On a conflict stop and report `question` with the options: merge main into "
             "the job first and review again / open a pull request instead. Report done with the merge commit.",
    "merge-reviewed": "The user chose: bring main into the job, review, then merge. Have the job's worker commit the "
                      "job's changes, merge the main branch into oke/{job} and resolve any conflict, then run "
                      "`$OKE job review {job}` again (the reviewer decides whether to run the tests again). After "
                      "the pass, merge into main as for a plain merge (squash, never disturbing the user's checkout, "
                      "run the full test suite on the merged result before the push: any failure, stop, push "
                      "nothing, keep the worktree and branch and report `question`; push main, never force). Report "
                      "done with the merge commit.",
    "commit": "The user chose: commit the job's changes here. Have the job's worker commit only the job's files (the "
              "author is the repository's git identity, none: report `question`). Report done with the commit.",
    "commit-push": "The user chose: commit and push. Have the job's worker commit only the job's files (the author is "
                   "the repository's git identity, none: report `question`), then push the current branch (never "
                   "force). Report done with the commit.",
    "pr-merge": "The user chose: merge the pull request {pr}. Merge it with `gh pr merge --squash` (never with an "
                "admin override). Report done with the result.",
}


def default_branch(cwd):
    code, ref = git_out(cwd, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if code == 0 and ref.strip():
        return ref.strip().split("/", 1)[-1]
    for name in ("main", "master"):
        if git_out(cwd, "rev-parse", "-q", "--verify", "refs/heads/" + name)[0] == 0:
            return name
    return "main"


def branch_state(job, info):
    """What the finished job's change is now: {in_place, branch, main, uncommitted, ahead, pushed, pr, merged}."""
    cwd = native_path(job_cwd(info) or "")
    wt = (info.get("worktree") or {}).get("path")
    out = {"in_place": not wt, "branch": None, "main": None, "uncommitted": False, "ahead": 0, "pushed": False,
           "pr": None, "merged": False}
    if not cwd or not os.path.isdir(cwd):
        return out
    files = [] if wt else (info.get("review_files") or [])
    code, st = git_out(cwd, "status", "--porcelain", "--", *files) if files else git_out(cwd, "status", "--porcelain")
    # every file git shows counts: what is no work belongs in the repository's .gitignore, never in a list here
    out["uncommitted"] = code == 0 and any(line.strip() for line in st.splitlines())
    if not wt:
        return out
    branch = "oke/%s" % job
    main = default_branch(cwd)
    out.update(branch=branch, main=main)
    code, n = git_out(cwd, "rev-list", "--count", "%s..%s" % (main, branch))
    out["ahead"] = int(n.strip()) if code == 0 and n.strip().isdigit() else None  # None: main unknown
    out["pushed"] = git_out(cwd, "rev-parse", "-q", "--verify", "refs/remotes/origin/" + branch)[0] == 0
    out["merged"] = out["ahead"] == 0 and not out["uncommitted"] and bool(info.get("worked") or info.get("reviewed"))
    if out["pushed"] and shutil.which("gh"):
        try:
            got = subprocess.run(["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "url",
                                  "--limit", "1"], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=30)
            rows = json.loads(got.stdout.decode("utf-8", "replace") or "[]")
            out["pr"] = rows[0]["url"] if rows else None
        except (OSError, ValueError, subprocess.SubprocessError, KeyError, IndexError):
            pass
    return out


def handover_line(st):
    if st["in_place"]:
        return "in place: %s" % ("uncommitted changes" if st["uncommitted"] else "nothing left to commit")
    if st["pr"]:
        return "branch %s: pull request open (%s)" % (st["branch"], st["pr"])
    if st["merged"]:
        return "branch %s: already in %s" % (st["branch"], st["main"])
    bits = ["%d commit%s ahead of %s" % (st["ahead"], "" if st["ahead"] == 1 else "s", st["main"])
            if st["ahead"] is not None else "no branch %s to compare with" % st["main"]]
    if st["uncommitted"]:
        bits.append("uncommitted changes")
    bits.append("pushed" if st["pushed"] else "not pushed")
    return "branch %s: %s" % (st["branch"], ", ".join(bits))


def handover_choices(job, info):
    """The handover question for a finished job: one line of where its change is, and the choices (always the
    same list; only an open pull request, an already merged branch, or a job in place changes it)."""
    st = branch_state(job, info)
    if st["in_place"]:
        keys = ["revise", "commit", "commit-push", "later"] if st["uncommitted"] else ["revise", "clean", "later"]
    elif st["pr"]:
        keys = ["revise", "pr-view", "pr-merge", "later"]
    elif st["merged"]:
        keys = ["clean", "later"]
    else:
        keys = ["revise", "pr", "merge", "merge-reviewed", "later"]
    notes = [{"kind": n[0], "text": n[1]} for n in job_flow(job, "done")[1]]
    return {"state": handover_line(st), "pr": st["pr"], "notes": notes,
            "choices": [{"key": k, "label": HANDOVER_LABELS[k]} for k in keys]}


def cmd_job_handover(args):
    """`job handover <job>`: the handover question; `job handover <job> <choice> [--text -]`: the user's choice.
    Delivering a change (commit, push, PR, merge) is the job's PM's and worker's: the job opens again for it."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s (an archived job is handed over already)" % args.slug)
    if info.get("phase") != "done" or not info.get("handover"):
        return fail("job %s does not wait for a handover (phase %s)" % (args.slug, info.get("phase")))
    if not args.choice:
        print(json.dumps(dict(handover_choices(args.slug, info), job=args.slug), ensure_ascii=False))
        return 0
    offered = [c["key"] for c in handover_choices(args.slug, info)["choices"]]
    if args.choice not in offered:
        return fail("job %s offers %s now, not %s (`job handover %s` shows where its change is)"
                    % (args.slug, ", ".join(offered), args.choice, args.slug))
    if args.choice == "later":
        with locked():
            state = load_state()
            state["jobs"][args.slug]["handover"] = "later"
            save_state(state)
        stop_children(args.slug)  # nothing to do for days: `job work` resumes the worker when asked
        print(json.dumps({"job": args.slug, "handover": "later"}))
        return 0
    if args.choice == "pr-view":
        print(json.dumps({"job": args.slug, "pr": handover_choices(args.slug, info)["pr"]}))
        return 0
    if args.choice == "clean":
        code = cmd_job(argparse.Namespace(action="archive", slug=args.slug))
        if code or not (info.get("worktree") or {}).get("path"):
            return code  # in place: nothing more to remove
        return cmd_job(argparse.Namespace(action="clean", slug=args.slug, force=False))
    text = (stdin_text() if args.text == "-" else args.text or "").strip()
    if args.choice == "revise" and not text:
        return fail("revise needs the user's words (--text, or --text - with them on stdin)")
    message = HANDOVER_TEXT[args.choice].format(job=args.slug, text=text,
                                                pr=handover_choices(args.slug, info)["pr"] or "")
    if args.choice != "revise" and text:
        message += "\nThe user's words: %s" % text
    pm = info.get("pm")
    if not pm or pm not in state["pms"]:
        return fail("job %s has no PM to deliver it: add one (`pm add`) and give it the job, or choose clean"
                    % args.slug)
    with locked():
        state = load_state()
        j = state["jobs"][args.slug]
        before = j.get("handover")
        j["phase"] = "working"  # open again for the change the user chose
        j["handover"] = args.choice
        save_state(state)
    code = give_job(args.slug, "answer", message)
    if code:
        with locked():  # nothing was written for the PM: the job waits again, as it was
            state = load_state()
            j = state["jobs"].get(args.slug)
            if j is not None and j.get("sent_seq") == info.get("sent_seq"):
                j["phase"] = "done"
                j["handover"] = before
                save_state(state)
    return code


def finish_by_code(job):
    """A done job's `job finish`, run by OKe for the orchestrator: (True, the report's text) or
    (False, why). Only for an answer job."""
    body = report_body(os.path.join(pm_job_dir(job), "report.md")).strip()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code, _ = quietly(move_job, argparse.Namespace(action="phase", slug=job, phase="done", decision=None))
        if code == 0:
            code, _ = quietly(move_job, argparse.Namespace(action="archive", slug=job, decision=None))
    return (True, body) if code == 0 else (False, err.getvalue().strip() or "refused")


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
    """What keeps plan.md from starting the job's work (fixed reasons), or []."""
    info = state["jobs"][job]
    if not os.path.isfile(os.path.join(oke_home(), "jobs", job, "plan.md")):
        return ["there is no plan.md"]
    out = []
    if not info.get("path"):
        out.append("the job has no path (`path:` in plan.md's header, or `$OKE job path %s <path>`)" % job)
    return out


def cmd_planned(args):
    """`job planned`: the PM wrote plan.md. OKe records its path (the header's `path:`) and size (Approach's
    first line), checks that the plan names a path, and either keeps the job waiting for the user's approval
    (`plan_waits`: the user asked to see the plan, `show_plan`) or moves it to working: the PM goes on with the
    work in the same turn."""
    info = load_state()["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    if info.get("phase") not in ("intake", "planning"):
        return fail("job %s is past planning (phase %s): `job planned` is for a plan the PM was asked for"
                    % (args.slug, info.get("phase")))
    plan_md = os.path.join(oke_home(), "jobs", args.slug, "plan.md")
    if not os.path.isfile(plan_md):
        return fail("write $OKE_HOME/jobs/%s/plan.md first" % args.slug)
    if no_change_plan(plan_md):
        return fail("job %s: its plan.md changes nothing, so it is an answer, not a plan. Run `$OKE job answer %s` "
                    "and report done with the answer" % (args.slug, args.slug))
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
    if info.get("answer"):
        return fail("job %s is an answer: it has no size (`job answer %s --undo` while it plans, if it needs a "
                    "change after all)" % (args.slug, args.slug))
    if size != info.get("size"):
        with locked():
            state = load_state()
            state["jobs"][args.slug]["size"] = size  # an older research size is replaced too
            save_state(state)
    state = load_state()
    problems = plan_problems(args.slug, state)
    if problems:
        return fail("job %s: plan.md cannot start the work yet: %s. Fix it, then run this again"
                    % (args.slug, "; ".join(problems)))
    questions = plan_section(args.slug, u"Questions for the user").strip()
    if questions and not questions.lower().lstrip("`*- ").startswith("none"):
        print(json.dumps({"job": args.slug, "seq": seq, "size": size, "reported": False,
                          "note": "its Questions for the user are not none: report `question` with them"},
                         ensure_ascii=False))
        return 0
    # a job from before designs (no design.md) keeps its plan approval
    go = bool(state["jobs"][args.slug].get("auto")) or (
        not state["jobs"][args.slug].get("show_plan")
        and os.path.isfile(os.path.join(oke_home(), "jobs", args.slug, "design.md")))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        with locked():
            code = 0
            if (load_state()["jobs"].get(args.slug) or {}).get("phase") == "intake":
                code = job_locked(argparse.Namespace(action="phase", slug=args.slug, phase="planning"))
            if code == 0 and go:
                code = job_locked(argparse.Namespace(action="phase", slug=args.slug, phase="working"))
            elif code == 0:
                current = load_state()
                current["jobs"][args.slug]["plan_waits"] = time.time()  # the user approves it first
                current["jobs"][args.slug].pop("plan_later", None)
                save_state(current)
    if code:
        sys.stderr.write(err.getvalue())
        return code
    if not go:
        print(json.dumps({"job": args.slug, "phase": "planning", "size": size, "waits": "approval",
                          "next": "the user approves the plan first: report done (`## Summary`: the plan in one or two "
                                  "lines), tell the orchestrator (`job tell`) and start no work. The orchestrator "
                                  "sends you the approval, or the user's changes as a new `kind: plan`"},
                         ensure_ascii=False))
        return 0
    print(json.dumps({"job": args.slug, "phase": "working", "size": size}, ensure_ascii=False))
    return 0


def cmd_job_auto(args):
    """`job auto <job> [--off]`: the user said not to ask for this job. Its plan goes to work unapproved and the
    orchestrator answers its questions itself (the recommended option), noting each with `job decided`."""
    with locked():
        state = load_state()
        info = state["jobs"].get(args.slug)
        if info is None:
            return fail("unknown job %s" % args.slug)
        info["auto"] = not args.off
        save_state(state)
    out = {"job": args.slug, "auto": not args.off}
    if not args.off and info.get("plan_waits") and info.get("phase") == "planning":
        out["note"] = "its plan waits for approval already: `job approve %s`" % args.slug
    elif not args.off and info.get("design_waits"):
        out["note"] = "its design waits for approval already: `job approve %s`" % args.slug
    print(json.dumps(out))
    return 0


def cmd_job_design(args):
    """`job design <job>`: the orchestrator wrote the job's design.md and its PM read it: the design waits for
    the user's approval (a `design` item in the queue until `job approve`)."""
    with locked():
        state = load_state()
        info = state["jobs"].get(args.slug)
        if info is None:
            return fail("unknown job %s" % args.slug)
        if info.get("phase") != "intake":
            return fail("job %s is past its design (phase %s)" % (args.slug, info.get("phase")))
        if not os.path.isfile(os.path.join(oke_home(), "jobs", args.slug, "design.md")):
            return fail("write $OKE_HOME/jobs/%s/design.md first" % args.slug)
        info["design_waits"] = time.time()
        info.pop("design_later", None)
        save_state(state)
    print(json.dumps({"job": args.slug, "waits": "approval",
                      "design": os.path.join(oke_home(), "jobs", args.slug, "design.md").replace("\\", "/")}))
    return 0


def cmd_job_approve(args):
    """`job approve <job> [--show-plan] [--later] [--text -]`: the user approved the job's design (the PM gets
    `kind: plan`; `--show-plan`: the user reviews the plan too) or its plan (the job goes to work and its PM
    gets the word). `--later`: the user decides later."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job %s" % args.slug)
    note = ((stdin_text() if args.text == "-" else args.text) or "").strip() if args.text else ""
    noted = "\n\nThe user's note with the approval:\n%s" % note if note else ""
    if info.get("design_waits"):
        if args.later:
            with locked():
                state = load_state()
                state["jobs"][args.slug]["design_later"] = time.time()
                save_state(state)
            print(json.dumps({"job": args.slug, "later": True}))
            return 0
        design = os.path.join(oke_home(), "jobs", args.slug, "design.md").replace("\\", "/")
        with locked():
            state = load_state()
            j = state["jobs"][args.slug]
            if args.show_plan:
                j["show_plan"] = True
            else:
                j.pop("show_plan", None)
            save_state(state)
        code = give_job(args.slug, "plan", "The user approved the design: %s. Plan it.%s%s" % (
            design, " The user reviews the plan before the work starts." if args.show_plan else "", noted))
        if code == 0:  # refused: the design still waits for its approval
            with locked():
                state = load_state()
                state["jobs"][args.slug].pop("design_waits", None)
                state["jobs"][args.slug].pop("design_later", None)
                save_state(state)
        return code
    if not (info.get("phase") == "planning" and info.get("plan_waits")):
        return fail("job %s has no design or plan waiting for approval (phase %s)" % (args.slug, info.get("phase")))
    if args.show_plan:
        return fail("--show-plan is for a design's approval: job %s's plan waits now" % args.slug)
    if args.later:
        with locked():
            state = load_state()
            state["jobs"][args.slug]["plan_later"] = time.time()
            save_state(state)
        print(json.dumps({"job": args.slug, "later": True}))
        return 0
    with locked():
        code = job_locked(argparse.Namespace(action="phase", slug=args.slug, phase="working"))
        if code:
            return code
        state = load_state()
        j = state["jobs"][args.slug]
        j.pop("plan_waits", None)
        j.pop("plan_later", None)
        j["approved"] = True
        save_state(state)
    return give_job(args.slug, "answer", "The user approved the plan. Start the work now (**Doing the work**).%s"
                    % noted)


def decided_path(job):
    return os.path.join(oke_home(), "jobs", job, "decided.md")


def cmd_job_decided(args):
    """`job decided <job> --text -`: what the orchestrator chose for the user on a job on auto (a question it
    answered itself). The job's card and its handover question show each line."""
    text = " ".join((stdin_text() if args.text == "-" else args.text or "").split())
    if not text:
        return fail("give what was decided: --text (or --text - with it on stdin)")
    if args.slug not in load_state()["jobs"]:
        return fail("unknown job %s" % args.slug)
    with io.open(decided_path(args.slug), "a", encoding="utf-8", newline="\n") as f:
        f.write(u"- %s\n" % text)
    print(json.dumps({"job": args.slug, "decided": text}, ensure_ascii=False))
    return 0


def new_with_intake(args):
    """`job new --intake -`: the new job, its intake.md from stdin, in one call."""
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
                    "%s" % (args.slug, e, again))
    print(json.dumps(made, ensure_ascii=False))
    return 0


def untracked_files(cwd, below=False):
    """The untracked files of a checkout (nothing git ignores), as
    paths from its top; with `below`, only those under `cwd`, as paths from `cwd`."""
    code, out = git_out(cwd, "status", "--porcelain", "-z", "--untracked-files=all")
    if code != 0:
        return []
    prefix = git_out(cwd, "rev-parse", "--show-prefix")[1] if below else ""
    found = []
    for e in out.split("\0"):
        if e.startswith("?? ") and e[3:].startswith(prefix):
            found.append(e[3:][len(prefix):])
    return found


def changed_files(cwd):
    """The files under `cwd` that differ from HEAD (changed, staged, deleted or untracked; nothing git
    ignores), as paths from `cwd`."""
    # not git_out: its strip would cut the first entry's leading status space
    p = run_timed(["git", "-C", cwd, "status", "--porcelain", "-z", "--untracked-files=all"],
                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if p.returncode != 0:
        return []
    prefix = git_out(cwd, "rev-parse", "--show-prefix")[1]
    found, entries = [], p.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        if e[0] in "RC":
            i += 1  # a rename's or copy's source path follows
        if e[3:].startswith(prefix):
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


# what a review assignment embeds, as bytes: the reviewer reads these there
ASSIGN_DIFF_CAP = 200 * 1024
ASSIGN_FILE_CAP = 50 * 1024
ASSIGN_CHECK_CAP = 20 * 1024
ASSIGN_NEW_BUDGET = 200 * 1024  # all the new files together: past it a file is listed by path only
ASSIGN_TOTAL_CAP = 300 * 1024  # rules, diff, new files and check output together: the new files get what the rest leaves


def capped_text(data, limit, path, total=None):
    """`data` (bytes) as text, cut at `limit` bytes with a note that says where to Read the rest (`total`: its size, when `data` is only its start)."""
    if len(data) <= limit:
        return data.decode("utf-8", "replace")
    return "%s\n(cut: %d more bytes; read %s with Read)" % (
        data[:limit].decode("utf-8", "ignore"), (total or len(data)) - limit, path.replace("\\", "/"))


def indented(text):
    """`text` with each line indented four spaces: a line of a file never starts a `## ` section of the assignment."""
    return u"\n".join(u"    " + l for l in text.split(u"\n"))


def assignment_evidence(job, cwd, diff_args, new, folder, base=None, prefix=""):
    """The sections of a review assignment that hold what the reviewer reads: `## Diff`
    (`git diff` of `diff_args` in `cwd`, run here), `## New files` (each file whole, within what is left of the
    total budget), `## Review rules` (REVIEW.md as it is at the commit `base`, from `prefix` (the job's folder
    within the repo) else the repo root: the worker cannot rewrite it) and the work subagent's
    latest `## Test output` (`## Check output` in an older report). A part over its cap is cut, with a note
    naming the file to Read."""
    out = []
    used = 0
    if base and diff_args is not None:
        for rel in ([prefix + "REVIEW.md"] if prefix else []) + ["REVIEW.md"]:
            p = run_timed(["git", "-C", native_path(cwd), "show", "%s:%s" % (base, rel)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if p.returncode == 0 and p.stdout.strip():
                out += [u"## Review rules (%s at %s)" % (rel, base),
                        indented(capped_text(p.stdout, ASSIGN_FILE_CAP, "%s at %s" % (rel, base)))]
                used += min(len(p.stdout), ASSIGN_FILE_CAP)
                break
    if diff_args is not None:
        p = run_timed(["git", "-C", native_path(cwd), "diff", "--no-ext-diff", "--no-textconv", "--no-color"] + list(diff_args),
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        diff = p.stdout
        if p.returncode != 0:
            err = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
            diff = (u"(git diff failed: exit %s: %s)" % (p.returncode, err[0] if err else u"no message")).encode("utf-8")
        full = os.path.join(folder, "diff.patch")
        if len(diff) > ASSIGN_DIFF_CAP:
            with io.open(full, "wb") as f:
                f.write(diff)
        used += min(len(diff), ASSIGN_DIFF_CAP)
        out += [u"## Diff", capped_text(diff, ASSIGN_DIFF_CAP, full) if diff.strip() else u"(no changes to tracked files)"]
    work = os.path.join(oke_home(), "jobs", job, job + "-w", "report.md")
    check = text_section(report_body(work), u"Test output") or text_section(report_body(work), u"Check output")
    used += min(len(check.encode("utf-8")), ASSIGN_CHECK_CAP) if check else 0
    if new:
        out += [u"## New files"]
        budget = min(ASSIGN_NEW_BUDGET, ASSIGN_TOTAL_CAP - used)
        for f in new:
            path = os.path.join(native_path(cwd), f)
            data = None
            if budget <= 0:
                body = u"(over the new files' budget: not embedded; read %s with Read)" % path.replace("\\", "/")
            elif os.path.islink(path):  # never followed: its target may be anywhere
                body = u"(a link: not embedded; read %s with Read)" % path.replace("\\", "/")
            elif not os.path.isfile(path):  # a FIFO, a device: never opened
                body = u"(not a regular file)"
            else:
                limit = min(ASSIGN_FILE_CAP, budget)
                try:
                    with io.open(path, "rb") as fh:
                        data = fh.read(limit + 1)
                except (IOError, OSError):
                    data = None
                if data is None:
                    body = u"(unreadable)"
                elif b"\x00" in data[:8192]:
                    body = u"(binary file)"
                else:
                    budget -= min(len(data), limit)
                    body = indented(capped_text(data, limit, path, os.path.getsize(path)))
            out += [u"### %s" % f.replace("\\", "/"), body]
    if check:
        out += [u"## Test output (the worker's)",
                capped_text(check.encode("utf-8"), ASSIGN_CHECK_CAP, work)]
    return out


def cmd_reviewer(args):
    """`job reviewer`: the PM's next review round. OKe writes the review assignment (header, the next seq,
    the diff to review, the new files, the earlier findings)."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    cwd = shown_path(job_cwd(info))  # the reviewer's git runs there: as the disk spells it
    if not cwd:
        return fail("job %s has no path yet" % args.slug)
    folder = os.path.join(oke_home(), "jobs", args.slug, args.slug + "-rv")
    round_ = review_round(args.slug)
    asked = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    told = (read_header(os.path.join(folder, "report.md")) or {}).get("seq")
    if not (round_ and str(asked) == str(round_) and str(told) != str(round_)):
        round_ += 1  # else this round's review never reported (its Agent call refused, or a retry): it again
    if args.prompt is not None:  # the PM's mod: the PM named the files and earlier findings in its prompt
        named, told_earlier = review_prompt_parts(stdin_text() if args.prompt == "-" else args.prompt)
        args.files = args.files or named
        if args.earlier is None and told_earlier:
            args.earlier = told_earlier
    files = [f.replace("\\", "/") for f in (args.files or [])]
    wt = info.get("worktree") or {}
    base = info.get("base") or "HEAD"
    others = []
    diff_args = None  # what `git diff` is given for the embedded diff (None: no diff)
    if info.get("direct"):
        if not files:
            return fail("job %s changes a folder outside git: name the files it changed (--files, or a "
                        "`Files: <file> <file>` line in the reviewer's prompt; a name with a space in backticks)" % args.slug)
        what = ["Read these files whole (the folder is not in git, so there is no diff):"] + \
            ["- %s" % f for f in files]
        new = []
    elif wt.get("path"):
        diff_args = [wt.get("start") or base]
        if info.get("handover") == "merge-reviewed":
            # main was merged into the job: its own change is what the branch adds over main now
            mb = git_out(native_path(cwd), "merge-base", default_branch(native_path(cwd)), "HEAD")
            if mb[0] == 0 and mb[1].strip():
                diff_args = [mb[1].strip()]
        what = ["Review `git -C %s diff %s` (the job's own worktree, uncommitted work included): its output is "
                "under `## Diff`." % (shlex.quote(cwd), diff_args[0])]
        new = untracked_files(native_path(cwd))
    else:
        if not files:
            return fail("job %s works in place: name the files it changed (--files, or a `Files: <file> <file>` "
                        "line in the reviewer's prompt; a name with a space in backticks), so the review sees only the job's change" % args.slug)
        diff_args = ["HEAD", "--"] + files
        what = ["Review `git -C %s diff HEAD -- %s` (the job works in place: only these files are its change): "
                "its output is under `## Diff`." % (shlex.quote(cwd), " ".join(shlex.quote(f) for f in files))]
        # --files and the listing are both paths from the job's folder (a subfolder of the checkout too)
        mine = set(same_file_path(f) for f in files)
        new = [f for f in untracked_files(native_path(cwd), below=True)
               if same_file_path(f) in mine or any(same_file_path(f).startswith(m + "/") for m in mine if m)]
        # a file the job changed and the PM did not name would not be in the review
        others = [f for f in changed_files(native_path(cwd))
                  if not (same_file_path(f) in mine or any(same_file_path(f).startswith(m + "/") for m in mine if m))]
    if new:
        what += ["New files (not in the diff: each is whole under `## New files`):"] + ["- %s" % f for f in new]
    if others:
        what += ["Other files changed in this folder, not named as the job's change (the user's own, or a "
                 "change the job made and nobody named). Look at each (`git -C %s status --short`, "
                 "`git -C %s diff HEAD -- <file>`): one the job changed is part of the review, and a "
                 "finding when the PM did not name it:" % (cwd, cwd)] + ["- %s" % f for f in others]
    earlier = (stdin_text() if args.earlier == "-" else args.earlier or "").strip()
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, "assignment.md")
    earlier_seq = (read_header(path) or {}).get("seq")
    if earlier_seq and str(earlier_seq) != str(round_) and os.path.isfile(path):
        shutil.copyfile(path, os.path.join(folder, "assignment-%s.md" % earlier_seq))  # the round before stays
    lines = [u"agent: %s-rv" % args.slug, u"role: reviewer", u"job: %s" % args.slug, u"seq: %d" % round_,
             u"cwd: %s" % cwd, u"base: %s" % base, u"---", u"## Instruction"] + what + [
        u"## Earlier findings", earlier or u"none"]
    # last: a line of a file or a diff never ends a section the PM's checks read
    rb = info.get("rules_base") or {}  # REVIEW.md as it was when the work began
    lines += assignment_evidence(args.slug, cwd, diff_args, new, folder,
                                 rb.get("commit") or (diff_args[0] if wt.get('path') and diff_args else base),
                                 rb.get("prefix") or "")
    with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    replace_file(path + ".tmp", path)
    shown = path.replace("\\", "/")
    print(json.dumps({"job": args.slug, "assignment": shown, "seq": round_,
                      "prompt": "Review: %s" % shown, "other_changes": others}, ensure_ascii=False))
    return 0


JOB_COMMANDS.update(give=cmd_give, finish=cmd_finish, planned=cmd_planned, reviewer=cmd_reviewer,
                    auto=cmd_job_auto, design=cmd_job_design, approve=cmd_job_approve, decided=cmd_job_decided)


NOTE_CAP = 300  # characters of a user's note that become an acceptance criterion


def cmd_note(args):
    """`job note`: the user talked to a PM or a subagent directly. Their words go into the job's intake.md; a
    plan gets them as one more acceptance criterion; a done job works again. The orchestrator sees it once."""
    text = (stdin_text() if args.stdin else args.text or "").strip()
    if not text:
        return fail("give the user's words: `--stdin` (piped in) or `--text`")
    with locked():
        state = load_state()
        info = state["jobs"].get(args.slug)
        if info is None:
            return fail("unknown job: %s" % args.slug)
        if info.get("phase") == "failed":
            return fail("job %s failed: a note cannot reopen it. Tell the user to start a new job" % args.slug)
        job_dir = os.path.join(oke_home(), "jobs", args.slug)
        now = time.time()
        with io.open(os.path.join(job_dir, "intake.md"), "a", encoding="utf-8", newline="\n") as f:
            f.write(u"\n## User's words (direct, %s)\n%s\n" % (time.strftime("%Y-%m-%d %H:%M", time.localtime(now)), text))
        first = text.splitlines()[0].strip()[:NOTE_CAP]
        plan_md = os.path.join(job_dir, "plan.md")
        if os.path.isfile(plan_md):
            with io.open(plan_md, encoding="utf-8") as f:
                plan = f.read()
            n = max(plan_criteria(args.slug) or [0]) + 1
            line = u"%d. %s\n" % (n, first)
            m = re.search(r"^## Acceptance criteria[^\n]*\n.*?(?=^## |\Z)", plan, re.M | re.S)
            if m:
                body = m.group(0).rstrip("\n") + u"\n" + line + (u"\n" if m.end() < len(plan) else u"")
                plan = plan[:m.start()] + body + plan[m.end():]
            else:
                plan = plan.rstrip("\n") + u"\n\n## Acceptance criteria\n" + line
            with io.open(plan_md, "w", encoding="utf-8", newline="\n") as f:
                f.write(plan)
        reopened = info.get("phase") == "done"
        if reopened:
            info["phase"], info["phase_at"] = "working", now
        info["note_at"] = now
        # the PM must report again (even at the same seq): that report is new, not the one already seen
        info.pop("seen", None)
        save_state(state)
        log_event("note on %s: %s" % (args.slug, first[:80]))
    print(json.dumps({"job": args.slug, "noted": True, "reopened": reopened}, ensure_ascii=False))
    return 0


JOB_COMMANDS.update(note=cmd_note)


# a file's mtime comes from the kernel's coarse clock (Linux: a few ms behind time.time(), seen in CI): a report
# written right after a note may read as older than it. A report within this many seconds before a note counts as after
FS_CLOCK_SLACK = 0.05


def latest_report(job_dir, pattern):
    """(mtime, path) of the newest report.md in the job's folders matching pattern."""
    found = []
    for name in os.listdir(job_dir):
        path = os.path.join(job_dir, name, "report.md")
        if re.search(pattern, name) and os.path.isfile(path):
            found.append((os.path.getmtime(path), path))
    return max(found) if found else None


def note_block(job, info=None):
    """Why job `job` cannot be done yet, or None: the user added words (`job note`) after the PM's last report,
    so that report does not cover them."""
    info = info if info is not None else load_state()["jobs"].get(job) or {}
    at = info.get("note_at")
    mtime = pm_job_report(job)[2]
    if not at or mtime is None or mtime >= at - FS_CLOCK_SLACK:
        return None
    return ("the user added words to job %s after its PM's report (they are in its intake.md): the PM must "
            "write a new report that covers them: `$OKE send %s --job %s \"Read the user's words in intake.md, then "
            "report again.\"`, then wait" % (job, info.get("pm"), job))


def review_block(job):
    """Why job `job` cannot be done, or None: a small job has no review; any other needs its newest review
    report to say `verdict: pass`."""
    info = load_state()["jobs"].get(job) or {}
    if info.get("size") == "small":
        return None
    job_dir = os.path.join(oke_home(), "jobs", job)
    review = latest_report(job_dir, r"-rv\d*$") if os.path.isdir(job_dir) else None
    if not review:
        return ("job %s has no review report: done comes after a passing review, in %s/%s-rv/report.md "
                "(the PM calls oke:reviewer with `Review job %s.`)" % (job, job_dir.replace("\\", "/"), job, job))
    if review_verdict(review[1]) != "pass":
        return "the last review of job %s did not pass: %s" % (job, review[1].replace("\\", "/"))
    reviewed = info.get("reviewed") or {}
    newest = str((read_header(review[1]) or {}).get("seq"))
    if reviewed.get("step") and str(reviewed.get("round")) == newest:
        return ("the last review of job %s covered step %s only: the worker runs `job review %s` (no --step) for "
                "the whole change" % (job, reviewed["step"], job))
    seen = reviewed.get("hash") if reviewed.get("verdict") == "pass" and str(reviewed.get("round")) == newest else None
    if seen and job_diff_hash(info) not in (None, seen):
        return ("job %s changed after its review passed: the worker runs `job review %s` again" % (job, job))
    if info.get("note_at") and review[0] < info["note_at"] - FS_CLOCK_SLACK:
        return ("the user added words to job %s after its last review passed: the PM must have it reviewed "
                "again" % job)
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
    return m.group(1)


def plan_criteria(job):
    """The numbers of plan.md's Acceptance criteria (`1. ...` or `1) ...`)."""
    return [int(n) for n in re.findall(r"^\s*(\d+)[.)]\s+\S", plan_section(job, u"Acceptance criteria"), re.M)]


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


def git_names(cwd, *args):
    """(exit code, [path]) of a git command that lists paths: NUL-separated and unquoted, so a name with a
    space or a non-ASCII letter comes back as it is."""
    p = run_timed(["git", "-c", "core.quotepath=off", "-C", cwd] + list(args) + ["-z"],
                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    names = [n for n in p.stdout.decode("utf-8", "replace").split("\0") if n]
    return p.returncode, names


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


# Job sizes, which the PM decides while planning: how deep it plans and how much the review reads
SIZES = ("small", "normal", "large")


def no_change_plan(path):
    """True when plan.md at `path` changes nothing: a `change: none` line, a Changes or Steps section
    that says none, or "answer only". Such a plan is an answer (`job answer`), not a plan."""
    with io.open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return bool(re.search(r"(?im)^change:\s*none", text)
                or re.search(r"(?im)^##\s*(Changes|Steps)\s*\n+\s*[-*]?\s*none\b", text)
                or re.search(r"(?i)\banswer only\b", text))


def is_answer(info):
    """A job that ends with the PM's answer and changes nothing (`job answer`)."""
    return bool(info.get("answer"))


def checkout_dir(info):
    """The checkout a git job's path names: the main checkout, or a linked worktree the user named.
    A job works there unless it has a worktree of its own."""
    if info.get("path") and not info.get("direct"):
        return native_path(info["path"])
    return native_path(repo_dir(info["git_key"]))


PHASE_FROM = {
    "planning": ("intake", "planning", "working", "reviewing"),
    "working": ("planning", "working", "reviewing"),
    # seen live: an orchestrator set a planning job reviewing to get past done's refusal; no work, no review
    "reviewing": ("working", "reviewing"),
    "done": ("working", "reviewing", "done"),
}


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


def worktree_files(wt):
    """The files of the worktree at `wt` that are in no commit (changed, staged, deleted or untracked;
    nothing git ignores), as git names them; None when git cannot tell."""
    code, out = git_out(wt, "-c", "core.quotepath=off", "status", "--porcelain", "-uall", keep_lead=True)
    if code != 0:
        return None
    return [line[3:] for line in out.splitlines() if len(line) > 3]


def worktree_changed(wt):
    """Does the worktree at `wt` hold files in no commit (or can git not tell)?"""
    return worktree_files(wt) != []


def kept_files_error(wt, files):
    """Why a worktree stays: the files in it that are in no commit, for the user to decide on."""
    if files is None:
        return "git cannot read %s: it stays" % wt
    shown = files[:20] + (["... %d more" % (len(files) - 20)] if len(files) > 20 else [])
    return ("%s holds files that are in no commit, so it stays: %s. Commit them, move them out, or delete "
            "them (`--force` deletes them with the worktree)" % (wt, ", ".join(shown)))


def remove_kept_worktree(job, kept, force):
    """Remove a finished job's worktree (when it is still there) and its branch, by git's own
    rules: without force `git worktree remove` and `git branch -d` refuse what they refuse (a
    changed worktree, an unmerged branch); with force (the user said to throw it away) both
    go. Returns (removed, branch_left, error): why it stays (the files in no commit, or git's last
    refusal text), else ""."""
    wt = native_path(kept["worktree"]["path"]) if (kept.get("worktree") or {}).get("path") else None
    main = native_path(repo_dir(kept["git_key"]))
    branch = job_branch(job, kept)
    error = ""
    if wt and os.path.isdir(wt):
        # a worktree with files in no commit stays, with its tabs, and the error names those files for
        # the user to decide on. What is no work (a cache) belongs in the repository's .gitignore
        if force or not worktree_changed(wt):
            # its places close first, as a shell sitting in the folder keeps Windows from deleting it (seen
            # live: git's first try left a half-deleted folder git no longer knew), then the checkout goes,
            # again for a while while a file stays locked. Places are found by their paths, never by a
            # stored id: herdr reuses ids
            try:
                close_worktree_places(places(), main, wt, own=own_places(kept))
            except HerdrError:
                pass
            try:
                runtime_herdr.remove_checkout(wt, main, force)
            except HerdrError as e:
                # a process that was still closing may have written a file into it after the check above
                left = None if force or not os.path.isdir(wt) else worktree_files(wt)
                error = kept_files_error(wt, left) if left else e.message
        else:
            error = kept_files_error(wt, worktree_files(wt))
    if wt:
        forget_worktree(wt, worktree_admins(main))
    if wt and os.path.isdir(wt):
        return False, None, error
    err = run_timed(["git", "-C", main, "branch", "-D" if force else "-d", branch],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE).stderr or b""
    left = git_out(main, "rev-parse", "-q", "--verify", "refs/heads/" + branch)[0] == 0
    return True, branch if left else None, err.decode("utf-8", "replace").strip() if left else ""


def clean_job(job, force=False):
    """`job clean <job>`: remove a finished job's worktree and branch (the user said so), by
    git's own rules: `git worktree remove` and `git branch -d` refuse a changed worktree and an
    unmerged branch, and git's message goes to the caller. --force maps to git's --force and -D.
    What the user removed already counts as clean."""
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
    out = {"job": job}
    refusal = ""
    if not has_dir and not has_branch:
        if wt:
            forget_worktree(native_path(wt), worktree_admins(main))
        out["result"] = "already clean"
    else:
        # git decides: it refuses a changed worktree and an unmerged branch unless --force
        removed, branch_left, refusal = remove_kept_worktree(job, info, force=force)
        if not removed:
            return fail("could not remove %s: %s" % (wt, refusal or "close what still runs in it, then run this again"))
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
    if refusal:  # the worktree is gone; git kept the branch
        return fail("branch %s stays: %s" % (branch, refusal))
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
        if (info.get("phase") not in ("intake", "planning") or started) and not research:
            if is_answer(info):
                return fail("job %s is an answer and has its path %s: it keeps its path; report a "
                            "question" % (args.slug, info.get("path")))
            return fail("job %s has worked in %s: its path stays. Report a question: the user decides on work in %s"
                        % (args.slug, info.get("path"), folder))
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
    if args.action == "phase":
        if args.phase not in PHASES:
            return fail("bad phase %r: one of %s" % (args.phase, ", ".join(PHASES)))
        now = state["jobs"][args.slug].get("phase")
        allowed = PHASE_FROM.get(args.phase)
        info = state["jobs"][args.slug]
        if is_answer(info) and args.phase == "done":
            allowed = allowed + ("intake", "planning")  # the PM answered before any plan or work
        if is_answer(info) and args.phase in ("working", "reviewing"):
            # an answer has no plan or work (an older research job that already works goes on as it was)
            allowed = tuple(p for p in allowed or PHASES if p not in ("intake", "planning"))
        if allowed is not None and now not in allowed:
            return fail("job %s cannot go from %s to %s: allowed only from %s"
                        % (args.slug, now, args.phase, ", ".join(allowed)))
        if args.phase == "working" and not is_answer(info) and no_path(args.slug, info):
            return fail(no_path(args.slug, info))
        if args.phase == "working" and not changes_now(info) and not is_answer(info) \
                and info.get("path"):
            # it read only so far: from now on it changes its path, so no other job may change the
            # same files, and its branch must be its own
            problem = path_clash(state, args.slug, info["path"], bool(info.get("direct")), branch_taken=(
                "branch oke/%(job)s already exists in %(checkout)s (an earlier job): ask the user: delete that "
                "branch, or cancel this job and start it under another name"))
            if problem:
                return fail(problem)
        if args.phase == "done" and note_block(args.slug, info):
            return fail(note_block(args.slug, info))
        if args.phase == "done" and not is_answer(info) and review_block(args.slug):
            # done tells the user the work is ready: seen live, a PM reported a job done that nobody reviewed
            return fail(review_block(args.slug))
        state["jobs"][args.slug].update(phase=args.phase, phase_at=time.time())
        if args.phase == "working":
            info["worked"] = True  # a later re-plan does not undo the edits already made
        if args.phase not in ("intake", "planning", "failed"):
            info["approved"] = True  # past planning once: its path stays
        save_state(state)
        return 0
    if args.action == "answer":
        return answer_job(state, args.slug, undo=args.undo)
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
            for name in ("lean-settings.json", "dirs-settings.json", "bg-settings.json", "mcp.json"):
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
    """After `job cancel` closed the job: drop its queued mail, outside the state lock
    (the delivery lock can be slow)."""
    print(json.dumps({"job": job, "dropped_messages": drop_job_mail(job, key) if key else 0}))
    return 0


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
    its answer (the done report): no plan, worktree or review. `--undo`, while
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
        save_state(state)
        print(json.dumps({"job": job, "answer": False}))
        return 0
    if is_answer(info):
        print(json.dumps({"job": job, "answer": True, "unchanged": True}))
        return 0
    if info.get("phase") != "planning":
        return fail("job %s is %s: a job is answered only while its PM investigates it (phase planning)"
                    % (job, info.get("phase")))
    if info.get("worked") or info.get("worktree") or info.get("approved"):
        return fail("job %s has worked: it does not end as an answer. If it needs no change, "
                    "have the review confirm that and report done saying so" % job)
    info["answer"] = True
    save_state(state)
    print(json.dumps({"job": job, "answer": True}))
    return 0


def answered_by_report(info, job):
    """True when a PM's done report for `job` can only be an answer: the job plans and never
    worked, is no answer yet, and its plan.md changes nothing (no plan.md: a plan report still to come)."""
    if is_answer(info) or info.get("phase") != "planning" \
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
    """(record, open) of `job` for a wiki write: an open job, or one archived meanwhile (a PM may
    write after the orchestrator archived the job)."""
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
    """`oke wiki snapshot --wiki <pm>|shared [--soul]` (or `--orchestrator`): the snapshot as JSON {"text": ...}."""
    state = load_state()
    if getattr(args, "orchestrator", False):
        print(json.dumps({"text": memory_snapshot(None, orchestrator=True)}, ensure_ascii=False))
        return 0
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
    "intake": ("design", "answer", "curate"),
    "planning": (None, "plan", "research", "curate", "answer", "cancel"),
    "working": (None, "research", "curate", "answer", "cancel"),
    "reviewing": (None, "research", "curate", "answer", "cancel"),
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
                    assignment_kind(args.job), "rewrite its assignment, then send" if kinds and phase != "intake"
                    else "run `$OKE job phase %s planning` first" % args.job))
            if current["jobs"][args.job].get("sent_seq") != seq:
                current["jobs"][args.job].pop("warned", None)
            current["jobs"][args.job]["sent_seq"] = seq
            save_state(current)
            if current["jobs"][args.job].get("pm"):  # the job's assignment carries the wikis' snapshot
                seal_snapshot(os.path.join(pm_job_dir(args.job), "assignment.md"), current["jobs"][args.job]["pm"])
    queue_mail(found[1], sender, text)
    print(json.dumps({"agent": found[1], "queued": True}))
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
            parts.append(u"--- job %s in `$OKE status` ---\npath: %s\ndirect: %s" % (
                job, info.get("path") or "none", bool(info.get("direct"))))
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

# an assignment written (an answer acted on) but not sent yet comes before anything else:
# the user's answer is never pushed back by other jobs' reports
PENDING_RANKS = {"unsent": -1, "report_done": 0, "answer": 0, "design_reply": 0, "design": 1, "handover": 1,
                 "silent": 1, "note": 1,
                 "question": 1, "blocked": 1, "failed": 1}
ASKING_PHASES = ("planning", "working", "reviewing")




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


def pending_items(name, job):
    """What job `name` waits on: the user's note (shown once) and its other item, side by side."""
    items = []
    if job.get("phase") not in DONE_PHASES and job.get("note_at") and job.get("note_seen") != job["note_at"]:
        items.append(note_item(name, job))
    other = pending_item(name, job)
    if other:
        items.append(other)
    return items


def note_item(name, job):
    return {"job": name, "kind": "note", "rank": PENDING_RANKS["note"], "since": job["note_at"],
            "key": "note:%r" % job["note_at"],
            "text": ("the user talked to job %s's PM or a subagent directly: their words are in its intake.md "
                     "(`## User's words (direct, ...)`). Nothing to do unless it asks you." % name)}


def pending_item(name, job):
    """What job `name` waits on the user (or the orchestrator) for, or None (the user's note aside:
    pending_items). The key names this very item."""
    phase = job.get("phase")
    if phase == "done" and job.get("handover") == "waiting":
        return {"job": name, "kind": "handover", "rank": PENDING_RANKS["handover"], "since": job.get("phase_at") or 0,
                "key": "handover:%s" % name,
                "text": "job %s is done and waits for the user's handover choice: `$OKE job handover %s` gives the "
                        "question, then ask it (Handover)" % (name, name)}
    if phase in DONE_PHASES:
        return None
    if phase == "intake" and job.get("design_waits"):
        if job.get("design_later"):
            return None  # the user decides later: asked again only when they bring it up
        return {"job": name, "kind": "design", "rank": PENDING_RANKS["design"], "since": job["design_waits"],
                "key": "design:%s:%r" % (name, job["design_waits"]),
                "design": os.path.join(oke_home(), "jobs", name, "design.md").replace("\\", "/"),
                "text": "job %s's design waits for the user's approval: ask (Design approval)" % name}
    seq, report, mtime = pm_job_report(name)
    if phase == "planning" and job.get("plan_waits") and seq is not None and report.get("seq") == seq \
            and report.get("type") == "done" and job.get("sent_seq") == seq:
        if job.get("plan_later"):
            return None  # the user decides later: asked again only when they bring it up
        return {"job": name, "kind": "plan", "rank": PENDING_RANKS["question"], "since": job["plan_waits"],
                "key": "plan:%s:%r" % (name, job["plan_waits"]),
                "plan": os.path.join(oke_home(), "jobs", name, "plan.md").replace("\\", "/"),
                "text": "job %s's plan waits for the user's approval: ask (Plan approval)" % name}
    rtype = report.get("type") if seq is not None and report.get("seq") == seq else None
    if rtype == "done" and note_block(name, job):
        rtype = None  # the user spoke after it: that report is not the PM's answer to their words
        mtime = None
    if seq is not None and job.get("sent_seq") != seq:
        kind, since, mark = "unsent", job.get("phase_at"), seq  # written, never sent
    elif rtype == "question" and pm_question_problem(name) and not is_silent(name, job, seq):
        return None  # the PM's wait sends it back to the PM to ask in the required form
    elif rtype in ("question", "blocked", "failed") and not (rtype == "question" and pm_question_problem(name)):
        kind, since, mark = rtype, mtime, seq
    elif rtype not in FINAL_TYPES and is_silent(name, job, seq) or rtype == "question":
        # no report, a bad one, or a wait the PM was told twice will not end
        kind, since, mark = "silent", mtime, seq
    elif rtype == "done" and phase == "intake" and assignment_kind(name) == "design":
        if job.get("design_seen") == seq:
            return None  # shown once: the orchestrator's prompt carried it
        kind, since, mark = "design_reply", mtime, seq  # the PM's answer about the design: read it, go on
    elif rtype == "done" and (phase in ASKING_PHASES or phase == "intake" and (
            is_answer(job) or os.path.isfile(os.path.join(oke_home(), "jobs", name, "plan.md")))):
        # an older research job may report done still in intake: it is an answer too
        # seen live: an orchestrator never set planning, so a PM's plan report asked nobody
        # an answer (`job answer`) ends with its report: no plan to show, nothing to review
        kind, since, mark = "answer" if is_answer(job) else "report_done", mtime, seq
    else:
        return None
    key = "%s:%r" % (kind, mark) + (":n%r" % job["note_at"] if job.get("note_at") else "")
    item = {"job": name, "kind": kind, "rank": PENDING_RANKS[kind], "since": since or 0, "key": key}
    if kind == "blocked" and report.get("rule"):
        item["oke_rule"] = report["rule"]  # an OKe rule stops the work, not a dialog: a bug for OKe's maintainer
    if kind == "report_done" and phase in ("working", "reviewing") and not is_answer(job) and review_block(name):
        item["text"] = ("PM %s reported job %s done, but %s. Never commit it yourself. Give the PM "
                        "`kind: answer`: \"Have it reviewed, then report done again.\""
                        % (job.get("pm"), name, review_block(name)))
    if kind == "design_reply":
        item["text"] = ("PM %s answered about job %s's design: read its report and go on with the design "
                        "(Brainstorming and design)" % (job.get("pm"), name))
    if kind == "answer":
        item["text"] = ("job %s is answered: nothing changes. Tell the user the report's Summary, then "
                        "`job finish %s`" % (name, name))
    return item


REPORT_CHARS = 4000  # of a PM report the orchestrator's prompt carries


def cmd_pending(args):
    """The user queue, computed from state and files, so compaction loses nothing."""
    state = load_state()
    items = [i for n, j in state["jobs"].items() for i in pending_items(n, j)]
    items.sort(key=lambda i: (i["rank"], i["since"], i["job"]))
    for i in items:
        i["pm_job_dir"] = pm_job_dir(i["job"]).replace("\\", "/")
        if getattr(args, "full", False):  # the mod's prompt: what the orchestrator would read next
            if i["kind"] in ("report_done", "answer", "design_reply", "question", "blocked", "failed"):
                body = report_body(os.path.join(pm_job_dir(i["job"]), "report.md")).strip()
                i["report"] = body if len(body) <= REPORT_CHARS else body[:REPORT_CHARS] + "\n... (cut: read %s)" % (
                    os.path.join(i["pm_job_dir"], "report.md"))
    if getattr(args, "full", False) and any(i["kind"] in ("note", "design_reply") for i in items):
        with locked():  # shown once: the orchestrator's prompt carries it now
            state = load_state()
            for i in items:
                if i["kind"] == "note" and i["job"] in state["jobs"]:
                    state["jobs"][i["job"]]["note_seen"] = state["jobs"][i["job"]].get("note_at")
                if i["kind"] == "design_reply" and i["job"] in state["jobs"]:
                    state["jobs"][i["job"]]["design_seen"] = state["jobs"][i["job"]].get("sent_seq")
            save_state(state)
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
    new.add_argument("--intake", help="the job's intake.md (- reads it from stdin): written")
    new.add_argument("--research", action="store_true", help=argparse.SUPPRESS)  # older instructions: ignored
    ja = job_sub.add_parser("answer", help="the PM investigated and nothing needs to change: the job ends with "
                            "its done report (no plan or review)")
    ja.add_argument("slug")
    ja.add_argument("--undo", action="store_true", help="while it still plans: the job needs a change after all")
    jp = job_sub.add_parser("path", help="the PM sets the job's one path while planning")
    jp.add_argument("slug")
    jp.add_argument("path")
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
    jt = job_sub.add_parser("tell", help="a PM's final report as the line it sends the orchestrator (SendMessage)")
    js = job_sub.add_parser("subagent-ok", help="the mod: may the job's PM use a work subagent (job work failed)")
    js.add_argument("slug")
    jh = job_sub.add_parser("handover", help="a finished job: the handover question, or the user's choice")
    jh.add_argument("slug")
    jh.add_argument("choice", nargs="?")
    jh.add_argument("--text", help="the user's words (`-`: stdin)")
    jw = job_sub.add_parser("work", help="the PM: start the job's worker session")
    jw.add_argument("slug")
    jw.add_argument("--tools", help="extra built-in tools for the worker (comma separated)")
    jw.add_argument("--mcp", help="MCP servers for the worker, from `oke extras` (comma separated)")
    jw.add_argument("--plugins", help="plugins for the worker, from `oke extras` (comma separated)")
    jrv = job_sub.add_parser("review", help="the worker: the next review round, with a reviewer session")
    jrv.add_argument("slug")
    jrv.add_argument("--files", nargs="*", help="a job in place: the files it changed")
    jrv.add_argument("--step", help="k/n: a review of the plan's step k of n only (subagent-driven)")
    jv = job_sub.add_parser("verdict", help="the reviewer: the round's verdict, findings on stdin")
    jv.add_argument("slug")
    jv.add_argument("verdict", choices=("pass", "changes"))
    jv.add_argument("--text", default="-", help="the findings (`-`: stdin)")
    jwd = job_sub.add_parser("worked", help="the worker: its report, on stdin")
    jwd.add_argument("slug")
    jwd.add_argument("--text", default="-", help="the report (`-`: stdin)")
    jt.add_argument("slug", nargs="?")
    jt.add_argument("--mail", action="store_true", help="post it to the orchestrator's mail instead")
    jt.add_argument("--sent", type=int, help="the PM's mod: its SendMessage sent this seq's line")
    jt.add_argument("--flush", action="store_true", help="the PM's mod: mail its lines it did not send")
    jt.add_argument("--session", help="the PM's mod: its Claude Code session id")
    jt.add_argument("--mail-text", help="post this text (`-`: stdin) to the orchestrator's mail")
    jn = job_sub.add_parser("note", help="the user spoke to a PM or a subagent directly: record their words")
    jn.add_argument("slug")
    jn.add_argument("--stdin", action="store_true", help="their words come on stdin")
    jn.add_argument("--text", help="their words")
    job_sub.add_parser("cancel", help="the user gave the job up: close it and drop its mail").add_argument("slug")
    archive = job_sub.add_parser("archive")
    archive.add_argument("slug")
    clean = job_sub.add_parser("clean", help="remove a finished job's worktree and branch (the user said so)")
    clean.add_argument("slug")
    clean.add_argument("--force", action="store_true",
                       help="the user agreed: git's --force and -D, so a changed worktree or an unmerged branch goes too")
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
    snap.add_argument("--orchestrator", action="store_true",
                      help="the orchestrator's: the shared wiki and every PM's soul line and page index")
    wk.set_defaults(func=cmd_wiki)

    jg = job_sub.add_parser("give", help="the orchestrator hands one step of a job to its PM: the phase, the "
                            "PM's assignment with the next seq, the PM running, the message")
    jg.add_argument("slug")
    jg.add_argument("kind", choices=GIVE_KINDS)
    jg.add_argument("--text", help="the instruction's details (an answer's text); - reads them from stdin")
    job_sub.add_parser("finish", help="a finished job: phase done, then its archive").add_argument("slug")
    jpl = job_sub.add_parser("planned", help="the PM wrote plan.md: its path and size are recorded, it is "
                             "checked, and the job waits for the user's approval (on auto: moves to working)")
    jpl.add_argument("slug")
    jau = job_sub.add_parser("auto", help="the user said not to ask for this job: its plan needs no approval and "
                             "the orchestrator answers its questions itself")
    jau.add_argument("slug")
    jau.add_argument("--off", action="store_true", help="ask again")
    jdg = job_sub.add_parser("design", help="the job's design.md waits for the user's approval")
    jdg.add_argument("slug")
    jap = job_sub.add_parser("approve", help="the user approved the job's design (its PM plans it) or its plan "
                             "(it goes to work)")
    jap.add_argument("slug")
    jap.add_argument("--show-plan", action="store_true", help="design approval: the user reviews the plan too")
    jap.add_argument("--later", action="store_true", help="the user decides later: not asked again unasked")
    jap.add_argument("--text", help="the user's note with the approval, for the PM; - reads stdin")
    jde = job_sub.add_parser("decided", help="what the orchestrator chose for the user on a job on auto")
    jde.add_argument("slug")
    jde.add_argument("--text", required=True, help="the question and the choice; - reads stdin")
    jrv = job_sub.add_parser("reviewer", help="the PM's next review round: OKe writes its review assignment")
    jrv.add_argument("slug")
    jrv.add_argument("--files", nargs="+", help="the files the job changed or made (required in place)")
    jrv.add_argument("--earlier", help="the earlier findings with the work subagent's answers; - reads stdin")
    jrv.add_argument("--prompt", help="the PM's mod: the PM's Agent prompt (`Review job <job>.`, a `Files:` line, "
                     "`Earlier findings:` and what follows); - reads stdin")
    spawn = sub.add_parser("spawn")
    spawn.add_argument("assignment")
    where = spawn.add_mutually_exclusive_group()  # neither: next to the caller
    where.add_argument("--pane")
    where.add_argument("--split-from")
    spawn.add_argument("--resume")
    spawn.set_defaults(func=cmd_spawn)

    wait = sub.add_parser("wait")
    wait.add_argument("agent")
    wait.add_argument("--jobs", action="store_true")
    wait.add_argument("--poll", type=float, default=None)
    wait.add_argument("--after-blocked", action="store_true")
    wait.add_argument("--for", dest="max_seconds", type=float, default=None,
                      help="give up after this many seconds with `still` (the mod's own waits)")
    wait.add_argument("--no-reports", action="store_true",
                      help="only what the PM cannot say itself (its session sends its reports)")
    wait.set_defaults(func=cmd_wait)

    status = sub.add_parser("status")
    status.add_argument("--claim", action="store_true")
    status.set_defaults(func=cmd_status)

    tick = sub.add_parser("tick")
    tick.add_argument("--pane", required=True)
    tick.add_argument("--session", help="the session the mod runs in")
    tick.add_argument("--board", action="store_true")
    tick.add_argument("--report-out", action="store_true", help="a PM whose turn ended sends its new reports")
    tick.add_argument("--events-from", type=int)
    tick.set_defaults(func=cmd_tick)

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

    pending = sub.add_parser("pending")
    pending.add_argument("--full", action="store_true", help="with each item's report (the mod)")
    pending.set_defaults(func=cmd_pending)

    sub.add_parser("extras", help="the extra tools, MCP servers and plugins there are").set_defaults(func=cmd_extras)
    fb = sub.add_parser("feedback", help='log a problem or wish about OKe itself: oke feedback "<one line>"; oke feedback list')
    fb.add_argument("text", nargs="*")
    fb.add_argument("--from", dest="by", help="who logs it (role or agent name)")
    fb.add_argument("--job")
    fb.add_argument("--auto", choices=FEEDBACK_KINDS, help="a signal OKe logs itself")
    fb.add_argument("--list", action="store_true")
    fb.add_argument("--kind", choices=FEEDBACK_KINDS, help="list only this kind")
    fb.add_argument("--json", action="store_true")
    fb.set_defaults(func=cmd_feedback)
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
    pv = pm_sub.add_parser("revive", help="start a PM whose session died again (its last conversation while it "
                                         "has an open job)")
    pv.add_argument("name")
    pl = pm_sub.add_parser("list")
    pl.add_argument("--path", help="mark the PM whose places hold this path as recommended")
    pl.add_argument("--json", action="store_true", help="accepted: the list is always JSON")
    p = pm_sub.add_parser("rename")
    p.add_argument("name")
    p.add_argument("new")
    p = pm_sub.add_parser("export", help="write a PM's soul, memory and pages as one JSON bundle")
    p.add_argument("name")
    p.add_argument("-o", "--output", metavar="FILE", help="write the bundle here, not to stdout")
    p.add_argument("--no-provenance", action="store_true", help="leave out where each line came from")
    p = pm_sub.add_parser("import", help="make or extend a PM from a bundle, or seed one from notes with --from")
    p.add_argument("file", nargs="?", help="a bundle from `pm export` (- is stdin)")
    p.add_argument("--from", dest="from_path", metavar="PATH",
                   help="a CLAUDE.md, an AGENTS.md or a Claude Code memory folder: a model keeps the durable facts")
    p.add_argument("--as", dest="as_name", metavar="NAME",
                   help="the PM to make or extend (default: the bundle's name, or the model's pick)")
    p.add_argument("--about", help="with --from: the soul of a PM made now (at most 200 characters)")
    p.add_argument("--dry-run", action="store_true", help="with --from: print what the model kept, write nothing")
    p = pm_sub.add_parser("remove")
    p.add_argument("name")
    p.add_argument("--cancel", action="store_true", help="the user agreed: cancel its open jobs")
    pm.set_defaults(func=cmd_pm)


    board = sub.add_parser("board", help="the board as text, for hosts without the mod pane")
    board.add_argument("--full", action="store_true", help="also each job's PM, agents, cost and tasks")
    board.set_defaults(func=cmd_board)

    send = sub.add_parser("send")
    send.add_argument("agent")
    send.add_argument("text", nargs="+")
    send.add_argument("--job")
    send.set_defaults(func=cmd_send)


    automate.add_parser(sub, lambda args: automate.cmd(args, oke_home(), native_path))
    basic.add_parser(sub, sys.modules[__name__])
    return parser


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    # the command and its subcommand only: later words may be the user's text
    cmd = " ".join(["oke"] + [a for a in (argv if argv is not None else sys.argv[1:]) if not a.startswith("-")][:2])
    CURRENT_COMMAND[:] = [] if getattr(args, "func", None) is cmd_feedback else [cmd]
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
    except Exception as e:  # noqa: BLE001 - logged as OKe feedback, then raised as before
        log_feedback("cli", "%s crashed: %s: %s" % (cmd, type(e).__name__, e))
        raise


if __name__ == "__main__":
    # Screen text contains characters a legacy locale (cp949, C) cannot encode.
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
