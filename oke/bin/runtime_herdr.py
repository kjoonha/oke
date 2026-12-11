"""herdr runtime: the only place OKe runs the herdr CLI.

The domain (oke.py) reaches herdr through HerdrRuntime's methods; the plain functions
below are the plumbing they share. Agent records keep herdr's shape: name, pane_id,
agent_status, agent_session, terminal_id.
"""
import glob
import json
import hashlib
import io
import os
import shutil
import stat
import subprocess
import time

from files import replace_file, write_private, write_text_atomic  # noqa: F401 (callers import them from here too)

REQUIRED_COMMANDS = ("agent start", "agent prompt", "agent wait", "agent read",
                     "agent send-keys", "pane split", "tab create")


class HerdrError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, "%s: %s" % (code, message))
        self.code = code
        self.message = message


def herdr_argv():
    value = os.environ.get("OKE_HERDR", "herdr")
    if value.lstrip().startswith("["):
        return json.loads(value)
    return value.split()


HERDR_TIMEOUT = 180  # seconds; longer than any --timeout OKe passes (agent start: 90 s)


def run_herdr(args):
    """Return (exit code, stdout, stderr). Raises HerdrError when herdr cannot run
    or hangs: a hung herdr must not freeze a wait or hold a lock forever."""
    try:
        p = subprocess.Popen(herdr_argv() + list(args), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, ValueError) as e:
        raise HerdrError("herdr_unavailable", str(e))
    try:
        out, err = p.communicate(timeout=HERDR_TIMEOUT)
    except subprocess.TimeoutExpired:
        p.kill()
        try:
            p.communicate(timeout=5)  # a child that inherited the pipes may keep them open
        except subprocess.TimeoutExpired:
            pass
        raise HerdrError("herdr_unavailable", "herdr %s did not answer in %d s"
                         % (" ".join(args[:2]), HERDR_TIMEOUT))
    return (p.returncode,
            out.decode("utf-8", "replace").replace("\r\n", "\n"),
            err.decode("utf-8", "replace").replace("\r\n", "\n"))


def parse_json(text):
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def raise_herdr_error(code, out, err):
    """herdr prints error JSON on stderr; anything else means herdr itself is unreachable."""
    for text in (err, out):
        data = parse_json(text)
        if data and isinstance(data.get("error"), dict):
            raise HerdrError(data["error"].get("code", "unknown"), data["error"].get("message", ""))
    lines = (err.strip() or out.strip() or "no output (exit %d)" % code).splitlines()
    raise HerdrError("herdr_unavailable", lines[0])


def herdr(*args):
    code, out, err = run_herdr(args)
    data = parse_json(out)
    if data is None or "error" in data:
        raise_herdr_error(code, out, err)
    return data.get("result", {})


def herdr_text(*args):
    code, out, err = run_herdr(args)
    if code != 0:
        raise_herdr_error(code, out, err)
    return out


def missing_commands():
    missing = []
    for command in REQUIRED_COMMANDS:
        code, _, _ = run_herdr(command.split() + ["--help"])
        if code != 0:
            missing.append(command)
    return missing



TRUST_MARKER = "trust this folder"
DIALOG_TRIES = 5
DIALOG_POLL = 1.0
PROMPT_TRIES = 3  # looks for the first prompt on screen, typing it again after each miss but the last
PROMPT_POLL = 3.0  # seconds claude gets to finish starting before the next look
START_TIMEOUT_MS = 90000
READY_TIMEOUT_MS = 60000  # how long a started claude may stay busy before its first prompt is typed anyway
FIRST_TURN_WAIT = 60.0  # seconds a new session gets to record its first prompt: under the 120 s a shell call has
FIRST_TURN_POLL = 1.0
FIRST_TURN_ENTER = 10.0  # seconds between Enters for a typed prompt that is not taken (its Enter lost: seen live)


def session_of(agent):
    session = agent.get("agent_session")
    return session.get("value") if isinstance(session, dict) else None


def list_agents():
    return herdr("agent", "list").get("agents", [])


class DialogError(Exception):
    """The new agent stopped at a dialog OKe may not answer. The message is the screen."""


