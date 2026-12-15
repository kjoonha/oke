#!/usr/bin/env python3
"""OKe's command line. Python 3.8 or later.

The orchestration words run in cli.py; every other command runs in team.py
(until team mode is removed).
"""
import io
import sys

NEW_WORDS = ("sessions", "level", "handoff", "inbox", "start", "attach", "close", "clean", "hook", "orchestrate", "answer", "send", "board")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in NEW_WORDS:
        import cli
        return cli.main(argv)
    import team
    return team.main(argv)


if __name__ == "__main__":
    # Screen text contains characters a legacy locale (cp949, C) cannot encode.
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
