"""OKe's core: what the commands share. Paths and config, locks and timed commands."""
import errno
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import files
from files import write_text_atomic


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
        os.makedirs(home, 0o700)  # owner-only: what OKe keeps is the user's
    return home


def load_config():
    """OKe's defaults with ~/.oke/config.json laid over them."""
    config = {
        "ask_wait_seconds": 300,  # how long a work session's popup is held for the orchestrator (300 at most)
        "permission_mode": None,  # claude --permission-mode of a work session; None: claude's own default
        "band_size": "medium",  # how much of the screen the board band takes
        "band_mascot": "cat",  # who the band shows: board.MASCOTS
        "theme": "default",  # the colors of the board and the band's line: board.THEMES
        "diff_tool": "board",  # what shows a session's diff: diff.TOOLS, or a list with {base} and {commit}
    }
    user = read_json(os.path.join(oke_home(), "config.json"), {})
    if isinstance(user, dict):
        config.update(user)
    return config


def write_json_atomic(path, obj):
    # fsync: a crash must not leave the file empty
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


class LockError(Exception):
    pass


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
        raise LockError("cannot lock %s (%s): OKE_HOME needs a file system with locks "
                        "(an NFS home without lockd fails here)" % (path, e))
    _lock_fds[path] = fd
    return True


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
    """Hold lock `name` around a read-modify-write of a state file (work.json: `locked("work")`)."""

    def __init__(self, name, timeout=30):
        self.name, self.timeout = name, timeout

    def __enter__(self):
        if not wait_lock(self.name, self.timeout):
            raise LockError("lock %s is held by another OKe process" % self.name)

    def __exit__(self, *exc):
        unlock(self.name)


def plugin_root():
    """The folder holding .claude-plugin/plugin.json: the one above bin/."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def claude_config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def user_json(path):
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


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
    # what Claude Code gives the processes it starts (a hook, a monitor) about itself and its plugin
    drop = ("CLAUDE_PID", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_ENV_FILE")
    return dict((k, v) for k, v in os.environ.items()
                if k not in drop and (k in keep or k.startswith(keep_prefix)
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


def text_of(data, fallback=None):
    """A child's output as text, with Unix line ends. Line by line: UTF-8, else (cmd.exe's own messages on Windows)
    the console's code page, else UTF-8 with replacement characters."""
    enc = []

    def line(b):
        try:
            return b.decode("utf-8")
        except UnicodeDecodeError:
            if not enc:
                enc.append(fallback or (_console_encoding() if os.name == "nt" else None))
            try:
                return b.decode(enc[0]) if enc[0] else b.decode("utf-8", "replace")
            except (UnicodeDecodeError, LookupError):
                return b.decode("utf-8", "replace")
    return u"\n".join(line(b) for b in data.split(b"\n")).replace("\r\n", "\n")


def _console_encoding():
    try:
        import ctypes
        cp = ctypes.windll.kernel32.GetConsoleOutputCP() or ctypes.windll.kernel32.GetOEMCP()
        return "cp%d" % cp
    except (AttributeError, OSError):
        import locale
        return locale.getpreferredencoding(False)


def managed_settings_path():
    """Where an administrator's managed settings file is (Claude Code's own places)."""
    if os.name == "nt":
        return os.path.join(os.environ.get("ProgramFiles") or r"C:\Program Files", "ClaudeCode",
                            "managed-settings.json")
    if sys.platform == "darwin":
        return "/Library/Application Support/ClaudeCode/managed-settings.json"
    return "/etc/claude-code/managed-settings.json"


def pid_alive(pid):
    """Whether process `pid` still runs (a process that cannot be asked counts as running)."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it runs, as another user
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # EPERM: it runs, as another user
    return True


def c_locale(env=None):
    """`env` (else this process's) with the C locale for messages: what OKe reads of a command's output must not
    depend on the user's language."""
    out = dict(os.environ if env is None else env)
    out.update(LC_ALL="C", LANGUAGE="C")
    return out


def git(*args, **kw):
    """(exit code, stdout, stderr) of `git <args>`, stopped after GIT_TIMEOUT: a git that hangs (a
    credential prompt, a lock) must not freeze OKe. One that was stopped says so in its stderr."""
    timeout = kw.pop("timeout", GIT_TIMEOUT)
    kw["env"] = c_locale(kw.get("env"))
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
