# OKe: the orchestrator watches, it is not written to

2026-12-16. Replaces the parts of `2026-12-16-oke-orchestration-redesign.md` that are named below; the rest of that
document (2.1 identity, 2.2 launching, 2.3 superpowers flow, Q3's always-human list, Q6 order, Q7 orchestrator
session and herdr being optional) still holds. Evidence: the spike report
`C:\Users\g1004\AppData\Local\Temp\claude\s\604759527349\scratchpad\spike2\report.md` (six real sonnet sessions).

## Why

OKe 1.0 carried messages between Claudes itself: the work session's hooks pushed its questions into the
orchestrator's file inbox and woke it with `asyncRewake`; the orchestrator brought "the user's" questions to the user
and relayed answers back; the user's own words (board macros) were typed into herdr panes. Each of these broke in
use: the relay rewrote what was said on both sides (drill part 2 skipped its design and plan), hook-delivered words
are labelled "not user input" by Claude Code, and pane typing is herdr-only and races dialogs.

The model the user set: **the orchestrator is a person watching the tabs.** A work session knows nothing about OKe
and asks as it would ask a person. With a session's switch on, the orchestrator looks at it and answers or instructs
it as that person would. With it off, the orchestrator does nothing and the person talks to the session directly.
Nothing carries words between the person and a session.

## Decisions

1. **Switches are on/off.** Two per session, as before: before handoff and after handoff. The three levels are gone.
   Defaults come from the global setting; the board and the orchestrator change them per session at any time.
2. **No relay.** The orchestrator never brings a session's question to the user and never passes the user's answer
   on. Removed: `oke answer --from user`, `oke send`, board macros and the post-macro check, the "bring it to the
   user" parts of the skill, `--size` and any size wording in the first prompt.
3. **Nothing is pushed to the orchestrator.** Removed: the file inbox, the `asyncRewake` watchers (SessionStart,
   Stop, StopFailure), the Stop hook's notes, `oke hook wait-inbox` / `peek-inbox`.