def start_agent(agent, pane, claude_args, prompt, trusted, registered=lambda: None):
    """Start claude in `pane`, answer the trust dialog only when `trusted()` allows it,
    send the first prompt and make sure the first turn started. `registered` runs once
    herdr knows the name. Returns herdr's agent info."""
    try:
        # herdr's 30 s default was too short live for a claude resuming a long session
        herdr("agent", "start", agent, "--kind", "claude", "--pane", pane, "--timeout", str(START_TIMEOUT_MS),
              "--", *claude_args)
    except HerdrError as e:
        # herdr says agent_not_ready at a dialog, or only timeout when claude sat at the trust dialog of a
        # new worktree the whole time (seen live): look at the screen either way
        if e.code not in ("agent_not_ready", "timeout") or (e.code == "timeout" and not at_trust_dialog(agent)):
            raise
        registered()  # herdr keeps the name even though the agent is not ready
        answer_startup_dialogs(agent, trusted)
    registered()

    # Seen live: a prompt typed while claude was still busy starting (herdr: working) sat queued in the input,
    # the caller went on, and a SendMessage sent then was the session's first turn, the prompt only after it.
    # Type it once claude is done starting (herdr answers at once when it is).
    try:
        herdr("agent", "wait", agent, "--until", "idle", "--until", "done", "--until", "blocked",
              "--timeout", str(READY_TIMEOUT_MS))
    except HerdrError as e:
        if e.code != "timeout":
            raise

    # a resumed session shows its earlier prompts: only a new copy counts as this one
    shown = prompt_count(agent, prompt) or 0

    # Wait until the first turn starts: for a few seconds after a prompt herdr still
    # says idle, and a prompt typed then is lost.
    try:
        herdr("agent", "prompt", agent, prompt,
              "--wait", "--until", "working", "--until", "blocked", "--timeout", "20000")
    except HerdrError as e:
        if e.code not in ("agent_prompt_stalled", "timeout"):
            raise
    info = herdr("agent", "get", agent).get("agent", {})
    if info.get("agent_status") in ("idle", "done"):
        # Seen live: the prompt text sat in the input box with its Enter lost.
        # Enter on an empty input does nothing, so one more is safe.
        herdr("agent", "send-keys", agent, "enter")
        try:
            herdr("agent", "wait", agent, "--until", "working", "--until", "blocked", "--timeout", "20000")
        except HerdrError as e:
            if e.code != "timeout":
                raise
        info = herdr("agent", "get", agent).get("agent", {})
    # Seen live: a prompt typed while claude was still starting vanished, while herdr
    # already said working (the startup itself), so the session never had a first turn.
    # Give claude time to finish starting, then type it again.
    for attempt in range(PROMPT_TRIES):
        if prompt_seen(agent, prompt, shown):
            break
        time.sleep(PROMPT_POLL)
        if attempt == PROMPT_TRIES - 1 or prompt_seen(agent, prompt, shown):
            break  # it showed up late, or the last look: OKe's watch reports a child that never started
        info = herdr("agent", "get", agent).get("agent", {})
        if info.get("agent_status") not in ("idle", "done"):
            continue  # still starting, or at a dialog: herdr refuses a prompt now; look again
        try:
            herdr("agent", "prompt", agent, prompt,
                  "--wait", "--until", "working", "--until", "blocked", "--timeout", "20000")
        except HerdrError as e:
            if e.code not in ("agent_prompt_stalled", "timeout", "agent_not_idle", "agent_blocked"):
                raise
        info = herdr("agent", "get", agent).get("agent", {})
    return info


def transcript_of(session):
    """The transcript file of Claude session `session` (any project folder), or None."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    found = glob.glob(os.path.join(base, "projects", "*", "%s.jsonl" % session))
    return found[0] if found else None


def first_turn_taken(session, start):
    """Whether session `session`'s transcript holds a user message that starts with `start`: the prompt is
    taken, no longer only typed. On screen a prompt typed while claude still starts reads the same, queued
    (seen live), and a message sent meanwhile went before it."""
    path = transcript_of(session)
    if not path:
        return False
    try:
        with io.open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"user"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("type") != "user":
                    continue
                content = (rec.get("message") or {}).get("content")
                texts = [content] if isinstance(content, str) else [
                    c.get("text") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
                if any(isinstance(t, str) and t.lstrip().startswith(start) for t in texts):
                    return True
    except (IOError, OSError):
        return False
    return False


def wait_first_turn(session, start, wait=None, agent=None):
    """Wait until session `session` took its first prompt (first_turn_taken), at most FIRST_TURN_WAIT
    seconds. Every FIRST_TURN_ENTER seconds that `agent` sits idle meanwhile, press Enter: seen live, the typed
    prompt stayed in the input with its Enter lost (Enter on an empty input does nothing). Returns whether it
    took it."""
    now = time.time()
    deadline = now + (FIRST_TURN_WAIT if wait is None else wait)
    enter_at = now + FIRST_TURN_ENTER
    while True:
        if first_turn_taken(session, start):
            return True
        if time.time() >= deadline:
            return False
        if agent and time.time() >= enter_at:
            enter_at = time.time() + FIRST_TURN_ENTER
            try:
                if herdr("agent", "get", agent).get("agent", {}).get("agent_status") in ("idle", "done"):
                    herdr("agent", "send-keys", agent, "enter")
            except HerdrError:
                pass  # the session runs: only its first turn is late
        time.sleep(FIRST_TURN_POLL)


def prompt_count(agent, prompt):
    """How often the start of `prompt` is on the agent's screen (typed or taken), or None
    when the screen cannot be read."""
    try:
        screen = herdr_text("agent", "read", agent, "--source", "recent-unwrapped", "--lines", "400")
    except HerdrError:
        return None
    return "".join(screen.split()).count("".join(prompt.split())[:40])


def prompt_seen(agent, prompt, shown=0):
    """Whether the screen shows `prompt` more often than the `shown` copies it had before
    it was typed. Unsure (the read failed) counts as seen: a second copy of the prompt is
    worse than a retry missed."""
    count = prompt_count(agent, prompt)
    return count is None or count > shown


def at_trust_dialog(agent):
    """Whether the agent's screen shows the folder-trust dialog (False when it cannot be read)."""
    try:
        return TRUST_MARKER in herdr_text("agent", "read", agent, "--source", "visible", "--lines", "40").lower()
    except HerdrError:
        return False


