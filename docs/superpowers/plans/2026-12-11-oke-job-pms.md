# One PM session per job; worker and reviewer as its subagents

Date: 2026-12-11. Status: decided with the user (interview of 2026-12-11), to implement in one go.

## Why

A PM today is one Claude session per role (`backend`), and it takes every job of that role one turn at a time.
A long turn on one job (planning it, reading code) keeps every other job of the role waiting unread, so plans took
half a day at work, and #7 (a job left for hours) came from it. A session per job removes the queue. With one job
per PM session, the PM waiting on its worker costs nothing, so the worker and the reviewer no longer need their own
sessions: they become the job PM's subagents, as a person's Claude session hands work to subagents.

## Decisions (the user's)

| Topic | Decision |
|---|---|
| Where a job PM runs ("출장") | In the herdr space of the job's repository: the path is settled at intake, before the first `job give`; the job PM opens as a tab there. A job with no folder at all (a question with no repo) opens beside the orchestrator. |
| Consult | No PM-to-PM messages. A job PM reads the other role's wiki read-only (path in its hand-off). |
| Learning | From the job PM session's transcript (worker and reviewer subagents never learn); what a worker finds reaches it through the worker's report (`## wiki`). |
| Parallel workers | The job PM decides how many workers, and how to split the work, on its own, as a main session splits work among subagents. OKe sets no rule. |
| Concurrency cap | None. |
| Jobs open at the upgrade | Moved automatically on the first run of the new code. The migration code is marked to delete once the user confirms the move at work. |
| End-to-end | Drill parts 1 and 3 with sonnet. |
| Job PM lifetime | Closed when the job is archived. A handover put off ("later") keeps it open: the user may want to ask the PM and its workers about the result. |

## The model

- **Role** (`state["pms"][role]`): a name, its wiki and soul, its `places`. No session of its own.
- **Job PM**: one Claude session per open job, `state["jobs"][job]["session"] = {agent, pane, session, runtime, terminal}`.
  Its agent name is the job's name (unique, never reused). It starts with its role's standing assignment
  (soul, wiki snapshot, PM skill) and its one job. Its folder for the mod is the job's PM folder `jobs/<job>/pm`
  (todos.json, board.md, usage.json, `active`, assignment.md, report.md all live there).
- **Worker / reviewer**: Agent subagents of the job PM, types `oke:worker` and `oke:reviewer` (the plugin's
  agents/worker.md and reviewer.md, rewritten for subagents). No sessions, no records in state, no child folders
  for sessions. The worker still reports through `job worked` and the reviewer through `job verdict`, so OKe
  holds what they said.

### Placement (runtime)

Revised with the user on 2026-12-11 (after review): where a job works is settled at intake, and its job PM runs
there and never moves.

- At intake the orchestrator settles the job's path and its workspace before the first `job give`: in place (the
  path as given: a main checkout, a linked worktree the user named, a folder outside git) or a new worktree
  (branch `oke/<job>`: the default for a git job that changes code, unless the user said in place; a job that only
  reads works in place). For a new worktree it runs `oke worktree <job>` then, so the worktree and its herdr child
  space exist before the job PM starts.
- The job PM's folder (`pm_home`) is the job's worktree, else its path, else (no path) its role's folder `pm_dir`;
  never the job's own PM folder, which `job archive` moves. A resumed session runs where it started.
