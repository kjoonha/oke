"""herdr-app runtime: work sessions as tabs of Herdr, the desktop app. The only place OKe runs `hc` (herdr-core, which
runs the app's terminals) and `herdr-app`.

A terminal labelled `herdr.space=<id>` shows up as a tab of that space, and runs on when the window or another tab
closes. Claude gets its first prompt as an argument: it takes it once it is done starting, after the trust dialog too
(seen live), so nothing is typed. Worktrees are made as for a background session.

Place: before a start it is the folder the session starts in; after it, the terminal's address (`t7`), which goes into
the record as `pane`: `claude agents` lists the session as an interactive one, with no id. Errors reuse HerdrError.
"""
import json
import os
import subprocess
import time

import runtime_herdr
from core import child_env, claude_argv, run_timed, text_of, timed_out
from runtime_bg import BgRuntime
from runtime_herdr import HerdrError, NotDelivered

HC_TIMEOUT = 60  # seconds
START_TIMEOUT = 90  # seconds a started claude gets to take its first prompt
START_POLL = 1.0
DIALOG_LOOKS = 10  # looks in a row at a dialog OKe may not answer before the start gives up on it
SHELLS = ("sh", "bash", "zsh", "fish", "dash", "ksh", "nu", "pwsh", "powershell", "cmd")
WORK_LABEL = "oke.work"  # on each terminal OKe started or adopted: its session's name


def argv_of(var, default):
    """The program to run: environment variable `var` (a JSON list, or words), else `default`."""
    value = os.environ.get(var) or default
    return json.loads(value) if value.lstrip().startswith("[") else value.split()


def run(argv, what):
    """The output of `argv`; HerdrError with hc's own error kind when it fails."""
    try:
        p = run_timed(argv, HC_TIMEOUT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      env=child_env())
    except (OSError, ValueError) as e:
        raise HerdrError("herdr_unavailable", "%s: %s" % (what, e))
    if timed_out(p):
        raise HerdrError("herdr_unavailable", "%s did not answer in %d s" % (what, HC_TIMEOUT))
    out, err = text_of(p.stdout), text_of(p.stderr)
    if p.returncode != 0:
        for text in (err, out):
            error = (runtime_herdr.parse_json(text) or {}).get("error")
            if isinstance(error, dict):
                raise HerdrError(error.get("kind", "unknown"), error.get("message", ""))
        raise HerdrError("herdr_unavailable", (err.strip() or out.strip() or "exit %d" % p.returncode).splitlines()[0])
    return out


def hc(*args):
    """hc's JSON answer to a command."""
    data = runtime_herdr.parse_json(run(argv_of("OKE_HC", "hc") + list(args), "hc " + args[0]))
    if data is None:
        raise HerdrError("herdr_unavailable", "hc %s gave no JSON" % args[0])
    return data


def screen_of(terminal):
    """What the terminal shows now, "" when it cannot be read."""
    try:
        return run(argv_of("OKE_HC", "hc") + ["read", terminal], "hc read")
    except HerdrError:
        return ""


def labels_of(terminal):
    labels = terminal.get("labels")
    return labels if isinstance(labels, dict) else {}


def here(env=None):
    """(address, space id) of the herdr-app tab this runs in, or None: not in an hc terminal, in one the app does not
    show, or hc cannot tell."""
    address = (os.environ if env is None else env).get("HC_TERMINAL_ID")
    if not address:
        return None
    try:
        space = labels_of(hc("get", address)).get("herdr.space")
    except HerdrError:
        return None
    return (address, space) if space else None


def mark(address, name):
    """Note on the terminal that session `name` is in it: of_session goes by that."""
    hc("label", address, "%s=%s" % (WORK_LABEL, name))


def of_session(record, name, shell=False):
    """The address of the running terminal of `record`, None when it ended or is another session's now (an address may
    be given out again). HerdrError when hc cannot tell. `shell`: of the bare shell left in its place instead."""
    address = record.get("pane")
    if not address:
        return None
    try:
        terminal = hc("get", address)
    except HerdrError as e:
        if e.code == "not_found":
            return None
        raise
    mine = terminal.get("state") == "live" and labels_of(terminal).get(WORK_LABEL) == (record.get("agent") or name)
    return address if mine and is_shell(terminal) == shell else None


