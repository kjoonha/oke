# OKe: a work session stays one across `/clear`, plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** a work session's record follows it through `/clear`.

**Architecture:** `SessionEnd` (clear) keeps the old id by process in a file, `SessionStart` (clear) moves the record
to the new id.

**Tech Stack:** Python 3.8+, POSIX sh, unittest. **Spec:** `docs/superpowers/specs/2026-12-23-oke-clear-carry-design.md`

## Global Constraints

- The `SessionEnd` command starts no Python (1.5 s budget). `bin/clear-end` is LF only (`.gitattributes`).
- Handoff file: `$OKE_HOME/clear/<CLAUDE_PID>`; stale after 60 s. A missing `CLAUDE_PID` or file changes nothing.
- No hook types the delegation line again.

## Review Focus

- A stale handoff file (another process had the pid): ignored.
- A session that is no work session, or the orchestrator: no record changes, the file goes.
- `/resume` must not move a record (matcher `clear` only).
- An OKe home path with spaces or backslashes: the shell script writes there.
- Two `/clear`s in a row, and a `CLAUDE_PID` that is not a number.

### Task 1: carry the record through `/clear`

**Files:** Create `oke/bin/clear-end`. Modify `oke/bin/work.py`, `oke/bin/hooks.py`, `oke/hooks/hooks.json`,
`.gitattributes`. Test `oke/bin/test_hooks.py`.

**Interfaces:** `work.carry_clear(pid: str | None, sid: str | None) -> None`; `hooks.session_start` calls it when
`hook_input["source"] == "clear"` with `env["CLAUDE_PID"]`.

- [ ] Failing tests (`TestClear`): run `sh bin/clear-end` with the `SessionEnd` input, then `session_start`; the cases
  of the spec and of Review Focus, `/oke:adopt` session, released and re-adopted session with the old name reused,
  `oke decisions` still reading the old id, `undelivered` dropped only when something reached the session.
  `TestHooksJson`: `SessionEnd` matcher `clear` runs `clear-end`; `SessionStart` matcher `startup|resume|clear`.
- [ ] `python -m unittest test_hooks` from `oke/bin`: the new tests fail.
- [ ] Implement; `python -m unittest test_hooks test_adopt test_board test_decisions` passes.
- [ ] Commit `fix: a work session stays one across /clear`.

### Task 2: docs

**Files:** `docs/guide.md`, `docs/guide.ko.md`.

- [ ] Say what `/clear` now keeps, and the limit (the delegation line is gone from the conversation).
- [ ] Commit `docs: /clear keeps a work session`.

### Task 3: real session

- [ ] A fresh Claude config dir and `OKE_HOME` in the scratchpad, this worktree as `--plugin-dir`, a herdr workspace of
  its own: both problems of the request, `/clear` twice, the band, `work.json`. Fix in the mod only what is seen there.
