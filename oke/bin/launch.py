"""Start, attach, close and clean work sessions.

A work session is a plain Claude Code session in its own git worktree. This module places it with
the herdr or the background runtime, writes its record into `work.json` and tears it down again.
"""
import json
import os
import shutil
import time
import uuid

import core
import files
import runtime_bg
import runtime_herdr
import work
from runtime_herdr import HerdrError

SUPERPOWERS_URL = "https://github.com/obra/superpowers"
SIZES = ("small", "normal", "large")
REMOVE_WAIT = 10.0  # seconds a worktree removal is tried again while Windows still holds the folder
REMOVE_POLL = 0.5
# what git says when Windows still holds a file of the folder (a closed session's processes take seconds to go)
HELD = ("permission denied", "being used by another process", "directory not empty")
MODES = ("auto", "new", "here")


def superpowers_installed():
    """superpowers is installed when installed_plugins.json has a `superpowers@...` key that settings.json
    does not switch off."""
    base = core.claude_config_dir()
    installed = core.user_json(os.path.join(base, "plugins", "installed_plugins.json"))
    plugins = installed.get("plugins")
    if not isinstance(plugins, dict):
        return False
    enabled = core.user_json(os.path.join(base, "settings.json")).get("enabledPlugins")
    if not isinstance(enabled, dict):
        enabled = {}
    return any(k.startswith("superpowers@") and enabled.get(k) is not False for k in plugins)


def installed_copy(root):
    """Whether `root` is a plugin Claude Code installed (under <claude config dir>/plugins/)."""
    plugins = os.path.normcase(os.path.realpath(os.path.join(core.claude_config_dir(), "plugins")))
    here = os.path.normcase(os.path.realpath(root))
    return here.startswith(plugins + os.sep)


def choose_runtime():
    if os.environ.get("HERDR_ENV") == "1":
        return runtime_herdr.HerdrRuntime()
    return runtime_bg.BgRuntime()


def runtime_named(name):
    return runtime_herdr.HerdrRuntime() if name == "herdr" else runtime_bg.BgRuntime()


def first_prompt(request, where, size, worktree):
    tree = ""
    if worktree:
        tree = (" This git worktree (branch %s, from %s) is ready: work here, do not make another worktree."
                % (worktree["branch"], worktree["base_branch"]))
    if size:
        size_line = "Size: %s (set by whoever started you)." % size
    else:
        size_line = "Judge the size once you have read the code, say it in one line, and go on."
    return (u"%s\n\n---\n(OKe) You are a work session OKe started for this request.\n"
            u"- You work in %s.%s\n- %s\n"
            u"- Follow the superpowers workflow as it is. Ask what you need to ask the way you would ask a "
            u"person, and wait for the answer." % (request, where, tree, size_line))


def git_top(path):
    code, out, _ = runtime_herdr.git("-C", path, "rev-parse", "--show-toplevel")
    return os.path.normpath(out.strip()) if code == 0 and out.strip() else None


def current_branch(repo):
    code, out, _ = runtime_herdr.git("-C", repo, "rev-parse", "--abbrev-ref", "HEAD")
    branch = out.strip() if code == 0 else ""
    if branch and branch != "HEAD":
        return branch
    return runtime_herdr.git("-C", repo, "rev-parse", "HEAD")[1].strip()


def real(path):
    return runtime_herdr.norm_path(path)


def taken(data, name):
    if name in data["sessions"]:
        return True
    try:
        return any(work.same_agent({"agent": name}, a) for a in work.live_sessions())
    except work.LookError as e:
        raise work.WorkError("cannot tell whether a session named %s already runs (%s): try again" % (name, e))


