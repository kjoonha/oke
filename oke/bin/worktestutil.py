"""Test base for OKe's modules (work, held, watch, launch, hooks, board, runtime_bg): a temp OKE_HOME, a fake
claude and a fake herdr."""
import atexit
import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE_CLAUDE = os.path.join(HERE, "fake", "claude.py")
FAKE_HERDR = os.path.join(HERE, "fake", "herdr.py")
FAKE_HC = os.path.join(HERE, "fake", "hc.py")
tempfile.tempdir = os.path.realpath(tempfile.gettempdir())

CLEARED = ("HERDR_ENV", "HERDR_PANE_ID", "OKE_HERDR", "FAKE_HERDR_DIR", "FAKE_CLAUDE_DIR", "OKE_RUNTIME",
           "OKE_CLAUDE", "OKE_WORK", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR", "HC_TERMINAL_ID",
           "HC_TERMINAL_SOCKET", "OKE_HC", "OKE_HERDR_APP", "FAKE_HC_DIR")


def row(name, session, state="working", **extra):
    """One `claude agents --json` row."""
    r = {"name": name, "id": "id-" + session, "sessionId": session, "state": state, "cwd": "/w"}
    r.update(extra)
    return r


_templates = {}  # key -> (folder, what its build returned)
_templates_root = None


def template(key, build):
    """(folder, result) of `build(folder)`, run once per test process. A test copies the folder, never works in it."""
    global _templates_root
    if key not in _templates:
        if _templates_root is None:
            _templates_root = tempfile.mkdtemp(prefix="oke-templates-")
            atexit.register(_remove_templates)
        folder = tempfile.mkdtemp(dir=_templates_root)
        _templates[key] = (folder, build(folder))
    return _templates[key]


def remove_tree(path):
    """Delete a test's folder. What a program still has open is left, and fails no test."""
    def writable(remove, path, _):
        try:
            os.chmod(path, stat.S_IWRITE)  # git's objects are read-only, which keeps Windows from removing them
            remove(path)
        except OSError:
            pass
    shutil.rmtree(path, onerror=writable)


def _remove_templates():
    remove_tree(_templates_root)


class WorkBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self._env = dict(os.environ)
        import watch
        self.addCleanup(setattr, watch, "ORCHESTRATE_WAIT", watch.ORCHESTRATE_WAIT)
        watch.ORCHESTRATE_WAIT = 0  # no test waits for a watch that never comes
        for k in CLEARED:
            os.environ.pop(k, None)
        os.environ["OKE_HOME"] = self.home
        self.addCleanup(self.restore)
        self.claude_dir = os.path.join(self.tmp, "fake-claude")
        self.herdr_dir = os.path.join(self.tmp, "fake-herdr")
        os.makedirs(self.claude_dir)
        os.makedirs(self.herdr_dir)
        os.environ["FAKE_CLAUDE_DIR"] = self.claude_dir
        os.environ["OKE_CLAUDE"] = json.dumps([sys.executable, FAKE_CLAUDE])
        self.fake_agents([])

    def restore(self):
        os.environ.clear()
        os.environ.update(self._env)
        remove_tree(self.tmp)

    def fake_agents(self, rows):
        """What `claude agents --json --all` answers."""
        with io.open(os.path.join(self.claude_dir, "scenario.json"), "w", encoding="utf-8") as f:
            json.dump({"agents": rows}, f)

    def fake_herdr(self, scenario):
        """Run as inside herdr; `scenario` maps an argv prefix to responses (fake/herdr.py)."""
        with io.open(os.path.join(self.herdr_dir, "scenario.json"), "w", encoding="utf-8") as f:
            json.dump(scenario, f)
        os.environ["FAKE_HERDR_DIR"] = self.herdr_dir
        os.environ["OKE_HERDR"] = json.dumps([sys.executable, FAKE_HERDR])
        os.environ["HERDR_ENV"] = "1"

    def herdr_agents(self, agents):
        self.fake_herdr({"agent list": [{"stdout": json.dumps({"id": "x", "result": {"agents": agents}})}]})

    def fake_app(self, terminals=None, **scenario):
        """Run as in tab t1 of herdr-app's space s1; `terminals` and `scenario`: fake/hc.py."""
        self.hc_dir = os.path.join(self.tmp, "fake-hc")
        os.makedirs(self.hc_dir, exist_ok=True)
        mine = {"t1": {"address": "t1", "state": "live", "cwd": "/w", "labels": {"herdr.space": "s1"}}}
        for name, data in (("terminals.json", dict(mine, **(terminals or {}))), ("scenario.json", scenario)):
            with io.open(os.path.join(self.hc_dir, name), "w", encoding="utf-8") as f:
                f.write(json.dumps(data))
        os.environ["FAKE_HC_DIR"] = self.hc_dir
        os.environ["OKE_HC"] = os.environ["OKE_HERDR_APP"] = json.dumps([sys.executable, FAKE_HC])
        os.environ["HC_TERMINAL_ID"] = "t1"

    def hc_terminals(self):
        with io.open(os.path.join(self.hc_dir, "terminals.json"), encoding="utf-8") as f:
            return json.load(f)

    def hc_calls(self, verb=None):
        path = os.path.join(self.hc_dir, "calls.log")
        if not os.path.exists(path):
            return []
        with io.open(path, encoding="utf-8") as f:
            return [c for c in map(json.loads, f) if verb in (None, c[0])]

    def path(self, name):
        return os.path.join(self.tmp, name)

    def git(self, cwd, *args):
        # no auto-maintenance: a commit starts a process of its own for it, and no test needs one. The copies of
        # prepared repositories need absolute worktree links and refs kept as files, whatever the user set
        settings = ("user.name=t", "user.email=t@t", "maintenance.auto=false", "gc.auto=0",
                    "worktree.useRelativePaths=false", "init.defaultRefFormat=files")
        subprocess.check_call(["git"] + [a for s in settings for a in ("-c", s)] + list(args),
                              cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def git_repo(self, name):
        """A repository with one empty commit."""
        def build(folder):
            self.git(folder, "init", "-q")
            self.git(folder, "commit", "-q", "--allow-empty", "-m", "init")
        p = self.path(name)
        shutil.copytree(template("repo", build)[0], p)
        return p

    def cli(self, *argv):
        """Run cli.main; the exit code is in self.code, the output in self.out and self.err."""
        import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.code = cli.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        return self.code
