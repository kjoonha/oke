"""Writing files safely: whole or not at all, and owner-only. Shared by every part of OKe."""
import io
import os
import time


def replace_file(src, dst):
    for attempt in range(20):
        try:
            os.replace(src, dst)
            return
        except OSError:  # Windows: another process has the file open for a moment
            if attempt == 19:
                raise
            time.sleep(0.05)


def write_text_atomic(path, text, fsync=False, private=False):
    """Write `text` (str, or bytes as they are) to `path` whole or not at all: through a temporary file beside it
    (named with the pid: two processes may write the same file), its folder made when missing. `fsync`: on disk
    before the swap. `private`: owner-only (write_private)."""
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o666)
    if private:
        os.chmod(tmp, 0o600)  # a stale temporary file kept its wider mode
    if isinstance(text, bytes):
        f = io.open(fd, "wb")
    else:
        f = io.open(fd, "w", encoding="utf-8", newline="\n")
    with f:
        f.write(text)
        if fsync:
            f.flush()
            os.fsync(f.fileno())
    replace_file(tmp, path)


def write_private(path, text):
    """Write a file only its owner can read: it may hold the user's env tokens.
    Windows ignores the mode; the user's profile folder already guards it there."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.chmod(path, 0o600)  # an older file kept its wider mode
    with io.open(fd, "w", encoding="utf-8") as f:
        f.write(text)
