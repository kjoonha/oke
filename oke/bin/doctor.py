"""`oke doctor`: whether what OKe needs is there. It reads, starts no session and changes nothing. Python 3.8 or later."""
import os
import re
import subprocess
import sys
import tempfile

import adopt
import config
import core
import launch
import runtime_app
import runtime_bg
import watch
import work

CLAUDE_MIN = (2, 1, 348)  # docs/guide.md says what needs it
CLAUDE_WAIT = 30  # seconds for `claude --version`


def _dots(version):
    return ".".join(str(n) for n in version)


def _claude():
    try:
        p = core.run_timed(core.claude_argv() + ["--version"], CLAUDE_WAIT, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=core.child_env())
        said = core.text_of(p.stdout)
    except (OSError, ValueError) as e:
        return "FAIL", "Claude Code cannot be run (%s)" % e, "see that `claude --version` works in a terminal"
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", said)
    if not m:
        return "FAIL", "Claude Code does not say its version", "see that `claude --version` works in a terminal"
    version = tuple(int(n) for n in m.groups())
    if version < CLAUDE_MIN:
        return "FAIL", "Claude Code %s is too old: OKe needs %s or later" % (_dots(version), _dots(CLAUDE_MIN)), "claude update"
    return "ok", "Claude Code %s (%s or later)" % (_dots(version), _dots(CLAUDE_MIN)), None


def _tools():
    python = "Python %s" % _dots(sys.version_info[:3])
    try:
        code, out, _ = core.git("--version")
    except OSError:
        code, out = 1, ""
    if code != 0:
        return "FAIL", "git cannot be run", "install git"
    return "ok", "%s, %s" % (python, out.strip()), None


def _superpowers(folder, repo):
    fix = "claude plugin install superpowers@claude-plugins-official"
    try:
        if not launch.superpowers_installed(folder):
            return "FAIL", "superpowers is not installed, or is switched off here", fix
        if repo and not launch.superpowers_installed(folder, fresh=True):
            return ("FAIL", "superpowers is on in this folder only: a session's new worktree has just the committed "
                    "settings", fix + "  (for your user)")
    except OSError:  # it asks git which repository an install is for
        return "note", "superpowers was not looked for: that needs git", None
    return "ok", "superpowers is installed", None


def _home():
    home = os.path.abspath(core.native_path(os.environ.get("OKE_HOME") or os.path.join(os.path.expanduser("~"), ".oke")))
    if not os.path.exists(home):  # core.oke_home() would make it
        above = os.path.dirname(home)
        while not os.path.exists(above) and os.path.dirname(above) != above:
            above = os.path.dirname(above)
        if os.access(above, os.W_OK):
            return "note", "%s is not there yet: OKe makes it when it is first used" % home, None
        return "FAIL", "%s cannot be made" % home, "let your user, and a sandboxed session, write in %s" % above
    try:
        home = core.oke_home()
        with tempfile.TemporaryFile(dir=home):
            pass
    except OSError as e:
        return ("FAIL", "%s cannot be written (%s)" % (os.environ.get("OKE_HOME") or "~/.oke", e),
                "let your user, and a sandboxed session, write there")
    return "ok", "%s can be written" % home, None


def _place(folder):
    """Where work sessions will run, as notes; and whether a background one can start in `folder`."""
    if os.environ.get("HERDR_ENV") == "1":
        return [("ok", "inside herdr: each session gets its own tab", None)]
    if runtime_app.here():
        return [("ok", "inside herdr-app: each session gets its own tab", None)]
    found = [("note", "no herdr here: sessions run in the background; open one with `claude attach <name>`", None)]
    if runtime_bg.trusted_by_claude(folder) is False:
        found.append(("FAIL", "Claude Code does not trust %s yet, and a background session cannot answer its question"
                      % folder, "run `claude` there, choose \"Yes, I trust this folder\", then `/exit`"))
    return found


def _records():
    try:
        data = work.load_work()
    except work.WorkError as e:
        return "FAIL", str(e), None
    if watch.watching(data):
        return "ok", "an orchestrator is watching", None
    return "note", "no orchestrator is watching", "type /oke:orchestrate in the session that should be it"


def checks(cwd=None):
    """[(level, what is so, how to put it right or None)]; level: ok, FAIL (OKe cannot work) or note."""
    cwd = os.path.abspath(cwd or os.getcwd())
    try:
        repo = launch.git_top(cwd)
    except OSError:  # no git: _tools says so
        repo = None
    folder = repo or cwd
    home = _home()
    found = [_claude(), _tools(), _superpowers(folder, repo), home]
    if home[0] == "ok":
        found += [("note", line, "docs/guide.md, Configuration, lists the settings") for line in config.problems()]
    found += _place(folder)
    inbound = adopt.inbound(cwd)
    if inbound not in (None, "accept"):
        found.append(("note", "crossSessionInbound is \"%s\": the orchestrator's messages to a session you adopt wait for "
                      "you, or are refused" % inbound, "set it to \"accept\" in ~/.claude/settings.json"))
    if home[0] == "ok":
        found.append(_records())
    return found


def text(found):
    return u"\n".join(u"%-4s  %s" % (level, said) + (u"\n      " + fix if fix else u"") for level, said, fix in found)