def start(name, request, path=None, worktree="auto", size=None, level=None, handoff=None):
    if not isinstance(name, str) or not work.NAME.match(name):
        raise work.WorkError("a session name is lower-case letters, digits and dashes (at most 40)")
    if worktree not in MODES:
        raise work.WorkError("worktree must be auto, new or here")
    if size is not None and size not in SIZES:
        raise work.WorkError("size must be small, normal or large")
    if level is not None:
        work.check_level(level)
    if handoff is not None and not isinstance(handoff, bool):
        raise work.WorkError("handoff must be on or off")
    if not request or not request.strip():
        raise work.WorkError("a request is needed")
    if not superpowers_installed():
        raise work.WorkError("the superpowers plugin is not installed, and work sessions follow its workflow. "
                             "Install it (%s), then start again" % SUPERPOWERS_URL)
    path = os.path.abspath(path or os.getcwd())
    if not os.path.isdir(path):
        raise work.WorkError("no such folder: %s" % path)
    taken_msg = "the name %s is taken (a record or a running session): pick another" % name
    # the look at the running sessions takes up to minutes: never under the work lock, which hooks wait on
    if taken(work.load_work(), name):
        raise work.WorkError(taken_msg)
    token = str(uuid.uuid4())  # this start's mark on the record: save and roll_back touch only a record with it
    with core.locked("work"):
        data = work.load_work()
        if name in data["sessions"]:  # another start took it meanwhile
            raise work.WorkError(taken_msg)
        # the name is reserved from here: a second `oke start` of it is refused
        record = work.new_record(data, agent=name, request=request, path=path, start=token,
                                 started=time.strftime("%Y-%m-%dT%H:%M:%S"))
        if level is not None:
            record["level"] = level
        if handoff is not None:
            record["handoff"] = handoff
        data["sessions"][name] = record
        work.save_work(data)
    top = git_top(path)
    if worktree == "new" and not top:
        raise work.WorkError("%s is not in a git repository: use --worktree here" % path)
    rt = choose_runtime()
    wt = None
    cwd = path
    place = None
    had = {}  # what was there before this start: its branch, a checkout of it

    def roll_back():
        """Undo what this start made, so the same name can be tried again."""
        try:
            if wt:
                try:
                    for wid in rt.worktree_places(top, wt["path"], own=[i for i in (wt.get("id"),) if i]):
                        rt.worktree_close(wid)
                    if wt.get("spare") and hasattr(rt, "close_spare"):
                        rt.close_spare(wt["spare"], top)
                except (HerdrError, OSError, ValueError):
                    pass
                if not had["checkout"]:  # a checkout this start reused is the user's: it stays
                    try:
                        runtime_herdr.git_worktree_remove(wt["path"], top)
                    except (HerdrError, OSError):
                        pass
                # only a branch this start made, and never one still checked out somewhere
                if not had["branch"] and not any(on == wt["branch"] for _, on in runtime_herdr.worktree_list(top)):
                    runtime_herdr.git("-C", top, "branch", "-D", wt["branch"])
            elif place and hasattr(rt, "close"):
                try:
                    rt.close(place)
                except (HerdrError, OSError, ValueError):
                    pass
            with core.locked("work"):
                data = work.load_work()
                mine = (data["sessions"].get(name) or {}).get("start") == token
                if mine:
                    data["sessions"].pop(name)
                    work.save_work(data)
            if mine:  # another start's record: its folder is its own
                shutil.rmtree(work.session_dir(name), ignore_errors=True)
        except Exception:
            pass

    try:
        if worktree == "new" or (worktree == "auto" and top):
            base = current_branch(top)
            branch = "oke/" + name
            had["branch"] = runtime_herdr.git("-C", top, "rev-parse", "--verify", "--quiet",
                                              "refs/heads/" + branch)[0] == 0
            had["checkout"] = runtime_herdr.checkout_of(top, branch) is not None
            made = rt.worktree_create(top, branch, name, start=base)
            wt = {"id": made.get("id"), "path": made["path"], "place": made.get("place"), "branch": branch,
                  "base_branch": base, "spare": made.get("spare")}
            cwd = made["path"]
        sdir = work.session_dir(name)
        place_info = {"name": name, "cwd": cwd, "git": bool(top)}
        place = wt["place"] if wt and wt["place"] else rt.place_for_session(place_info)
        home = core.oke_home()
        settings = os.path.join(sdir, "settings.json")
        files.write_text_atomic(settings, json.dumps({"env": {"OKE_WORK": name, "OKE_HOME": home}},
                                                     ensure_ascii=False, indent=2))
        files.write_text_atomic(os.path.join(sdir, "request.md"), request)
        session = str(uuid.uuid4())
        argv = ["--session-id", session, "--name", name, "--settings", settings]
        if not installed_copy(core.plugin_root()):
            # a checkout or --plugin-dir copy: the session loads this OKe, the one that started it. An installed copy
            # (under <claude config>/plugins/) loads itself in every session; passing it again would load it twice.
            argv += ["--plugin-dir", core.plugin_root()]
        mode = core.load_config().get("permission_mode")
        if mode:
            argv += ["--permission-mode", mode]
        prompt = first_prompt(request, cwd, size, wt)
    except Exception as e:
        roll_back()
        if isinstance(e, work.WorkError):
            raise
        raise work.WorkError("could not prepare %s: %s" % (name, e))

    box = {}

    def trusted():
        """The trust dialog is answered only when the pane sits in the session's own folder."""
        try:
            return real(rt.place_cwd(place)) == real(cwd)
        except (ValueError, HerdrError, TypeError, OSError):
            return False

    def save(sid=None, final=False):
        """Fill in this start's reserved record, keeping what changed meanwhile (`oke level`, `oke handoff`, a
        warning). The final save drops the reservation's token."""
        with core.locked("work"):
            data = work.load_work()
            record = data["sessions"].get(name)
            if not isinstance(record, dict) or record.get("start") != token:
                raise work.WorkError("the record of %s is no longer this start's (another start or a clean took "
                                     "the name)" % name)
            record.update(agent=name, request=request, path=path, repo=top, worktree=wt, runtime=rt.name,
                          session=sid or session, cwd=cwd)
            if final:
                record.pop("start")
            work.save_work(data)
            box["record"] = record
        return True

    try:
        got = rt.start(name, place, argv, prompt, trusted, save)
        got = got if isinstance(got, dict) else {}
        sid = runtime_herdr.session_of(got)
        save(sid if isinstance(sid, str) and sid else None, final=True)
    except Exception as e:
        roll_back()
        if isinstance(e, work.WorkError):
            raise
        raise work.WorkError("%s did not start: %s" % (name, e))
    return box["record"]