4. **The orchestrator watches.** `oke watch` is the plugin's monitor (`experimental.monitors`, `when:
   on-skill-invoke:oke:orchestrate`, the qualified name; the bare one never fires): Claude Code starts it as `/oke:orchestrate` runs and keeps it for the whole session,
   with no Monitor-tool deadline (that tool's watches end after 30 minutes since 2.1.271). It waits until its
   session is registered, stops when its session's process (CLAUDE_PID) or its own parent is gone or `claude agents` no longer lists
   it, and keeps what it announced in `orchestrator/watch-seen.json`. `oke orchestrate` says whether it beats; if not,
   the skill starts it with the Monitor tool instead. It polls
   `claude agents --json` (status idle/busy/waiting, `waitingFor`) and OKe's held-question folder for the sessions
   whose switch is on, and prints one line per change (a session ended a turn, waits on a dialog, has a held
   question, exited). Each line wakes the orchestrator. `oke watch` also refreshes a heartbeat file while it runs.
5. **The orchestrator reads, then acts.**
   - `oke look <name>`: state, the session's last message (from its transcript, verbatim), and a held question if
     there is one.
   - A plain question or instruction: the orchestrator sends it with SendMessage to the session's name, with
     `notify_when_idle` so it hears when that turn ends.
   - A held popup: `oke answer <name> --ask <id> ...` (choice, allow/deny) or `--release` (show the session's own
     dialog to the person).
   - An always-human item (Q3's list) is released, and the orchestrator tells the user in one line which session is
     waiting, quoting the session's question as it is.
6. **Popups are held by hooks only while it makes sense.** The work session's PreToolUse (AskUserQuestion) and
   PermissionRequest hooks hold the call only if either switch of that session is on and the watch heartbeat is
   fresh. The hook cannot tell the phase (before or after the handoff), so it does not try: whether a held popup
   belongs to a phase whose switch is on is the orchestrator's judgment, like the always-human list, and a popup of
   a phase whose switch is off is released to the person. While holding the hook keeps checking: both switches
   off, heartbeat gone stale, the hook's own process gone (Esc), or 300 s passed → release. The hook only records
   the question (and its process id) in the held folder; it sends nothing anywhere. (Checked on Windows with one
   real session, Claude Code 2.1.348: Esc during a held AskUserQuestion killed the hook's whole chain at once,
   python, `sh bin/oke` and both Git Bash shells, while Claude Code went on; the ask file stayed behind. An ask whose
   hook or parent is gone is therefore closed.)
7. **Delegation line.** The first prompt says, before the user's request, that the user has delegated this work to
   the session named `oke-orchestrator`, whose messages speak for the user for this work, and that the user's own
   words come first. It is in every work session whatever the switches say; with a switch off the orchestrator
   simply sends nothing. (Spike: without it the session refused a design approval sent by message; with it, it
   accepted, in herdr and `--bg`.)
   - The orchestrator session takes the name `oke-orchestrator` when `/oke:orchestrate` runs. First task of the
     plan: confirm this can be done (`/rename` or equivalent) and that a previous orchestrator can give the name up.
     If not, choose the simplest working alternative and record it here.
   - **Checked (2026-12-16, Claude Code 2.1.348, one sonnet `--bg` session under its own `CLAUDE_CONFIG_DIR`):**
     both work without the user typing `/rename`. A mod's `$.command.run({ command: 'rename', args })` renamed the
     running session, and `claude agents --json` showed the new name at once (`probe-a` → `oke-orchestrator` →
     `oke-orchestrator-old`); the command lands once the session is idle and leaves Claude a one-line note that the
     session was named. A `UserPromptSubmit` hook's `sessionTitle` output also renamed it (the hook sees
     `/oke:orchestrate` typed as the prompt), but it cannot give the name up later, so OKe uses the mod: the board
     mod, which runs in every session with OKe, names its session `oke-orchestrator` when `work.json` registers it
     as the orchestrator, and renames it `former-oke-orchestrator` once another session took over. Names need not
     be unique: until the old session gives the name up, a send to `oke-orchestrator` needs the ref, but nothing
     sends to the orchestrator, and a work session only reads who a message is from.
8. **Launching strips the caller's session variables** (`CLAUDE_CODE_SESSION_ID`, the messaging socket and token,
   and the like) so a work session never looks like its parent.
9. **Board.** Per session: the runtime's state as reported, the last message as it is, the two switches, the
   orchestrator's last message to it, and a **go to session** button (herdr: focus its tab; `--bg`: show
   `claude attach <name>`). No macros.
10. **Kept**: launching (herdr or `--bg`), placement, `oke attach`, `oke close`, `oke list`, `oke automate`, the
    drill. Removed for good: `oke clean` and `--discard-ignored` (superpowers' finishing step removes its worktree).
11. **Minimum Claude Code version** goes into the README last, from the features actually used (spike: 2.1.339).
12. **superpowers**: the installed 7.0.2 is what runs; what OKe relies on must also hold for 7.1.0.

## Flow

```
work session ends a turn / waits on a dialog / a hook holds a popup
  → oke watch (Monitor in the orchestrator) prints one line → orchestrator wakes
  → oke look <name>
  → plain question: SendMessage(<name>, answer, notify_when_idle)
    held popup:     oke answer <name> --ask <id> ...   or  --release
    always-human:   --release, and one line to the user
  → session continues (it treats oke-orchestrator's message as the user's delegate)
```

## Known limits

- Work sessions accept messages from other local sessions without asking (OKe sets `crossSessionInbound: accept` in
  its own per-session settings); the delegation line trusts the name `oke-orchestrator`, which any local session can
  take; the work session's own permission prompts still apply.
- The board looks for the orchestrator's last message over the last 8 MB of a transcript only; a session whose
  `~/.oke` was wiped keeps the name `oke-orchestrator` until it is renamed by hand.

## Tests

- Unit: watch output on state changes (fake `claude agents`), heartbeat, hold/release rules (switch off mid-hold,
  stale heartbeat, timeout), `oke look` reading the transcript, the first prompt's delegation line, env stripping,
  board rows and the go-to button.
- Drill (real sonnet sessions, own `CLAUDE_CONFIG_DIR`, inside herdr and `--bg`):
  1. switches on: a small task reaches a local merge with no human input;
  2. switches on: a task that needs design approval gets it from the orchestrator by message; the design and plan
     documents exist; an always-human item is released and the user is told;
  3. switches off: the orchestrator sends nothing and holds nothing; the person answers in the session;
  4. a switch turned off while a popup is held releases it.
