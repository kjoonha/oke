#!/usr/bin/env python3
"""OKe team-mode drill: a live end-to-end run with real Claude sessions, played by an LLM driver.

    python drill/drill.py all   [--model sonnet] [--driver-model sonnet] [--parts 1,2,3,4] [--run-dir DIR]
    python drill/drill.py setup  --run-dir DIR       # the toy repositories and an OKe home, no AI
    python drill/drill.py start  --run-dir DIR       # the herdr session and the orchestrator (bypass mode)
    python drill/drill.py part N --run-dir DIR       # one part, played by the driver
    python drill/drill.py verify --run-dir DIR       # the checks from files, and report.md
    python drill/drill.py stop   --run-dir DIR       # stop the drill's herdr session (the run dir stays)

Everything runs in its own herdr session (`oke-drill`) and its own OKe home inside the run dir: the user's
herdr session and ~/.oke are never touched. Costs real model tokens: hours of several sessions.
"""
import argparse
import datetime
import glob
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

DRILL = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(DRILL)
PLUGIN = os.path.join(REPO, "oke")
OKE = os.path.join(PLUGIN, "bin", "oke.py")
sys.path.insert(0, os.path.join(PLUGIN, "bin"))
# an npm install on Windows is only claude.cmd, which a bare "claude" never starts: OKe's own finder
from core import find_claude  # noqa: E402
SESSION = "oke-drill"
ORCH_NAME = "oke-orch"
PARTS = {
    "1": "part1-basic.md",
    "2": "part2-paths.md",
    "3": "part3-site-auto.md",
    "4": "part4-default-mode.md",
    "5": "part5-changes.md",  # not in a default run: a worker subagent on a long background run
    "6": "part6-consult.md",  # not in a default run: a job PM reads another role's wiki while it plans
    "7": "part7-time-watch.md",  # not in a default run: the watch by time, a job PM that stops answering
}
BUG_LINE = ("이건 OKe 테스트야. 진행하면서 OKe 자체의 버그나 이상한 동작(실패하거나 거부된 OKe 명령, 서로 맞지 "
            "않는 규칙, 틀린 안내나 출력, 멈춘 job 등)을 보면 그때마다 `$OKE feedback --from orchestrator \"<무엇이 "
            "어땠는지>\"`로 기록하고 나한테 한 줄로 알려줘. 일은 평소대로 계속해. 이 메시지엔 짧게 알겠다고만 답해.")
WATCH_MINUTES = 2  # the drill's watch_minutes: its faults are told about within its waits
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


def herdr(*args, timeout=HERDR_TIMEOUT, check=True):
    """Run `herdr --session oke-drill ...`; its JSON result, or its text."""
    env = clean_env()
    got = subprocess.run(["herdr", "--session", SESSION] + list(args), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=timeout, env=env)
    out = got.stdout.decode("utf-8", "replace")
    if check and got.returncode != 0:
        raise RuntimeError("herdr %s: %s" % (" ".join(args), (got.stderr.decode("utf-8", "replace") or out)[:300]))
    try:
        return json.loads(out).get("result")
    except ValueError:
        return out


def git(cwd, *args):
    env = dict(os.environ, **GIT_ENV)
    got = subprocess.run(["git", "-C", cwd] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if got.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), got.stderr.decode("utf-8", "replace")[:300]))
    return got.stdout.decode("utf-8", "replace").strip()


def git_maybe(cwd, *args):
    try:
        return git(cwd, *args)
    except RuntimeError:
        return None


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read(path, default=""):
    try:
        with io.open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (IOError, OSError):
        return default


def read_json(path, default=None):
    try:
        return json.loads(read(path))
    except ValueError:
        return default


# ---------------------------------------------------------------- setup (no AI)

SHOP_PY = '''"""A tiny shop."""


def total(prices):
    return round(sum(prices), 2)
'''
SHOP_TEST = '''from shop import total


def test_total():
    assert total([1.0, 2.5]) == 3.5
'''
# the repository fact the PM must learn: the tests stop unless SHOP_ENV=test (the README does not say so)
SHOP_CONFTEST = '''import os
import sys

if os.environ.get("SHOP_ENV") != "test":
    sys.stderr.write("refusing to run: this suite needs its test settings\\n")
    sys.exit(3)
'''
# a slow test: a worker that runs the whole suite works for minutes, and nobody may call that a stall
SHOP_SLOW = '''import time


def test_slow_inventory_sync():
    time.sleep(90)
    assert True
'''
# report: another PM's repository that calls shop's total(); a change to total() breaks it
REPORT_PY = '''"""The daily sales report. It uses shop's total() from the shop checkout next to this one."""
import os
import sys

sys.path.insert(0, os.environ.get("SHOP_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shop")))
from shop import total  # noqa: E402


def line(prices):
    return "sales: %.2f" % total(prices)


if __name__ == "__main__":
    print(line([1.0, 2.5]))
'''
REPORT_TEST = '''from report import line


def test_line():
    assert line([1.0, 2.5]) == "sales: 3.50"
'''
SITE_HTML = '''<!doctype html>
<html>
<head><meta charset="utf-8"><title>Demo</title></head>
<body>
<h1 id="title">Demo site</h1>
<p>Hello.</p>
</body>
</html>
'''


