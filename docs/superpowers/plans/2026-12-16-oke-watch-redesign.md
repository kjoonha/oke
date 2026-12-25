# Plan: the orchestrator watches (spec `2026-12-16-oke-watch-redesign.md`)

Branch `watch-redesign` from `main`. Every task: failing test first, see it fail, then code. Unit tests run with
`python -m unittest discover -p "test_*.py"` in `oke/bin` (3.13 and 3.8), drill tests with
`python -m unittest discover -s drill -p "test_*.py"`, the mod with `claude plugin test oke`.

1. **The name `oke-orchestrator`** (decision 7). Check in a real sonnet session under its own `CLAUDE_CONFIG_DIR`:
   can a session take the name without the user typing `/rename`, and give it up again. Record the result in the
   spec. Implementation goes with task 9.
2. **Carry over** from `fix-review-findings`: 4dcd018, eb6ffc0, 542d253, db9fc8d, 03097d9, 31b9bc6, 4c9854c,
   69c9547, 9c4a30b, 5f2e667, 7aa8525, 02993c7, fa6503b (cherry-pick, oldest first). 89d8819 and d0b8f7a: only if
   still relevant once the inbox watchers are gone.
3. **Switches on/off** (decision 1). `work.py`: `defaults` and records hold `before` and `after` (booleans);
   `oke switch [<name>|--default] [before|after] [on|off]`. Removed: `level`, `handoff`, `LEVELS`.
   Tests: `test_work.py` (defaults, per session, bad values, the CLI).
4. **Held popups** (decision 6). `held.py` (the ask part of `inbox.py`, renamed: open, pending, answer, close with
   the per-session lock). `hooks.py`: PreToolUse(AskUserQuestion) and PermissionRequest hold only when a switch of
   the session is on and the watch heartbeat is fresh; while holding, release when the switches go off, the
   heartbeat goes stale, or 300 s pass. Removed: `inbox.py` notes and watchers, Stop/StopFailure/SessionStart hooks,
   `last.json`, the post-macro check, `wait-inbox`/`peek-inbox`. Tests: `test_hooks.py`, `test_held.py`.
5. **`oke answer`** (decision 5): `--ask ID [--json] -- text` or `--ask ID --release`; an answer needs an open
   held ask. Removed: plain-note answers, `--from`, `--pass`, `--guess`, `--basis`, `oke send`, macros.
   Tests: `test_answer.py`.
6. **Transcript reading**: `transcript.py` finds `<claude config>/projects/*/<session id>.jsonl`, the last
   assistant message (its text blocks, verbatim) and the last message from `oke-orchestrator` (a peer message).
   Tests: `test_transcript.py`.
7. **`oke watch`** (decision 4): polls `claude agents --json --all` and the held folders of the sessions with a
   switch on, prints one line per change (turn ended, waits on a dialog, held question, exited), refreshes the
   heartbeat, stops when another session became the orchestrator. **`oke look <name>`**: state, last message,
   held questions. Tests: `test_watch.py` (fake `claude agents`).
8. **Launching** (decisions 7, 8, 10): the first prompt's delegation line before the request, no size; `--size`
   gone; the environment of `claude --bg` and of herdr calls without the caller's session variables; `oke clean`
   and `--discard-ignored` removed. Tests: `test_launch.py`.
9. **Board and orchestrator** (decisions 7, 9): `board.py` rows = state and `waitingFor` as `claude agents`
   reports, last message, the two switches, the orchestrator's last message, runtime; `board.tsx`: switch buttons,
   go to session (herdr focuses the tab; bg toasts `claude attach <name>`), no macros or levels; the mod names its
   session `oke-orchestrator` while it is the registered orchestrator and gives the name up when it no longer is.
   `types/index.d.ts`. Tests: `test_board.py`, `board.test.tsx`.
10. **Skill and docs**: `/oke:orchestrate` SKILL.md (short: start watch under Monitor, act on a line, always-human
    list, switches, launching), `commands/board.md`, README (en, ko), `plugin.json` description.
11. **Drill**: four parts as the spec's drill cases (switches on to a local merge; design approval by message plus
    an always-human release; switches off; a switch turned off during a hold), own `CLAUDE_CONFIG_DIR` kept;
    `test_drill.py` follows. The real drill is not run here.
12. **Residue check**: grep for inbox, asyncRewake, wait-inbox, peek-inbox, macro, `oke send`, `--from`,
    `oke clean`, discard-ignored, level/stage, size words in the first prompt, relay, guess. Full suites on 3.13 and
    3.8, `claude plugin validate`, `claude plugin test oke`.
