"""herdr runtime: the only place OKe runs the herdr CLI.

launch.py places and starts work sessions through HerdrRuntime's methods; the plain functions
below are the plumbing they share. Agent records keep herdr's shape: name, pane_id,
agent_status, agent_session.
"""
import json
import hashlib
import io
import os
import subprocess
import time

import transcript
from core import child_env, git, run_timed, text_of, timed_out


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
        # without the caller's session variables: a herdr that starts its server here passes them to the panes
        p = run_timed(herdr_argv() + list(args), HERDR_TIMEOUT, stdin=subprocess.DEVNULL,
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env())
    except (OSError, ValueError) as e:
        raise HerdrError("herdr_unavailable", str(e))
    if timed_out(p):
        raise HerdrError("herdr_unavailable", "herdr %s did not answer in %d s"
                         % (" ".join(args[:2]), HERDR_TIMEOUT))
    return p.returncode, text_of(p.stdout), text_of(p.stderr)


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


def herdr_or(default, *args):
    """herdr(*args), or `default` when herdr refuses the call (a pane gone, a worktree it will not open). An
    unreachable herdr still raises: a caller must not take a dead herdr for a plain no."""
    try:
        return herdr(*args)
    except HerdrError as e:
        if e.code == "herdr_unavailable":
            raise
        return default


def herdr_text(*args):
    code, out, err = run_herdr(args)
    if code != 0:
        raise_herdr_error(code, out, err)
    return out


TRUST_MARKER = "trust this folder"
DIALOG_TRIES = 5
DIALOG_POLL = 1.0
PROMPT_TRIES = 3  # looks for the first prompt on screen, typing it again after each miss but the last
PROMPT_POLL = 3.0  # seconds claude gets to finish starting before the next look
TAKEN_TRIES = 6  # looks, TAKEN_POLL apart, for the first prompt in the transcript before the screen decides
TAKEN_POLL = 0.5
INPUT_TRIES = 30  # looks, DIALOG_POLL apart, for the input box before the first prompt is given up
START_TIMEOUT_MS = 90000
READY_TIMEOUT_MS = 60000  # how long a started claude may stay busy before its first prompt is typed anyway


def session_of(agent):
    session = agent.get("agent_session")
    return session.get("value") if isinstance(session, dict) else None


def list_agents():
    return herdr("agent", "list").get("agents", [])


class NotDelivered(Exception):
    """The request did not reach the new agent, which is left as it is: what it shows is the user's to answer.
    `screen`: what that is."""

    def __init__(self, screen):
        Exception.__init__(self, screen)
        self.screen = screen


def start_agent(agent, pane, claude_args, prompt, trusted, registered=lambda: None):
    """Needs herdr 0.9.0 or later: `agent prompt --wait` waits for the turn to start.
Start claude in `pane`, answer the trust dialog only when `trusted()` allows it,
    send the first prompt into claude's input box and make sure it got there, else NotDelivered. `registered` runs
    once herdr knows the name. Returns herdr's agent info."""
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

    # herdr's status is no proof: seen live, it says idle at the "new MCP servers" dialog
    wait_for_input(agent)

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
    if info.get("agent_status") in ("idle", "done") and input_box(read_screen(agent)) is not None:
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
        if taken(claude_args, prompt) or prompt_seen(agent, prompt, shown):
            break
        time.sleep(PROMPT_POLL)
        if attempt == PROMPT_TRIES - 1 or prompt_seen(agent, prompt, shown):
            break  # it showed up late, or the last look
        info = herdr("agent", "get", agent).get("agent", {})
        if info.get("agent_status") not in ("idle", "done"):
            continue  # still starting, or at a dialog: herdr refuses a prompt now; look again
        if input_box(read_screen(agent)) is None:
            continue
        try:
            herdr("agent", "prompt", agent, prompt,
                  "--wait", "--until", "working", "--until", "blocked", "--timeout", "20000")
        except HerdrError as e:
            if e.code not in ("agent_prompt_stalled", "timeout", "agent_not_idle", "agent_blocked"):
                raise
        info = herdr("agent", "get", agent).get("agent", {})
    for attempt in range(TAKEN_TRIES):
        if taken(claude_args, prompt):
            return info
        time.sleep(TAKEN_POLL)
    count = prompt_count(agent, prompt)
    screen = read_screen(agent)
    if count is None or count <= shown or still_typed(input_box(screen), prompt):
        raise NotDelivered(screen)
    return info


