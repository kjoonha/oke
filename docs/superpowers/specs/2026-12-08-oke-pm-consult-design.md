# OKe: a PM consults another PM while it plans

Date: 2026-12-08. Branch: `feat/pm-consult`.

## Why

A request can span two PMs' areas: "add a field to the order API and show it on the web page" touches `backend` and `web`. Today a job has one PM, and that PM knows only its own area well. The PM of the other area knows its code, its conventions and its open jobs. So the job's PM asks it while it reviews the design and while it plans.

This is not the removed `oke peer` (3f5f5a0): that asked every PM with an open job about cross-repo impact, with its own commands, waiting list and board marks. Here the orchestrator names the PMs to consult at intake, the PMs talk with SendMessage as they already do, and OKe adds only one watch.

## Decisions (user interview, 2026-12-08)

1. Both modes. Team mode: the job's PM consults the other PM's live session and they talk. Basic mode: no consulting; the session only reads the other PM's wiki.
2. One job, owned by one PM (the main PM, A). The consulted PM (B) only advises: it does no work for the job.
3. B answers from its own live session (its memory, its open jobs, and the code of its places).
4. The orchestrator decides at intake which PMs A consults.
5. The orchestrator asks the user in the same popup that picks the PM: a second question, multiple choice, with "none".
6. B has no session (it has no open job, or it died): it is started, and left running afterwards (idle PMs are never closed automatically).
7. Questions only: A asks while it reviews the design and while it plans; B answers. B does not review the finished plan. Nobody consults during the work.
8. A waits for the answer. B idle without answering is reminded once; the second time A plans without B's answer and says so in the plan.
9. The user sees the talk in the plan's `## Consult` section and in A's design review reply. The board does not change; the orchestrator gets no copy.
10. Consulting happens when A reviews the design (before the user approves it) and when it plans.
11. B answers after reading its code when it needs to (a wide search through an `Explore` subagent, never a worker). It changes nothing.
12. Learning stays as it is: each PM's extractor reads its own session; duplicates are allowed.
13. Basic mode: the session judges by itself when to read another PM's wiki, and tells the user in one line when it did.
14. No new OKe command for the talk (user, after the first draft): SendMessage, a `waiting` report and one watch in OKe.

## Calls made without asking

- A consults only the PMs the intake names. The orchestrator adds one later when the user asks (Edit intake.md, revive the PM, tell A with `kind: answer`).
- On auto the orchestrator takes its recommended consult PMs, asks nothing, and records the pick with `$OKE job decided`.
- B busy with its own job answers when the message reaches it (after its current turn), like any message.
- The plan heading is English (`## Consult`), as every heading OKe reads.

## Team mode

### Intake (orchestrator)

- PM pick popup (`skills/orchestrator/SKILL.md`, "Which PM"): when more than one PM exists, add a second question to the same `AskUserQuestion`: "Which PMs should <main PM> consult while it plans?", `multiSelect: true`, one option per other PM (the recommended ones first, marked, from their soul lines and page index in the orchestrator's wiki snapshot), and "None". When the main PM is taken without a popup (the user named it, or `only_fit`), ask only the consult question, and only when another PM's soul or pages fit the request; else none.
- The picks go into intake.md as a line under the header block:

  ```
  job: <job>
  path: <...>
  consult: web, docs        (or: none)
  ---
  ```

- For each consult PM: `$OKE pm revive <b>`. It prints `pm_started: alive` when B runs, else starts B (a fresh session when B has no open job, `oke/bin/oke.py` `pm_running`). A failure: tell the user in one line, and the job goes on without that PM (drop it from `consult:`).

### Asking (A)

In `kind: design` (design review) and `kind: plan` (steps 2 to 4), when the intake names consult PMs:

1. A asks each named PM what only that PM can answer for this job: what its code expects, what the change breaks there, the contract it keeps, its open jobs in the same place. One SendMessage per PM to the PM's name (a PM's agent name is its name), text starting `[<job> consult]`: `[<job> consult] from <A>: <question>. Answer me with SendMessage, starting [<job> consult].`
2. A writes its `waiting` report with `on: pm <b>` (several: `on: pm web, docs`) and the assignment's `seq`, and ends its turn.
3. An answer arrives as a message starting `[<job> consult]`. A may ask again (step 1). When every named PM answered, A goes on.
4. A SendMessage that fails because B's session is gone: `$OKE pm revive <b>`, then send it again.
5. A asks nothing when the job turns out not to touch B's area; the plan says so.

