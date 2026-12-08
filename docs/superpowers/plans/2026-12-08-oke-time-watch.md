# OKe time watch: implementation plan

Spec: `docs/superpowers/specs/2026-12-08-oke-time-watch-design.md`. Branch: `feat/time-watch`. Tests first in each task.

## Task 1: activity and the active job (oke.py)

- `WATCH_MINUTES = 10`; `watch_seconds()` reads config `watch_minutes`.
- `last_active(folder)`: the mtime of `<folder>/active`, else 0.
- `owes(state, name)`: job open, assignment `seq` == `sent_seq`, and no final report at that seq with `seen` == its mark.
- `child_owes(job, role)`: the reviewer's report seq below its assignment seq; the worker's report missing or older than its assignment.
- Tests (test_watch.py): owes for a sent assignment with no report, a `waiting` report, an untold final report; not for an unsent one, a told final report, a done job.

## Task 2: the two rules (oke.py)

- `child_nudges(state, key, now)`: per job of PM `key` that owes, has a worker record, and whose worker or reviewer owes: quiet = now - max(last_active(worker folder), last_active(reviewer folder), worker start). Quiet >= T: `{"key": "<job>:<last>:<n>", "text": "job <job>: its worker and reviewer did nothing for <m> min"}`.
- `quiet_nudges(state, now)`: per PM with a job it owes: last = max over the PM folder and its jobs' child folders (and the PM's start). Quiet >= T: `{"pm", "key": "<pm>:<last>:<n>", "text": "PM <pm> did nothing for <m> min (jobs: ...)"}`.
- A start counts as activity: `started_at` on the PM record and the child records (set by spawn and start_child), so a fresh session is not told about at once.
- tick: `out["nudges"]` for a PM (child_nudges) and the orchestrator (quiet_nudges), in place of `children` and `pms`.
- Tests: quiet under T, quiet over T, the key changes with n and with activity, a PM busy on one job still owes another (rule 1 by PM, its activity counts), a child of a job that does not owe is ignored.

## Task 3: remove the state watch and the API retry (oke.py)

- Delete the functions the spec lists, the `alert` and `api-retry` commands, the `silent` queue kind and `is_silent` uses, `api_retry_limit`.
- `pending --full` passes on each final report not yet passed on (`pass_on_report`, as `job tell`).
- The queue lists a question report out of form as `rewrite` (send the PM back to rewrite it), in place of the look that did.
- `silent` goes from the board words (`QUESTION_KINDS`, `WAITING_WORDS`) and the mod's `QUESTIONS`.
- Their tests: delete those of the removed watch; rewrite through the queue those in test_flow, test_pm_jobs and test_agents that test a report passed on or a question out of form.

## Task 4: `--fresh` for job work and job review

- `start_child(..., fresh=False)`: with fresh, close a running session (`close` of its runtime) and start with no resume.
- Tests: fresh starts with no `--resume` and closes the old one.

## Task 5: the mod

- `touchActive`: write `<folder>/active` (the PM's folder; a child's `OKE_FOLDER`) on tool.call only (a subagent's too), at most once in 30 s.
- Nudges: a told-key set; the PM's into the `flushChildren` prompt, the orchestrator's into `flushWaits` (no `oke alert`).
- Remove `confirmed`, `childrenSeen`, `stillHeld`, `jobOfKey`, hold, heard.json, the retry code, the StopFailure handler, the alert kinds of `okeLine`.
- Tests in register.test.tsx follow.

## Task 6: skills and docs

- Orchestrator `Wait`: one rule, one line to act on (queue first, then ask the PM, read its screen, keys, revive, revive --fresh). Drop the alert table rows that went.
- PM `Watching your workers`: one line (ask both; no answer by the next nudge: read its screen, `--fresh`). Consult reference: the orchestrator asks A about the quiet job; A reminds B once, then goes on without.
- team-mode.md, README, README.ko.

## Task 7: e2e (pure Sonnet)

- Drill parts 1 and 2: rows that expect the removed alerts (`idle_no_report`, `unheard`, a death noticed in minutes) follow the new rule.
- A drill part with `watch_minutes: 1`: a reviewer told to stop answering (and a job whose PM goes quiet): the PM is told, starts the reviewer `--fresh`, the job finishes. A long command under T: no nudge.