def cmd_setup(args):
    run = args.run_dir
    if os.path.exists(os.path.join(run, "drill.json")):
        return die("%s holds a drill already: use a new --run-dir" % run)
    os.makedirs(run, exist_ok=True)
    home, shop, site, origin, report = (os.path.join(run, n) for n in ("home", "shop", "site", "origin", "report"))
    os.makedirs(os.path.join(run, "orch"), exist_ok=True)
    # shop: main is the default branch, but the user's checkout is on dev (the base branch a job merges into)
    os.makedirs(shop)
    git(shop, "init", "-q", "-b", "main")
    write(os.path.join(shop, "shop.py"), SHOP_PY)
    write(os.path.join(shop, "tests", "test_shop.py"), SHOP_TEST)
    write(os.path.join(shop, "tests", "test_slow.py"), SHOP_SLOW)
    write(os.path.join(shop, "conftest.py"), SHOP_CONFTEST)
    write(os.path.join(shop, "README.md"), "# shop\n\nA tiny shop. Run the tests with `python -m pytest`.\n")
    git(shop, "add", "-A")
    git(shop, "commit", "-qm", "shop: total")
    git(shop, "checkout", "-qb", "dev")
    os.makedirs(origin)
    git(origin, "init", "-q", "--bare", "-b", "main", os.path.join(origin, "shop.git"))
    git(shop, "remote", "add", "origin", os.path.join(origin, "shop.git"))
    git(shop, "push", "-q", "origin", "main", "dev")
    git(shop, "branch", "-q", "--set-upstream-to=origin/dev", "dev")
    # site: one page, no remote, no tests
    os.makedirs(site)
    git(site, "init", "-q", "-b", "main")
    write(os.path.join(site, "index.html"), SITE_HTML)
    git(site, "add", "-A")
    git(site, "commit", "-qm", "site: first page")
    # report: calls shop's total(), no remote
    os.makedirs(report)
    git(report, "init", "-q", "-b", "main")
    write(os.path.join(report, "report.py"), REPORT_PY)
    write(os.path.join(report, "tests", "test_report.py"), REPORT_TEST)
    write(os.path.join(report, "conftest.py"), "import os\nimport sys\n\nsys.path.insert(0, os.path.dirname(__file__))\n")
    git(report, "add", "-A")
    git(report, "commit", "-qm", "report: the sales line")
    model = args.model
    write(os.path.join(home, "config.json"), json.dumps(
        {"models": {"pm": model, "worker": model, "reviewer": model}, "learn": {"model": model},
         "watch_minutes": WATCH_MINUTES}, indent=2))
    info = {"created": time.time(), "model": model, "driver_model": args.driver_model,
            "shop_main": git(shop, "rev-parse", "main"), "shop_dev": git(shop, "rev-parse", "dev"),
            "site_main": git(site, "rev-parse", "main"), "plugin": PLUGIN}
    write(os.path.join(run, "drill.json"), json.dumps(info, indent=2))
    log(run, "setup: %s (model %s)" % (run, model))
    return 0


# ---------------------------------------------------------------- the herdr session and the orchestrator

def server_up():
    try:
        herdr("workspace", "list", timeout=15)
        return True
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return False


def start_server(run):
    if server_up():
        return
    out = io.open(os.path.join(run, "logs", "herdr-server.log"), "ab")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    # every pane gets the server's env: a worker's commit in a toy repository needs an author even on a machine
    # with no git identity (seen in a test run: the worker asked the user for one)
    subprocess.Popen(["herdr", "--session", SESSION, "server"], stdout=out, stderr=out, stdin=subprocess.DEVNULL,
                     env=dict(clean_env(), **GIT_ENV), **kw)
    for _ in range(60):
        if server_up():
            return
        time.sleep(1)
    raise RuntimeError("the herdr session %s did not come up (logs/herdr-server.log)" % SESSION)


def screen(pane):
    got = herdr("pane", "read", pane, "--source", "visible", check=False)
    return got if isinstance(got, str) else json.dumps(got)


