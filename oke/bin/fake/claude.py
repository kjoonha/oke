#!/usr/bin/env python3
"""Fake claude for tests (the extractor's `claude -p`).

Reads $FAKE_CLAUDE_DIR/scenario.json: {"result": "<the model's text>", "exit": 0, "stdout": "<raw>",
"stderr": "", "envelope": {...extra fields of the json output}}. It appends
{"argv", "stdin", "cwd", "learner" ($OKE_LEARNER)} to calls.log, then prints the `--output-format json`
envelope {"type": "result", "subtype": "success", "is_error": false, "result": <result>} (or `stdout` as it
is) and exits `exit`.

`claude agents ...` prints scenario["agents"] (a list of rows) as JSON instead and logs the call.
"""
import io
import json
import os
import sys


def main():
    d = os.environ["FAKE_CLAUDE_DIR"]
    if sys.argv[1:2] == ["agents"]:
        with io.open(os.path.join(d, "scenario.json"), encoding="utf-8") as f:
            sc = json.load(f)
        with io.open(os.path.join(d, "calls.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": sys.argv[1:]}, ensure_ascii=False) + u"\n")
        sys.stdout.write(json.dumps(sc.get("agents", []), ensure_ascii=False))
        return 0
    prompt = sys.stdin.buffer.read().decode("utf-8", "replace")
    with io.open(os.path.join(d, "scenario.json"), encoding="utf-8") as f:
        sc = json.load(f)
    with io.open(os.path.join(d, "calls.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "stdin": prompt, "cwd": os.getcwd(),
                            "learner": os.environ.get("OKE_LEARNER")}, ensure_ascii=False) + u"\n")
    if sc.get("stderr"):
        sys.stderr.write(sc["stderr"])
    if "stdout" in sc:
        sys.stdout.write(sc["stdout"])
    else:
        env = {"type": "result", "subtype": "success", "is_error": False, "result": sc.get("result", "")}
        env.update(sc.get("envelope") or {})
        sys.stdout.write(json.dumps(env, ensure_ascii=False))
    return sc.get("exit", 0)


if __name__ == "__main__":
    sys.exit(main())
