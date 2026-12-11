"""OKe's core: what basic mode (the hooks, `oke be`, the learning) needs and team mode shares. Paths and
config, state.json and its locks, the wikis' folders and snapshot, the feedback log and timed commands.
It imports nothing of team mode, so a hook or a basic-mode command never loads it (see oke.py)."""
import errno
import io
import json
import os
import re
import signal
import subprocess
import tempfile
import sys
import time

import wiki
from files import replace_file, write_private, write_text_atomic  # noqa: F401 (basic and learn: oke.replace_file)

RUNTIME_NAMES = ("herdr", "bg")  # team mode's runtimes, by the name state.json keeps


# state.json of an OKe before 2026-12-04: a plan that waited for approval
OLD_PHASES = {"awaiting_approval": "planning"}


EMPTY_STATE = {"orchestrator": {}, "pms": {}, "jobs": {}}
# more top-level keys state.json keeps when it has them: which layout of sessions it was written for, and
# what that layout's move left to do
# MIGRATION job-pms (delete once the user confirms the move at work): "layout", "layout_tried", "migrated_tells".
# "closing": job PMs that closed their own job, closed a minute later; "cleans": `job clean`s that wait for them
KEPT_KEYS = ("layout", "layout_tried", "migrated_tells", "closing", "cleans")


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
    # fsync: a crash must not leave state.json empty
    write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + u"\n", fsync=True)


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
        # a new home starts in the layout of one PM session per job: nothing of an older one to move
        state["layout"] = 2  # MIGRATION job-pms (delete once the user confirms the move at work)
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
        state["layout"] = 2  # MIGRATION job-pms: no record of an older layout is left to move
        return state
    for key in EMPTY_STATE:
        if isinstance(loaded.get(key), dict):
            state[key] = loaded[key]
    for job in state["jobs"].values():
        if isinstance(job, dict) and job.get("phase") in OLD_PHASES:
            job["phase"] = OLD_PHASES[job["phase"]]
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
        deadline = time.time() + self.timeout
        while not try_lock(self.name):
            if time.time() > deadline:
                raise StateError("lock %s is held by another OKe process" % self.name)
            time.sleep(0.05)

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


def memory_snapshot(pm, soul=False, orchestrator=False):
    """The wikis' snapshot a session of PM `pm`'s (its own with `soul`, else a worker's or
    reviewer's) gets in its assignment; `pm` None: the shared wiki only, and for the `orchestrator`
    every PM's soul line and page index as well."""
    pms = [(n, pm_wiki_path(n)) for n in sorted(load_state()["pms"])] if orchestrator else None
    return wiki.snapshot(shared_wiki(), wiki_dir(pm) if pm else None, pm, soul, pms=pms)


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

BASIC_COMMANDS = ("hook", "be", "learn", "learned", "forget", "undo", "why")


def main_basic(argv):
    """`oke <hook|be|learn|learned|forget|undo|why> ...` with core and basic mode alone (oke.py sends them here)."""
    import argparse
    import basic
    parser = argparse.ArgumentParser(prog="oke")
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    basic.add_parser(sub, sys.modules[__name__])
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
