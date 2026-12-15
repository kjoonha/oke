#!/usr/bin/env python3
"""OKe's command line. Python 3.8 or later. Every command runs in cli.py."""
import io
import sys


def main(argv=None):
    import cli
    return cli.main(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    # Screen text contains characters a legacy locale (cp949, C) cannot encode.
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
