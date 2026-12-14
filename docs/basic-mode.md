# OKe basic mode in detail

The [README](../README.md) is the short version. This page is everything basic mode does, its settings and the offline install.

## Basic mode

Open Claude Code in any folder. There is nothing to run. (`oke` below is `sh <plugin folder>/bin/oke`, which runs `bin/oke.py` with python3 or python; Claude runs it for you, and `/oke:memory` runs the memory commands.)

- **A session picks its PM.** At session start the session sees the roster of PMs (each name with its soul). It judges from the nature of your request, never from the folder alone, which PM fits, binds itself to it (`oke be <pm>`), works with that soul and memory, and tells you in one line which PM it works as. When none fits, it works plainly. Ask it to work as a PM and it binds itself to that one. `oke be --none --session <id>` unbinds a session. Binding asks you nothing: OKe's mod allows `oke be` and OKe's read-only commands (`learned`, `why`, `learn status`, `pm list`, `wiki read`) without a permission prompt, and only those, with nothing else on the command line.
- **Memory grows by hooks, not by the agent.** The Stop hook (when the transcript has grown by `learn.first_kb` KB for a session's first extraction, then each `learn.every_kb` KB), PreCompact and SessionEnd start an extractor in the background: `claude -p` on `learn.model`, with no tools, reading a condensed transcript. It proposes what the next session of the PM should know: build and test commands, conventions, traps, your corrections, and the steps of a job it will do again. Nothing about a one-off task. It sees the PM's memory and every page of the PM whole (up to 24,000 characters; over that, the 40 page lines that best fit the session), so it can fix a line on a page the session never opened. A session shorter than `learn.min_chars` (an empty or one-line session) asks no model. A curator is the only writer: it refuses duplicates, text over a cap, text that reads like a prompt injection and secret values (tokens, keys, passwords, a password in a URL: a wiki follows the PM into every folder and into exported bundles, so the line must say where the secret lives instead), and it removes an entry the session showed to be wrong (at most 3 per extraction). A hook returns at once and never blocks a turn.
- **PMs are reused.** The first PM is created automatically from the first session that teaches something. After that the curator maps a proposed new PM onto an existing one whose soul is close, and creates one only when none is.
- **What sessions learn elsewhere.** A bound session gets the facts its PM learned in other sessions with your next prompt, for the model only (OKe's mod adds them; a prompt with nothing new runs no Python).
- **Where to see it.** The band line above the prompt (`✦ <pm> · learned N today`, plus what the extractions cost today when that is more than zero; click it to list the last facts), a row on the status line under your own `statusLine` command (`👤 <pm>  💬 <context used>%  🧠 <memory.md used>%  ✨ <facts learned today>`), `oke board` in a shell, and `oke learned` (`--pm`, `--since`, `--limit`, `--json`). `oke pm list` gives each PM's soul, memory size and newest facts.
- **`/oke:memory`.** Lists the newest facts and whether learning is on; `/oke:memory forget <text>`, `undo`, `why <text>`, `pause`, `resume`, `exclude [folder]`, `include [folder]` and `status` do what the commands below do.
- **Pause, exclude, cap.** `oke learn pause` stops all learning until `oke learn resume`. `oke learn exclude [<folder>]` (default: the current folder; `--remove` takes it back) means OKe never reads a session in that folder or below it, say a client's repository. `learn.daily_usd` (default 2.00) stops extraction for the day once that day's extractions cost that much; the band says so once. `oke learn status` prints all of it and today's cost.
- **Undo and forget.** `oke undo [--pm <pm>]` puts back what the newest extraction wrote (it refuses when the files changed since). `oke forget "<text>" [--pm <pm>]` removes the one memory entry or page line holding that text. The ✕ next to a fact in the open band does the same as `oke forget`.
- **Journal and search.** Each extraction also leaves one to three lines of what that part of the session did and left open, in `~/.oke/journal/<pm>/<YYYY-MM>.md` (sessions bound to no PM: `_unbound`). It is not wiki: no session starts with it, and it may hold the task's progress. A month's file goes after `learn.journal_days`; text the curator would refuse (an injection, a secret) is dropped. `oke recall <words> [--pm <pm>] [--no-journal] [--limit N] [--json]` searches every PM's memory and page lines, the shared wiki and the journal (BM25, Korean by syllable pairs), best first, read-only; a session is told to use it when its snapshot does not answer, and OKe's mod lets it run without a prompt.
- **Rules and facts.** A PM's wiki keeps two kinds of line. `rules.md` holds standing rules the user gave ("never push to main"): every session of the PM is shown them whole, so it is capped at 2,200 characters, and when it is full a new rule is kept in `memory.md` and the band asks the user to tidy the rules (`oke rules [add <text> | remove <piece>] [--pm <pm>]`, `/oke:memory rules`, `pin`, `unpin`; `--pm shared` holds rules for every PM). `memory.md` holds the facts OKe learned and has no cap. A session's snapshot shows the facts learned in its own repository first, then the newest, within 2,200 characters, and says how many more it left out; on the session's first prompt the mod searches the PM's wikis with the prompt and adds the lines that fit and that the snapshot did not show (at most 1,500 characters, once per session). The extractor sees a long `memory.md` in part: the lines the snapshot shows and those that fit the session. Upgrading moves, once, the `memory.md` entries the user said (their record's evidence is `user`) to `rules.md`, after copying the files to `~/.oke/backup/`; `oke learn migrate --undo` puts them back.
- **Search by time.** `oke recall --since 7d` (or `12h`, or a date; `--until` likewise) keeps what was learned or done in that time; with no words it lists the newest. The words are the wiki's own: a session is told to search with the terms the wiki uses (identifiers, commands, English terms when it is written in English), so it translates its question itself.
- **Private text.** Before the learner reads a session, OKe blanks `<private>...</private>` (an unclosed tag: to the end of the message) and the secret values the curator refuses (tokens, keys, passwords).
- **Where a fact came from.** Each wiki folder has a `.meta.json` beside its markdown: per-page use counts, and for each line the curator wrote, when and from which session, whether you said it or the session saw it, the repo and the files it is about. The markdown stays the source of truth; delete `.meta.json` and only counts and provenance go. `oke why "<text>" [--pm <pm>] [--json]` prints the record and whether its files still match. At session start a line whose files changed, vanished or lost a symbol since OKe learned it carries `[verify first: ...]` in the snapshot (page lines in a short `Verify first` block). The check only reads files; lines without a record, and imported ones, are never marked. `oke pm export --no-provenance` leaves the records out of a bundle.
- **`/oke:hire <role>`.** Looks for a PM that fits the role: use it as it is, rename it (and update its soul) or create a new one (`oke pm add <name> --about "<soul>"`). Then it offers to work as that PM in this session.
- **Another PM, as a subagent.** In a bound session, name another PM in your request and the session runs it as a subagent with the preamble `oke be <pm> --subagent` prints (its soul and snapshot). What that subagent learns goes to that PM.
- **Other PMs' pages.** A bound session starts with every other PM's soul line and page index. When your request reaches another PM's area, it reads the pages that fit (`oke wiki read <page> --wiki <pm>`, read-only) and tells you in one line which PM's page it read.
- **Seed from git.** `oke pm import --from-git <repo> [--since "90 days ago"] [--as <name>] [--about "<soul>"] [--dry-run]` reads the repository's commit messages (no diffs, no merges, newest first, 400 at most, default the last 180 days) and keeps the rules, traps and commands they state. A commit message is never the user's word: it makes no `user` fact.
- **AGENTS.md.** `oke pm export <pm> --agents-md [-o AGENTS.md]` writes the PM's soul, memory and pages as AGENTS.md-style markdown, for Codex, Cursor and other agents that read it.
- **Share a PM.** `oke pm export <pm> [-o FILE]` writes its soul, memory and pages as one JSON bundle. `oke pm import <file|-> [--as <name>] [--keep-rules]` makes or extends a PM from a bundle. A bundle may be anyone's, so its rules come in as facts; `--keep-rules` keeps them as rules (your own bundle). `oke pm import --from <CLAUDE.md|AGENTS.md|memory folder> [--as <name>] [--about "<soul>"] [--dry-run]` seeds a PM from existing notes: a model keeps the durable facts, and `--dry-run` prints them without writing.
- **The wiki.** `~/.oke/wiki` (`wiki_path`). Per PM: `soul.md` (at most 200 characters), `rules.md` (standing rules, at most 2,200), `memory.md` (short facts, no cap), `pages/<name>.md` (a topic each, at most 6,000, starting with a `when:` line). Shared by all PMs: `user.md` (your preferences, at most 1,375). One import holds at most 50 pages and 100 entries.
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
  "learn": {"model": "sonnet", "every_kb": 200, "first_kb": 50, "min_chars": 150, "daily_usd": 2.0,
            "enabled": true, "exclude": [], "journal_days": 90}
}
```

- `learn.model`: the model that reads a session and proposes facts (default `sonnet`; `opus`, `sonnet`, `haiku` or a full model id). On the memory bench haiku costs about a sixteenth of sonnet and recalled 9 of 11 facts to sonnet's 10, with the same precision ([bench/memory/RESULTS.md](../bench/memory/RESULTS.md)).
- `learn.every_kb`: the KB a transcript grows by before the Stop hook extracts mid-session (default `200`); `learn.first_kb` the same for a session's first extraction (default `50`, `0`: as `every_kb`). PreCompact and SessionEnd always extract.
- `learn.min_chars`: a condensed session shorter than this asks no model (default `150`).
- `learn.daily_usd`: no extraction once today's extractions cost this much (default `2.0`; `0`: no cap).
- `learn.journal_days`: how long the journal keeps a month's file (default `90`; `0`: no journal).
- `learn.enabled`: `false` pauses learning (`oke learn pause`). `learn.exclude`: folders whose sessions OKe never reads (`oke learn exclude`).
- `wiki_path`: where the wikis live.
- `theme`: the characters in the band above the prompt: `disco` (default), `slime`, `mushroom`, `cute-dog`, `cute-cat`, `claude`, many animals and colour schemes (`tokyo-night`, `dracula`, `nord`, ...). An unknown name falls back to `disco`. A colour scheme theme colours the board too.
- `statusline`: `false` leaves OKe's row off the status line (terminal only). The row sits under your own `statusLine` command's output, or after its last row when the line has no row to spare, and drops its least needed parts first when it is too narrow.
- `icons`: the row's icons: `emoji` (default), `nerd` (a Nerd Font's Font Awesome glyphs) or `plain` (characters any font has).

Team keys (`models`, `lean_launch`, ...) are in [team-mode.md](team-mode.md).

## Search in your language (optional embeddings)

Without anything more, `oke recall` and the first-prompt search match words. `oke setup embeddings` adds a small local multilingual model (multilingual-e5-small, about 120 MB) so a question in one language finds a wiki line written in another: a Korean question finds an English line. Search then ranks by both, words and meaning (fused by rank), and a question made only of identifiers (`add_tax`, `SHOP_ENV`) still ranks by words alone. Nothing leaves the machine.

```
oke setup embeddings                 # install online: a venv with onnxruntime, tokenizers and numpy, and the model
oke setup embeddings --status        # what is installed, and a test encode
oke setup embeddings --remove        # delete the venv, the model and the cache
```

The packages go into a venv of their own (`~/.oke/venv`, or under `$OKE_EMBED_HOME`), made by the Python that runs OKe: your system Python is never touched. The vectors are a cache in SQLite (`~/.oke/index`); the markdown stays the source of truth, and a missing or broken cache only means search by words.

Offline (an air-gapped machine): on a machine with internet, `oke setup embeddings --bundle DIR --platform linux --python 3.11` puts the wheels and the model in one folder for that platform and Python version. Carry the folder over (FTP is fine) and run `oke setup embeddings --from DIR`.

## Install (offline, e.g. an air-gapped cluster)

On a machine with internet, make one bundle. This folder is the whole install (no packages, no daemon, no database); the optional embeddings bundle separately, below. `core.autocrlf=false` keeps LF line endings even when you build it on Windows.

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

## Update

`claude plugin marketplace update oke`, then `claude plugin update oke@oke`.

## Development

```
cd oke/bin && python -m unittest discover -p "test_*.py"   # CLI and runtime tests
claude plugin test oke                                     # mod (band, board, watch) tests
python bench/memory/eval.py outcome --dry-run              # the memory benches (paid without --dry-run)
```

`oke/bin/oke.py` is the command line: basic mode's commands run on `core.py`, `basic.py` and `learn.py` alone; team mode lives in `team.py`.
