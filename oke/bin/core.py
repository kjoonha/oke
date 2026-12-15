"""OKe's core: what basic mode (the hooks, `oke be`, the learning) needs and team mode shares. Paths and
config, state.json and its locks, the wikis' folders and snapshot, the feedback log and timed commands.
It imports nothing of team mode, so a hook or a basic-mode command never loads it (see oke.py)."""
import errno
import io
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import sys
import time

import wiki
import files
from files import write_text_atomic

RUNTIME_NAMES = ("herdr", "bg")  # team mode's runtimes, by the name state.json keeps


EMPTY_STATE = {"orchestrator": {}, "pms": {}, "jobs": {}}
# more top-level keys state.json keeps when it has them:
# "closing": job PMs that closed their own job, closed once their turn ended; "cleans": `job clean`s and
# "archives": `job archive`s, that wait for a job PM to be gone
KEPT_KEYS = ("closing", "cleans", "archives")


CURRENT_COMMAND = []  # the running command's first words, for the feedback log (set by main)


def fail(message):
    sys.stderr.write(message + "\n")
    if CURRENT_COMMAND:
        log_feedback("cli", "%s: %s" % (CURRENT_COMMAND[0], message))
    return 1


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
        # minutes a PM (with its workers and reviewers), or a job's worker and reviewer, may do nothing while
        # they owe an answer before OKe tells the one above (the orchestrator, the PM)
        "watch_minutes": 10,
        "allowed_models": [],  # the models an assignment's `model:` may pick; empty: any
        # `learn`, basic mode's learning: learn.LEARN_DEFAULTS, which learn.settings lays it over
    }
    user = read_json(os.path.join(home, "config.json"), {})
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
    text = read_text(path, None)
    return None if text is None else parse_header(text)


def parse_header(text):
    """The `key: value` lines of `text` above its first `---` (a `seq` as a number), or None when it has none."""
    header = {}
    for line in text.splitlines():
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
    # fsync: a crash must not leave state.json empty
    write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + u"\n", fsync=True)


def read_text(path, default=""):
    """A text file's text (a BOM from a Windows editor dropped), or `default` when it cannot be read."""
    try:
        return files.read_text(path)
    except (IOError, OSError, ValueError):  # ValueError: UnicodeDecodeError
        return default


def read_json(path, default):
    """A JSON file's value (a BOM is fine), or `default` when it is missing or not JSON."""
    text = read_text(path, None)
    if text is None:
        return default
    try:
        return json.loads(text)
    except ValueError:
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
        text = files.read_text(path)  # tried again while a writer swaps it in (Windows)
    except (IOError, OSError) as e:
        raise StateError("cannot read state.json right now: %s" % e)
    except ValueError:
        text = ""  # no UTF-8: unreadable, as text that is no JSON is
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
    if loaded.get("runtime") in RUNTIME_NAMES:
        state["runtime"] = loaded["runtime"]
    for key in KEPT_KEYS:
        if key in loaded:
            state[key] = loaded[key]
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


def holds(name):
    """True when this process holds lock `name`."""
    return lock_path(name) in _lock_fds


def wait_lock(name, timeout):
    """try_lock `name` until it is taken or `timeout` seconds passed: True when taken."""
    deadline = time.time() + timeout
    while not try_lock(name):
        if time.time() > deadline:
            return False
        time.sleep(0.05)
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
    mods' ticks, spawn and the orchestrator all write them now."""

    def __init__(self, name="records", timeout=30):
        self.name, self.timeout = name, timeout

    def __enter__(self):
        if not wait_lock(self.name, self.timeout):
            raise StateError("lock %s is held by another OKe process" % self.name)

    def __exit__(self, *exc):
        unlock(self.name)


def slug(text, limit=24):
    s = re.sub(r"[^a-z0-9-]", "-", text.lower())
    s = re.sub(r"-+", "-", s).strip("-")
    if not s or not s[0].isalpha():
        s = "x" + s
    return s[:limit].rstrip("-")


def plugin_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def claude_config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def user_json(path):
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


ICON_SETS = ("emoji", "nerd", "plain")


# bytes of feedback.jsonl the repeat check reads, not the whole log: 50 entries of the longest text (500
# characters, at most 4 bytes each in UTF-8) with their other fields fit
FEEDBACK_TAIL = 128 * 1024
FEEDBACK_REPEAT = 600  # seconds: the same line of the same kind within this is counted once


