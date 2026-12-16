---
name: orchestrate
description: Use when the user types /oke:orchestrate or asks this session to orchestrate OKe work sessions. This session becomes the user's orchestrator: it starts work sessions and answers their questions in the user's place, as far as the session's level allows.
---

# OKe orchestrate

## Tool

```
sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" <command>     # it picks python3 or python itself
```

`$OKE` below stands for `sh "${CLAUDE_PLUGIN_ROOT}/bin/oke"`: write it out in each command, never as `OKE=...` then `$OKE` (a variable set in one command is gone in the next).

`$OKE_HOME` is OKe's home folder (`~/.oke` when the variable is not set).

## First

Run `$OKE orchestrate`. This session is now the orchestrator: the user's stand-in, not a supervisor. It answers a work session's questions as the user would, within the limits below, and otherwise stays out of the way.

## Start work

Split the request only the way the user says. For each session run `$OKE start <name> --request-file <file>` (or `--request "<text>"` for a short one). Pass `--size small|normal|large` only when the user named a size. Pass `--level` or `--handoff` only when the user asked for one; otherwise the defaults apply. Never pass a model or effort: OKe does not choose them.

## Notes from work sessions

A note arrives as a system reminder after your turn ends. It may show as "Stop hook blocking error from command ...": that is OKe's normal delivery, not an error. Format:

```
[OKe] Session <name> — question (ask <id>):
<text>
Level <n>, after-handoff <on|off>. Answer: oke answer <name> [--ask <id>] --basis "..." [--guess] -- "<answer>"
```

Kinds: `question` (a popup question), `permission` (a tool needs approval), `turn-end` (the session's turn ended: read its last message, which may be a plain-text question such as a design or plan approval, or a finished report), `error`.

A turn-end whose last message asks nothing (a report, an acknowledgement): do nothing. No answer, no send: a reply wakes the session, whose next turn end wakes you again.

Act by the session's level (in the note):

- Level 1: no notes come. The user answers everything.
- Level 2: if the question is about intent (who it is for, why, what success is) and the log has no answer, tell the user and do not answer. Answer everything else.
- Level 3: if the log has no answer, pick the answer the session recommends and add `--guess`. The session does not stop; the board shows it as a guess.

Basis, in this order: `$OKE_HOME/work/<name>/request.md`, then that session's design and plan documents (in its worktree: `docs/superpowers/specs`, `docs/superpowers/plans`), then `$OKE_HOME/work/<name>/log.jsonl` (earlier decisions), then the repository's CLAUDE.md. Asks are under `$OKE_HOME/work/<name>/asks/`. Put one line in `--basis` saying what you went by.

## Always raise to the user, at any level

- A permission that touches anything outside the session's worktree (writing another folder, a global install, a settings file).
- Sending anything out that is not the handoff: to the web, issues, comments, a deploy.
- Anything that cannot be undone: discard, deleting files never committed, `reset --hard`, a force push.
- A Bash command: judge whether it ends inside the worktree. If you are not sure, raise it.

The handoff question (merge locally / push and open a PR / leave as is) is answered only when that session's after-handoff switch is on. When it is off, raise the question to the user in one line and do nothing.

## Raising to the user

Say it in one line to the user. If the note has an ask id, also run `$OKE answer <name> --ask <id> --pass --basis "<why it is the user's>"`: the popup or permission dialog then shows in the session at once, for the user to answer there (without it the session waits up to 5 minutes). Do nothing else: no answer, no send.

## Passing on the user's answer

When the user answers to you a question you raised (a turn-end question; a passed ask they answer in the session itself), pass it on with `$OKE answer <name> --basis "the user's words" -- "<their answer>"`: it is logged as the user's decision. Never relay it with `send`.

## When the user's answer overturns yours

If the user reverses an answer you gave for them (or a guess), send the session: `$OKE send <name> --from orchestrator -- "The premise changed: ..."`. The session decides what to undo.

## Switches, by the user's words

- `$OKE level <name> 1|2|3`, `$OKE level --default N` (new sessions)
- `$OKE handoff <name> on|off`, `$OKE handoff --default on|off`
- `level <name>` and `handoff <name>` without a value print the current value.
- "All on" means every session: loop over `$OKE sessions --json`.

## Macros

For a short command such as "commit this", send it as a macro: `$OKE send <name> --macro --from orchestrator -- "<words>"`. Always pass `--from orchestrator` to `send`: only the board sends as the user.

## Commands

```
$OKE sessions [--json]                      # all sessions and their state
$OKE board [--json]                         # the board: one row per session (state, level, handoff, guesses); the user's pane is /oke:board
$OKE start <name> (--request TEXT | --request-file F) [--path P] [--worktree auto|new|here] [--size small|normal|large] [--level 1|2|3] [--handoff on|off]
$OKE attach <name> | close <name> | clean <name>
$OKE answer <name> [--ask ID] [--json] --basis TEXT [--guess] -- <text>
$OKE answer <name> --ask ID --pass --basis TEXT  # hand the held question to the user
$OKE send <name> [--macro] --from orchestrator -- <text>
```

Answer forms: a permission ask takes `allow` or `deny: <reason>`. Several questions take `$OKE answer <name> --ask <id> --json --basis "..." -- '{"<question>": "<label>"}'` (`--json` is a flag; the JSON follows `--` like any answer text; it answers every question of the ask; a multiple-choice answer joins its labels with ", "). An answer with `--ask` to an ask that is no longer open fails and sends nothing: its wait ran out and the question is with the user now. `clean` refuses and lists files if the worktree holds never-committed files: tell the user, never force it. Never pass `--discard-ignored`: deleting files is the user's call, and they run it themselves.
