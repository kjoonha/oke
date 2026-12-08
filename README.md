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
  <img src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-555" alt="Linux | Windows">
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

Learned facts never appear in the chat. They show in the band line, on the status line, in `oke learned` and in `oke board` in a shell.

## How it differs from Claude Code's built-in memory

| | Built-in memory | OKe |
|---|---|---|
| Unit | the project folder | a role (a PM): a name, a soul, a memory |
| Written by | the agent, during the work | hooks and a separate extractor, then a curator |
| Upkeep | none | caps, duplicate refusal, removal of what turned out wrong |
| Sessions | read at start | sessions of the same PM share it live (the newest facts arrive with the next prompt) |
| Control | edit the files | `oke undo`, `oke forget`, the ✕ in the band |
| Moving it | copy files | `oke pm export` and `oke pm import` |

## Requirements

- Claude Code 2.1.322 or later (a version with mod support)
- Python 3.8 or later (standard library only) and git
- herdr is not needed for basic mode (it is one way to run team mode).

## Install (online)

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

Update: `claude plugin marketplace update oke`, then `claude plugin update oke@oke`.

## Install (offline, e.g. an air-gapped cluster)

On a machine with internet, make one bundle. This folder is the whole install (no packages, no daemon, no database). `core.autocrlf=false` keeps LF line endings even when you build it on Windows.

```
git -c core.autocrlf=false archive --format=tar.gz -o oke.tar.gz HEAD .claude-plugin oke
```

On the target machine (Linux; tcsh works too):

```
mkdir -p ~/.claude/plugins/marketplaces/oke && tar xzf oke.tar.gz -C ~/.claude/plugins/marketplaces/oke
claude plugin marketplace add ~/.claude/plugins/marketplaces/oke
claude plugin install oke@oke
```

This is the same place a marketplace from GitHub lives. The plugin is read from this folder, so do not delete it (`claude plugin marketplace remove oke` removes it with the marketplace). For a new version, unpack it into the same folder again and run `claude plugin marketplace update oke`.

## Basic mode

Open Claude Code in any folder. There is nothing to run. (`oke` below is `python <plugin folder>/bin/oke.py`; Claude runs it for you.)

- **A session picks its PM.** At session start the session sees the roster of PMs (each name with its soul). It judges from the nature of your request, never from the folder alone, which PM fits, binds itself to it (`oke be <pm>`), works with that soul and memory, and tells you in one line which PM it works as. When none fits, it works plainly. Ask it to work as a PM and it binds itself to that one. `oke be --none --session <id>` unbinds a session.
- **Memory grows by hooks, not by the agent.** The Stop hook (each time the transcript has grown by `learn.every_kb` KB), PreCompact and SessionEnd start an extractor in the background: `claude -p` on `learn.model`, with no tools, reading a condensed transcript. It proposes what the next session of the PM should know: build and test commands, conventions, traps, your corrections, and the steps of a job it will do again. Nothing about a one-off task. It sees the PM's memory and every page of the PM whole (up to 24,000 characters; over that, the 40 page lines that best fit the session), so it can fix a line on a page the session never opened. A curator is the only writer: it refuses duplicates, text over a cap and text that reads like a prompt injection, and it removes an entry the session showed to be wrong (at most 3 per extraction). A hook returns at once and never blocks a turn.
- **PMs are reused.** The first PM is created automatically from the first session that teaches something. After that the curator maps a proposed new PM onto an existing one whose soul is close, and creates one only when none is.
- **Where to see it.** The band line above the prompt (`✦ <pm> · learned N today`, plus what the extractions cost today when that is more than zero; click it to list the last facts), a row on the status line under your own `statusLine` command (`👤 <pm>  💬 <context used>%  🧠 <memory.md used>%  ✨ <facts learned today>`), `oke board` in a shell, and `oke learned` (`--pm`, `--since`, `--limit`, `--json`). `oke pm list --json` gives each PM's soul, memory size and newest facts.
- **Undo and forget.** `oke undo [--pm <pm>]` puts back what the newest extraction wrote (it refuses when the files changed since). `oke forget "<text>" [--pm <pm>]` removes the one memory entry or page line holding that text. The ✕ next to a fact in the open band does the same as `oke forget`.
- **Where a fact came from.** Each wiki folder has a `.meta.json` beside its markdown: per-page use counts, and for each line the curator wrote, when and from which session, whether you said it or the session saw it, the repo and the files it is about. The markdown stays the source of truth; delete `.meta.json` and only counts and provenance go. `oke why "<text>" [--pm <pm>] [--json]` prints the record and whether its files still match. At session start a line whose files changed, vanished or lost a symbol since OKe learned it carries `[verify first: ...]` in the snapshot (page lines in a short `Verify first` block). The check only reads files; lines without a record, and imported ones, are never marked. `oke pm export --no-provenance` leaves the records out of a bundle.
- **`/oke:hire <role>`.** Looks for a PM that fits the role: use it as it is, rename it (and update its soul) or create a new one (`oke pm add <name> --about "<soul>"`). Then it offers to work as that PM in this session.
- **Another PM, as a subagent.** In a bound session, name another PM in your request and the session runs it as a subagent with the preamble `oke be <pm> --subagent` prints (its soul and snapshot). What that subagent learns goes to that PM.
- **Other PMs' pages.** A bound session starts with every other PM's soul line and page index. When your request reaches another PM's area, it reads the pages that fit (`oke wiki read <page> --wiki <pm>`, read-only) and tells you in one line which PM's page it read.
- **Share a PM.** `oke pm export <pm> [-o FILE]` writes its soul, memory and pages as one JSON bundle. `oke pm import <file|-> [--as <name>]` makes or extends a PM from a bundle. `oke pm import --from <CLAUDE.md|AGENTS.md|memory folder> [--as <name>] [--about "<soul>"] [--dry-run]` seeds a PM from existing notes: a model keeps the durable facts, and `--dry-run` prints them without writing.
- **The wiki.** `~/.oke/wiki` (`wiki_path`). Per PM: `soul.md` (at most 200 characters), `memory.md` (short facts, at most 2,200), `pages/<name>.md` (a topic each, at most 6,000, starting with a `when:` line). Shared by all PMs: `user.md` (your preferences, at most 1,375). One import holds at most 50 pages and 100 entries.
- **No permission guards.** Basic mode adds none: your own permission mode applies, and OKe refuses nothing in a session.

