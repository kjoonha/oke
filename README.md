<h1 align="center">OKe</h1>

<p align="center">
  <b>English</b> | <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/oke/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/oke/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Foke%2Fmain%2Foke%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=7a4fd1" alt="version">
  <a href="https://github.com/kjoonha/oke/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/oke?style=flat&logo=github" alt="GitHub stars"></a>
  <a href="https://github.com/kjoonha/oke/commits/main"><img src="https://img.shields.io/github/last-commit/kjoonha/oke" alt="last commit"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/python-3.8%2B%20stdlib%20only-3776ab?logo=python&logoColor=white" alt="Python 3.8+, stdlib only">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-555" alt="Linux | macOS | Windows">
</p>

<p align="center">
  <img src="docs/oke-band.svg" alt="The OKe characters at work: orchestrator, PM, worker and reviewer in the disco, slime and mushroom themes">
</p>

<p align="center">
  <b>Claude that knows the job better the more you use it.</b><br>
  OKe remembers by role (a PM), not by folder: what a role's sessions learn, every later session of that role starts with.
</p>

## What it looks like

```
session 1, in ~/work/api, working as PM "backend"
  the tests fail: they need `docker compose up db` first; you tell Claude so.
  band:  ✦ backend · learned 1 today

session 2, days later, another folder, a new session working as "backend"
  Claude starts the database before the tests. Nothing was asked, nothing repeated.
```

Learned facts never appear in the chat. They show in the band line above the prompt, on the status line, and in `/oke:memory`.

## How it differs from Claude Code's built-in memory

| | Built-in memory | OKe |
|---|---|---|
| Unit | the project folder | a role (a PM): a name, a soul, a memory |
| Written by | the agent, during the work | hooks and a separate extractor, then a curator |
| Upkeep | none | caps, duplicate refusal, removal of what turned out wrong, no secret values |
| Sessions | read at start | sessions of the same PM share it live (the newest facts arrive with the next prompt) |
| Control | edit the files | `/oke:memory` (forget, undo, why, pause, exclude a folder), the ✕ in the band |
| Moving it | copy files | `oke pm export` and `oke pm import` |

## Install

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

You need Claude Code 2.1.322 or later, Python 3.8 or later (standard library only) and git. Update with `claude plugin marketplace update oke`, then `claude plugin update oke@oke`. No internet on the target machine: see [the offline install](docs/basic-mode.md#install-offline-eg-an-air-gapped-cluster).

## Using it

There is nothing to run. Work as you always do.

1. **OKe learns in the background.** When a session ends, compacts or grows long, a hook has a small model read it and keep what the next session should know: build and test commands, conventions, traps, your corrections, the steps of a job you will do again. Nothing about a one-off task. The first session that teaches something creates your first PM (a named role, like `backend`).
2. **The next session in that folder starts as that PM.** The band above the prompt says so once (`✦ working as backend, this folder's PM`), and Claude starts with what the PM knows. In a folder with no PM yet, Claude picks the PM that fits your request, or works plainly.
3. **Sessions of one PM share it live.** What a PM learns in one session reaches its other sessions with your next prompt, in any folder.

## See it and control it

- **The band** above the prompt: `✦ backend · learned 3 today`. Click it for the newest facts; the ✕ beside one forgets it.
- **`/oke:memory`**: the newest facts and today's cost. `/oke:memory forget <text>`, `undo` (the newest extraction), `why <text>` (when and from which session a fact came, and whether its files still match), `pause` and `resume`, `exclude` (never read sessions in this folder).
- **`/oke:hire <role>`**: make a PM for a role yourself, or find the one that already is it.
- The wiki is plain markdown in `~/.oke/wiki`: read it, edit it, `oke pm export` it to a teammate.

## Privacy and cost

- **What is read.** A condensed transcript (your words, Claude's words, one line per tool call; tool output cut) goes to `claude -p` on your own Claude account, with no tools. Nothing else leaves your machine; everything OKe keeps is files in `~/.oke`.
- **What is never kept.** Secret values (tokens, keys, passwords, a password in a URL) and text that reads like a prompt injection are refused: a fact says where a secret lives, never the secret.
- **Where OKe never looks.** `/oke:memory exclude` a folder (a client's repository, say) and its sessions are never read; `/oke:memory pause` stops all learning.
- **What it costs.** An extraction on the default `sonnet` costs about two cents; an empty or one-line session costs nothing. Learning stops for the day at `learn.daily_usd` (default $2.00), and the band shows today's cost.

## Does it help?

Five small repositories each hide a project-specific trap (a test needs an env var, the real suite has its own runner, a file must be regenerated, a logging rule you gave once). Over 15 fresh sessions on sonnet, those that started with the one line a previous session would have learned passed all 15 tasks, never hit the trap, and took 6.5 turns on average. Without it, 14 passed, 4 hit the trap, and they took 8.1 turns. That is a small sample: [bench/memory/RESULTS.md](bench/memory/RESULTS.md).

## More

- **[Basic mode in detail](docs/basic-mode.md)**: binding, the extractor and the curator, provenance, sharing PMs, every setting, the offline install.
- **Scheduled runs**: `/oke:automate` runs a prompt in a folder on a schedule (`daily 09:00`, `every 2h`, ...) as a background session.
- **Team mode (experimental)**: `/oke:team` turns the session into an orchestrator that runs several PMs at once, each with a worker and a reviewer session per job, on the same PMs and wikis. See [docs/team-mode.md](docs/team-mode.md).

## Development

```
cd oke/bin && python -m unittest discover -p "test_*.py"   # CLI and runtime tests
claude plugin test oke                                     # mod (band, board, watch) tests
python bench/memory/eval.py outcome --dry-run              # the memory benches (paid without --dry-run)
```

`oke/bin/oke.py` is the command line: basic mode's commands run on `core.py`, `basic.py` and `learn.py` alone; team mode lives in `team.py`.