def find_live(record):
    """The running agent of `record`, or None; LookError when the live sessions cannot be listed."""
    for agent in work.live_sessions():
        if work.same_agent(record, agent):
            return agent
    return None


def find_live_or_refuse(record, name, what):
    try:
        return find_live(record)
    except work.LookError as e:
        raise work.WorkError("cannot tell whether %s is running (%s): %s" % (name, e, what))


def attach(name):
    data = work.load_work()
    record = work.get_session(data, name)
    if find_live_or_refuse(record, name, "try again") is None:
        raise work.WorkError("%s is not running" % name)
    rt = runtime_named(record.get("runtime"))
    try:
        return rt.attach(record.get("agent") or name) or ""
    except HerdrError as e:
        raise work.WorkError("cannot attach %s: %s" % (name, e))


def close(name):
    record = work.get_session(work.load_work(), name)
    agent = find_live_or_refuse(record, name, "nothing was closed; try again")
    if agent is None:
        return
    try:
        runtime_named(record.get("runtime")).close(agent.get("pane_id"))
    except HerdrError as e:
        raise work.WorkError("cannot close %s: %s" % (name, e))


def remove_worktree(path, repo):
    """git_worktree_remove, tried again for REMOVE_WAIT seconds while Windows still holds the folder. git deletes
    the files and its own record before it fails on the folder, so once the folder has no .git entry (or git says it
    is not a working tree) only the empty folder is left: it is taken away when it can be, and git's record dropped."""
    deadline = time.time() + REMOVE_WAIT
    while os.path.exists(os.path.join(path, ".git")):
        try:
            runtime_herdr.git_worktree_remove(path, repo)
            return
        except HerdrError as e:
            text = e.message.lower()
            if "is not a working tree" in text:
                break
            if not any(m in text for m in HELD) or time.time() >= deadline:
                raise
        time.sleep(REMOVE_POLL)
    try:
        os.rmdir(path)
    except OSError:
        pass
    runtime_herdr.forget_worktree(repo, path)