def read_screen(agent):
    """What the agent's pane shows now, "" when it cannot be read."""
    try:
        return herdr_text("agent", "read", agent, "--source", "visible", "--lines", "100")
    except HerdrError:
        return ""


def _is_rule(line):
    line = line.strip()
    return line.startswith(u"\u2500" * 3) and line.endswith(u"\u2500")  # the top one may carry the session's name


def input_box(screen):
    """The text in claude's input box on `screen`, or None when it shows none: a line starting with the prompt mark,
    a horizontal rule right above it and another below. A dialog's selected option has the mark too, but not these."""
    lines = screen.splitlines()
    for i in range(len(lines) - 1, 0, -1):
        if lines[i].startswith(u"\u276f") and _is_rule(lines[i - 1]):
            for end in range(i + 1, len(lines)):
                if _is_rule(lines[end]):
                    return u"\n".join(lines[i:end])[1:]
    return None


def still_typed(box, prompt):
    """Whether input box `box` still holds `prompt`, typed and not sent (claude folds a long paste)."""
    if box is None:
        return False
    return "[Pastedtext" in "".join(box.split()) or "".join(prompt.split())[:40] in "".join(box.split())


def wait_for_input(agent):
    """Return once the agent shows its input box; NotDelivered when it does not: nothing may be typed then."""
    for attempt in range(INPUT_TRIES):
        if attempt:
            time.sleep(DIALOG_POLL)
        screen = read_screen(agent)
        if input_box(screen) is not None:
            return
    raise NotDelivered(screen)


def taken(claude_args, prompt):
    """Whether claude's transcript has `prompt`, the proof that it was sent. The screen is none: at work on a long
    prompt its start scrolls away, and herdr does not give the scrollback then."""
    try:
        sid = claude_args[claude_args.index("--session-id") + 1]
    except (ValueError, IndexError):
        return False
    start = "".join(prompt.split())[:40]
    # in it, not at its beginning: claude keeps what herdr pastes inside a <pasted_content> tag
    return any(start in "".join(t.split()) for t in transcript.typed_messages(transcript.find(sid)))


def prompt_count(agent, prompt):
    """How often the start of `prompt` is on the agent's screen (typed or taken), or None
    when the screen cannot be read."""
    try:
        screen = herdr_text("agent", "read", agent, "--source", "recent-unwrapped", "--lines", "400")
    except HerdrError as e:
        # herdr 0.9.5 reads no more than the visible screen while claude works on the alternate screen
        screen = read_screen(agent) if e.code == "agent_not_idle" else ""
        if not screen:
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
    call: NotDelivered with the screen."""
    for _ in range(3):
        # The dialog can still be drawing when herdr reports the agent blocked.
        for _ in range(DIALOG_TRIES):
            screen = herdr_text("agent", "read", agent, "--source", "visible", "--lines", "40")
            keys = startup_keys(screen, trusted)
            if keys:
                break
            time.sleep(DIALOG_POLL)
        if not keys:
            raise NotDelivered(screen)
        herdr("agent", "send-keys", agent, *keys)
        try:
            herdr("agent", "wait", agent, "--until", "idle", "--timeout", "30000")
            return
        except HerdrError as e:
            if e.code != "timeout":
                raise  # still blocked: the next screen is another dialog
    raise NotDelivered(screen)


def tab_of(pane):
    """herdr's id of the tab pane `pane` is in, or None."""
    return herdr("pane", "get", pane).get("pane", {}).get("tab_id")


def terminal_of(pane):
    """herdr's id of the shell in pane `pane` (pane ids come back after a restart, this one does not), or None."""
    try:
        return herdr("pane", "get", pane).get("pane", {}).get("terminal_id")
    except HerdrError:
        return None


def rename_tab(tab, label):
    """Name tab `tab` (None: no tab known) `label`. Only a name: any refusal is ignored, and a herdr gone
    is said by the next call."""
    if tab:
        try:
            herdr("tab", "rename", tab, label)
        except HerdrError:
            pass


