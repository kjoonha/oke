#!/usr/bin/env python3
"""Fake claude for tests: `claude agents ...` prints $FAKE_CLAUDE_DIR/scenario.json's "agents" (a list of rows)
as JSON and appends {"argv"} to calls.log. `claude stop` and `claude rm` are only logged. `claude --version` prints the file "version" there, else 2.1.358. Any other call fails."""
import io
import json
import os
import sys


def main():
    d = os.environ["FAKE_CLAUDE_DIR"]
    if sys.argv[1:2] in (["stop"], ["rm"]):
        with io.open(os.path.join(d, "calls.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": sys.argv[1:]}, ensure_ascii=False) + u"\n")
        return 0
    if sys.argv[1:2] == ["--version"]:
        path = os.path.join(d, "version")
        sys.stdout.write(io.open(path).read() if os.path.exists(path) else u"2.1.358 (Claude Code)\n")
        return 0
    if sys.argv[1:2] != ["agents"]:
        sys.stderr.write("fake claude: only `agents`, `stop`, `rm` and `--version` are faked\n")
        return 9
    with io.open(os.path.join(d, "scenario.json"), encoding="utf-8") as f:
        sc = json.load(f)
    with io.open(os.path.join(d, "calls.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": sys.argv[1:]}, ensure_ascii=False) + u"\n")
    sys.stdout.write(json.dumps(sc.get("agents", []), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
