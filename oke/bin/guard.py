"""What is always the person's to allow, judged from a permission request itself. Python 3.8 or later.

The orchestrator may answer a work session's permission dialogs, but not every one: a file tool that reaches outside
the worktree, and a shell command that cannot be undone, reaches outside, installs globally or sends something out.
reason() names why, before the hook holds the dialog (hooks.py) and before an `allow` is written (work.answer). It
reads the command and runs nothing: a script or an alias can hide anything, so the orchestrator still judges the rest.
"""
import os
import posixpath
import re
import shlex

import core
import runtime_herdr

PATH_KEYS = {"Edit": ("file_path",), "MultiEdit": ("file_path",), "Write": ("file_path",),
             "NotebookEdit": ("notebook_path",), "Read": ("file_path", "path"),
             "Glob": ("path",), "Grep": ("path",)}


def _absolute(path, windows):
    if path.startswith("~"):
        return True  # a home path: never under the worktree (outside_worktree judges it as it is)
    if windows:
        return bool(re.match(r"^[a-z]:/", path)) or path.startswith("/")
    return path.startswith("/")


def _as_named(path, windows):
    """`path` for the file system: unlike core.normalize_path it keeps the letters' case (str.lower() does not fold
    case as the file system does) and, off Windows, a `\\` in a name."""
    return core.native_path(path.replace("\\", "/"), True) if windows else path


def outside_worktree(tool_name, tool_input, root, windows=None):
    """Whether a file tool reaches outside `root`, by the path as written or by where its links (symlinks, junctions)
    land; a relative path is read from `root`. Not asked of Bash and other tools."""
    if not isinstance(tool_input, dict):
        return False
    values = (tool_input.get(key) for key in PATH_KEYS.get(tool_name, ()))
    return any(outside(v, root, windows) for v in values if isinstance(v, str) and v.strip())


def outside(value, root, windows=None):
    """Whether path `value` is outside `root`, or its links lead there."""
    if windows is None:
        windows = os.name == "nt"
    if not root:
        return False
    base = posixpath.normpath(core.normalize_path(root, windows))
    p = core.normalize_path(value, windows)
    if not _absolute(p, windows):
        p = base.rstrip("/") + "/" + p
    short = posixpath.normpath(p)
    if short != base and not short.startswith(base.rstrip("/") + "/"):
        return True
    # links can be followed only on the system the paths belong to. Both readings: a tool may drop `..` before
    # it opens the path, while the system follows a link first and then goes up (not on Windows).
    if windows == (os.name == "nt"):
        full = _as_named(value, windows)
        if not _absolute(core.normalize_path(value, windows), windows):
            full = _as_named(root, windows).rstrip("/") + "/" + full
        real = runtime_herdr.norm_path(_as_named(root, windows))
        return not all(runtime_herdr.path_inside(q, real) for q in (full, posixpath.normpath(full)))
    return False


SHELL_TOOLS = ("Bash", "PowerShell")
SHELLS = ("sh", "bash", "zsh", "dash", "ksh")
UNDONE, OUT, GLOBAL, SENT = ("it cannot be undone", "it reaches outside the worktree", "it installs for the whole computer",
                            "it sends something out")
SHIP = "auto-ship is off"
HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2[ \t]*$", re.S | re.M)
READS_SHELL = re.compile(r"(?:^|[\s;|&(/])(?:%s)(?=\s|$)" % "|".join(SHELLS))
# started before a command, with options of their own: what follows them is the command
WRAPPERS = ("command", "exec", "nohup", "time", "env", "nice", "timeout", "xargs", "stdbuf", "then", "do", "else", "if",
            "while", "until", "!", "{", "builtin", "setsid", "ionice", "caffeinate", "chronic", "watch", "npx", "bunx")
# their options that take the next word
WRAPPER_VALUE = {"env": ("-u", "--unset", "-C", "--chdir"), "nice": ("-n", "--adjustment"),
                 "timeout": ("-s", "--signal", "-k", "--kill-after"), "stdbuf": ("-i", "-o", "-e"),
                 "time": ("-f", "-o", "--format", "--output"), "exec": ("-a",),
                 "ionice": ("-c", "--class", "-n", "--classdata"), "caffeinate": ("-t", "-w"),
                 "watch": ("-n", "--interval"), "npx": ("-p", "--package"),
                 "xargs": ("-n", "-I", "-L", "-P", "-s", "-d", "-E", "-a", "--max-args", "--max-lines", "--max-procs",
                           "--max-chars", "--delimiter", "--arg-file", "--process-slot-var")}