def _status(path):
    code, status, err = runtime_herdr.git("-C", path, "status", "--porcelain", "-uall", "--ignored")
    if code != 0:
        raise work.WorkError("cannot tell what is in %s: %s" % (path, err.strip()))
    return [l for l in status.splitlines() if l.strip()]


def clean(name, force_branch=False, discard_ignored=False):
    """Remove session `name`: its worktree (only when nothing in it is uncommitted or never committed), its
    branch (only when merged into its base), its record and its folder. `discard_ignored` (the user's call, never
    the orchestrator's) first deletes the files git ignores when they are all that is left."""
    data = work.load_work()
    record = work.get_session(data, name)
    if find_live_or_refuse(record, name, "nothing was removed; try again") is not None:
        raise work.WorkError("%s is still running: close it first (oke close %s)" % (name, name))
    wt = record.get("worktree") if isinstance(record.get("worktree"), dict) else None
    out = {"worktree_removed": False, "branch_deleted": False, "branch": wt and wt.get("branch")}
    if wt and wt.get("path") and os.path.isdir(wt["path"]):
        # no .git entry: git already removed the checkout (a removal Windows interrupted), and `git -C` would climb
        # into the main checkout and judge its files
        checkout = os.path.exists(os.path.join(wt["path"], ".git"))
        status = _status(wt["path"]) if checkout else []
        only_ignored = bool(status) and all(l.startswith("!! ") for l in status)
        if only_ignored and discard_ignored:
            code, _, err = runtime_herdr.git("-C", wt["path"], "clean", "-f", "-d", "-X")
            if code != 0:
                raise work.WorkError("could not delete the ignored files in %s: %s" % (wt["path"], err.strip()))
            status = _status(wt["path"])
        if status:
            hint = (" Only files git ignores are left: `oke clean %s --discard-ignored` deletes them (your call)."
                    % name if all(l.startswith("!! ") for l in status) else "")
            raise work.WorkError("%s has files that were never committed (the ignored ones included); nothing was "
                                 "removed. Commit them, or move or delete them by hand, then run clean again.%s\n%s"
                                 % (wt["path"], hint, "\n".join(status)))
        repo = record.get("repo") or runtime_herdr.main_checkout(wt["path"])
        rt = runtime_named(record.get("runtime"))
        try:
            own = [i for i in (wt.get("id"),) if i]
            for wid in rt.worktree_places(repo, wt["path"], own=own):
                rt.worktree_close(wid)
            if wt.get("spare") and hasattr(rt, "close_spare"):
                rt.close_spare(wt["spare"], repo)
            remove_worktree(wt["path"], repo)
        except HerdrError as e:
            raise work.WorkError("could not remove the worktree %s: %s" % (wt["path"], e))
        out["worktree_removed"] = True
    if wt and wt.get("branch"):
        repo = record.get("repo") or ""
        git = runtime_herdr.git
        if repo:
            runtime_herdr.forget_missing(repo, wt["branch"])  # a folder deleted by hand would block the delete
        if repo and git("-C", repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + wt["branch"])[0] == 0:
            merged = git("-C", repo, "merge-base", "--is-ancestor", wt["branch"],
                         wt.get("base_branch") or "HEAD")[0] == 0
            if merged or force_branch:
                out["branch_deleted"] = git("-C", repo, "branch", "-D", wt["branch"])[0] == 0
    with core.locked("work"):
        data = work.load_work()
        data["sessions"].pop(name, None)
        work.save_work(data)
    shutil.rmtree(work.session_dir(name), ignore_errors=True)
    return out
