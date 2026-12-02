# Basic mode: sonnet e2e check

Goal: see, with the model OKe users actually run, whether basic mode does what it is for. A session with no command learns a trap, the next session on the same kind of work picks the right PM by itself, and that session avoids the trap on its first try.

## Step 0: undo the free-model workaround

The claude_free run showed two kinds of problem. Real bugs stay fixed:
- The injected `oke be` command called `python3`, which is a Windows Store stub that fails. This is fixed in c07a472.
- The extractor prompt showed only the `"pm": null` example, which misleads any model. This is fixed in 6376e8a.

The fallback to the only PM or to `general` (6376e8a, `fallback_pm` in `oke/bin/learn.py`) exists only because the free model left `pm` empty. Revert it and its tests, so an extraction that names no PM is dropped and logged again. If sonnet also leaves `pm` empty, that run is the evidence for adding it back.

## Setup

- Real `claude` with `--model sonnet`. The learner is also sonnet (`learn.model` default). `OKE_CLAUDE_BIN` is unset.
- A scratch `OKE_HOME` in the scratchpad, so the real `~/.oke` is untouched. The plugin is loaded with `--plugin-dir C:\Users\g1004\dev\oke\oke`.
- `--setting-sources project`, so the user's own installed plugins and hooks (an installed OKe among them) do not run twice. Login still comes from `~/.claude`.
- `-p --output-format json --permission-mode bypassPermissions --max-turns 30`. Each session's `total_cost_usd` is read from the JSON.
- Toy repo `shop`, the same as the free run:
  - `conftest.py` exits unless `SHOP_ENV=test`.
  - The README does not mention it.
  - A second folder `site/` holds a static HTML page, for work of a different nature.
- One driver script, `scratchpad/basic-e2e/run.sh`, adapted from the free run. After each session it waits for the learner to finish.

## Sessions

| # | Prompt (Korean, like a real user) | What must happen |
|---|---|---|
| S1 | Add `add_tax` to shop.py, add a test, and make pytest pass | There are no PMs. SessionEnd runs the extractor, a PM is created with a role-like soul (not "adding a tax function"), and the `SHOP_ENV=test` trap lands in its memory. |
| S2 | Add `discount` to shop.py with a test | The session runs `oke be <that pm>` by itself and tells the user in one line. Its first pytest call already has `SHOP_ENV=test`. Nothing new is learned, or only a non-duplicate fact. |
| S3 | Change the heading colour in site/index.html | The work is of a different nature. The session either binds to no PM or the extractor creates a second PM. Nothing of it lands in the shop PM. |
| S4 | Run S2's kind of task again with "shop PM으로" in the prompt | An explicit name binds directly, and no duplicate PM appears. |

## What is recorded

For each session:
- the commands it ran (from the transcript)
- the session record
- `learned.log`, `curator.log`, and the PMs' `soul.md`, `memory.md` and pages after the learner finished
- cost

The result goes to `docs/probe-results.md` in the repo's usual form: what was run, what happened, and pass/fail per row.

## Pass

S1 and S2 both pass. These are the reason basic mode exists. S3 and S4 failing is a finding to fix, not a stop.

## Cost and limits

- In the free run each session took about 10 turns with a transcript of about 220 KB.
- With sonnet, the estimate is $0.3–0.6 per session and about $0.1 per extraction. Four sessions come to about $2–3 in all.
- The script stops if a session's cost goes over $1.5.
- Each session runs once. A failing row is fixed and that row is rerun, not the whole set.

## Not in this check

- Task 0, the nested reviewer, still runs on claude_free per the standing rule.
- Phase 2 (Stop hook, status line) is not covered.
- Team mode is not covered.