SPLIT = {"env": ("-S", "--split-string"), "npx": ("-c", "--call")}  # whose value is the command
PYTHON = re.compile(r"^(?:python[\d.]*|py)$")
GH_VALUE = ("-R", "--repo", "--hostname")
NPM_VALUE = ("--prefix", "--workspace", "--filter", "--registry", "--tag", "--otp", "--access", "--cwd", "--dir", "-C")
SHORT_WORKSPACE = {"npm": ("-w",), "pnpm": ("-F",)}  # pnpm's -w takes no value
ESCAPED = re.compile(r"(?<!\\)((?:\\\\)*)\\([;()])")
END = "\x02"  # what an escaped ; becomes: a word of the command (find's), not the end of it
# git options that take the next word
GIT_VALUE = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path")
REMOVE = ("rm", "rmdir", "unlink", "shred", "remove-item", "ri", "del", "erase", "rd")


def reason(tool, tool_input, root, ship=True):
    """Why this permission is the person's, in a few words, or None: the orchestrator may answer it. `root`: the
    session's worktree or folder; `ship`: its auto-ship switch."""
    if outside_worktree(tool, tool_input, root):
        return OUT
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if tool not in SHELL_TOOLS or not isinstance(command, str):
        return None
    if tool == "PowerShell":
        command = command.replace("\\", "/")
    return _shell(command, root, ship)


def _shell(text, root, ship, depth=0, start=""):
    """`start`: the folder it runs in, None for one not known; else the worktree."""
    if depth > 5:
        return None
    text = ESCAPED.sub(lambda m: m.group(1) + (END if m.group(2) == ";" else "\x01"), text)
    def heredoc(m):  # the text it gives is no command, unless a shell reads it
        line = text[:m.start()].rsplit("\n", 1)[-1] + m.group(3)
        return m.group(0) if READS_SHELL.search(line) else m.group(3)
    text = HEREDOC.sub(heredoc, text)
    here = root if start == "" else start  # the folder a relative path is read from; None once a `cd` went where the text does not say
    before = []  # the command whose output the next one reads
    for words, piped in _commands(text):
        if piped == "<(" and (_unwrap(before)[0] or [""])[0] in SHELLS + ("source", "."):
            why = _shell(_printed(_unwrap(words)[0]), root, ship, depth + 1, here)
            if why:
                return why
        fed, name = before if piped is True else [], (_unwrap(words)[0] or [""])[0]
        before = fed if piped is True and name in ("tee", "cat") else words  # they hand it on
        for word in words:  # a command inside a word: "$(...)" or `...`
            for inner in re.findall(r"\$\((.*)\)|`([^`]*)`", word, re.S):
                why = _shell(inner[0] or inner[1], root, ship, depth + 1)
                if why:
                    return why
        words, wrapped = _unwrap(words)
        if not words:
            continue
        if words[0] in ("cd", "pushd", "set-location"):
            here = _enter(here, [w for w in words[1:] if w != "--"])
            continue
        why = _judge(words, root, here, ship, wrapped, depth)
        if not why and words[0] in SHELLS and _reads_input(words[1:]):
            why = _shell(_printed(_unwrap(fed)[0]), root, ship, depth + 1, here)
        if why:
            return why
    return None


def _printed(words):
    """What `echo` or `printf` with these words prints, as far as the text shows, "" for another command."""
    if words[:1] == ["echo"]:
        words = words[1:]
        while words and re.match(r"^-[neE]+$", words[0]):
            words = words[1:]
        text = " ".join(words)
    elif words[:1] == ["printf"] and words[1:]:
        given = " ".join(words[2:])
        text = re.sub(r"%[sb]", lambda m: given, words[1], count=1) if re.search(r"%[sb]", words[1]) else words[1]
    else:
        return ""
    return text.replace("\\n", "\n")


def _judge(words, root, here, ship, wrapped, depth):
    """The reason for one command, its wrappers taken off."""
    if any(w in ("-C", "--chdir") for w in wrapped):
        here = None  # env runs it elsewhere
    if words[0] in SHELLS or words[0] == "eval":
        inner = words[1:] if words[0] == "eval" else _after_c(words[1:])
        return _shell(" ".join(inner), root, ship, depth + 1, here) if inner else None
    if words[0] == "find":
        return _find(words[1:], root, here, ship, depth)
    return _simple(words, root, here, ship, wrapped)


