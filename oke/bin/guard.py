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
            "while", "until", "!", "{")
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


def _shell(text, root, ship, depth=0):
    if depth > 5:
        return None
    def heredoc(m):  # the text it gives is no command, unless a shell reads it
        line = text[:m.start()].rsplit("\n", 1)[-1] + m.group(3)
        return m.group(0) if READS_SHELL.search(line) else m.group(3)
    text = HEREDOC.sub(heredoc, text)
    here = root  # the folder a relative path is read from; None once a `cd` went where the text does not say
    for words in _commands(text):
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
        if words[0] in SHELLS or words[0] == "eval":
            inner = words[1:] if words[0] == "eval" else _after_c(words[1:])
            why = _shell(" ".join(inner), root, ship, depth + 1) if inner else None
        else:
            why = _simple(words, root, here, ship, wrapped)
        if why:
            return why
    return None


def _commands(text):
    """The simple commands of a shell text, each a list of words with the quotes taken off."""
    lexer = shlex.shlex(text.replace("\\\n", " ").replace("\n", " ; "), posix=True, punctuation_chars="();<>|&")
    lexer.commenters = ""
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:  # an open quote: read it roughly rather than not at all
        tokens = re.findall(r"[;|&()]+|[^\s;|&()'\"]+", text.replace("\n", " ; "))
    out, words, skip = [], [], False
    for token in tokens:
        if set(token) <= set("();|&"):
            out.append(words)
            words, skip = [], False
        elif set(token) <= set("<>&"):
            if words and words[-1].isdigit():
                words.pop()  # the 2 of 2>
            skip = True  # what follows is a file, not an argument
        elif skip:
            skip = False
        else:
            words.append(token)
    return [w for w in out + [words] if w]


def _name(word):
    """The program `word` names: /usr/bin/git and git.exe are git."""
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _unwrap(words):
    """(the command itself, its name without a folder; the wrappers taken off it)."""
    wrapped = []
    while words:
        if re.match(r"^\w+=", words[0]):
            words = words[1:]
        elif _name(words[0]) in WRAPPERS:
            wrapped.append(_name(words[0]))
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"^\d+[smhd]?$", words[0])):
                words = words[1:]
        else:
            return [_name(words[0])] + words[1:], wrapped
    return [], wrapped


def _after_c(words):
    """The command text of `sh -c text`."""
    for i, word in enumerate(words):
        if re.match(r"^-[a-z]*c$", word):
            return words[i + 1:i + 2]
        if not word.startswith("-"):
            break
    return []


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
    if name == "find" and "-delete" in args or name == "find" and "rm" in args:
        starts = [a for a in args if not a.startswith("-")][:1] or ["."]
        return _remove(["-r"] + starts, root, here, False, whole=False)
    if name == "git":
        return _git(args, ship)
    if name == "gh":
        return _gh(args, ship)
    verbs = [a for a in args if not a.startswith("-")]
    verb = verbs[0] if verbs else ""
    if name in ("npm", "pnpm", "yarn", "bun"):
        if verb == "publish" or verbs[:2] == ["npm", "publish"]:
            return SENT
        if verb == "global" or (verb in ("i", "install", "add", "remove", "rm", "uninstall", "update", "link")
                                and ("--global" in args or "-g" in args)):
            return GLOBAL
    if (name, verb) in (("cargo", "publish"), ("twine", "upload"), ("gem", "push"), ("docker", "push"),
                        ("poetry", "publish"), ("uv", "publish")):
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
    paths = [a for a in args if not a.startswith("-")]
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


def _git(args, ship):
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
        "reset": has("--hard"),
        "clean": (has("--force") or _short(options, "f")) and not (has("--dry-run") or _short(options, "n")),
        "checkout": has("--force") or _short(options, "f") or bool(named) or "." in paths,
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
    if verb == "config" and has("--global", "--system") and not has("--get", "--get-all", "--list") and len(paths) > 1:
        return OUT
    return None


def _gh(args, ship):
    words = [a for a in args if not a.startswith("-")]
    what, verb = (words + ["", ""])[:2]
    if verb in ("list", "view", "status", "diff", "checks", "checkout", "clone", "watch", "download", ""):
        return None
    if what == "pr" and verb in ("create", "merge", "ready", "edit"):  # the handoff
        return None if ship else SHIP
    if what in ("pr", "issue", "release", "repo", "gist", "secret", "variable", "workflow", "run", "label"):
        return SENT
    if what == "api":
        method = next((args[i + 1].upper() for i, a in enumerate(args[:-1]) if a in ("-X", "--method")), None)
        if method not in (None, "GET") or method is None and any(a in ("-f", "-F", "--field", "--raw-field", "--input")
                                                                 for a in args):
            return SENT
    return None
