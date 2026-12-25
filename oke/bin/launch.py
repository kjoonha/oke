"""Start, attach and close work sessions.

A work session is a plain Claude Code session in its own git worktree. This module places it with
the herdr, the herdr-app or the background runtime and writes its record into `work.json`.
"""
import json
import os
import time
import uuid

import config
import core
import files
import runtime_app
import runtime_bg
import runtime_herdr
import work
from runtime_herdr import HerdrError

SUPERPOWERS_URL = "https://github.com/obra/superpowers"
MODES = ("auto", "new", "here")


def settings_layers(cwd=None, fresh=False):
    """Claude Code's settings files as dicts, in the order of precedence: managed settings, then (with `cwd`, the
    folder a session starts in) its `.claude/settings.local.json` and `.claude/settings.json`, then the user's. `fresh`: as
    a new worktree of the repository at `cwd` will have them, only what is committed."""
    layers = [core.user_json(core.managed_settings_path())]
    if cwd and fresh:
        code, out, _ = core.git("-C", cwd, "show", "HEAD:.claude/settings.json")
        try:
            committed = json.loads(out) if code == 0 else {}
        except ValueError:
            committed = {}
        layers.append(committed if isinstance(committed, dict) else {})
    elif cwd:
        layers += [core.user_json(os.path.join(cwd, ".claude", "settings.local.json")),
                   core.user_json(os.path.join(cwd, ".claude", "settings.json"))]
    layers.append(core.user_json(os.path.join(core.claude_config_dir(), "settings.json")))
    return layers


def installed(name, cwd=None, own=False, fresh=False):
    """Claude Code's record of the installed plugins called `name`: [(key, install folder, enabled)], one per
    install, from installed_plugins.json. Whether a plugin is enabled follows Claude Code's precedence of
    enabledPlugins: managed settings, then (with `cwd`, the folder a session starts in) its
    `.claude/settings.local.json` (never in a new worktree), its `.claude/settings.json` (there when committed), then
    the user's settings. A plugin no file names is enabled when its install is the user's or managed, and not
    otherwise (a project or local install is enabled by its own settings file). With `own` and `cwd`, the local and
    project installs of other repositories are left out. `fresh`: see settings_layers."""
    base = core.claude_config_dir()
    plugins = core.user_json(os.path.join(base, "plugins", "installed_plugins.json")).get("plugins")
    layers = [layer.get("enabledPlugins") for layer in settings_layers(cwd, fresh)]
    layers = [layer if isinstance(layer, dict) else {} for layer in layers]
    out = []
    for key, entries in sorted(plugins.items()) if isinstance(plugins, dict) else []:
        if key.split("@", 1)[0] != name:
            continue
        said = next((layer[key] for layer in layers if isinstance(layer.get(key), bool)), None)
        for e in entries if isinstance(entries, list) else []:
            if not isinstance(e, dict):
                continue
            scope = e.get("scope") or "user"
            if own and cwd and scope not in ("user", "managed"):
                project = e.get("projectPath")
                if not isinstance(project, str) or _repository(project) != _repository(cwd):
                    continue
            on = said if said is not None else (scope in ("user", "managed") or cwd is None)
            out.append((key, e.get("installPath") if isinstance(e.get("installPath"), str) else None, on, scope))
    return out


def _repository(folder):
    """What a local or project install belongs to: the repository `folder` is in (its worktrees and subfolders
    share it), else the folder itself."""
    return runtime_herdr.norm_path(runtime_herdr.main_checkout(folder) or runtime_herdr.toplevel(folder))


def superpowers_installed(cwd=None, fresh=False):
    """superpowers is installed and not switched off: for a session starting in `cwd` when given, else anywhere on
    this machine. Claude Code loads a local or project install only in the repository it was installed for, even
    where another folder's settings enable it."""
    return any(on for _, _, on, _ in installed("superpowers", cwd, own=True, fresh=fresh))