def _find(args, root, here, ship, depth):
    """find deletes under the folders it starts from, and runs commands of its own."""
    while args and args[0] in ("-L", "-H", "-P"):
        args = args[1:]
    n = next((i for i, a in enumerate(args) if a.startswith(("-", "!", "\x01"))), len(args))
    starts, runs = args[:n] or ["."], []
    for i, a in enumerate(args):
        if a in ("-exec", "-execdir", "-ok", "-okdir"):
            end = next((j for j in range(i + 1, len(args)) if args[j] in (END, "+")), len(args))
            runs.append(_unwrap(args[i + 1:end]) + (a in ("-execdir", "-okdir"),))
    if "-delete" in args or any(words and words[0] in REMOVE for words, _, _ in runs):
        why = _remove(["-r"] + starts, root, here, False, whole=False)
        if why:
            return why
    for words, wrapped, there in runs:
        given = [w for w in words if "{}" not in w]  # what it finds is under the starts, judged above
        why = _judge(given, root, None if there else here, ship, wrapped, depth) if given else None
        if why:
            return why
    return None


def _commands(text):
    """The simple commands of a shell text: [(its words with the quotes taken off, whether it reads the output of the
    one before; "<(" when that one reads its)]. The text of `bash <<< text` reads as `bash -c text`."""
    lexer = shlex.shlex(text.replace("\\\n", " ").replace("\n", " ; "), posix=True, punctuation_chars="();<>|&")
    lexer.commenters = ""
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:  # an open quote: read it roughly rather than not at all
        tokens = re.findall(r"[;|&()]+|[^\s;|&()'\"]+", text.replace("\n", " ; "))
    out, words, skip, piped, given = [], [], None, False, None

    def read():  # what a shell is given as its input is its commands
        name = _unwrap(words)[0]
        if given and name[:1] and name[0] in SHELLS and _reads_input(name[1:]):
            return [name[0], "-c", given] + name[1:]  # what follows is only looked at for a $(...)
        return ["echo", given] if given and name == ["cat"] else words
    for token in tokens:
        if not token:  # an empty argument, ""
            if not skip:
                words.append(token)
            skip = None
        elif set(token) <= set("<>&") and not set(token) <= set("&"):
            if words and words[-1].isdigit():
                words.pop()  # the 2 of 2>
            skip = token  # what follows is a file, not an argument
        elif set(token) <= set("();<>|&"):  # <( and >( too: a command of its own
            out.append((read(), piped))
            words, piped, given = [], token if token == "<(" else token in ("|", "|&"), None
            skip = token[-1] if token[-1] in "<>" else None  # `(...)>file`
        elif skip:
            given = token if skip == "<<<" else given
            skip = None
        else:
            words.append(token)
    return [(w, p) for w, p in out + [(read(), piped)] if w]


def _name(word):
    """The program `word` names: /usr/bin/git and git.exe are git."""
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _unwrap(words):
    """(the command itself, its name without a folder; the wrappers taken off it and their options)."""
    wrapped = []
    while words:
        if re.match(r"^\w+=", words[0]):
            words = words[1:]
        elif _name(words[0]) in WRAPPERS:
            wrapper = _name(words[0])
            wrapped.append(wrapper)
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"^[\d.]+[smhd]?$", words[0])):
                option = words[0].split("=", 1)[0]
                wrapped.append(option)
                split = SPLIT.get(wrapper, ())
                if option in split or split and option.startswith(split[0]):
                    if option in split:
                        words = (words[0].split("=", 1)[1:] or words[1:2]) + words[1 if "=" in words[0] else 2:]
                    else:  # -S'the command'
                        words = [words[0][2:]] + words[1:]
                    words = " ".join(words).split() if wrapper == "env" else ["sh", "-c"] + words[:1]
                    break
                words = words[2:] if words[0] in WRAPPER_VALUE.get(wrapper, ()) else words[1:]
            if wrapper == "watch" and words:  # it hands its words to a shell
                words = ["sh", "-c", " ".join(words)]
        elif PYTHON.match(_name(words[0])) and _module(words[1:]):
            words = _module(words[1:])
        else:
            return [_name(words[0])] + words[1:], wrapped
    return [], wrapped


