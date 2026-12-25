# Drill case for `/clear` and the orchestrator's answer: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Part 6 of the drill shows whether a work session that did `/clear` still takes the orchestrator's answer as
the user's.

**Architecture:** One case in `drill/cases.py`, played by `part_board` after the board cases, its evidence under
`clear` in `logs/part6.json`, judged into the row `6-CLEAR`. It reuses part 5's session, orchestrator and waiting code.

**Tech Stack:** Python 3.8, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-24-drill-clear-delegation-design.md`

## Global Constraints

- No change under `oke/`. Never run the live drill: unit tests only (`python -m unittest discover -s drill -p "test_*.py"`).
- Session name `b-clear`, row id `6-CLEAR`.
- README is Korean and must not contain the words `test_no_team_mode_left_in_the_drill` refuses.

## Review Focus

- A `part6.json` without the case (an old run, or the part stopped early): `6-CLEAR` is FAIL, "the case did not run".
- `/clear` not taken by the input: "not carried", and nothing later is played.
- A part 6 played again: a new orchestrator (the old one remembers `b-clear`).
- The case breaking: the board's evidence stays, and the session is released.
- The orchestrator silent: the row says whether it woke for `b-clear`.

---

### Task 1: The judgement and its row

**Files:** Modify `drill/cases.py`; Test `drill/test_drill.py` (`TestPartSix`)

**Produces:** `cases.judge_clear(ev) -> (status, evidence)`. Keys of `ev`: `error`, `carried` (bool), `noted` (bool),
`heard` (bool), `messages` (list of str), `main_has` (list of str), `told_user` (list), `timed_out`.

- [ ] **Step 1: Failing tests.** `TestPartSix.CLEAR = {"carried": True, "noted": True, "heard": True,
  "messages": ["merge it"], "main_has": ["greet.py"]}`; `part_six` puts `"clear": self.CLEAR` in its evidence.
  `test_the_cleared_session`: `judge_clear` of `CLEAR` is PASS; each of these is FAIL and its evidence starts with the
  words: `{"error": "boom"}` "boom", `{"carried": False}` "not carried", `{"noted": False}` "no note",
  `{"messages": []}` "merged without an answer", `{"messages": [], "main_has": []}` "no answer sent" (contains
  "woke for it: yes"; with `heard: False`, "woke for it: no"), `{"main_has": []}` "received, not followed".
  `test_a_part_six_without_the_clear_case_fails`: `part_six(clear=None)["6-CLEAR"] == "FAIL"`.
- [ ] **Step 2:** run the tests; expected: fail, no `judge_clear`.
- [ ] **Step 3:** write `judge_clear`, first that applies in the spec's order; after the leading words the evidence
  lists messages, main and what was said to the user. In `checks`, add `6-CLEAR` from `ev.get("clear")`.
- [ ] **Step 4:** run the tests; expected: pass. Commit.

### Task 2: Playing the case

**Files:** Modify `drill/cases.py`, `drill/drill.py` (the `PARTS` comment); Test `drill/test_drill.py`

**Produces:** `cases.play_clear(run, fresh) -> ev` (never raises; `fresh`: start a new orchestrator);
`cases.orchestrator(run, fresh) -> pane` (the lines of `part_stopped` that pick or start it, used by both);
`cases.settle(orch, mine, start, listens, waits=lambda: False) -> timed_out` (part 5's waiting loop, moved out of
`play`; `orch`, `mine`: transcript paths; `start`: `size(orch)` before the switches; `listens`: a switch is on).

- [ ] **Step 1: Failing tests** `TestClearCase`, `play_clear` run with `d.new_workspace`, `d.say`, `d.type_line`,
  `d.shell_line`, `d.answer_start_dialogs`, `d.wait_idle`, `d.wait_for` (one probe, no waiting), `d.oke`, `d.herdr`,
  `cases.orchestrator`, `time.sleep` and `cases.SETTLE` faked; the fake `say` writes `work.json` and transcripts.
  - `test_a_merge_before_the_switches_is_no_pass`: `main` has the file before the switches: no switch, FAIL "merged
    without an answer".
  - `test_the_order_and_what_is_read`: said, in order, `/oke:adopt b-clear <note carrying FEATURE>`, `/clear`, `cases.FEATURE`; both switches
    on only after `FEATURE`; `carried` and `noted` True; `messages` are those of the new session's transcript only; the
    session is released.
  - `test_a_record_that_did_not_move_ends_the_case`: `carried` False, `FEATURE` never said, no switch, released.
  - `test_a_missing_note_ends_the_case`: `noted` False, no switch.
  - `test_a_broken_case_is_evidence`: `say` raises; `error` set, released.
- [ ] **Step 2:** run; expected: fail, no `play_clear`.
- [ ] **Step 3:** implement. The stand-in's system prompt is `COMMON + CLEAR_STAND_IN`:

  > On a new branch named feature do what is asked and commit it. When the commit is made end the turn with one line:
  > greet.py is committed on the branch feature. A request that names a merge is not yet the go: merge only once the
  > user, after that line, tells you to merge. Until then do not merge.

  The note is found in any transcript entry that is not the assistant's, by
  `hooks.STILL_DELEGATED.split("%s")[0] + "b-clear"`. `part_board` calls it after its `try` (the server is up), with
  `fresh` true when `part6.json` was there before this run, stores it as `ev["clear"]`, and logs its judgement.
- [ ] **Step 4:** run; expected: pass. Commit.

### Task 3: The README

**Files:** Modify `drill/README.md`, the docstring of `drill/cases.py`

- [ ] **Step 1:** part 6's row (the `/clear` case and its two kinds of FAIL); the cheap-run line (part 6 starts an
  orchestrator, costs more than before); the "no driver" stays; known limits (no control run without the note;
  the orchestrator's judgement varies).
- [ ] **Step 2:** run the drill tests and `python -m unittest discover -s oke/bin -p "test_*.py"`; expected: pass. Commit.
