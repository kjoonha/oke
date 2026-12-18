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

When a session is done, ask the orchestrator to close it (its tab or background session). An adopted session in a herdr tab has its pane closed, as for a started one. An adopted session in a plain terminal is not stopped: OKe says so, and you end it in its own window. To let any session go and keep it running, say "stop watching X" (`oke release <name>`). superpowers' own finishing step removes the worktree when you merge or discard.

## Handing over a running session

You may already be partway through work in a session you opened yourself, in a plain terminal or a herdr tab. To have the orchestrator watch it, type this in that session:

```
/oke:adopt login-fix keep the API the same
```

The first word is the name; the rest is an optional note for the orchestrator. The session then works like one OKe started: it has a board row, switches, held popups and watch lines. What it does:

- It says to the session, as your own words, that you delegated this work to `oke-orchestrator`. Your own words still come first.
- It records what the orchestrator needs to judge as you would: your note, and every message you typed in the session so far (not slash commands or `!` shell lines), in `request.md` under `~/.oke/work/<name>/`.
- The session stays where it is. It gets no worktree. Its boundary is the git top of its folder, or the folder when it is outside git; permission requests beyond it stay yours.
- The session's name changes to `<name>`. Switches start at the defaults (both off).
- It does not change the flow the session was in.

`/clear` gives the session a new id and ends the adoption without a word. Type `/oke:adopt` again under the same name: it replaces the record of an adopted session that no longer runs. A session that still runs keeps the name it was adopted under; another name is refused.

An adopted session cannot become the orchestrator: `/oke:orchestrate` in it is refused until you release it (`oke release <name>`).

Left unset, `crossSessionInbound` lets the orchestrator's messages through (they come from a session on your own computer). When your settings set it to something other than `accept`, `/oke:adopt` prints: "Warning: crossSessionInbound is set, and not to "accept", for this session, so the orchestrator's messages may wait for you to approve them. Set it to "accept" in your settings to let them through." OKe never edits your settings.

To stop, tell the orchestrator "stop watching login-fix" (or run `oke release login-fix`). The session keeps running and OKe lets it go.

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

## The band

A small animated strip above the prompt, in the orchestrator and in every work session, so you can tell at a glance whether the orchestrator is watching this one. It takes a fixed height and never grows with the number of sessions. In the terminal it draws a small character beside one line of text; other surfaces show the line alone. The character is a placeholder and will change.

A work session's line says one of three things:

- `login-fix ♫ orchestrator watching · before on · after off`: a switch is on and the watch runs.
- `login-fix ☾ yours (switches off)`: both switches are off; you answer it.
- `login-fix ✗ no orchestrator watching`: a switch is on, but the watch does not run.

The orchestrator's line is `oke-orchestrator ♫ watching · 2 sessions switched on` (a closed session with a switch on counts too), `oke-orchestrator ☾ no session switched on`, or `oke-orchestrator ✗ not watching`.

`band_size` sets the size: `small` (2 rows), `medium` (3 rows, the default), `large` (4 rows), or `off`.

`band_mascot` picks what the band shows: `cat` (the default), `slime`, `ghost`, `bunny`, `heart`, `star`, `moon`, `coffee`, `campfire`, `rocket`, `tulip`, `sprout`, `crown`, `house`, `umbrella`, `icecream`, `bell`, `raincloud`, `note`, `robot`, `gift`, `tree`, `mushroom`. Each is drawn for each size, so a small one keeps its shape. Each has its own colors, the same in the orchestrator and in work sessions (the line beside it says which this is), and it moves faster while the session works.

## Scheduled runs

`/oke:automate` runs a prompt on a schedule (every morning, every 2 hours, weekly...). It asks what, where and how often, then registers it with crontab (Linux, macOS) or Task Scheduler (Windows). At each time a background Claude Code session starts in that folder with the saved prompt.

## Configuration

OKe reads `~/.oke/config.json`. Every key is optional; this is the whole file with its defaults:

```json
{
  "ask_wait_seconds": 300,
  "permission_mode": null,
  "band_size": "medium",
  "band_mascot": "cat"
}
```

- `ask_wait_seconds`: how long a session holds its popup for the orchestrator before showing it to you. 300 seconds at most; a larger value is capped.
- `permission_mode`: the permission mode work sessions start in. `null` leaves it to your Claude Code settings.
- `band_size`: `small`, `medium`, `large` or `off`. See [The band](#the-band).
- `band_mascot`: one of the names in [The band](#the-band). An unknown name shows the cat.

## Privacy and cost

- OKe keeps its state on your machine, in `~/.oke`: the session list, each request, the popups held for the orchestrator and its answers to them. OKe itself sends nothing anywhere.
- `/oke:adopt` reads the session's own transcript for the messages you typed, and keeps them in `~/.oke/work/<name>/request.md`. `oke release` leaves that file.
- OKe runs no server or daemon. It works through Claude Code's hooks, `claude agents` and the sessions' own transcripts.
- The orchestrator and the work sessions write to `~/.oke` (held popups, answers, the watch's heartbeat). An orchestrator whose Bash runs sandboxed without write access there cannot hold or answer popups: let it write to `~/.oke`.
- Work sessions accept messages from other local Claude Code sessions without asking: OKe sets `crossSessionInbound: accept` in its own per-session settings. Their first prompt trusts messages from the name `oke-orchestrator`, which any local session can take. A work session's own permission prompts still apply.
- Each work session is a full Claude Code session, on your own account and billed as usual. More sessions cost more. The orchestrator is one more session.