def startup_keys(screen, trusted):
    """Keys for a startup screen OKe may answer, or None."""
    if TRUST_MARKER in screen.lower() and trusted():
        return ["down", "enter"]  # claude preselects "No, exit"
    return None


def answer_startup_dialogs(agent, trusted):
    """Answer the trust dialog when `trusted()` allows it. Anything else is the user's
    call: DialogError with the screen."""
    for _ in range(3):
        # The dialog can still be drawing when herdr reports the agent blocked.
        for _ in range(DIALOG_TRIES):
            screen = herdr_text("agent", "read", agent, "--source", "visible", "--lines", "40")
            keys = startup_keys(screen, trusted)
            if keys:
                break
            time.sleep(DIALOG_POLL)
        if not keys:
            raise DialogError(screen)
        herdr("agent", "send-keys", agent, *keys)
        try:
            herdr("agent", "wait", agent, "--until", "idle", "--timeout", "30000")
            return
        except HerdrError as e:
            if e.code != "timeout":
                raise  # still blocked: the next screen is another dialog
    raise DialogError(screen)


def terminal_of(pane):
    """herdr's id of the terminal in `pane`; unlike the pane id it is never reused."""
    try:
        return herdr("pane", "get", pane).get("pane", {}).get("terminal_id")
    except HerdrError:
        return None


def pane_exists(pane):
    try:
        herdr("pane", "get", pane)
        return True
    except HerdrError as e:
        if e.code == "herdr_unavailable":
            raise
        return False


WORKTREES_ROOT = os.path.join(os.path.expanduser("~"), ".herdr", "worktrees")


CLOSE_WAIT = 10.0  # seconds a closed tab's processes get to leave the worktree folder
REMOVE_TRIES = 20  # git worktree remove, again while Windows still locks the folder (a closed tab's processes take seconds to go: seen live)
REMOVE_POLL = 0.5


def norm_path(p):
    """A path to compare: herdr may answer with a long-path prefix, git with forward
    slashes, and either may name a symlinked folder by its target."""
    def bare(q):
        return q[4:] if q.startswith("\\\\?\\") else q
    p = bare(os.path.realpath(bare(p)))
    return os.path.normcase(os.path.abspath(p)).replace("\\", "/").rstrip("/")


def path_inside(cwd, want):
    """Whether `cwd` is `want` (a norm_path) or a folder below it."""
    cwd = norm_path(cwd) if cwd else None
    return cwd is not None and (cwd == want or cwd.startswith(want + "/"))


GROUP_MARK = ".oke-repo"  # in a repository's folder under WORKTREES_ROOT: the repository's path


def group_owner(group):
    """The repository (a norm_path) whose worktrees folder `group` is: its GROUP_MARK, else the repository a
    checkout in it is a worktree of. None: no such folder, or an empty one; "?" when it holds something else."""
    if not os.path.isdir(group):
        return None
    try:
        with io.open(os.path.join(group, GROUP_MARK), encoding="utf-8") as f:
            return norm_path(f.read().strip())
    except (IOError, OSError, UnicodeDecodeError):
        pass
    subs = [s for s in os.listdir(group) if s != GROUP_MARK]
    for sub in subs:
        try:
            with io.open(os.path.join(group, sub, ".git"), encoding="utf-8") as f:
                line = f.read().strip()
        except (IOError, OSError, UnicodeDecodeError):
            continue
        gitdir = line[len("gitdir:"):].strip().replace("\\", "/") if line.startswith("gitdir:") else ""
        if "/.git/worktrees/" in gitdir:
            return norm_path(gitdir.split("/.git/worktrees/")[0])
    return "?" if subs else None


