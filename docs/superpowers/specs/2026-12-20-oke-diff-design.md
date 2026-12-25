# OKe diff: everything a session changed, as one commit

Agreed in conversation on 2026-12-20 ("That's right. Go ahead with all of it"); the screen is `docs/reports/2026-12-20-memo-diff-prototype.html`.

## Why

"All tests pass" is the session's word. The person wants the code itself, mechanically and with no summary by a model.

## What is compared

`oke diff <name>` compares two points, whatever number of commits lies between:

| | from | to |
|---|---|---|
| In a worktree, work not merged | where its branch left the base branch, or the remote branch that one follows, whichever is closer (`git merge-base`) | the files now, uncommitted and new ones included |
| Merged, the worktree or the branch still there | the commits made in that checkout, by git's own log of it (reflog) | the last of them, and files not committed |
| Both gone | the last pair OKe noted | the same, and the diff says so |
| In the folder itself (`--worktree here`) | the commit at `oke start` | the files now |

- **The last pair** is noted in the session's record (`span`) as each of its turns ends and as each of its popups comes
  up (a session may ask "merge?" and merge in one turn). A session with no commit of its own has none.
- **The files now** are written as a git tree through an index of OKe's own: the session's index, commits, branches and
  files are not touched. `.gitignore` is respected. Files that differ from the last commit are marked "not committed". A file git cannot read (Windows' `nul`, one a program holds, a repository with no commit)
  is left out and named.
- An adopted session has no diff: OKe does not know where its work began. Nor has one outside git.

## Where it shows

- **`[ diff ]`** on every row that has one, closed or open. By default the diff takes the board's place: the memo, then
  one line per file with `+/-`, all closed; `[ open all ]`; `[ back ]`. Only opened files are read.
- **`diff_tool`** in `config.json` opens a program instead: `"board"` (default), `"gitk"`, `"git gui"`, or a list such
  as `["mytool", "{base}", "{commit}"]`, run in the repository. If it does not start, the board says why and shows the
  diff itself. An unknown value is `"board"`.
  - `gitk` gets one commit that holds it all, on no branch.
  - `git gui` has no way to show a commit, so it gets a copy (a small repository of its own in `~/.oke/work/<name>/`
    that borrows the session's objects) where everything is staged. A commit or a revert there reaches nothing.
- CLI: `oke diff <name> [--json]` lists the files; `--patch [--file F]` gives hunks; `--open` starts the program.

## Approaches

- **Compare two points, keep the pair (picked).** Survives a rebase, main moving on, the merge and the cleanup.
- From the start commit to HEAD only: after a rebase it shows everyone else's commits as the session's.
- `base...HEAD` only: empty as soon as the work is merged, which is when people look.

## Limits

- The pair is commit numbers, not a branch: once a squash merge dropped the commits, git may delete them (two weeks by
  default), and the diff says it can no longer be read.
- A big untracked file that is not ignored is copied into the repository's object store when a diff is made.
- A session that merges its base branch into its own, then is merged without a note in between, shows what it took in
  as its work.
- A commit made, merged and cleaned up within one turn, with no popup, is missing: the diff then says it is as OKe last
  saw it.
- The board lists 300 files, and says how many more there are.
- Claude Code draws at most 100,000 characters of diff at once: past it the board says so.
