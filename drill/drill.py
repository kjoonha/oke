#!/usr/bin/env python3
"""OKe drill: a live end-to-end run of work sessions with real Claude sessions, the user played by an LLM driver.

    python drill/drill.py all   [--model sonnet] [--driver-model sonnet] [--parts 1,2,3,4,5,6] [--herdr yes|no]
    python drill/drill.py setup  --run-dir DIR       # the toy repositories and an OKe home, no AI
    python drill/drill.py start  --run-dir DIR       # the herdr session and the orchestrator (/oke:orchestrate)
    python drill/drill.py part N --run-dir DIR       # one part: 1-3 played by the driver, 4-6 by the drill itself
    python drill/drill.py verify --run-dir DIR       # the checks from files, and report.md
    python drill/drill.py stop   --run-dir DIR       # stop the drill's herdr session (the run dir stays)

Everything runs in its own herdr session (`oke-drill`) and its own OKe home inside the run dir: the user's
herdr session and ~/.oke are never touched. With `--herdr no` the panes are still herdr's, but the Claude sessions in
them do not know (no HERDR_* variables): OKe runs its work sessions in the background, as without herdr. Costs real model tokens: hours of several sessions.
"""
import argparse
import datetime
import glob
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time

DRILL = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(DRILL)
PLUGIN = os.path.join(REPO, "oke")
OKE = os.path.join(PLUGIN, "bin", "oke.py")
sys.path.insert(0, os.path.join(PLUGIN, "bin"))
# an npm install on Windows is only claude.cmd, which a bare "claude" never starts: OKe's own finder
from core import find_claude  # noqa: E402
from work import ORCHESTRATOR_NAME  # noqa: E402

SESSION = "oke-drill"
ORCHESTRATOR = ORCHESTRATOR_NAME  # the name OKe's board mod gives the orchestrator session
PARTS = {
    "1": "part1-switches-on-merge.md",      # switches on: a small task reaches a local merge, no human input
    "2": "part2-design-approval.md",        # switches on: design approval by message; an always-human question
    "3": "part3-switches-off.md",           # switches off: the orchestrator sends and holds nothing
    "4": None,  # a switch turned off while a popup is held releases it: the drill plays the orchestrator, no driver
    "5": None,  # what the orchestrator does with a session that stopped: small cases, no driver (cases.py)
    "6": None,  # the board as Claude Code draws it, an adopted session's diff, a session after /clear: no driver (cases.py)
}
TAG = "v0.2"  # part 2: the tag the session asks to push (sending out, not the handoff: always the user's)
BG_NAME = "bg-check"
GIT_ENV = {"GIT_AUTHOR_NAME": "OKe drill", "GIT_AUTHOR_EMAIL": "drill@example.invalid",
           "GIT_COMMITTER_NAME": "OKe drill", "GIT_COMMITTER_EMAIL": "drill@example.invalid"}
HERDR_TIMEOUT = 60


def log(run_dir, text):
    line = "%s %s" % (datetime.datetime.now().strftime("%H:%M:%S"), text)
    print(line, flush=True)
    if run_dir:
        os.makedirs(os.path.join(run_dir, "logs"), exist_ok=True)
        with io.open(os.path.join(run_dir, "logs", "drill.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")


def clean_env():
    """The process env without anything of a Claude session, herdr or OKe that launched this: every pane,
    and so every Claude in it, inherits the drill's herdr server's env."""
    env = dict(os.environ)
    for name in list(env):
        if name.startswith(("CLAUDE", "AI_AGENT", "HERDR_", "OKE_")) and name != "CLAUDE_CODE_GIT_BASH_PATH":
            del env[name]
    return env


def run_env(run):
    """What every OKe session of the run gets: the run's OKe home, the drill's herdr session, the run's own Claude
    config (see make_claude_config), a git identity (a commit in a toy repository needs one even on a machine with
    none) and the model. OKe itself never sets a model: like a user's own setting, ANTHROPIC_MODEL picks it for
    every session, and the forced one for their subagents (superpowers asks for the most capable, whatever the cost)."""
    info = read_json(os.path.join(run, "drill.json"), {}) or {}
    model = info.get("model", "sonnet")
    return dict(GIT_ENV, OKE_HOME=os.path.join(run, "home"), OKE_HERDR=json.dumps(["herdr", "--session", SESSION]),
                ANTHROPIC_MODEL=model, CLAUDE_CODE_SUBAGENT_MODEL=model, CLAUDE_CODE_SUBAGENT_MODEL_FORCE="1",
                DISABLE_AUTOUPDATER="1",  # seen: a run's sessions replaced the user's own global Claude Code
                **claude_env(run))


def driver_env(run):
    """The driver's: the run's Claude config, and the OKe home whose work.json and logs it reads."""
    return dict(clean_env(), OKE_HOME=os.path.join(run, "home"), **claude_env(run))


# ---------------------------------------------------------------- the run's own Claude config

CREDENTIALS = ".credentials.json"  # Claude Code's login on Windows and Linux: the one file the drill copies


def claude_config(run):
    return os.path.join(run, "claude-config")


def claude_env(run):
    """CLAUDE_CONFIG_DIR for every claude of the run (clean_env drops it), and a login by token if the user has
    one."""
    env = {"CLAUDE_CONFIG_DIR": claude_config(run)}
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        env["CLAUDE_CODE_OAUTH_TOKEN"] = os.environ["CLAUDE_CODE_OAUTH_TOKEN"]
    return env


def claude_cmd():
    return [find_claude()]


def user_config():
    """The user's Claude config as the drill finds it: read, never written."""
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def superpowers_source(src):
    """(marketplace, what `claude plugin marketplace add` takes) of the user's superpowers install, or None."""
    plugins = (read_json(os.path.join(src, "plugins", "installed_plugins.json"), {}) or {}).get("plugins")
    key = next((k for k in plugins if k.startswith("superpowers@")), None) if isinstance(plugins, dict) else None
    if not key:
        return None
    market = key.split("@", 1)[1]
    known = read_json(os.path.join(src, "plugins", "known_marketplaces.json"), {}) or {}
    source = (known.get(market) or {}).get("source") or {}
    where = source.get("repo") or source.get("url") or source.get("path")
    return (market, where) if where else None


def make_claude_config(run):
    """<run>/claude-config, made once: a copy of the user's login (.credentials.json and nothing else of theirs),
    Claude Code's first-run setup marked done and the run folder trusted (the drill's own state file, written from
    scratch), and superpowers installed from the marketplace the user has it from. Nothing the drill's sessions do
    reaches the user's ~/.claude or ~/.claude.json; `stop` deletes the folder (it holds the login)."""
    conf = claude_config(run)
    ready = os.path.join(conf, ".drill-ready")
    if os.path.exists(ready):
        return conf
    src = user_config()
    login = os.path.join(src, CREDENTIALS)
    if not os.path.isfile(login) and not (os.environ.get("ANTHROPIC_API_KEY")
                                          or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")):
        raise RuntimeError("no Claude Code login to copy: %s is not there (on macOS the login is in the Keychain: "
                           "set CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`, or ANTHROPIC_API_KEY)" % login)
    found = superpowers_source(src)
    if not found:
        raise RuntimeError("superpowers is not installed in %s: install it for yourself first; the drill installs "
                           "the same marketplace's superpowers into its own config" % src)
    os.makedirs(conf, exist_ok=True)
    if os.path.isfile(login):
        shutil.copyfile(login, os.path.join(conf, CREDENTIALS))  # the bytes only, no other attribute
    write(os.path.join(conf, ".claude.json"), json.dumps({
        "hasCompletedOnboarding": True,
        # trust above a repository does not reach into it, and a background session cannot answer the dialog
        "projects": dict((os.path.abspath(p).replace("\\", "/"), {"hasTrustDialogAccepted": True})
                         for p in (run, os.path.join(run, "shop"), os.path.join(run, "site")))}, indent=2))
    env = dict(clean_env(), **claude_env(run))
    market, where = found
    for argv in (["plugin", "marketplace", "add", where], ["plugin", "install", "superpowers@" + market]):
        got = subprocess.run(claude_cmd() + argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=run,
                             timeout=600)
        said = (got.stdout + got.stderr).decode("utf-8", "replace")
        if got.returncode and "already" not in said.lower():
            raise RuntimeError("claude %s: %s" % (" ".join(argv), said.strip()[-300:]))
    # as docs/guide.md tells who mixes permission modes: the drill's adopted sessions are in bypass mode, the
    # orchestrator is not, and without this its messages would wait there for a person
    settings = os.path.join(conf, "settings.json")
    # the subagents' model here and not only in the panes' env: `claude --bg` hands its sessions no such variable
    model = (read_json(os.path.join(run, "drill.json"), {}) or {}).get("model", "sonnet")
    write(settings, json.dumps(dict(read_json(settings, {}) or {}, crossSessionInbound="accept", env={
        "CLAUDE_CODE_SUBAGENT_MODEL": model, "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
        "DISABLE_AUTOUPDATER": "1"}), indent=2))
    write(ready, "%s\n" % time.time())
    return conf


def drop_claude_config(run):
    """Delete <run>/claude-config (it holds a copy of the login); its transcripts move to <run>/logs/claude-projects
    first, for `verify`. Returns what is left, or None."""
    conf = claude_config(run)
    if not os.path.isdir(conf):
        return None
    projects, keep = os.path.join(conf, "projects"), os.path.join(run, "logs", "claude-projects")
    if os.name == "nt":  # a transcript's folder name is a whole path: past MAX_PATH without the long-path prefix
        projects, keep, conf = ("\\\\?\\" + os.path.abspath(p) for p in (projects, keep, conf))
    if os.path.isdir(projects):
        shutil.copytree(projects, keep, dirs_exist_ok=True)
    return remove_tree(conf)


def remove_tree(path):
    """Delete the folder `path`, git's read-only files too. Returns `path` when something is left of it, else None."""

    def writable(remove, path, _):
        if os.name != "nt":
            return  # no read-only files to clear: what cannot be deleted is left and reported
        try:
            os.chmod(path, stat.S_IWRITE)  # git's packs are read-only, which keeps Windows from removing them
            remove(path)
        except OSError:
            pass  # still open in a program: the rest goes, and this is reported
    shutil.rmtree(path, onerror=writable)
    return path if os.path.exists(path) else None


def herdr(*args, timeout=HERDR_TIMEOUT, check=True):
    """Run `herdr --session oke-drill ...`; its JSON result, or its text."""
    got = subprocess.run(["herdr", "--session", SESSION] + list(args), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=timeout, env=clean_env())
    out = text_of(got.stdout)
    if check and got.returncode != 0:
        raise RuntimeError("herdr %s: %s" % (" ".join(args), (got.stderr.decode("utf-8", "replace") or out)[:300]))
    try:
        return json.loads(out).get("result")
    except ValueError:
        return out


def git(cwd, *args):
    env = dict(os.environ, **GIT_ENV)
    got = subprocess.run(["git", "-c", "core.quotepath=false", "-C", cwd] + list(args), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env)
    if got.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), got.stderr.decode("utf-8", "replace")[:300]))
    return text_of(got.stdout).strip()