def worktree_group(repo):
    """~/.herdr/worktrees/<repository folder name>: the repository's own folder name, or, when another
    repository of that name has it, the folder names above it joined by "_" (`b_oke`, then `a_b_oke`)."""
    want = norm_path(repo)
    parts = [p for p in os.path.normpath(os.path.abspath(repo)).replace("\\", "/").split("/") if p and not p.endswith(":")]
    names = ["_".join(parts[-k:]) for k in range(1, len(parts) + 1)] or ["root"]  # a drive root has no name
    for name in names:
        group = os.path.join(WORKTREES_ROOT, name)
        if group_owner(group) in (None, want):
            return group
    return os.path.join(WORKTREES_ROOT, "%s_%s" % (names[-1], hashlib.sha1(want.encode("utf-8")).hexdigest()[:8]))


def worktree_folder(repo, branch):
    """<worktree_group>/<branch, "/" as "-">: two repositories of one name never share a folder."""
    return os.path.join(worktree_group(repo), branch.replace("/", "-"))


def mark_group(group, repo):
    """Write `group`'s GROUP_MARK, once: later repositories of the same name see it is taken."""
    path = os.path.join(group, GROUP_MARK)
    if os.path.isdir(group) and not os.path.exists(path):
        with io.open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(norm_path(repo) + u"\n")