def _module(args):
    """The command of python's `-m`, the module's own (pip, twine), [] when it runs none."""
    while args and args[0].startswith("-") and args[0] not in ("-m", "-c", "-"):
        args = args[2:] if args[0] in ("-W", "-X") else args[1:]
    return args[1:] if args[:1] == ["-m"] else []


def _reads_input(args):
    """Whether a shell with these arguments takes its commands from its input: no -c text and no script, or -s."""
    while args and args[0].startswith(("-", "+")) and args[0] != "--":
        short = not args[0].startswith("--")
        if short and "c" in args[0]:
            return False
        if short and "s" in args[0]:
            return True
        args = args[2:] if args[0] in ("--rcfile", "--init-file") or short and args[0][-1] in "oO" else args[1:]
    return not args or args == ["--"]


def _after_c(words):
    """The command text of `sh -c text`."""
    text = False
    while words and words[0].startswith(("-", "+")):
        word, words = words[0], words[1:]
        if word == "--":
            break
        short = not word.startswith("--")
        text = text or short and "c" in word
        if word in ("--rcfile", "--init-file") or short and word[-1] in "oO":
            words = words[1:]  # the option's value
    return words[:1] if text else []


def _drop(args, names):
    """`args` without the options `names` and the value each takes."""
    out, i = [], 0
    while i < len(args):
        if args[i] in names:
            i += 1
        elif args[i].split("=", 1)[0] not in names:
            out.append(args[i])
        i += 1
    return out


def _enter(here, words):
    if here is None or not words or _unknown(words[0]) or words[0] == "-":
        return None
    return words[0] if _absolute(words[0], os.name == "nt") else here.rstrip("/\\") + "/" + words[0]


def _unknown(path):
    return "$" in path or "`" in path


def _short(words, letter):
    """Whether a short option `letter` is among `words`, alone or in a cluster (-rf)."""
    return any(re.match(r"^-[A-Za-z]+$", w) and letter in w for w in words)


def _simple(words, root, here, ship, wrapped):
    name, args = words[0], words[1:]
    if name in ("sudo", "doas", "runas"):
        return OUT
    if name in REMOVE:
        return _remove(args, root, here, "xargs" in wrapped)
    if name == "git":
        return _git(args, ship, here)
    if name in ("gh", "glab"):
        return _gh(["pr" if a == "mr" else a for a in args], ship)
    if name == "hub":
        return (None if ship else SHIP) if args[:1] == ["pull-request"] else _git(args, ship, here)
    if name in ("npm", "pnpm", "yarn", "bun"):
        args = _drop(args, NPM_VALUE + SHORT_WORKSPACE.get(name, ()))
    verbs = [a for a in args if not a.startswith("-")]
    if name == "yarn" and verbs[:1] == ["workspace"]:
        verbs = verbs[2:]
    verb = verbs[0] if verbs else ""
    if name in ("npm", "pnpm", "yarn", "bun"):
        if verb == "publish" or verbs[:2] == ["npm", "publish"]:
            return SENT
        if verb == "global" or (verb in ("i", "install", "add", "remove", "rm", "un", "r", "uninstall", "update", "up", "link")
                                and ("--global" in args or "-g" in args or "--location=global" in args
                                     or ("--location", "global") in zip(args, args[1:]))):
            return GLOBAL
        if verb == "link" and name != "pnpm":
            return GLOBAL  # it links into the folder of the global packages
    if name in ("pip", "pip3") and verb == "install" and "--user" in args or (name, verb) in (
            ("pipx", "install"), ("cargo", "install"), ("go", "install"), ("gem", "install")) or (
            name == "uv" and verbs[:2] == ["tool", "install"]):
        return GLOBAL
    if (name, verb) in (("cargo", "publish"), ("twine", "upload"), ("gem", "push"), ("poetry", "publish"), ("uv", "publish")):
        return SENT
    if name in ("docker", "podman") and (verb == "push" or verbs[:2] in (["image", "push"], ["compose", "push"]) or "--push" in args):
        return SENT
    if name in ("brew", "apt", "apt-get", "dnf", "yum", "pacman", "apk", "choco", "winget", "scoop", "snap"):
        if name == "pacman" or verb in ("install", "remove", "uninstall", "upgrade", "purge", "add", "del"):
            return GLOBAL
    return None