What A writes down:

- Design review reply (`## Summary`): a line per consulted PM with what it said that matters for the design.
- plan.md gets a section after `## Approach`:

  ```
  ## Consult
  - web: <question in a few words> → <answer in a few words>
  - docs: no answer (reminded once)
  ```

  `none` when the intake names no consult PM. A PM that was asked during the design review and not again: its answer from then.

### Answering (B)

A message starting `[<job> consult] from <pm>:` is a consult, not the user and not an assignment. B:

- answers from its memory, its wiki pages, its open jobs and, when needed, the code of its places (`Explore` subagent in the background for a wide search; write no `waiting` report for it: the job is not B's; answer when it returns);
- changes nothing, starts no worker, writes no report for the job;
- answers A with SendMessage, text starting `[<job> consult] from <B>:`;
- when its own open job must change because of what A plans, says so in the answer and goes on with its own job as for any new fact (its own question or replan). That is outside the consult.

### Watch: B sits idle (OKe code)

The only code change. A new function beside `child_alerts(key)` (`oke/bin/oke.py`), its alerts in the same `children` list of the PM's tick:

- For each open job of PM `key` (any phase) whose report is `waiting` for the current `seq` and whose `on:` starts with `pm `: for each PM named there, its session.
  - Gone: `job <job>: you wait on PM <b>, but its session is gone: $OKE pm revive <b>, then send your question again`.
  - Idle (or done): `job <job>: you wait on PM <b>, but it sits idle without answering: send your question once more and wait` when `on:` does not say `reminded`; `job <job>: PM <b> still did not answer after a reminder: plan without its answer and write "no answer (reminded once)" under ## Consult` when it does.
  - Not readable this tick: a `hold` entry, as `child_alerts` does.
- Alert key `consult:<job>:<seq>:<b>:<reminded 0|1>`, so the second alert is a new key. Same told-once rule as the other children alerts (several ticks in a row).
- After the first alert A sends the question again and rewrites its `waiting` report with `on: pm <b> (reminded)`.
- A PM named in `on:` that is not a PM in state: no alert (the skill names only intake PMs).
- An idle A with such a `waiting` report is waiting, not stopped short: `waiting` is already a valid report, so no `idle_no_report`.

### Skills

- `skills/orchestrator/SKILL.md`: the consult question in the PM pick, `consult:` in the intake template, the revive, auto, adding a consult PM later.
- `skills/pm/SKILL.md`: `kind: design` and `kind: plan` ask the intake's consult PMs; `## Consult` in the plan template; `on: pm <b>` among the `waiting` targets; the alerts in the alert table; a short "Consults" section on answering (or `references/consult.md` if it grows).

## Basic mode

- `basic.start_context` (`oke/bin/basic.py`): for a bound session, the roster line of each other PM gets its page index (page names and `when:` lines), as the orchestrator's snapshot has it, kept short (cap the lines).
- The note beside it: when the request reaches another PM's area, read its pages read-only (`oke wiki read <page> --wiki <b>`, which counts no use), never edit them, and tell the user in one line in their language which PM's page it read ("backend의 wiki(api-contract)를 참고했습니다").
- The extractor files what the session learns under the bound PM, as now.
- The existing "run another PM as a subagent when the user names it" stays.

## Not in this version

- A consult PM that A picks by itself without the intake.
- B reviewing the finished plan; consults during the work.
- Board marks for a consult; a copy of the talk to the orchestrator; a separate consult log file.
- Consulting in basic mode.

## Tests

Unit tests (`oke/bin/test_*.py`, fake runtime):

- A job whose PM report is `waiting` `on: pm web` with web idle and an empty inbox: the first alert; with `(reminded)`: the second alert; web working: none; web gone: the revive alert; the report's seq not current: none; a name that is no PM: none.
- `pm revive` of a PM with no open job starts a fresh session (add the test if none covers it).
- `start_context` of a bound session lists other PMs' page indexes, capped.

Skill text is checked by an e2e on Sonnet with an isolated OKE_HOME: two PMs (`api` with a function, `app` calling it), a request that changes the function's return shape and the call site's display. The orchestrator asks the consult question, the intake has `consult: app`, the `api` PM asks `app` during the design review and the plan, `app` answers from its code, the plan has `## Consult`. A second run with `app` made to stay silent: one reminder, then the plan says no answer.