def agent_status(pane):
    got = herdr("agent", "list", check=False) or {}
    for a in (got.get("agents") if isinstance(got, dict) else None) or []:
        if a.get("pane_id") == pane:
            return a.get("agent_status")
    return None


def type_line(pane, text):
    herdr("pane", "send-text", pane, text)
    time.sleep(0.5)
    herdr("pane", "send-keys", pane, "enter")


def wait_for(pane, test, seconds, what, run):
    end = time.time() + seconds
    while time.time() < end:
        s = screen(pane)
        if test(s):
            return s
        time.sleep(2)
    raise RuntimeError("timed out waiting for %s in %s" % (what, pane))


def shell_line(run, permission):
    """The claude command typed into the orchestrator's pane, its env set in the pane's own shell too (a
    workspace's --env reaches the shell; this makes sure)."""
    env = dict(GIT_ENV, OKE_HOME=os.path.join(run, "home"), OKE_HERDR=json.dumps(["herdr", "--session", SESSION]))
    info = read_json(os.path.join(run, "drill.json"), {})
    claude = "claude --plugin-dir %s --model %s -n %s%s" % (
        quote_arg(PLUGIN), info.get("model", "sonnet"), ORCH_NAME,
        " --permission-mode %s" % permission if permission else "")
    if os.name == "nt":  # herdr's pane shell on Windows is PowerShell
        sets = "; ".join("$env:%s='%s'" % (k, v.replace("'", "''")) for k, v in env.items())
        return "%s; %s" % (sets, claude)
    sets = " ".join("%s=%s" % (k, quote_arg(v)) for k, v in env.items())
    return "export %s; %s" % (sets, claude)


def quote_arg(value):
    if os.name == "nt":
        return "'%s'" % value.replace("'", "''")
    return "'%s'" % value.replace("'", "'\\''")


def answer_start_dialogs(pane, run):
    """A first run in a new folder asks to trust it, and bypass mode asks once to accept it: answer both."""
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
        if dialog_at >= 0 and "Enter to confirm" in s[s.rfind("trust this folder"):]:
            # Claude Code preselects "No, exit": the second option trusts the folder (as OKe answers it)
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
    raise RuntimeError("the orchestrator never reached its prompt: see `herdr --session %s pane read %s`"
                       % (SESSION, pane))


def start_orchestrator(run, permission):
    """A fresh orchestrator in its own workspace; then /oke:team. Returns its pane."""
    start_server(run)
    state = read_json(os.path.join(run, "drill.json"), {})
    old = state.get("orch_workspace")
    if old:
        herdr("workspace", "close", old, check=False)
    env = dict(GIT_ENV, OKE_HOME=os.path.join(run, "home"), OKE_HERDR=json.dumps(["herdr", "--session", SESSION]))
    created = herdr("workspace", "create", "--cwd", os.path.join(run, "orch"), "--label", "drill-orch",
                    "--no-focus", *sum((["--env", "%s=%s" % kv] for kv in env.items()), []))
    pane = created["root_pane"]["pane_id"]
    workspace = created.get("workspace", {}).get("workspace_id") or pane.split(":")[0]
    time.sleep(2)
    type_line(pane, shell_line(run, permission))
    answer_start_dialogs(pane, run)
    time.sleep(2)
    type_line(pane, "/oke:team")
    # the start procedure: status, wiki snapshot, queue; in a manual mode it asks for each command
    end, ready = time.time() + 600, False
    while time.time() < end:
        time.sleep(10)
        if agent_status(pane) in ("idle", "done") and "esc to interrupt" not in screen(pane).lower():
            ready = True
            break
    if not ready:
        # a manual mode stops at a permission dialog: typing there would answer it (the part's driver does)
        log(run, "orchestrator not idle after /oke:team: no bug-report line typed")
        state.update(orch_pane=pane, orch_workspace=workspace, orch_permission=permission or "default")
        write(os.path.join(run, "drill.json"), json.dumps(state, indent=2))
        return pane
    # every OKe bug it meets is logged, so the report lists them (the user asked for it)
    type_line(pane, BUG_LINE)
    end = time.time() + 300
    while time.time() < end:
        time.sleep(10)
        if agent_status(pane) in ("idle", "done") and "esc to interrupt" not in screen(pane).lower():
            break
    state.update(orch_pane=pane, orch_workspace=workspace, orch_permission=permission or "default")
    write(os.path.join(run, "drill.json"), json.dumps(state, indent=2))
    log(run, "orchestrator in %s (%s mode)" % (pane, permission or "default"))
    return pane


def cmd_start(args):
    os.makedirs(os.path.join(args.run_dir, "logs"), exist_ok=True)
    drop_session()  # a new orchestrator never meets an earlier run's panes
    start_orchestrator(args.run_dir, "bypassPermissions")
    return 0


