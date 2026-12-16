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
  <b>Run several Claude Code sessions the way you would by hand.</b>
</p>

## What it does

You may already work like this: a few Claude Code sessions side by side, one per job, each in its own worktree. You walk between them and say "commit this", "merge this", "get a review", or "try it this way instead". With many sessions, that walking around becomes the work.

OKe does the walking for you:

- It starts each job in **its own Claude Code session and git worktree**, and gives it your request.
- Each session does the whole job in its own context: design, code, tests, review, commit, merge. It follows the [superpowers](https://github.com/obra/superpowers) workflow as it is.
- When a session asks something, you answer it, or the **orchestrator** answers for you, **only as far as you let it**.
- The **board** shows every session at a glance, with one-click macros.

A work session is a normal Claude Code session. You can open it and talk to it at any time.

## Install

You need:

- Claude Code
- Python 3.8 or later
- git
- the [superpowers](https://github.com/obra/superpowers) plugin. Work sessions follow its workflow, and `oke start` stops with a hint when it is missing:
  ```
  claude plugin install superpowers@claude-plugins-official
  ```
- [herdr](https://herdr.dev) (optional). Without it, sessions run in the background.

Then install OKe:

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

OKe never chooses a model or an effort. Each work session uses your own Claude Code settings. To change them, type `/model` in that session.

### Upgrading from 0.9

OKe 1.0 does one thing: it runs work sessions. Team mode is gone, and so are the memory features (`/oke:memory`, `/oke:hire`, PMs, learning). Your old data in `~/.oke` is left as it is. OKe 1.0 does not read it; delete it by hand if you do not need it.

## Starting sessions

Open any Claude Code session and type `/oke:orchestrate`. That session becomes your orchestrator. Then tell it what you want, in your own words:

```
Fix the login timeout bug, and in a separate session add CSV export to the report page.
```

It starts one work session per job, named by the job. It splits the work only the way you say. Each session gets:

- **its own worktree** on a new branch `oke/<name>`, when the folder is in a git repository (a folder outside git is used as it is),
- your request, word for word, as its first prompt.

Where the session runs:

| Your orchestrator runs | The work session runs |
|---|---|
| inside herdr | in a new herdr tab (not focused), in the worktree's workspace. Worktrees go under `~/.herdr/worktrees/<repo>/`. |
| outside herdr | as a background session (`claude --bg`). See them with `claude agents`, open one with `claude attach <name>`. Worktrees go under `<repo>/.claude/worktrees/`. |

When a session is done, ask the orchestrator to close it (its tab or background session) or clean it (its worktree, a merged branch and its record). Clean never deletes files that were never committed: it refuses and lists them. If the only files left are ones git ignores (`__pycache__/`, `node_modules/`, `.claude/settings.local.json`), you can run `oke clean <name> --discard-ignored` yourself; the orchestrator never does.

## Size and the superpowers flow

Each session reads the code, judges the size of the job, says it in one line and goes on. You can say otherwise, and you can give the size when it starts. If the job grows, the session stops, says so, and moves up one size.

The flow is superpowers' own, with no OKe changes:

| Size | Flow |
|---|---|
| small | shows the change, asks "OK to go?", works, then hands off |
| normal | short design, approval, plan, work, review of the whole branch, then hands off |
| large | full design document, approval, plan, approval, work, review, then hands off |

At the handoff, tests must pass. You pick one: merge locally, push and open a PR, or leave it as it is. Nothing is discarded unless you say "discard".

## Delegation: who answers a session's questions

Sessions ask the way they would ask you: approve this design, pick an approach, the API failed, how should I hand off. Each session has two switches.

**Level, before the handoff** (1, 2 or 3):

| Level | Who answers |
|---|---|
| 1 | You. The orchestrator stays out. (default) |
| 2 | The orchestrator, except open questions with no right answer (what it is for, who it is for, what success means). Those go to you. |
| 3 | The orchestrator, always. If nothing on record answers the question, it picks the answer the session recommends and marks it as a **guess** on the board. |

**Handoff, after the work** (on or off, default off): whether the orchestrator also picks merge, PR or leave it. When it is off, you choose.

New sessions take the defaults; change one session at any time on the board or by telling the orchestrator ("set login-fix to level 3", "turn handoff on for all").

The orchestrator answers from your original request, the session's design and plan, earlier decisions and the repository's CLAUDE.md. Each answer it gives is logged with its reason in `~/.oke/work/<name>/log.jsonl`, and the board shows the last one under the session's row, so you can look and reverse it. If you reverse one, it tells the session that the premise changed.

**Always yours, at any level:**

- a permission request that touches anything outside the session's worktree (another folder, a global install, a settings file),
- sending anything out that is not the handoff (the web, issues, comments, a deploy),
- anything that cannot be undone (discard, deleting files never committed, `reset --hard`, a force push).

When the orchestrator raises a popup question or a permission to you, it shows in the session at once. If no orchestrator is running, or it does not answer within 5 minutes (`ask_wait_seconds`, default 300), the question comes to you as usual.

## The board

`/oke:board` opens a pane with one row per work session:

- its state, as the runtime (herdr or `claude agents`) reports it and judged by nothing else: **working**, **blocked** (at a dialog), **idle**, **done**; **waiting** only while OKe holds a question or permission for the orchestrator (with what it asks, in one line); **stopped** (not running); or **unknown** (OKe could not list the running sessions this time). At rest (idle, done) the row shows the last line of the session's last message as it is, or the error a turn ended with,
- how many answers were guesses, and the orchestrator's last answer,
- **L1 / L2 / L3**: the level (click to move to the next one),
- **handoff on / off**,
- macros: **commit** ("Commit this."), **merge** ("Merge this."), **review** ("Get a code review of this."),
- **go**: open that session (its herdr tab, or the `claude attach` line).

The top line shows whether an orchestrator is running, and the defaults for new sessions. A session that starts waiting, gets blocked at a dialog or stops raises one notification, and so does each new guess.

A macro is your own words, sent into the session. The session does the work itself, with its own context. Afterwards OKe checks whether the worktree was left with uncommitted changes, and if so shows a warning on that row until the worktree is clean.

In herdr, a macro is typed into the session's pane and submitted, as if you typed it. Outside herdr there is no pane to type into, so a macro (or anything you send with `oke send`) arrives as a hook message. Claude Code marks hook messages as automated, so a session may decline one that conflicts with an earlier instruction (say, "don't commit until I say"). Then open it with `claude attach <name>` and say it directly.

## The orchestrator

`/oke:orchestrate` makes the current session the orchestrator. There is one at a time: typing it in another session moves the role there. It is your stand-in, not a supervisor: when delegation is off it stays out of the sessions.

Talk to it as you would to a person:

- "Start these three as separate sessions."
- "Tell all of them to rebase on main."
- "What is everyone doing?"
- "Turn level 2 on for the docs session."

Questions from work sessions reach it as notes after its turn. It answers within each session's level and raises the rest to you in one line.

## Scheduled runs

`/oke:automate` runs a prompt on a schedule (every morning, every 2 hours, weekly...). It asks what, where and how often, then registers it with crontab (Linux, macOS) or Task Scheduler (Windows). At each time a background Claude Code session starts in that folder with the saved prompt.

## Privacy and cost

- OKe keeps its state on your machine, in `~/.oke`: the session list, each request, the questions and answers, and the log of answers given for you. OKe itself sends nothing anywhere.
- OKe runs no server or daemon. It works through Claude Code's hooks.
- Each work session is a full Claude Code session, on your own account and billed as usual. More sessions cost more. The orchestrator is one more session.