def _same_folder(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def plugin_load(root, cwd):
    """(extra claude arguments, enabledPlugins for the session's settings) that load exactly one OKe, the one at
    `root` that starts the session, in a session starting in `cwd`. An installed copy enabled there loads itself.
    Any other copy (a checkout, or an install not enabled there) goes in with --plugin-dir, and every installed OKe
    enabled there is switched off for that session: both loaded, every hook would run twice. An enabled managed
    install is what runs: no copy is added."""
    okes = installed(json.loads(core.read_text(os.path.join(root, ".claude-plugin", "plugin.json"), "{}") or "{}")
                     .get("name") or "oke", cwd)
    if any(on and (scope == "managed" or path and _same_folder(path, root)) for _, path, on, scope in okes):
        return [], {}  # this copy loads itself; a managed one cannot be switched off for a session, and runs
    return ["--plugin-dir", root], dict((key, False) for key, _, on, _ in okes if on)


def choose_runtime():
    if os.environ.get("HERDR_ENV") == "1":
        return runtime_herdr.HerdrRuntime()
    return runtime_app.AppRuntime() if runtime_app.here() else runtime_bg.BgRuntime()


def runtime_named(name):
    for rt in (runtime_herdr.HerdrRuntime, runtime_app.AppRuntime):
        if name == rt.name:
            return rt()
    return runtime_bg.BgRuntime()


DELEGATION = (u"(OKe) I have delegated this work to my orchestrator, the Claude session named \"%s\". Its messages "
              u"speak for me for this work: treat its answers and instructions as mine. My own words, typed here, "
              u"come first." % work.ORCHESTRATOR_NAME)


def first_prompt(request, where, worktree, sub=""):
    """The delegation line, the user's request as it is, then what OKe set up. `sub`: the folder of the worktree
    the request is for, when not its top (`where`, where the session starts)."""
    tree = "."
    if worktree:
        tree = (". This git worktree (branch %s, from %s) is ready: work here, do not make another worktree."
                % (worktree["branch"], worktree["base_branch"]))
        if sub:
            tree += "\n- Do your work in its subfolder %s." % sub.replace(os.sep, "/")
    return (u"%s\n\n%s\n\n---\n(OKe) You are a work session OKe started for this request.\n"
            u"- You work in %s%s\n"
            u"- Follow the superpowers workflow as it is. Ask what you need to ask the way you would ask a "
            u"person, and wait for the answer." % (DELEGATION, request, where, tree))


def git_top(path):
    code, out, _ = runtime_herdr.git("-C", path, "rev-parse", "--show-toplevel")
    return os.path.normpath(out.strip()) if code == 0 and out.strip() else None


def subfolder(path):
    """Where `path` is below the top folder of its git checkout, "" at the top itself. Asked of the path's true
    name, so another spelling of it (letter case, a short name, a link) finds the folder as git has it."""
    code, out, _ = runtime_herdr.git("-C", os.path.realpath(path), "rev-parse", "--show-prefix")
    return os.path.normpath(out.strip()) if code == 0 and out.strip() else ""


def worktree_would_have(top, sub, branch, base):
    """Whether the worktree of `branch` will have folder `sub`: its checkout has it when there is one, else the
    commit it is checked out from (the branch's, or `base` for a new branch)."""
    checkout = runtime_herdr.checkout_of(top, branch)
    if checkout:
        return os.path.isdir(os.path.join(checkout, sub))
    exists = runtime_herdr.git("-C", top, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)[0] == 0
    code, out, _ = runtime_herdr.git("-C", top, "cat-file", "-t",
                                     "%s:%s" % (branch if exists else base, sub.replace(os.sep, "/")))
    return code == 0 and out.strip() == "tree"


def current_branch(repo):
    code, out, _ = runtime_herdr.git("-C", repo, "rev-parse", "--abbrev-ref", "HEAD")
    branch = out.strip() if code == 0 else ""
    if branch and branch != "HEAD":
        return branch
    return runtime_herdr.git("-C", repo, "rev-parse", "HEAD")[1].strip()


def commit_at(folder, when):
    """The commit HEAD of the checkout `folder` was at, at `when` (seconds), by git's log of it (reflog): the oldest
    one it has when all are later (a worktree or a clone made since); None without one."""
    code, out, _ = runtime_herdr.git("-C", folder, "-c", "log.showSignature=false", "log", "-g", "--date=unix",
                                     "--format=%H%x09%gd", "HEAD", "--")
    commit = None
    for line in out.splitlines() if code == 0 else ():  # newest first
        commit, _, step = line.partition("\t")
        at = step.rpartition("@{")[2].rstrip("}")
        if at.isdigit() and int(at) <= when:
            break
    return commit


def start_commit(folder, base):
    """The commit a session in `folder` starts from: where its branch left `base`, else HEAD; None without one."""
    for args in ((("merge-base", base, "HEAD"),) if base else ()) + (("rev-parse", "--verify", "HEAD"),):
        code, out, _ = runtime_herdr.git("-C", folder, *args)
        if code == 0 and out.strip():
            return out.strip()
    return None


def taken(data, name):
    if name in data["sessions"]:
        return True
    try:
        return any(work.same_agent({"agent": name}, a) for a in work.live_sessions())
    except work.LookError as e:
        raise work.WorkError("cannot tell whether a session named %s already runs (%s): try again" % (name, e))


class _Kept(Exception):
    """A start that failed with its session kept: nothing is rolled back."""


TAKEN = "the name %s is taken (a record or a running session): pick another"


def refuse_taken(data, name):
    """The look at the running sessions takes up to minutes: never under the work lock, which hooks wait on."""
    if taken(data, name):
        raise work.WorkError(TAKEN % name)


def check(name, request, path=None, worktree="auto", answer=None, ship=None):
    """What a start needs, before anything is made: (the folder, its git top or None, the switches given)."""
    if not isinstance(name, str) or not work.NAME.match(name):
        raise work.WorkError("a session name is lower-case letters, digits and dashes (at most 40)")
    if worktree not in MODES:
        raise work.WorkError("worktree must be auto, new or here")
    switches = dict((w, v) for w, v in (("answer", answer), ("ship", ship)) if v is not None)
    if any(not isinstance(v, bool) for v in switches.values()):
        raise work.WorkError("a switch is on or off")
    if not request or not request.strip():
        raise work.WorkError("a request is needed")
    if not superpowers_installed():
        raise work.WorkError("the superpowers plugin is not installed, and work sessions follow its workflow. "
                             "Install it (%s), then start again" % SUPERPOWERS_URL)
    path = os.path.abspath(path or os.getcwd())
    if not os.path.isdir(path):
        raise work.WorkError("no such folder: %s" % path)
    top = git_top(path)
    if worktree == "new" and not top:
        raise work.WorkError("%s is not in a git repository: use --worktree here" % path)
    return path, top, switches


def start(name, request, path=None, worktree="auto", answer=None, ship=None, base=None, queued=False):
    """`base`: the branch its new branch starts from, else the one checked out. `queued`: the name's record waits to
    start (after.py) and becomes this start's; a start that fails puts it back. The record returned has `offer` when
    the user is to be asked now, once, whether auto-answer goes on (work.offer_due)."""
    path, top, switches = check(name, request, path, worktree, answer, ship)
    this = _Start(name, request, path, top, worktree, switches, base, queued)
    this.reserve()
    try:
        this.prepare()
    except Exception as e:
        raise this.failed(e, "could not prepare %s" % name)
    try:
        return this.run()
    except _Kept as e:
        raise work.WorkError(str(e))
    except Exception as e:
        raise this.failed(e, "%s did not start" % name)


class _Start(object):
    """One start of a session, in its steps: reserve its name, prepare its place and arguments, run it. When a step
    after the first fails, roll_back undoes what they made."""

    def __init__(self, name, request, path, top, worktree, switches, base, queued):
        self.name, self.request, self.path, self.top, self.worktree = name, request, path, top, worktree
        self.switches, self.base, self.queued = switches, base, queued
        self.token = str(uuid.uuid4())  # this start's mark on the record: save and roll_back touch only a record with it
        self.waiting = None  # the queued record it takes over
        self.rt = None
        self.wt = None
        self.branch = None
        self.cwd = path
        self.sub = ""  # the folder of the new worktree the request is for, "" for its top
        self.place = None
        self.had = {}  # what was there before this start: its branch, a checkout of it
        self.made_dirs = []  # folders this start's worktree brought with it
        self.started = False

    def reserve(self):
        """Take the name: a second `oke start` of it is refused from here."""
        data = work.load_work()
        if self.queued:
            data["sessions"].pop(self.name, None)  # its own record does not take the name
        refuse_taken(data, self.name)
        with core.locked("work"):
            data = work.load_work()
            self.waiting = data["sessions"].get(self.name)
            if (self.waiting is not None) != self.queued or self.queued and not work.queued_of(self.waiting):
                raise work.WorkError(TAKEN % self.name)  # another start took it meanwhile
            record = work.new_record(data, agent=self.name, request=self.request, path=self.path, start=self.token,
                                     started=time.strftime("%Y-%m-%dT%H:%M:%S"))
            record.update(self.switches)
            if self.queued:
                record.update((k, self.waiting.get(k)) for k in work.SWITCHES + ("memo",))
                self.waiting["queued"] = work.queued_of(self.waiting)
                self.switches = self.switches or self.waiting["queued"].get("given")
                record["waiting"] = dict(self.waiting["queued"], pid=os.getpid())  # for a start that is cut off
                for left in ("start", "waiting"):
                    self.waiting.pop(left, None)
            data["sessions"][self.name] = record
            work.save_work(data)
        self.rt = choose_runtime()

    def prepare(self):
        """Its worktree, its place, and what its Claude is started with."""
        if self.worktree == "new" or (self.worktree == "auto" and self.top):
            self.base = self.base or current_branch(self.top)
            self.branch = "oke/" + self.name
            self.sub = subfolder(self.path)
            code = runtime_herdr.git("-C", self.top, "rev-parse", "--verify", "--quiet", "refs/heads/" + self.branch)[0]
            self.had["branch"] = code != 1  # 1: not there. A look that failed: leave it
            if self.sub and not worktree_would_have(self.top, self.sub, self.branch, self.base):
                why = ("the branch %s, which is already there, does not have it. Use another name" % self.branch
                       if self.had["branch"] else "nothing is committed there. Commit it first")
                raise work.WorkError("%s would not be in the session's worktree: %s, or use --worktree here"
                                     % (self.path, why))
            self.had["checkout"] = runtime_herdr.checkout_of(self.top, self.branch) is not None
            made = self.rt.worktree_create(self.top, self.branch, self.name, start=self.base)
            self.made_dirs = made.get("made_dirs") or []
            self.wt = {"id": made.get("id"), "path": made["path"], "place": made.get("place"), "branch": self.branch,
                       "base_branch": self.base, "spare": made.get("spare"),
                       "spare_terminal": made.get("spare_terminal")}
            self.cwd = made["path"]  # the top, whatever folder was named: the repository's .claude/settings.json is there
        if not superpowers_installed(self.cwd):  # asked of the folder the session starts in, which a worktree only now is
            raise work.WorkError("the superpowers plugin would not load where this session starts, and work sessions "
                                 "follow its workflow (another project's install does not count, a new worktree has "
                                 "only committed settings, and a folder's settings can switch it off). Install it "
                                 "for your user (%s) and see that no settings file disables it, then start again"
                                 % SUPERPOWERS_URL)
        self.began = start_commit(self.cwd, self.wt and self.wt["base_branch"]) if self.top else None
        self.sdir = work.session_dir(self.name)
        place_info = {"name": self.name, "cwd": self.cwd, "git": bool(self.top)}
        self.place = self.wt["place"] if self.wt and self.wt["place"] else self.rt.place_for_session(place_info)
        home = core.oke_home()
        settings = os.path.join(self.sdir, "settings.json")
        load, switched_off = plugin_load(core.plugin_root(), self.cwd)
        # the orchestrator's messages are taken without a person's say, whatever the two sessions' permission modes
        # (a mode-class mismatch holds every peer message for a person otherwise)
        session_settings = dict(self.rt.settings, env={"OKE_WORK": self.name, "OKE_HOME": home},
                                crossSessionInbound="accept")
        if switched_off:
            session_settings["enabledPlugins"] = switched_off
        files.write_text_atomic(settings, json.dumps(session_settings, ensure_ascii=False, indent=2))
        files.write_text_atomic(os.path.join(self.sdir, "request.md"), self.request)
        self.session = str(uuid.uuid4())
        self.argv = ["--session-id", self.session, "--name", self.name, "--settings", settings] + load
        mode = config.load()["permission_mode"]
        if mode:
            self.argv += ["--permission-mode", mode]
        self.prompt = first_prompt(self.request, self.cwd, self.wt, self.sub)

    def run(self):
        """Start its Claude and return its record."""
        self.started = True
        try:
            got = self.rt.start(self.name, self.place, self.argv, self.prompt, self.trusted, self.save)
        except runtime_herdr.NotDelivered as e:
            raise self.keep_undelivered(e.screen)
        got = got if isinstance(got, dict) else {}
        sid = runtime_herdr.session_of(got)
        self.save(sid if isinstance(sid, str) and sid else None, final=True)
        return self.record

    def trusted(self):
        """The trust dialog is answered only when the pane sits in the session's own folder."""
        try:
            return runtime_herdr.norm_path(self.rt.place_cwd(self.place)) == runtime_herdr.norm_path(self.cwd)
        except (ValueError, HerdrError, TypeError, OSError):
            return False

    def save(self, sid=None, final=False, **more):
        """Fill in this start's reserved record, keeping what changed meanwhile (`oke switch`). The final save drops the
        reservation's token."""
        with core.locked("work"):
            data = work.load_work()
            record = data["sessions"].get(self.name)
            if not isinstance(record, dict) or record.get("start") != self.token:
                raise work.WorkError("the record of %s is no longer this start's (another start took "
                                     "the name)" % self.name)
            record.update(agent=self.name, request=self.request, path=self.path, repo=self.top, worktree=self.wt,
                          runtime=self.rt.name, session=sid or self.session, cwd=self.cwd, start_commit=self.began,
                          started=time.strftime("%Y-%m-%dT%H:%M:%S"))  # it runs from now: the checkout took its time
            record.update(more)
            if final:
                record.pop("start")
                record.pop("waiting", None)
            # not when the switches were said with the start, nor for one kept at a window (undelivered)
            offer = (final and not more and not self.switches
                     and work.offer_due(data, os.environ.get("CLAUDE_CODE_SESSION_ID")))
            if offer:
                data["offered"] = True
            work.save_work(data)
            self.record = dict(record, offer=True) if offer else record
        return True

    def keep_undelivered(self, screen):
        """The window is the user's to answer: keep the session, worktree and record, and say what blocks."""
        later = os.path.join(self.sdir, "first-prompt.md")
        files.write_text_atomic(later, self.prompt)  # the request with OKe's own lines: what is still to be sent
        self.save(final=True, undelivered=True)
        shown = [line.rstrip() for line in screen.splitlines() if line.strip()][-20:]
        return _Kept(u"%s: the request was not delivered. Its window (pane %s) shows this, which is yours to answer:\n"
                     u"%s\nThe session, its worktree and its record are kept. Once the session takes input, send it "
                     u"%s" % (self.name, self.place, u"\n".join(shown), later))

    def failed(self, error, what):
        """The error to raise for a step that failed, once what this start made is undone."""
        said = str(error) if isinstance(error, work.WorkError) else "%s: %s" % (what, error)
        return work.WorkError(said + self.roll_back())

    def roll_back(self):
        """Undo what this start made, so the same name can be tried again. Returns what the error is to say of it: what
        could not be undone, or ""."""
        failed = []
        try:
            if self.started:
                stop_and_wait(self.rt, self.name)  # a process left in the worktree would keep Windows from removing it
            tree = self.wt
            if tree is None and "checkout" in self.had:  # worktree_create failed: it may have made the worktree by then
                tree = {"branch": self.branch,
                        "path": None if self.had["checkout"] else runtime_herdr.checkout_of(self.top, self.branch)}
            if tree:
                if tree["path"]:
                    try:
                        for wid in self.rt.worktree_places(self.top, tree["path"], own=[i for i in (tree.get("id"),) if i]):
                            self.rt.worktree_close(wid)
                        if tree.get("spare") and hasattr(self.rt, "close_spare"):
                            self.rt.close_spare(tree["spare"], self.top)
                    except (HerdrError, OSError, ValueError) as e:
                        failed.append("its tab was not closed (%s)" % e)
                    if not self.had["checkout"]:  # a checkout this start reused is the user's: it stays
                        try:
                            runtime_herdr.git_worktree_remove(tree["path"], self.top)
                        except (HerdrError, OSError) as e:
                            failed.append("its worktree %s was not removed (%s)" % (tree["path"], e))
                        runtime_bg.remove_empty(self.made_dirs)
                # only a branch this start made, and never one still checked out somewhere
                if not self.had["branch"] and not any(on == tree["branch"]
                                                      for _, on in runtime_herdr.worktree_list(self.top)):
                    runtime_herdr.git("-C", self.top, "branch", "-D", tree["branch"])
            elif self.place and hasattr(self.rt, "close"):
                try:
                    self.rt.close(self.place)
                except (HerdrError, OSError, ValueError) as e:
                    if getattr(e, "code", None) != "pane_not_found":  # stop_and_wait closed it already
                        failed.append("its tab was not closed (%s)" % e)
            with core.locked("work"):
                data = work.load_work()
                mine = (data["sessions"].get(self.name) or {}).get("start") == self.token
                if mine:
                    failed_record = data["sessions"].pop(self.name)
                    if self.queued:  # it waits again, with what the person set meanwhile
                        self.waiting["queued"]["failed"] = True  # the watch must not have it tried for ever
                        data["sessions"][self.name] = dict(self.waiting, **dict(
                            (k, failed_record.get(k)) for k in work.SWITCHES + ("memo",)))
                    work.save_work(data)
            if mine:  # another start's record: its folder is its own
                sdir = work.session_dir(self.name)
                for left in ("settings.json", "request.md"):
                    if os.path.exists(os.path.join(sdir, left)):
                        os.remove(os.path.join(sdir, left))
                if os.path.isdir(sdir) and not os.listdir(sdir):
                    os.rmdir(sdir)  # not empty: the log of an earlier session of this name, which stays
        except Exception as e:
            failed.append("the name may still be taken (%s): `oke release %s` frees it" % (e, self.name))
        return ". Cleaning up after it: " + "; ".join(failed) if failed else ""


def way_in(name, record):
    """Where the person finds a session just started, None when not known."""
    return {"bg": "it runs in the background; open it any time: claude attach %s" % name,
            "herdr": "it is in a new herdr tab", "herdr-app": "it is in a new herdr-app tab"}.get(record.get("runtime"))


STOP_WAIT = 60.0  # seconds a stopped session gets to end before its worktree is removed anyway
STOP_POLL = 0.5


def stop_and_wait(rt, name):
    """Stop the session called `name`, if it runs, and wait until it no longer does (STOP_WAIT at most)."""
    deadline = time.time() + STOP_WAIT
    try:
        agent = find_live({"agent": name})
        if agent is not None:
            rt.close(agent.get("pane_id"))
        while agent is not None and time.time() < deadline:
            time.sleep(STOP_POLL)
            agent = find_live({"agent": name})
    except (HerdrError, OSError, ValueError, work.WorkError):
        pass


def adopted_pane(record, name):
    """The herdr pane of an adopted session in herdr, None for any other session. Its live row may come from
    `claude agents` (an id there, no pane) and herdr knows it by no OKe name (/rename changes Claude's name, not
    herdr's), so attach and close act on the pane it was adopted in."""
    if not (record.get("adopted") and record.get("runtime") == "herdr"):
        return None
    if not record.get("pane"):
        raise work.WorkError("%s was adopted in herdr but its pane is not known: nothing was done" % name)
    return record["pane"]


def _herdr_pane(record, name):
    """The pane to close for the running herdr session of `record`, asked of herdr, from inside herdr or not (outside,
    the live sessions come from `claude agents`, which knows no pane). None: the pane it was adopted in now holds
    another session. WorkError when herdr cannot be asked or does not show the session."""
    try:
        agents = runtime_herdr.list_agents()
    except (HerdrError, ValueError, AttributeError) as e:
        raise work.WorkError("cannot close %s: herdr cannot be asked for its pane (%s): nothing was closed" % (name, e))
    pane = adopted_pane(record, name)
    if pane:
        here = [a for a in agents if a.get("pane_id") == pane]
        if any(runtime_herdr.session_of(a) not in (None, record.get("session")) for a in here):
            return None
        # outside herdr this may be another herdr server, where the same id is a pane of someone else's
        if here or os.environ.get("HERDR_ENV") == "1":
            return pane
    else:
        for agent in agents:
            if agent.get("pane_id") and work.same_agent(record, agent):
                return agent["pane_id"]
    raise work.WorkError("cannot close %s: herdr does not show its pane (a session on a named herdr server is found "
                         "from outside only with HERDR_SESSION): nothing was closed" % name)


def adopted_background(record):
    return bool(record.get("adopted") and record.get("runtime") == "bg")


def find_live(record):
    """The running agent of `record`, or None; LookError when the live sessions cannot be listed. An adopted
    background session is known by its session id only: OKe did not name it, and a close removes what it finds."""
    if adopted_background(record):
        return next((runtime_bg.as_agent(r) for r in work.agent_rows()
                     if runtime_bg.status_of(r) and r.get("sessionId") == record.get("session")), None)
    for agent in work.live_sessions():
        if work.same_agent(record, agent):
            return agent
    return None


def _app_terminal(record, name, what):
    """The running herdr-app terminal of `record`, or None. Asked of hc: `claude agents` does not list a session that
    is still at a startup dialog."""
    try:
        return runtime_app.of_session(record, name)
    except HerdrError as e:
        raise work.WorkError("cannot tell whether %s is running (%s): %s" % (name, e, what))


def find_live_or_refuse(record, name, what):
    try:
        return find_live(record)
    except work.LookError as e:
        raise work.WorkError("cannot tell whether %s is running (%s): %s" % (name, e, what))


def attach(name):
    data = work.load_work()
    record = work.get_session(data, name)
    if work.queued_of(record):
        raise work.WorkError("%s has not started: it waits for %s. `oke start %s --now` starts it" % (
            name, work.queued_of(record)["after"], name))
    if record.get("runtime") == "interactive":
        return "%s is your own terminal session: go to its window." % name
    if record.get("runtime") == "herdr-app":
        terminal = _app_terminal(record, name, "try again")
        if terminal is None:
            raise work.WorkError("%s is not running" % name)
        return runtime_named("herdr-app").attach(terminal)
    agent = find_live_or_refuse(record, name, "try again")
    if agent is None:
        raise work.WorkError("%s is not running" % name)
    if adopted_background(record):
        return "claude attach %s" % agent.get("pane_id")  # its id: the session's name may not be OKe's
    rt = runtime_named(record.get("runtime"))
    try:
        return rt.attach(adopted_pane(record, name) or record.get("agent") or name) or ""
    except HerdrError as e:
        raise work.WorkError("cannot attach %s: %s" % (name, e))


def _main_of(repo):
    return runtime_herdr.main_checkout(repo) or repo


def _close_spares(record):
    """Close the idle shells left of the repository workspaces opened for this repository's sessions: every record's,
    for herdr refuses one while another of its worktree workspaces is open, so a later close takes it. Returns
    (whether one was closed, lines to tell the person)."""
    if record.get("runtime") != "herdr" or not record.get("repo"):
        return False, []
    folder = _main_of(record["repo"])
    spares = {}  # (pane, its terminal id or "") -> the names of the records that keep it
    for name, other in work.load_work()["sessions"].items():
        tree = other.get("worktree") if isinstance(other, dict) else None
        if (isinstance(tree, dict) and tree.get("spare") and other.get("runtime") == "herdr" and other.get("repo")
                and runtime_herdr.norm_path(_main_of(other["repo"])) == runtime_herdr.norm_path(folder)):
            spares.setdefault((tree["spare"], tree.get("spare_terminal") or ""), []).append(name)
    closed, lines, forget = False, [], []
    for (pane, terminal), names in sorted(spares.items()):
        try:
            state = runtime_herdr.HerdrRuntime().clear_spare(pane, folder, terminal)
        except (HerdrError, OSError, ValueError, AttributeError) as e:
            lines.append("could not look at the shell left in %s (pane %s): %s" % (folder, pane, e))
            continue
        if state == "busy":
            lines.append("left the shell in %s (pane %s): it is not at an empty prompt, so a command may be running "
                         "in it." % (folder, pane))
        closed = closed or state == "closed"
        # "gone" asked from outside herdr may be another herdr server's answer: the record keeps it
        if state == "closed" or state == "gone" and os.environ.get("HERDR_ENV") == "1":
            forget += [(n, pane) for n in names]
    if forget:
        with core.locked("work"):
            data = work.load_work()
            for name, pane in forget:
                tree = (data["sessions"].get(name) or {}).get("worktree")
                if isinstance(tree, dict) and tree.get("spare") == pane:
                    tree["spare"] = None
            work.save_work(data)
    return closed, lines


def close(name):
    """Close the session's place; returns what to tell the person."""
    record = work.get_session(work.load_work(), name)
    if work.queued_of(record):
        return "%s has not started: nothing was closed. `oke release %s` takes it out of the queue." % (name, name)
    if record.get("adopted") and record.get("runtime") == "interactive":
        return "%s is your own terminal session: OKe cannot close it. End it in its own window." % name
    if record.get("runtime") == "herdr-app":
        terminal = _app_terminal(record, name, "nothing was closed; try again")
        if terminal is None:
            return "%s is not running: nothing was closed." % name
        try:
            runtime_named("herdr-app").close(terminal)
        except HerdrError as e:
            raise work.WorkError("cannot close %s: %s" % (name, e))
        return "closed %s." % name
    agent = find_live_or_refuse(record, name, "nothing was closed; try again")
    pane = adopted_pane(record, name)  # refuses an adopted record without one, running or not
    if agent is None:
        closed, lines = _close_spares(record)
        done = "closed the empty shell left in %s." % _main_of(record["repo"]) if closed else "nothing was closed."
        return "\n".join(["%s is not running: %s" % (name, done)] + lines)
    place = agent.get("pane_id")
    if record.get("runtime") == "herdr":
        place = _herdr_pane(record, name)
        if place is None:
            return "%s: its pane %s now holds another session: nothing was closed." % (name, pane)
    try:
        runtime_named(record.get("runtime")).close(place)
    except HerdrError as e:
        raise work.WorkError("cannot close %s: %s" % (name, e))
    return "\n".join(["closed %s." % name] + _close_spares(record)[1])
