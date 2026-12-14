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

<p align="center">
  <img src="docs/figures/basic-session.svg" alt="A Claude Code session bound to the PM shop: the band above the prompt says what the PM learned today" width="820">
</p>

## Install

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

You need Claude Code 2.1.322 or later, Python 3.8 or later, and git. Nothing runs in the background, and there is no database or server to set up.

## Basic mode: memory that works by itself

There is nothing to run. Work as you always do.

- **It learns by itself.** After a session, one short model call keeps what the next session should know: commands, conventions, traps, your corrections. Most sessions teach nothing, and then nothing is written.
- **Each session picks its PM** from what you ask, and tells you which in one line.
- **Your rules always hold.** Say "never push to main" and it becomes a rule every session of that PM is shown, apart from the facts it learned. Only your own words become rules: a rule the model guessed, or one from someone else's bundle, is kept as a plain fact.
- **Memory without a cap, a start within a budget.** A PM keeps every fact it learns. A session starts with its rules and the facts learned in this repository first, then the newest, and finds the rest by search: its first prompt brings in the lines that fit it, and `/oke:memory search` finds the rest, past sessions' journal included.
- **Newer wins, stale is flagged.** Each line records when it was said and which files it is about. A fact said earlier never overwrites one said later, and a line whose file changed since shows `[verify first]` until the session checks it.
- **Search in your language (optional).** A local multilingual embedding model finds an English wiki line from a Korean question; without it, search works by words. One command installs it, offline too.
- **You see what it learned** in the line above the prompt: `✦ backend · learned 3 today`.

## Control it

| You want to | Do this |
|---|---|
| See what OKe knows | `/oke:memory`, or click the line above the prompt |
| Search what OKe knows, and what past sessions did | `/oke:memory search <words>` |
| Give a PM a rule every session follows | `/oke:memory pin <rule>` (see them: `/oke:memory rules`) |
| Remove a wrong fact | `/oke:memory forget <text>`, or the ✕ beside it |
| See where a fact came from | `/oke:memory why <text>` |
| Undo the latest learning | `/oke:memory undo` |
| Keep a folder private | `/oke:memory exclude` |
| Stop learning for a while | `/oke:memory pause`, then `resume` |
| Make a PM yourself | `/oke:hire <role>` |
| Search across languages (optional) | `oke setup embeddings` ([offline too](docs/basic-mode.md#search-in-your-language-optional-embeddings)) |
| Start a PM from a repository's commit messages | `oke pm import --from-git <repo>` |
| Give the PM to Codex, Cursor and other agents | `oke pm export <pm> --agents-md -o AGENTS.md` |

## Does it help?

**Traps.** Five projects each hide a trap, such as a test that needs an environment variable. We ran 15 sessions with memory and 15 without:

| | Without OKe | With OKe |
|---|---|---|
| Tasks passed | 11 / 15 | 15 / 15 |
| Fell into the trap | 7 | 0 |
| Average turns | 8.2 | 6.9 |

**Public benchmarks**, run through OKe as it ships (sonnet):

| Benchmark | What it asks | OKe |
|---|---|---|
| [MemoryCode](https://arxiv.org/abs/2502.13791) (ACL 2025), 14 dialogues | Follow a mentor's coding rules, given and updated across sessions | **0.99** of the latest rules kept (no memory: 0.00; the whole history pasted in: 0.99) |
| [Hindsight](https://github.com/vectorize-io/hindsight)'s memory evals | Keep the right facts; a later statement replaces an earlier one | 19 / 22 retained, 5 / 5 updates, 8 / 8 coding sessions |
| LOCOMO, claude-mem's search eval | Find the dialogue turns that answer each of 1,535 questions | recall@10 **0.65** (claude-mem's published 0.56) |

Details: [bench/memory/RESULTS.md](bench/memory/RESULTS.md).

## OKe and claude-mem

Both remember across Claude Code sessions. They make different trades:

| | OKe | [claude-mem](https://github.com/thedotmack/claude-mem) |
|---|---|---|
| What it keeps | Short facts, your rules and step-by-step pages, by role (PM) | An observation of the session's tool activity, and a summary per session, by project |
| How it learns | One model call per session part, after it; most write nothing | An observer agent turns tool activity into observations as you work |
| Where it lives | Plain markdown in `~/.oke`: read it, edit it, keep it in git | SQLite and a Chroma vector store in `~/.claude-mem` |
| What runs | Nothing in the background: Claude Code's hooks only | A local worker service (Bun) with a web viewer |
| Needs | Python 3.8+, git | Node.js 20.19+ or 22.12+, Bun, uv |
| A session starts with | The PM's rules, then its facts for this repository and the newest, within a budget | A compact index of past observations; details fetched on demand |
| Rules you set | `rules.md`: shown to every session of the PM | My Rules: it suggests rules from how you work; the ones you approve go to Claude Code |
| Search | `oke recall`: words, plus optional local multilingual embeddings | MCP search tools: SQLite FTS5 plus Chroma |
| Other agents | Export a PM as `AGENTS.md` for Codex, Cursor and others | Installs into Codex and many other agents |
| Search benchmark (LOCOMO, claude-mem's eval) | recall@10 0.65 | recall@10 0.56 (published) |

## Team mode (experimental): a team of Claude sessions

`/oke:team` turns a session into an **orchestrator**. Tell it what you want; it gives each job a **PM session** of its own, in its own git worktree, which runs **worker** and **reviewer** subagents and reports back. You approve the design and choose what happens to the result: merge, pull request or keep. Every role learns through the same memory as basic mode.

<p align="center">
  <img src="docs/figures/team-herdr.svg" alt="Team mode in herdr: the orchestrator you talk to, a job PM per job in its own worktree, and the sidebar that shows each agent's state" width="100%">
</p>

The board (`/oke:board`) shows every job at a glance: where it is, what it waits for, and who works on it.

<p align="center">
  <img src="docs/figures/board.svg" alt="The OKe board: each job with its step bar, the jobs waiting on you, and each job's PM, workers and reviewer" width="560">
</p>

It runs best in [herdr](https://herdr.dev), where each job PM gets a tab of its own; a plain terminal works too. More: [docs/team-mode.md](docs/team-mode.md).

## Privacy and cost

- Everything OKe keeps is plain markdown in `~/.oke`, on your machine.
- Learning uses your own Claude account. It costs about two cents a session and stops for the day at $2.
- Passwords, tokens and keys are never stored, and are blanked before a session reaches the learner. Wrap anything else in `<private>...</private>` and OKe never reads it, even where the assistant repeats it.

## More

- [How it works, every setting, offline install](docs/basic-mode.md)
- [Team mode](docs/team-mode.md)
- `/oke:automate`: run a prompt on a schedule
