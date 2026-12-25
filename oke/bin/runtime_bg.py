"""Background-session runtime: work sessions as `claude --bg` sessions, for a terminal
or host without herdr. The methods of runtime_herdr.HerdrRuntime it is asked for, and agent records
in herdr's shape, so launch.py does not know which runtime runs.

Place: before a start it is the folder the agent starts in; after it, the session's
short id (claude agents --json: "id"). Errors reuse HerdrError and its codes
(agent_not_found, herdr_unavailable) so the domain's handling stays one path.
"""
import io
import json
import os
import re
import subprocess
import time

from core import child_env, claude_argv, claude_config_dir, git, read_json, run_timed, text_of, timed_out
from runtime_herdr import HerdrError, checkout_of, git_worktree_add

CLAUDE_TIMEOUT = 120  # seconds
START_POLLS = 30      # seconds a new session gets to show up in `claude agents`
STALE_POLLS = 5
STARTED = re.compile(r"backgrounded\W+(\w+)")  # `claude --bg` names the short id of what it started
# bg state -> herdr agent_status. failed, stopped and unknown states count as gone.
STATUS = {"working": "working", "blocked": "blocked", "done": "idle"}


def status_of(row):
    """herdr's agent_status for a `claude agents` row, or None when it is gone. A live
    session's own `status` wins over `state`: a waiting session showed state working, and a
    turn that ended with a question showed state blocked, both with status idle at an
    empty prompt (seen live). Only a non-idle blocked session is at a dialog."""
    state = STATUS.get(row.get("state"))
    if state is None:
        return None
    if row.get("status") == "idle":
        return "idle"
    if state == "blocked":
        return "blocked"
    return {"busy": "working"}.get(row.get("status"), state)


def run_claude(args, cwd=None):
    try:
        p = run_timed(claude_argv() + list(args), CLAUDE_TIMEOUT, stdin=subprocess.DEVNULL, cwd=cwd,
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env())
    except (OSError, ValueError) as e:
        raise HerdrError("herdr_unavailable", "claude: %s" % e)
    if timed_out(p):
        raise HerdrError("herdr_unavailable", "claude %s did not answer in %d s"
                         % (" ".join(args[:1]), CLAUDE_TIMEOUT))
    out, err = text_of(p.stdout), text_of(p.stderr)
    if p.returncode != 0:
        line = (err.strip() or out.strip() or "exit %d" % p.returncode).splitlines()[0]
        raise HerdrError("claude_failed", line)
    return out


def claude_json_path():
    """Claude Code's own state file: ~/.claude.json, or .claude.json in $CLAUDE_CONFIG_DIR."""
    conf = os.environ.get("CLAUDE_CONFIG_DIR")
    return os.path.join(conf, ".claude.json") if conf else os.path.join(os.path.expanduser("~"), ".claude.json")


def repository_of(folder):
    """The nearest folder at or above `folder` with a .git folder (a worktree's .git is a file), or None."""
    here = os.path.abspath(folder)
    while not os.path.isdir(os.path.join(here, ".git")):
        up = os.path.dirname(here)
        if up == here:
            return None
        here = up
    return here


def trusted_by_claude(folder):
    """Has the user accepted Claude Code's trust dialog for `folder` or a folder above it, up to its repository
    (seen live: trust above a repository does not reach into it; the home folder itself does not count)? None when
    ~/.claude.json cannot be read."""
    data = read_json(claude_json_path(), None)
    if not isinstance(data, dict):
        return None
    projects = data.get("projects") if isinstance(data.get("projects"), dict) else {}

    def norm(p):
        p = os.path.normcase(os.path.abspath(p)).replace("\\", "/")
        return p.rstrip("/") or "/"
    trusted = set(norm(k) for k, v in projects.items() if isinstance(v, dict) and v.get("hasTrustDialogAccepted"))
    home, here, repo = norm(os.path.expanduser("~")), os.path.abspath(folder), repository_of(folder)
    while True:
        if norm(here) in trusted and norm(here) != home:
            return True
        up = os.path.dirname(here)
        if up == here or here == repo:  # a drive or filesystem root, or the repository's
            return False
        here = up


def remove_empty(folders):
    """Remove each of `folders` that is empty, in order (the deepest first); one that is not stays."""
    for folder in folders:
        try:
            os.rmdir(folder)
        except OSError:
            pass


def as_agent(a):
    """One `claude agents --json` row in herdr's agent shape."""
    return {"name": a.get("name"), "pane_id": a.get("id"),
            "agent_status": status_of(a) or "gone", "cwd": a.get("cwd"),
            "agent_session": {"value": a.get("sessionId")} if a.get("sessionId") else None}


def without_bypass(argv):
    """bypassPermissions -> dontAsk. `--bg` took bypass only with the user's disclaimer acceptance from
    user settings (seen live), and a bg session cannot answer a dialog anyway: dontAsk denies anything
    else instead of asking."""
    argv = list(argv)
    if "bypassPermissions" in argv:
        argv[argv.index("bypassPermissions")] = "dontAsk"
    return argv