def log_crash(where, e):
    """A failure OKe goes on without (a hook, an optional part of a screen), kept as OKe feedback so it is
    seen and fixed, never silent. Never raises."""
    return log_feedback("cli", "%s failed: %s: %s" % (where, type(e).__name__, e))


def feedback_path():
    return os.path.join(oke_home(), "feedback.jsonl")


def read_feedback(tail=None):
    """The entries of ~/.oke/feedback.jsonl, oldest first (a torn or hand-edited line is skipped). `tail`: read
    only the file's last `tail` bytes, for a caller that wants the newest entries of a log that only grows."""
    entries = []
    try:
        with io.open(feedback_path(), "rb") as f:
            if tail is not None:
                f.seek(0, os.SEEK_END)
                start = max(0, f.tell() - tail)
                f.seek(start)
                if start:
                    f.readline()  # most likely the end of a line cut in two: not an entry
            for line in f:
                try:
                    e = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(e, dict):
                    entries.append(e)
    except (IOError, OSError):
        pass
    return entries


def log_feedback(kind, text, who=None, job=None):
    """One line of OKe feedback (a problem or wish about OKe itself) into ~/.oke/feedback.jsonl, local only.
    The same kind and text within FEEDBACK_REPEAT is skipped. Never raises: a log must not stop the work."""
    text = " ".join(str(text or "").split())[:500]
    if not text:
        return False
    try:
        path = feedback_path()
        now = time.time()
        for old in read_feedback(FEEDBACK_TAIL)[-50:]:
            if old.get("kind") == kind and old.get("text") == text \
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
    """`path` normalized with its links resolved, as git resolves a checkout's top (on Windows, realpath
    also makes 8.3 short names such as KNOWLE~1 long)."""
    return normalize_path(os.path.realpath(os.path.abspath(native_path(path))))


def memory_snapshot(pm, soul=False, orchestrator=False, cwd=None, rules=True):
    """The wikis' snapshot a session of PM `pm`'s (its own with `soul`, else a worker's or
    reviewer's) gets in its assignment; `pm` None: the shared wiki only, and for the `orchestrator`
    every PM's soul line and page index as well. `cwd`: where the session works (memory.md's facts
    learned in that repository come first)."""
    pms = [(n, pm_wiki_path(n)) for n in sorted(load_state()["pms"])] if orchestrator else None
    return wiki.snapshot(shared_wiki(), wiki_dir(pm) if pm else None, pm, soul, pms=pms, cwd=cwd, rules=rules)


def rules_block(pm):
    """PM `pm`'s and the shared wiki's rules, as a session's start text ends with them."""
    return wiki.rules_block(shared_wiki(), wiki_dir(pm) if pm else None)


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
    write_text_atomic(path, u"\n".join(lines).rstrip(u"\n") + u"\n")
    return path


ORCH_NAME = "oke-orch"


def all_keys(state):
    """Every PM name: those that exist, and those a job still names."""
    return sorted(set(state["pms"]) | set(j.get("pm") for j in state["jobs"].values() if j.get("pm")))


def records(state):
    """Every recorded OKe agent as (role, name, key, record): the orchestrator, and each job's PM session
    (role "pm", name the job's name, key the job's role: `jobs[job]["session"]`)."""
    out = [("orchestrator", "orchestrator", None, state["orchestrator"])]
    for job in sorted(state["jobs"]):
        info = state["jobs"][job]
        rec = info.get("session") if isinstance(info, dict) else None
        if isinstance(rec, dict) and rec.get("agent"):
            out.append(("pm", job, info.get("pm"), rec))
    return out


def stdin_text():
    """What a caller piped in (`-`), read as UTF-8 whatever the console's code page is."""
    data = getattr(sys.stdin, "buffer", sys.stdin).read()
    return data.decode("utf-8-sig", "replace") if isinstance(data, bytes) else data


GIT_TIMEOUT = 300  # seconds for one git command OKe runs itself


TIMED_OUT = 124  # the exit code OKe gives a command it stopped at its time limit


