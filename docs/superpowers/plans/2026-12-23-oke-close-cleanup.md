# `oke close` cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native, one reviewer at the end).

**Goal:** `oke close` says what it did, works from outside herdr and closes the idle spare shell.
**Architecture:** `launch.close` asks herdr itself (`runtime_herdr.list_agents`) for a herdr session's pane,
then tries the spares recorded for the repository through `HerdrRuntime.clear_spare`.
**Tech Stack:** Python 3.8, unittest with the fake herdr and claude in `oke/bin/fake/`.
**Spec:** docs/superpowers/specs/2026-12-23-oke-close-cleanup-design.md

## Global Constraints
- Messages: `closed X.` and `X is not running: nothing was closed.`
- A spare closes only in the repository's folder, with no agent, its screen's last line a prompt
  (`>`, `$`, `#`, `❯`, or a `%` not after a digit).
- `release`, `attach`, a failed start's clean-up and an adopted terminal session do not change.
- Run only related tests: `python -m unittest test_launch` in `oke/bin`. The full suite waits for the person's yes.

## Review Focus
- A progress line ending `45%` is busy, not a prompt.
- A pane id gone on the herdr asked from outside: the record keeps its `spare` (it may be another server).
- herdr unreachable after the session ended: the close still reports, and says the spare was left.
- Two records of two repositories: a close never touches the other repository's spare.
- A record without a worktree (`worktree: null`, adopted or `--worktree here`) closes as before.

---

### Task 1: messages and the pane from herdr
**Files:** Modify `oke/bin/launch.py` (`close`, `_pane_holds_another` replaced). Test `oke/bin/test_launch.py` (`TestAttachClose`).
**Interfaces:** Produces `launch.close(name) -> str` (always a text); `_herdr_pane(record, name) -> str|None`
(None: the adopted pane holds another session; `WorkError` when herdr cannot be asked or does not show it).
- [ ] Tests: `test_close_keeps_record` asserts `"closed a."`; `test_close_says_a_session_is_not_running`
  (bg and herdr records) asserts `"a is not running: nothing was closed."`;
  `test_close_from_outside_herdr_asks_herdr_for_the_pane` (HERDR_ENV popped, claude row without id) asserts
  `pane close p1`; `..._refuses_when_herdr_does_not_show_it` and `..._refuses_when_herdr_cannot_be_asked`
  assert `WorkError` and no `pane close`; `..._an_adopted_pane_without_an_agent_is_not_closed_from_outside`.
- [ ] Run, see them fail. Implement. Run, see them pass. Commit.

### Task 2: the spare shell
**Files:** Modify `oke/bin/runtime_herdr.py` (`at_prompt`, `clear_spare`, shared check with `close_spare`),
`oke/bin/launch.py` (`_close_spares`), `docs/guide.md`, `docs/guide.ko.md`. Test `oke/bin/test_launch.py`.
**Interfaces:** `runtime_herdr.at_prompt(screen) -> bool`;
`HerdrRuntime.clear_spare(pane, folder) -> "closed"|"gone"|"kept"|"busy"`;
`launch._close_spares(record) -> [line, ...]` appended to `close`'s text.
- [ ] Tests: `test_at_prompt` (`PS C:\r>`, `u@h:~$`, `❯` true; `PS C:\r> npm start`, `45%`, `""` false);
  `test_close_closes_the_idle_spare_and_forgets_it`; `..._keeps_a_busy_spare_and_says_so`;
  `..._herdr_refuses_is_quiet_and_kept`; `..._a_later_close_takes_an_earlier_records_spare`;
  `..._never_another_repositorys_spare`; `..._ended_session_still_closes_the_spare`;
  `..._gone_spare_is_kept_when_asked_from_outside`; `..._says_when_herdr_cannot_be_asked_for_the_spare`.
- [ ] Run, see them fail. Implement. Run, see them pass. One sentence in both guides. Commit.
