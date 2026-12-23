# OKe tests: less git work to set up `test_diff.py` and `test_launch.py`

Date: 2026-12-24. Status: approved 2026-12-24.

## Intent

`test_diff.py` and `test_launch.py` are slow on Windows because every git process is expensive there. Set up the same
state with fewer of them, and show the times before and after.

Measured one file at a time, before any change: `test_diff.py` 87 s, of which 58 s is git run by the tests to set up
and drive them; `test_launch.py` 86 s, of which 23 s is that and 53 s is processes the product code starts.

## Goals and non-goals

- Goal: both files faster, with the same tests, the same assertions and the same way of running them.
- Non-goals: product code; running tests in parallel; replacing the fake `claude` and `herdr` processes.
- Anti-goal: a test that passes on a copied state it would not pass on a freshly built one.

## Approaches

- **A. Prepare once, copy per test (picked).** Stays within setup. `test_diff.py` gains much, `test_launch.py` little
  (expected 35-40 s and 65-70 s).
- **B. A plus parallel test processes.** Faster, but a new way to run the tests and a risk of flaky timing. Not asked
  for.
- **C. Fakes called as functions.** Saves about 25 s of `test_launch.py`, but the tests would no longer go through a
  real process call.

## Design

1. `worktestutil.git_repo(name)`: build the one-empty-commit repository once per test process, then copy the folder.
2. `test_diff.DiffBase.setUp`: build `repo` with its worktree `wt` once, copy both, and rewrite the two files that
   hold absolute paths (`wt/.git` and `repo/.git/worktrees/wt/gitdir`).
3. `test_diff.DiffBase.work_on`: make its two commits once, then copy only what it adds (objects, the `oke/alpha` ref
   and its reflog, the worktree's index and files). The repository's config and other refs stay, because some tests
   change them before calling it. It fails loudly if `wt` is no longer at the start commit.
4. `WorkBase.git`, the tests' own git calls: `-c maintenance.auto=false -c gc.auto=0`. A commit drops from about
   155 ms to 90 ms. Git started by the product code is untouched.

Templates live in a temporary folder of their own, removed when the test process ends.

## Checks

- Once, by hand: a copied state and a freshly built one agree on refs, log subjects, status and index entries.
- Every `oke/bin/test_*.py` before and after: same number of tests, same results.
- Times measured the same way before and after, one file at a time.

## Left to the builder

Helper names and where the templates are cached.

## Result

Old (`main`) and new run alternately, two rounds, on a busy computer (CPU 23-90%, so single values vary):

| | before | after |
|---|---|---|
| `test_diff.py` | 99.9 s, 90.6 s | 58.2 s, 39.6 s |
| `test_launch.py` | 96.7 s, 83.7 s | 67.9 s, 67.5 s |

Every `test_*.py`: 440 tests, 2 skipped, all OK, before and after.
