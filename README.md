<h1 align="center">OKe</h1>

<p align="center">
  <b>English</b> | <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/oke/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/oke/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Foke%2Fmain%2Foke%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=7a4fd1" alt="version">
  <a href="https://github.com/kjoonha/oke/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/oke?style=flat&logo=github" alt="GitHub stars"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-555" alt="Linux | macOS | Windows">
</p>

<p align="center">
  <img src="docs/oke-band.svg" alt="The OKe characters at work: orchestrator, PM, worker and reviewer in the disco, slime and mushroom themes">
</p>

<p align="center">
  <b>Claude that knows the job better the more you use it.</b>
</p>

## What it does

You tell Claude something once. Every later session knows it.

```
Monday     "The tests need `docker compose up db` first."
Thursday   Claude starts the database before running the tests.
```

OKe keeps what it learns by **PM**: a named role such as `backend` or `docs`. Every session that works as that PM starts with what the PM knows, in any folder.

## Install

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

You need Claude Code 2.1.322 or later, Python 3.8 or later, and git.

## Using it

There is nothing to run. Work as you always do.

- **It learns by itself.** After a session, OKe keeps what the next one should know: commands, conventions, traps, your corrections.
- **Each session picks its PM** from what you ask, and tells you which in one line.
- **You see what it learned** in the line above the prompt: `✦ backend · learned 3 today`.

## Control it

| You want to | Do this |
|---|---|
| See what OKe knows | `/oke:memory`, or click the line above the prompt |
| Remove a wrong fact | `/oke:memory forget <text>`, or the ✕ beside it |
| Undo the latest learning | `/oke:memory undo` |
| Keep a folder private | `/oke:memory exclude` |
| Stop learning for a while | `/oke:memory pause`, then `resume` |
| Make a PM yourself | `/oke:hire <role>` |
| Search what OKe knows, and what past sessions did | `/oke:memory search <words>` |
| Give a PM a rule every session follows | `/oke:memory pin <rule>` (see them: `/oke:memory rules`) |
| Start a PM from a repository's commit messages | `oke pm import --from-git <repo>` |
| Give the PM to Codex, Cursor and other agents | `oke pm export <pm> --agents-md -o AGENTS.md` |

## Privacy and cost

- Everything OKe keeps is plain markdown in `~/.oke`, on your machine.
- Learning uses your own Claude account. It costs about two cents a session and stops for the day at $2.
- Passwords, tokens and keys are never stored, and are blanked before a session reaches the learner. Wrap anything else in `<private>...</private>` and OKe never reads it.

## Does it help?

Five projects each hide a trap, such as a test that needs an environment variable. We ran 15 sessions with memory and 15 without:

| | Without OKe | With OKe |
|---|---|---|
| Tasks passed | 11 / 15 | 15 / 15 |
| Fell into the trap | 7 | 0 |
| Average turns | 8.2 | 6.9 |

Details: [bench/memory/RESULTS.md](bench/memory/RESULTS.md).

## More

- [How it works, every setting, offline install](docs/basic-mode.md)
- [Team mode (experimental)](docs/team-mode.md): several jobs at once, each with a PM session of its own that runs its workers and reviewers as subagents
- `/oke:automate`: run a prompt on a schedule