WORKTREES_ROOT = os.path.join(os.path.expanduser("~"), ".herdr", "worktrees")


CLOSE_WAIT = 10.0  # seconds a closed tab's processes get to leave the worktree folder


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


def worktree_list(repo):
    """[(path, branch or None)] of every worktree git lists for `repo`, the main checkout first;
    [] when git cannot tell."""
    code, out, _ = git("-C", repo, "worktree", "list", "--porcelain")
    if code != 0:
        return []
    found = []
    for line in out.splitlines():
        if line.startswith("worktree "):
            found.append([line[len("worktree "):], None])
        elif line.startswith("branch refs/heads/") and found:
            found[-1][1] = line[len("branch refs/heads/"):]
    return [tuple(f) for f in found]


def checkout_of(repo, branch):
    """The folder of a linked worktree of `repo` that has `branch` checked out (wherever it
    is: an older OKe made them elsewhere), or None. The main checkout never counts."""
    for path, on in worktree_list(repo)[1:]:
        if on == branch and os.path.isdir(path):
            return os.path.normpath(path)
    return None


def toplevel(path):
    """The top folder of the git checkout `path` is in (a session's path may be a subfolder)."""
    code, out, _ = git("-C", path, "rev-parse", "--show-toplevel")
    out = out.strip()
    return os.path.normpath(out) if code == 0 and out else path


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
    code, out, _ = git("-C", path, "rev-parse", "--git-common-dir")
    out = out.strip()
    if code != 0 or not out:
        return None
    common = os.path.normpath(os.path.join(path, out))
    if os.path.basename(common).lower() != ".git":
        return None
    return os.path.dirname(common)


def forget_worktree(repo, path):
    """Drop git's record of the worktree at `path` once its folder is gone: that one only. Never
    `git worktree prune`, which would also forget the user's worktrees on a drive not mounted now."""
    if repo and not os.path.isdir(path):
        git("-C", repo, "worktree", "remove", path)  # a missing folder: git drops just its record


def forget_missing(repo, branch, path=None):
    """A worktree folder deleted by hand stays in git's list and blocks an add or a branch delete: drop git's record
    of each such worktree on `branch` (or at `path`). Only those: never `git worktree prune`."""
    want = norm_path(path) if path else None
    for there, on in worktree_list(repo)[1:]:
        if (on == branch or (want and norm_path(there) == want)) and not os.path.isdir(there):
            forget_worktree(repo, there)


def git_worktree_add(repo, path, branch, start=None):
    """Check out `branch` at `path`; a new branch starts at `start` (else HEAD). A failed
    add leaves no new branch behind: a retry would take it, at HEAD, without `start`."""
    if os.path.exists(path) and (not os.path.isdir(path) or os.listdir(path)):
        raise HerdrError("worktree_failed", "folder %s is already there and is not the worktree of %s: "
                         "move it away first" % (path, branch))
    exists = git("-C", repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)[0] == 0
    forget_missing(repo, branch, path)
    code, _, err = git(*(["-C", repo, "worktree", "add"] + (
        [path, branch] if exists else ["-b", branch, path] + ([start] if start else []))))
    if code != 0:
        if not exists:  # git may have made the branch before the checkout failed
            forget_worktree(repo, path)
            git("-C", repo, "branch", "-q", "-D", branch)
        raise HerdrError("worktree_failed", err.strip())


def git_worktree_remove(path, main=None):
    """Remove the git worktree at `path`; its branch stays (as herdr does). `main`: the main
    checkout, when known. A folder already gone has only git's record of it dropped."""
    if main is None:
        main = main_checkout(path)
    if not os.path.isdir(path):
        forget_worktree(main, path)
        return
    # Run from the main checkout: on Windows git cannot delete the folder it runs in.
    # Without --force, git refuses a worktree with changes, like herdr does.
    code, _, err = git("-C", main, "worktree", "remove", path)
    if code != 0:
        raise HerdrError("worktree_failed", err.strip())


def at_prompt(screen):
    """Whether the last line on `screen` is a shell's prompt with nothing typed after it: no command is running there
    or half typed. A "%" after a digit is a progress line's."""
    lines = [line.rstrip() for line in screen.splitlines() if line.strip()]
    if not lines:
        return False
    last = lines[-1]
    if last.strip() in (">", ">>", ">>>", "..."):  # a shell waiting for the rest of a half-typed command
        return False
    return last.endswith((">", "$", "#", u"\u276f")) or (last.endswith("%") and not last[-2:-1].isdigit())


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


