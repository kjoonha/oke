"""Whether the terminal's background is light or dark, asked of the terminal itself (OSC 11): the board mod's `auto`
theme. Claude Code tells a mod its own theme only, and that stays dark on a light terminal until someone changes it."""
import os
import re
import struct
import time

try:
    import fcntl
    import termios
except ImportError:  # Windows: no /dev/tty to ask
    termios = None

TRIES = 5  # Claude Code reads the same terminal and may take an answer first
WAIT = 0.12  # seconds for each: a local terminal answers in a few milliseconds, one over SSH in a round trip
SPIN = 0.03  # of them without a pause
# bytes an answer has: rgb:hh/hh/hh, rgb:hhhh/hhhh/hhhh or rgba: with four of hhhh, ended by BEL or ESC \\
LENGTHS = (18, 19, 24, 25, 30, 31)

ANSWER = re.compile(br"\x1b\]11;rgba?:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)[0-9a-fA-F/]*(?:\x07|\x1b\\)")


def shade(reply):
    """"light" or "dark" of a terminal's answer to OSC 11; None when it is no whole answer."""
    m = ANSWER.search(reply)
    if not m:
        return None
    r, g, b = (int(p, 16) / float(16 ** len(p) - 1) for p in m.groups())
    return "light" if 0.299 * r + 0.587 * g + 0.114 * b > 0.5 else "dark"


def _waiting(fd):
    """How many bytes wait to be read."""
    return struct.unpack("i", fcntl.ioctl(fd, termios.FIONREAD, b"\0" * 4))[0]


def _once(fd):
    os.write(fd, b"\x1b]11;?\x1b\\")
    start = time.time()
    while time.time() < start + WAIT:
        # what the person types comes in the same way, is Claude Code's, and cannot be put back once read: so only
        # something exactly as long as an answer is
        size = _waiting(fd)
        if size in LENGTHS:
            try:
                return shade(os.read(fd, size))
            except BlockingIOError:  # Claude Code read it first
                return None
        # it wakes for the same bytes: with a pause here it was first in two of three asks, without in one of ten
        if time.time() > start + SPIN:
            time.sleep(0.002)
    return None


def background():
    """"light", "dark", or None: no terminal, or it does not say."""
    if termios is None:
        return None
    try:
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        for _ in range(TRIES):
            if termios.tcgetattr(fd)[3] & (termios.ICANON | termios.ECHO) or os.tcgetpgrp(fd) != os.getpgrp():
                return None  # no full-screen program has the terminal, or a shell took it back: it would get the answer
            got = _once(fd)
            if got:
                return got
        return None
    except (OSError, termios.error):  # the terminal went away
        return None
    finally:
        os.close(fd)
