#!/usr/bin/env python3
"""OKe's command line. Python 3.8 or later.

Basic mode's commands (`hook`, `be`, `learn`, `learned`, `forget`, `undo`, `why`, `recall`) run on core.py and basic.py
alone, so a hook or a session binding itself loads no team-mode code. Every other command (team mode, `pm`,
`wiki`, `board`, `automate`, ...) runs in team.py.
"""
import io
import sys

BASIC_COMMANDS = ("hook", "be", "learn", "learned", "forget", "undo", "why", "recall", "rules")  # core.BASIC_COMMANDS


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:2] == ["setup", "embeddings"]:  # the optional local embeddings (setup_embed.py)
        import setup_embed
        return setup_embed.main(argv[2:])
    if argv and argv[0] in BASIC_COMMANDS:
        import core
        return core.main_basic(argv)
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
