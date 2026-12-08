# OKe: one watch, by time

Date: 2026-12-08. Branch: `feat/time-watch`.

## Why

Seen at the user's company: a job's reviewer stopped on an API error (its session held more than 10 images, so every request failed again). Its PM did nothing and the job stayed in `reviewing` for good. Why:

- The watch looks at each session's state through the runtime (gone, at a dialog, idle) and has one rule per state. An API error leaves the session alive and idle, so it looks like a reviewer waiting for the worker.
- The one rule that saw "worker and reviewer both idle" told the PM to ask the worker only. The worker answered "waiting for the reviewer" and nobody spoke to the reviewer.
- The API retry ran only for the orchestrator and PMs, and a retry cannot help an error that comes back on every request.

Each state has its own detector, and the gaps between them are where jobs stop. The user's call: drop them all and keep one rule, by time. OKe only notices that nothing moved; finding why and acting is the job of the agent one level up, by its skill.

## Decisions (user interview, 2026-12-08)

1. **Rule 1, PMs.** For each PM on its own: it has an active job, and neither the PM nor any of its workers and reviewers did anything for T minutes. Then OKe tells the orchestrator. The PM's activity includes its children, so a PM that waits while its worker runs is never told about. (After the drill: a PM with a job Rule 2 watches is told about one period later, so its own nudge comes first; both rang at once, and the orchestrator told a sound PM to continue.)
2. **Rule 2, workers and reviewers.** For each job on its own that has a worker session and is active: neither its worker nor its reviewer did anything for T minutes. Then OKe tells the job's PM. (Review: only while one of them owes an answer, as below.)
3. A job that waits on the user (a question, a design or plan approval, a handover) is not active.
4. Still quiet: told again every T minutes. Any activity starts the count again.
5. T is 10 minutes for both rules, in config.
6. The API retry goes too: the nudge after T minutes is also the resubmit.
7. The orchestrator itself is out of scope: the user sees its pane.
8. Finding why and acting is in the skills only: the orchestrator's for a PM, the PM's for its worker and reviewer.

## Calls made without asking

- **Activity** is a heartbeat file the mod of each session writes in its own folder (`active`): on every tool call (a subagent's too), at most once in 30 seconds. Tool calls only (review): a prompt or a turn end would count OKe's own nudge, and a session that fails on every request would read as busy each time it is nudged. A broken session calls no tool. Not the transcript: a session's id can change (resume, `/clear`), a foreground subagent writes to another transcript, and the folder is what OKe already knows for each agent. A session whose mod does not run at all reads as quiet, which is what it is for OKe.
- **Active job**: the job's PM owes an answer. Its assignment was sent (`sent_seq` is the assignment's `seq`), and no final report (`done`, `question`, `blocked`, `failed`) at that seq reached the orchestrator yet. That is decision 3 without a list of waits: a job waiting on the user is one whose PM has answered (a design or plan approval, a question, a handover all come after the PM's final report), and a job the orchestrator is still brainstorming has no assignment out. A `waiting` report is no answer: the job stays active.
- **A child owes an answer**: the reviewer while its round's verdict (`report.md` seq) is below the round (`assignment.md` seq); the worker while its `report.md` is missing or older than its `assignment.md` (a work report has no seq). A worker that reported done is not watched while its PM wraps up.
- **A report the PM never told.** It reached nobody, so the job stays active and Rule 1 tells the orchestrator after T minutes; the orchestrator runs the queue, which lists it. `pending --full` passes each such report on as `job tell` does (`pass_on_report`: `seen`, and an answer job ends), so it is not told about again.
- **A question report out of form** went back to the PM through the state watch. The queue now lists it as `rewrite`: the orchestrator sends the PM back to rewrite it.
- **Consulting**: A waits on B and has no worker, so Rule 2 does not reach A. Rule 1 tells the orchestrator that A is quiet; it asks A; A reminds B once, and the next time goes on without B's answer.
- **The nudge text** names the jobs and how long it has been quiet, and points at the skill. Rule 1: `PM <pm> did nothing for <n> min (jobs: <job>, ...)`. Rule 2: `job <job>: its worker and reviewer did nothing for <n> min`.
- **Telling once per period.** The key of a nudge is `<who>:<last activity>:<n>`, n the number of whole periods passed: the mod tells each key once. Activity makes a new key; no state in OKe.
- **Delivery stays as it is**: a PM gets its nudges as one prompt once its turn ended, the orchestrator as one prompt with the queue.
- **`job work --fresh` and `job review --fresh`**: close the session if it runs, start a new one (not its last conversation). The fix for a session that fails on every request. The round's files hold what a new reviewer needs.
- **Kept**: the board's per-agent marks (display only), `oke keys`, `oke close`, `pm revive [--fresh]`, the popup nudge for queue items at the orchestrator's turn end, `log_feedback`.

## What goes

In `oke.py`: `look_at`, `note_look`, `not_started`, `child_running`, `alert`, `screen_bottom`, `pm_heard`, `pm_look`, `pm_alerts`, `cmd_alert` and its parser, `warn_job`, `is_silent` and the `silent` queue kind (with its board words and the mod's `QUESTIONS` entry), `child_alerts`, `consult_alerts`, `consulted_pms`, `cmd_api_retry` and its parser, `retry_pending`, the confirmation constants, `UNSTARTED_AFTER`, `FRESH_GRACE`, the `api_retry_limit` config key, `heard.json`.

In the mod: `confirmed`, `childrenSeen`, `stillHeld`, `jobOfKey`, the `hold` handling, `heard.json`, `submitRetry`, `clearRetry`, the `StopFailure` handler and the api-retry marker, the alert kinds of `okeLine`.

Their tests, and the docs and skill lines that describe them (the orchestrator's `Wait` table, the PM's `Watching your workers`, consult's alert table, "OKe never judges by time").

## What comes

- `oke.py`: `WATCH_MINUTES = 10` (config `watch_minutes`), `last_active(folder)`, `owes(state, name)`, `quiet_nudges(state, now)` for the orchestrator's tick (`nudges`), `child_nudges(state, key, now)` for a PM's tick (`nudges`), `--fresh` on `job work` and `job review`, `seen` marked by `pending --full`.
- The mod: the heartbeat (`touchActive`), one told-key set per session, the nudges into the prompts that carry them today.
- Skills: the orchestrator's `Wait` gets one line (a PM was quiet: look at the queue, ask the PM, read its screen, `keys`, `pm revive`, `pm revive --fresh`), the PM's `Watching your workers` one line (ask both; one that does not answer by your next nudge: read its screen, then `--fresh`), consult's reminder steps follow the orchestrator's question to A.
- Docs: team-mode.md, README, README.ko.

## Costs

- A PM whose other job's worker runs for hours: a report it forgot in one job is told about only once all its sessions are quiet.
- A PM left in another runtime (the orchestrator moved into or out of herdr) moves at its next `job give` or `pm revive`, no longer at the watch's next look.

- Later to know: a death or a dialog is told after T minutes, not after 30 seconds.
- One foreground command longer than T (a long test run) is a nudge: the one told asks, gets "still running", and goes on.
