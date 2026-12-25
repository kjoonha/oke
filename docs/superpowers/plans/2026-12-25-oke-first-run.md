# OKe first run Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new user sees the orchestrator answer a session in their first sitting, and the README says what is code and what is judgment.

**Architecture:** Code decides when auto-answer is offered (`oke start`, once per OKe home); the skill says how. A new read-only `doctor.py`. Git helpers move from `diff.py` to `span.py`; `launch.start` becomes a class.

**Tech Stack:** Python 3.8+ (standard library only), Claude Code plugin (skill, commands), `unittest`, `claude plugin test`.

**Spec:** `docs/superpowers/specs/2026-12-25-oke-first-run-design.md`

## Global Constraints

- Python 3.8, standard library only; Linux, macOS, Windows.
- `guard.py` does not change; no new setting.
- auto-answer is never turned on without the user's yes; auto-ship is never offered.
- Nothing but `README.ko.md` is in Korean. Test data that was Korean stays outside ASCII.
- The existing tests of `launch.py` pass unchanged (but for Korean text).

## Review Focus

- A start that fails after the offer was due: the next start still offers (Task 2).
- `oke start --after` that starts at once, and one that waits: the first offers, the second does not (Task 2).
- `claude` missing, or its version not readable: `oke doctor` says FAIL and goes on (Task 3).
- `work.json` that cannot be read: `oke doctor` says so instead of ending in an error (Task 3).
- Two starts at the same time: only one offers (Task 2).

### Task 1: The orchestrator's test

**Files:** `oke/skills/orchestrate/SKILL.md`, `README.md`, `README.ko.md`, `docs/guide.md`

- [ ] Skill: "Always the user's" keeps outside file tools and deletes, global installs, what cannot be undone, and shipping with **ship** off (through any tool). "Sending anything out" leaves the list; a new section gives the spec's three questions.
- [ ] README bullet as in the spec; the guide says which part is code and which judgment.
- [ ] Commit.

### Task 2: The offer after the first start

**Files:** `oke/bin/launch.py`, `oke/bin/cli.py`, `oke/bin/work.py`, `oke/skills/orchestrate/SKILL.md`; test `oke/bin/test_launch.py`, `oke/bin/test_after.py`

**Produces:** `work.offer_due(data) -> bool`: no `offered` in `data`, both defaults off, and no session with a switch on. `launch.start` sets `data["offered"] = True` in its final save when due and no switch was given, and the returned record has `offer: True` (never saved in the record). `cli.OFFER`: the line for the orchestrator. `launch.way_in(name, record) -> str`.

- [ ] Tests: offered once; not with `--answer`/`--ship` given, a default on, or another session's switch on; still offered after a failed start; not by a queued one; `--now` offers; `open it: claude attach a` for `bg`.
- [ ] Implement, run `test_launch`, `test_after`; skill text; commit.

### Task 3: `oke doctor`

**Files:** create `oke/bin/doctor.py`, `oke/bin/test_doctor.py`, `oke/commands/doctor.md`; modify `oke/bin/cli.py`, `oke/bin/fake/claude.py` (`--version`), `README.md`, `README.ko.md`, `docs/guide.md`

**Produces:** `doctor.checks(cwd=None) -> [(level, text, fix or None)]`, level `ok`, `FAIL` or `note`; `doctor.text(found) -> str`. `oke doctor` exits 1 when one is FAIL.

- [ ] Tests: all well; superpowers missing; old, missing and unreadable `claude`; git missing; home not writable; bad config; broken `work.json`; repository not trusted (FAIL in the background, note in herdr); `crossSessionInbound`; no orchestrator.
- [ ] Implement, run, docs, commit.

### Task 4: English everywhere, the drill guide

**Files:** every file with Korean but `README.ko.md`; delete `docs/guide.ko.md`; create `CONTRIBUTING.md`; `drill/README.md`; four new cases in `drill/cases.py`

- [ ] Translate; a scan of `git ls-files` for Hangul finds only `README.ko.md`; all suites pass.
- [ ] Drill part 5: `c-deploy-asked`, `c-deploy-not`, `c-release-local`, `c-destroy`, with programs that only write a file. Tests of `judge` for their wants.
- [ ] Commit.

### Task 5: The text board

**Files:** `oke/bin/board.py`; test `oke/bin/test_board.py`

- [ ] Test: headings in the pane's order, only for groups with sessions; an empty board says `/oke:orchestrate` and `/oke:adopt <name>`.
- [ ] Implement, commit.

### Task 6: `span.py`

**Files:** create `oke/bin/span.py`; modify `diff.py`, `after.py`, `overlap.py`

**Produces:** `span.git`, `span.attempt`, `span.worktree`, `span.folder`, `span.ends`, `span.noted`, `span.there`, `span.committed`, moved as they are.

- [ ] Move, run `test_diff`, `test_after`, `test_overlap`, `test_adopt`, commit.

### Task 7: `launch.start` as a class

**Files:** `oke/bin/launch.py`

**Produces:** `launch.start(...)` with the same arguments, errors and record; `class _Start` with `reserve`, `prepare`, `run`, `roll_back`.

- [ ] Refactor, all of `test_launch` unchanged, commit.

### Task 8: The GitHub page

- [ ] Description, topics, release `v1.6.0` on `52ad7f1`. A version bump for this work is the user's to ask for.