def find_claude(name="claude"):
    """The program to start for `name`: a full path, or `name` when not found. An npm
    install on Windows is only claude.cmd, which Popen finds by full path only and runs
    through cmd.exe (which re-parses & % ^ | in arguments and survives a kill): start the
    claude.exe the shim names instead."""
    found = shutil.which(name)
    if not found or not found.lower().endswith(".cmd"):
        return found or name
    try:
        with io.open(found, encoding="utf-8", errors="replace") as f:
            m = re.search(r'"%dp0%\\([^"]*claude\.exe)"', f.read(), re.I)
    except (IOError, OSError):
        m = None
    # the shim writes Windows separators: split on them, so the path holds on any system
    exe = os.path.join(os.path.dirname(found), *m.group(1).split("\\")) if m else None
    return exe if exe and os.path.isfile(exe) else found


def claude_argv():
    """The claude to start: OKE_CLAUDE (a JSON list, or one program; tests point it at a fake), else `claude`,
    found by find_claude."""
    value = os.environ.get("OKE_CLAUDE") or "claude"
    if value.lstrip().startswith("["):
        return [str(x) for x in json.loads(value)]
    return [find_claude(value)]


def child_env():
    """The caller's environment without the variables that make claude think it runs
    nested inside the caller's session (or inside the caller's host)."""
    # the user's own settings (provider, login, shell) stay; the rest of the prefix goes
    keep = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH",
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS")
    keep_prefix = ("CLAUDE_CODE_USE_", "CLAUDE_CODE_SKIP_", "CLAUDE_CODE_DISABLE_")
    return dict((k, v) for k, v in os.environ.items()
                if k not in ("OKE_FOLDER", "OKE_ROLE") and (k in keep or k.startswith(keep_prefix)
                                          or not k.startswith(("CLAUDECODE", "CLAUDE_CODE_", "AI_AGENT"))))


def run_timed(argv, timeout=GIT_TIMEOUT, input=None, **kw):
    """subprocess.run with a time limit: a command still running then is killed with everything it
    started and gets exit TIMED_OUT and `timed_out` True (a command's own exit 124 is no timeout), with what it
    printed so far, left as the command printed it for callers that parse it. Output goes through temporary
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
        stopped = False
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p)
            code, stopped = TIMED_OUT, True
        out = {}
        for name in ("stdout", "stderr"):
            if name in files:
                files[name].seek(0)
                out[name] = files[name].read()
        done = subprocess.CompletedProcess(argv, code, out.get("stdout"), out.get("stderr"))
        done.timed_out = stopped
        return done
    finally:
        for f in files.values():
            f.close()


def timed_out(p):
    """Was the command of run_timed's result `p` stopped at its time limit?"""
    return bool(getattr(p, "timed_out", False))


def text_of(data):
    """A child's output as text, with Unix line ends."""
    return data.decode("utf-8", "replace").replace("\r\n", "\n")


def git(*args, **kw):
    """(exit code, stdout, stderr) of `git <args>`, stopped after GIT_TIMEOUT: a git that hangs (a
    credential prompt, a lock) must not freeze OKe. One that was stopped says so in its stderr."""
    timeout = kw.pop("timeout", GIT_TIMEOUT)
    p = run_timed(["git"] + list(args), timeout, stdin=subprocess.DEVNULL,
                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    err = text_of(p.stderr)
    if timed_out(p):
        err = (err.rstrip() + "\n" if err.strip() else "") + "git %s did not answer in %d s: OKe stopped it" % (
            " ".join(args[:2]), timeout)
    return p.returncode, text_of(p.stdout), err


def call_timed(argv, timeout=GIT_TIMEOUT, **kw):
    """subprocess.call with a time limit: TIMED_OUT when it ran over (it is killed)."""
    try:
        return subprocess.call(argv, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return TIMED_OUT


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


# ---------------------------------------------------------------- basic mode's command line

def main_basic(argv):
    """`oke <hook|be|learn|learned|forget|undo|why|recall|rules> ...` with core and basic mode alone (oke.py sends
    them here)."""
    import argparse
    import basic
    parser = argparse.ArgumentParser(prog="oke")
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    basic.add_parser(sub)
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    cmd = " ".join(["oke"] + [a for a in argv if not a.startswith("-")][:2])
    CURRENT_COMMAND[:] = [cmd]
    try:
        return args.func(args)
    except StateError as e:
        return fail(str(e))
    except Exception as e:  # noqa: BLE001 - logged as OKe feedback, then raised as before
        log_feedback("cli", "%s crashed: %s: %s" % (cmd, type(e).__name__, e))
        raise
