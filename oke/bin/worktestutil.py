"""Test base for OKe's modules (work, held, watch, launch, hooks, board, runtime_bg): a temp OKE_HOME, a fake
claude and a fake herdr."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE_CLAUDE = os.path.join(HERE, "fake", "claude.py")
FAKE_HERDR = os.path.join(HERE, "fake", "herdr.py")
tempfile.tempdir = os.path.realpath(tempfile.gettempdir())

CLEARED = ("HERDR_ENV", "HERDR_PANE_ID", "OKE_HERDR", "FAKE_HERDR_DIR", "FAKE_CLAUDE_DIR", "OKE_RUNTIME",
           "OKE_CLAUDE", "OKE_WORK", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR")


def row(name, session, state="working", **extra):
    """One `claude agents --json` row."""
    r = {"name": name, "id": "id-" + session, "sessionId": session, "state": state, "cwd": "/w"}
    r.update(extra)
    return r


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
        shutil.rmtree(self.tmp, ignore_errors=True)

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

    def path(self, name):
        return os.path.join(self.tmp, name)

    def git(self, cwd, *args):
        subprocess.check_call(["git", "-c", "user.name=t", "-c", "user.email=t@t"] + list(args),
                              cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def git_repo(self, name):
        """A repository with one empty commit."""
        p = self.path(name)
        os.makedirs(p)
        self.git(p, "init", "-q")
        self.git(p, "commit", "-q", "--allow-empty", "-m", "init")
        return p

    def cli(self, *argv):
        """Run cli.main; the exit code is in self.code, the output in self.out and self.err."""
        import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.code = cli.main(list(argv))
        self.out, self.err = out.getvalue(), err.getvalue()
        return self.code
