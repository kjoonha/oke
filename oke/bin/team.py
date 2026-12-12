"""OKe's team mode: the orchestrator, PMs, jobs, workers and reviewers, the board, and the commands that
manage PMs and wikis (`pm`, `wiki`). oke.py sends every command but basic mode's here. What basic mode
shares (paths, config, state, locks, wikis' folders) lives in core.py and is imported below.

Python 3.8 or later, standard library only.
"""
import argparse
import contextlib
import glob
import hashlib
import uuid
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

from core import (  # noqa: F401 (shared with basic mode; tests and team code use them as oke.X)
    CURRENT_COMMAND, EMPTY_STATE, OLD_PHASES, ICON_SETS, PM_NAME, ORCH_NAME,
    GIT_TIMEOUT, TIMED_OUT, FEEDBACK_REPEAT, _lock_fds, fail, native_path,
    normalize_path, oke_home, load_config, read_header, write_json_atomic, read_json,
    state_path, StateError, load_state, save_state, lock_path, try_lock,
    unlock, locked, slug, plugin_root, claude_config_dir, user_json,
    feedback_path, log_feedback, pm_wiki_path, wiki_dir, shared_wiki, pm_dir,
    about_problem, pm_name_problem, under, real_dir, long_path, memory_snapshot,
    write_pm_assignment, all_keys, records, stdin_text, run_timed, call_timed,
    kill_tree,
    RUNTIME_NAMES, BASIC_COMMANDS,
)
import automate
import basic
import runtime_bg
import runtime_herdr
import wiki
from runtime_herdr import DialogError, HerdrError, session_of
from files import replace_file, write_private, write_text_atomic  # noqa: F401 (learn.py: oke.replace_file)

PHASES = ("intake", "planning", "working", "reviewing", "done", "failed")


# ---------------------------------------------------------------- files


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


def path_aliases(paths):
    """[[real path, the path OKe names], ...] for each of `paths` a symbolic link leads elsewhere."""
    out = []
    for p in paths:
        if p and os.path.normcase(os.path.realpath(p)) != os.path.normcase(os.path.abspath(p)):
            out.append([os.path.realpath(p).replace("\\", "/"), p.replace("\\", "/")])
    return out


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


# ---------------------------------------------------------------- runtime

RUNTIMES = {"herdr": runtime_herdr.HerdrRuntime, "bg": runtime_bg.BgRuntime}


def default_runtime():
    """Where a job's places (worktrees, their tabs) open: herdr inside a herdr pane, else bg (plain git
    worktrees)."""
    return "herdr" if os.environ.get("HERDR_ENV") == "1" else "bg"


_runtimes = {}


def places():
    """The runtime that runs OKe's agents and opens a job's places (worktrees, their tabs): $OKE_PLACES or
    $OKE_RUNTIME (tests), else the one state.json names (the orchestrator claims it where it starts: herdr
    tabs beside the orchestrator's inside herdr, else background sessions), else default_runtime()."""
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
    return places().agents()


def name_taken_problem(name):
    """Why a new PM cannot be named `name`: a live session has that name already, and a PM's session is named
    after it (seen live: `pm add shop` beside a session named shop, then `job give` could not start the PM).
    None when the name is free or the runtime cannot say."""
    try:
        taken = [a for a in list_agents() if a.get("name") == name]
    except (HerdrError, OSError):
        return None
    if not taken:
        return None
    where = taken[0].get("pane_id")
    return ("a session named %s runs already%s, and a PM's session takes its name: pick another name, or close "
            "that session" % (name, " (in %s)" % where if where else ""))


# ---------------------------------------------------------------- spawn

AGENT_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# "Call the Skill tool" outright: seen live, a model told only "use the skill" read files and did the job itself
FIRST_PROMPT = ("You are OKe PM {agent}, the PM of job {agent} only (role {role}). Your oke:pm skill and your "
                "role's standing assignment are in your system prompt already: do not load the skill. Your job's "
                "assignment is {path}. End your turn: the orchestrator sends you each step of the job with "
                "SendMessage.")


def pm_system_prompt(folder, job=None, out=None):
    """The file a job PM session's system prompt gets (`--append-system-prompt-file`): the oke:pm skill, with
    the plugin's folder written in, its role's standing assignment as it is now (`folder`: the role's folder),
    and the one job it is the PM of. Written to `out` (default: `folder`), again at each start."""
    with io.open(os.path.join(plugin_root(), "skills", "pm", "SKILL.md"), encoding="utf-8") as f:
        skill = f.read().replace(u"\r\n", u"\n")
    if skill.startswith(u"---\n"):
        skill = skill.split(u"\n---\n", 1)[-1]  # the frontmatter is for the Skill tool
    skill = skill.replace(u"${CLAUDE_PLUGIN_ROOT}", plugin_root().replace("\\", "/")).strip()
    standing = os.path.join(folder, "assignment.md")
    with io.open(standing, encoding="utf-8") as f:
        assignment = f.read().strip()
    text = u"%s\n\n# Your standing assignment (%s)\n\n%s\n" % (skill, standing.replace("\\", "/"), assignment)
    if job:
        text += (u"\n# Your job\n\nYou are the PM of job %s and of no other job: your session is named %s. Its "
                 u"assignment and report are in %s.%s\n" % (job, job, pm_job_dir(job).replace("\\", "/"),
                                                            language_line(job)))
    path = os.path.join(out or folder, "system.md")
    write_text_atomic(path, text)
    return path


LANGUAGE_WORDS = 200  # characters of the user's words a job PM's language line quotes


def language_line(job):
    """` Write ... in the language of ...`: the language a job PM writes to the user in, as each of its starts
    and continues says it (seen live: a PM revived fresh, which got no intake in its messages, wrote English to
    a Korean-speaking user). OKe records no language: the intake's `## User's words` show it."""
    words = users_words(os.path.join(oke_home(), "jobs", job))
    if len(words) > LANGUAGE_WORDS:
        words = words[:LANGUAGE_WORDS].rstrip() + u"..."
    rule = u" Write what the user reads in the language of the job's intake (its `## User's words`"
    return rule + (u": \"%s\")." % words if words else u").")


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


def user_mcp_servers():
    """MCP servers the user configured (user scope), by name."""
    servers = user_json(runtime_bg.claude_json_path()).get("mcpServers")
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