def registered(repo, path):
    """Whether git lists `path` as a worktree of `repo`."""
    if not repo:
        return False
    p = subprocess.Popen(["git", "-C", repo, "worktree", "list", "--porcelain"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = p.communicate()[0].decode("utf-8", "replace")
    want = norm_path(path)
    return any(norm_path(line[len("worktree "):]) == want
               for line in out.splitlines() if line.startswith("worktree "))


def checkout_of(repo, branch):
    """The folder of a linked worktree of `repo` that has `branch` checked out (wherever it
    is: an older OKe made them elsewhere), or None. The main checkout never counts."""
    p = subprocess.Popen(["git", "-C", repo, "worktree", "list", "--porcelain"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = p.communicate()[0].decode("utf-8", "replace")
    here, first = None, True
    for line in out.splitlines():
        if line.startswith("worktree "):
            here, first = line[len("worktree "):], here is None
        elif line == "branch refs/heads/" + branch and not first and os.path.isdir(here):
            return os.path.normpath(here)
    return None


def toplevel(path):
    """The top folder of the git checkout `path` is in (a job's path may be a subfolder)."""
    p = subprocess.Popen(["git", "-C", path, "rev-parse", "--show-toplevel"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = p.communicate()[0].decode("utf-8", "replace").strip()
    return os.path.normpath(out) if p.returncode == 0 and out else path


def has_worktrees():
    """Whether this herdr has worktree workspaces (`herdr worktree open`): an older client answers
    an unknown command with plain text, which reads as herdr being unavailable."""
    return run_herdr(["worktree", "open", "--help"])[0] == 0


def reply_field(reply, *keys):
    """reply[keys[0]][keys[1]]..., or a HerdrError naming what herdr left out."""
    out = reply
    for k in keys:
        if not isinstance(out, dict) or k not in out:
            raise HerdrError("bad_reply", "herdr left out %s: %s" % (".".join(keys), json.dumps(reply)[:300]))
        out = out[k]
    return out


def main_checkout(path):
    """The top folder of the main checkout of the repository `path` is in (also for a linked
    worktree), or None outside git or for a bare repository."""
    p = subprocess.Popen(["git", "-C", path, "rev-parse", "--git-common-dir"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = p.communicate()[0].decode("utf-8", "replace").strip()
    if p.returncode != 0 or not out:
        return None
    common = os.path.normpath(os.path.join(path, out))
    if os.path.basename(common).lower() != ".git":
        return None
    return os.path.dirname(common)


def git_worktree_add(repo, path, branch, start=None):
    """Check out `branch` at `path`; a new branch starts at `start` (else HEAD). A failed
    add leaves no new branch behind: a retry would take it, at HEAD, without `start`."""
    if os.path.exists(path) and (not os.path.isdir(path) or os.listdir(path)):
        raise HerdrError("worktree_failed", "folder %s is already there and is not the worktree of %s: "
                         "move it away first" % (path, branch))
    exists = subprocess.call(["git", "-C", repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    # a folder deleted by hand stays in git's list and blocks the add
    subprocess.call(["git", "-C", repo, "worktree", "prune"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    args = ["git", "-C", repo, "worktree", "add"] + (
        [path, branch] if exists else ["-b", branch, path] + ([start] if start else []))
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err = p.communicate()[1]
    if p.returncode != 0:
        if not exists:  # git may have made the branch before the checkout failed
            subprocess.call(["git", "-C", repo, "worktree", "prune"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.call(["git", "-C", repo, "branch", "-q", "-D", branch],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise HerdrError("worktree_failed", err.decode("utf-8", "replace").strip())


def wait_closed(wid):
    """Wait (up to CLOSE_WAIT seconds) until herdr lists no pane of the closed tab or
    workspace `wid`: a close returns before its shells have let go of their folder."""
    deadline = time.time() + CLOSE_WAIT
    while True:
        try:
            panes = herdr("pane", "list").get("panes", [])
        except HerdrError:
            return
        if not any(wid in (p.get("tab_id"), p.get("workspace_id")) for p in panes) or time.time() >= deadline:
            return
        time.sleep(0.25)


LOCKED = ("permission denied", "resource busy", "being used by another process",
          "directory not empty", "invalid argument")


def ours_to_delete(path, repo, was_registered):
    """Whether OKe may delete what is left of `path` itself: a folder where OKe makes
    worktrees, or one git listed as a worktree of `repo` when the removal began."""
    p = norm_path(path)
    roots = [norm_path(WORKTREES_ROOT)] + ([norm_path(os.path.join(repo, ".claude", "worktrees"))] if repo else [])
    return was_registered or any(p.startswith(r + "/") for r in roots)


def writable_again(func, path, _exc):
    """shutil.rmtree's onerror: Windows will not delete a read-only file (git makes its
    object files read-only); clear the bit and try once more. A file still locked stays."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def remove_checkout(path, repo, force):
    """`git worktree remove` of `path`, again for a while when Windows still locks the folder.
    git deletes the checkout's files and its own record of it even when some file stays
    locked; from then on git knows no worktree there ("is not a working tree"), and what is
    left is deleted directly, until it is gone or the tries run out."""
    import runtime_bg  # it imports this module
    was_registered = registered(repo, path)
    by_hand = False
    for attempt in range(REMOVE_TRIES):
        if attempt:
            time.sleep(REMOVE_POLL)
        if not os.path.isdir(path):
            if repo:
                runtime_bg.git_worktree_remove(path, repo, force=force)  # prunes git's list
            return
        if not os.path.exists(os.path.join(path, ".git")):
            if not (attempt or force or was_registered):
                # not git's leftover from a try here: files nobody said to throw away
                raise HerdrError("worktree_failed", "%s is no git checkout: not deleted without --force" % path)
            by_hand = True  # git started and left the rest; it would not touch it again
        if not by_hand:
            try:
                runtime_bg.git_worktree_remove(path, repo, force=force)
                return
            except HerdrError as e:
                text = e.message.lower()
                if "not a working tree" in text and was_registered:
                    by_hand = True
                elif not any(m in text for m in LOCKED):
                    raise
                continue
        if not ours_to_delete(path, repo, was_registered):
            raise HerdrError("worktree_failed", "%s is no worktree OKe made: not deleted" % path)
        shutil.rmtree(path, onerror=writable_again)
        if repo:
            subprocess.call(["git", "-C", repo, "worktree", "prune"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not os.path.isdir(path):
            return
    raise HerdrError("worktree_failed", "could not delete %s: a file in it is still in use" % path)


class HerdrRuntime(object):
    """What the OKe domain needs from a runtime, done with herdr panes. A place is a
    herdr pane id. Errors are HerdrError with herdr's own codes."""

    name = "herdr"
    owns_orchestrator = True  # a PM's tick records the orchestrator's session when herdr knows it

    def inside(self):
        return os.environ.get("HERDR_ENV") == "1"

    def whoami(self):
        """The calling session's place: its herdr pane."""
        return os.environ.get("HERDR_PANE_ID")

    def missing(self):
        return missing_commands()

    def agents(self):
        return list_agents()

    def agent(self, name):
        return herdr("agent", "get", name).get("agent", {})

    def wait_first_turn(self, session, start, agent=None):
        return wait_first_turn(session, start, agent=agent)

    def screen(self, name):
        return herdr_text("agent", "read", name, "--source", "visible", "--lines", "40")

    def start(self, name, place, argv, prompt, trusted, registered=lambda: None):
        return start_agent(name, place, argv, prompt, trusted, registered)

    def split(self, near, cwd):
        """A new pane right of pane `near`."""
        return herdr("pane", "split", "--pane", near, "--direction", "right",
                     "--cwd", cwd, "--no-focus")["pane"]["pane_id"]

    def place_cwd(self, place):
        return herdr("pane", "get", place).get("pane", {}).get("cwd") or ""

    def place_exists(self, place):
        return pane_exists(place)

    def place_id(self, place):
        return terminal_of(place)

    def close(self, place):
        herdr("pane", "close", place)

    def keys(self, name, keys):
        herdr("agent", "send-keys", name, *keys)

    def attach(self, name):
        """Show the agent to the user: herdr focuses its pane."""
        herdr("agent", "focus", name)

    def place_for_pm(self, folder, label, near=None):
        """A place for a new PM: a tab named `label` in the orchestrator's workspace (pane `near`, else the
        caller's own pane), beside the orchestrator's tab; outside any workspace, as for a repository."""
        near = near or os.environ.get("HERDR_PANE_ID")
        ws = None
        if near:
            try:
                ws = herdr("pane", "get", near).get("pane", {}).get("workspace_id")
            except HerdrError as e:
                if e.code == "herdr_unavailable":
                    raise
        if not ws:
            return self.place_for_repo(folder, label)
        made = herdr("tab", "create", "--workspace", ws, "--cwd", folder, "--label", label, "--no-focus")
        return made["root_pane"]["pane_id"]

    def place_for_job_pm(self, job, near=None):
        """A place for a job's PM: a tab labelled with the job's name (`job`: {"name", "cwd", "folder", "git"}),
        in folder `cwd`, the folder its job works in (team.pm_home). In git: a linked worktree (one OKe made for
        the job, or one the user named), a tab in that worktree's own workspace, the child space under the
        repository's, as the job's worker session had before; the main checkout, a tab in the repository's
        workspace (repo_tab). A folder outside git: a tab in the workspace of a pane in that folder, else in the
        orchestrator's (pane `near`). No folder yet: the orchestrator's workspace, as a PM of the job's role
        took it before, its tab in the role's folder (`folder`): never the job's own, which `job archive` moves
        (Windows refuses to move a folder a process runs in)."""
        label, cwd = job["name"], job.get("cwd")
        if not cwd or not os.path.isdir(cwd):
            return self.place_for_pm(job["folder"], label, near)
        if job.get("git"):
            return self.repo_tab(cwd, label)
        want = norm_path(cwd)
        inside = [p for p in herdr("pane", "list").get("panes", [])
                  if p.get("workspace_id") and path_inside(p.get("cwd"), want)]
        if inside:
            return reply_field(herdr("tab", "create", "--workspace", inside[0]["workspace_id"], "--cwd", cwd,
                                     "--label", label, "--no-focus"), "root_pane", "pane_id")
        return self.place_for_pm(cwd, label, near)

    def repo_tab(self, cwd, label):
        """A tab named `label` in folder `cwd` of a repository: a linked worktree's top folder gets a tab in that
        worktree's own workspace (open_worktree); else a tab in the repository's own workspace (repo_space),
        never a pane's workspace found by path (a worktree OKe made sits inside the checkout, and its workspace
        closes with it). A workspace opened just now gives its shell, already in `cwd`."""
        main = main_checkout(cwd) or cwd
        top = toplevel(cwd)
        if norm_path(main) != norm_path(top) and norm_path(top) == norm_path(cwd):
            return self.open_worktree(main, top, label)["place"]
        fresh = []
        ws = self.repo_space(main, made=fresh)
        if fresh and norm_path(cwd) == norm_path(main):
            tab = herdr("pane", "get", fresh[0]).get("pane", {}).get("tab_id")
            if tab:
                try:
                    herdr("tab", "rename", tab, label)
                except HerdrError:
                    pass  # only a name
            return fresh[0]
        return reply_field(herdr("tab", "create", "--workspace", ws, "--cwd", cwd, "--label", label, "--no-focus"),
                           "root_pane", "pane_id")

    def place_for_repo(self, repo, label):
        """A place for a new PM: next to a pane already in `repo`, else a new workspace."""
        want = os.path.normcase(os.path.abspath(repo))
        for p in herdr("pane", "list").get("panes", []):
            if p.get("cwd") and os.path.normcase(os.path.abspath(p["cwd"])) == want:
                return self.split(p["pane_id"], repo)
        return self.first_tab(herdr("workspace", "create", "--cwd", repo, "--label", label, "--no-focus"), label)

    def name_tab(self, pane, label):
        """Name the tab pane `pane` is in `label`."""
        tab = herdr("pane", "get", pane).get("pane", {}).get("tab_id")
        if tab:
            herdr("tab", "rename", tab, label)

    def first_tab(self, made, label):
        """The first pane of a workspace herdr just made (its reply `made`), its tab named `label` as well:
        herdr names the workspace and numbers the tab (seen live: a worker's tab read `1`). Only a name: a
        refusal, or a reply without the tab's id, changes nothing."""
        pane = reply_field(made, "root_pane", "pane_id")
        tab = made["root_pane"].get("tab_id")
        if tab:
            try:
                herdr("tab", "rename", tab, label)
            except HerdrError:
                pass  # herdr gone: the next call says so
        return pane

    def repo_space(self, repo, workspaces=None, made=None):
        """The workspace of repository `repo`'s own checkout (its top folder): the one herdr knows as that
        checkout, else the workspace of a pane in that folder; a new workspace named after the folder when
        there is none. herdr starts a new workspace with a shell pane: its id goes into list `made`, for the
        caller to use or to close (seen live: an empty shell left in the repository after its job ended)."""
        want = norm_path(repo)
        for w in workspaces if workspaces is not None else herdr("workspace", "list").get("workspaces", []):
            path = (w.get("worktree") or {}).get("checkout_path")
            if path and norm_path(path) == want:
                return w["workspace_id"]
        for p in herdr("pane", "list").get("panes", []):
            if p.get("workspace_id") and p.get("cwd") and norm_path(p["cwd"]) == want:
                return p["workspace_id"]
        name = os.path.basename(os.path.normpath(repo)) or "repo"
        got = herdr("workspace", "create", "--cwd", repo, "--label", name, "--no-focus")
        if made is not None:
            pane = (got.get("root_pane") or {}).get("pane_id") if isinstance(got, dict) else None
            if pane:
                made.append(pane)
        return reply_field(got, "workspace", "workspace_id")

    def open_worktree(self, root, path, label):
        """Show the linked worktree at `path` of the repository at `root` under the repository's workspace:
        a new tab named `label` in the workspace already showing it (the user's, maybe: `worktree open`
        would rename it), else its own worktree workspace named `label`, which herdr shows under the
        repository's. A herdr without worktree workspaces: a tab in the repository's workspace.
        Returns id (that tab or workspace: what OKe closes with the job), place (its first pane), and spare:
        the shell pane of a repository workspace opened for it, which OKe closes with the job (close_spare)."""
        workspaces = herdr("workspace", "list").get("workspaces", [])
        fresh = []
        ws = self.repo_space(root, workspaces, fresh)
        spare = {"spare": fresh[0]} if fresh else {}
        want = norm_path(path)
        open_ws = next((w["workspace_id"] for w in workspaces
                        if (w.get("worktree") or {}).get("checkout_path")
                        and norm_path(w["worktree"]["checkout_path"]) == want), None)
        if not open_ws and has_worktrees():
            try:
                listed = herdr("worktree", "list", "--workspace", ws).get("worktrees", [])
            except HerdrError as e:
                if e.code == "herdr_unavailable":
                    raise
                listed = []
            open_ws = next((w.get("open_workspace_id") for w in listed
                            if w.get("path") and norm_path(w["path"]) == want and w.get("open_workspace_id")), None)
            if not open_ws:
                try:
                    made = herdr("worktree", "open", "--workspace", ws, "--path", path, "--label", label, "--no-focus")
                except HerdrError as e:
                    if e.code == "herdr_unavailable":
                        raise
                    made = None  # herdr refused it there: a tab in the repository's workspace
                if made and not made.get("already_open"):
                    return dict({"id": reply_field(made, "workspace", "workspace_id"),
                                 "place": self.first_tab(made, label)}, **spare)
                open_ws = (made or {}).get("workspace", {}).get("workspace_id")
        made = herdr("tab", "create", "--workspace", open_ws or ws, "--cwd", path, "--label", label, "--no-focus")
        return dict({"id": reply_field(made, "tab", "tab_id"), "place": reply_field(made, "root_pane", "pane_id")},
                    **spare)

    def close_spare(self, pane, folder):
        """Close `pane`, a repository workspace's first shell (open_worktree's spare), when it is still that:
        open, in `folder`, with no agent in it. A pane the user took over stays."""
        try:
            got = herdr("pane", "get", pane).get("pane", {})
        except HerdrError as e:
            if e.code == "herdr_unavailable":
                raise
            return False  # gone already
        if norm_path(got.get("cwd") or "") != norm_path(folder) or any(
                a.get("pane_id") == pane for a in self.agents()):
            return False
        try:
            herdr("pane", "close", pane)
        except HerdrError as e:
            if e.code == "herdr_unavailable":
                raise
            return False
        return True

    def worktree_create(self, repo, branch, label, start=None, near=None):
        """Check out `branch` in a worktree under ~/.herdr/worktrees/<repo>/ (a new branch
        starts at `start`, else HEAD; a worktree already there on `branch` is reused) and
        show it under the workspace of the repository's main checkout, opening that workspace first
        when there is none (open_worktree). `near` is unused: the place follows the repository.
        Returns id (the tab, or the workspace: to close it), path, place (its first pane)."""
        top = toplevel(repo)
        path = checkout_of(repo, branch)  # reused wherever it is
        if path is None:
            path = worktree_folder(top, branch)
            git_worktree_add(repo, path, branch, start)
            mark_group(os.path.dirname(path), top)
        out = self.open_worktree(main_checkout(top) or top, path, label)
        out["path"] = path
        return out

    def new_tab(self, cwd, label, near=None):
        """A new tab named `label` in folder `cwd`: in the workspace of pane `near`, else of a pane in the
        same checkout; else, in git, the checkout's place under its repository's workspace (open_worktree
        for a linked worktree's top folder, the main checkout's workspace otherwise); else a new workspace.
        Returns its first pane."""
        ws = None
        if near:
            try:
                ws = herdr("pane", "get", near).get("pane", {}).get("workspace_id")
            except HerdrError as e:
                if e.code == "herdr_unavailable":
                    raise
        top = toplevel(cwd)
        if not ws:
            want = norm_path(top)
            inside = [p for p in herdr("pane", "list").get("panes", [])
                      if p.get("workspace_id") and path_inside(p.get("cwd"), want)]
            ws = inside[0]["workspace_id"] if inside else None
        main = None if ws else main_checkout(top)
        if main and norm_path(main) != norm_path(top) and norm_path(top) == norm_path(cwd):
            return self.open_worktree(main, top, label)["place"]  # a linked worktree: its own workspace
        if main:  # the main checkout, or a subfolder of a linked worktree: a tab in the repository's
            fresh = []
            ws = self.repo_space(main, made=fresh)
            if fresh and norm_path(cwd) == norm_path(main):
                # a workspace opened just now, its shell in this very folder: that shell is the place (a
                # second tab would leave the shell behind, empty, once the job ended)
                tab = herdr("pane", "get", fresh[0]).get("pane", {}).get("tab_id")
                if tab:
                    try:
                        herdr("tab", "rename", tab, label)
                    except HerdrError:
                        pass  # only a name
                return fresh[0]
        if ws:
            return reply_field(herdr("tab", "create", "--workspace", ws, "--cwd", cwd, "--label", label,
                                     "--no-focus"), "root_pane", "pane_id")
        return self.first_tab(herdr("workspace", "create", "--cwd", cwd, "--label", label, "--no-focus"), label)

    def tab_ids(self):
        """The ids of the tabs and workspaces open now (those with a pane)."""
        panes = herdr("pane", "list").get("panes", [])
        return set(p[k] for p in panes for k in ("tab_id", "workspace_id") if p.get(k))

    def worktree_places(self, repo, path, own=()):
        """What to close for the worktree at `path`: the ids in `own` (the tabs and the
        fallback workspace OKe opened for the job) of the open tabs and workspaces whose panes
        all sit at or under `path`. Both must hold: a tab the user opened in the worktree is not
        OKe's, and herdr reuses ids after a restart, so a stored id alone may be another's now.
        Never a tab with a pane elsewhere: the PM's tab may hold a reviewer split in the
        worktree."""
        want = norm_path(path)
        panes = herdr("pane", "list").get("panes", [])

        def groups(key):
            out = {}
            for p in panes:
                if p.get(key):
                    out.setdefault(p[key], []).append(p)
            return out
        found = []
        for wid, members in sorted(groups("workspace_id").items()):
            if wid in own and all(path_inside(p.get("cwd"), want) for p in members):
                found.append(wid)
        for tid, members in sorted(groups("tab_id").items()):
            if tid in own and members[0].get("workspace_id") not in found \
                    and all(path_inside(p.get("cwd"), want) for p in members):
                found.append(tid)
        return found

    def worktree_remove(self, wid=None, force=False, path=None, repo=None):
        """Close tab or workspace `wid` (a tab id has ":t"; one already gone counts as
        closed), then remove the checkout at `path` (its branch stays). Pass only an id that
        worktree_places found: herdr closes any id it is given."""
        if wid:
            try:
                herdr("tab" if ":t" in wid else "workspace", "close", wid)
                wait_closed(wid)
            except HerdrError as e:
                if e.code not in ("tab_not_found", "workspace_not_found"):
                    raise
        if path and (os.path.isdir(path) or repo):
            remove_checkout(path, repo, force)