## Scheduled runs: `/oke:automate`

Run `/oke:automate` in any session and say what should run and how often. Claude asks for the prompt, folder, schedule, permission mode and optionally the model, then registers it with `crontab` (Linux, macOS) or Task Scheduler, folder `OKe` (Windows). Each run is a background session (`claude --bg`, named `auto-<name>-<MMDD-HHMMSS>`) in that folder; watch it with `claude attach <session>`.

- Schedules (local time): `every 30m`, `every 2h`, `daily 09:00`, `weekdays 09:00`, `weekly mon,thu 09:00`, and `cron <five fields>` outside Windows.
- The folder must be one Claude Code already trusts: a background session cannot answer the trust dialog. Nobody answers its permission dialogs either, and a run is skipped while the previous one still works.
- The computer must be on at that time; on Windows the user must be logged in.
- Each automation is a folder `$OKE_HOME/automations/<name>/`. `oke automate list`, `oke automate run <name>` and `oke automate remove <name>` work from a shell.

## Settings: `~/.oke/config.json`

Optional. Only the values you set override the defaults. OKe keeps its files in `~/.oke`; to use another folder, set `OKE_HOME` in the `env` of `~/.claude/settings.json`.

```json
{
  "wiki_path": "~/.oke/wiki",
  "theme": "disco",
  "statusline": true,
  "learn": {"model": "sonnet", "every_kb": 200}
}
```

- `learn.model`: the model that reads a session and proposes facts (default `sonnet`; `opus`, `sonnet`, `haiku` or a full model id). `learn.every_kb`: the KB a transcript grows by before the Stop hook extracts mid-session (default `200`); PreCompact and SessionEnd always extract.
- `wiki_path`: where the wikis live.
- `theme`: the characters in the band above the prompt: `disco` (default), `slime`, `mushroom`, `cute-dog`, `cute-cat`, `claude`, many animals and colour schemes (`tokyo-night`, `dracula`, `nord`, ...). An unknown name falls back to `disco`. A colour scheme theme colours the board too.
- `statusline`: `false` leaves OKe's row off the status line (terminal only). The row sits under your own `statusLine` command's output, or after its last row when the line has no row to spare, and drops its least needed parts first when it is too narrow.
- `icons`: the row's icons: `emoji` (default), `nerd` (a Nerd Font's Font Awesome glyphs) or `plain` (characters any font has).

Team keys (`models`, `lean_launch`, ...) are in [docs/team-mode.md](docs/team-mode.md).

## Team mode (experimental)

`/oke:team` turns the session into an orchestrator that runs several PMs at once, each as its own session, with a worker and a reviewer session for each job. It uses the same PMs, wikis and learning as basic mode. PMs run in herdr panes (herdr 0.9.5 or later) or, without herdr, as background `claude --bg` sessions. A background session cannot answer the trust dialog, so open `claude` once in `~/.oke` and in each git checkout or folder a job works in, and accept it. Team mode starts its agents with bypass or dontAsk permissions and keeps a safety block for OKe's state file; git is each agent's own judgment (your Claude Code deny rules still hold). You and the orchestrator settle what a job delivers: it brainstorms with you in popups, writes the design, has the PM read it first and asks you to approve it (approve / approve, and show me the plan / ask for changes / decide later). When a request also reaches another PM's area, the popup that picks the PM also asks which PMs it consults: the job stays one job of one PM, which asks them while it reviews the design and plans, and the plan's `## Consult` section holds what they answered. The PM plans the job itself and goes on to the work; you see the plan only when you asked to. Normal and large jobs are test first and reviewed; every job ends with the project's full test suite. `/oke:auto <request>` runs one job without asking you anything until its handover (pushing, merging, deleting and giving up are still asked). The orchestrator learns into the shared wiki and reads every PM's wiki index. OKe watches by time only: a PM, or a job's worker and reviewer, that owes an answer and does nothing for `watch_minutes` (default 10) is told about to the one in charge (the orchestrator, the PM), which finds out why and acts. You can type into a PM's pane, or into a running worker or reviewer, and talk to it directly. `/oke:board` opens the board in any session, a basic-mode one too: every PM with its jobs. Details, the board and the team settings: [docs/team-mode.md](docs/team-mode.md).

## Development

```
cd oke/bin && python -m unittest discover -p "test_*.py"   # CLI and runtime tests
claude plugin test oke                                     # mod (band, board, watch) tests
```