def is_shell(terminal):
    """Whether a terminal is a shell with no Claude Code in it. After herdr-core restarts it opens one, with the labels,
    where a session was (seen live); an adopted session's was a shell all along, and there hc knows its status."""
    argv = terminal.get("argv")
    return bool(argv) and _program(argv[0]) in SHELLS and not terminal.get("status")


def _program(program):
    return os.path.basename(program.replace("\\", "/")).lower().split(".")[0].lstrip("-")


def close_bare_shell(record, name):
    """Close the shell left where the session of `record` was, when nothing runs or is typed in it. Returns whether it
    did."""
    if record.get("adopted"):
        return False  # the user's own shell, from before the session
    try:
        address = of_session(record, name, shell=True)
        terminal = hc("get", address) if address else {}
        if (not address or (terminal.get("foreground") or {}).get("pid") != terminal.get("pid")
                or not runtime_herdr.at_prompt(screen_of(address))):
            return False
        AppRuntime().close(address)
        return True
    except HerdrError:
        return False


class AppRuntime(BgRuntime):
    name = "herdr-app"
    settings = {}

    def __init__(self):
        self.terminal = None  # the one start() made

    def start(self, name, place, argv, prompt, trusted, registered=lambda: None):
        """Start claude in folder `place`, in a new tab of the caller's space, and wait until it took `prompt`."""
        at = here()
        if not at:
            raise HerdrError("herdr_unavailable", "this session's herdr-app space cannot be found")
        # no parent: a child ends with the orchestrator's tab, and hc types notes about it into the orchestrator
        made = hc("run", "--bg", "--no-parent", "--cwd", place, "--label", "herdr.space=" + at[1],
                  "--label", "%s=%s" % (WORK_LABEL, name), "--", *(claude_argv() + list(argv) + ["--", prompt]))
        self.terminal = made.get("address")
        if not self.terminal:
            raise HerdrError("herdr_unavailable", "hc run gave no address")
        try:
            registered(pane=self.terminal)
            self._wait_taken(argv, prompt, trusted)
        except NotDelivered:
            raise
        except Exception:
            try:
                self.close(self.terminal)
            except HerdrError:
                pass  # the first failure is the one to report
            raise
        return {"name": name, "pane_id": self.terminal}

    def _wait_taken(self, argv, prompt, trusted):
        """Return once claude's transcript has `prompt`. The trust dialog is answered when `trusted()` allows it; any
        other is the user's: NotDelivered. Claude still takes the prompt by itself once they answer it."""
        deadline = time.time() + START_TIMEOUT
        answered, stuck = False, 0
        while True:
            if runtime_herdr.taken(argv, prompt):
                return
            terminal = hc("get", self.terminal)
            screen = screen_of(self.terminal)
            if terminal.get("state") != "live":
                shown = [line.strip() for line in screen.splitlines() if line.strip()][-3:]
                raise HerdrError("agent_not_ready", "claude ended as it started: %s" % (" / ".join(shown) or "no output"))
            keys = None if answered else runtime_herdr.startup_keys(screen, trusted)
            if keys:
                hc("keys", self.terminal, *keys)
                answered = True
            status = terminal.get("status")
            blocked = not keys and isinstance(status, dict) and status.get("state") == "blocked"
            stuck = stuck + 1 if blocked else 0
            if stuck >= DIALOG_LOOKS or time.time() > deadline:
                raise NotDelivered(screen)
            time.sleep(START_POLL)

    def place_cwd(self, place):
        return hc("get", self.terminal or place).get("cwd") or ""

    def attach(self, place):
        """Show the terminal in the app; the way in from a terminal when no window can be asked."""
        try:
            run(argv_of("OKE_HERDR_APP", "herdr-app") + ["do", "agent.focus", "--terminal", place], "herdr-app")
        except HerdrError as e:
            return "%s\nopen it in a terminal: hc attach %s" % (e.message, place)
        return ""

    def close(self, place):
        """End the terminal; the app closes its tab. `place`: its address, None for the one start() made."""
        place = place or self.terminal
        if not place or os.path.isdir(place):
            return  # never started: nothing to close
        hc("kill", place)
        try:
            hc("rm", place)
        except HerdrError:
            pass  # only the ended terminal's record, which the app may have removed already