def _remove(args, root, here, fed, whole=True):
    """rm and its kind. Inside the worktree the orchestrator judges; the worktree itself, its .git, and anything
    outside or not readable from the text are the person's. `fed`: xargs gives it more paths than the text shows."""
    recursive = _short(args, "r") or _short(args, "R") or "--recursive" in args or any(
        a.lower() in ("-recurse", "/s") for a in args)
    paths = [a for a in args if a and not a.startswith("-")]
    if fed and recursive:
        return UNDONE
    for path in paths:
        if _unknown(path):
            if re.match(r"^\$(HOME\b|\{HOME\}|env:)", path):
                return OUT
            if recursive:
                return UNDONE
            continue
        absolute = _absolute(path, os.name == "nt")
        if here is None and not absolute:
            return OUT
        full = path if absolute else here.rstrip("/\\") + "/" + path
        if outside(re.sub(r"/\*+$", "", full) or "/", root):
            return OUT
        inner = posixpath.relpath(posixpath.normpath(_as_named(full, os.name == "nt")),
                                  posixpath.normpath(_as_named(root, os.name == "nt")))
        if whole and inner in (".", "*", ".*", ".git") or inner.startswith(".git/"):
            return UNDONE
    return None


def _git(args, ship, here):
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in GIT_VALUE else args[1:]
    if not args:
        return None
    verb, args = args[0], args[1:]
    cut = args.index("--") if "--" in args else len(args)
    options, paths = [a for a in args[:cut] if a.startswith("-")], [a for a in args[:cut] if not a.startswith("-")]
    named = args[cut + 1:]

    def has(*long):
        return any(o.split("=", 1)[0] in long for o in options)
    if verb == "push":
        if (has("--force", "--force-with-lease", "--mirror", "--delete", "--prune") or _short(options, "f")
                or _short(options, "d") or any(p.startswith(("+", ":")) for p in paths[1:])):
            return UNDONE
        return None if ship or has("--dry-run") or _short(options, "n") else SHIP
    undone = {
        "reset": has("--hard", "--keep", "--merge"),
        "tag": has("--delete") or _short(options, "d"),
        "clean": (has("--force") or _short(options, "f")) and not (has("--dry-run") or _short(options, "n")),
        # a second name is a file, and so is a first one that is there: its changes go
        "checkout": has("--force") or _short(options, "f") or bool(named) or "." in paths or not (
            has("--track", "--orphan") or any(_short(options, o) for o in "bBt")) and (
            len(paths) > 1 or bool(paths and here) and os.path.exists(os.path.join(here, paths[0]))),
        "switch": has("--force", "--discard-changes") or _short(options, "f"),
        "restore": not (has("--staged") or _short(options, "S")) or has("--worktree") or _short(options, "W"),
        "stash": paths[:1] in (["drop"], ["clear"]),
        "branch": _short(options, "D") or (has("--delete") or _short(options, "d")) and (
            has("--force") or _short(options, "f")),
        "worktree": paths[:1] == ["remove"] and (has("--force") or _short(options, "f")),
        "reflog": paths[:1] in (["expire"], ["delete"]),
        "update-ref": _short(options, "d"),
        "filter-branch": True,
        "filter-repo": True,
    }
    if undone.get(verb):
        return UNDONE
    if verb == "config" and has("--global", "--system") and not has("--get", "--get-all", "--list") and paths[:1] not in (
            ["get"], ["list"]) and (len(paths) > 1 or has("--unset", "--unset-all", "--remove-section", "--rename-section")):
        return OUT
    return None


def _gh(args, ship):
    args = _drop(args, GH_VALUE)
    words = [a for a in args if not a.startswith("-")]
    what, verb = (words + ["", ""])[:2]
    if verb in ("list", "view", "status", "diff", "checks", "checkout", "clone", "watch", "download", ""):
        return None
    if what == "pr" and verb in ("create", "merge", "ready", "edit"):  # the handoff
        return None if ship else SHIP
    if what in ("pr", "issue", "release", "repo", "gist", "secret", "variable", "workflow", "run", "label"):
        return SENT
    if what == "api":
        method = None
        for i, a in enumerate(args):  # -X GET, -XGET, --method GET, --method=GET
            if a in ("-X", "--method"):
                method = "".join(args[i + 1:i + 2]).upper()
            elif a.startswith(("-X", "--method=")):
                method = a[2:].upper() if a.startswith("-X") else a.split("=", 1)[1].upper()
        fields = any(a.startswith(("-f", "-F")) or a.split("=", 1)[0] in ("--field", "--raw-field", "--input")
                     for a in args)
        if method not in (None, "GET") or method is None and fields:
            return SENT
    return None