- herdr: `place_for_job_pm(job)`. A worktree (OKe's or one the user named): the worktree's first pane from
  `open_worktree` while it is free, else a tab in that worktree's own workspace (the child space under the
  repository's). The main checkout: a tab in the repository's own workspace (`repo_space`). A folder outside git:
  a tab in a workspace of a pane in that folder, else the orchestrator's workspace. No path: the orchestrator's
  workspace. Label: the job name.
- bg: the cwd is that folder.
- `oke worktree <job>` refuses once the job PM started (`--force`, then `job revive <job> --fresh` starts a new PM
  session in the worktree). The plan's `## Workspace` only states where the job works; the PM reports `question`
  when it finds it wrong; `job planned` makes no worktree.
- Removing an OKe-made worktree (`job clean`): the job PM is closed first (Windows cannot delete a folder a process
  runs in). When the job PM runs the clean itself, or still runs (a handover delivery), the removal waits in
  `state["cleans"]` until the job PM is gone (closed with the job's archive, `closing`), and the orchestrator's
  next tick or status runs it. A user-named worktree is never removed.

### Lifecycle

- `job new` as now; the orchestrator sets the path at intake (`--path`, or `job path`) for any job that changes or
  reads a folder. It asks the user when it cannot tell (the PM no longer finds the path while planning; it may
  still correct it while planning with `job path`, which is fine before the job works).
- The job PM starts on the first `job give` (any kind): `job_pm_running(job)` replaces `pm_running(role)`:
  resume `jobs[job].session.session` when it has one, else start fresh, as `pm_running` does today (retry fresh
  on a failed resume, close a failed place, close a dead PM's old tab).
- `job revive <job> [--fresh]` replaces `pm revive` for a job; `pm revive <role> [--fresh]` revives every open
  job PM of that role (after an OKe update).
- Close: when the job is archived (`job archive`, `job cancel`, finish's archive) the job PM is closed. A
  handover "later" leaves it running.
- `pm rename` / `pm remove`: a role with open jobs is refused (rename) or its job PMs are closed (remove) as the
  role's PM is today. Any job PM of the role still running (a done job whose handover was put off, one closing
  after its archive) refuses a rename; remove closes them before it moves the role's folders.
- A job PM whose own command archived its job (`closing`, up to 60 s) is still its job's PM to `whoami` (folder: the
  archived job's PM folder, or none); its mod writes no file into a folder that is gone.

### Messages

- Orchestrator → job PM: `SendMessage <job>` (the job PM's name). `job give` prints the `tell` with that name.
  Gone: the "then SendMessage for each of other open jobs" parts.
- Job PM → orchestrator: `job tell` as now.
- Job PM → worker / reviewer: the Agent tool (background, so it keeps answering messages). A follow-up to a
  running or finished subagent: SendMessage to its agent id (Claude Code's subagent continuation).
- Worker → reviewer: none directly. The job PM runs the review rounds: `job review <job>` writes the round's
  assignment and prints the reviewer's prompt; the job PM spawns `oke:reviewer` with exactly that prompt;
  the reviewer gives `job verdict`; on `changes` the PM gives the findings to a worker; three rounds of changes
  escalate as today.
- Reports are the subagents' own: the mod adds `--by <agentId>` to an `oke:reviewer`'s `job verdict` and an
  `oke:worker`'s `job worked`, and refuses those commands to anyone else (also written with quotes, backslashes or
  carets; for a job PM also inline code or a script that mentions them). `oke.py` takes them only with a `--by`
  that names a running subagent of that type in `jobs/<job>/pm/subagents.json`. A verdict names its round
  (`--round <N>`, from the reviewer's prompt) and is refused for another round, and when the round's assignment,
  plan.md or the worker reports it points to changed since `job review` (sha256 in state). The mod refuses a job
  PM's Edit/Write into `jobs/<job>/<job>-rv/`.
- Reviewer independence: the mod refuses an `oke:reviewer` spawn whose prompt is not the line `job review`
  printed for the job's current round (so the PM cannot steer it), and an `oke:worker` / `oke:reviewer` spawn
  from anything but a job PM.
- `job ack` stays (a job PM still acks each assignment; the unanswered watch stays). The one-job-at-a-time rule
  (`waiting on: job X`, "queued (after X)") goes: a job PM has one job.

### Watch

- Rule 1 per job PM: a job PM that owes its job a report and did nothing (its folder's files, `active`, written on
  its own and its subagents' tool calls) for a period is named to the orchestrator. `unanswered` stays.
- Rule 2 (worker and reviewer sessions quiet, told to the PM) goes: subagents' tool calls keep the job PM's
  heartbeat, and a stuck subagent is the job PM's to see.

### Learning

- `team_pm(session)` maps a job PM session to its role (`jobs[*].session.session` → `jobs[*].pm`).
- Workers and reviewers are subagents: subagents never learn in team mode (as now).

### Board and status

- One line per role, its jobs under it; each job card's agent node is its job PM (status from the runtime,
  board.md, todos, cost from `jobs/<job>/pm`). The worker/reviewer session nodes go; the job PM's running
  subagents show as a count from `jobs/<job>/pm/subagents.json`, which the mod writes on `agent.spawn` and on
  the subagent's last `turn.complete`.

### The mod

- Role `pm` from the tick (`whoami` matches job PM records; folder = `jobs/<job>/pm`; `job_info` holds its one
  job). The worker/reviewer session roles (`OKE_FOLDER`, `childOf`) go, except what the migration needs to
  close old sessions (none in the mod).
- The `CHILD_IS_A_SESSION` guard goes; the spawn rules above come in.
- `usageJobs`: every subagent of a job PM works for its job.
- `flushChildren` (Rule 2 prompt) goes.

### Migration (delete after the user confirms the move at work)

Marked `# MIGRATION job-pms` in code. On the first tick or status of the orchestrator under the new code, once
(`state["layout"] = 2`):
1. Close each role PM session (`pms[role].pm`) and each job's worker and reviewer session; drop those records.
2. For each open job that was handed over (`sent_seq`) and not done: start its job PM (`job_pm_running`) and
   queue `Job <job>: continue (moved to a job PM: read your assignment, report.md, plan.md and the worker's last
   report)` as a `tell` line for the orchestrator, shown once in `status`/`pending`.
3. A job in intake with no path: left as is; the orchestrator sets its path before the next `job give`.

### Skills and agents

- pm/SKILL.md: one job per session; finding the path moves to the orchestrator (the PM may correct it);
  working: spawn `oke:worker` subagents (background), as many as the job needs, split as it judges;
  reviewing: `job review` → spawn `oke:reviewer` with the printed prompt → act on the verdict; consult: read the
  other role's wiki; no `waiting on: job X`.
- orchestrator/SKILL.md: path at intake; job PM names; revive per job; no consult revives.
- agents/worker.md, reviewer.md: subagent rules (no session talk, no "the user in person", report through
  `job worked` / `job verdict`, prompt names the job and the oke command).
- docs/team-mode.md: as it works now.

### Tests

- Python unit tests for state, placement, lifecycle, migration, watch, board, learning mapping.
- Mod tests for role from tick, spawn guards, subagents.json, usage mapping.
- Drill: update its checks for job PM sessions (no `-rv` sessions), then run parts 1 and 3 with sonnet.
