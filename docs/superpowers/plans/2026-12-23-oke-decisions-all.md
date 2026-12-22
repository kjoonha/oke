# OKe decisions for every session Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `oke decisions` with no name lists every session's decisions, released ones included, and `--since` cuts it.

**Architecture:** `release` appends the session ids to `work/<name>/released.jsonl`; `decisions.py` reads the record's id
and those, over every name in `work.json` or with a history file.

**Tech Stack:** Python 3.8+ standard library, unittest.

**Spec:** `docs/superpowers/specs/2026-12-23-oke-decisions-all-design.md`

## Global Constraints

- Python 3.8 or later, no dependencies. CLI text in English.
- With a name, the output is as it was.
- Tests run from `oke/bin`: `python -m unittest` (330 pass before this work).

## Review Focus

- One session id under two names (released, adopted again as another): listed once, under the registered name. (Task 2)
- A broken or hand-edited line in `released.jsonl`: skipped, the rest listed. (Task 1)
- `--since 25:00`, `13-40`, `8`, empty: an error naming the forms, no traceback. (Task 2)
- A stray file or a folder with only `request.md` in `work/`: not a session, no error. (Task 1)
- `claude agents` fails during `release`: the record's id is still kept. (Task 1)

---

### Task 1: Release keeps the session ids, a failed start keeps history

**Files:** Modify `oke/bin/work.py`, `oke/bin/adopt.py` (`release_session`), `oke/bin/launch.py` (`roll_back`).
Test `oke/bin/test_adopt.py`, `oke/bin/test_launch.py`, `oke/bin/test_decisions.py`.

**Interfaces (produces):**
- `work.log_release(name, ids)`: one `{"at", "session"}` line per non-empty, distinct id in `released.jsonl`.
- `work.released_sessions(name) -> list[str]`: distinct ids, oldest first.
- `work.history_names() -> list[str]`: sorted; `work.json` sessions and `work/` folders (name matching `work.NAME`) with `log.jsonl` or `released.jsonl`.
- `work.HISTORY_FILES = ("log.jsonl", "released.jsonl")`

- [ ] **Step 1: Failing tests**: release keeps the record's id and a running row's other id; keeps the record's id when
  the sessions cannot be listed; a broken line is skipped; `history_names` leaves out a stray file and a
  `request.md`-only folder; a failed start over an old `log.jsonl` and `released.jsonl` leaves both.
- [ ] **Step 2:** run them, expect FAIL.
- [ ] **Step 3: Implement.** `release_session` takes the ids before popping the record:
  `record["session"]` and `watch.session_id(record, watch.row_of(record, watch.agent_rows()))`, `work.LookError` → record's only.
  `roll_back`: when a history file exists, remove only `settings.json` and `request.md`; else `rmtree` as now.
- [ ] **Step 4:** run them, expect PASS.
- [ ] **Step 5:** commit `feat(release): keep the session ids of a released session`.

### Task 2: `oke decisions [name] [--since WHEN]`

**Files:** Modify `oke/bin/decisions.py`, `oke/bin/cli.py`. Test `oke/bin/test_decisions.py`.

**Interfaces:**
- Consumes Task 1.
- `decisions.since(word, now=None) -> float`: the spec's forms; else `work.WorkError("--since takes 8h, 30m, 23:00, 12-22, 2026-12-22, or a date with a time: ...")`.
- `decisions.entries(name, since=None) -> list[dict]`: unchanged shape; `WorkError("unknown session: x")` for neither record nor history.
- `decisions.all_entries(since=None) -> list[dict]`: the same plus `"name"`, sorted by `at`.
- `decisions.text(found, cut=None)`: an entry with `name` gets a padded name column after the time; empty with `cut` says `no decisions since MM-DD HH:MM`.

- [ ] **Step 1: Failing tests**: two sessions interleaved by time with names; a released session's popups and
  messages in the list and by name; a released name started again shows both; one id under two names once;
  each `--since` form against a fixed `now` (a time later than now is yesterday's, a month-day ahead is last year's);
  the bad words above; `--since` with and without a name through the CLI.
- [ ] **Step 2:** run, expect FAIL.
- [ ] **Step 3: Implement.** `all_entries` lists the agent rows once; registered names are read first, and a session id
  already read is not read again. `cli`: `name` becomes `nargs="?"`, add `--since WHEN`.
- [ ] **Step 4:** run, expect PASS.
- [ ] **Step 5:** commit `feat(decisions): every session at once, --since`.

### Task 3: Docs

**Files:** `docs/guide.md`, `docs/guide.ko.md` (the decisions section), `oke/skills/orchestrate/SKILL.md` (lines 62 and 69).

- [ ] **Step 1:** describe no-name, `--since` forms, released sessions, and the limit for earlier releases.
- [ ] **Step 2:** `python -m unittest` in `oke/bin`: all pass.
- [ ] **Step 3:** commit `docs: decisions of every session`.
