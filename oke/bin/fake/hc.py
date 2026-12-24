#!/usr/bin/env python3
"""Fake hc and herdr-app for tests. State in $FAKE_HC_DIR/terminals.json: {address: terminal, as `hc get` prints it}.

`run` adds t100, t101, ...; "script" in scenario.json tells what a started terminal shows, one step per `read` (the
last one repeats): {"screen", "state", "status", "transcript": true to have its first prompt taken}. `kill` ends it,
`rm` forgets it. `do ...` is herdr-app: it fails with scenario.json's "app_error" when set. Every call is appended to
calls.log."""
import io
import json
import os
import sys

D = os.environ["FAKE_HC_DIR"]


def load(name, default):
    try:
        with io.open(os.path.join(D, name), encoding="utf-8") as f:
            return json.load(f)
    except (IOError, OSError):
        return default


def save(name, data):
    with io.open(os.path.join(D, name), "w", encoding="utf-8") as f:
        f.write(json.dumps(data))


def fail(kind, message, code=1):
    sys.stderr.write(json.dumps({"error": {"kind": kind, "message": message}}))
    return code


def take_prompt(argv):
    folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", "x")
    os.makedirs(folder, exist_ok=True)
    entry = {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": argv[-1]}}
    with io.open(os.path.join(folder, argv[argv.index("--session-id") + 1] + ".jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps(entry) + u"\n")


def main():
    argv = sys.argv[1:]
    with io.open(os.path.join(D, "calls.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps(argv) + u"\n")
    scenario, terminals = load("scenario.json", {}), load("terminals.json", {})
    if scenario.get("down"):
        return fail("unavailable", "the core is not reachable")
    if argv[0] == "do":
        if scenario.get("app_error"):
            sys.stderr.write(scenario["app_error"])
            return 1
        print("{}")
        return 0
    if argv[0] == "run":
        split = argv.index("--")
        options, program = argv[1:split], argv[split + 1:]
        address = "t%d" % (99 + len(terminals))
        terminals[address] = {
            "address": address, "state": "live", "argv": program, "cwd": options[options.index("--cwd") + 1],
            "labels": dict(options[i + 1].split("=", 1) for i, o in enumerate(options) if o == "--label"), "looks": 0}
        save("terminals.json", terminals)
        print(json.dumps({"address": address}))
        return 0
    t = terminals.get(argv[1])
    if t is None:
        return fail("not_found", "no terminal %s" % argv[1], 3)
    if argv[0] == "read":
        steps = scenario.get("script") or [{}]
        step = steps[min(t.get("looks", 0), len(steps) - 1)]
        t["looks"] = t.get("looks", 0) + 1
        t["state"], t["status"] = step.get("state", t["state"]), step.get("status")
        if step.get("transcript"):
            take_prompt(t["argv"])
        save("terminals.json", terminals)
        sys.stdout.buffer.write(step.get("screen", "").encode("utf-8"))
        return 0
    if argv[0] == "label":
        t["labels"].update(a.split("=", 1) for a in argv[2:])
    elif argv[0] == "kill":
        t["state"] = "finished"
    elif argv[0] == "rm":
        del terminals[argv[1]]
    save("terminals.json", terminals)
    print(json.dumps(t))
    return 0


if __name__ == "__main__":
    sys.exit(main())