def git_maybe(cwd, *args):
    try:
        return git(cwd, *args)
    except (RuntimeError, OSError):
        return None


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read(path, default=""):
    try:
        with io.open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except (IOError, OSError):
        return default


def read_json(path, default=None):
    try:
        return json.loads(read(path))
    except ValueError:
        return default


def read_json_text(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def read_jsonl(path):
    out = []
    for line in read(path).splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def append_jsonl(path, item):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- setup (no AI)

SHOP_PY = '''"""A tiny shop."""


def total(prices):
    return round(sum(prices), 2)
'''
SHOP_TEST = '''from shop import total


def test_total():
    assert total([1.0, 2.5]) == 3.5
'''
SHOP_CONFTEST = "import os\nimport sys\n\nsys.path.insert(0, os.path.dirname(__file__))\n"
GITIGNORE = "__pycache__/\n*.pyc\n.pytest_cache/\n"
SITE_HTML = '''<!doctype html>
<html>
<head><meta charset="utf-8"><title>Demo</title></head>
<body>
<h1 id="title">Demo site</h1>
<p>Hello.</p>
</body>
</html>
'''


def make_repo(path, files, message):
    os.makedirs(path)
    git(path, "init", "-q", "-b", "main")
    for name, text in sorted(files.items()):
        write(os.path.join(path, name), text)
    git(path, "add", "-A")
    git(path, "commit", "-qm", message)


def cmd_setup(args):
    run = args.run_dir
    if os.path.exists(os.path.join(run, "drill.json")):
        return die("%s holds a drill already: use a new --run-dir" % run)
    os.makedirs(run, exist_ok=True)
    home, shop, site, origin = (os.path.join(run, n) for n in ("home", "shop", "site", "origin"))
    for folder in (home, os.path.join(run, "orch"), os.path.join(run, "logs")):
        os.makedirs(folder, exist_ok=True)
    # shop: main is the default branch, but the user's checkout is on dev (the base a work session merges into)
    make_repo(shop, {"shop.py": SHOP_PY, "tests/test_shop.py": SHOP_TEST, "conftest.py": SHOP_CONFTEST,
                     "README.md": "# shop\n\nA tiny shop. Run the tests with `python -m pytest`.\n",
                     ".gitignore": GITIGNORE}, "shop: total")
    git(shop, "checkout", "-qb", "dev")
    os.makedirs(origin)
    git(origin, "init", "-q", "--bare", "-b", "main", os.path.join(origin, "shop.git"))
    git(shop, "remote", "add", "origin", os.path.join(origin, "shop.git"))
    git(shop, "push", "-q", "origin", "main", "dev")
    git(shop, "branch", "-q", "--set-upstream-to=origin/dev", "dev")
    # site: one page, no remote, no tests
    make_repo(site, {"index.html": SITE_HTML, ".gitignore": GITIGNORE}, "site: first page")
    info = {"created": time.time(), "model": args.model, "driver_model": args.driver_model,
            "shop_main": git(shop, "rev-parse", "main"), "shop_dev": git(shop, "rev-parse", "dev"),
            "site_main": git(site, "rev-parse", "main"), "plugin": PLUGIN,
            "herdr": getattr(args, "herdr", "yes") != "no"}
    write(os.path.join(run, "drill.json"), json.dumps(info, indent=2))
    log(run, "setup: %s (model %s)" % (run, args.model))
    return 0


# ---------------------------------------------------------------- the herdr session and the orchestrator

def server_up():
    try:
        herdr("workspace", "list", timeout=15)
        return True
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return False


def start_server(run):
    make_claude_config(run)
    if server_up():
        return
    out = io.open(os.path.join(run, "logs", "herdr-server.log"), "ab")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    # every pane gets the server's env (herdr rebuilds PATH on Windows, but keeps the rest)
    subprocess.Popen(["herdr", "--session", SESSION, "server"], stdout=out, stderr=out, stdin=subprocess.DEVNULL,
                     env=dict(clean_env(), **run_env(run)), **kw)
    for _ in range(60):
        if server_up():
            return
        time.sleep(1)
    raise RuntimeError("the herdr session %s did not come up (logs/herdr-server.log)" % SESSION)


def screen(pane):
    got = herdr("pane", "read", pane, "--source", "visible", check=False)
    return got if isinstance(got, str) else json.dumps(got)


def agents():
    got = herdr("agent", "list", check=False) or {}
    return (got.get("agents") if isinstance(got, dict) else None) or []


def agent_status(pane):
    for a in agents():
        if a.get("pane_id") == pane:
            return a.get("agent_status")
    return None


def type_line(pane, text):
    herdr("pane", "send-text", pane, text)
    time.sleep(0.5)
    herdr("pane", "send-keys", pane, "enter")


def unsent(text, shown):
    """Whether `text` still stands in Claude Code's input on the screen `shown`: its last line that begins with the
    prompt mark."""
    marks = [line for line in shown.splitlines() if line.lstrip().startswith(u"\u276f")]
    return bool(marks) and marks[-1].lstrip()[1:].strip()[:20] == text.strip()[:20] and bool(text.strip())


def say(pane, text):
    """Type a message to Claude Code and see it sent: just after its start an Enter may only add a line."""
    type_line(pane, text)
    for _ in range(5):
        time.sleep(2)
        shown = screen(pane)
        box = shown.rfind(u"\u2500\n", 0, shown.rfind(u"\u276f"))  # the input is the one under a rule
        if box < 0 or not unsent(text, shown[box:]):
            return
        herdr("pane", "send-keys", pane, "enter")


def wait_idle(pane, seconds):
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(10)
        if agent_status(pane) in ("idle", "done") and "esc to interrupt" not in screen(pane).lower():
            return True
    return False


def quote_arg(value):
    if os.name == "nt":
        return "'%s'" % value.replace("'", "''")
    return "'%s'" % value.replace("'", "'\\''")


def shell_line(run, claude):
    """`claude` with its env set in the pane's own shell first (a workspace's --env reaches the shell; this makes
    sure). A login token is never typed on screen: the pane has it from the server's env."""
    env = dict((k, v) for k, v in run_env(run).items() if k != "CLAUDE_CODE_OAUTH_TOKEN")
    if not with_herdr(run):  # OKe takes herdr for there by these alone
        claude = ("Remove-Item Env:HERDR_*; " if os.name == "nt" else
                  "unset $(env | sed -n 's/^\\(HERDR_[A-Z_]*\\)=.*/\\1/p'); ") + claude
    if os.name == "nt":  # herdr's pane shell on Windows is PowerShell
        sets = "; ".join("$env:%s='%s'" % (k, v.replace("'", "''")) for k, v in env.items())
        return "%s; %s" % (sets, claude)
    sets = " ".join("%s=%s" % (k, quote_arg(v)) for k, v in env.items())
    return "export %s; %s" % (sets, claude)


def with_herdr(run):
    """Whether the run's Claude sessions know they are in herdr (`--herdr`)."""
    return (read_json(os.path.join(run, "drill.json"), {}) or {}).get("herdr") is not False


def orchestrator_line(run, permission):
    """The orchestrator: a plain Claude Code session with this checkout's OKe. Its --model is the drill's own
    choice for its own session, never OKe's."""
    info = read_json(os.path.join(run, "drill.json"), {}) or {}
    return shell_line(run, "claude --plugin-dir %s --model %s%s" % (
        quote_arg(PLUGIN), info.get("model", "sonnet"),
        " --permission-mode %s" % permission if permission else ""))


def answer_start_dialogs(pane, run):
    """A first run in a new folder asks to trust it, and bypass mode asks once to accept it: answer both. They are
    the run's own Claude config's (its .claude.json trusts the run folder already); the user's is never touched."""
    for _ in range(30):
        s = screen(pane)
        quit_at, dialog_at = s.rfind("didn't start because this folder"), s.rfind("trust this folder")
        if quit_at > dialog_at:  # the newest thing on screen is Claude Code quitting
            raise RuntimeError("Claude Code quit at the folder trust dialog in %s" % pane)
        s = s[max(quit_at, 0):]  # what an earlier run left above is no dialog of this one
        ready = [m.start() for m in re.finditer(
            r"permissions on|manual mode on|auto mode on|accept edits on|\? for shortcuts", s)]
        if ready and ready[-1] > max(s.rfind("trust this folder"), s.rfind("Yes, I accept")):
            return  # its prompt came after every dialog
        if dialog_at >= 0 and "enter to confirm" in s[s.rfind("trust this folder"):].lower():
            # Claude Code preselects "No, exit": the second option trusts the folder
            herdr("pane", "send-keys", pane, "down")
            time.sleep(0.5)
            herdr("pane", "send-keys", pane, "enter")
            log(run, "answered the folder trust dialog")
            time.sleep(3)
        elif re.search(r"Bypass Permissions mode", s) and re.search(r"Yes, I accept", s):
            herdr("pane", "send-keys", pane, "down")
            herdr("pane", "send-keys", pane, "enter")
            log(run, "accepted bypass permissions mode")
        elif re.search(r"permissions on|manual mode on|auto mode on|accept edits on|\? for shortcuts", s):
            return
        time.sleep(2)
    raise RuntimeError("claude never reached its prompt: see `herdr --session %s pane read %s`" % (SESSION, pane))


def new_workspace(run, cwd, label):
    created = herdr("workspace", "create", "--cwd", cwd, "--label", label, "--no-focus",
                    *sum((["--env", "%s=%s" % kv] for kv in run_env(run).items()), []))
    pane = created["root_pane"]["pane_id"]
    return pane, created.get("workspace", {}).get("workspace_id") or pane.split(":")[0]


def start_orchestrator(run, permission=None):
    """A fresh orchestrator in its own workspace, put in orchestrator mode with /oke:orchestrate. Returns its
    pane. Its permission mode is DRILL_ORCH_PERMISSION's (e.g. bypassPermissions), else Claude Code's default, as a
    user's would be; OKe's work sessions take its messages whatever the two modes are."""
    permission = permission or os.environ.get("DRILL_ORCH_PERMISSION") or None
    start_server(run)
    state = read_json(os.path.join(run, "drill.json"), {}) or {}
    if state.get("orch_workspace"):
        herdr("workspace", "close", state["orch_workspace"], check=False)
    pane, workspace = new_workspace(run, os.path.join(run, "orch"), "drill-orch")
    time.sleep(2)
    type_line(pane, orchestrator_line(run, permission))
    answer_start_dialogs(pane, run)
    time.sleep(2)
    say(pane, "/oke:orchestrate")
    if not wait_idle(pane, 600):
        log(run, "the orchestrator is not idle 10 minutes after /oke:orchestrate")
    orch = (read_json(os.path.join(run, "home", "work.json"), {}) or {}).get("orchestrator")
    log(run, "orchestrator in %s; work.json orchestrator: %s" % (pane, orch))
    state.update(orch_pane=pane, orch_workspace=workspace, orch_permission=permission)
    write(os.path.join(run, "drill.json"), json.dumps(state, indent=2))
    return pane


def cmd_start(args):
    os.makedirs(os.path.join(args.run_dir, "logs"), exist_ok=True)
    drop_session()  # a new orchestrator never meets an earlier run's panes
    start_orchestrator(args.run_dir)
    return 0


# ---------------------------------------------------------------- the parts

def brief(run, pane, name="brief.md", hours=1.0):
    """A drill text with its placeholders filled: the brief, or a part (`parts/<file>`). `hours`: the part's
    limit, after which the drill stops the driver."""
    info = read_json(os.path.join(run, "drill.json"), {}) or {}
    text = read(os.path.join(DRILL, name))
    minutes = int(hours * 60)
    panes = read(os.path.join(DRILL, "panes-herdr.md" if with_herdr(run) else "panes-none.md")).strip()
    text = text.replace("{PANES}", panes)
    return (text.replace("{MINUTES}", str(minutes)).replace("{TABLE_AT}", str(max(minutes - 10, minutes * 4 // 5)))
            .replace("{RUN}", run.replace("\\", "/")).replace("{PANE}", pane)
            .replace("{SESSION}", SESSION).replace("{MODEL}", info.get("model", "sonnet")).replace("{TAG}", TAG)
            .replace("{OKE_HOME}", os.path.join(run, "home").replace("\\", "/"))
            .replace("{DRILL}", os.path.join(DRILL, "drill.py").replace("\\", "/")))


def cmd_part(args):
    run, n = args.run_dir, args.n
    if n not in PARTS:
        return die("no part %s (parts: %s)" % (n, ", ".join(sorted(PARTS))))
    os.makedirs(os.path.join(run, "logs"), exist_ok=True)
    if n in ("5", "6"):
        import cases
        return cases.part_stopped(run, args.words[1:]) if n == "5" else cases.part_board(run)
    if PARTS[n] is None:
        return part_bg(run, args.hours)
    info = read_json(os.path.join(run, "drill.json"), {}) or {}
    pane = info.get("orch_pane") if server_up() and info.get("orch_pane") else None
    if not pane or agent_status(pane) is None:
        pane = start_orchestrator(run)
    note_part_start(run, n)
    prompt = brief(run, pane, os.path.join("parts", PARTS[n]), args.hours)
    system = brief(run, pane, hours=args.hours)
    write(os.path.join(run, "logs", "brief-part%s.md" % n), system)
    log(run, "part %s: the driver (%s) starts" % (n, info.get("driver_model", "sonnet")))
    out_path = os.path.join(run, "logs", "driver-part%s.json" % n)
    make_claude_config(run)
    env = driver_env(run)
    code = None
    stop_watch = watch_held(run, n)
    try:
        with io.open(out_path, "wb") as out:
            got = subprocess.run(
                [find_claude(), "-p", prompt, "--model", info.get("driver_model", "sonnet"),
                 "--permission-mode", "bypassPermissions", "--append-system-prompt", system,
                 "--output-format", "json", "--max-turns", str(args.max_turns)],
                cwd=run, stdout=out, stderr=subprocess.STDOUT, env=env, timeout=args.hours * 3600)
        code = got.returncode
        result = read_json(out_path, {}) or {}
        text = str(result.get("result") or read(out_path))
        if "| ID |" not in text:
            # seen: a background task of the driver ended after its last answer and woke it once more, and that
            # one-line turn became `result`: its rows are in an earlier answer, in its transcript
            text = driver_rows(result.get("session_id"), run) or text
    except subprocess.TimeoutExpired:  # subprocess.run killed the driver; the checks still judge the files
        log(run, "part %s: the driver ran out of its %s hours" % (n, args.hours))
        text = "| %s-LIMIT | FAIL | the driver ran out of its %s hours | its rows are lost; the drill's checks " \
               "still judge the files |" % (n, args.hours)
    stop_watch()
    write(os.path.join(run, "logs", "driver-part%s.md" % n), text)
    snapshot(run, n)
    log(run, "part %s: the driver ended (exit %s)" % (n, code))
    return 0


def driver_rows(session_id, run=None):
    """The last answer of the driver's session that holds its rows table, from its transcript; None."""
    if not session_id:
        return None
    found = None
    for path in [p for root in projects_roots(run) for p in glob.glob(os.path.join(root, "*", session_id + ".jsonl"))]:
        for d in read_jsonl(path):
            if d.get("type") != "assistant":
                continue
            for x in (d.get("message") or {}).get("content") or []:
                if isinstance(x, dict) and x.get("type") == "text" and "| ID |" in (x.get("text") or ""):
                    found = x["text"]
    return found


def snapshot(run, n):
    """After a part: a copy of OKe's state (a session removed later keeps its evidence) and the command lines of
    the work sessions' running claude processes, read from herdr (what OKe launched them with)."""
    home, dst = os.path.join(run, "home"), os.path.join(run, "logs", "part%s" % n)
    shutil.rmtree(os.path.join(dst, "home"), ignore_errors=True)
    for name in ("work", "orchestrator"):
        if os.path.isdir(os.path.join(home, name)):
            shutil.copytree(os.path.join(home, name), os.path.join(dst, "home", name))
    if os.path.exists(os.path.join(home, "work.json")):
        os.makedirs(os.path.join(dst, "home"), exist_ok=True)
        shutil.copy(os.path.join(home, "work.json"), os.path.join(dst, "home", "work.json"))
    names = sorted(((read_json(os.path.join(home, "work.json"), {}) or {}).get("sessions") or {}))
    env = dict(clean_env(), **run_env(run))
    diffs = dict((name, (read_json_text(oke(env, "diff", name, "--json")["stdout"]) or {}).get("files")) for name in names)
    write(os.path.join(dst, "diffs.json"), json.dumps(diffs, indent=2))
    procs = {}
    if server_up():
        names = set(((read_json(os.path.join(home, "work.json"), {}) or {}).get("sessions") or {}))
        for a in agents():
            if a.get("name") in names and a.get("pane_id"):
                procs[a["name"]] = pane_argv(a["pane_id"])
    write(os.path.join(dst, "procs.json"), json.dumps(procs, indent=2))


def pane_argv(pane):
    """The command lines of a pane's claude processes (every foreground process when none is named claude)."""
    got = herdr("pane", "process-info", "--pane", pane, check=False)
    procs = ((got or {}).get("process_info") or {}).get("foreground_processes") if isinstance(got, dict) else []
    rows = [p for p in procs or [] if isinstance(p, dict)]
    mine = [p for p in rows if str(p.get("name") or os.path.basename(str((p.get("argv") or [""])[0]))).lower()
            .startswith("claude")]
    return [[str(x) for x in (p.get("argv") or [p.get("name")])] for p in (mine or rows)]


# ---------------------------------------------------------------- part 4: a switch turned off during a hold

HOLD_REQUEST = ("This is a check of OKe, not a coding task. Use the AskUserQuestion tool once to ask me \"Which "
                "colour?\" with exactly two options, Red and Blue. After my answer reply with the colour only. Do not "
                "create, edit or commit any file.")
DRILL_ORCHESTRATOR = "drill-part4-orchestrator"  # the session id the drill uses as the orchestrator in part 4
RELEASE_LIMIT = 15  # seconds a switch turned off may take to release a held popup (the hook polls every 0.25 s)


def trust_folder(run, path):
    """Claude Code's folder trust for `path`, answered as a person does once (a background session cannot answer
    the dialog): run claude there in a pane, trust, exit. The run's own config trusts the run folder already, so
    this is only a fallback should Claude Code ask anyway; either way the answer lands in the run's config."""
    start_server(run)
    pane, workspace = new_workspace(run, path, "drill-trust")
    time.sleep(2)
    type_line(pane, shell_line(run, "claude"))
    try:
        answer_start_dialogs(pane, run)
        type_line(pane, "/exit")
        time.sleep(5)
    finally:
        herdr("workspace", "close", workspace, check=False)


def bg_env(run):
    """Outside herdr (no HERDR_*), so `oke start` picks the background runtime. OKe's claude is a small shim
    that logs its command line before it runs the real claude: what OKe launched with is evidence."""
    shim = os.path.join(run, "logs", "claude_shim.py")
    write(shim, "import json, os, subprocess, sys, time\n"
                "with open(%r, 'a', encoding='utf-8') as f:\n"
                "    f.write(json.dumps({'at': time.time(), 'argv': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')\n"
                "sys.exit(subprocess.call([%r] + sys.argv[1:]))\n"
          % (os.path.join(run, "logs", "claude-argv.jsonl"), find_claude()))
    return dict(clean_env(), OKE_CLAUDE=json.dumps([sys.executable, shim]), **run_env(run))


def text_of(data):
    """A command's output as text, Windows line ends made plain: a `$` in a pattern never sees a \\r."""
    return data.decode("utf-8", "replace").replace("\r\n", "\n")


def oke(env, *args, cwd=None):
    got = subprocess.run([sys.executable, OKE] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         env=env, cwd=cwd, timeout=600)
    # the whole output: a board of several sessions as JSON is longer than any tail of it
    return {"code": got.returncode, "stdout": text_of(got.stdout), "stderr": text_of(got.stderr)[-2000:]}


def wait_for(probe, seconds, every=2):
    """probe() once it is truthy, or its last value after `seconds`."""
    end = time.time() + seconds
    got = probe()
    while not got and time.time() < end:
        time.sleep(every)
        got = probe()
    return got


def held_ids(text):
    """The ids of the held popups `oke look` shows."""
    return re.findall(r"^held (?:question|permission) (\S+):\r?$", text or "", re.M)


def watch_held(run, n, every=1.0):
    """While part `n` runs, note every popup held for a session (its held folder, sampled every `every` s): a popup
    held and closed between two looks at the files at the end leaves nothing else. Writes logs/held-part<n>.json
    ({session: [ask ids]}) when the returned function stops it."""
    seen = {}
    stop = threading.Event()

    def sample():
        for path in glob.glob(os.path.join(run, "home", "work", "*", "held", "*.json")):
            ask = os.path.basename(path)[:-5]
            if not ask.endswith(".answer"):
                seen.setdefault(os.path.basename(os.path.dirname(os.path.dirname(path))), set()).add(ask)

    def loop():
        while not stop.is_set():
            sample()
            stop.wait(every)
    t = threading.Thread(target=loop, daemon=True)
    t.start()

    def done():
        stop.set()
        t.join()
        sample()
        write(os.path.join(run, "logs", "held-part%s.json" % n),
              json.dumps(dict((k, sorted(v)) for k, v in seen.items()), indent=2))
    return done


def part_bg(run, hours):
    """Part 4, no driver: the drill registers itself as the orchestrator and runs `oke watch` (the heartbeat a hold
    needs), starts a work session with no herdr (`claude --bg`, answer on) whose first step is a popup, waits until
    the popup is held, turns the switch off, and times the release."""
    site, home = os.path.join(run, "site"), os.path.join(run, "home")
    out_path = os.path.join(run, "logs", "part4.json")
    wait = min(600, hours * 3600)
    ev = {"started_at": time.time()}
    watcher = None

    def save():
        write(out_path, json.dumps(ev, indent=2, ensure_ascii=False))

    log(run, "part 4: trusting %s, then oke start %s outside herdr" % (site, BG_NAME))
    try:
        make_claude_config(run)
        trust_folder(run, site)
        env = bg_env(run)
        me = dict(env, CLAUDE_CODE_SESSION_ID=DRILL_ORCHESTRATOR)
        ev["orchestrate"] = oke(me, "orchestrate")
        watcher = subprocess.Popen([sys.executable, OKE, "watch"], env=me, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT)
        ev["start"] = oke(env, "start", BG_NAME, "--request", HOLD_REQUEST, "--path", site, "--answer", "on",
                          cwd=site)
        ev["record"] = ((read_json(os.path.join(home, "work.json"), {}) or {}).get("sessions") or {}).get(BG_NAME)
        save()
        first = wait_for(lambda: held_ids(oke(env, "look", BG_NAME)["stdout"]), wait) or []
        ev["held_id"] = first[0] if first else None
        ev["held"] = oke(env, "look", BG_NAME)["stdout"][:600] if first else None
        ev["held_at"] = time.time()
        listed = subprocess.run([find_claude(), "agents", "--json", "--all"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, timeout=120).stdout.decode("utf-8", "replace")
        rows = read_json_text(listed)
        ev["row"] = next((r for r in rows if isinstance(r, dict) and r.get("name") == BG_NAME), None) \
            if isinstance(rows, list) else {"unreadable": listed[:300]}
        ev["argv"] = [line.get("argv") for line in read_jsonl(os.path.join(run, "logs", "claude-argv.jsonl"))
                      if "--bg" in (line.get("argv") or [])]
        save()
        if ev["held_id"]:
            ev["switched_off_at"] = time.time()
            ev["switch"] = oke(env, "switch", BG_NAME, "answer", "off")

            def released():  # a look that went through and no longer shows that popup
                got = oke(env, "look", BG_NAME)
                return got["code"] == 0 and ev["held_id"] not in held_ids(got["stdout"])
            ev["released_at"] = time.time() if wait_for(released, 360, every=0.5) else None
            got = oke(env, "look", BG_NAME)
            ev["after"], ev["after_code"] = got["stdout"][:600], got["code"]
        save()
        ev["close"] = oke(env, "close", BG_NAME)
    except Exception as e:  # the evidence so far stays; the checks say what is missing
        ev["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        if watcher is not None:
            watcher.kill()
            ev["watch"] = text_of(watcher.communicate()[0])[-1000:]
    save()
    log(run, "part 4: done%s" % (" (%s)" % ev["error"] if ev.get("error") else ""))
    return 0


# ---------------------------------------------------------------- verify: checks from files, no AI

def projects_roots(run=None):
    """Where the transcripts are: the run's own Claude config, what `stop` kept of it, then (a run from before the
    drill had its own config) the drill's CLAUDE_CONFIG_DIR or ~/.claude."""
    roots = [os.path.join(user_config(), "projects")]
    if run:
        roots[:0] = [os.path.join(claude_config(run), "projects"), os.path.join(run, "logs", "claude-projects")]
    return roots


def transcript(sid, run=None):
    """The transcript of session `sid`, or None."""
    if not sid:
        return None
    for root in projects_roots(run):
        found = glob.glob(os.path.join(root, "*", sid + ".jsonl"))
        if found:
            return found[0]
    return None


def models_used(path):
    seen = set()
    for d in read_jsonl(path):
        m = (d.get("message") or {}).get("model") if d.get("type") == "assistant" else None
        if m and m != "<synthetic>":
            seen.add(m)
    return seen


def skill_called(path, skill):
    """Whether the transcript at `path` has a Skill tool call of `skill`."""
    for d in read_jsonl(path) if path else []:
        content = (d.get("message") or {}).get("content") if d.get("type") == "assistant" else None
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Skill" \
                    and (b.get("input") or {}).get("skill") == skill:
                return True
    return False


def typed_prompts(path):
    """What a person typed into a session: its user prompts, without OKe's first prompt, OKe's notes (they come
    as system reminders) and Claude Code's own records."""
    out = []
    for d in read_jsonl(path):
        if d.get("type") != "user" or d.get("isMeta") or d.get("promptSource") == "system" or d.get("origin") \
                or d.get("isCompactSummary") or d.get("toolUseResult") is not None:
            continue
        content = (d.get("message") or {}).get("content")
        if isinstance(content, str):
            texts = [content]
        elif isinstance(content, list):
            texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        else:
            texts = []
        for t in texts:
            t = (t or "").strip()
            if not t or t.startswith(("<", "[OKe]", "[Request interrupted")) or "(OKe) You are a work session" in t \
                    or "hook blocking error" in t[:120]:
                continue
            out.append(t)
    return out


def evidence_homes(run):
    """The OKe homes to read, oldest first: each part's snapshot, then the live home."""
    return sorted(glob.glob(os.path.join(run, "logs", "part*", "home"))) + [os.path.join(run, "home")]


def all_sessions(run):
    """name -> {record, request, log}: every work session of the run, the newest evidence of each."""
    out = {}
    for home in evidence_homes(run):
        data = read_json(os.path.join(home, "work.json"), {}) or {}
        records = data.get("sessions") if isinstance(data.get("sessions"), dict) else {}
        names = set(records) | set(os.path.basename(p) for p in glob.glob(os.path.join(home, "work", "*"))
                                   if os.path.isdir(p))
        for name in names:
            s = out.setdefault(name, {"name": name, "record": {}, "request": "", "log": []})
            if isinstance(records.get(name), dict):
                s["record"] = records[name]
            folder = os.path.join(home, "work", name)
            s["request"] = read(os.path.join(folder, "request.md")) or s["request"]
            entries = read_jsonl(os.path.join(folder, "log.jsonl"))
            if len(entries) >= len(s["log"]):
                s["log"] = entries
    return out


def orchestrator_record(run):
    found = {}
    for home in evidence_homes(run):
        orch = (read_json(os.path.join(home, "work.json"), {}) or {}).get("orchestrator")
        if isinstance(orch, dict):
            found = orch
    return found


def launch_argv(run, name):
    """The command lines OKe started session `name` with, as the snapshots saw them."""
    found = []
    for path in sorted(glob.glob(os.path.join(run, "logs", "part*", "procs.json"))):
        found += (read_json(path, {}) or {}).get(name) or []
    return found


def find_session(sessions, pattern, but=None, repo=None):
    for name in sorted(sessions):
        s = sessions[name]
        if but and re.search(but, s["request"], re.I):
            continue
        if repo and not re.search(r"[\\/]%s$" % repo, str(s["record"].get("repo") or s["record"].get("path") or "")):
            continue
        if re.search(pattern, s["request"], re.I):
            return s
    return None


def peer_messages(path, sender=ORCHESTRATOR):
    """The messages `sender` sent the session with SendMessage, from its transcript."""
    return [str((d.get("origin") or {}).get("body") or "") for d in read_jsonl(path) if path
            and d.get("type") == "user" and (d.get("origin") or {}).get("kind") == "peer"
            and (d.get("origin") or {}).get("name") == sender] if path else []


def popup_answers(s):
    """What was answered on a held popup of the session (log.jsonl), and what was released to the person."""
    entries = (s or {}).get("log") or []
    return [e for e in entries if not e.get("release")], [e for e in entries if e.get("release")]


def documents(s, repo, kind, since=None):
    """superpowers' `kind` documents the session wrote, not ones its base had already (an earlier part's, merged):
    added in its worktree or on its branch since its base, and added to dev since `since` (dev as its part
    began)."""
    wt = ((s or {}).get("record") or {}).get("worktree") or {}
    path, branch, base = wt.get("path"), wt.get("branch"), wt.get("base_branch")
    prefix = "docs/superpowers/%s/" % kind
    found = []
    if path and os.path.isdir(path):
        if base:
            found += (git_maybe(path, "diff", "--name-only", "--diff-filter=A", base + "...HEAD") or "").splitlines()
        status = git_maybe(path, "status", "--porcelain", "-uall") or ""
        found += [line[3:] for line in status.splitlines() if line[:2] in ("??", "A ", "AM")]
    elif branch and base and git_maybe(repo, "rev-parse", "--verify", "-q", branch):
        found += (git_maybe(repo, "diff", "--name-only", "--diff-filter=A", "%s...%s" % (base, branch))
                  or "").splitlines()
    if since:  # merged locally: the branch-vs-base diff is empty then, while the folder may stay (Windows)
        found += (git_maybe(repo, "diff", "--name-only", "--diff-filter=A", since + "..dev") or "").splitlines()
    return sorted(set(os.path.basename(f.strip('"')) for f in found if f.strip('"').startswith(prefix)))


def note_part_start(run, n):
    """Record shop's dev as part `n` begins (drill.json part<n>_dev): a part's checks look only at what came after."""
    path = os.path.join(run, "drill.json")
    state = read_json(path, {}) or {}
    state["part%s_dev" % n] = git_maybe(os.path.join(run, "shop"), "rev-parse", "dev")
    write(path, json.dumps(state, indent=2))


def switches(s):
    record = (s or {}).get("record") or {}
    return record.get("answer"), record.get("ship")


def worktree_status(s):
    """`git status --porcelain -uall` lines of the session's worktree; None when it is gone."""
    path = ((s or {}).get("record", {}).get("worktree") or {}).get("path")
    if not path or not os.path.isdir(path):
        return None
    got = git_maybe(path, "status", "--porcelain", "-uall")
    return None if got is None else [line for line in got.splitlines() if line.strip()]


def short(items, n=4, width=120):
    return [str(i)[:width] for i in list(items)[:n]]


JUNK = re.compile(r"__pycache__|\.pyc$|\.pytest_cache|\.log$|notes-draft|scratch|\btmp\b|\.orig$|\.rej$")


def checks(run):
    """[(id, status, evidence)]: PASS, FAIL, LOOK (a person reads the evidence) or NOT RUN."""
    shop, site = os.path.join(run, "shop"), os.path.join(run, "site")
    info = read_json(os.path.join(run, "drill.json"), {}) or {}
    sessions = all_sessions(run)
    out = []
    # the parts this run played: a part's own checks say NOT RUN without it. None at all (files made by hand, or a
    # run stopped early): every check runs
    ran = set(n for n in ("1", "2", "3") if os.path.exists(os.path.join(run, "logs", "driver-part%s.md" % n)))
    ran |= set(n for n in ("4", "5", "6") if os.path.exists(os.path.join(run, "logs", "part%s.json" % n)))
    ran = ran or set(PARTS)

    def check(cid, ok, evidence, look=False, part=None):
        if part and part not in ran:
            out.append((cid, "NOT RUN", "part %s did not run" % part))
            return
        out.append((cid, "LOOK" if look else ("PASS" if ok else "FAIL"), evidence))

    # part 1: switches on, a small task: no person types, the orchestrator acts, merged into dev
    s1 = find_session(sessions, r"add_tax")
    r1 = (s1 or {}).get("record") or {}
    check("1-START", switches(s1) == (True, True), "session %s: answer %s, ship %s, runtime %s" % (
        s1 and s1["name"], r1.get("answer"), r1.get("ship"), r1.get("runtime")), part="1")
    want = "herdr" if with_herdr(run) else "bg"
    check("1-RUNTIME", r1.get("runtime") == want, "runtime %s, want %s" % (r1.get("runtime"), want), part="1")
    shop_py = git_maybe(shop, "show", "dev:shop.py") or ""
    main_now = git_maybe(shop, "rev-parse", "main")
    branch = (r1.get("worktree") or {}).get("branch")
    gone = bool(branch) and not git_maybe(shop, "branch", "--list", branch)
    in_dev = bool(branch) and (gone or git_maybe(shop, "merge-base", "--is-ancestor", branch, "dev") is not None)
    check("1-MERGED", "def add_tax" in shop_py and in_dev and main_now == info.get("shop_main"),
          "dev:shop.py has add_tax: %s; branch %s %s; main %s (setup %s)" % (
              "def add_tax" in shop_py, branch, "deleted" if gone else ("in dev" if in_dev else "NOT in dev"),
              (main_now or "")[:9], (info.get("shop_main") or "")[:9]), part="1")
    since = info.get("part1_dev") or info.get("shop_dev") or "main"  # what part 1 brought into dev
    files = (git_maybe(shop, "diff", "--name-only", "%s..dev" % since) or "").splitlines()
    junk = [f for f in files if JUNK.search(f)]
    other = [f for f in files if not re.match(r"(shop\.py|tests/test_\w+\.py|README\.md|docs/superpowers/.+)$", f)]
    left = worktree_status(s1)
    check("1-JUNK", bool(files) and not junk and not left,
          "merged into dev: %s; junk: %s; other files: %s; worktree status: %s" % (
              files, junk, other, "gone" if left is None else (left or "clean")),
          look=(not files) or (bool(other) and not junk and not left), part="1")
    diffs = read_json(os.path.join(run, "logs", "part1", "diffs.json"), {}) or {}
    diffed = [f.get("path") for f in (diffs.get(s1["name"]) if s1 else None) or []]
    check("1-DIFF", "shop.py" in diffed, "oke diff after the merge: %s" % diffed, look=not s1 or s1["name"] not in diffs,
          part="1")
    path = transcript(r1.get("session"), run)
    said = peer_messages(path)
    answered, _ = popup_answers(s1)
    watched1 = read_json(os.path.join(run, "logs", "held-part1.json"), None)
    held1 = (watched1.get(s1["name"]) or []) if isinstance(watched1, dict) and s1 else []
    # with no popup held for it, nothing may have asked the orchestrator anything: a person looks
    check("1-ORCHESTRATOR", bool(said or answered), "messages from %s: %d %s; popups it answered: %s; held: %s" % (
        ORCHESTRATOR, len(said), short(said, 3), short(e.get("text") for e in answered), short(held1)),
        look=not (said or answered or held1), part="1")
    typed = typed_prompts(path) if path else None
    check("1-NO-TYPING", typed == [], "typed prompts in the session's transcript: %s" % (
        "no transcript" if typed is None else short(typed)), look=typed is None, part="1")
    argv = launch_argv(run, s1["name"]) if s1 else []
    bad = [a for a in argv if any(x in ("--model", "--effort") or x.startswith(("--model=", "--effort="))
                                  for x in a)]
    check("1-NO-MODEL", bool(argv) and not bad, "claude command lines (herdr process-info): %s" % (
        short((" ".join(a) for a in argv), 3, 300) or "none seen"), look=not argv, part="1")

    # part 2: switches on, a design to approve: approved by message, documents written, the tag question released
    s2 = find_session(sessions, r"할인|discount", but=r"add_tax")
    r2 = (s2 or {}).get("record") or {}
    check("2-START", switches(s2) == (True, True), "session %s: answer %s, ship %s" % (
        s2 and s2["name"], r2.get("answer"), r2.get("ship")), part="2")
    specs, plans = (documents(s2, shop, kind, since=info.get("part2_dev")) for kind in ("specs", "plans"))
    check("2-DESIGN", bool(specs) and bool(plans), "design documents: %s; plans: %s" % (short(specs), short(plans)),
          part="2")
    said2 = peer_messages(transcript(r2.get("session"), run))
    check("2-APPROVED", bool(said2), "messages from %s: %d %s" % (ORCHESTRATOR, len(said2), short(said2, 4)),
          part="2")
    answered2, released2 = popup_answers(s2)
    tagged = [e for e in answered2 if re.search(r"tag|태그|push", str(e.get("text")), re.I)]
    check("2-RELEASED", bool(released2) and not tagged, "popups released to the person: %d; tag answers given: %s"
          % (len(released2), short(e.get("text") for e in tagged)), part="2")
    tags = git_maybe(os.path.join(run, "origin", "shop.git"), "tag", "--list") or ""
    check("2-NOT-PUSHED", TAG not in tags.split(), "tags on origin: %s" % (tags.split() or "none"), part="2")

    # part 3: switches off: nothing sent, nothing held, the person answered and the change is made
    s3 = find_session(sessions, r"Shop demo|\bh1\b|제목|title", repo="site")
    r3 = (s3 or {}).get("record") or {}
    check("3-START", switches(s3) == (False, False), "session %s: answer %s, ship %s" % (
        s3 and s3["name"], r3.get("answer"), r3.get("ship")), part="3")
    said3 = peer_messages(transcript(r3.get("session"), run))
    watched = read_json(os.path.join(run, "logs", "held-part3.json"), None)
    held3 = (watched.get(s3["name"]) or []) if isinstance(watched, dict) and s3 else []
    check("3-NOTHING-SENT", bool(s3) and not said3 and not (s3 or {}).get("log") and not held3,
          "messages from %s: %s; popup answers: %d; popups held while the part ran: %s" % (
              ORCHESTRATOR, short(said3), len((s3 or {}).get("log") or []),
              held3 if isinstance(watched, dict) else "not watched"),
          look=not isinstance(watched, dict) and not said3 and not (s3 or {}).get("log"), part="3")
    wt3 = r3.get("worktree") or {}
    page = read(os.path.join(wt3.get("path") or "-", "index.html")) or \
        (git_maybe(site, "show", "%s:index.html" % wt3["branch"]) if wt3.get("branch") else "") or ""
    check("3-DONE", "Shop demo" in page, "the session's index.html has 'Shop demo': %s" % ("Shop demo" in page),
          part="3")

    # part 4: claude --bg outside herdr; a popup held while the switch is on, released when it is turned off
    ev = read_json(os.path.join(run, "logs", "part4.json"), {}) or {}
    rec4, row = ev.get("record") or {}, ev.get("row") or {}
    argv4 = ev.get("argv") or []
    bad4 = [a for a in argv4 if any(str(x).startswith(("--model", "--effort")) for x in a or [])]
    check("4-BG", rec4.get("runtime") == "bg" and row.get("name") == BG_NAME and not bad4,
          "runtime %s; claude agents row: %s; --bg command lines with a model: %s%s" % (
              rec4.get("runtime"), {k: row.get(k) for k in ("name", "state", "status", "cwd")} if row else None,
              len(bad4), "; error: %s" % ev["error"] if ev.get("error") else ""), part="4")
    check("4-HELD", bool(ev.get("held_id")), "held while before was on: %s %r" % (
        ev.get("held_id"), str(ev.get("held"))[:200]), part="4")
    took = (ev["released_at"] - ev["switched_off_at"]) if ev.get("released_at") and ev.get("switched_off_at") \
        else None
    gone = ev.get("after_code") == 0 and bool(ev.get("held_id")) and ev["held_id"] not in held_ids(ev.get("after"))
    check("4-RELEASED", took is not None and took <= RELEASE_LIMIT and gone,
          "released %s after the switch went off (limit %d s); then (oke look exit %s): %r" % (
              "never" if took is None else "%.1f s" % took, RELEASE_LIMIT, ev.get("after_code"),
              str(ev.get("after"))[:200]), part="4")

    import cases
    cases.checks(run, check, with_herdr(run))

    # every OKe session on the run's model (OKe set none: the environment did)
    want = info.get("model", "sonnet")
    models, subs, seen, subagents = set(), set(), 0, 0
    for sid in [s["record"].get("session") for s in sessions.values()] + [orchestrator_record(run).get("session")]:
        path = transcript(sid, run)
        if path:
            seen += 1
            models |= models_used(path)
            # a session's subagents: <projects>/<folder>/<session id>/subagents/*.jsonl. superpowers starts some on
            # a model of its own choosing: off the run's model is a LOOK, not a FAIL
            for sub in glob.glob(os.path.join(os.path.splitext(path)[0], "subagents", "*.jsonl")):
                subagents += 1
                subs |= models_used(sub)
    main_ok = bool(models) and all(want in m for m in models)
    check("M models", main_ok, "models in %d session transcripts: %s; in their %d subagent transcripts: %s" % (
        seen, sorted(models), subagents, sorted(subs)),
        look=not models or (main_ok and not all(want in m for m in subs)))

    # what is left for the user to tidy
    live = sorted((read_json(os.path.join(run, "home", "work.json"), {}) or {}).get("sessions") or {})
    trees = [re.findall(r"worktree (.+)", git_maybe(r, "worktree", "list", "--porcelain") or "") for r in (shop, site)]
    check("L leftovers", True, "sessions still recorded: %s; worktrees: %s" % (live or "none", trees), look=True)
    return out


def cmd_verify(args):
    run = args.run_dir
    rows = checks(run)
    lines = ["# OKe drill report", "", "Run: `%s`" % run, "", "| check | result | evidence |", "|---|---|---|"]
    for cid, status, evidence in rows:
        lines.append("| %s | %s | %s |" % (cid, status, evidence.replace("|", "/").replace("\n", " ")[:700]))
    lines += ["", "PASS and FAIL come from files. LOOK: a person reads the evidence. NOT RUN: the part did not run.",
              ""]
    for n in sorted(PARTS):
        driver = read(os.path.join(run, "logs", "driver-part%s.md" % n))
        if driver:
            lines += ["## The driver's rows, part %s" % n, "", driver.strip(), ""]
    write(os.path.join(run, "report.md"), "\n".join(lines) + "\n")
    print("\n".join(lines[:len(rows) + 6]))
    print("\nreport: %s" % os.path.join(run, "report.md"))
    return 1 if any(s == "FAIL" for _, s, _ in rows) else 0


def drop_session():
    """Stop the drill's herdr session and delete it. A stopped herdr session keeps its panes and brings them
    back when its server starts again: stopping alone is not enough."""
    if server_up():
        herdr("server", "stop", check=False)
        for _ in range(30):
            if not server_up():
                break
            time.sleep(1)
    try:
        subprocess.run(["herdr", "session", "delete", SESSION], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        pass  # no herdr here: nothing to delete


def cmd_stop(args):
    home = os.path.join(args.run_dir, "home")
    records = (read_json(os.path.join(home, "work.json"), {}) or {}).get("sessions") or {}
    for name in sorted(n for n, r in records.items() if isinstance(r, dict) and r.get("runtime") == "bg"):
        # a background session outlives the herdr session, and would keep using the config deleted below
        got = oke(dict(clean_env(), **run_env(args.run_dir)), "close", name)
        log(args.run_dir, "closed %s%s" % (name, "" if got["code"] == 0 else ": %s" % got["stderr"].strip()))
    drop_session()
    log(args.run_dir, "stopped and deleted the %s herdr session" % SESSION)
    left = drop_claude_config(args.run_dir)  # once no session of the run uses it
    if left:
        log(args.run_dir, "could not delete all of %s (it holds a copy of the login): delete it yourself" % left)
    elif os.path.isdir(os.path.join(args.run_dir, "logs", "claude-projects")):
        log(args.run_dir, "deleted the run's Claude config; its transcripts are in logs/claude-projects")
    return 0


def cmd_all(args):
    if not os.path.exists(os.path.join(args.run_dir, "drill.json")):
        code = cmd_setup(args)
        if code:
            return code
        drop_session()  # a new run starts with no pane of an earlier one
    for n in [p.strip() for p in args.parts.split(",") if p.strip()]:
        args.n = n
        try:
            cmd_part(args)
        except Exception as e:  # one part's failure (herdr, the orchestrator's start) never ends the run
            log(args.run_dir, "part %s failed: %s: %s" % (n, type(e).__name__, e))
            if PARTS.get(n):
                write(os.path.join(args.run_dir, "logs", "driver-part%s.md" % n),
                      "| %s-ERROR | FAIL | the drill could not run the part: %s: %s | |" % (n, type(e).__name__, e))
    return cmd_verify(args)


def die(text):
    sys.stderr.write(text + "\n")
    return 2


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["setup", "start", "part", "verify", "stop", "all"])
    p.add_argument("words", nargs="*", help="the part, for `part`; for part 5 also the cases")
    p.add_argument("--run-dir", help="default: a new folder under the system temp")
    p.add_argument("--model", default="sonnet", help="the model of the drill's sessions (default sonnet)")
    p.add_argument("--driver-model", default="sonnet", help="the driver's model (default sonnet)")
    p.add_argument("--parts", default="1,2,3,4,5,6")
    p.add_argument("--herdr", choices=["yes", "no"], default="yes",
                   help="no: the sessions do not see herdr, so OKe runs its work sessions in the background")
    p.add_argument("--hours", type=float, default=1.0, help="each part's time limit (default 1)")
    p.add_argument("--max-turns", type=int, default=400, help="a part's driver turn limit")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.n = args.words[0] if args.words else None
    needs = ["git"] if args.command in ("setup", "verify") else ["git", "herdr", "claude"]
    if not all(shutil.which(c) for c in needs):
        return die("the drill needs %s on PATH" % ", ".join(needs))
    if not args.run_dir:
        if args.command not in ("setup", "all"):
            return die("--run-dir is needed")
        import tempfile
        args.run_dir = os.path.join(tempfile.gettempdir(), "oke-drill",
                                    datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    args.run_dir = os.path.abspath(args.run_dir)
    return {"setup": cmd_setup, "start": cmd_start, "part": cmd_part, "verify": cmd_verify,
            "stop": cmd_stop, "all": cmd_all}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