def write_lean_settings(folder, plugins=(), dirs=(), bypass=False, allow=()):
    """Settings for a lean session (a job PM): only the user's herdr hooks (herdr learns the session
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
    env["OKE_TEAM"] = "1"  # basic mode's hooks skip a team agent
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
    deny = [r for r in perms.get("deny") or [] if isinstance(r, str)]
    guards = [g for g in (user.get("hooks") or {}).get("PreToolUse") or [] if isinstance(g, dict)]
    if guards:
        hooks["PreToolUse"] = guards  # the herdr groups of this event are among them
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


def write_dirs_settings(folder, dirs, allow=()):
    """Settings for a job PM started without lean_launch: the folders it may read beyond its own and its
    allow rules, laid over the user's settings (which it reads as usual). Returns the file path,
    or None if unwritable."""
    path = os.path.join(folder, "dirs-settings.json")
    settings = {"permissions": {"additionalDirectories": list(dirs)}}
    if allow:
        settings["permissions"]["allow"] = list(allow)
    # as a lean child's: a herdr pane does not inherit OKE_HOME, and without it the agent's mod looked
    # its job up in ~/.oke ("unknown job": seen live); basic mode's hooks skip a team agent
    settings["env"] = dict(OKE_HOME=oke_home(), OKE_TEAM="1")
    try:
        write_private(path, json.dumps(settings, indent=2, ensure_ascii=False))
    except (IOError, OSError):
        return None
    return path


# Built-in tools a lean child gets; an assignment's `tools:` adds more. Measured 2026-12-04 (sonnet,
# /context): a lean PM starts at 21.8k tokens, 14.2k of them these tools; a full launch at 41.4k.
ROLE_TOOLS = {
    # Agent: the job PM's worker and reviewer are its subagents (oke:worker, oke:reviewer); SendMessage: it
    # messages the orchestrator and its running subagents. PowerShell on Windows: a Windows job's commands,
    # which Git Bash mangles
    "pm": ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "Agent", "TaskStop",
           "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "WebFetch", "WebSearch", "SendMessage"]
          + (["PowerShell"] if os.name == "nt" else []),
}
# Always on, whatever the PM writes: built-in tools only (user's choice). MCP servers
# and plugins come only from the assignment header.


USAGE_FIELDS = ("input", "output", "cache_read", "cache_write")


def usage_place(home, path):
    parts = os.path.relpath(path, home).replace("\\", "/").split("/")
    if parts[0] in ("jobs", "archive", "pms"):
        return "/".join(parts[:2])
    return "orchestrator"


def usage_totals(home):
    """Token totals per place from every usage.csv under `home` (the mod adds a line per
    turn), and dollars from the sessions' own figures (usage.json, usage-prev.json):
    {place: {"turns", "input", "output", "cache_read", "cache_write", "models", "usd"}}.
    A place is a job (jobs/<job>, archive/<job>-<time>: its worker, reviewer and subagents), a PM
    (pms/<name>) or the orchestrator."""
    out = {}

    def row_of(place):
        return out.setdefault(place, dict([("turns", 0), ("models", []), ("usd", 0.0)] +
                                          [(f, 0) for f in USAGE_FIELDS]))
    folders = set()
    for name in ("usage.json", "usage-prev.json"):
        for path in glob.glob(os.path.join(glob.escape(home), "**", name), recursive=True):
            folders.add(os.path.dirname(path))
    for folder in folders:
        row = row_of(usage_place(home, os.path.join(folder, "usage.json")))
        row["usd"] = round(row["usd"] + folder_cost(folder), 4)
    for path in glob.glob(os.path.join(glob.escape(home), "**", "usage.csv"), recursive=True):
        row = row_of(usage_place(home, path))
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
    total = dict([("turns", 0), ("usd", 0.0)] + [(f, 0) for f in USAGE_FIELDS])
    for row in totals.values():
        for name in total:
            total[name] += row.get(name) or 0
    total["usd"] = round(total["usd"], 2)
    totals["total"] = total
    print(json.dumps(totals, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_extras(args):
    """What a PM may switch on for one child (`tools:`, `mcp:`, `plugins:` header lines)."""
    print(json.dumps({"default_tools": ROLE_TOOLS, "mcp": sorted(user_mcp_servers()),
                      "plugins": user_plugins()}, ensure_ascii=False))
    return 0


FEEDBACK_KINDS = ("agent", "cli", "deny", "dead", "moved")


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


def known_agent(name):
    """(its runtime's name, its record) of the OKe agent `name`: a job's PM by its job's name, or the
    orchestrator; None for a name OKe never gave."""
    state = load_state()
    for role, n, key, rec in records(state):
        if role == "orchestrator":
            if name == rec.get("agent"):  # never the word `orchestrator`: a pane id or a name only
                return record_runtime(rec), rec
        elif name in (n, rec.get("agent")):
            return record_runtime(rec), rec
    return None


def named_target(name):
    """(runtime, target) for an agent command on `name`: the runtime its session runs in, and the name that
    runtime knows it by. After a herdr restart the runtime may have lost the name OKe gave (seen live:
    `oke close <pm>`, `keys`, `attach` failed by name): its session, found by its id, is then named by its
    pane. A name OKe never gave goes to the runtime as it is."""
    found = known_agent(name)
    if not found:
        return places(), name
    rt = runtime_named(found[0]) if found[0] else places()
    try:
        row = live_agent(found[1], rt.agents())
    except (HerdrError, StateError):
        row = None
    if not row:
        return rt, found[1].get("agent") or name
    return rt, row.get("name") or row.get("pane_id") or name


def named_place(name):
    """The place `close` closes for `name`: a pane id as it is; an OKe agent's name: the pane its session
    runs in now, or None when it does not run. Never the recorded pane: herdr gives pane ids again after a
    restart, and that pane may hold another agent now."""
    found = known_agent(name)
    if not found:
        return places(), name
    rt = runtime_named(found[0]) if found[0] else places()
    row = live_agent(found[1], rt.agents())  # a runtime that cannot say: the error says so
    return rt, (row or {}).get("pane_id")


def cmd_rt(args):
    """Runtime actions the skills need, so they never call herdr (or claude) themselves."""
    rt = places()
    if args.rt == "agents":
        out = sorted(a.get("name") for a in rt.agents() if a.get("name"))
    elif args.rt == "read":
        rt, target = named_target(args.agent)
        sys.stdout.write(rt.screen(target))
        return 0
    elif args.rt == "keys":
        rt, target = named_target(args.agent)
        rt.keys(target, args.keys)
        out = {"agent": args.agent, "sent": args.keys}
    elif args.rt == "attach":
        rt, target = named_target(args.agent)
        try:
            hint = rt.attach(target)
        except HerdrError as e:
            if e.code not in ("agent_not_found", "pane_not_found"):
                raise
            state = load_state()
            job = next((n for n, j in state["jobs"].items()
                        if args.agent in (n, ((j or {}).get("session") or {}).get("agent"))), None)
            again = "`$OKE job revive %s`" % job if job else "start it again"
            print(json.dumps({"agent": args.agent, "attached": False,
                              "hint": "%s does not run now: %s" % (args.agent, again)}))
            return 1
        # herdr shows the pane itself; a bg session needs the user to run the hint
        out = {"agent": args.agent, "attached": hint is None, "hint": hint}
    elif args.rt == "close":
        if len(args.place) == 1:
            rt, place = named_place(args.place[0])
            if place is None:
                out = {"closed": args.place[0], "running": False}  # nothing of it runs: nothing to close
            else:
                rt.close(place)
                out = {"closed": args.place[0]} if place == args.place[0] else {"closed": args.place[0], "place": place}
        else:
            # a PM names the worker and the reviewer in one call (seen live): try each one,
            # so an "already closed" first one does not hide a second that stayed open
            closed, failed = [], {}
            for name in args.place:
                try:
                    rt, place = named_place(name)
                    if place is not None:
                        rt.close(place)
                    closed.append(name)
                except HerdrError as e:
                    if e.code == "herdr_unavailable":
                        # say what closed before the outage: a retry would call it not found
                        print(json.dumps({"closed": closed, "failed": failed, "unavailable": e.message},
                                         ensure_ascii=False))
                        return 2
                    failed[name] = str(e)
            print(json.dumps({"closed": closed, "failed": failed}, ensure_ascii=False))
            return 1 if failed else 0
    elif args.rt == "place":
        state = load_state()
        if args.pm not in state["jobs"]:
            return fail("unknown job %s" % args.pm)
        out = {"place": rt.place_for_job_pm(job_place(args.pm, state["jobs"][args.pm]), orchestrator_pane(state))}
    elif args.rt == "worktree":
        if args.remove:
            # herdr reuses tab and workspace ids after a restart: never another job's (--job), or
            # without --job (an older PM) one a job still works in
            jobs = load_state()["jobs"]
            found = [(n, j) for n, j in jobs.items() if (j.get("worktree") or {}).get("id") == args.remove]
            owner = [n for n, j in found
                     if (n != args.remove_job if args.remove_job else j.get("phase") not in DONE_PHASES)]
            if owner:
                return fail("worktree %s is job %s's now, and that job still works in it: not removed"
                            % (args.remove, owner[0]))
            if len(found) == 1 and found[0][1].get("git_key") and found[0][1]["worktree"].get("path"):
                # one job names it (never a guess between jobs): close what is open in its
                # checkout, found by its path (the stored id may be another's after a restart;
                # closing its last pane closed it already), then remove the checkout
                job, info = found[0]
                path = native_path(info["worktree"]["path"])
                repo = checkout_dir(info)
                close_worktree_places(rt, repo, path, own=own_places(info), spare=info["worktree"].get("spare"))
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
            if job_pm_record(load_state(), args.job).get("agent") and not args.force:
                # the orchestrator sets where a job works at intake, before its first `job give`: its PM starts
                # there and never moves (a PM's folder is the one its conversation is kept under)
                return fail("job %s's PM runs already: where a job works is set at intake, before its first "
                            "`job give`. Report a question if it must change; the orchestrator may then run "
                            "`$OKE worktree %s --force` and `$OKE job revive %s --fresh` (a new PM session there)"
                            % (args.job, args.job, args.job))
            if not (info.get("worktree") or {}).get("path") \
                    and os.path.isfile(os.path.join(child_folder(args.job, "worker"), "report.md")):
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
            # the branch its change goes back into: the one it starts from (--from), else the checkout's branch
            # now (a detached checkout: none, and the repository's default branch stands in)
            base_branch = args.start_from
            if not base_branch:
                code, name = git_out(checkout_dir(info), "symbolic-ref", "-q", "--short", "HEAD")
                base_branch = name.strip() if code == 0 and name.strip() else None
            base = start
            if not base:  # the branch starts at the checkout's HEAD: the job's own work is after it
                code, head = git_out(checkout_dir(info), "rev-parse", "-q", "--verify", "HEAD^{commit}")
                base = head if code == 0 and head else None
            out = rt.worktree_create(native_path(info["path"]), job_branch(args.job), args.job, start=start)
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
                    spare = out.get("spare") or (before.get("spare") if same else None)
                    if spare:  # the repository's workspace was opened for it: its first shell closes with it
                        mine["worktree"]["spare"] = spare
                    if base:  # the job's own work begins there: its reviews diff from it
                        mine["worktree"]["start"] = base
                    if same and before.get("base_branch"):
                        mine["worktree"]["base_branch"] = before["base_branch"]  # a second tab: as first made
                    elif base_branch:
                        mine["worktree"]["base_branch"] = base_branch
                    save_state(state)
            if start:
                out["start"] = start  # its own work is after this commit (--from): the review diff starts there
            if job_pm_record(load_state(), args.job).get("agent"):
                out["next"] = ("its PM still runs where it started: `$OKE job revive %s --fresh` starts a new PM "
                               "session in the worktree" % args.job)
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
        allow = tools + ["mcp__" + mcp_rule_name(n) for n in sorted(servers)] \
            + plugin_mcp_rules(header_list(header, "plugins"))
    else:
        # the user's settings load too: its skills, the user's MCP servers and enabled plugins' servers
        # (an allow rule names each server: Claude Code takes no mcp__* there)
        allow = tools + ["Skill"] + ["mcp__" + mcp_rule_name(n) for n in sorted(user_mcp_servers())] \
            + plugin_mcp_rules(user_plugins())
    allow = sorted(set(allow), key=allow.index)
    # The rules go in the settings file, not on the command line: herdr types the command into the pane,
    # and 40 rules took minutes to type on a busy machine (agents timed out starting: seen live)
    plain = None
    settings = lean and write_lean_settings(folder, header_list(header, "plugins"), dirs,
                                            bypass=bypass, allow=allow)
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
        plain = write_dirs_settings(folder, dirs, allow=allow)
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
        args += ["--allowedTools"] + allow
    return args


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


def path_clash(state, name, folder, direct, branch_taken=None):
    """Why job `name` cannot change `folder`: another open job changes the same files in place
    (no git, no undo), or branch oke/<name> exists already. None when it can."""
    if direct:
        # a folder inside another's, or holding it, is the same files
        busy = sorted(n for n, j in state["jobs"].items()
                      if n != name and j.get("direct") and j.get("path") and changes_now(j)
                      and j.get("phase") not in DONE_PHASES
                      and (under(folder, j["path"]) or under(j["path"], folder)))
        if busy:
            return ("job %s already changes %s in place (no git, no undo), which overlaps %s: "
                    "finish or archive it first" % (busy[0], state["jobs"][busy[0]]["path"], folder))
        return None
    if ((state["jobs"].get(name) or {}).get("worktree") or {}).get("path"):
        # its worktree, made at intake, holds that branch: the job's own, not an earlier job's (seen in e2e:
        # `job planned` refused a job its own branch)
        return None
    if call_timed(["git", "-C", native_path(folder), "show-ref", "--verify", "--quiet",
                   "refs/heads/" + job_branch(name)]) == 0:
        return (branch_taken % {"job": name, "checkout": folder} if branch_taken else
                "branch oke/%s already exists in %s (an earlier job): pick another job name" % (name, folder))
    return None


def no_path(name, info):
    """The refusal for a job that has no path yet, else None."""
    if info.get("path") and info.get("git_key"):
        return None
    return ("job %s has no path yet: its PM sets it while planning (`$OKE job path %s <path>`)" % (name, name))


def fs_roots():
    """The file system's roots: `/`, or on Windows every drive that exists. A PM's session
    reads all of them (it finds each job's path itself); only state.json is guarded."""
    if os.name != "nt":
        return ["/"]
    return [d + ":/" for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(d + ":/")]


def seal_snapshot(path, pm):
    """Write a fresh snapshot into the assignment at `path` (a worker's, reviewer's or a PM's
    job assignment) as its session starts or the assignment is handed over. Best effort."""
    try:
        return wiki.seal(path, memory_snapshot(pm))
    except (IOError, OSError, wiki.WikiError):
        return False


def record_runtime(record):
    """The runtime a PM record's place belongs to: herdr for a pane id (`w1:p3`), bg for a background
    session's id (or `session:<id>`), None without a place."""
    pane = record.get("pane") or ""
    if not pane:
        return None
    if record.get("runtime") in RUNTIMES:
        return record["runtime"]  # a job PM's record names it (a bg place may be a folder, c:/x)
    return "herdr" if ":" in pane and not pane.startswith("session:") else "bg"


def other_era(record):
    """A PM record whose session runs in another runtime than OKe's now (the orchestrator moved into or
    out of herdr, or an OKe update changed where PMs run)."""
    there = record_runtime(record)
    return bool(there) and there != places().name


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
                     % (pm, there, record["pane"], places().name), pm)
        return True
    except HerdrError as e:
        if e.code == "herdr_unavailable" and there == "herdr":
            return True  # herdr is gone: its panes went with it
        return False  # it may still run: never a second copy
    except Exception:  # noqa: BLE001 - unknown: keep it as it is
        return False


def job_pm_record(state, job):
    """Job `job`'s PM session record ({agent, pane, session, runtime, terminal}), or {}."""
    rec = (state["jobs"].get(job) or {}).get("session")
    return rec if isinstance(rec, dict) else {}


def retire_other_pm(job):
    """Stop job `job`'s PM where it ran before (another runtime), then forget that place: True when it is
    stopped (or was not there), False when it may still run there."""
    record = job_pm_record(load_state(), job)
    if not other_era(record):
        return True
    if not close_other_pm(dict(record), job):
        return False
    with locked():
        state = load_state()
        now = job_pm_record(state, job)
        if now and now.get("pane") == record.get("pane"):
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
        return any(a.get("pane_id") == place or a.get("name") == name for a in places().agents())
    except HerdrError:
        return None


def record_agents(record):
    """The agents of the runtime the session of `record` runs in (OKe's own when it names none)."""
    return runtime_named(record_runtime(record) or places().name).agents()


def pm_alive(state, job):
    """Does job `job`'s PM session run?"""
    return bool(pm_liveness(state, job))


def pm_liveness(state, job):
    """pm_alive, with None when the runtime gave no answer (HerdrError, StateError)."""
    record = job_pm_record(state, job)
    try:
        return bool(record.get("agent") and live_agent(record, record_agents(record)))
    except (HerdrError, StateError):
        return None


STOP_POLLS = 10  # half seconds `job revive --fresh` waits for a closed PM to be gone
CLOSE_DELAY = 60  # seconds a job PM that closed its own job keeps running: it sends its last message first


def close_record(record):
    """Close the session of `record` (a job PM's, or an older layout's PM, worker or reviewer) in the runtime
    it runs in (best effort). Returns its pane when it may still run (the runtime did not answer or did not
    close it), else None."""
    if not record.get("agent") and not record.get("session"):
        return None
    there = record_runtime(record) or places().name
    try:
        rt = runtime_named(there)
        live = live_agent(record, rt.agents())
    except HerdrError as e:
        if e.code == "herdr_unavailable" and there != places().name:
            return None  # a runtime OKe left, and it is gone: its sessions went with it
        return record.get("pane") or record.get("agent")  # the runtime did not say: it may still run
    except StateError:
        return record.get("pane") or record.get("agent")
    if not live:
        return None
    try:
        # the pane it runs in now: after a herdr restart the recorded pane id may be another's
        rt.close(live.get("pane_id") or record["pane"])
    except (HerdrError, KeyError):
        return live.get("pane_id") or record.get("pane") or record.get("agent")
    return None


def close_job_pm(job):
    """Close job `job`'s PM session as the job closes (archive, cancel). When the job PM's own command closes
    the job (an answer's `job tell` finishes it), it ends its turn first: the orchestrator's next tick or
    status closes it (`closing`). Returns its pane when it may still run."""
    rec = job_pm_record(load_state(), job)
    if not rec.get("agent"):
        return None
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if sid and sid == rec.get("session"):
        with locked():
            state = load_state()
            # its role too: until it closes, whoami still knows it as that job's PM (closing_records)
            state.setdefault("closing", []).append(dict(rec, at=time.time(), role=(state["jobs"].get(job) or {}).get("pm")))
            save_state(state)
        return None
    return close_record(rec)


def close_later(now=None):
    """Close each job PM whose own command closed its job a while ago (close_job_pm); one the runtime did not
    close stays for the next look."""
    now = now or time.time()
    state = load_state()
    due = [r for r in state.get("closing") or [] if isinstance(r, dict) and now - (r.get("at") or 0) >= CLOSE_DELAY]
    if not due:
        return
    left = [r for r in due if close_record(r)]
    with locked():
        state = load_state()
        kept = [r for r in state.get("closing") or [] if r not in due or r in left]
        if kept:
            state["closing"] = kept
        else:
            state.pop("closing", None)
        save_state(state)


def cancel_for_pm(name, jobs):
    """Cancel `jobs` of PM `name` (the user confirmed). Returns the jobs that could not be, each with why."""
    refused = []
    for job in jobs:
        out = io.StringIO()
        with contextlib.redirect_stderr(out), locked():
            code = job_locked(argparse.Namespace(action="cancel", slug=job))
        if code:
            refused.append("%s (%s)" % (job, out.getvalue().strip()))
    return refused


def rename_when_free(src, dst, seconds=12.0):
    """os.rename `src` to `dst`, tried again while Windows says a process holds a file in it (seen live: a
    just-closed session's folder held for a few seconds, and `job finish` crashed). Never a copy and delete:
    one that fails halfway leaves the job in two places."""
    end = time.time() + seconds
    while True:
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if time.time() >= end:
                raise
            time.sleep(0.5)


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
            rename_when_free(old, new)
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


def role_sessions(state, name):
    """[(job, record)] of every job PM session of role `name` OKe has a record of: its open jobs', its done
    jobs' (a handover put off keeps one running), and those closing a minute after their archive. A pathless
    job's PM runs in the role's folder (pm_dir), which rename and remove move: Windows refuses to move a folder
    a process runs in."""
    out = [(j, i["session"]) for j, i in sorted(state["jobs"].items())
           if i.get("pm") == name and isinstance(i.get("session"), dict) and i["session"].get("agent")]
    return out + [(r[1], r[3]) for r in closing_records(state) if r[2] == name]


def live_role_sessions(state, name):
    """role_sessions of role `name` whose session runs now (or the runtime cannot say: it may)."""
    live = []
    for job, rec in role_sessions(state, name):
        try:
            if live_agent(rec, record_agents(rec)):
                live.append(job)
        except (HerdrError, StateError):
            live.append(job)
    return live


def cmd_pm(args):
    if args.action == "revive":
        # every open job PM of the role (after an OKe update): `job revive` for each job handed over
        state = load_state()
        if args.name not in state["pms"]:
            return fail("no PM %s" % args.name)
        out = {"pm": args.name, "jobs": {}, "tell": [], "failed": {}}
        for job in pm_jobs(state, args.name):
            if not state["jobs"][job].get("sent_seq"):
                continue  # never handed over: its first `job give` starts its PM
            try:
                started, tell = revive_job_pm(job, args.fresh)
            except (StateError, HerdrError, DialogError) as e:
                out["failed"][job] = str(e)
                continue
            out["jobs"][job] = started
            if tell:
                out["tell"].append(tell)
        print(json.dumps(out, ensure_ascii=False))
        return 1 if out["failed"] else 0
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
                     "places": places,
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
            problem = name_taken_problem(args.name)
            if problem:
                return fail(problem)
            problem = about_problem(args.about)
            if problem:
                return fail(problem)
            try:
                wiki.scan(args.about)  # before wiki_dir() makes the folder: a refused soul leaves none
                about = wiki.write_soul(wiki_dir(args.name), args.name, args.about)
            except wiki.WikiError as e:
                return fail(str(e))
            mark_new_layout(state)  # MIGRATION job-pms: before the role, which comes after any move
            state["pms"][args.name] = {"places": []}  # a role: its sessions are its jobs' PMs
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
            problem = name_taken_problem(args.new)
            if problem:
                return fail(problem)
            busy = pm_jobs(state, args.name)  # only team-mode jobs hold a rename; a basic-mode PM has none
            if busy:
                return fail("PM %s has open jobs: %s. Rename it when they are done or cancelled"
                            % (args.name, ", ".join(busy)))
            live = live_role_sessions(state, args.name)
            if live:  # a done job whose handover was put off keeps its PM running, maybe in the role's folder
                return fail("PM %s still has job PMs running: %s. Rename it when their jobs are archived (or "
                            "their sessions closed)" % (args.name, ", ".join(live)))
            old_wiki, new_wiki = pm_wiki_path(args.name), pm_wiki_path(args.new)
            if os.path.exists(new_wiki) and os.path.exists(old_wiki) and os.listdir(new_wiki):
                return fail("a wiki named %s exists already" % args.new)
            try:
                move_folders([(pm_dir(args.name), pm_dir(args.new)), (old_wiki, new_wiki)])
            except OSError as e:
                return fail("PM %s was not renamed, nothing changed: %s. Close what holds it and run this "
                            "again" % (args.name, e))
            entry = state["pms"].pop(args.name)
            entry.pop("pm", None)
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
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.action != "remove":
            return fail("unknown action")
        busy = pm_jobs(state, args.name)
        if busy and not args.cancel:
            return fail("PM %s has open jobs: %s. Ask the user; with their yes, run this again "
                        "with --cancel (cancels them)" % (args.name, ", ".join(busy)))
    # cancels run outside this lock (they take it themselves); an open job is never done, so each can be
    refused = cancel_for_pm(args.name, busy)
    if refused:
        return fail("could not cancel: %s. Nothing was removed; jobs cancelled so far stay cancelled "
                    "(`$OKE pm remove` lists them under `archive` once it succeeds)" % "; ".join(refused))
    with locked():
        state = load_state()
        new = sorted(set(pm_jobs(state, args.name)) - set(busy))
        if new:  # the PM made them while its jobs were cancelled
            return fail("PM %s got new jobs meanwhile: %s. Nothing was removed; jobs cancelled so far stay "
                        "cancelled. Ask the user again, then run this again" % (args.name, ", ".join(new)))
        # its finished jobs' PMs (a handover put off keeps one running) and those closing close first: one that
        # runs in the role's folder (a pathless job's) would keep Windows from moving it
        left = [p for p in (close_record(r) for _, r in role_sessions(state, args.name)) if p]
        # a later PM of this name starts clean, with none of this one's files; the
        # folders move first, so a failed move leaves the PM as it was (run it again)
        gone = pm_dir(args.name) + ".removed-" + time.strftime("%Y%m%d-%H%M%S")
        try:
            wiki_old = pm_wiki_path(args.name)
            move_folders([(pm_dir(args.name), gone), (wiki_old, wiki_old + gone[len(pm_dir(args.name)):])])  # <name>.removed-<time>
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
    if left:
        out["not_closed"] = left  # the runtime did not close them: the user closes them
    print(json.dumps(out))
    return 0


def pm_home(info):
    """Where a job PM runs (forward slashes), or None: its role's folder (pm_dir) then. The folder its job works
    in (job_cwd), which the orchestrator settles at intake, before the first `job give`: the worktree OKe made
    for it (`oke worktree`), else its path as given (a main checkout, a linked worktree the user named, a
    direct folder). The PM never moves: `oke worktree` refuses once it started. Never the job's own PM folder:
    `job archive` moves it while its PM may still run."""
    return job_cwd(info)


def in_worktree(info, path):
    """Is `path` the worktree OKe made for the job (`oke worktree`), or inside it?"""
    wt = (info.get("worktree") or {}).get("path")
    if not wt or not path:
        return False
    try:
        return under(real_dir(path), real_dir(wt))
    except (ValueError, TypeError, OSError):
        return under(normalize_path(path), normalize_path(wt))


def job_place(job, info, record=None):
    """What the runtime places a job's PM by (place_for_job_pm): its name, the folder it runs in (pm_home; None
    before it has a path), its role's folder for a job with none, and whether it is in git. `record`: its
    session's record; a session resumes in the folder it started in (`cwd`), as Claude Code finds a
    conversation by its project folder, even when the job got a path since (a job with no folder, which got
    one), or the orchestrator changed its worktree (then `job revive --fresh` starts it in the new place)."""
    cwd = pm_home(info)
    git = bool(cwd) and bool(info.get("git_key")) and not info.get("direct")
    started = (record or {}).get("cwd")
    if started:
        home = pm_dir(info.get("pm") or "")
        cwd = None if same_dir(started, home) else started
        git = git and cwd is not None
    return {"name": job, "cwd": native_path(cwd) if cwd else None, "folder": pm_dir(info.get("pm") or ""),
            "git": git}


def same_dir(a, b):
    """Do two paths name the same folder (resolved; False when either cannot be)?"""
    try:
        return real_dir(a) == real_dir(b)
    except (ValueError, TypeError, OSError):
        return False


def cmd_spawn(args):
    """`spawn <job> --pane <place> [--resume <session>]`: start job `job`'s PM session in `place` (a place
    place_for_job_pm made; job_pm_running does both). Its agent name is the job's name; it has its
    role's PM skill and standing assignment in its system prompt and the job named in its first prompt. It runs in the folder its job works in (pm_home), settled
    at intake."""
    job = args.job
    state = load_state()
    info = state["jobs"].get(job)
    if info is None:
        return fail("unknown job %s" % job)
    role = info.get("pm")
    if role not in state["pms"]:
        return fail("job %s has no PM: `$OKE pm add %s --about \"<what it is for>\"` first" % (job, role))
    if not AGENT_NAME.match(job):
        return fail("bad agent name %r: must match %s" % (job, AGENT_NAME.pattern))
    rt = places()
    if any(a.get("name") == job for a in rt.agents()):
        return fail("agent name in use: %s" % job)
    config = load_config()
    folder = pm_job_dir(job)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    # what the wikis hold as this session starts: frozen for the session
    write_pm_assignment(state, role, bump=False)
    # where it runs: the job's folder (its worktree, made at intake, else its path), else its role's folder
    # (never its own PM folder: see pm_home); a resumed session where it started, as Claude Code keeps a
    # conversation under its project folder
    home = pm_dir(role)
    if not os.path.isdir(home):
        os.makedirs(home)
    started = job_pm_record(state, job).get("cwd") if args.resume else None
    cwd = native_path(started or pm_home(info) or home)
    if not os.path.isdir(cwd):
        cwd = native_path(home)  # where the runtime places it then (place_for_job_pm)
    pane = args.pane
    record = {"agent": job, "pane": pane, "session": None, "runtime": rt.name, "cwd": cwd.replace("\\", "/")}

    def save_record():
        """Save the record; False when the job was archived meanwhile."""
        with locked():
            current = load_state()
            if job not in current["jobs"]:
                return False
            current["jobs"][job]["session"] = record
            save_state(current)
            return True

    def gone_job(place):
        """The job was archived while its PM started: close its new place (best effort)."""
        try:
            rt.close(place)
        except HerdrError:
            return fail("job %s was removed while its PM started; close pane %s" % (job, place))
        return fail("job %s was removed while its PM started: closed it" % job)

    def trusted_folder():
        """The trust dialog is answered only when the pane really sits in the job's folder (or its role's
        folder): the user named that folder for the job, as a worker session's was answered before."""
        try:
            return real_dir(rt.place_cwd(pane)) in (real_dir(cwd), real_dir(home))
        except (ValueError, HerdrError, TypeError):
            return False

    bank_usage(folder)  # its mod counts from zero again
    # the role's standing assignment, with the extra tools, MCP servers and plugins this job asked for: its
    # subagents (workers, reviewers) inherit them, as they start with no session of their own
    standing = with_extras(read_header(os.path.join(pm_dir(role), "assignment.md")), job_extras(job, info))
    cli_args = launch_args("pm", config, oke_home(), plugin_root(), args.resume, folder, standing, fs_roots())
    cli_args = ["--append-system-prompt-file",
                pm_system_prompt(pm_dir(role), job, folder).replace("\\", "/")] + cli_args
    if not args.resume:
        # its id before it starts: the learning knows its role from its first hook on, the watch its record
        record["session"] = str(uuid.uuid4())
        cli_args = ["--session-id", record["session"]] + cli_args
    if rt.name != "bg":
        cli_args = ["--name", job] + cli_args  # the name the orchestrator SendMessages to (bg adds it)
    assignment = os.path.join(folder, "assignment.md").replace("\\", "/")
    try:
        prompt = FIRST_PROMPT.format(agent=job, role=role, path=assignment)
        got = rt.start(job, pane, cli_args, prompt, trusted_folder, save_record)
    except DialogError as e:
        # The record stays: the user may answer the dialog.
        record["terminal"] = rt.place_id(pane)
        if not save_record():
            return gone_job(pane)
        return fail("agent %s is stopped at a dialog in pane %s:\n%s" % (job, pane, e))
    except HerdrError as e:
        if e.code == "herdr_unavailable":
            raise
        return fail("spawn of %s failed in pane %s: %s" % (job, pane, e))
    record["pane"] = got.get("pane_id", pane)
    record["session"] = session_of(got) or record["session"] or args.resume
    record["terminal"] = rt.place_id(record["pane"])
    if not save_record():
        return gone_job(record["pane"])
    print(json.dumps({"agent": job, "pane": record["pane"], "session": record["session"]}))
    return 0


# ---------------------------------------------------------------- the watch, by time

FINAL_TYPES = ("done", "question", "blocked", "failed")
ACTIVE_FILE = "active"  # in an agent's folder: its mod touches it on each tool call (the agent did something)


def watch_seconds():
    """How long a session that owes an answer may do nothing before OKe tells the one above it."""
    try:
        minutes = float(load_config()["watch_minutes"])
    except (TypeError, ValueError):
        minutes = 10.0
    return max(minutes, 0.1) * 60


def file_time(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def last_active(folder):
    """When the agent of `folder` last did something: its mod's heartbeat, or a file it or its boss wrote
    there (an assignment handed to it, a report it wrote)."""
    if not folder:
        return 0
    return max(file_time(os.path.join(folder, f)) for f in (ACTIVE_FILE, "assignment.md", "report.md"))


def final_report(seq, header):
    """Is report `header` the final report of assignment `seq`?"""
    return seq is not None and header.get("seq") == seq and header.get("type") in FINAL_TYPES


def owes(state, name):
    """Job `name`'s PM owes an answer: its assignment was sent and no final report of it reached the
    orchestrator yet. A job that waits on the user does not owe: its PM has answered."""
    job = state["jobs"].get(name) or {}
    if job.get("phase") in DONE_PHASES:
        return False
    seq, header, _ = pm_job_report(name)
    if seq is None or job.get("sent_seq") != seq:
        return False
    if final_report(seq, header):
        return job.get("seen") != seen_mark(header)
    return True


def quiet(last, now):
    """(minutes quiet, whole periods quiet) since `last`."""
    return int((now - last) // 60), int((now - last) // watch_seconds())


SUBAGENT_PERIODS = 3  # watch periods a job PM whose subagents run may be quiet before the orchestrator hears


def backed_off(periods):
    """The period a nudge's key names: the last power of two up to `periods`, so a session that stays quiet
    is told after 1, 2, 4, 8, ... periods, not every one (seen live: 16 nudges for one PM mid-turn)."""
    told = 1
    while told * 2 <= periods:
        told *= 2
    return told


def folder_active(folder):
    """When anything in a job PM's folder last changed: its files (assignment, report, board.md, todos.json,
    usage.json) and `active`, which its mod touches on its own and its subagents' tool calls."""
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    return max([file_time(os.path.join(folder, n)) for n in names] or [0])


def quiet_nudges(state, now=None):
    """Rule 1, for the orchestrator's mod: each job PM that owes its job a report and did nothing for a period
    (nothing in its folder changed), else each job whose assignment its PM never answered (unanswered).
    [{"pm", "job", "key", "text"}] ("pm": the job PM's name, the job's), told once per key: the key changes
    with each period and with any activity. Why and what to do is the orchestrator's (its skill)."""
    now = now or time.time()
    out = []
    for name in sorted(open_jobs(state)):
        if not owes(state, name):
            continue
        last = folder_active(pm_job_dir(name))
        minutes, periods = quiet(last, now)
        waits = running_subagents(pm_job_dir(name))
        if waits and periods >= 1 and pm_liveness(state, name) is False:
            waits = 0  # its session is gone (crashed, killed): no subagent of it runs, whatever the rows say
        if waits and periods >= SUBAGENT_PERIODS:
            # a subagent that waits on a long run (a slow test suite) makes no tool call: quiet is no sign of a
            # stuck job until it lasts (seen live: told 3 times in 11 min while a worker waited on its tests)
            out.append({"pm": name, "job": name,
                        "key": "%s:%d:w%d" % (name, int(last), backed_off(periods // SUBAGENT_PERIODS)),
                        "text": "job %s: its PM waits on %d subagent%s; nothing changed for %d min"
                                % (name, waits, "" if waits == 1 else "s", minutes)})
            continue
        if periods >= 1 and not waits:
            out.append({"pm": name, "job": name, "key": "%s:%d:%d" % (name, int(last), backed_off(periods)),
                        "text": "job %s: its PM did nothing for %d min" % (name, minutes)})
            continue  # that line says it all: no unanswered line besides it
        got = unanswered(name, now)
        if got:
            seq, minutes, periods, since = got
            out.append({"pm": name, "job": name,
                        "key": "unanswered:%s:%d:%d" % (name, int(since), backed_off(periods)),
                        "text": "job %s: no answer to its assignment (seq %s) for %d min: no `job ack`"
                                % (name, seq, minutes)})
    return out


def unanswered(name, now):
    """(seq, minutes, periods, since) when job `name`'s sent assignment has no report of any type at its seq a
    period after it was written, else None. A job PM states every assignment it gets at once: `job ack` when it
    starts it (#7)."""
    seq, header, _ = pm_job_report(name)
    if seq is None or header.get("seq") == seq:
        return None
    since = file_time(os.path.join(pm_job_dir(name), "assignment.md"))
    minutes, periods = quiet(since, now)
    return (seq, minutes, periods, since) if periods >= 1 else None


def pass_on_untold(state):
    """Pass on, as `job tell` does (once), each final report its PM never told: the lines for the
    orchestrator, oldest first."""
    lines = []
    for key in sorted(state["pms"]):
        for name, _, header, _ in sorted(fresh_reports(state, key), key=lambda j: j[3] or 0):
            line = pass_on_report(state, name, header)
            if line:
                lines.append(line)
    return lines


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


def seen_mark(header):
    """A blocked report may follow a question at the same seq: both must come through."""
    return "%s:%s" % (header.get("type"), header.get("seq"))


def report_held(name, job, header):
    """Why PM's final report `header` for job `name` (its state entry `job`) does not go to the orchestrator yet,
    or None: a done report written before a note of the user's, a question the user could not read."""
    if header.get("type") == "done":
        return note_block(name, job)
    if header.get("type") == "question":
        return pm_question_problem(name)
    return None


def fresh_reports(state, key):
    """[(job, seq, header, mtime)] of PM `key`'s open jobs whose final report was not passed on yet."""
    jobs = []
    for name in sorted(open_jobs(state, key)):
        seq, header, mtime = pm_job_report(name)
        if seq is not None:
            jobs.append((name, seq, header, mtime))
    return [j for j in jobs if final_report(j[1], j[2])
                  and state["jobs"][j[0]].get("seen") != seen_mark(j[2])
                  and not report_held(j[0], state["jobs"][j[0]], j[2])]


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

def session_row(sid):
    """Claude Code session `sid`'s row in `claude agents` (every session on this machine), or None: not
    listed, or the list could not be read."""
    try:
        rows = runtime_bg.BgRuntime().rows()
    except Exception:  # noqa: BLE001 - unknown: as if not listed
        return None
    for row in rows:
        if isinstance(row, dict) and row.get("sessionId") == sid:
            return row
    return None


def session_live(sid):
    """Is Claude Code session `sid` running on this machine (interactive or in the background)?"""
    row = session_row(sid)
    if not row:
        return False
    return bool(row.get("status") if row.get("kind") == "interactive" else runtime_bg.status_of(row))


def orchestrator_name(state):
    """The name other sessions message the orchestrator by (SendMessage): its Claude Code session's name in
    `claude agents`, or None when that session is not listed or has no name."""
    sid = (state.get("orchestrator") or {}).get("session")
    row = session_row(sid) if sid else None
    return (row or {}).get("name") or None


def cmd_job_tell(args):
    """A PM's final report for job `slug`, ready for the PM to send the orchestrator itself: {"to", "text"}
    for its SendMessage. When the orchestrator has no name to message, nothing: the report stays untold, and
    the orchestrator's queue passes it on (`pending --full`). Once per report: a second call has nothing to
    send."""
    state = load_state()
    job = state["jobs"].get(args.slug)
    if not job:
        return fail("unknown job %s" % args.slug)
    seq, header, _ = pm_job_report(args.slug)
    if not final_report(seq, header):
        return fail("job %s has no final report for its seq %s yet: write report.md first" % (args.slug, seq))
    # what the queue holds back, job tell holds back too
    held = report_held(args.slug, job, header)
    if held:
        return fail(held if header.get("type") == "done" else "this question cannot go to the user as it is: %s. "
                    "Rewrite report.md, then run job tell again" % held)
    to = orchestrator_name(load_state())
    if not to:
        print(json.dumps({"text": None, "why": "the orchestrator has no session name to message: its queue "
                                               "passes this report on; send nothing"}))
        return 0
    text = pass_on_report(state, args.slug, header)
    if not text:
        print(json.dumps({"text": None, "why": "this report was passed on already"}))
        return 0
    line = "[%s #%s] %s" % (args.slug, seq, text)
    print(json.dumps({"to": to, "text": line}, ensure_ascii=False))
    return 0


REVIEW_ROUNDS = 3  # rounds of changes before the review is stuck and the job PM asks the user
NO_LONGER = ("--fresh",)  # a `job work` / `job review` flag of worker sessions
EXTRA_FIELDS = ("tools", "mcp", "plugins")  # what `oke extras` lists, switched on for one job's PM session


def job_extras(job, info):
    """{field: [names]} of the extra tools, MCP servers and plugins job `job`'s PM session starts with (its
    worker and reviewer subagents inherit them): the `tools:`, `mcp:` and `plugins:` lines of the intake's or
    the plan's header (comma separated, as `oke extras` names them), and what `job work --tools/--mcp/--plugins`
    recorded on the job. A job PM starts with no MCP server or plugin of the user's otherwise (lean launch)."""
    out = {}
    job_dir = os.path.join(oke_home(), "jobs", job)
    headers = [read_header(os.path.join(job_dir, name)) for name in ("intake.md", "plan.md")]
    for header in headers + [(info or {}).get("extras") or {}]:
        for field in EXTRA_FIELDS:
            got = header.get(field) if isinstance(header, dict) else None
            names = got if isinstance(got, list) else header_list(header, field)
            for name in names:
                if name not in out.setdefault(field, []):
                    out[field].append(name)
    return dict((f, n) for f, n in out.items() if n)


def with_extras(header, extras):
    """A copy of the standing assignment's `header` with the job's extras added to its own lists."""
    out = dict(header or {})
    for field, names in extras.items():
        mine = header_list(out, field)
        out[field] = ", ".join(mine + [n for n in names if n not in mine])
    return out


def gone_flags(args):
    """The note for flags of the worker and reviewer sessions a caller still passes (they are subagents
    now: their tools are agents/worker.md's and reviewer.md's), or None."""
    used = [f for f in NO_LONGER if getattr(args, f[2:], None)]
    return ("%s no longer apply: workers and reviewers are your subagents" % ", ".join(used)) if used else None


def cmd_job_work(args):
    try:
        return job_work(args)
    except (IOError, OSError):
        if args.slug not in load_state()["jobs"]:
            # cancelled meanwhile (seen live): its folder went to the archive
            return fail("job %s is gone (the user cancelled it): forget it and write no report for it" % args.slug)
        raise


def job_work(args):
    """`job work <job>` (the job PM): the job goes to work. Its workers are the job PM's subagents
    (oke:worker): what to spawn, and how each reports, comes back as `next`."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s" % args.slug)
    if not job_cwd(info):
        return fail("job %s has no path yet: plan it first" % args.slug)
    if info.get("plan_waits"):
        return fail("job %s's plan waits for the user's approval: start no work until the orchestrator sends it "
                    "(report done with the plan and `job tell`, if you have not)" % args.slug)
    if info.get("phase") in DONE_PHASES and info.get("handover") not in DELIVERIES:
        return fail("job %s is %s: no work now (a change the user asks for opens it again)"
                    % (args.slug, info.get("phase")))
    with locked():
        state = load_state()
        job = state["jobs"].get(args.slug)
        if job is not None:
            if job.get("phase") in ("intake", "planning"):
                job["phase"] = "working"
            cwd = job_cwd(job)
            if not job.get("rules_base") and cwd:
                # REVIEW.md is read at this commit: a copy the worker rewrites and commits is not the rules
                code, sha = git_out(native_path(cwd), "rev-parse", "-q", "--verify", "HEAD")
                if code == 0 and sha:
                    job["rules_base"] = {"commit": sha,
                                         "prefix": git_out(native_path(cwd), "rev-parse", "--show-prefix")[1]}
            save_state(state)
    # the reports from here on are this work's (work_reports): the next worker's report is report-1.md
    stamp_dir = child_folder(args.slug, "worker")
    if not os.path.isdir(stamp_dir):
        os.makedirs(stamp_dir)
    write_text_atomic(os.path.join(stamp_dir, WORK_STAMP), u"%d\n" % int(time.time()))
    cmd = basic.oke_command(sys.modules[__name__])
    out = {"job": args.slug, "phase": (load_state()["jobs"].get(args.slug) or {}).get("phase"),
           "cwd": shown_path(job_cwd(info)),
           "worker_prompt": "Job %s: <what this worker does>. Your oke command: %s" % (args.slug, cmd),
           "next": ("spawn oke:worker subagents (the Agent tool, in the background), as many as the work needs, "
                    "split as you judge. Each prompt starts `Job %s: ` and names the oke command `%s`; each "
                    "worker reports with `%s job worked %s --text -` and its final answer. For a review round, "
                    "`%s job review %s`" % (args.slug, cmd, cmd, args.slug, cmd, args.slug))}
    note = gone_flags(args)
    if note:
        out["note"] = note
    asked = dict((f, header_list({f: getattr(args, f, None)}, f)) for f in EXTRA_FIELDS)
    if any(asked.values()):
        # the session's tools are set as it starts: recorded on the job, they come with its next start
        with locked():
            state = load_state()
            j = state["jobs"].get(args.slug)
            if j is not None:
                kept = j.setdefault("extras", {})
                for field, names in asked.items():
                    kept[field] = kept.get(field, []) + [n for n in names if n not in kept.get(field, [])]
                    if not kept[field]:
                        kept.pop(field)
                save_state(state)
        out["extras"] = job_extras(args.slug, load_state()["jobs"].get(args.slug) or {})
        out["extras_note"] = ("recorded for job %s: they apply after `$OKE job revive %s --fresh` (a new "
                              "conversation: your session's tools are set as it starts), and your subagents get "
                              "them then" % (args.slug, args.slug))
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_job_review(args):
    """`job review <job>` (the job PM): write the next review round's assignment, and print the prompt the
    job PM gives its oke:reviewer subagent, exactly (the mod refuses a reviewer with another prompt)."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s" % args.slug)
    if info.get("phase") in DONE_PHASES and info.get("handover") not in DELIVERIES:
        return fail("job %s is %s: no review now (a change the user asks for opens it again)"
                    % (args.slug, info.get("phase")))
    step = getattr(args, "step", None)
    if step and not re.match(r"^\d+/\d+$", step):
        return fail("--step is <k>/<n>: the plan's step k of n (subagent-driven)")
    code, out = quietly(cmd_reviewer, argparse.Namespace(slug=args.slug, files=args.files, earlier=None))
    if code:
        return code
    made = json.loads(out)
    path = native_path(made["assignment"])
    if step:
        with io.open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(u"## Scope\nThis round reviews step %s of the plan only (mode subagent-driven): grade that "
                    u"step's change and the tests run so far, nothing a later step will do. The plan's acceptance "
                    u"criteria are for the final review. A pass goes to the PM only.\n" % step)
    # the round's own copy, which no later round rewrites: the reviewer's prompt names it
    round_path = os.path.join(os.path.dirname(path), "assignment-%s.md" % made["seq"])
    shutil.copyfile(path, round_path)
    round_path = round_path.replace("\\", "/")
    cmd = basic.oke_command(sys.modules[__name__])
    prompt = "Job %s r%s: review %s. Your oke command: %s" % (args.slug, made["seq"], round_path, cmd)
    with locked():
        state = load_state()
        j = state["jobs"].get(args.slug)
        if j is not None:
            if args.files:
                j["review_files"] = [f.replace("\\", "/") for f in args.files]
            if step:
                j["review_step"] = step
            else:
                j.pop("review_step", None)
            if j.get("phase") not in DONE_PHASES:
                j["phase"] = "reviewing"
            j["review_round"] = made["seq"]
            # the line its reviewer is spawned with, exactly: the mod refuses any other (the PM cannot steer it)
            j["reviewer_prompt"] = prompt
            # what the reviewer reads, as it was given: a change to any of it before the verdict is steering
            j["review_seal"] = review_seal(args.slug, round_path)
            save_state(state)
    res = {"job": args.slug, "round": made["seq"], "assignment": round_path,
           "reviewer_prompt": prompt,
           # seen live: a worker also ran a review subagent of its own, so the round was reviewed twice
           "next": ("spawn one oke:reviewer subagent (the Agent tool, in the background) with exactly "
                    "reviewer_prompt as its prompt, nothing added: it reads the change itself and gives its "
                    "verdict with `job verdict`. Do not review it yourself. On `changes`, give the findings to a "
                    "worker, then `job review %s` again" % args.slug)}
    if made.get("other_changes"):
        res["other_changes"] = made["other_changes"]
    note = gone_flags(args)
    if note:
        res["note"] = note
    print(json.dumps(res, ensure_ascii=False))
    return 0


def review_inputs(job, round_path):
    """The files a review round reads that OKe wrote or the job's own agents did: the round's assignment, plan.md
    and the workers' reports it points to (review_pointers)."""
    out = [round_path, os.path.join(oke_home(), "jobs", job, "plan.md")]
    out += work_reports(child_folder(job, "worker"))
    return [p.replace("\\", "/") for p in out]


def file_sha256(path):
    """The sha256 of a file's bytes, or None when it is not there."""
    try:
        with open(native_path(path), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except (IOError, OSError):
        return None


def review_seal(job, round_path):
    """{path: sha256} of what review round `round_path` reads (review_inputs), as `job review` gave it."""
    return dict((p, file_sha256(p)) for p in review_inputs(job, round_path))


def seal_broken(seal):
    """The files of a review's seal changed since `job review` (changed, made or gone), else []."""
    return sorted(p for p, h in (seal or {}).items() if file_sha256(p) != h)


SUBAGENTS_FILE = "subagents.json"  # in a job's PM folder: the mod's rows of its subagents ({id, type, ended})


def subagent_problem(job, by, kind):
    """Why `--by <by>` may not run `job <kind>` (verdict: an oke:reviewer's, worked: an oke:worker's) for job
    `job`, else None: `by` names a subagent of the job's PM that runs now (its `ended` null) and is of that
    type, as the job PM's mod wrote it. The mod adds `--by` to the command of each oke:reviewer and oke:worker
    subagent, so a verdict or a work report only comes from one: the job PM cannot write either itself."""
    want = "oke:reviewer" if kind == "verdict" else "oke:worker"
    who = ("the round's oke:reviewer subagent, started with the reviewer_prompt `job review` printed"
           if kind == "verdict" else "an oke:worker subagent of the job's PM")
    if not by:
        return "only %s runs `job %s` (its mod adds who it is)" % (who, kind)
    rows = read_json(os.path.join(pm_job_dir(job), SUBAGENTS_FILE), [])
    row = next((r for r in rows if isinstance(r, dict) and r.get("id") == by), None) if isinstance(rows, list) else None
    if row is None or row.get("type") != want or row.get("ended") is not None:
        return "%s is no running %s of job %s's PM: only %s runs `job %s`" % (by, want, job, who, kind)
    return None


def lose_subagents(job, before=None):
    """Job `job`'s PM session is gone (closed, killed, or started again): its subagents died with it. Their rows
    still running in subagents.json end now (`lost`), so the board counts none and `--by` takes none of them;
    seen live: rows of a killed PM's subagents stayed running for good. `before`: only rows started before then
    (a new session's own subagents run on)."""
    path = os.path.join(pm_job_dir(job), SUBAGENTS_FILE)
    rows = read_json(path, None)
    lost = (lambda r: isinstance(r, dict) and r.get("ended") is None and (
        before is None or not isinstance(r.get("started"), (int, float)) or r["started"] < before))
    if not isinstance(rows, list) or not any(lost(r) for r in rows):
        return
    now = int(time.time())
    try:
        write_json_atomic(path, [dict(r, ended=now, lost=True) if lost(r) else r for r in rows])
    except (IOError, OSError):
        pass


def job_diff_hash(info):
    """A fingerprint of the job's change as it is now (its diff and its new files), or None."""
    files = job_diff_files(info)
    if not files:
        return None
    h = hashlib.sha1()
    for name in sorted(files):
        h.update(b"\n--file--\n" + name.encode("utf-8", "replace") + b"\n" + files[name].encode("ascii"))
    return h.hexdigest()


def job_diff_files(info):
    """{file: its content's fingerprint} of the job's change as it is now (its diff and its new files), or
    None."""
    cwd = native_path(job_cwd(info) or "")
    if not cwd or info.get("direct") or not os.path.isdir(cwd):
        return None
    wt = (info.get("worktree") or {}).get("path")
    if wt:
        # its own worktree: every file changed since its start, tracked or new (a commit changes none of them)
        base = (info.get("worktree") or {}).get("start") or info.get("base") or "HEAD"
        # once its base branch is merged in (a handover merge, after another job reached that branch first),
        # the other job's files are not this job's change: count from where the two meet (seen in e2e: a README
        # another job merged into dev held a job back as "changed after its review")
        branch = (info.get("worktree") or {}).get("base_branch") or info.get("base")
        if branch:
            code, met = git_out(cwd, "merge-base", "HEAD", branch)
            if code == 0 and met:
                code, is_old = git_out(cwd, "merge-base", "--is-ancestor", base, met)
                if code == 0:
                    base = met  # the start is behind where they meet: the base branch moved on and came in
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
    out = {}
    for name in files:
        h = hashlib.sha1()
        try:
            with open(os.path.join(cwd, native_path(name)), "rb") as f:
                h.update(f.read(8 * 1024 * 1024))
        except (IOError, OSError):
            h.update(b"(missing)")
        out[name] = h.hexdigest()
    return out


def files_changed_since(seen, now):
    """The files of a change that differ between two `job_diff_files` results: changed, new or gone."""
    seen, now = seen or {}, now or {}
    return sorted(n for n in set(seen) | set(now) if seen.get(n) != now.get(n))


def cmd_job_verdict(args):
    """`job verdict <job> pass|changes` (the reviewer): the round's review report, and the change's
    fingerprint: a pass holds only while the change stays as it was reviewed."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s" % args.slug)
    folder = child_folder(args.slug, "reviewer")
    round_ = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    if not round_:
        return fail("job %s has no review assignment: its PM runs `job review %s` first" % (args.slug, args.slug))
    problem = subagent_problem(args.slug, getattr(args, "by", None), "verdict")
    if problem:
        return fail(problem)
    if str(getattr(args, "round", None) or "") != str(round_) or str(info.get("review_round") or round_) != str(round_):
        return fail("round %s is not job %s's review round now (%s): give the verdict of the round your prompt "
                    "names (`--round <N>` from `Job %s r<N>: ...`); a later round has its own reviewer"
                    % (getattr(args, "round", None), args.slug, round_, args.slug))
    broken = seal_broken(info.get("review_seal"))
    if broken:
        return fail("what this review round reads changed after `job review`: %s. Its PM runs `job review %s` "
                    "again, for a new round and a new reviewer" % (", ".join(broken), args.slug))
    if str((read_header(os.path.join(folder, "report.md")) or {}).get("seq")) == str(round_):
        # one verdict per round: a second reviewer of the same round could only overwrite the first one's
        return fail("round %s of job %s has its verdict already: one verdict per round. A new review is a new "
                    "round: its PM runs `job review %s`" % (round_, args.slug, args.slug))
    text = (stdin_text() if args.text == "-" else args.text or "").strip() or u"(no findings)"
    report = u"agent: reviewer\nrole: reviewer\njob: %s\nseq: %s\ntype: done\n---\nverdict: %s\n%s\n" % (
        args.slug, round_, args.verdict, text)
    path = os.path.join(folder, "report.md")
    write_text_atomic(path, report)
    stamp_files = job_diff_files(info)
    stamp = job_diff_hash(info)
    failed = 0
    with locked():
        state = load_state()
        j = state["jobs"].get(args.slug)
        if j is not None:
            j["reviewed"] = {"round": round_, "verdict": args.verdict, "hash": stamp, "files": stamp_files}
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
        # the reviewer's result goes to the job PM, which runs the rounds: it is the one to act
        out["escalate"] = ("%d rounds of changes: the review is stuck. The job PM reports a `question` to the "
                           "orchestrator (the findings, and what the user may decide) and starts no new round"
                           % failed)
    print(json.dumps(out, ensure_ascii=False))
    return 0


WORK_STAMP = "work"  # in a job's <job>-w folder: each `job work` writes it; the reports after it are that work's
REPORT_N = re.compile(r"^report-(\d+)\.md$")


def work_reports(folder):
    """The worker reports in `folder` (a job's <job>-w, open or archived) since the last `job work`, as paths in
    the order they were written: report-<n>.md, one per `job worked` (parallel workers each leave their own).
    A job from before them has report.md alone."""
    since = file_time(os.path.join(folder, WORK_STAMP)) - FS_CLOCK_SLACK
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    found = sorted((int(m.group(1)), os.path.join(folder, n)) for n, m in ((n, REPORT_N.match(n)) for n in names)
                   if m and file_time(os.path.join(folder, n)) >= since)
    if found:
        return [p for _, p in found]
    last = os.path.join(folder, "report.md")
    return [last] if os.path.isfile(last) else []


def cmd_job_worked(args):
    """`job worked <job>` (a worker subagent): its report, to `<job>-w/report-<n>.md` (n counts up from 1 after
    each `job work`, so parallel workers' reports all stay) and to `report.md` (the last one, as before)."""
    state = load_state()
    if args.slug not in state["jobs"]:
        return fail("unknown job %s" % args.slug)
    problem = subagent_problem(args.slug, getattr(args, "by", None), "worked")
    if problem:
        return fail(problem)
    text = (stdin_text() if args.text == "-" else args.text or "").strip()
    if not re.match(r"^type:\s*(done|question|failed)\b", text) or not re.search(r"^---\s*$", text, re.M):
        return fail("a work report starts `type: done` (or question, failed), then a `---` line, then the body")
    folder = child_folder(args.slug, "worker")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    with locked("worked-%s" % args.slug):  # two workers at once: each its own number
        taken = [int(REPORT_N.match(os.path.basename(p)).group(1)) for p in work_reports(folder)
                 if REPORT_N.match(os.path.basename(p))]
        own = os.path.join(folder, "report-%d.md" % (max(taken or [0]) + 1))
        write_text_atomic(own, text + u"\n")
        path = os.path.join(folder, "report.md")
        write_text_atomic(path, text + u"\n")
    print(json.dumps({"job": args.slug, "report": own.replace("\\", "/"), "last": path.replace("\\", "/")}))
    return 0


# ---------------------------------------------------------------- agents

DONE_PHASES = ("done", "failed")
ORCH_TAB = "oke"  # the herdr tab of the orchestrator; PM tabs beside it carry the PM names


def pm_owns(job, key):
    """Job record `job` is PM `key`'s to work on."""
    return job.get("pm") == key


def open_jobs(state, key=None):
    """Jobs with work left."""
    return [n for n, j in state["jobs"].items()
            if j.get("phase") not in DONE_PHASES and (key is None or pm_owns(j, key))]


def job_cwd(info):
    """Where a job's files are: its own worktree, else its path (None before it has one)."""
    where = (info.get("worktree") or {}).get("path") or info.get("path")
    return native_path(where).replace("\\", "/") if where else None


def review_round(job):
    """The review round a job is in: its reviewer assignment's seq (each new review is a new seq), or 0."""
    seq = (read_header(os.path.join(child_folder(job, "reviewer"), "assignment.md")) or {}).get("seq", "")
    return int(seq) if str(seq).isdigit() else 0


def agent_folder(role, name, key, record):
    """The folder of an OKe agent's files for its mod: a job PM's is its job's PM folder (forward slashes). A job
    PM closing after its job was archived (closing_records): the archived job's PM folder, else None (the mod
    writes nothing then: never a jobs/<job>/pm made again)."""
    if role == "pm":
        folder = pm_job_dir(name)
        if not os.path.isdir(os.path.dirname(folder)):  # jobs/<job> is gone: archived
            moved = archived_dir(name)
            folder = os.path.join(moved, "pm") if moved and os.path.isdir(os.path.join(moved, "pm")) else None
        return folder.replace("\\", "/") if folder else None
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
            rec = (state["jobs"].get(name) or {}).get("session")
            if isinstance(rec, dict):  # a job archived meanwhile stays archived
                rec.update(fields)
            save_state(state)


def closing_records(state):
    """The job PMs whose own command archived their job, closed a minute later (close_job_pm), as records()
    gives them: until then each is still its job's PM (its mod keeps its guards and role)."""
    return [("pm", r["agent"], r.get("role"), r) for r in state.get("closing") or []
            if isinstance(r, dict) and r.get("agent")]


def agent_records(state):
    """records(), and the job PMs closing a minute after their job was archived."""
    return records(state) + closing_records(state)


def whoami(state, pane, session=None):
    """(role, name, key, record) of the OKe agent in `pane`, or None. Pane ids come
    back after a herdr restart, so a recorded session has to match as well: herdr's, or
    `session`, the one the mod runs in (herdr knows none without its Claude hook)."""
    if pane and pane.startswith("session:"):
        # a session id is never reused: no need to ask the runtime who is there
        sid = pane[len("session:"):]
        mine = [r for r in agent_records(state) if r[3].get("pane") == pane or r[3].get("session") == sid]
        return (mine[0] if mine else None), list_agents()
    mine = [r for r in agent_records(state) if r[3].get("pane") == pane]
    if not mine and session:
        # an orchestrator in a herdr pane is recorded by its session (its agents run as bg sessions):
        # its mod still names its herdr pane
        mine = [r for r in agent_records(state) if r[3].get("session") == session]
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
    """Where a job's worker or reviewer subagents leave their files: the workers' last report (`job worked`),
    the review rounds' assignments and the reviewer's verdict (`job review`, `job verdict`)."""
    return os.path.join(oke_home(), "jobs", job, job + ("-w" if role == "worker" else "-rv"))


def job_flow(job, step):
    """(flow, notes) of a job. flow: None (the job PM's own task list is its card's node; its workers and
    reviewers are its subagents, with no list of their own); notes: [[kind, text, by]]: what the orchestrator
    decided for it (decided.md), and the `decide`, `blocked` and `check` lines of its PM's board.md, of its
    workers' reports since the last `job work` (`job worked`) and of the reviewer's last verdict. They go with the job: an archived
    job shows none."""
    notes = []
    try:
        with io.open(decided_path(job), encoding="utf-8") as f:
            for line in f.read().splitlines():
                line = LIST_MARK.sub("", line).strip()
                if line and not any(n[1] == line for n in notes):
                    notes.append(["decided", line, "orchestrator"])
    except (IOError, OSError):
        pass
    review = child_folder(job, "reviewer")
    try:  # the verdict of the round asked last, not an earlier round's
        fresh = os.path.getmtime(os.path.join(review, "report.md")) >= os.path.getmtime(
            os.path.join(review, "assignment.md"))
    except OSError:
        fresh = False
    # every worker's report since the last `job work` (parallel workers each leave one), not only the last
    for path, by in ([(os.path.join(pm_job_dir(job), "board.md"), "pm")]
                     + [(p, "worker") for p in work_reports(child_folder(job, "worker"))]
                     + [(os.path.join(review, "report.md") if fresh else None, "reviewer")]):
        try:
            with io.open(path, encoding="utf-8") as f:
                text = f.read()
        except (IOError, OSError, TypeError):
            continue
        for title, kind in CHILD_NOTES:
            for line in (text_section(text, title) or "").splitlines():
                line = LIST_MARK.sub("", line).strip()  # only the list mark: `__init__` stays as written
                if line and line.lower() not in ("none", "-"):
                    add_note(notes, [kind, line, by])
    return None, notes


def note_words(text):
    """A note's words as compared with another's: case, spacing and the end's punctuation do not count."""
    return " ".join(text.lower().split()).rstrip(".!;:").split()


NOTE_HOLDS_WORDS = 4  # a note this many words long or more says the same as a longer note holding it


def holds(longer, shorter):
    """Does word list `longer` hold `shorter` as a whole-word run?"""
    k = len(shorter)
    return any(longer[i:i + k] == shorter for i in range(len(longer) - k + 1))


def add_note(notes, note):
    """Add `note` to `notes` unless one says the same (seen live: the handover popup showed the PM's check and
    the worker's same check twice): the same words, or one holding the other's whole words when the shorter has
    at least NOTE_HOLDS_WORDS of them (a short "UI" says no more than its own words); the longer one stays."""
    words = note_words(note[1])
    if not words:
        return  # only punctuation: nothing to show
    for i, n in enumerate(notes):
        have = note_words(n[1])
        if n[0] != note[0] or not have:
            continue
        short, long_ = sorted((words, have), key=len)
        if words != have and not (len(short) >= NOTE_HOLDS_WORDS and holds(long_, short)):
            continue
        if len(words) > len(have):
            notes[i] = note
        return
    notes.append(note)


def job_now(job, pm, pm_report):
    """What an open job does now, on one line ("" when nothing says): its PM's task in progress, then what
    its `waiting` report waits on, then its PM's board.md `## Now` line."""
    for t in (pm or {}).get("todos") or []:
        if t.get("status") == "in_progress" and t.get("content"):
            return t["content"].strip()
    if pm_report.get("type") == "waiting" and (pm_report.get("on") or "").strip():
        return "waits on " + pm_report["on"].strip().strip("`")
    for line in (text_section((pm or {}).get("board") or "", "Now") or "").splitlines():
        line = LEAD.sub("", line).strip().rstrip("*_`").strip()
        if line and line.lower() not in ("none", "-"):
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
        step = "reviewing" if phase == "reviewing" else "working"
    return step


def board_node(job, record, agents):
    """Job `job`'s PM on the board: its status in the runtime (`agents`: that runtime's list; None: not
    listed), its board.md, task list and cost from its folder, and its running subagents (subagents.json).
    It reports per job: the node carries no report."""
    folder = pm_job_dir(job)
    a = live_agent(record, agents or []) if record.get("agent") else None
    try:
        with io.open(os.path.join(folder, "board.md"), encoding="utf-8") as f:
            board = f.read()
    except (IOError, OSError, UnicodeDecodeError):
        board = ""
    # the agent's own task list, written by its OKe mod
    todos = read_json(os.path.join(folder, "todos.json"), [])
    todos = [t for t in todos if isinstance(t, dict)] if isinstance(todos, list) else []
    # what the agent's session has cost so far, written by its OKe mod after each turn
    cost = folder_cost(folder) if (os.path.exists(os.path.join(folder, "usage.json"))
                                   or os.path.exists(os.path.join(folder, "usage-prev.json"))) else None
    status = (a.get("agent_status") if a else "dead") if record.get("agent") else "never"
    return {"agent": job, "role": "pm", "status": status,
            "pane": (a or {}).get("pane_id") or record.get("pane"),
            "report": None, "board": board, "subagents": running_subagents(folder),
            "cost": cost if isinstance(cost, (int, float)) else None,
            "todos": [{"content": str(t.get("content", "")), "status": str(t.get("status", "pending"))}
                      for t in todos]}


def running_subagents(folder):
    """How many of a job PM's subagents run now: the entries of its subagents.json (the mod's list:
    [{"id", "type", "started", "ended"}]) with no `ended`. 0 when there is none or it cannot be read."""
    rows = read_json(os.path.join(folder, "subagents.json"), [])
    return len([r for r in rows if isinstance(r, dict) and not r.get("ended")]) if isinstance(rows, list) else 0


def board_tree(state, agents, only_key=None, only_job=None):
    """The board: one entry per role ({name, key, jobs, pm: None}), its jobs under it, each card with its job
    PM's node (`pm`, also in `agents`) and its running subagents' count. `agents`: OKe's runtime's list (a job
    PM recorded in another runtime is asked there). `only_key`: one role's; `only_job`: one job's card."""
    tree = []
    done = board_done()
    live = {places().name: agents}  # the list in hand: no second call for the same runtime

    def listed(record):
        there = record_runtime(record) or places().name
        if there not in live:
            try:
                live[there] = runtime_named(there).agents()
            except (HerdrError, StateError):
                live[there] = []
        return live[there]

    for key in all_keys(state):
        if only_key and key != only_key:
            continue
        if key not in state["pms"] and not any(pm_owns(j, key) and j.get("phase") not in DONE_PHASES
                                               for j in state["jobs"].values()):
            continue  # a removed PM's closed jobs: no line for it
        jobs = []
        for job in sorted(n for n, j in state["jobs"].items() if pm_owns(j, key)):
            if only_job and job != only_job:
                continue
            info = state["jobs"][job]
            record = job_pm_record(state, job)
            node = board_node(job, record, listed(record) if record.get("agent") else None)
            if node["status"] in ("dead", "never") and info.get("phase") in DONE_PHASES:
                node["status"] = "off"  # its job is done: nothing for it to do, not stuck
            waiting = (pending_items(job, info) or [None])[0]
            pm_report = read_header(os.path.join(pm_job_dir(job), "report.md")) or {}
            # the PM waits on a research or explore subagent of its own
            subagent = pm_report.get("type") == "waiting" and "subagent" in str(pm_report.get("on") or "")
            step = job_step(job, info, pm_report)
            steps, at = job_steps(step, is_answer(info))
            flow, notes = job_flow(job, step)
            now = "" if info.get("phase") in DONE_PHASES else job_now(job, node, pm_report)
            seq, _, report_at = pm_job_report(job)
            # when this step began: the PM's `waiting` report for it (planner, worker, review), else the phase
            since = report_at if pm_report.get("type") == "waiting" and pm_report.get("seq") == seq \
                and report_at else info.get("phase_at")
            jobs.append({"since": since,
                         "job": job, "phase": info.get("phase"), "agents": [node], "pm": node,
                         "words": users_words(os.path.join(oke_home(), "jobs", job)), "step": step,
                         "summary": job_summary(os.path.join(oke_home(), "jobs", job)), "steps": steps, "at": at,
                         "now": now, "flow": flow, "notes": notes,
                         "result": job_result(os.path.join(oke_home(), "jobs", job))
                         if info.get("phase") == "done" else "",
                         "size": info.get("size"), "direct": bool(info.get("direct")),
                         "auto": bool(info.get("auto")),
                         "subagent": subagent, "subagents": node["subagents"],
                         "handover": info.get("handover") if info.get("phase") == "done" else None,
                         "pending": waiting["kind"] if waiting else None,
                         "note": info.get("note_at"),
                         "oke_rule": bool(waiting and waiting.get("oke_rule")),
                         # where it works: its worktree, or the path itself
                         "path": native_path((info.get("worktree") or {}).get("path") or info["path"])
                         if info.get("path") else "path?"})
        if not only_job:
            jobs.extend(board_done_jobs(key, set(state["jobs"]), done))
        tree.append({"name": key, "key": key, "jobs": jobs, "pm": None})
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
                    "agents": [],
                    "words": users_words(folder), "step": "done", "summary": job_summary(folder),
                    "now": "", "result": job_result(folder),
                    "steps": steps, "at": at, "size": info.get("size"), "direct": bool(info.get("direct")),
                    "subagent": False, "subagents": 0, "pending": None,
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


QUESTION_KINDS = ("question", "blocked", "failed")
WAITING_WORDS = {"question": "your answer to a question",
                 "blocked": "your answer to a permission prompt", "failed": "your decision on a failure"}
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
        out.append((depth, "%s %s: %s%s%s" % (
            n["role"], n["agent"], n["status"], ", report " + n["report"] if n.get("report") else "",
            ", $%.2f" % n["cost"] if n.get("cost") else "")))
        for t in n.get("todos") or []:
            out.append((depth + 1, "%s %s" % (TODO_MARKS.get(t["status"], "o"), t["content"])))

    jobs = [j for repo in tree for j in repo["jobs"] if j["phase"] not in DONE_PHASES]
    # a done job waiting for the user's handover choice waits on the user too (the mod counts it the same)
    questions = len([j for j in jobs if j.get("pending") in QUESTION_KINDS]) + len(
        [j for repo in tree for j in repo["jobs"] if j.get("handover") == "waiting"])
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
            if job.get("subagents") and job["phase"] not in DONE_PHASES:
                now += ", %d subagent%s at work" % (job["subagents"], "" if job["subagents"] == 1 else "s")
            if job.get("handover") == "waiting":
                now += ", waiting for your handover choice (merge, PR, close or later)"
            elif job.get("handover") == "later":
                now += ", handover later: its change waits for you to say what to do with it"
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
    """One watcher round for a mod: who am I, new events, the watch's nudges, the board."""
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
        out["theme"] = config["theme"]
        out["statusline"] = config.get("statusline") is not False
        out["icons"] = config.get("icons") if config.get("icons") in ICON_SETS else "emoji"
        # a folder reached through a symbolic link has a second name (seen live: ~/.oke a link to
        # another disk): the mod reads a path under either as the one above
        out["aliases"] = path_aliases([out["home"], config["wiki_path"]])
        if role == "pm":
            # a job PM: its one job, where it works, its phase and its review round (the mod lets an
            # oke:reviewer start only with that round's prompt)
            info = state["jobs"].get(name) or {}
            cwd = job_cwd(info)
            out["pm"] = key  # its role: the mod gives its workers the role's wiki snapshot
            out["job_info"] = {name: {"cwd": shown_path(cwd) if cwd else None, "phase": info.get("phase"),
                                      "review_round": info.get("review_round"),
                                      "reviewer_prompt": info.get("reviewer_prompt")}}
            if name not in state["jobs"]:
                out["job_info"] = {}  # closing after its archive (closing_records): no job is open for it
            try:  # the status line's memory and learned-today of its role; the tick goes on without them
                import learn  # imports basic: not at the top
                out["self"] = {"memory": learn.memory_use(sys.modules[__name__], key),
                               "today": learn.learned_today(sys.modules[__name__], key)}
            except Exception:
                out["self"] = None
            out["nudges"] = []  # a stuck subagent is the job PM's own to see
        if role == "orchestrator":
            close_later()  # job PMs whose own command closed their job a minute ago
            clean_later()  # worktrees whose job PM ran in them, once it is gone
            migrate_job_pms()  # MIGRATION job-pms (delete once the user confirms the move at work)
            state = load_state()
            out["nudges"] = quiet_nudges(state)  # job PMs that did nothing a while
            daily_wiki_cleanup()  # at most once a day: pages nobody read for 30 days go to .archive/
            targets = [r for r in records(state) if r[0] == "pm"]
        elif role == "pm":
            targets = [r for r in records(state) if r[0] == "orchestrator" and places().owns_orchestrator]
        else:
            targets = []
        for t_role, t_name, t_key, t_rec in targets:
            a = live_agent(t_rec, agents)
            if a and not t_rec.get("session") and session_of(a):  # spawn could not see it yet
                update_record(t_role, t_key, t_name, {"session": session_of(a)})
        if args.board and role in ("orchestrator", "pm"):
            out["board"] = board_tree(state, agents, key if role == "pm" else None,
                                      name if role == "pm" else None)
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
    return seq if final_report(seq, report) else None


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


def next_work(open_jobs):
    """What a PM will do after the task it just answered, in words, for the compaction at that boundary: its
    jobs still open, as [(job, phase, folder)]."""
    parts = []
    for job, phase, folder in open_jobs:
        goal = assignment_goal(folder)
        parts.append("job %s is open (%s)%s" % (job, phase, ": " + goal if goal else ""))
    return "; ".join(parts)


def cmd_boundary(args):
    """The assignments this job PM has answered, as `job:seq`. A new
    one since the mod last looked is a task boundary, where the mod compacts when the
    context is at least `min_percent` full, keeping what `next` needs."""
    state = load_state()
    me, _ = whoami(state, args.pane, args.session)
    out = {"role": None, "answered": [], "next": "", "min_percent": load_config().get("compact_min_percent", 30)}
    if me is not None:
        out["role"] = me[0]
    if me is not None and me[0] == "pm":
        open_jobs = []
        for job in [me[1]] if me[1] in state["jobs"] else []:
            folder = pm_job_dir(job)
            seq = answered(folder)
            if seq is not None:
                out["answered"].append("%s:%s" % (job, seq))
            info = state["jobs"].get(job, {})
            if info.get("phase") not in (None, "done", "failed"):
                # answered and still open: the next step of that job comes back to the PM
                open_jobs.append((job, info["phase"], folder))
        out["next"] = next_work(open_jobs)
    print(json.dumps(out, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- status

def cmd_status(args):
    # herdr calls are slow (seconds each): make them before taking the lock, so
    # spawn and the ticks do not time out on it. The agent list may then be a few
    # seconds old: an agent that just started can show as dead until the next status.
    if args.claim and not os.environ.get("OKE_RUNTIME"):
        # one runtime per OKe home, chosen by where the orchestrator starts
        want = default_runtime()
        with locked():
            current = load_state()
            if current.get("runtime") != want:
                current["runtime"] = want
                save_state(current)
    if places().inside():
        herdr_info = (places().missing(), list_agents())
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
    if tab and hasattr(places(), "name_tab"):
        try:
            places().name_tab(tab, ORCH_TAB)
        except HerdrError:
            pass  # only its name: the orchestrator works without it
    for job in result.pop("_move", []):
        # one copy of each job PM: stopped where it ran, then resumed here (an open job) with its conversation
        try:
            how = job_pm_running(job) if job in open_jobs(load_state()) else (
                "closed" if retire_other_pm(job) else None)
            result["jobs"][job]["class"] = "alive" if how in ("alive", "resumed", "spawned") else how or "disconnected"
        except (StateError, HerdrError, DialogError) as e:
            result["jobs"][job]["class"] = "disconnected"
            result["jobs"][job]["why"] = str(e)
    result["tells"] = []
    if not code and places().inside():
        close_later()  # job PMs whose own command closed their job a minute ago
        clean_later()  # worktrees whose job PM ran in them, once it is gone
        result["kept_worktrees"] = kept_worktrees() or []  # never one just removed
        # MIGRATION job-pms (delete once the user confirms the move at work): the orchestrator's alone, so a
        # job PM's `status` never takes the tells meant for it
        if orchestrator_calls(args):
            migrate_job_pms(force=True)
            result["tells"] = take_migrated_tells()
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
    result = {"herdr": {"inside": places().inside(), "missing": []},
              "state_recovered": bool(state.get("_recovered")),
              "orchestrator_conflict": None, "pms": {}, "jobs": {}, "kept_worktrees": []}
    # every key above (and in each job below) is always there: empty, false or null when it has nothing

    result["herdr"]["missing"], agents = herdr_info
    dead = "dead" if agents is not None else "unknown"
    agents = agents or []
    changed = False

    for key, repo in state["pms"].items():
        # a role: its sessions are its jobs' PMs (each job below)
        result["pms"][key] = {"pm_dir": pm_dir(key).replace("\\", "/"), "places": repo.get("places") or [],
                              "open_jobs": sorted(open_jobs(state, key))}

    for name, job in state["jobs"].items():
        key = job.get("pm")
        record = job_pm_record(state, name)
        here = (record_runtime(record) or places().name) == places().name
        found = live_agent(record, agents) if record.get("agent") and here else None
        if found:
            pane = found.get("pane_id")
            if pane and pane != record.get("pane"):
                record["pane"] = pane
                changed = True
            # the session id does not exist yet when spawn records a resumed agent
            if session_of(found) and session_of(found) != record.get("session"):
                record["session"] = session_of(found)
                changed = True
        if found:
            cls = "alive"
        elif job.get("phase") in DONE_PHASES:
            cls = "closed"  # nothing to resume: its job is finished
        elif not record.get("agent"):
            cls = "not_started"  # its PM starts with its first `job give`
        else:
            cls = "disconnected" if dead == "dead" else "unknown"
        result["jobs"][name] = {"phase": job.get("phase"), "class": cls, "pm": key,
                                "pm_agent": name, "pm_pane": record.get("pane"),
                                "pm_session": record.get("session"),
                                "path": job.get("path"),
                                "pm_seq": pm_job_report(name)[0],
                                "pm_job_dir": pm_job_dir(name).replace("\\", "/"),
                                "size": job.get("size"), "direct": bool(job.get("direct")),
                                "base": job.get("base"),
                                # its own worktree, once the PM made one
                                "worktree": (job.get("worktree") or {}).get("path")}

    here = places().whoami()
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
            before = state["orchestrator"].get("session")
            state["orchestrator"]["pane"] = here
            state["orchestrator"].update(own_session(here, agents))
            if os.environ.get("CLAUDE_CODE_SESSION_ID"):  # the caller's own session, which herdr may not know yet
                state["orchestrator"]["session"] = os.environ["CLAUDE_CODE_SESSION_ID"]
            if before and before != state["orchestrator"].get("session"):
                # a new orchestrator session counts its cost from zero: keep what the last one cost (seen live:
                # `oke cost` lost the first orchestrator's dollars after a restart)
                bank_usage(oke_home())
            if not any(a.get("pane_id") == here and a.get("name") == ORCH_NAME for a in agents):
                state["orchestrator"]["agent"] = None
            changed = True
            result["_name_tab"] = here  # its tab is named oke, after the lock (a slow call)
        for name in sorted(state["jobs"]) if not code else []:
            if other_era(job_pm_record(state, name)):
                result.setdefault("_move", []).append(name)  # moved after the lock (slow calls)
                # not dead: it comes back here with its conversation
                result["jobs"][name]["class"] = "moved"
    if changed or state.get("_recovered"):
        save_state(state)
    result["kept_worktrees"] = kept_worktrees(state) or []
    return code, result


# ---------------------------------------------------------------- MIGRATION job-pms
# MIGRATION job-pms (delete once the user confirms the move at work): this whole section, its calls in cmd_tick,
# cmd_status and cmd_pending, and "layout", "layout_tried", "migrated_tells" in core.KEPT_KEYS

MIGRATE_EVERY = 300  # MIGRATION job-pms: seconds between the orchestrator's ticks' tries of a move left unfinished
MOVED_TEXT = ("Job %s: continue (moved to a job PM: read your assignment, report.md, plan.md and the worker's last "
              "report%s)")  # MIGRATION job-pms


def migrate_job_pms(force=False, now=None):
    """MIGRATION job-pms (delete once the user confirms the move at work). The move from one PM session per
    role, with a worker and a reviewer session per job, to one PM session per job, done once (state["layout"]
    = 2) on the orchestrator's first tick or status under this code: each role's PM session and each job's
    worker and reviewer session closes and its record goes; the PM of each open job that was handed over
    under the older layout starts, and a tell for it waits for the orchestrator (take_migrated_tells), unless
    its job PM already ran (it lost no turn). A job whose role is gone is skipped for good (it has no PM to
    start). What a runtime could not do now (it did not answer) is tried again later: at the next status
    (`force`), or a tick MIGRATE_EVERY seconds on. True when the move is done."""
    state = load_state()
    if state.get("layout") == 2:
        return True
    if not state["pms"] and not state["jobs"]:
        # nothing from before: this home starts in the new layout, so no later job reads as moved
        with locked():
            current = load_state()
            if not current["pms"] and not current["jobs"] and current.get("layout") != 2:
                current["layout"] = 2
                save_state(current)
        return True
    now = now or time.time()
    if not force and now - (state.get("layout_tried") or 0) < MIGRATE_EVERY:
        return False
    if not try_lock("migrate-job-pms"):
        return False  # another tick moves it now
    try:
        with locked():
            current = load_state()
            current["layout_tried"] = now
            for job, info in current["jobs"].items():
                # marked before its records go: a later try still knows it
                if older_job(current, info):
                    info["old_layout"] = True
            save_state(current)
        failed = []
        old = [("pm", key, (entry or {}).get("pm")) for key, entry in sorted(state["pms"].items())]
        old += [(role, job, (info or {}).get(role)) for job, info in sorted(state["jobs"].items())
                for role in ("worker", "reviewer")]
        for role, name, rec in old:
            if rec is None:
                continue
            if isinstance(rec, dict) and close_record(rec):
                failed.append("%s %s" % (role, name))  # it may still run: kept, closed at the next try
                continue
            with locked():
                current = load_state()
                holder = (current["pms"] if role == "pm" else current["jobs"]).get(name)
                if isinstance(holder, dict) and holder.get(role) == rec:
                    holder.pop(role)
                    save_state(current)
        roles = load_state()["pms"]
        for job, info in sorted(load_state()["jobs"].items()):
            if (info.get("phase") in DONE_PHASES or not info.get("sent_seq") or info.get("migrated")
                    or not info.get("old_layout")):
                continue
            how, tell = None, False
            if info.get("pm") not in roles:
                # its role was removed: no PM to start, and trying again would never end
                log_feedback("dead", "moving job %s to a job PM: its role %s is gone; skipped"
                             % (job, info.get("pm")), info.get("pm"), job)
                how = "skipped"
            else:
                try:
                    how = job_pm_running(job)
                except (StateError, HerdrError, DialogError) as e:
                    failed.append("job %s" % job)
                    log_feedback("dead", "moving job %s to a job PM: %s" % (job, str(e)[:200]), info.get("pm"), job)
                    continue
                tell = how != "alive"  # a job PM that already ran lost no turn: nothing to tell it
            with locked():
                current = load_state()
                j = current["jobs"].get(job)
                if j is not None:
                    j["migrated"] = how  # started (and told), or skipped: a later try leaves it
                    line = "SendMessage %s: %s" % (job, MOVED_TEXT % (job, reports_named(job)))
                    tells = current.setdefault("migrated_tells", [])
                    if tell and line not in tells:
                        tells.append(line)
                    if not tells:
                        current.pop("migrated_tells", None)
                    save_state(current)
        if failed:
            return False
        with locked():
            current = load_state()
            current["layout"] = 2
            current.pop("layout_tried", None)
            for j in current["jobs"].values():
                j.pop("migrated", None)
                j.pop("old_layout", None)
            save_state(current)
        return True
    finally:
        unlock("migrate-job-pms")


def older_job(state, info):
    """MIGRATION job-pms: does job record `info` come from the older layout: a worker or reviewer session, or,
    with no job PM record of its own, its role's PM session or a hand-off (a job PM's first hand-off records it)?"""
    if info.get("worker") or info.get("reviewer"):
        return True
    return not info.get("session") and bool((state["pms"].get(info.get("pm")) or {}).get("pm") or info.get("sent_seq"))


def mark_new_layout(state):
    """MIGRATION job-pms: a home with no record of the older layout is in the new one (state["layout"] = 2; the
    caller saves it), so its jobs never get a move's tell. A role or job made here comes after the move."""
    if state.get("layout") == 2:
        return
    if not any((e or {}).get("pm") for e in state["pms"].values()) and \
            not any(older_job(state, j) for j in state["jobs"].values()):
        state["layout"] = 2


def orchestrator_calls(args):
    """MIGRATION job-pms: is the caller the orchestrator (`status --claim`, or its session or place)? The move's
    tells are for it alone. A mod's call names its place (`--pane`, `--session`)."""
    if getattr(args, "claim", False):
        return True
    try:
        state = load_state()
        if getattr(args, "pane", None):
            me = whoami(state, args.pane, getattr(args, "session", None))[0]
        else:
            me = calling_agent(state)
    except (StateError, HerdrError):
        return False
    return bool(me) and me[0] == "orchestrator"


def take_migrated_tells():
    """MIGRATION job-pms: the tells the move queued for the orchestrator, once: they go as they are shown
    (`status`, `pending --full`)."""
    if not load_state().get("migrated_tells"):
        return []
    with locked():
        current = load_state()
        tells = current.pop("migrated_tells", None) or []
        save_state(current)
    return tells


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
        pane = places().whoami()
        return whoami(state, pane, sid)[0] if pane else None
    except HerdrError:
        return None


JOB_COMMANDS = {}  # actions with a function of their own (filled after their definitions)


def cmd_job(args):
    if args.action in JOB_COMMANDS:
        return JOB_COMMANDS[args.action](args)
    if args.action == "tell":
        return cmd_job_tell(args)
    if args.action == "handover":
        return cmd_job_handover(args)
    if args.action in ("work", "review", "verdict", "worked"):
        return {"work": cmd_job_work, "review": cmd_job_review, "verdict": cmd_job_verdict,
                "worked": cmd_job_worked}[args.action](args)
    if args.action == "dismiss":  # the user's click on the board's X
        return dismiss_job(args.slug)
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
        # closed for good: its PM's session closes and its folder goes to the archive (seen live: a
        # cancelled job stayed open, and the orchestrator brought it up at every start). Its worktree stays.
        code, text = quietly(move_job, argparse.Namespace(action="archive", slug=args.slug))
        out = {"job": args.slug, "cancelled": True}
        closed = not any(line.startswith("not_closed: ") for line in text.splitlines())
        if code:
            out["archive_failed"] = "run `$OKE job archive %s` again later" % args.slug
        if code or not closed:  # its job PM may still run: it stops on this message
            out["tell"] = ("SendMessage %s: Job %s was cancelled by the user. Stop its work and write no report "
                           "for it." % (args.slug, args.slug))
        for line in text.splitlines():
            if line.startswith("kept_worktree: "):
                out["kept_worktree"] = line[len("kept_worktree: "):]
            if line.startswith("not_closed: "):  # the runtime did not close its PM: the user closes it
                out["not_closed"] = [line[len("not_closed: "):]]
        print(json.dumps(out))
        return 0
    return move_job(args)


def move_job(args):
    """The rest of `oke job` (code that finishes a job calls it itself)."""
    if args.action == "archive":
        open_phase = archive_refusal(args.slug, load_state())
        if open_phase:
            return fail(open_phase)
    now = load_state()["jobs"].get(args.slug) or {}
    if args.action == "archive" or (args.action == "clean" and now.get("phase") in DONE_PHASES
                                     and now.get("handover") not in DELIVERIES):
        # the job closes (a finished job's worktree goes, too): its PM with it. A handover the PM still
        # delivers keeps it. One the runtime did not close is named (`not_closed`): the user closes it
        left = close_job_pm(args.slug)
    else:
        left = None
    if args.action == "clean":  # runtime and git, and only a finished job: no state lock
        if pm_holds_worktree(args.slug, wait=not own_pm_calls(args.slug)):
            return defer_clean(args.slug, args.force)
        if not left:
            return clean_job(args.slug, args.force)
        code, text = quietly(lambda _: clean_job(args.slug, args.force), None)
        try:
            out = json.loads(text)
            out["not_closed"] = [left]
            text = json.dumps(out, ensure_ascii=False) + "\n"
        except ValueError:
            pass  # a refusal: it said why on stderr
        sys.stdout.write(text)
        return code
    with locked():
        code = job_locked(args)
    if left and not code:
        print("not_closed: %s" % left)  # the job's PM may still run there: the user closes it
    return code


def pm_session_of(state, job):
    """Job `job`'s PM session record: its job's, else the one closing after its archive (closing_records)."""
    rec = job_pm_record(state, job)
    if rec.get("agent"):
        return rec
    return next((r[3] for r in closing_records(state) if r[1] == job), {})


def own_pm_calls(job):
    """Does job `job`'s own PM run this command (its Claude Code session)?"""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    return bool(sid) and sid == pm_session_of(load_state(), job).get("session")


def pm_holds_worktree(job, wait=False):
    """Does job `job`'s PM run in the worktree OKe made for it (Windows cannot delete a folder a process runs
    in)? `wait`: its PM was just closed: give it STOP_POLLS half seconds to be gone. The runtime that cannot
    say counts as yes."""
    for attempt in range(STOP_POLLS if wait else 1):
        state = load_state()
        rec = pm_session_of(state, job)
        info = state["jobs"].get(job) or job_record(job)[0] or {}
        if not rec.get("agent") or not in_worktree(info, rec.get("cwd")):
            return False
        try:
            if not live_agent(rec, record_agents(rec)):
                return False
        except (HerdrError, StateError):
            pass
        if attempt + 1 < (STOP_POLLS if wait else 1):
            time.sleep(0.5)
    return True


def defer_clean(job, force):
    """`job clean` while job `job`'s PM still runs in its worktree (its own command, or it is closing): the
    orchestrator's next look removes it once the PM is gone (clean_later)."""
    with locked():
        state = load_state()
        cleans = [c for c in state.get("cleans") or [] if isinstance(c, dict) and c.get("job") != job]
        state["cleans"] = cleans + [{"job": job, "force": bool(force), "at": time.time()}]
        save_state(state)
    print(json.dumps({"job": job, "result": "deferred",
                      "note": "its PM runs in the worktree, and Windows cannot delete a folder a process runs in: "
                              "OKe removes the worktree and the branch once the PM is closed (the orchestrator's "
                              "next look), and logs the result as an event"}, ensure_ascii=False))
    return 0


def clean_later():
    """Run each deferred `job clean` (defer_clean) whose job PM is gone now; one whose PM still runs waits."""
    state = load_state()
    due = [c for c in state.get("cleans") or [] if isinstance(c, dict) and c.get("job")
           and not pm_holds_worktree(c["job"])]
    if not due:
        return
    for c in due:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, text = quietly(lambda _: clean_job(c["job"], c.get("force")), None)
        log_event("job %s: worktree %s" % (c["job"], "removed" if not code else
                                             "not removed: " + err.getvalue().strip()[:300]))
    with locked():
        state = load_state()
        left = [c for c in state.get("cleans") or [] if c not in due]
        if left:
            state["cleans"] = left
        else:
            state.pop("cleans", None)
        save_state(state)


# ---------------------------------------------------------------- routine steps in one command

def quietly(fn, args):
    """(exit code, stdout) of a command function run inside another command."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(args)
    return code, buf.getvalue()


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
    write_text_atomic(path, u"\n".join(lines) + u"\n")
    return seq, path


def orchestrator_pane(state):
    """The orchestrator's herdr pane (PM tabs open in its workspace), or None."""
    pane = (state.get("orchestrator") or {}).get("pane") or ""
    if ":" in pane and not pane.startswith("session:"):
        return pane
    return None


def spawn_quietly(job, place, resume):
    """(exit code, what spawn said on stderr) of starting job `job`'s PM in `place`."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code, _ = quietly(cmd_spawn, argparse.Namespace(job=job, pane=place, resume=resume))
    return code, err.getvalue()


def job_pm_place(job, info, state, avoid=None, record=None):
    """Where job `job`'s PM starts: in herdr the first pane of its worktree's workspace while it is free (as its
    worker's session started there before; never `avoid`, a dead claude's pane, whose shell it leaves
    garbled), else the place place_for_job_pm makes. `record`: the session to resume (job_place)."""
    rt = places()
    where = job_place(job, info, record)
    spare = (info.get("worktree") or {}).get("place")
    if rt.name == "herdr" and spare and spare != avoid and where["cwd"]:
        try:
            if free_place(rt, spare) and same_dir(rt.place_cwd(spare), where["cwd"]):
                return spare
        except HerdrError:
            pass
    return rt.place_for_job_pm(where, orchestrator_pane(state))


def job_pm_running(job, fresh=False):
    """Make sure job `job`'s PM runs: alive, or started again: with its last session's conversation
    (`--resume`) when it has one, else a fresh session (its first prompt). `fresh`: a new session even then
    (`job revive --fresh`). Returns how ("alive", "resumed", "spawned"); raises StateError with what to tell
    the user."""
    state = load_state()
    info = state["jobs"].get(job)
    if info is None:
        raise StateError("unknown job %s" % job)
    if info.get("pm") not in state["pms"]:
        raise StateError("job %s has no PM: `$OKE pm add` one, then give it the job" % job)
    if other_era(job_pm_record(state, job)):
        if not retire_other_pm(job):
            raise StateError("the PM of job %s still runs in %s and could not be stopped there: stop it, then try "
                             "again" % (job, record_runtime(job_pm_record(state, job))))
        state = load_state()
    live = pm_liveness(state, job)
    if live:
        return "alive"
    # a resumed session gets its conversation back, never its subagents: the rows of the old session's go once
    # this one runs (gone), and only when the runtime said the old one was gone (a herdr hiccup is no answer)
    t0 = time.time()
    gone = (lambda how: (lose_subagents(job, before=t0) if live is False else None) or how)
    old = job_pm_record(state, job)
    old_pane, old_terminal = old.get("pane"), old.get("terminal")
    resume = old.get("session") if old.get("session") and not fresh else None
    if not os.path.isdir(pm_job_dir(job)):
        os.makedirs(pm_job_dir(job))
    place = job_pm_place(job, info, state, old_pane, old if resume else None)
    code, said = spawn_quietly(job, place, resume)
    if code and resume:
        if "agent name in use" in said or agent_named(job):
            # another hand-off started it, or the resumed session showed up late: never a second copy
            return "alive" if "agent name in use" in said else gone("resumed")
        log_feedback("dead", "the PM of job %s could not be resumed (%s): started fresh" % (job, said.strip()[:200]),
                     info.get("pm"), job)
        # the fresh start's place is worked out again for it (pm_home, as the job is now), never the failed
        # resume's pane (a failed claude leaves its shell garbled); the record says the folder it really runs
        # in (cmd_spawn)
        info = load_state()["jobs"].get(job) or info
        fresh_place = job_pm_place(job, info, state, place)
        if fresh_place != place and places().name == "herdr" and place != (info.get("worktree") or {}).get("place")                 and place_holds_agent(place, job) is False:
            try:
                places().close(place)  # the failed resume's tab (herdr makes a new one every time)
            except HerdrError:
                pass
        place = fresh_place
        code, said = spawn_quietly(job, place, None)
        resume = None
    if code:
        held = place_holds_agent(place, job)
        if "stopped at a dialog" not in said and "removed while it started" not in said and held is False:
            # the place was made for this start (place_for_job_pm makes a new tab every time): a failed claude
            # left in it piles up tabs (seen live: four calcpm tabs). It stays at a dialog, for the user to
            # answer, and when an agent runs there or under the job's name (the start only looked failed) or
            # the runtime cannot say (a closed PM is worse than a spare tab)
            try:
                places().close(place)
            except HerdrError:
                pass
        if pm_alive(load_state(), job):  # another hand-off started it meanwhile
            return "alive"
        raise StateError("the PM of job %s could not be started: %s" % (job, said.strip() or "spawn failed"))
    close_dead_place(old_pane, old_terminal, place)
    return gone("resumed" if resume else "spawned")


CONTINUE_TEXT = ("Job %s: continue (your session started again: read your assignment, report.md, plan.md and the "
                 "worker's last report%s)")


def reports_named(job):
    """`: <path>` (`s: <path>, <path>`): the workers' reports of job `job`'s work since its last `job work`
    (work_reports), for a line that sends a job PM or a new worker back to them; "" before any."""
    paths = [p.replace("\\", "/") for p in work_reports(child_folder(job, "worker"))]
    return (("s: " if len(paths) > 1 else ": ") + ", ".join(paths)) if paths else ""


def revive_job_pm(job, fresh=False):
    """`job revive` of one job: (how its PM runs now, the tell for the orchestrator or None). `fresh`: close
    it if it runs and start a new conversation (after an OKe update, so it works by the new rules)."""
    if fresh:
        left = stop_pm(load_state(), job)
        if left:
            raise StateError("the PM of job %s still runs in %s: close it, then run this again" % (job, left))
        for _ in range(STOP_POLLS):
            if not pm_alive(load_state(), job):
                break
            time.sleep(0.5)
        else:
            raise StateError("the PM of job %s still runs: close it, then run this again" % job)
    started = job_pm_running(job, fresh=fresh)
    info = load_state()["jobs"].get(job) or {}
    seq, header, _ = pm_job_report(job)
    owed = seq is not None and info.get("sent_seq") == seq and not final_report(seq, header)
    # a new or resumed session lost the turn its old one was in: it goes on with what it owes
    tell = ("SendMessage %s: %s%s" % (job, CONTINUE_TEXT % (job, reports_named(job)), language_line(job))
            if started != "alive" and owed else None)
    return started, tell


def stop_pm(state, job):
    """Close job `job`'s PM session now (best effort). Returns its pane when it may still run."""
    return close_record(job_pm_record(state, job))


def cmd_job_revive(args):
    """`job revive <job> [--fresh]`: start job `job`'s PM again (its last conversation, or a new one)."""
    info = load_state()["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job %s" % args.slug)
    try:
        started, tell = revive_job_pm(args.slug, args.fresh)
    except (StateError, HerdrError, DialogError) as e:
        return fail(str(e))
    out = {"job": args.slug, "pm": info.get("pm"), "pm_agent": args.slug, "pm_started": started}
    if tell:
        out["tell"] = tell
    print(json.dumps(out, ensure_ascii=False))
    return 0


def free_place(rt, place):
    """Place `place` is still there and no agent runs in it."""
    return rt.place_exists(place) and not any(a.get("pane_id") == place for a in rt.agents())


def close_dead_place(pane, terminal, new):
    """A dead PM's old tab, once it runs again elsewhere (a new tab, as a killed claude leaves its shell
    unusable): closed when it is still that PM's terminal (herdr gives pane ids out again, a terminal id
    never) and no agent runs in it (best effort)."""
    rt = places()
    if not pane or not terminal or pane == new or rt.name != "herdr":
        return
    try:
        if rt.place_id(pane) == terminal and free_place(rt, pane):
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
    """The PM's message for a new assignment. A short Instruction rides in it, so the PM need not read the
    assignment for it."""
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
    # the PMs to consult are in the intake's header, which the message leaves out: the job PM reads their
    # wikis itself, read-only (no PM-to-PM messages)
    consult = str(((read_header(intake) or {}) if text is not None else {}).get("consult") or "").strip()
    if consult and consult.lower() != "none":
        roles = [r for r in re.split(r"[,\s]+", consult) if r]
        known += u" Consult PMs: %s (read their wikis, never write them)." % ", ".join(
            u"%s (wiki: %s)" % (r, pm_wiki_path(r).replace("\\", "/")) for r in roles)
    if body is None:
        return known
    flat = u"; ".join(" ".join(line.split()) for line in body.splitlines() if line.strip())
    if len(flat) <= INTAKE_IN_MESSAGE:
        return u" Its intake: %s." % flat + known
    return u" Its intake is long: read %s." % intake.replace("\\", "/") + known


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
    if info.get("phase") in DONE_PHASES:
        # seen live: a design given to a done job stayed done, and its PM's replies never reached `pending`
        return fail("job %s is %s: it takes no assignment. %s" % (job, info["phase"], (
            "To continue it, `job reopen %s` first (it goes back to intake)" % job if info["phase"] == "done"
            else "Start a new job")))
    if kind == "plan" and not (info.get("path") and info.get("git_key")) and not pathless(job, info):
        # the job's PM opens where the job works, so the path comes first: the PM no longer looks for it
        return fail("job %s has no path: set the job's path first (`job path %s <path>`; ask the user when you "
                    "cannot tell). A job that reads no folder at all: `path: none` in its intake's header"
                    % (job, job))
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
    code = record_handed(job)
    if code:
        return code
    try:
        started = job_pm_running(job)
    except (StateError, HerdrError, DialogError) as e:
        return fail("job %s's assignment is written (seq %d), but %s. Tell the user; once its PM runs (`job revive "
                    "%s`), SendMessage %s: %s" % (job, seq, e, job, job, message))
    # the job's PM is named after the job
    print(json.dumps({"job": job, "kind": kind, "seq": seq, "phase": load_state()["jobs"][job].get("phase"),
                      "pm": info["pm"], "pm_agent": job, "pm_started": started, "assignment": shown,
                      "tell": "SendMessage %s: %s" % (job, message)}, ensure_ascii=False))
    return 0


def pathless(job, info):
    """A job that may be planned with no path: an answer, or one whose intake's header says `path: none`
    (a question that reads no folder). Its PM opens beside the orchestrator."""
    if is_answer(info):
        return True
    head = read_header(os.path.join(oke_home(), "jobs", job, "intake.md")) or {}
    return str(head.get("path") or "").strip().strip("`").lower() in ("none", "no", "-")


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
    if hands_over(info) and kind not in DELIVERIES:
        with locked():
            state = load_state()
            if args.slug in state["jobs"]:
                state["jobs"][args.slug]["handover"] = "waiting"
                save_state(state)
        out = handover_choices(args.slug, load_state()["jobs"][args.slug])
        print(json.dumps({"job": args.slug, "phase": "done", "handover": out}, ensure_ascii=False))
        return 0
    # delivered (a merge, a PR, a commit): the PM cleaned up what it judged before its done report; a PR's
    # worktree stays until the PR merges
    return cmd_job(argparse.Namespace(action="archive", slug=args.slug))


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


# what the worker delivers for the user (agents/worker.md says how)
DELIVERIES = ("merge", "pr", "commit", "commit-push")
HANDOVER_LABELS = {
    "revise": "Ask for changes (same job and worker, reviewed again)",
    "merge": "Merge into {base} (and push it, when it has a remote)",
    "pr": "Open a pull request into {base} (the worktree stays until it merges)",
    "commit": "Commit the job's files here",
    "commit-push": "Commit the job's files here and push",
    "later": "Decide later (the job stays waiting; nothing is asked again)",
    "close": "Close the job as it is (nothing is delivered; its changes stay where they are)",
}
HANDOVER_TEXT = (
    "The user chose for job {job}: {label}.{words}\nHave a worker deliver it: spawn an oke:worker subagent "
    "(`$OKE job work {job}` says how) with `Job {job}: handover: {choice}{base_word}`{words_tail} and the work's "
    "report{reports}. It delivers it "
    "and reports to you. After a merge, clean up as your skill says (Handover). Then report done.")
REVISE_TEXT = ("The user wants changes to the finished job: {text}\nGive them to a worker subagent (`$OKE job work "
               "{job}` says how), with the work's report{reports}. It works and gets its review as before. Report "
               "done again.")


def default_branch(cwd):
    code, ref = git_out(cwd, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if code == 0 and ref.strip():
        return ref.strip().split("/", 1)[-1]
    for name in ("main", "master"):
        if git_out(cwd, "rev-parse", "-q", "--verify", "refs/heads/" + name)[0] == 0:
            return name
    return "main"


def job_base(info, cwd):
    """The branch a job's worktree branched from, which its change goes back into: recorded as the worktree was
    made (the checkout's branch then); a worktree from before that record: the repository's default branch."""
    return (info.get("worktree") or {}).get("base_branch") or info.get("base") or default_branch(cwd)


def branch_state(job, info):
    """What the finished job's change is now: {in_place, branch, base, uncommitted, ahead, pushed, pr, merged}."""
    cwd = native_path(job_cwd(info) or "")
    wt = (info.get("worktree") or {}).get("path")
    out = {"in_place": not wt, "branch": None, "base": None, "uncommitted": False, "ahead": 0, "pushed": False,
           "pr": None, "merged": False}
    if not cwd or not os.path.isdir(cwd):
        return out
    files = [] if wt else (info.get("review_files") or [])
    code, changed = status_names(cwd, *files)
    # every file git shows counts: what is no work belongs in the repository's .gitignore, never in a list here
    changed = changed if code == 0 else []
    out["uncommitted"] = bool(changed)
    out["changed"] = changed  # the handover line names them: what "uncommitted" means is then plain
    if files:  # in place, only the job's files were asked: what else is uncommitted there is named apart
        # the job's folder only (`.`), not the whole repository a subfolder job sits in; an untracked folder as one
        # name (a Homebrew Cellar/ can hold tens of thousands of files), and none that holds a file of the job's
        code, rest = status_names(cwd, ".", each_file=False)
        mine = set(changed)
        out["others"] = [n for n in rest if n not in mine
                         and not (n.endswith("/") and any(m.startswith(n) for m in mine))] if code == 0 else []
    if not wt:
        return out
    branch = job_branch(job)
    base = job_base(info, cwd)
    out.update(branch=branch, base=base)
    code, n = git_out(cwd, "rev-list", "--count", "%s..%s" % (base, branch))
    out["ahead"] = int(n.strip()) if code == 0 and n.strip().isdigit() else None  # None: base unknown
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


def status_names(cwd, *paths, **kw):
    """(exit code, [path]) of what `git status` shows uncommitted in `cwd` (only under `paths` when given): each
    untracked file by name (-uall, never `newdir/` for newdir/a.py), a rename by its new name, and every name as
    it is (-z, quotepath off: a space, " -> " or a Korean letter in a name comes back unchanged).
    `each_file=False`: an untracked folder comes back as one name, `dir/` (git's default)."""
    p = run_timed(["git", "-c", "core.quotepath=off", "-C", cwd, "status", "--porcelain", "-z"]
                  # -unormal, never the user's status.showUntrackedFiles=no: untracked files are always shown
                  + (["-uall"] if kw.get("each_file", True) else ["-unormal"])
                  + (["--"] + list(paths) if paths else []), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    fields = p.stdout.decode("utf-8", "replace").split("\0")
    names, i = [], 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        names.append(entry[3:])
        if entry[0] in "RC" or entry[1] in "RC":
            i += 1  # a rename's or copy's source: a field of its own
    return p.returncode, names


def uncommitted_words(st):
    names = st.get("changed") or []
    shown = ", ".join(names[:3]) + (" and %d more" % (len(names) - 3) if len(names) > 3 else "")
    return "uncommitted changes (%s)" % shown if names else "uncommitted changes"


def handover_line(st):
    if st["in_place"]:
        # seen live: "nothing left to commit" for a folder git still showed untracked files in (not the job's)
        line = "in place: %s" % (uncommitted_words(st) if st["uncommitted"] else "no job files left to commit")
        others = st.get("others") or []
        if others:
            line += "; uncommitted there, not this job's: %s" % (
                ", ".join(others[:3]) + (" and %d more" % (len(others) - 3) if len(others) > 3 else ""))
        return line
    if st["pr"]:
        return "branch %s: pull request open (%s)" % (st["branch"], st["pr"])
    if st["merged"]:
        return "branch %s: already in %s" % (st["branch"], st["base"])
    bits = ["%d commit%s ahead of %s" % (st["ahead"], "" if st["ahead"] == 1 else "s", st["base"])
            if st["ahead"] is not None else "no branch %s to compare with" % st["base"]]
    if st["uncommitted"]:
        bits.append(uncommitted_words(st))
    bits.append("branch pushed" if st["pushed"] else "branch not pushed")
    return "branch %s: %s" % (st["branch"], ", ".join(bits))


def hosted_url(url):
    r"""Is a remote's URL on a host (`https://...`, `ssh://...`, `git@host:path`), where a pull request can be
    opened? A local path, `file://` or a Windows drive (`C:\...`) is not."""
    url = url.strip()
    if re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        return not url.lower().startswith("file://")
    return bool(re.match(r"^(?:[^@/\\\s]+@)?[^/\\\s:]+:", url)) and not re.match(r"^[a-z]:", url, re.I)


def has_remote(cwd, main=None):
    """Does the repository at `cwd` have a remote on a host (`git remote -v`; see hosted_url)? A remote that is a
    folder holds no pull requests (seen live: `pr` offered for a local bare origin, `gh pr create` failed).
    `cwd` gone (a removed worktree): its main checkout `main` says. A folder git cannot read counts as yes."""
    for folder in (cwd, main):
        if folder and os.path.isdir(folder):
            code, lines = git_out(folder, "remote", "-v")
            if code == 0:
                return any(len(l.split()) >= 2 and hosted_url(l.split()[1]) for l in lines.splitlines())
    return True


def handover_choices(job, info):
    """The handover question for a finished job: one line of where its change is, and always the same choices:
    merge, PR (when the repository has a remote), later for a worktree; commit, commit and push, later for a job in
    place. What the change's state asks for (nothing left to merge, a PR open already) is the worker's to judge
    as it delivers."""
    st = branch_state(job, info)
    # close: the user handled the change, or wants none of it delivered (seen live: an orchestrator took the
    # user's "완료(태깅)" for `later`, then said the job was archived)
    keys = (["revise", "commit", "commit-push", "close", "later"] if st["in_place"]
            else ["revise", "merge", "pr", "close", "later"])
    if not has_remote(native_path(job_cwd(info) or ""), native_path(repo_dir(info.get("git_key")) or "")
                      if info.get("git_key") else native_path(info.get("path") or "")):
        # seen live: a pull request offered for a repository with nowhere to open one (nor to push to)
        keys = [k for k in keys if k != "pr"]
    notes = [{"kind": n[0], "text": n[1]} for n in job_flow(job, "done")[1]]
    return {"state": handover_line(st), "pr": st["pr"], "notes": notes, "base": st["base"],
            "choices": [{"key": k, "label": HANDOVER_LABELS[k].format(base=st["base"])} for k in keys]}


def cmd_job_handover(args):
    """`job handover <job>`: the handover question; `job handover <job> <choice> [--text -]`: the user's choice.
    Delivering a change (commit, push, PR, merge) is the job's PM's and worker's: the job opens again for it."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if not info:
        return fail("unknown job %s (an archived job is handed over already)" % args.slug)
    if info.get("phase") != "done" or not info.get("handover"):
        return fail("job %s does not wait for a handover (phase %s)" % (args.slug, info.get("phase")))
    # where the change is now: several git calls and a `gh pr list`, so worked out once
    offer = handover_choices(args.slug, info)
    if not args.choice:
        print(json.dumps(dict(offer, job=args.slug), ensure_ascii=False))
        return 0
    offered = [c["key"] for c in offer["choices"]]
    if args.choice not in offered:
        return fail("job %s offers %s now, not %s (`job handover %s` shows where its change is)"
                    % (args.slug, ", ".join(offered), args.choice, args.slug))
    if args.choice == "later":
        with locked():
            state = load_state()
            state["jobs"][args.slug]["handover"] = "later"
            save_state(state)
        # its PM stays: the user may still ask it, and its workers, about the result
        print(json.dumps({"job": args.slug, "handover": "later"}))
        return 0
    if args.choice == "close":  # nothing is delivered: the job is archived now, its PM closed, its folder kept
        err = io.StringIO()
        with contextlib.redirect_stderr(err):  # its reason, said once in the refusal below
            code, text = quietly(move_job, argparse.Namespace(action="archive", slug=args.slug))
        if code:
            why = re.sub(r"^(oke: )?(error: )?", "", err.getvalue().strip() or text.strip())
            return fail("job %s was not archived%s; it still waits for its handover: run `$OKE job handover %s "
                        "close` again" % (args.slug, ": " + why if why else "", args.slug))
        out = {"job": args.slug, "handover": "close", "archived": True}
        for line in text.splitlines():
            if line.startswith("kept_worktree: "):
                out["kept_worktree"] = line[len("kept_worktree: "):]
            if line.startswith("not_closed: "):
                out["not_closed"] = [line[len("not_closed: "):]]
            if line.startswith("worktree_closing: "):  # merged already, clean: OKe removes it (and its branch)
                out["worktree_closing"] = line[len("worktree_closing: "):]
        print(json.dumps(out, ensure_ascii=False))
        return 0
    text = (stdin_text() if args.text == "-" else args.text or "").strip()
    if args.choice == "revise":
        if not text:
            return fail("revise needs the user's words (--text, or --text - with them on stdin)")
        message = REVISE_TEXT.format(job=args.slug, text=text, reports=reports_named(args.slug))
    else:
        label = [c["label"] for c in offer["choices"] if c["key"] == args.choice][0]
        message = HANDOVER_TEXT.format(
            job=args.slug, label=label, choice=args.choice, reports=reports_named(args.slug),
            base_word=" into %s" % offer["base"] if offer["base"] else "",
            words="\nThe user's words: %s" % text if text else "",
            words_tail=" and the user's words" if text else "")
    pm = info.get("pm")
    if not pm or pm not in state["pms"]:
        return fail("job %s has no PM to deliver it: add one (`pm add`) and give it the job" % args.slug)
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
        code, _ = quietly(move_job, argparse.Namespace(action="phase", slug=job, phase="done"))
        if code == 0:
            code, _ = quietly(move_job, argparse.Namespace(action="archive", slug=job))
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
    (`plan_waits`: every plan off auto) or, on auto, moves it to working: the PM goes on with the work in the
    same turn."""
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
    go = bool(state["jobs"][args.slug].get("auto"))  # off auto, the user approves every plan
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
    """`job approve <job> [--later] [--text -]`: the user approved the job's design (the PM gets `kind: plan`,
    and the plan waits for the user's approval in turn) or its plan (the job goes to work and its PM gets the
    word). `--later`: the user decides later."""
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
        code = give_job(args.slug, "plan", "The user approved the design: %s. Plan it. The user reviews the plan "
                        "before the work starts.%s" % (design, noted))
        if code == 0:  # refused: the design still waits for its approval
            with locked():
                state = load_state()
                state["jobs"][args.slug].pop("design_waits", None)
                state["jobs"][args.slug].pop("design_later", None)
                save_state(state)
        return code
    if not (info.get("phase") == "planning" and info.get("plan_waits")):
        return fail("job %s has no design or plan waiting for approval (phase %s)" % (args.slug, info.get("phase")))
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
        if args.intake != "-" and "\n" not in args.intake and os.path.isfile(args.intake):
            return fail("--intake takes the intake's text, not a path: `--intake - < %s`" % args.intake)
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


def review_pointers(job, cwd, diff_args, base=None, prefix=""):
    """Where the reviewer finds what it reviews, as commands and paths: it reads them itself, and nothing is
    copied into the assignment. The new files, the worker's Test output, and the checkout owner's review
    rules as they were before the job (the checkout's own REVIEW.md may be the worker's rewrite)."""
    out = [u"## Where to look"]
    if diff_args is not None:
        out.append(u"- New files are not in the diff: `git -C %s status --short` lists them (`??`); read each "
                   u"whole." % shlex.quote(cwd))
    # every report of this work (parallel workers each wrote one); report.md alone before any is written
    work = [p.replace("\\", "/") for p in work_reports(child_folder(job, "worker"))] or [
        os.path.join(child_folder(job, "worker"), "report.md").replace("\\", "/")]
    out.append(u"- The workers' Test output: `## Test output` in %s once it is written, else what the worker "
               u"tells you it ran." % u", ".join(work))
    if base and diff_args is not None:
        rels = ([prefix + "REVIEW.md"] if prefix else []) + ["REVIEW.md"]
        out.append(u"- Review rules: `git -C %s show %s:<file>` for %s, the first that exists (none is fine). "
                   u"Never read the checkout's own REVIEW.md: the worker may have changed it."
                   % (shlex.quote(cwd), base, u", then ".join(rels)))
    return out


def cmd_reviewer(args):
    """`job review`'s first half: the next review round. OKe writes the round's assignment: its header (the next seq), the
    command that shows the change and where the rest is, the earlier findings and the worker's own request.
    The reviewer reads the change itself: nothing of it is copied in."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    cwd = shown_path(job_cwd(info))  # the reviewer's git runs there: as the disk spells it
    if not cwd:
        return fail("job %s has no path yet" % args.slug)
    folder = child_folder(args.slug, "reviewer")
    round_ = review_round(args.slug)
    asked = (read_header(os.path.join(folder, "assignment.md")) or {}).get("seq")
    told = (read_header(os.path.join(folder, "report.md")) or {}).get("seq")
    if not (round_ and str(asked) == str(round_) and str(told) != str(round_)):
        round_ += 1  # else this round's review never reported (its Agent call refused, or a retry): it again
    files = [f.replace("\\", "/") for f in (args.files or [])]
    wt = info.get("worktree") or {}
    base = info.get("base") or "HEAD"
    others = []
    diff_args = None  # what `git diff` is given for the embedded diff (None: no diff)
    if info.get("direct"):
        if not files:
            return fail("job %s changes a folder outside git: name the files it changed (--files <file> "
                        "<file>)" % args.slug)
        what = ["Read these files whole (the folder is not in git, so there is no diff):"] + \
            ["- %s" % f for f in files]
        new = []
    elif wt.get("path"):
        diff_args = [wt.get("start") or base]
        what = ["Review `git -C %s diff %s` (the job's own worktree, uncommitted work included): run it yourself."
                % (shlex.quote(cwd), diff_args[0])]
        new = untracked_files(native_path(cwd))
    else:
        if not files:
            return fail("job %s works in place: name the files it changed (--files <file> <file>), so the "
                        "review sees only the job's change" % args.slug)
        diff_args = ["HEAD", "--"] + files
        what = ["Review `git -C %s diff HEAD -- %s` (the job works in place: only these files are its change): "
                "run it yourself." % (shlex.quote(cwd), " ".join(shlex.quote(f) for f in files))]
        # --files and the listing are both paths from the job's folder (a subfolder of the checkout too)
        mine = set(same_file_path(f) for f in files)
        new = [f for f in untracked_files(native_path(cwd), below=True)
               if same_file_path(f) in mine or any(same_file_path(f).startswith(m + "/") for m in mine if m)]
        # a file the job changed and the PM did not name would not be in the review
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
    earlier_seq = (read_header(path) or {}).get("seq")
    if earlier_seq and str(earlier_seq) != str(round_) and os.path.isfile(path):
        shutil.copyfile(path, os.path.join(folder, "assignment-%s.md" % earlier_seq))  # the round before stays
    lines = [u"agent: reviewer", u"role: reviewer", u"job: %s" % args.slug, u"seq: %d" % round_,
             u"cwd: %s" % cwd, u"base: %s" % base, u"pm: %s" % args.slug, u"---", u"## Instruction"] + what + [
        u"## Earlier findings", earlier or u"none"]
    rb = info.get("rules_base") or {}  # REVIEW.md as it was when the work began
    lines += review_pointers(args.slug, cwd, diff_args,
                             rb.get("commit") or (diff_args[0] if wt.get('path') and diff_args else base),
                             rb.get("prefix") or "")
    write_text_atomic(path, u"\n".join(lines) + u"\n")
    shown = path.replace("\\", "/")
    print(json.dumps({"job": args.slug, "assignment": shown, "seq": round_,
                      "prompt": "Review: %s" % shown, "other_changes": others}, ensure_ascii=False))
    return 0


# `seen` stays: the old final report was passed on, and must not be again (nor owed: no nudges for it)
REOPEN_DROPS = ("handover", "design_waits", "design_later", "design_seen", "plan_waits", "plan_later",
                "approved", "answer")


def cmd_job_reopen(args):
    """`job reopen <job>`: the user wants more of a done job (one not archived yet). It goes back to intake
    with its intake.md, design.md, plan.md, path and worktree, so the usual steps (design, plan, their
    approvals) carry the new request; a waiting handover is dropped: the next `job finish` asks again. Its
    last assignment's report is old news (`reopened_seq`): pending shows none of it."""
    with give_lock(args.slug), locked():
        state = load_state()
        info = state["jobs"].get(args.slug)
        if info is None:
            if archived_dirs(args.slug):
                return fail("job %s is archived: start a new job (its intake.md and design.md are in the "
                            "archive)" % args.slug)
            return fail("unknown job: %s" % args.slug)
        if info.get("phase") != "done":
            return fail("job %s is not done (phase %s): only a done job reopens%s" % (
                args.slug, info.get("phase"),
                "; a failed one never does: start a new job" if info.get("phase") == "failed" else ""))
        before = info.get("handover")
        if before in DELIVERIES:
            return fail("job %s is being delivered (%s): it reopens once that is done or given up; for changes, "
                        "the handover's ask-for-changes" % (args.slug, before))
        info["reopened_seq"] = pm_job_report(args.slug)[0]
        for k in REOPEN_DROPS:
            info.pop(k, None)
        info["phase"], info["phase_at"] = "intake", time.time()
        save_state(state)
        log_event("reopen %s" % args.slug)
    print(json.dumps({"job": args.slug, "phase": "intake", "dropped_handover": before}, ensure_ascii=False))
    return 0


def cmd_job_ack(args):
    """`job ack <job>`: the PM starts the job's assignment now: report.md says so at its seq (`type: started`),
    so the watch knows it got it (#7). A report already at that seq is kept: it says more."""
    state = load_state()
    info = state["jobs"].get(args.slug)
    if info is None:
        return fail("unknown job: %s" % args.slug)
    if info.get("phase") in DONE_PHASES:
        return fail("job %s is %s: nothing to start" % (args.slug, info["phase"]))
    seq, header, _ = pm_job_report(args.slug)
    if not isinstance(seq, int) or info.get("sent_seq") != seq:
        return fail("job %s has no assignment sent to you to start" % args.slug)
    if header.get("seq") == seq and header.get("type") != "waiting":
        print(json.dumps({"job": args.slug, "seq": seq, "kept": header.get("type")}))
        return 0
    path = os.path.join(pm_job_dir(args.slug), "report.md")
    write_text_atomic(path, u"agent: %s\nrole: pm\njob: %s\nseq: %d\ntype: started\n---\n## Summary\nstarted\n"
                      % (info.get("pm") or "", args.slug, seq))
    print(json.dumps({"job": args.slug, "seq": seq, "type": "started"}))
    return 0


JOB_COMMANDS.update(give=cmd_give, finish=cmd_finish, planned=cmd_planned, reopen=cmd_job_reopen, ack=cmd_job_ack,
                    revive=cmd_job_revive,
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


def note_block(job, info=None):
    """Why job `job` cannot be done yet, or None: the user added words (`job note`) after the PM's last report,
    so that report does not cover them."""
    info = info if info is not None else load_state()["jobs"].get(job) or {}
    at = info.get("note_at")
    mtime = pm_job_report(job)[2]
    if not at or mtime is None or mtime >= at - FS_CLOCK_SLACK:
        return None
    return ("the user added words to job %s after its PM's report (they are in its intake.md): the PM must "
            "write a new report that covers them: SendMessage %s `Job %s: read the user's words in intake.md, then "
            "report again.`, then wait" % (job, job, job))  # the job PM's name is the job's


def review_block(job):
    """Why job `job` cannot be done, or None: a small job has no review; any other needs its newest review
    report to say `verdict: pass`."""
    info = load_state()["jobs"].get(job) or {}
    if info.get("size") == "small":
        return None
    job_dir = os.path.join(oke_home(), "jobs", job)
    path = os.path.join(child_folder(job, "reviewer"), "report.md")
    review = (file_time(path), path) if os.path.isfile(path) else None
    if not review:
        return ("job %s has no review report: done comes after a passing review, in %s/%s-rv/report.md "
                "(the job PM runs `job review %s`)" % (job, job_dir.replace("\\", "/"), job, job))
    if review_verdict(review[1]) != "pass":
        return "the last review of job %s did not pass: %s" % (job, review[1].replace("\\", "/"))
    reviewed = info.get("reviewed") or {}
    newest = str((read_header(review[1]) or {}).get("seq"))
    if reviewed.get("step") and str(reviewed.get("round")) == newest:
        return ("the last review of job %s covered step %s only: the job PM runs `job review %s` (no --step) for "
                "the whole change" % (job, reviewed["step"], job))
    seen = reviewed.get("hash") if reviewed.get("verdict") == "pass" and str(reviewed.get("round")) == newest else None
    if seen and job_diff_hash(info) not in (None, seen):
        # name the files (seen live: with no names the PM and the orchestrator went round a second review that
        # passed and was refused again, as the tests the PM ran had left new cache files)
        changed = files_changed_since(reviewed.get("files"), job_diff_files(info)) if reviewed.get("files") else []
        shown = ", ".join(changed[:8]) + (" and %d more" % (len(changed) - 8) if len(changed) > 8 else "")
        return ("job %s changed after its review passed%s. Files a run made that are no work (caches, logs, "
                "output): delete them and try again; anything else: the job PM runs `job review %s` again"
                % (job, ": " + shown if shown else "", job))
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


def job_branch(job):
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
    return sorted(d for d in glob.glob(os.path.join(glob.escape(os.path.join(oke_home(), "archive")),
                                                    glob.escape(job) + "-*"))
                  if re.match(re.escape(job) + r"-\d{8}-\d{6}$", os.path.basename(d)))


def archived_dir(job):
    """The newest archive folder of `job`, or None."""
    found = archived_dirs(job)
    return found[-1] if found else None


def kept_worktree(kept):
    """The worktree an archived job left for the user, or None."""
    wt = (kept.get("worktree") or {}).get("path") if isinstance(kept, dict) else None
    # a git worktree still: a folder left with no .git in it (seen live: listed, and offered to continue from,
    # after the user had removed the worktree and its branch) is none
    if wt and not kept.get("worktree_removed") and os.path.exists(os.path.join(native_path(wt), ".git")):
        return wt
    return None


def kept_worktrees(state=None):
    """[{job, path, branch, done}] of archived jobs whose worktree is still there for the user
    (newest archive of a name wins). `branch`: oke/<job> while it exists (else None); `done`:
    the job finished (a cancelled job's worktree is kept too). A done code job with a branch is
    one a new request may continue. A worktree whose removal is queued (`cleans`: merged, it goes once its job
    PM is closed) is none: seen live, listed after its archive, and offered to continue from."""
    state = load_state() if state is None else state
    going = {c.get("job") for c in state.get("cleans") or [] if isinstance(c, dict)}
    out = {}
    for path in sorted(glob.glob(os.path.join(oke_home(), "archive", "*", "job.json")),
                       key=lambda p: os.path.basename(os.path.dirname(p))[-15:]):
        kept = read_json(path, {})
        wt = kept_worktree(kept)
        if not wt:
            continue
        job = re.sub(r"-\d{8}-\d{6}$", "", os.path.basename(os.path.dirname(path)))
        if job in going:
            continue
        branch = None
        if kept.get("git_key") and not kept.get("direct"):
            main = native_path(repo_dir(kept["git_key"]))
            if git_out(main, "rev-parse", "-q", "--verify", "refs/heads/" + job_branch(job))[0] == 0:
                branch = job_branch(job)
        out[normalize_path(wt)] = {"job": job, "path": wt, "branch": branch, "done": kept.get("phase") == "done"}
    return sorted(out.values(), key=lambda k: k["job"])


def own_places(info):
    """The tab and workspace ids OKe opened for a job's worktree and herdr still had when OKe last
    looked (`tabs`, and a workspace `id`). A tab id dropped from `tabs` is never OKe's again, even when the
    stored `id` names it."""
    wt = info.get("worktree") or {}
    return [t for t in wt.get("tabs") or [] if t] + ([wt["id"]] if wt.get("id") and ":t" not in wt["id"] else [])


def close_worktree_places(rt, main, wt, own=(), spare=None):
    """Close the tabs and the workspace OKe opened for the worktree at `wt` (ids in `own`, see
    own_places) whose panes all sit in it: a tab the user opened there stays, and so does one
    whose id herdr gave to another tab after a restart. Then `spare`, the first shell of the repository's
    workspace OKe opened for it, while it is still an empty shell in `main`. The folder stays."""
    closed = rt.worktree_places(main, wt, own)
    for wid in closed:
        rt.worktree_remove(wid)
    if spare and hasattr(rt, "close_spare"):
        rt.close_spare(spare, main)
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


def remove_kept_worktree(job, kept, force, branch_force=False):
    """Remove a finished job's worktree (when it is still there) and its branch, by git's own
    rules: without force `git worktree remove` and `git branch -d` refuse what they refuse (a
    changed worktree, an unmerged branch); with force (the user said to throw it away) both
    go. Returns (removed, branch_left, error): why it stays (the files in no commit, or git's last
    refusal text), else ""."""
    wt = native_path(kept["worktree"]["path"]) if (kept.get("worktree") or {}).get("path") else None
    main = native_path(repo_dir(kept["git_key"]))
    branch = job_branch(job)
    error = ""
    if wt and os.path.isdir(wt) and not os.listdir(wt):
        # an empty folder an earlier removal left (git deleted the checkout, Windows kept the folder a while
        # longer, seen live): nothing in it to keep, only the folder to take away
        for attempt in range(runtime_herdr.REMOVE_TRIES):
            try:
                os.rmdir(wt)
                break
            except OSError:
                time.sleep(runtime_herdr.REMOVE_POLL)
    if wt and os.path.isdir(wt):
        # a worktree with files in no commit stays, with its tabs, and the error names those files for
        # the user to decide on. What is no work (a cache) belongs in the repository's .gitignore
        if force or not worktree_changed(wt):
            # its places close first, as a shell sitting in the folder keeps Windows from deleting it (seen
            # live: git's first try left a half-deleted folder git no longer knew), then the checkout goes,
            # again for a while while a file stays locked. Places are found by their paths, never by a
            # stored id: herdr reuses ids
            try:
                close_worktree_places(places(), main, wt, own=own_places(kept),
                                      spare=(kept.get("worktree") or {}).get("spare"))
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
    err = run_timed(["git", "-C", main, "branch", "-D" if force or branch_force else "-d", branch],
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
    if folder is None and info.get("phase") not in DONE_PHASES and info.get("handover") not in DELIVERIES:
        # a job open again to deliver the user's handover choice: its PM cleans up before it reports done
        return fail("job %s is %s: clean only a finished job" % (job, info.get("phase")))
    if not info.get("git_key") or info.get("direct") or is_answer(info):
        return fail("job %s has no worktree or branch" % job)
    main = repo_dir(info["git_key"])
    if not main or not os.path.isdir(native_path(main)):
        return fail("the checkout of job %s is gone" % job)
    main = native_path(main)
    wt = (info.get("worktree") or {}).get("path")
    branch = job_branch(job)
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
        # a squash merge leaves the branch unmerged in git's eyes: it goes when the base branch holds every
        # file the branch changed as the branch has it
        squashed = has_branch and squash_merged(main, job_base(info, main), branch)
        removed, branch_left, refusal = remove_kept_worktree(job, info, force=force, branch_force=squashed)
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


def goes_with_pm(job, info, state):
    """Does the worktree of finished job `job` go once its job PM closes: a `job clean` waits for it
    (state["cleans"]), or its branch is merged into its base already (a handover merge). The second queues
    that clean in `state` (the caller saves it): a merged branch is nothing for the user to merge."""
    if any(isinstance(c, dict) and c.get("job") == job for c in state.get("cleans") or []):
        return True
    if info.get("phase") != "done" or not (info.get("worked") or info.get("reviewed")):
        return False  # a cancelled job's work, or a branch nothing was committed to yet
    main = native_path(repo_dir(info["git_key"]) or "")
    if not main or not os.path.isdir(main):
        return False
    base, branch = job_base(info, main), job_branch(job)
    if git_out(main, "rev-parse", "-q", "--verify", "refs/heads/" + branch)[0] != 0:
        return False
    code, n = git_out(main, "rev-list", "--count", "%s..%s" % (base, branch))
    if not (code == 0 and n.strip() == "0") and not squash_merged(main, base, branch):
        return False
    wt = native_path((info.get("worktree") or {}).get("path") or "")
    if os.path.isdir(wt):
        code, head = git_out(wt, "rev-parse", "HEAD")
        if code != 0 or head.strip() != git_out(main, "rev-parse", "refs/heads/" + branch)[1].strip():
            return False  # the worktree holds some other commit: the user's to look at
        # changes nobody committed, and ignored files (a .env): `git worktree remove` would delete them
        code, left = git_out(wt, "status", "--porcelain", "--ignored")
        if code != 0 or left.strip():
            return False
    state["cleans"] = (state.get("cleans") or []) + [{"job": job, "force": False, "at": time.time()}]
    return True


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
        if archived_dirs(args.slug):
            # never a name again: `job clean` and the board read an archived job by its name
            return fail("job %s was archived before: pick another job name" % args.slug)
        if args.pm not in state["pms"]:
            return fail("no PM %s: pick one of %s, or `$OKE pm add <name> --about \"<what it is for>\"` a new one"
                        % (args.pm, ", ".join(sorted(state["pms"])) or "(none yet)"))
        os.makedirs(job_dir)
        mark_new_layout(state)  # MIGRATION job-pms: before the job, which comes after any move
        state["jobs"][args.slug] = {"pm": args.pm, "path": None, "phase": "intake", "worktree": None,
                                    "phase_at": time.time(), "base": None}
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
               "pm": args.pm, "pm_agent": args.slug,  # its PM session takes the job's name
               "wiki": wiki_dir(args.pm).replace("\\", "/"),
               "shared_wiki": shared_wiki().replace("\\", "/")}
        if wiki.soul_about(pm_wiki_path(args.pm)) is None:
            out["no_soul"] = ("PM %s has no soul.md (who it is). Ask the user once for a short description of what "
                              "this PM is for (at most %d characters, their words), then `$OKE pm soul %s --about "
                              "\"<it>\"`; the PM works without one until then" % (args.pm, wiki.SOUL_CHARS, args.pm))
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
        if info.get("phase") == "done":
            return fail("job %s is done: nothing to cancel" % args.slug)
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
        lose_subagents(args.slug)  # its job PM closed with the archive (move_job): its subagents with it
        if os.path.isdir(src):
            if not os.path.isdir(os.path.dirname(dst)):
                os.makedirs(os.path.dirname(dst))
            rename_when_free(src, dst)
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
        wt = (info_was.get("worktree") or {}).get("path")
        closing = bool(wt) and bool(info_was.get("git_key")) and not info_was.get("worktree_removed") \
            and goes_with_pm(args.slug, info_was, state)
        save_state(state)
        print(dst)
        if closing:
            # seen live: after a handover merge the orchestrator told the user to merge a branch merged already
            print("worktree_closing: %s (branch %s, delivered: OKe removes the worktree once the job PM closes; "
                  "the user merges and cleans nothing)" % (wt, job_branch(args.slug)))
        elif wt and info_was.get("git_key") and not info_was.get("worktree_removed"):
            why = "for the user to merge" if info_was.get("phase") == "done" else "the cancelled job's work"
            print("kept_worktree: %s (branch %s, %s: remove it with `$OKE job clean %s` when "
                  "the user says so)" % (wt, job_branch(args.slug), why, args.slug))
        for name, gone in sorted(cleaned.items()):  # pages nobody read for 30 days
            print("wiki_archived: %s: %s" % (name, ", ".join(gone)))
        return 0
    return fail("unknown action")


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
        # a workers' folder: each worker's report of the last work (parallel workers each wrote one)
        paths = work_reports(os.path.join(job_dir, name)) if name.endswith("-w") else [
            os.path.join(job_dir, name, "report.md")]
        for path in paths:
            try:
                with io.open(path, encoding="utf-8") as f:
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
    folder = archived_dir(job)
    info = read_json(os.path.join(folder, "job.json"), None) if folder else None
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
    print(json.dumps({"text": memory_snapshot(pm)}, ensure_ascii=False))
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
        if args.action == "pin":
            wiki.pin(where, args.page, True)
            return 0
    except (wiki.WikiError, IOError, OSError) as e:
        return fail(str(e))
    return fail("unknown action")


# ---------------------------------------------------------------- hand-offs

# the assignment kinds `job give` may write for a job: a new job's first (seq 1, not sent yet), then by phase
SEND_KINDS = {
    "new": ("plan", "curate"),
    "intake": ("design", "answer", "curate"),
    "planning": ("plan", "curate", "answer"),
    "working": ("curate", "answer"),
    "reviewing": ("curate", "answer"),
}


def send_kinds(phase, seq, sent_seq):
    """The assignment kinds a job's message carries at `seq` in `phase` (None: any)."""
    return SEND_KINDS.get("new" if seq == 1 and phase != "intake" and sent_seq != 1 else phase)


def record_handed(job):
    """The orchestrator hands job `job`'s assignment to its PM (it sends the message itself, with SendMessage):
    from now on the PM owes the job a report for this seq (see owes), and the assignment carries the
    wikis' snapshot."""
    with locked():
        current = load_state()
        if job not in current["jobs"]:
            return fail("unknown job: %s" % job)
        seq = pm_job_report(job)[0]
        if not isinstance(seq, int):
            # no assignment: the PM's report could never match it, so OKe would never see it
            return fail("job %s has no assignment with a seq" % job)
        current["jobs"][job]["sent_seq"] = seq
        save_state(current)
        pm = current["jobs"][job].get("pm")
    if pm:
        seal_snapshot(os.path.join(pm_job_dir(job), "assignment.md"), pm)
    return 0


# ---------------------------------------------------------------- pending

# an assignment written (an answer acted on) but not sent yet comes before anything else:
# the user's answer is never pushed back by other jobs' reports
PENDING_RANKS = {"unsent": -1, "report_done": 0, "answer": 0, "design_reply": 0, "rewrite": 0, "design": 1,
                 "handover": 1, "note": 1,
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
    if seq is not None and seq == job.get("reopened_seq"):
        rtype = None  # the report from before `job reopen`: told then, not an answer to anything since
    if rtype == "done" and note_block(name, job):
        rtype = None  # the user spoke after it: that report is not the PM's answer to their words
        mtime = None
    if seq is not None and job.get("sent_seq") != seq:
        kind, since, mark = "unsent", job.get("phase_at"), seq  # written, never sent
    elif rtype == "question" and pm_question_problem(name):
        kind, since, mark = "rewrite", mtime, seq  # it cannot go to the user as it is: back to the PM
    elif rtype in ("question", "blocked", "failed"):
        kind, since, mark = rtype, mtime, seq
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
    if kind == "rewrite":
        # SendMessage goes to the job PM, named after the job (its role has no session)
        item["text"] = ("Job %s's question cannot go to the user as it is (%s). SendMessage %s `Job %s: "
                        "rewrite %s: <why>`, never ask the user it" % (
                            name, pm_question_problem(name).split(" ", 1)[1], name, name,
                            os.path.join(pm_job_dir(name), "report.md").replace("\\", "/")))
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
    if getattr(args, "full", False):
        pass_on_untold(state)  # shown now: passed on as `job tell` does (once)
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
    out = {"items": items}
    if getattr(args, "full", False):
        # MIGRATION job-pms (delete once the user confirms the move at work): only the orchestrator takes them
        out["tells"] = take_migrated_tells() if orchestrator_calls(args) else []
    print(json.dumps(out, ensure_ascii=False, indent=2))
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
    new.add_argument("--intake", metavar="TEXT", help="the text of the job's intake.md (not a path; `-` reads it "
                     "from stdin): it needs its `## User's words` section")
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
    job_sub.add_parser("tell", help="a PM's final report as the line it sends the orchestrator (SendMessage)") \
        .add_argument("slug")
    jh = job_sub.add_parser("handover", help="a finished job: the handover question, or the user's choice")
    jh.add_argument("slug")
    jh.add_argument("choice", nargs="?")
    jh.add_argument("--text", help="the user's words (`-`: stdin)")
    jw = job_sub.add_parser("work", help="the job PM: the job goes to work; how to spawn its oke:worker subagents")
    jw.add_argument("slug")
    # what `oke extras` lists, for this job's PM session (its subagents inherit them): from its next start
    for flag in ("--tools", "--mcp", "--plugins"):
        jw.add_argument(flag, help="comma separated (`oke extras`): applies after `job revive <job> --fresh`")
    jw.add_argument("--fresh", action="store_true", help=argparse.SUPPRESS)
    jrv = job_sub.add_parser("review", help="the job PM: the next review round, and its oke:reviewer's prompt")
    jrv.add_argument("slug")
    jrv.add_argument("--files", nargs="*", help="a job in place: the files it changed")
    jrv.add_argument("--step", help="k/n: a review of the plan's step k of n only (subagent-driven)")
    jrv.add_argument("--fresh", action="store_true", help=argparse.SUPPRESS)
    jrevive = job_sub.add_parser("revive", help="start the job's PM again (its last conversation)")
    jrevive.add_argument("slug")
    jrevive.add_argument("--fresh", action="store_true", help="close it if it runs and start a new session, not its "
                         "last conversation (after an OKe update, so it works by the new rules)")
    jv = job_sub.add_parser("verdict", help="the reviewer: the round's verdict, findings on stdin")
    jv.add_argument("slug")
    jv.add_argument("verdict", choices=("pass", "changes"))
    jv.add_argument("--text", default="-", help="the findings (`-`: stdin)")
    jv.add_argument("--round", help="the round your prompt names (`Job <job> r<N>: ...`)")
    jv.add_argument("--by", help=argparse.SUPPRESS)  # the reviewer subagent's id: its mod adds it
    jwd = job_sub.add_parser("worked", help="the worker: its report, on stdin")
    jwd.add_argument("slug")
    jwd.add_argument("--text", default="-", help="the report (`-`: stdin)")
    jwd.add_argument("--by", help=argparse.SUPPRESS)  # the worker subagent's id: its mod adds it
    jn = job_sub.add_parser("note", help="the user spoke to a PM or a subagent directly: record their words")
    jn.add_argument("slug")
    jn.add_argument("--stdin", action="store_true", help="their words come on stdin")
    jn.add_argument("--text", help="their words")
    job_sub.add_parser("cancel", help="the user gave the job up: close it and archive its folder").add_argument("slug")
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
    for name in ("read", "write", "patch", "memory", "status", "prune", "archive", "pin"):
        p = wk_sub.add_parser(name)
        if name == "memory":
            p.add_argument("op", choices=["add", "patch", "remove"])
        elif name in ("read", "write", "patch", "archive", "pin"):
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
    job_sub.add_parser("ack", help="the PM: it starts the job's assignment now (report.md `type: started` at its "
                       "seq)").add_argument("slug")
    job_sub.add_parser("reopen", help="the user wants more of a done job: back to intake (design, then plan) "
                       "with its files, path and worktree").add_argument("slug")
    jdg = job_sub.add_parser("design", help="the job's design.md waits for the user's approval")
    jdg.add_argument("slug")
    jap = job_sub.add_parser("approve", help="the user approved the job's design (its PM plans it) or its plan "
                             "(it goes to work)")
    jap.add_argument("slug")
    jap.add_argument("--later", action="store_true", help="the user decides later: not asked again unasked")
    jap.add_argument("--text", help="the user's note with the approval, for the PM; - reads stdin")
    jde = job_sub.add_parser("decided", help="what the orchestrator chose for the user on a job on auto")
    jde.add_argument("slug")
    jde.add_argument("--text", required=True, help="the question and the choice; - reads stdin")
    spawn = sub.add_parser("spawn", help="start a job's PM in a place `oke place` made (job give does both)")
    spawn.add_argument("job")
    spawn.add_argument("--pane", required=True)
    spawn.add_argument("--resume")
    spawn.set_defaults(func=cmd_spawn)

    status = sub.add_parser("status")
    status.add_argument("--claim", action="store_true")
    status.set_defaults(func=cmd_status)

    tick = sub.add_parser("tick")
    tick.add_argument("--pane", required=True)
    tick.add_argument("--session", help="the session the mod runs in")
    tick.add_argument("--board", action="store_true")
    tick.add_argument("--events-from", type=int)
    tick.set_defaults(func=cmd_tick)

    boundary = sub.add_parser("boundary", help="the assignments this agent has answered (mod)")
    boundary.add_argument("--pane", required=True)
    boundary.add_argument("--session", help="the session the mod runs in")
    boundary.set_defaults(func=cmd_boundary)

    pending = sub.add_parser("pending")
    pending.add_argument("--full", action="store_true", help="with each item's report (the mod)")
    pending.add_argument("--pane", help="the caller's place (the mod)")
    pending.add_argument("--session", help="the session the mod runs in")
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
                           ("place", "a place for a job's PM that never ran"),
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
            p.add_argument("pm", metavar="job", help="the job's name")
        if name == "worktree":
            p.add_argument("job", nargs="?")
            p.add_argument("--remove", metavar="ID")
            p.add_argument("--job", dest="remove_job", help="with --remove: the job the worktree is for")
            p.add_argument("--force", action="store_true",
                           help="make it although the job's PM runs (then `job revive <job> --fresh`)")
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
    pv = pm_sub.add_parser("revive", help="start every open job PM of this role again (`job revive` each)")
    pv.add_argument("name")
    pv.add_argument("--fresh", action="store_true",
                    help="close each if it runs and start a new session, not its last conversation (after an OKe "
                         "update, so it works by the new rules); each is told to continue")
    pm_sub.add_parser("list").add_argument("--path", help="mark the PM whose places hold this path as recommended")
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
                who = places().name
            except Exception:  # noqa: BLE001 - only the message's first word
                who = "runtime"
            return fail("%s error: %s" % (who, e))
        # exit 2: the runtime itself is unreachable. Callers must not read this as "agent gone".
        try:
            who = places().name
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
