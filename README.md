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

You may already work like this: a few Claude Code sessions side by side, one per job, each in its own worktree. You walk between them, read where each one is, and answer it: "approved", "commit this", "try it this way instead". With many sessions, that walking around becomes the work.

OKe does the walking for you:

- It starts each job in **its own Claude Code session and git worktree**, and gives it your request.
- Each session does the whole job in its own context: design, code, tests, review, commit, merge. It follows the [superpowers](https://github.com/obra/superpowers) workflow as it is, and asks what it would ask a person.
- The **orchestrator**, one Claude Code session of yours, **watches** the sessions you switched on, the way you would watch the tabs. When one stops to ask, it reads the question and answers it as you would. Sessions you switched off it leaves alone, and you answer them yourself.
- The **board** shows every session at a glance.

A work session is a normal Claude Code session. You can open it and talk to it at any time; your own words come first.

## Install

You need:

- Claude Code 2.1.348 or later. OKe relies on cross-session `SendMessage` with `notify_when_idle` (on Windows since 2.1.239), `claude agents --json --all` with `waitingFor` (2.1.169), PreToolUse hooks answering `AskUserQuestion` (2.1.85), mods with `$.ui.notify` (2.1.295), and a mod renaming its session, which was checked on 2.1.348.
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

Open any Claude Code session and type `/oke:orchestrate`. That session becomes your orchestrator, and takes the name `oke-orchestrator`. Then tell it what you want, in your own words:

```
Fix the login timeout bug, and in a separate session add CSV export to the report page.
```

It starts one work session per job, named by the job. It splits the work only the way you say. Each session gets:

- **its own worktree** on a new branch `oke/<name>`, when the folder is in a git repository (a folder outside git is used as it is),
- a first prompt that says you delegated this work to the session named `oke-orchestrator`, whose messages speak for you for this work, and that your own words come first; then your request, word for word.

Where the session runs:

| Your orchestrator runs | The work session runs |
|---|---|
| inside herdr | in a new herdr tab (not focused), in the worktree's workspace. Worktrees go under `~/.herdr/worktrees/<repo>/`. |
| outside herdr | as a background session (`claude --bg`). See them with `claude agents`, open one with `claude attach <name>`. Worktrees go under `<repo>/.claude/worktrees/`. |

When a session is done, ask the orchestrator to close it (its tab or background session). superpowers' own finishing step removes the worktree when you merge or discard.

## The superpowers flow

The flow is superpowers' own, with no OKe changes: the session judges how big the job is, designs before it builds, asks for approval, writes a plan, works, has the branch reviewed, and at the end asks how to hand off. At the handoff, tests must pass, and you pick one: merge locally, push and open a PR, or leave it as it is. Nothing is discarded unless you say "discard".

## Switches: who answers a session

Each session has two switches, on or off:

- **before**: before the handoff. Picking an approach, design and plan approval, questions while it works, recovering from an error, permissions that stay inside its worktree.
- **after**: the handoff itself and what follows (merge locally, push and open a PR, leave it).

With a switch on, the orchestrator watches that session and answers it as you would: a plain question by message, a popup or permission dialog through OKe. With both off, the orchestrator sends nothing and holds nothing; you answer the session yourself.

New sessions take the defaults (both off); change them, or one session's, at any time on the board or by telling the orchestrator ("turn before on for login-fix", "switch everything on").

**Always yours, whatever the switches say:**

- a permission request that touches anything outside the session's worktree (another folder, a global install, a settings file),
- sending anything out that is not the handoff (the web, issues, comments, a deploy),
- anything that cannot be undone (discard, deleting files never committed, `reset --hard`, a force push).

For those, the orchestrator lets the session's own popup or dialog show and tells you in one line which session is waiting, quoting its question. Open the session (the board's **go to session**) and answer there.

How it works: a session with a switch on holds its popup or permission dialog for a moment while the orchestrator is watching (at most 5 minutes, `ask_wait_seconds`). If the orchestrator stops watching, or you switch the session off, the popup shows to you at once.

## The board

`/oke:board` opens a pane with one row per work session:

- its state as `claude agents` reports it: **busy**, **idle**, **waiting** (with what for, such as "permission prompt"), **stopped** (not running), or **unknown** (OKe could not list the sessions this time),
- the session's last message, as it is (**fold** shows only its last line),
- a popup held for the orchestrator, if any,
- the orchestrator's last message to the session,
- **before on / off** and **after on / off**,
- **go to session**: its herdr tab, or the `claude attach <name>` line for a background session.

The top line shows whether the orchestrator runs and watches, and the switches of new sessions. A session that starts waiting or stops raises one notification.

## The orchestrator

`/oke:orchestrate` makes the current session the orchestrator. There is one at a time: typing it in another session moves the role there, and the old one gives up the name `oke-orchestrator`. `/clear` in the orchestrator ends its role without a word (the session gets a new id): run `/oke:orchestrate` again after it. It is your stand-in, not a supervisor.

Talk to it as you would to a person:

- "Start these three as separate sessions."
- "Tell all of them to rebase on main."
- "What is everyone doing?"
- "Turn the switches on for the docs session."

It watches with `oke watch`, a plugin monitor that starts with `/oke:orchestrate` and runs for the whole session: each time a watched session ends a turn, waits on a dialog, has a held popup or exits, one line wakes it. It reads the session (`oke look <name>`) and answers it, or leaves it to you.

## Scheduled runs

`/oke:automate` runs a prompt on a schedule (every morning, every 2 hours, weekly...). It asks what, where and how often, then registers it with crontab (Linux, macOS) or Task Scheduler (Windows). At each time a background Claude Code session starts in that folder with the saved prompt.

## Privacy and cost

- OKe keeps its state on your machine, in `~/.oke`: the session list, each request, the popups held for the orchestrator and its answers to them. OKe itself sends nothing anywhere.
- OKe runs no server or daemon. It works through Claude Code's hooks, `claude agents` and the sessions' own transcripts.
- The orchestrator and the work sessions write to `~/.oke` (held popups, answers, the watch's heartbeat). An orchestrator whose Bash runs sandboxed without write access there cannot hold or answer popups: let it write to `~/.oke`.
- Work sessions accept messages from other local Claude Code sessions without asking: OKe sets `crossSessionInbound: accept` in its own per-session settings. Their first prompt trusts messages from the name `oke-orchestrator`, which any local session can take. A work session's own permission prompts still apply.
- Each work session is a full Claude Code session, on your own account and billed as usual. More sessions cost more. The orchestrator is one more session.
