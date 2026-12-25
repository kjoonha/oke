# OKe guide

Everything about OKe, in detail. For the short version, see the [README](../README.md).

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

- Claude Code 2.1.348 or later. OKe relies on cross-session `SendMessage` (on Windows since 2.1.239), `claude agents --json --all` with `waitingFor` (2.1.169), PreToolUse hooks answering `AskUserQuestion` (2.1.85), and a mod renaming its session, which was checked on 2.1.348.
- Python 3.8 or later
- git
- the [superpowers](https://github.com/obra/superpowers) plugin. Work sessions follow its workflow, and `oke start` stops with a hint when it is missing:
  ```
  claude plugin install superpowers@claude-plugins-official
  ```
- [herdr](https://herdr.dev) 0.9.0 or later, or [herdr-app](https://github.com/herdrdev/herdr-app) (checked with 0.1.21 and herdr-core 0.1.23) (optional). Without them, sessions run in the background.

Then install OKe:

```
claude plugin marketplace add kjoonha/oke
claude plugin install oke@oke
```

OKe never chooses a model or an effort. Each work session uses your own Claude Code settings. To change them, type `/model` in that session.

### Upgrading to 1.4

`/oke:automate` (scheduled prompts) is gone. If you used it, run `oke automate list` and `oke automate remove <name>` **before** you update. If you have already updated, delete what is left by hand: the lines that end in `# oke-automate:<name>` in `crontab -e` (Linux, macOS), or the tasks in the `OKe` folder of Task Scheduler (Windows).

### Upgrading from 0.9

OKe 1.0 does one thing: it runs work sessions. Team mode is gone, and so are the memory features (`/oke:memory`, `/oke:hire`, PMs, learning). Your old data in `~/.oke` is left as it is. OKe 1.0 does not read it; delete it by hand if you do not need it.

## Starting sessions

Open any Claude Code session and type `/oke:orchestrate`. That session becomes your orchestrator, and takes the name `oke-orchestrator`. Then tell it what you want, in your own words:

```
Fix the login timeout bug, and in a separate session add CSV export to the report page.
```

It starts one work session per job, named by the job. It splits the work only the way you say. Each session gets:

- **its own worktree** on a new branch `oke/<name>`, when the folder is in a git repository (a folder outside git is used as it is),
- a first prompt that says you delegated this work to the session named `oke-orchestrator`, whose messages speak for you for this work, and that your own words come first; then your request, word for word, and then a few lines from OKe: the folder it works in (and its worktree, when it has one), to follow the superpowers workflow, and to ask the way it would ask a person.

Where the session runs:

| Your orchestrator runs | The work session runs |
|---|---|
| inside herdr | in a new herdr tab (not focused), in the worktree's workspace. Worktrees go under `~/.herdr/worktrees/<repo>/`. |
| inside [herdr-app](https://github.com/herdrdev/herdr-app) (the desktop app) | in a new tab of the orchestrator's space. Worktrees go under `<repo>/.claude/worktrees/`. |
| outside both | as a background session (`claude --bg`). See them with `claude agents`, open one with `claude attach <name>`. Worktrees go under `<repo>/.claude/worktrees/`. |

Claude Code asks once whether you trust a folder. OKe answers that for a new worktree only when you already trust its repository; for a repository you never opened Claude in, the question is yours: the start says so, and a background session does not start until you do.

In herdr-app, a session's tab does not take the focus, and it keeps running when you close the orchestrator's tab or the window. Closing the session's own tab ends it. Claude there gets the environment of your login, not of the orchestrator's shell: a `CLAUDE_CONFIG_DIR` you export only in a shell does not reach it. An `hc` terminal that the app does not show counts as outside herdr.

When a session is done, ask the orchestrator to close it (its tab or background session). The close says what it did. In herdr it also closes the empty shell of a repository workspace opened for a session, unless a command is running or half typed in it. An adopted session in a herdr or herdr-app tab has its pane closed, and an adopted background session (`claude --bg`) is stopped and removed, as for a started one. An adopted session in a plain terminal is not stopped: OKe says so, and you end it in its own window. To let any session go and keep it running, say "stop watching X" (`oke release <name>`).

Once a session's work is merged into the branch it started from, closing it also removes the worktree and the branch OKe made for it; **diff** still shows what it changed. They stay when anything would be lost: a commit that is not merged, a file in no commit, an ignored file that is not a cache (`.env`; `node_modules` and the like are caches), or another session that works there. The close says why.

### A session that ended in the middle

A crash, a restart of herdr or of the computer can end a session in the middle of its work. The board keeps it under **NEEDS YOU**, with `ended in the middle of its work`. **resume** there, or `oke resume <name>`, opens the same session again in its worktree, with its conversation, and tells it to go on. What it was waiting to ask, it asks again. It opens where you run it: a herdr or herdr-app tab, or the background. One closed with `oke close` is not listed there, and can be resumed too, as long as its worktree is there. An adopted session of a plain terminal is resumed in that terminal (`claude --resume`).

### One after another

"Once login-fix is merged, add the audit log in a separate session." The orchestrator queues it (`oke start audit-log --after login-fix`): nothing runs yet, and the board lists it under **WAITING FOR ANOTHER**. When all of login-fix's commits are in its local base branch, the orchestrator starts it, from that branch, so it builds on the merged work.

- It needs an orchestrator that watches. login-fix must have a worktree OKe made: of an adopted session, or one outside git, OKe cannot tell when it is merged.
- A squash merge, or a PR merged on the remote that you have not pulled, is not seen. Say "start audit-log now" (`oke start audit-log --now`); it works at any time.
- If login-fix ends or is released without its merge, audit-log does not start by itself: the board moves it to **NEEDS YOU**. Start it now, or drop it with `oke release audit-log`.
- A start that fails puts it back, under **NEEDS YOU**; the orchestrator does not try again by itself.

## Handing over a running session

You may already be partway through work in a session you opened yourself, in a plain terminal, a herdr or herdr-app tab or the background (`claude --bg`). To have the orchestrator watch it, type this in that session:

```
/oke:adopt login-fix keep the API the same
```

The first word is the name; the rest is an optional note for the orchestrator. The session then works like one OKe started: it has a board row, switches, held popups and watch lines. What it does:

- It says to the session, as your own words, that you delegated this work to `oke-orchestrator`. Your own words still come first.
- It records what the orchestrator needs to judge as you would: your note, and every message you typed in the session so far (not slash commands or `!` shell lines), in `request.md` under `~/.oke/work/<name>/`.
- The session stays where it is. It gets no worktree. Its boundary is the git top of its folder, or the folder when it is outside git; permission requests beyond it follow [the same rules](#switches-who-answers-a-session) as any session's.
- The session's name changes to `<name>`. Switches start at the defaults (both off).
- It does not change the flow the session was in.

`/clear` keeps the session adopted: the band, the switches and held popups go on under its new id (Claude Code 2.1.214 or later; a session `oke start` made is kept the same way). The `/clear` also empties the conversation, and with it your line that the orchestrator speaks for you, so OKe tells the session again: not in your voice, but as a note that you handed it over before the `/clear` and have not taken it back. `oke release <name>` takes it back. The rest of the conversation is gone: what the session should still know of the work, tell it yourself. A session that still runs keeps the name it was adopted under; another name is refused.

An adopted session cannot become the orchestrator: `/oke:orchestrate` in it is refused until you release it (`oke release <name>`).

Whether the orchestrator's messages reach an adopted session goes by Claude Code's `crossSessionInbound`. Left unset, they do when both sessions run in `bypassPermissions` mode or neither does; when only one does, each message waits in the session for you to approve it, and expires after a few minutes. To let them through, set `"crossSessionInbound": "accept"` in your user settings (`~/.claude/settings.json`; a project's own `accept` is ignored). It lets in every session of yours, not only the orchestrator. `/oke:adopt` prints a line about it unless it is `accept`. OKe never edits your settings.

To stop, tell the orchestrator "stop watching login-fix" (or run `oke release login-fix`). The session keeps running and OKe lets it go.

## The superpowers flow

The flow is superpowers' own, with no OKe changes: the session judges how big the job is, designs before it builds, asks for approval, writes a plan, works, has the branch reviewed, and at the end asks how to hand off. At the handoff, tests must pass, and you pick one: merge locally, push and open a PR, or leave it as it is. Nothing is discarded unless you say "discard".

## Switches: who answers a session

Each session has two switches, on or off:

- **auto-answer** (`answer` in the CLI): everything before the handoff. Picking an approach, design and plan approval, questions while it works, recovering from an error, permissions that stay inside its worktree.
- **auto-ship** (`ship` in the CLI): the handoff itself and what follows (merge locally, push and open a PR, leave it).

With a switch on, the orchestrator watches that session and answers it as you would: a plain question by message, a popup or permission dialog through OKe. With both off, the orchestrator sends nothing and holds nothing; you answer the session yourself. One exception: when `oke start` could not deliver a session its request (its window showed something only you can answer), the orchestrator sends it once the session takes input, whatever the switches.

New sessions take the defaults (both off). After your first session starts, the orchestrator asks once whether it should answer it for you, and new ones too; it turns nothing on without your yes. You can change them, or one session's, at any time on the board or by telling the orchestrator ("turn auto-answer on for login-fix", "switch everything on").

The switches decide who answers and who merges. When your request leaves a choice open and nothing in the repository settles it, the orchestrator takes the likeliest. If the choice changes the results people get (how an amount is rounded, what counts as a duplicate), its report on the finished work lists it under **Decided for you**, with what the other answer would give. `oke decisions` lists every answer it gave.

What you say in words goes before the switches. With both on, "if you make a choice that changes the results, don't merge" makes it ask you before the merge when such a choice came up. It has to judge that itself, so for work you must see before it is merged, turn auto-ship off.

### What is always yours

With a switch on, the orchestrator decides what it answers itself and what it brings to you. Its instructions say that these are yours, whatever the switches say:

- a permission request to read or change a file outside the session's worktree with a file tool, to delete there, or to install for the whole computer,
- anything that cannot be undone, or whose damage cannot be put right (discard, deleting files never committed, `reset --hard`, a force push, destroying a server or a database),
- with auto-ship off, a push and opening or merging a PR.

**What the orchestrator judges.** Everything else that acts outside the worktree: a deploy, an upload, a remote shell, a connected (MCP) tool, a shell command that writes outside (`cp`, `mv`, `tee`, `>`). What your request or the plan you approved calls for goes ahead. An ordinary step that changes nothing outside does too. What you did not ask for, or what it cannot tell, comes to you.

**Which part is code.** The instructions decide; code only backs them up. When Claude Code asks for a permission, OKe reads the request before the orchestrator sees it and shows you the plainest ones itself: file tools outside the worktree, and shell commands such as `git push --force`, `git reset --hard`, `git clean -f`, `rm` outside the worktree, `npm install -g`, `pip install --user`, `npm publish` or `gh issue comment`. With auto-ship off, `git push` and `gh pr create` or `merge` too. It knows a fixed set of commands and reads them as written, so for any other command, and for what a script or an alias does inside, you rely on the orchestrator's judgment, which can be wrong. `oke decisions` lists what it allowed.

**What nobody is asked about.** The orchestrator and OKe both see only what Claude Code asks. In `bypassPermissions`, for a command your settings already allow, and for one that auto mode lets through by itself, there is no request: the command runs, a force push included, and neither you nor the orchestrator is asked. If you want to be asked, set [`permission_mode`](#configuration) to `manual` or `acceptEdits`, and keep such commands out of your allow list. For work that must not reach a remote, say so in the request.

**What you refused stays refused.** When you say no to a session's permission dialog, `oke look` and `oke decisions` show it, and the orchestrator does not ask the session for it again unless you say so.

For what is yours, the orchestrator lets the session's own popup or dialog show and tells you in one line which session is waiting, quoting its question. Open the session (the board's **go to session**) and answer there.

How it works: a session with a switch on holds its popup or permission dialog for a moment while the orchestrator is watching (at most 5 minutes, `ask_wait_seconds`). If you switch the session off, the popup shows to you at once; if the orchestrator stops watching, it shows within about half a minute.

### What the orchestrator decided

`oke decisions <name>`, or asking the orchestrator "what did you decide for login-fix?", lists what it answered for you, oldest first, with what each answer was to:

```
12-20 14:02  permission  Bash: npm install csv-stringify -> allow
12-20 14:10  question    Which CSV encoding? -> UTF-8 with BOM
12-20 14:25  message     Approach A or B? -> Go with A.
12-20 14:31  permission  Bash: terraform destroy -> left to you
12-20 14:33  permission  Bash: git push --force -> you refused it: not on this branch
```

The messages are read from the session's transcripts, the ones from before a `/clear` too. If you used the name before, only the session that has it now is listed. `--json` gives the whole answers.

`oke decisions` with no name lists every session's decisions, released ones included, oldest first, each line with its session's name. `--since` shows only from that time on, with a name too. After a night:

```
oke decisions --since 8h                the last 8 hours (30m: minutes, 2d: days)
oke decisions --since 23:00             since the latest 23:00 that has passed
oke decisions --since "12-22 23:00"     since then (12-22 or 2026-12-22 alone: from midnight)
```

A session released before this existed shows only its popup answers.

## The board

`/oke:board` opens a pane that groups the work sessions by whose turn it is:

- **NEEDS YOU**: the session waits and only you will answer it. Its switches are off, or its question is one that is always yours, or no orchestrator is watching, or the orchestrator did not answer in time. The line says what it asks (`? Bash: git push --force`). A session that [ended in the middle](#a-session-that-ended-in-the-middle), and one whose request `oke start` could not deliver, are here too (the line of that one says `request not delivered`).
- **FOR THE ORCHESTRATOR**: the session waits, but a switch is on and the orchestrator watches, so it is the orchestrator's turn: a popup held for it, or a finished turn it will reply to.
- **WORKING**: the session is busy and no popup is held for it. A session whose state cannot be told (the running sessions cannot be listed) is here too.
- **WAITING FOR ANOTHER**: the session has not started yet; it does once another's work is merged ([One after another](#one-after-another)).
- **DONE**: the session is not running, and it was closed with `oke close` or had finished its turn. These are hidden: **show 2 closed** at the bottom shows them, **hide closed** hides them again.

Each session is one line: its switches (**answer**, **ship**, or **yours** when both are off), its last line or the popup it holds (a permission says what it would run, such as `? Bash: npm install csv-stringify`), and its buttons: **diff** when it has one, **go** on a session that needs you (**resume** on one that ended in the middle), and **>** to open it. A line under **NEEDS YOU** also shows, before its buttons, how long the session has been waiting for you (`12m`, `2h`). A second line gives the orchestrator's last word to it and how long ago.

An opened session shows its whole message, what it waits for, and **auto-answer on / off**, **auto-ship on / off** and **go to session** (its herdr or herdr-app tab, or the `claude attach <name>` line for a background session). One session is open at a time.

**Same files**: when two sessions of one repository have both changed a file, committed or not, each row says so: `same files as csv-export: report.py`. Their merges may conflict there; whether the lines do is not judged. It goes away once one of them is merged. The list is up to half a minute old, and sessions that share one folder are left out.

**Tokens**: an opened session shows what it used so far, its subagents and what came before a `/clear` included: `45k tokens written, 1.2M read (+23M from the cache)`. No price: that depends on your plan and the model.

**Memo**: an opened session has a field for a note to yourself ("check the tests before merging"). Enter saves it, an emptied one is deleted, and a newline is typed as in Claude Code's own prompt. It stays in full in the opened session and shows as two lines at most under a closed one. `oke board`'s text shows all of it. No model is involved in writing it. The orchestrator can read it, and is told that it is no instruction. A memo goes with its session: `oke release` deletes it.

**Diff**: **diff** on a session's line shows everything it changed as if it were one commit, however many it made: files not committed yet are included and marked, and it still works after the merge and once the worktree is gone. It takes the board's place: one line per file, **>** opens one, **open all** opens them, **back** returns. No model sums anything up. `oke diff <name>` prints the same. To see it in a program of your own, set [`diff_tool`](#configuration). A session you adopted shows what changed since it began, what it committed before `/oke:adopt` included: OKe takes the commit the folder was on at the first line of the session's transcript. So commits others made in that folder since then, and what a `pull` brought, can be in it too, and so can a branch's earlier commits when the session switched to it. When the session made a worktree and was adopted in it, the diff begins where the worktree was made: what it committed elsewhere before that is not in it. After a `/clear`, a session not adopted before counts from the `/clear`. In a repository that had no commit when the session began, the first commit is not in it. git forgets where a folder was after 90 days by default, so an older session counts from the oldest point git still knows. One adopted with an earlier OKe shows its earlier work once you type `/oke:adopt <name>` in it again.

The top line shows the band's mascot, whether the orchestrator watches, and how many sessions are in each group but **DONE** (the **show … closed** button counts those). **new: off/off** shows the switches new sessions start with; press it for the buttons that change them.

### Notifications

OKe raises none of its own: your terminal, Claude Code and herdr already do, and one more would only repeat them. To hear when a session needs you, set up the one you use:

- **herdr**: plays a sound by default when a background agent finishes or needs input. For a popup too, set `delivery = "system"` under `[ui.toast]` in its `config.toml`, then run `herdr server reload-config`. herdr does not know which sessions the orchestrator will answer, so it may also tell you about those.
- **Claude Code**: `preferredNotifChannel` in your Claude Code settings. By default (`auto`) Ghostty, Kitty and iTerm2 show a desktop notification and most other terminals show nothing; `"terminal_bell"` rings the bell instead.

A background session you are not attached to has no terminal to notify you in. Without herdr, look at the board's **NEEDS YOU** for those.

## The orchestrator

`/oke:orchestrate` makes the current session the orchestrator. There is one at a time: typing it in another session moves the role there, and the old one gives up the name `oke-orchestrator`. The role stays across `/clear`: OKe tells the emptied session that it still is the orchestrator and to read its instructions again (Claude Code 2.1.214 or later). To end it, say so (`oke orchestrate --stop`); the work sessions go on, and nobody answers them. It is your stand-in, not a supervisor.

Talk to it as you would to a person:

- "Start these three as separate sessions."
- "Tell all of them to rebase on main."
- "What is everyone doing?"
- "Turn the switches on for the docs session."

It watches with `oke watch`, a plugin monitor that starts with `/oke:orchestrate` and runs for the whole session: each time a watched session ends a turn, waits on a dialog, has a held popup or exits, one line wakes it. It reads the session (`oke look <name>`) and answers it, or leaves it to you.

## The band

A small animated strip above the prompt, in the orchestrator and in every work session, so you can tell at a glance whether the orchestrator is watching this one. It takes a fixed height and never grows with the number of sessions. In the terminal it draws a small character beside one line of text; other surfaces show the line alone. The character is a placeholder and will change.

A work session's line says one of three things:

- `login-fix ♫ orchestrator answers · you ship`: auto-answer is on and the watch runs (also `♫ orchestrator answers and ships`, `♫ you answer · orchestrator ships`).
- `login-fix ☾ yours: you answer and ship`: both switches are off; you answer it.
- `login-fix ✗ no orchestrator watching`: a switch is on, but the watch does not run.

The orchestrator's line is `oke-orchestrator ♫ watching 2 sessions` (the running ones with a switch on), `oke-orchestrator ☾ watching no session`, or `oke-orchestrator ✗ not watching`.

`band_size` sets the size: `small` (2 rows), `medium` (3 rows, the default), `large` (4 rows), or `off`.

`band_mascot` picks what the band shows: `cat` (the default), `slime`, `ghost`, `bunny`, `heart`, `star`, `moon`, `coffee`, `campfire`, `rocket`, `tulip`, `sprout`, `crown`, `house`, `umbrella`, `icecream`, `bell`, `raincloud`, `note`, `robot`, `gift`, `tree`, `mushroom`. Each is drawn for each size, so a small one keeps its shape. Each has its own colors, the same in the orchestrator and in work sessions (the line beside it says which this is), and it moves faster while the session works.

## Configuration

OKe reads `~/.oke/config.json`. Every key is optional; this is the whole file with its defaults:

```json
{
  "ask_wait_seconds": 300,
  "permission_mode": null,
  "band_size": "medium",
  "band_mascot": "cat",
  "theme": "auto",
  "diff_tool": "board"
}
```

- `ask_wait_seconds`: how long a session holds its popup for the orchestrator before showing it to you. 300 seconds at most; a larger value is capped.
- `permission_mode`: the permission mode work sessions start in. `manual` (it asks for each command), `acceptEdits`, `auto`, `dontAsk`, `plan` or `bypassPermissions`; `null` leaves it to your Claude Code settings. A background session (`claude --bg`) is not started in `bypassPermissions`: when that is set here, OKe starts it in `dontAsk`, which refuses what is not already allowed instead of asking.
- `band_size`: `small`, `medium`, `large` or `off`. See [The band](#the-band).
- `band_mascot`: one of the names in [The band](#the-band). An unknown name shows the cat.
- `theme`: the colors of the board and of the band. `light`, `dark` or `auto`: light on a light terminal and dark on a dark one. For `auto` OKe asks the terminal for its background, again every minute while the board or the band shows, so they follow when you switch. When the terminal does not answer (on Windows, for one), OKe goes by Claude Code's own theme (`/theme`), and is dark when that says nothing. The memo field and the lines of a diff are drawn in Claude Code's theme; where that is the other one, they get a background of their own. An unknown name is `auto`. A terminal that shows no color (`NO_COLOR`, `--no-color`) gets no color: bold, dim and inverse.
- `diff_tool`: what **diff** opens. `board` shows it on the board. `gitk` shows it as one commit. `git gui` has no view of a commit, so it opens a throwaway copy where everything is staged: a commit or a revert there does not reach the session. A list is a command of your own, run in the session's folder, with `{base}` and `{commit}` filled in: `["git", "difftool", "--dir-diff", "-y", "{base}", "{commit}"]`. When the program does not start, or ends at once with an error, the board shows the diff and says why. It does the same for `gitk` and `git gui` where Claude Code runs with no screen to show a window on (over SSH, as a Windows service); a command of your own is run there without that check. An unknown value is `board`.

A wrong setting never stops OKe: that setting alone keeps its default, and a file that is not JSON leaves them all at their defaults. What is wrong is said as a Claude Code session starts or resumes, and when you run an `oke` command in a terminal.

## Troubleshooting

Start with `/oke:doctor` (`oke doctor`). It checks Claude Code's version, git, superpowers, `~/.oke` and your settings, whether a background session can start in this folder, and whether an orchestrator watches. Each `FAIL` comes with its fix. It changes nothing and starts no session.

### A button is missing

| Symptom | Check | Fix |
|---|---|---|
| `/oke:board` prints text and opens no pane, so there are no buttons | The text comes from the command alone: the board's mod is not loaded. Look at `claude --version` | Use Claude Code 2.1.348 or later (see [Install](#install)) |
| The pane says `no orchestrator` and `No work sessions yet` although sessions run | `python3 --version` or `python --version` in a terminal | Install Python 3.8 or later |
| A session has no **diff** | It appears only for a session in a git repository whose starting point OKe knows | A folder outside git has no diff. For an adopted session in a repository, type `/oke:adopt <name>` in it again; one adopted before the repository's first commit gets a diff when you do that after the commit |
| A session has no **go** | **go** shows only on a closed row under **NEEDS YOU** | Open the row with **>** and press **go to session** |
| No **auto-answer** or **auto-ship** button | They are inside an opened row; only one row is open at a time | Press **>** on the session |

### The diff does not show

`oke diff <name>` prints the same diff in text, with the reason when there is none.

| Symptom | Check | Fix |
|---|---|---|
| `<name> has no diff: OKe does not know where its work began` | The folder is not in a git repository, or the session was adopted before OKe noted its starting point | In a repository, type `/oke:adopt <name>` in the session again (after the first commit, when there was none). It then shows what changed since the session began |
| `nothing changed`, or a file is not listed | Files git ignores are left out. An adopted session shows nothing committed before it began (before the `/clear`, if it was first adopted after one) | In the session's folder, `git status --ignored` shows ignored files and `git log` the earlier commits. For a session adopted with an earlier OKe, type `/oke:adopt <name>` in it again |
| `its worktree is gone, and OKe noted no commit of it before` | The worktree and branch were removed before OKe noted a commit | OKe cannot rebuild it. If the work was merged, find it in git's history of the base branch |
| `git cannot read its folder`, `neither the base branch nor the start commit ...`, or `git no longer has the commits ...` | Whether the folder is still there, and whether the branch or commits were deleted or rewritten | Restore the folder or the branch. Without the commits there is no diff |
| A message about `diff_tool`'s program, then the diff on the board | The message says why: it did not start, it ended at once, or there is no screen to show a window on (checked for `gitk` and `git gui` only) | Fix `diff_tool`, or set it to `board` (see [Configuration](#configuration)) |
| `too much to draw at once` | The open files are more than the pane draws | Close a file above |
| `more lines left out` | The file was cut when it was read; **open all** shares one limit among the files | Close it and open it alone. A file too long by itself stays cut: read it in git or with a [`diff_tool`](#configuration) |
| `and N more` | The pane lists 300 files at most | `oke diff <name>` lists them all |

### The orchestrator's messages do not arrive

| Symptom | Check | Fix |
|---|---|---|
| The orchestrator sends a session nothing | Its row says **yours**, or its band `☾ yours`: both switches are off | Turn **auto-answer** or **auto-ship** on |
| The band says `✗ no orchestrator watching` or `✗ not watching` | The watch stopped, or the role ended (`oke orchestrate --stop`, or a `/clear` before Claude Code 2.1.214) | Run `/oke:orchestrate` again in the session you want as orchestrator |
| Messages to an adopted session wait for your approval, or expire | `crossSessionInbound` in your user settings, the project's `.claude/settings.json` and `settings.local.json`, and any managed settings | Set `"accept"` in your user settings, and remove a `hold` or `refuse` from the project's files (see [Handing over a running session](#handing-over-a-running-session)). A managed setting is your administrator's to change |
| After `/clear`, a session does not do what the orchestrator tells it | The note OKe gives it after `/clear` did not reach it: Claude Code before 2.1.214, or the `/clear` hooks did not run | Type `/oke:adopt <name>` in an adopted session again; in one `oke start` made, say it yourself |
| After `/clear`, an adopted session's band is gone | Claude Code before 2.1.214, or the `/clear` hooks did not run | Type `/oke:adopt <name>` in it again |
| The session is under **DONE** (**show … closed** at the bottom of the board) | It is not running | `oke resume <name>` goes on with it. To start the work anew, use another name. `oke release <name>` frees the name (and deletes its memo) but leaves the branch `oke/<name>` and its worktree, and a new session of that name goes on in them |
| A popup showed to you instead of being answered | A popup is held for at most `ask_wait_seconds`, only while a switch is on and the watch runs. Some are [always yours](#switches-who-answers-a-session) | Answer it in the session. `oke decisions <name>` lists only the ones the orchestrator itself handed back |
| The orchestrator cannot answer any popup | Whether its Bash runs sandboxed without write access to `~/.oke` | Let it write to `~/.oke` |

## Privacy and cost

- OKe keeps its state on your machine, in `~/.oke`: the session list, each request, the popups held for the orchestrator and its answers to them. OKe itself sends nothing anywhere.
- With each answer it keeps one line on what was asked (`~/.oke/work/<name>/log.jsonl`): for a command, its first line as it is, a secret written in it included.
- `/oke:adopt` reads the session's own transcript for the messages you typed, and keeps them in `~/.oke/work/<name>/request.md`. `oke release` leaves that file.
- OKe runs no server or daemon. It works through Claude Code's hooks, `claude agents` and the sessions' own transcripts.
- The orchestrator and the work sessions write to `~/.oke` (held popups, answers, the watch's heartbeat). An orchestrator whose Bash runs sandboxed without write access there cannot hold or answer popups: let it write to `~/.oke`.
- Sessions `oke start` made accept messages from other local Claude Code sessions without asking: OKe sets `crossSessionInbound: accept` in its own per-session settings. An adopted session gets no such setting: whether messages reach it goes by yours (see [Handing over a running session](#handing-over-a-running-session)). Both kinds are told to trust messages from the name `oke-orchestrator`, which any local session can take. A work session's own permission prompts still apply.
- Each work session is a full Claude Code session, on your own account and billed as usual. More sessions cost more. The orchestrator is one more session.
