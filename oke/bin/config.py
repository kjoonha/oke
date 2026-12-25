"""The person's settings, ~/.oke/config.json. A wrong one never stops OKe: its default holds, and problems() says so."""
import json
import os

import core
import files

BAND_SIZES = ("small", "medium", "large", "off")
# hooks/theme.ts colors them
THEMES = ("auto", "light", "dark")
# hooks/band.ts draws them
MASCOTS = ("cat", "slime", "ghost", "bunny", "heart", "star", "moon", "coffee",
           "campfire", "rocket", "tulip", "sprout", "crown", "house", "umbrella", "icecream",
           "bell", "raincloud", "note", "robot", "gift", "tree", "mushroom")
# what `claude --permission-mode` takes ("default" is an older name of manual): any other ends a session as it starts
PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions", "default", "dontAsk", "manual", "plan")
TOOLS = ("board", "gitk", "git gui")

DEFAULTS = {
    "ask_wait_seconds": 300,  # how long a work session's popup is held for the orchestrator (300 at most)
    "permission_mode": None,  # claude --permission-mode of a work session; None: claude's own default
    "band_size": "medium",  # how much of the screen the board band takes
    "band_mascot": "cat",  # who the band shows
    "theme": "auto",  # the colors of the board and the band; auto: as light or dark as the terminal
    "diff_tool": "board",  # what shows a session's diff: one of TOOLS, or a list with {base} and {commit}
}


def _text(value):
    return isinstance(value, str) and bool(value)


def _one_of(names):
    return lambda value: isinstance(value, str) and value in names, "one of " + ", ".join(names)


# key -> (whether a value is right, what a right one is)
CHECKS = {
    "ask_wait_seconds": (lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0,
                         "a number of seconds"),
    "permission_mode": (lambda v: v is None or _one_of(PERMISSION_MODES)[0](v),
                        "one of %s, or null" % ", ".join(PERMISSION_MODES)),
    "band_size": _one_of(BAND_SIZES),
    "band_mascot": _one_of(MASCOTS),
    "theme": _one_of(THEMES),
    "diff_tool": (lambda v: v in TOOLS if isinstance(v, str) else isinstance(v, list) and v and all(map(_text, v)),
                  "one of %s, or a command as a list" % ", ".join(TOOLS)),
}


def _read():
    """(the settings with the defaults under them, what is wrong with the file: a line each)."""
    path = os.path.join(core.oke_home(), "config.json")
    out = dict(DEFAULTS)
    try:
        user = json.loads(files.read_text(path))
    except FileNotFoundError:
        return out, []
    except json.JSONDecodeError as e:
        return out, [u"%s is not valid JSON near line %d (%s). Using the defaults." % (path, e.lineno, e.msg)]
    except UnicodeDecodeError:
        return out, [u"%s is not UTF-8 text. Using the defaults." % path]
    except OSError as e:
        return out, [u"%s cannot be read (%s). Using the defaults." % (path, e.strerror)]
    if not isinstance(user, dict):
        return out, [u"%s is not a JSON object, { ... }. Using the defaults." % path]
    wrong = []
    for key, value in user.items():
        if key not in DEFAULTS:
            wrong.append(u'unknown setting "%s" in %s.' % (key, path))
            continue
        right, what = CHECKS[key]
        if right(value):
            out[key] = value
        else:
            said, default = (json.dumps(v, ensure_ascii=False) for v in (value, DEFAULTS[key]))
            wrong.append(u'"%s": %s in %s is not %s. Using %s.' % (key, said, path, what, default))
    return out, wrong


def load():
    return _read()[0]


def problems():
    """What is wrong with the file, as lines to show the person; none when all is well or there is no file."""
    return [u"OKe: " + line for line in _read()[1]]