class BgRuntime(object):
    name = "bg"
    settings = {"worktree": {"bgIsolation": "none"}}  # no worktree of its own: OKe already picked the folder

    def rows(self):
        data = json.loads(run_claude(["agents", "--json", "--all"]) or "[]")
        return data if isinstance(data, list) else []

    def agents(self):
        return [as_agent(a) for a in self.rows() if status_of(a)]

    def agent(self, name):
        for a in self.agents():
            if a.get("name") == name:
                return a
        raise HerdrError("agent_not_found", name)

    def start(self, name, place, argv, prompt, trusted, registered=lambda: None):
        """Start `claude --bg` in folder `place`. A bg session cannot answer a dialog:
        an untrusted folder fails here, and `trusted` is not asked."""
        # The prompt goes last, after `--`: --allowedTools takes every word after it (seen live) up to `--`, and a
        # prompt that starts with "-" is read as an option otherwise (seen live: the session started idle).
        argv = list(argv)
        if "--name" in argv:  # --bg is given the name below
            i = argv.index("--name")
            del argv[i:i + 2]
        argv, kept = ["--name", name] + without_bypass(argv), False
        if "--resume" in argv:
            sid = argv[argv.index("--resume") + 1]
            if any(r.get("sessionId") == sid for r in self.rows()):
                argv, kept = ["--resume", sid], True  # it kept its options; given any, claude starts a copy instead (seen live)
        try:
            said = STARTED.search(run_claude(["--bg"] + argv + ["--", prompt], cwd=place))
            registered()
            job = said.group(1) if said else None
            for n in range(START_POLLS):
                rows = self.rows()
                for row in rows:
                    # by its id too: a session that was adopted has another name in Claude Code
                    if (row.get("name") == name or job and row.get("id") == job) and status_of(row):
                        return as_agent(row)
                # a resumed one's row may still say how it ended before
                if n >= (STALE_POLLS if kept else 0) and job and any(
                        r.get("id") == job and r.get("state") == "failed" for r in rows):
                    raise HerdrError("agent_not_ready", self.failure(job))
                time.sleep(1)
            raise HerdrError("agent_not_ready", "%s did not show up in claude agents" % name)
        except HerdrError as e:
            if e.code in ("agent_not_ready", "claude_failed") and trusted_by_claude(place) is False:
                # the user's own folder (a repository) is theirs to trust: OKe answers no dialog for them. Named is
                # the repository: OKe removes the worktree of a failed start, and trust in the one covers the other
                folder = repository_of(place) or place
                said = "" if "not trusted" in e.message else e.message.replace(place, folder).rstrip(".") + ". "
                raise HerdrError(e.code, "%sClaude Code has not trusted %s yet, and a background session "
                                 "cannot answer its trust dialog. To trust it: in a terminal, `cd \"%s\"`, run "
                                 "`claude`, choose \"Yes, I trust this folder\", then `/exit`; then start it "
                                 "again" % (said, folder, folder))
            raise

    def failure(self, job):
        """Why background session `job` ended as it started; its row goes."""
        state = read_json(os.path.join(claude_config_dir(), "jobs", job, "state.json"), None)
        why = state.get("detail") if isinstance(state, dict) else None
        try:
            run_claude(["rm", job])
        except HerdrError:
            pass  # only a row in the user's list
        return "claude ended as it started: %s" % (why or "it left no reason")

    def attach(self, name):
        """A person attaches with `claude attach <name>`; a script cannot do it for them."""
        self.agent(name)  # running, or agent_not_found
        return "claude attach %s" % name

    def close(self, place):
        if os.path.isdir(place):
            return  # never started: nothing to close
        try:
            run_claude(["stop", place])
        except HerdrError as e:
            if e.code != "claude_failed":
                raise  # already stopped: rm still applies
        run_claude(["rm", place])

    def place_for_session(self, session):
        """A work session's background session runs in its folder (`session`: {"name", "cwd", "git"})."""
        return session["cwd"]

    def worktree_create(self, repo, branch, label, start=None):
        """A worktree inside the repository: a folder in a trusted folder is trusted,
        so `claude --bg` starts there (measured). A new branch starts at `start` (else HEAD); a worktree already
        there on `branch` (a released session's) is reused, as in herdr."""
        there = checkout_of(repo, branch)
        if there:
            return {"id": there, "path": there, "place": there, "made_dirs": []}
        path = os.path.join(repo, ".claude", "worktrees", "oke-" + label)
        # git makes the folders above the worktree too: the ones that were not there go again with a failed start
        parents = os.path.dirname(path), os.path.dirname(os.path.dirname(path))
        made_dirs = [d for d in parents if not os.path.isdir(d)]
        try:
            git_worktree_add(repo, path, branch, start)  # one way to make a worktree, herdr's too
        except HerdrError:
            remove_empty(made_dirs)
            raise
        # main's `git status` must not list the worktree: it is not the user's change
        code, exclude, err = git("-C", repo, "rev-parse", "--git-path", "info/exclude")
        if code != 0:
            raise HerdrError("worktree_failed", err.strip())
        exclude = os.path.join(repo, exclude.strip())
        line = "/.claude/worktrees/"
        try:
            with io.open(exclude, encoding="utf-8") as f:
                known = line in f.read().split()
        except (IOError, OSError):
            known = False
        if not known:
            if not os.path.isdir(os.path.dirname(exclude)):
                os.makedirs(os.path.dirname(exclude))
            with io.open(exclude, "a", encoding="utf-8", newline="\n") as f:
                f.write(u"\n%s\n" % line)
        return {"id": path, "path": path, "place": path, "made_dirs": made_dirs}

    def worktree_places(self, repo, path, own=()):
        return []  # no tabs or workspaces: the folder is all there is