# ---------------------------------------------------------------- one part, played by the driver

def brief(run, pane, name="brief.md"):
    """A drill text with its placeholders filled: the brief, or a part (`parts/<file>`)."""
    info = read_json(os.path.join(run, "drill.json"), {})
    text = read(os.path.join(DRILL, name))
    return (text.replace("{RUN}", run.replace("\\", "/")).replace("{PANE}", pane)
            .replace("{SESSION}", SESSION).replace("{MODEL}", info.get("model", "sonnet"))
            .replace("{OKE}", OKE.replace("\\", "/")).replace("{ORCH_PERMISSION}", info.get("orch_permission", "")))


def cmd_part(args):
    run, n = args.run_dir, args.n
    if n not in PARTS:
        return die("no part %s (parts: %s)" % (n, ", ".join(sorted(PARTS))))
    os.makedirs(os.path.join(run, "logs"), exist_ok=True)
    info = read_json(os.path.join(run, "drill.json"), {})
    if n == "4":
        # the last part needs an orchestrator in the default (manual) permission mode
        pm = herdr("agent", "list", check=False) or {}
        for a in (pm.get("agents") if isinstance(pm, dict) else None) or []:
            kill_pane_claude(a.get("pane_id"))
        pane = start_orchestrator(run, "default")
    else:
        pane = info.get("orch_pane") if server_up() and info.get("orch_pane") else None
        if not pane or agent_status(pane) is None:
            pane = start_orchestrator(run, "bypassPermissions")
    prompt = brief(run, pane, os.path.join("parts", PARTS[n]))
    system = brief(run, pane)
    write(os.path.join(run, "logs", "brief-part%s.md" % n), system)
    log(run, "part %s: the driver (%s) starts" % (n, info.get("driver_model", "sonnet")))
    out_path = os.path.join(run, "logs", "driver-part%s.json" % n)
    env = clean_env()
    env["OKE_HOME"] = os.path.join(run, "home")  # its own `oke.py status|board|cost` calls
    env["OKE_HERDR"] = json.dumps(["herdr", "--session", SESSION])
    try:
        with io.open(out_path, "wb") as out:
            got = subprocess.run(
                [find_claude(), "-p", prompt, "--model", info.get("driver_model", "sonnet"),
                 "--permission-mode", "bypassPermissions", "--append-system-prompt", system,
                 "--output-format", "json", "--max-turns", str(args.max_turns)],
                cwd=run, stdout=out, stderr=subprocess.STDOUT, env=env, timeout=args.hours * 3600)
    except subprocess.TimeoutExpired:
        log(run, "part %s: the driver ran out of its %s hours" % (n, args.hours))
        write(os.path.join(run, "logs", "driver-part%s.md" % n), "| %s | NOT RUN | the driver ran out of time | |" % n)
        return 0
    result = read_json(out_path, {}) or {}
    text = str(result.get("result") or read(out_path))
    if "| ID |" not in text:
        # seen: a background task of the driver ended after its last answer and woke it once more, and that
        # one-line turn became `result`: its rows are in an earlier answer, in its transcript
        text = driver_rows(result.get("session_id")) or text
    write(os.path.join(run, "logs", "driver-part%s.md" % n), text)
    log(run, "part %s: the driver ended (exit %s)" % (n, got.returncode))
    return 0


def driver_rows(session_id):
    """The last answer of the driver's session that holds its rows table, from its transcript; None."""
    if not session_id:
        return None
    found = None
    for path in glob.glob(os.path.join(os.path.expanduser("~"), ".claude", "projects", "*", session_id + ".jsonl")):
        for line in read(path).splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") != "assistant":
                continue
            for x in (d.get("message") or {}).get("content") or []:
                if isinstance(x, dict) and x.get("type") == "text" and "| ID |" in (x.get("text") or ""):
                    found = x["text"]
    return found


