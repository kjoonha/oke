<p align="center">
  <img src="docs/assets/logo.svg" alt="OKe" width="120">
</p>

<h1 align="center">OKe</h1>

<p align="center">
  <b>Run many Claude Code sessions at once.<br>One of them answers the others for you.</b>
</p>

<p align="center">
  <a href="https://github.com/kjoonha/oke/actions/workflows/ci.yml"><img src="https://github.com/kjoonha/oke/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkjoonha%2Foke%2Fmain%2Foke%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=7a4fd1" alt="version">
  <a href="https://github.com/kjoonha/oke/stargazers"><img src="https://img.shields.io/github/stars/kjoonha/oke?style=flat&logo=github" alt="GitHub stars"></a>
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-555" alt="Linux | macOS | Windows">
</p>

<p align="center">
  <b>English</b> | <a href="README.ko.md">Korean</a>
</p>

<p align="center">
  <img src="docs/assets/hero.svg" alt="The OKe orchestrator starts three sessions, then answers one session's question as you would" width="100%">
</p>

Five Claude Code sessions in parallel sounds fast, until your day turns into tabbing between them and typing *"approved"*, *"yes, commit"*, *"go with A"*. **OKe does that tabbing for you.**

## ✨ What you get

- 🌿 **One job, one session, one worktree.** Say *"fix the login bug, and separately add CSV export"*. Two sessions start, each on its own branch.
- 🧭 **A stand-in that answers like you.** When a session stops to ask, the orchestrator reads the question and answers it the way you would. You choose which sessions it may answer.
- 🔒 **Risky calls stay yours.** The orchestrator is told to bring you whatever can't be undone or is dangerous: a force push, a delete outside the worktree, an install for the whole computer. It judges the rest as you would: what you asked for goes ahead, what you didn't comes to you. It answers what Claude Code asks; in auto mode, Claude Code may run a command [without asking anyone](docs/guide.md#what-is-always-yours).
- 👀 **Everything at a glance.** A board lists every session, and a little band in each one shows who is answering it.

Every session is a normal Claude Code session. Open it and talk to it at any time; your own words come first.

## 🚀 Quick start

Install:

```
claude plugin install superpowers@claude-plugins-official
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

<sub>Needs Claude Code 2.1.348+, Python 3.8+ and git. [herdr](https://herdr.dev) or [herdr-app](https://github.com/herdrdev/herdr-app) is optional: with either, each session gets its own tab. Without them, sessions run in the background.</sub>

Something not working? `/oke:doctor` checks the setup and says how to fix it.

Then three commands are all you need:

### 1. `/oke:orchestrate`: hand off the work

Type it in any Claude Code session. That session becomes your orchestrator. Then say what you want, in your own words:

```
Fix the login timeout bug, and in a separate session add CSV export to the report page.
```

<p align="center">
  <img src="docs/assets/qs-orchestrate.svg" alt="Your request goes to the orchestrator, which starts one session per job, each on its own branch" width="100%">
</p>

Each job gets its own Claude Code session and its own worktree, on a new branch `oke/<name>`. OKe splits the work only the way you say.

### 2. `/oke:board`: see everything, choose who answers

<p align="center">
  <img src="docs/assets/qs-board.svg" alt="The board: sessions grouped into needs you, for the orchestrator and working, one line each" width="100%">
</p>

Sessions are grouped by whose turn it is: **needs you** on top, then the ones the orchestrator is answering, then the ones at work. One line each; open one for its whole message.

Two switches decide what the orchestrator does for each session. **auto-answer** on: it answers the session as you would, from the approach and the plan to questions along the way. **auto-ship** on: it also handles the finish: merge, or push and open a PR. Both start off. After your first session starts, the orchestrator asks once whether it should answer for you. **go** takes you straight to the session. Pick the board's colors with `"theme"` in `~/.oke/config.json`.

### 3. `/oke:adopt`: hand over a session you already started

<p align="center">
  <img src="docs/assets/qs-adopt.svg" alt="In a running session, /oke:adopt login-fix hands it over; the band above the prompt shows the orchestrator watching" width="100%">
</p>

Halfway through something in a session you opened yourself? Type `/oke:adopt <name> [a note for the orchestrator]` in it. The session stays where it is, with no restart and no new worktree. It gets a board row and a band like any other, and the orchestrator reads what you have typed there so far.

## 🐈 Pick your band mascot

<p align="center">
  <img src="docs/assets/mascots.svg" alt="The 23 band mascots" width="100%">
</p>

Set `"band_mascot": "rocket"` in `~/.oke/config.json`. It moves faster while the session works.

## ⚙️ Configuration

Settings live in one file, `~/.oke/config.json`. Create it if it is not there, and put in only what you want to change; the rest keeps its default.

```json
{
  "band_mascot": "rocket",
  "theme": "dark",
  "diff_tool": "git gui"
}
```

| Key | Default | What it sets |
|---|---|---|
| `ask_wait_seconds` | `300` | how long a popup waits for the orchestrator before you see it (seconds, 300 at most) |
| `permission_mode` | `null` | the permission mode work sessions start in; `null` follows your Claude Code settings |
| `band_size` | `"medium"` | the band's size: `small`, `medium`, `large`, `off` |
| `band_mascot` | `"cat"` | the band's mascot |
| `theme` | `"auto"` | the colors of the board and the band: `auto` (light or dark, as your terminal is), `light`, `dark` |
| `diff_tool` | `"board"` | where **diff** opens: `board`, `gitk`, `git gui`, or a command of your own |

[Configuration](docs/guide.md#configuration) in the guide has the details. A setting OKe cannot use is pointed out as a session starts.

## 📖 Learn more

| | |
|---|---|
| [Starting sessions](docs/guide.md#starting-sessions) | where each session runs, worktrees, closing |
| [Handing over a running session](docs/guide.md#handing-over-a-running-session) | `/oke:adopt` |
| [Switches](docs/guide.md#switches-who-answers-a-session) | what the orchestrator may answer, and what is always yours |
| [The board](docs/guide.md#the-board) · [The band](docs/guide.md#the-band) | seeing it all |
| [Configuration](docs/guide.md#configuration) · [Privacy and cost](docs/guide.md#privacy-and-cost) | the rest |

OKe runs on your machine, with no server or daemon. Each session is billed to your own Claude account like any other, so more sessions cost more.