class HerdrRuntime(object):
    """What launch.py needs from a runtime, done with herdr panes. A place is a
    herdr pane id. Errors are HerdrError with herdr's own codes."""

    name = "herdr"
    settings = {}  # nothing beyond what launch.py gives every session

    def start(self, name, place, argv, prompt, trusted, registered=lambda: None):
        return start_agent(name, place, argv, prompt, trusted, registered)

    def place_cwd(self, place):
        return herdr("pane", "get", place).get("pane", {}).get("cwd") or ""

    def close(self, place):
        herdr("pane", "close", place)

    def attach(self, name):
        """Show the agent to the user: herdr focuses its pane. `name`: a live agent's name or its pane id."""
        herdr("agent", "focus", name)

    def place_for_session(self, session):
        """A place for a work session: a tab labelled with its name (`session`: {"name", "cwd", "git"}) in folder
        `cwd`. In git: repo_tab. A folder outside git: a tab in the workspace of a pane in that folder, else in
        the caller's own workspace, else a new workspace."""
        label, cwd = session["name"], session["cwd"]
        if session.get("git"):
            return self.repo_tab(cwd, label)
        want = norm_path(cwd)
        inside = [p for p in herdr("pane", "list").get("panes", [])
                  if p.get("workspace_id") and path_inside(p.get("cwd"), want)]
        ws = inside[0]["workspace_id"] if inside else None
        near = os.environ.get("HERDR_PANE_ID")
        if not ws and near:
            ws = herdr_or({}, "pane", "get", near).get("pane", {}).get("workspace_id")
        if not ws:
            return self.first_tab(herdr("workspace", "create", "--cwd", cwd, "--label", label, "--no-focus"), label)
        return reply_field(herdr("tab", "create", "--workspace", ws, "--cwd", cwd, "--label", label, "--no-focus"),
                           "root_pane", "pane_id")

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
            rename_tab(tab_of(fresh[0]), label)
            return fresh[0]
        return reply_field(herdr("tab", "create", "--workspace", ws, "--cwd", cwd, "--label", label, "--no-focus"),
                           "root_pane", "pane_id")

    def first_tab(self, made, label):
        """The first pane of a workspace herdr just made (its reply `made`), its tab named `label` as well:
        herdr names the workspace and numbers the tab (seen live: a tab read `1`). Only a name: a
        refusal, or a reply without the tab's id, changes nothing."""
        pane = reply_field(made, "root_pane", "pane_id")
        rename_tab(made["root_pane"].get("tab_id"), label)
        return pane

    def repo_space(self, repo, workspaces=None, made=None):
        """The workspace of repository `repo`'s own checkout (its top folder): the one herdr knows as that
        checkout, else the workspace of a pane in that folder; a new workspace named after the folder when
        there is none. herdr starts a new workspace with a shell pane: its id goes into list `made`, for the
        caller to use or to close (seen live: an empty shell left in the repository after its session ended)."""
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
        repository's. A worktree herdr will not open there: a tab in the repository's workspace.
        Returns id (that tab or workspace: what OKe closes with the session), place (its first pane), and spare:
        the shell pane of a repository workspace opened for it, which OKe closes with the session (close_spare)."""
        workspaces = herdr("workspace", "list").get("workspaces", [])
        fresh = []
        ws = self.repo_space(root, workspaces, fresh)
        spare = {"spare": fresh[0], "spare_terminal": terminal_of(fresh[0])} if fresh else {}
        try:
            return dict(self._show_worktree(ws, workspaces, path, label), **spare)
        except HerdrError:
            if fresh:  # the caller never learns of this shell: close it here
                try:
                    self.close_spare(fresh[0], root)
                except HerdrError:
                    pass  # the first failure is the one to report
            raise

    def _show_worktree(self, ws, workspaces, path, label):
        """open_worktree, once the repository's workspace `ws` is there: id and place."""
        want = norm_path(path)
        open_ws = next((w["workspace_id"] for w in workspaces
                        if (w.get("worktree") or {}).get("checkout_path")
                        and norm_path(w["worktree"]["checkout_path"]) == want), None)
        if not open_ws:
            listed = herdr_or({}, "worktree", "list", "--workspace", ws).get("worktrees", [])
            open_ws = next((w.get("open_workspace_id") for w in listed
                            if w.get("path") and norm_path(w["path"]) == want and w.get("open_workspace_id")), None)
            if not open_ws:
                # None: herdr refused it there, so a tab in the repository's workspace
                made = herdr_or(None, "worktree", "open", "--workspace", ws, "--path", path, "--label", label,
                                "--no-focus")
                if made and not made.get("already_open"):
                    return {"id": reply_field(made, "workspace", "workspace_id"),
                            "place": self.first_tab(made, label)}
                open_ws = (made or {}).get("workspace", {}).get("workspace_id")
        made = herdr("tab", "create", "--workspace", open_ws or ws, "--cwd", path, "--label", label, "--no-focus")
        return {"id": reply_field(made, "tab", "tab_id"), "place": reply_field(made, "root_pane", "pane_id")}

    def close_spare(self, pane, folder):
        """Close `pane`, a repository workspace's first shell (open_worktree's spare), when it is still that:
        open, in `folder`, with no agent in it. A pane the user took over stays."""
        return self._spare_state(pane, folder) == "spare" and herdr_or(False, "pane", "close", pane) is not False

    def clear_spare(self, pane, folder, terminal=None):
        """close_spare for a shell left since its session started, which the user may have run something in:
        "closed", "gone" (no such pane, or its id is now another shell than `terminal`), "busy" (not at an empty prompt), or "kept" (theirs now, or herdr refuses: it
        does while a worktree workspace of the repository is open)."""
        state = self._spare_state(pane, folder, terminal)
        if state != "spare":
            return state
        if not at_prompt(herdr_text("pane", "read", pane, "--source", "visible")):
            return "busy"
        return "closed" if herdr_or(False, "pane", "close", pane) is not False else "kept"

    def _spare_state(self, pane, folder, terminal=None):
        """"spare" when `pane` is open, in `folder` and has no agent; else "gone" or "kept"."""
        got = herdr_or(False, "pane", "get", pane)
        if got is False:
            return "gone"
        got = got.get("pane", {})
        if terminal and got.get("terminal_id") != terminal:
            return "gone"
        if norm_path(got.get("cwd") or "") != norm_path(folder) or any(
                a.get("pane_id") == pane for a in list_agents()):
            return "kept"
        return "spare"

    def worktree_create(self, repo, branch, label, start=None):
        """Check out `branch` in a worktree under ~/.herdr/worktrees/<repo>/ (a new branch
        starts at `start`, else HEAD; a worktree already there on `branch` is reused) and
        show it under the workspace of the repository's main checkout, opening that workspace first
        when there is none (open_worktree). Returns id (the tab, or the workspace: to close it), path,
        place (its first pane)."""
        top = toplevel(repo)
        path = checkout_of(repo, branch)  # reused wherever it is
        if path is None:
            path = worktree_folder(top, branch)
            git_worktree_add(repo, path, branch, start)
            mark_group(os.path.dirname(path), top)
        out = self.open_worktree(main_checkout(top) or top, path, label)
        out["path"] = path
        return out

    def worktree_places(self, repo, path, own=()):
        """What to close for the worktree at `path`: the ids in `own` (the tabs and the
        fallback workspace OKe opened for the session) of the open tabs and workspaces whose panes
        all sit at or under `path`. Both must hold: a tab the user opened in the worktree is not
        OKe's, and herdr reuses ids after a restart, so a stored id alone may be another's now.
        Never a tab with a pane elsewhere."""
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

    def worktree_close(self, wid):
        """Close tab or workspace `wid` (a tab id has ":t"; one already gone counts as closed).
        Pass only an id that worktree_places found: herdr closes any id it is given. The folder
        stays (git_worktree_remove removes it)."""
        try:
            herdr("tab" if ":t" in wid else "workspace", "close", wid)
            wait_closed(wid)
        except HerdrError as e:
            if e.code not in ("tab_not_found", "workspace_not_found"):
                raise