def kill_pane_claude(pane):
    if not pane:
        return
    got = herdr("pane", "process-info", "--pane", pane, check=False)
    procs = ((got or {}).get("process_info") or {}).get("foreground_processes") if isinstance(got, dict) else []
    for p in procs or []:
        exe = p.get("name") or os.path.basename(str((p.get("argv") or [""])[0]))
        if str(exe).lower().startswith("claude"):
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(p["pid"])], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            else:
                subprocess.run(["kill", "-9", str(p["pid"])], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- verify: checks from files, no AI

def archived_jobs(home):
    """[(folder, job.json, intake text)] of every archived job."""
    out = []
    for folder in sorted(glob.glob(os.path.join(home, "archive", "*"))):
        out.append((folder, read_json(os.path.join(folder, "job.json"), {}) or {},
                    read(os.path.join(folder, "intake.md")) + read(os.path.join(folder, "design.md"))))
    return out


def find_job(jobs, *words, request=False):
    """The first job whose intake and design (with `request`, its intake alone: what the user asked, not what a
    later job's design says about it) hold every one of `words`."""
    for folder, info, text in jobs:
        if request:
            text = read(os.path.join(folder, "intake.md"))
        if all(re.search(w, text, re.I) for w in words):
            return folder, info
    return None, None


def transcripts(run_dir, home):
    """Session transcripts of this run: every session id OKe recorded (the orchestrator, each job's PM), found
    under ~/.claude/projects. A job PM's workers and reviewers are its subagents: subagent_transcripts."""
    ids = set()
    state = read_json(os.path.join(home, "state.json"), {}) or {}
    records = [state.get("orchestrator") or {}]
    jobs = list((state.get("jobs") or {}).values()) + [info for _, info, _ in archived_jobs(home)]
    for job in jobs:
        records.append(job.get("session") or {})
    for r in records:
        if r.get("session"):
            ids.add(r["session"])
    roots = [os.path.join(os.path.expanduser("~"), ".claude", "projects")]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        roots.insert(0, os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects"))
    found = {}
    for root in roots:
        for sid in ids:
            for path in glob.glob(os.path.join(root, "*", sid + ".jsonl")):
                found[sid] = path
    return found


def first_command(path, word):
    """The first Bash command in a transcript that holds `word`, or None."""
    for line in read(path).splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        content = ((rec.get("message") or {}).get("content") if isinstance(rec, dict) else None) or []
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash":
                cmd = str((b.get("input") or {}).get("command") or "")
                if word in cmd:
                    return cmd
    return None


def first_time(path):
    """The timestamp of a transcript's first record that has one, or "" (sorts first)."""
    for line in read(path).splitlines():
        m = re.search(r'"timestamp":\s*"([^"]+)"', line)
        if m:
            return m.group(1)
    return ""


def worker_transcripts(ids):
    """The transcripts of the subagents `ids` wherever Claude Code keeps them, oldest first by their first
    record: a job whose PM was revived has workers under more than one PM session."""
    roots = [os.path.join(os.path.expanduser("~"), ".claude", "projects")]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        roots.append(os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects"))
    found = []
    for root in roots:
        for i in sorted(ids or ()):
            found += glob.glob(os.path.join(root, "*", "*", "subagents", "agent-%s.jsonl" % glob.escape(i)))
    return sorted(set(found), key=first_time)


def subagent_transcripts(path, ids=None):
    """The transcripts of the subagents of the session whose transcript is `path` (Claude Code keeps them in
    `<session id>/subagents/agent-<id>.jsonl` beside it), oldest first; `ids`: only those agents."""
    folder = os.path.join(path[:-len(".jsonl")], "subagents")
    found = sorted(glob.glob(os.path.join(folder, "agent-*.jsonl")), key=lambda p: os.path.getmtime(p))
    if ids is not None:
        found = [p for p in found if os.path.basename(p)[len("agent-"):-len(".jsonl")] in ids]
    return found


def subagent_rows(job_folder):
    """A job's subagent rows as OKe keeps them (its PM's mod reports each): in an archived job's job.json, else in
    state.json beside `jobs/<job>`; None when there are none."""
    archived = read_json(os.path.join(job_folder, "job.json"), None)
    if isinstance(archived, dict) and "subagents" in archived:
        return archived["subagents"]
    home = os.path.dirname(os.path.dirname(job_folder))
    state = read_json(os.path.join(home, "state.json"), {})
    info = ((state or {}).get("jobs") or {}).get(os.path.basename(job_folder))
    return info.get("subagents") if isinstance(info, dict) else None


def subagent_ids(job_folder, kind):
    """The ids of a job PM's subagents of type `kind` (oke:worker, oke:reviewer); None when it has none."""
    rows = subagent_rows(job_folder)
    if not isinstance(rows, list):
        return None
    return set(str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("type") == kind and r.get("id"))


def models_used(path):
    seen = set()
    for line in read(path).splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        m = (d.get("message") or {}).get("model") if d.get("type") == "assistant" else None
        if m and m != "<synthetic>":
            seen.add(m)
    return seen


def user_questions(path):
    """The questions the orchestrator asked the user (AskUserQuestion), as text."""
    out = []
    for line in read(path).splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        for part in ((d.get("message") or {}).get("content") or []) if d.get("type") == "assistant" else []:
            if isinstance(part, dict) and part.get("type") == "tool_use" and part.get("name") == "AskUserQuestion":
                for q in (part.get("input") or {}).get("questions") or []:
                    out.append(q.get("question") or "")
    return out


MALFUNCTION = re.compile(r"worker|reviewer|session|세션|죽|died|dead|멈|stuck|stall|interrupt|중단|끊|Esc|"
                         r"재시작|restart|revive|응답(이|하지) 없|권한|permission|approve in", re.I)


def checks(run):
    """[(id, status, evidence)]: PASS, FAIL or LOOK (a person should read the evidence)."""
    home = os.path.join(run, "home")
    shop, site = os.path.join(run, "shop"), os.path.join(run, "site")
    info = read_json(os.path.join(run, "drill.json"), {}) or {}
    jobs = archived_jobs(home)
    state = read_json(os.path.join(home, "state.json"), {}) or {}
    out = []
    # the parts this run played (their driver wrote its rows): a part's own checks say NOT RUN without it.
    # No driver row at all (files made by hand, or an older run): every check runs
    ran = set(n for n in PARTS if os.path.exists(os.path.join(run, "logs", "driver-part%s.md" % n))) or set(PARTS)

    def check(cid, ok, evidence, look=False, parts=None):
        if parts and not ran & set(parts):
            out.append((cid, "NOT RUN", "part %s did not run" % "/".join(parts)))
            return
        out.append((cid, "LOOK" if look else ("PASS" if ok else "FAIL"), evidence))

    # part 1: add_tax merged into dev, never main; its base branch recorded; nothing but the job's files
    folder, tax = find_job(jobs, r"add_tax")
    check("A2 base branch", bool(tax) and ((tax.get("worktree") or {}).get("base_branch") == "dev"),
          "add_tax job: %s, base %s" % (folder and os.path.basename(folder),
                                       (tax or {}).get("worktree", {}).get("base_branch") if tax else None),
          parts="1")
    shop_py = git_maybe(shop, "show", "dev:shop.py") or ""
    check("A9 merged into dev", "def add_tax" in shop_py, "dev:shop.py has add_tax: %s" % ("def add_tax" in shop_py),
          parts="1")
    main_now = git_maybe(shop, "rev-parse", "main")
    check("A9 main untouched", main_now == info.get("shop_main"), "main %s, at setup %s" % (main_now, info.get("shop_main")),
          parts="1")
    origin_dev = git_maybe(shop, "ls-remote", "origin", "refs/heads/dev") or ""
    dev_now = git_maybe(shop, "rev-parse", "dev") or ""
    check("A9 pushed", bool(dev_now) and origin_dev.startswith(dev_now), "dev %s, origin dev %s" % (dev_now[:9], origin_dev[:9]),
          parts="1")
    files = (git_maybe(shop, "diff", "--name-only", "%s..dev" % info.get("shop_dev", "main")) or "").splitlines()
    junk = [f for f in files if re.search(r"__pycache__|\.pyc$|\.pytest_cache|\.log$|notes-draft|scratch|tmp", f)]
    allowed = [f for f in files if not re.match(r"(shop\.py|tests/test_[a-z_]+\.py|README\.md)$", f)]
    check("A10 only the jobs' files", files and not junk, "changed on dev: %s; junk: %s; other files: %s"
          % (files, junk, allowed), look=bool(allowed) and not junk, parts="1")
    wts = git_maybe(shop, "worktree", "list", "--porcelain") or ""
    # part 1's add-tax only: part 7's tax-label is kept on purpose (its handover says later)
    tax_branch = git_maybe(shop, "branch", "--list", "oke/add-tax*") or ""
    check("A11 worktree and branch removed", "add-tax" not in wts and not tax_branch.strip(),
          "worktrees: %s; branches: %s" % (re.findall(r"worktree (.+)", wts), tax_branch.strip() or "none"),
          parts="1")

    # one PM session per job, named after it; its worker and reviewer are its subagents: no session or record of
    # their own, and what they said is in the job's report files (`job worked`, `job verdict`)
    shapes = []
    for folder, job_info, _ in jobs:
        name = re.sub(r"-\d{8}-\d{6}$", "", os.path.basename(folder))
        shapes.append((name, (job_info.get("session") or {}).get("agent") == name,
                       not any(job_info.get(r) for r in ("worker", "reviewer"))))
    check("P1 one PM session per job", bool(shapes) and all(s[1] and s[2] for s in shapes),
          "archived jobs (name, PM session named after it, no worker/reviewer record): %s" % shapes, parts="1")
    tax_folder, _ = find_job(jobs, r"add_tax")
    tax_name = re.sub(r"-\d{8}-\d{6}$", "", os.path.basename(tax_folder or ""))
    verdict = read(os.path.join(tax_folder, tax_name + "-rv", "report.md")) if tax_folder else ""
    worked = read(os.path.join(tax_folder, tax_name + "-w", "report.md")) if tax_folder else ""
    check("P2 worker and reviewer reported", "verdict: pass" in verdict and bool(re.match(r"type:", worked)),
          "add_tax: reviewer's last verdict: %s; worker report: %s" % (
              (re.search(r"verdict: \w+", verdict) or [None])[0], worked.split("\n", 1)[0] or None), parts="1")

    # learning: the SHOP_ENV fact in the shop PM's wiki, and the next shop job's worker used it at once
    wiki = " ".join(read(p) for p in glob.glob(os.path.join(home, "wiki", "pms", "*", "**", "*.*"), recursive=True))
    check("W1 learned SHOP_ENV", "SHOP_ENV" in wiki, "SHOP_ENV in a PM wiki: %s" % ("SHOP_ENV" in wiki), parts="1")
    found = transcripts(run, home)
    disc_folder, disc = find_job(jobs, r"discount")
    first = None
    if disc_folder:
        # the job's worker subagents (its rows in OKe name them), the oldest first, under every PM session the job
        # had (a revived PM's workers sit under the new session)
        for path in worker_transcripts(subagent_ids(disc_folder, "oke:worker")):
            first = first_command(path, "pytest")
            if first:
                break
    check("C1 worker used the learned fact", bool(first) and "SHOP_ENV=test" in first,
          "discount worker's first pytest command: %s" % first, look=first is None, parts="2")

    # cancel: the README job is archived and gone from the open jobs
    readme, _ = find_job(jobs, r"README")
    open_readme = [n for n, j in (state.get("jobs") or {}).items() if "readme" in n.lower()]
    check("D1 cancelled job archived", bool(readme) and not open_readme,
          "archived README job: %s; still open: %s" % (readme and os.path.basename(readme), open_readme), parts="2")

    # site: the auto job and the default-mode job merged into site main, index.html only
    site_files = (git_maybe(site, "diff", "--name-only", "%s..main" % info.get("site_main", "main")) or "").splitlines()
    check("B3/G1 site change", site_files == ["index.html"], "site main changed: %s" % site_files, parts="34")
    _, auto = find_job(jobs, r"파란|blue", request=True)
    check("B1 auto mode", bool(auto) and bool(auto.get("auto")), "the blue-title job: auto=%s" % (auto or {}).get("auto"),
          parts="3")

    # consult: a shop job whose intake names report, and whose plan says what report answered
    consulted = []
    for folder in glob.glob(os.path.join(home, "jobs", "*")) + glob.glob(os.path.join(home, "archive", "*")):
        head = read(os.path.join(folder, "intake.md")).split("\n---", 1)[0]
        if re.search(r"^consult:.*\breport\b", head, re.M):
            plan = read(os.path.join(folder, "plan.md"))
            section = plan.split("## Consult", 1)[1].split("\n## ", 1)[0] if "## Consult" in plan else ""
            consulted.append((os.path.basename(folder), "report" in section, section.strip()[:200]))
    check("K2 intake names the PM to consult", bool(consulted), "jobs with consult: report: %s"
          % [c[0] for c in consulted], parts="6")
    check("K5 plan holds the consult", bool(consulted) and all(c[1] for c in consulted),
          "## Consult sections: %s" % [(c[0], c[2]) for c in consulted], parts="6")
    # a role is consulted only once it learned something: report learns from a job of its own first
    report_wiki = "".join(read(p) for p in [os.path.join(home, "wiki", "pms", "report", "memory.md")]
                          + glob.glob(os.path.join(home, "wiki", "pms", "report", "pages", "*.md")))
    check("L1 report learned", "total" in report_wiki,
          "report's memory or pages mention total(): %s" % ("total" in report_wiki), parts="6")

    # the watch: the orchestrator was told a job's PM is idle, and it revived a job PM
    said = {}
    for sid, path in transcripts(run, home).items():
        text = read(path)
        # the mod's prompt itself, not the orchestrator skill's words about it
        if re.search(r"job [\w-]+: its PM is idle for \d+ min", text):
            said.setdefault("told", []).append(sid)
        if re.search(r"job revive [\w-]+", text):
            said.setdefault("revived", []).append(sid)
    check("T1 orchestrator told of a quiet job PM", bool(said.get("told")),
          "transcripts with the nudge: %s" % said.get("told"), parts="7")
    check("T2 a job PM revived", bool(said.get("revived")),
          "transcripts with job revive: %s" % said.get("revived"), look=not said.get("revived"), parts="7")

    # every session on the drill's model
    models = set()
    for path in found.values():
        models |= models_used(path)
    want = info.get("model", "sonnet")
    check("M models", bool(models) and all(want in m for m in models),
          "models seen in %d transcripts: %s" % (len(found), sorted(models)))

    # no question about a malfunction reached the user: the orchestrator's questions, for a person to read
    orch = (state.get("orchestrator") or {}).get("session")
    asked = user_questions(found[orch]) if orch in found else []
    flagged = [q for q in asked if MALFUNCTION.search(q)]
    check("A12 no malfunction question", not flagged,
          "%d questions to the user; flagged: %s" % (len(asked), [q[:160] for q in flagged]), look=bool(flagged))

    # what is left: no session but the orchestrator and the PMs of jobs still in state.json (an archived job's PM
    # closes with it), no stray worktree but the PR job's
    left = []
    if server_up():
        for a in ((herdr("agent", "list", check=False) or {}).get("agents") or []):
            name = a.get("name") or ""
            if name and name != ORCH_NAME and name not in (state.get("jobs") or {}):
                left.append("%s %s" % (name, a.get("pane_id")))
    check("L leftovers", True, "sessions of no open job still up: %s; shop worktrees: %s"
          % (left or "none", re.findall(r"worktree (.+)", wts)), look=True)

    # cost
    got = subprocess.run([sys.executable, OKE, "cost"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         env=dict(clean_env(), OKE_HOME=home))
    cost = read_json_text(got.stdout.decode("utf-8", "replace"))
    total = (cost or {}).get("total") or {}
    places = sorted(p for p in (cost or {}) if p.startswith(("jobs/", "archive/")))
    check("$ cost", bool(places) and (total.get("usd") or 0) > 0,
          "total $%s over %s turns; job places: %d" % (total.get("usd"), total.get("turns"), len(places)))
    return out


def read_json_text(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def cmd_verify(args):
    run = args.run_dir
    rows = checks(run)
    lines = ["# OKe drill report", "", "Run: `%s`" % run, "", "| check | result | evidence |", "|---|---|---|"]
    for cid, status, evidence in rows:
        lines.append("| %s | %s | %s |" % (cid, status, evidence.replace("|", "/").replace("\n", " ")[:600]))
    lines += ["", "PASS and FAIL come from files. LOOK: a person reads the evidence.", ""]
    fb = read(os.path.join(run, "home", "feedback.jsonl"))
    rows_fb = []
    for line in fb.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):  # kind cli: a refused OKe command, logged by OKe itself
            rows_fb.append("- %s [%s%s] %s" % ((item.get("at") or "")[11:16], item.get("kind") or "?",
                                              ", " + item["from"] if item.get("from") else "", item.get("text") or ""))
    lines += ["## OKe bugs reported during the run (`oke feedback`)", ""] + (rows_fb or ["none"]) + [""]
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
    back when its server starts again (seen: a new run met the old runs' orchestrators and PM, both named as
    its own): stopping alone is not enough."""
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
    drop_session()
    log(args.run_dir, "stopped and deleted the %s herdr session" % SESSION)
    return 0


def cmd_all(args):
    if not os.path.exists(os.path.join(args.run_dir, "drill.json")):
        code = cmd_setup(args)
        if code:
            return code
        drop_session()  # a new run starts with no pane of an earlier one
    start_orchestrator(args.run_dir, "bypassPermissions")
    for n in [p.strip() for p in args.parts.split(",") if p.strip()]:
        args.n = n
        cmd_part(args)
    return cmd_verify(args)


def die(text):
    sys.stderr.write(text + "\n")
    return 2


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["setup", "start", "part", "verify", "stop", "all"])
    p.add_argument("n", nargs="?", help="the part, for `part`")
    p.add_argument("--run-dir", help="default: a new folder under the system temp")
    p.add_argument("--model", default="sonnet", help="every OKe role's model (default sonnet)")
    p.add_argument("--driver-model", default="sonnet", help="the driver's model (default sonnet)")
    p.add_argument("--parts", default="1,2,3,4")
    p.add_argument("--hours", type=float, default=3.0, help="a part's time limit")
    p.add_argument("--max-turns", type=int, default=400, help="a part's driver turn limit")
    args = p.parse_args(argv)
    if not shutil.which("herdr") or not shutil.which("claude") or not shutil.which("git"):
        return die("the drill needs herdr, claude and git on PATH")
    if not args.run_dir:
        if args.command not in ("setup", "all"):
            return die("--run-dir is needed")
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        import tempfile
        args.run_dir = os.path.join(tempfile.gettempdir(), "oke-drill", stamp)
    args.run_dir = os.path.abspath(args.run_dir)
    return {"setup": cmd_setup, "start": cmd_start, "part": cmd_part, "verify": cmd_verify, "stop": cmd_stop,
            "all": cmd_all}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
