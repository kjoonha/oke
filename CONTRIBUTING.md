# Contributing to OKe

Issues and pull requests are welcome. For a new feature, open an issue first, so that we agree on what it should do.

## Run it from a checkout

```
claude --plugin-dir ./oke
```

Set `OKE_HOME` to an empty folder to keep your own `~/.oke` out of it.

## Tests

You need Python 3.8 or later and git. The third one needs Claude Code. None of them starts a model.

```
cd oke/bin && python -m unittest discover -p "test_*.py"
python -m unittest discover -s drill -p "test_*.py"
claude plugin test oke
```

Run each line from the top folder of the repository. CI runs all three: the Python tests on
Linux, macOS and Windows, the board's on Linux.

OKe uses Python's standard library only. Please keep it that way.

## When a change needs the drill

Unit tests cannot show how the orchestrator decides. When you change `oke/skills/orchestrate/SKILL.md`, or what a
session is told, run [the drill](drill/README.md)'s parts 5 and 6 and put the table in the pull request. It uses your
Claude account. If you cannot run it, say so in the pull request.
