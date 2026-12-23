# OKe Test Setup Speed Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `test_diff.py` and `test_launch.py` faster on Windows by starting fewer git processes during setup.

**Architecture:** Each prepared state is built once per test process into a template folder and copied per test. The tests' own git calls skip auto-maintenance.

**Tech Stack:** Python 3 `unittest`, `shutil`, git.

**Spec:** `docs/superpowers/specs/2026-12-24-test-speed-design.md`

## Global Constraints

- No product code changes: only `oke/bin/worktestutil.py` and `oke/bin/test_diff.py`.
- Same tests, same assertions, same way of running them; no parallel execution; the fake `claude` and `herdr` stay.
- A test must not pass on a copied state it would not pass on a freshly built one.
- Local merge into `main` at the end. Never push.

## Review Focus

- A copied repository or worktree that still points into its template: every path git reports must be under the test's own folder.
- A test changing a template through its copy: templates are never handed to a test, and a second copy is pristine.
- `work_on()` after a test changed the repository (remote, upstream, config): those stay.
- Git's read-only objects on Windows: overlaying must not fail on an existing one, and no template folder is left after the run.
- One test run on its own (`python -m unittest test_diff.TestNote.test_cli`): templates are built on demand.

**Baseline (before any change):** 13 files, 440 tests, 2 skipped, all OK. `test_diff` 85.3 s, `test_launch` 86.8 s, `test_adopt` 28.8 s, `test_hooks` 20.4 s. Raw output is in the session scratchpad, `before_*.txt`.

---

### Task 1: Templates and quieter git in `worktestutil.py`

**Files:**
- Modify: `oke/bin/worktestutil.py`

**Interfaces:**
- Produces: `template(key: str, build: Callable[[str], Any]) -> Tuple[str, Any]`: on the first call for `key`, makes an empty folder, runs `build(folder)`, and keeps `(folder, build's result)`; later calls return the same pair. All folders are under one temporary root removed at exit (`atexit`, clearing the read-only bit as `diff._remove` does).
- Produces: `WorkBase.git_repo(name) -> str`, unchanged signature and resulting state.

- [ ] **Step 1:** `WorkBase.git` passes `-c maintenance.auto=false -c gc.auto=0` after the two identity settings.
- [ ] **Step 2:** Add `template`. `git_repo` builds `init -q` plus the empty `init` commit under key `"repo"`, then `shutil.copytree`s it to `self.path(name)` (which must not exist, as before).
- [ ] **Step 3:** Run in `oke/bin`: `python -m unittest test_launch test_adopt test_hooks test_runtime_bg test_diff`. Expected: OK, 267 tests, 2 skipped.
- [ ] **Step 4:** Commit: `test: copy a prepared repository instead of making one per test`.

### Task 2: Copied setup in `test_diff.py`

**Files:**
- Modify: `oke/bin/test_diff.py:22-58`

**Interfaces:**
- Consumes: `worktestutil.template`.
- Produces: `DiffBase.setUp` and `DiffBase.work_on`, same signatures and resulting state.

- [ ] **Step 1:** Move today's `setUp` git steps into a builder for key `"diff"` that makes `repo` and `wt` inside the template folder and returns the start commit.
- [ ] **Step 2:** `setUp` copies `repo` and `wt` into `self.tmp` and replaces the template folder's path (forward slashes, as git writes it) with `self.tmp`'s in `wt/.git` and `repo/.git/worktrees/wt/gitdir`. Assert that each replacement changed the text. `self.session(...)` stays as it is.
- [ ] **Step 3:** `work_on` uses key `"work_on"`: the builder copies the `"diff"` template the same way, then runs today's `work_on` body there. Overlaying onto the test's folders:
  - first assert that `repo/.git/refs/heads/oke/alpha` still holds `self.start`;
  - `repo/.git/objects`: copy only files that are not there yet;
  - `refs/heads/oke/alpha`, `logs/refs/heads/oke/alpha`, and everything in `worktrees/wt` except `gitdir`;
  - the files of `wt` except `.git`: the same set as the template's (so `gone.txt` goes).
- [ ] **Step 4:** Run `python -m unittest test_diff` and `python -m unittest test_diff.TestNote.test_cli`. Expected: OK, 40 tests and 1 test.
- [ ] **Step 5:** With a throwaway script in the scratchpad, not committed, compare a copied state with a freshly built one, after `setUp` and after `work_on`: `for-each-ref` names, `log --format=%s` of `main` and `oke/alpha`, `status --porcelain`, `ls-files -s`, `diff` against HEAD, and reflog subjects must be equal. Also check:
  - `git worktree list` names only folders under that test's `tmp`;
  - after `work_on`, a second test's copy is pristine;
  - a remote and config added before `work_on` are still there.
- [ ] **Step 6:** Commit: `test(diff): copy the prepared repository, worktree and work`.

### Task 3: Verify and time

- [ ] **Step 1:** Run every `oke/bin/test_*.py` one at a time, timed as for the baseline. Expected: the baseline's test and skip counts, all OK.
- [ ] **Step 2:** Confirm `git diff main --stat` lists only the two test files and the two documents, and that no template folder is left in the temp directory.
- [ ] **Step 3:** Set the spec's status line to `approved 2026-12-24`, add the before and after times to it, and commit.
- [ ] **Step 4:** After review, merge into `main` locally. No push.
