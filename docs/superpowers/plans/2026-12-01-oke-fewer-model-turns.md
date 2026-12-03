# OKe Fewer Turns, One Pane, Firmer Reviews Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:**
- A job reaches done with fewer model responses: code writes the PM's routine bookkeeping, and a plan approval goes from the user's click to the PM without an orchestrator turn (Parts A, B).
- One pane per PM: workers and reviewers run as the PM's subagents for every job size (Part C).
- Reviews make code firmer, not only pass a gate: robustness findings, an Opus reviewer, rounds until no important finding is left (Part D).
- Fewer guards: the ones that only enforce process go (Part E).
- The user still faces only the orchestrator's pane.

**Order:** Part F (two bugs) → D → G → C → E → A → B. C removes the worker and reviewer panes, so E and A work on the smaller code.

**Why it matters:** every tool call and every relay is one model response. A one-line README job took about 4 minutes from intake to done in e2e 3 (2026-11-27, sonnet): intake→plan 35 s, plan→approval→work start 50 s, work+check 1 min 50 s, review 40 s, done report 13 s. No single step is slow; the count of responses is. Where a response takes long (the company's models), the count multiplies.

**Architecture:** Part A lives in the mod's PM tool hook (`oke/hooks/register.tsx`, the `role === 'pm' && e.tool === 'Agent'` block) and in `oke/bin/oke.py`. Part B adds an approval panel to the orchestrator's band (`ui.render` AbovePrompt) and an `oke` command that records the user's approval and delivers it to the PM.

**Tech Stack:** Python 3.6 stdlib only (RHEL8); mod in TSX; tests: `cd oke/bin && python -m unittest discover -p "test_*.py"` and `claude plugin test oke`.

## Global Constraints

- The user talks only to the orchestrator's pane: a new panel shows in that pane's band, nowhere else.
- A user-only decision (approval) is still taken only from the user: a button the user pressed counts as `oke answered` does today; no model may press it.
- Repo docs describe current behaviour only: update README, README.ko and the skills to match, no history.
- Every skill sentence that tells an agent to do what code now does is deleted in the same task.

## Measure (before Task 1 and after Task 4)

- [ ] Run one small job and one normal job end to end (e2e recipe in memory: herdr, every agent on claude_free). Record per step: intake, plan, approval, work start, check, review, done (file times in the job's folder, as above), and the count of model responses of the PM and of the orchestrator for that job (their transcripts).
- [ ] Keep the numbers in the PR description, not in the repo.

---

## Part A: code writes the PM's bookkeeping

### Task 1: List the PM's routine calls

**Files:** read `oke/skills/pm/SKILL.md`, `oke/skills/orchestrator/SKILL.md`; no code change.

- [ ] For a small job and a normal job, list every tool call the PM skill tells the PM to make between intake and its done report (each `$OKE ...`, each report it writes, each assignment it writes or bumps).
- [ ] Mark each one: **automate** (code knows everything it needs: the mod sees the call or the state already holds it), **merge** (two calls always made together become one command), **keep** (a judgement).
- [ ] Known candidates, to confirm:
  - the `waiting` report after every background Agent call (`on: <kind> subagent <id>`): the mod sees the call and its returned id;
  - `$OKE job rounds <job>` before each review subagent call: the mod can refuse the call past the limit with the question text, as it refuses a missing assignment today;
  - `seq` + 1 in the reviewer's assignment before each new round;
  - `$OKE job review <job>` before a reviewer pane round (the mod already does it for subagents).
- [ ] Output: the table, in the PR description.

### Task 2: The mod writes the `waiting` report

**Files:**
- Modify: `oke/hooks/register.tsx` (PM Agent hook, after `next(e)`)
- Modify: `oke/bin/oke.py` (a command the mod calls, e.g. `oke job waiting <job> --on "<kind> subagent <id>"`, writing the report exactly as the PM would)
- Modify: `oke/skills/pm/SKILL.md` (delete "write the job's report as `waiting` ... and end your turn" where code now does it; keep "end your turn")
- Test: `oke/bin/test_*.py`, `oke/hooks/register.test.tsx`

- [ ] Every PM Agent call names its job in a fixed form the mod can read (the reviewer's assignment path already does; planner prompts start `Plan job <job>`; give the work, research and explore prompts the same `Job <job>:` start). The mod refuses a PM Agent call with no job, with the form to use.
- [ ] After the call returns an agent id, the mod runs the new command; the kind comes from `subagent_type` and the prompt (planner, work, review, research, explore).
- [ ] Test: a PM Agent call for a review subagent leaves the job's report `waiting` with `on: review subagent <id>` and the right `seq`; a call without a job is refused.

### Task 3: Merge or automate the rest of Task 1's list

- [ ] One step per row marked automate or merge, each with its test and its skill sentence deleted.
- [ ] A refused review call past the round limit gives the PM the exact `question` to report (open findings, `asks: review_cap`).

## Part B: approval without an orchestrator turn

### Task 4: The approval panel

**Files:**
- Modify: `oke/hooks/register.tsx` (orchestrator band: a panel per job pending `plan`)
- Modify: `oke/bin/oke.py` (e.g. `oke job approve <job> --by-user`: records the user's answer as `oke answered` does, writes the PM's assignment `kind: answer` with `seq` + 1, and delivers the inbox line to the PM)
- Modify: `oke/skills/orchestrator/SKILL.md` (a plan approved from the panel needs nothing from the orchestrator; a plan still pending is asked with the popup as today)
- Test: `oke/bin/test_*.py`, `oke/hooks/register.test.tsx`

- [ ] The panel shows the plan's brief (what `job brief --json` gives the popup today) and buttons **Approve** and **Change** (and **Cancel** if cheap).
- [ ] Approve: the command above; the job leaves `$OKE pending`, so the orchestrator never asks it again; the orchestrator's next prompt carries one line saying the user approved it.
- [ ] Change: no code path; the user types the change in the chat and the orchestrator handles it as today.
- [ ] Open, check first: in the background runtime the PM gets mail only through the orchestrator's `SendMessage` (`{"deliver"}`). Find whether the mod can deliver it there; if not, the panel ships for herdr and Orca only, and the background runtime keeps the popup.
- [ ] Test: pressing Approve moves the job to approved, writes the PM's answer and removes the job from pending; a model's tool call cannot do the same (the command refuses without the mod's marker, as `answered` does).

---

## Part F: two bugs found while planning

### Task 5: Mail lost in the background runtime
- [ ] `watchPms` in `register.tsx` drops a `{"deliver": ...}` result, while `deliver()` in `oke.py` has already moved that mail to `read/`. Reproduce with a test (bg runtime, the mod-run wait takes a PM's mail), then deliver it (or leave the mail unread until it is delivered).

### Task 6: `oke answered` and the new `oke job approve` are the user's only
- [ ] The mod refuses both commands in any model's Bash or PowerShell call. The mod's own process runs (popup answered, panel button) still work. Test both sides.

## Part G: hand over a job and leave

### Task 7b: "Don't ask" in the request asks nothing more
- [ ] When `job triage` prints `auto_asked: true` (the user's words hold an explicit don't-ask phrase), the orchestrator runs `$OKE job auto <job>` at once: no confirm popup (the code already lets it through without one; the orchestrator skill line 14 and README line 41 still say a popup comes first).
- [ ] Such a job skips the interview: nobody is there to answer; the PM plans from the words as they are and writes what it assumed in the plan.
- [ ] Any other popup on the way to the PM (which PM, a new PM) takes its recommended option on such a job and says it in one line.
- [ ] `AUTO_ASKED` also matches `자동\s*승인` and `auto[- ]?approve`.
- [ ] README, README.ko and the orchestrator skill say it; tests for triage, the skill-free `job auto` path and the interview skip.

## Part D: reviews that make the code firmer

### Task 7: The reviewer
**Files:** `oke/skills/reviewer/SKILL.md`, `oke/skills/pm/SKILL.md`, `oke/bin/oke.py` (config default, verdict parsing), tests.
- [ ] Findings come in two kinds: `[important]` (must be fixed: wrong behaviour, a missed requirement, an untested risky branch, and now also robustness: an unhandled edge case or input, a failure path that loses or hides an error, a missing test for new logic) and `[suggest]` (a cheap improvement). `[pre-existing]` stays. Style is still no finding.
- [ ] The reviewer judges the change beyond the plan's acceptance criteria: the criteria are graded as now, then the code is read for the robustness list above.
- [ ] `models.reviewer` defaults to `opus`; a PM may not lower it (the per-header `model:` for reviewers goes).
- [ ] The PM sends `[important]` findings to the worker, and `[suggest]` ones with "fix when small, else say why not". Rounds go on until a round has no `[important]` finding. `max_review_rounds` default goes from 3 to 5; "a finding that came back is a question at once" stays.
- [ ] Tests: verdict parsing with `[suggest]` (a `pass` may carry them), the default model, the new limit.

## Part C: one pane per PM

### Task 8: Workers and reviewers as subagents for every size
**Files:** `oke/skills/pm/SKILL.md`, `oke/skills/worker/SKILL.md`, `oke/hooks/register.tsx`, `oke/bin/oke.py`, `oke/agents/`, README.md, README.ko.md, tests.
- [ ] Every job works with a work subagent (a plain subagent, not a fork: its prompt is the intake's `## User's words`, plan.md and the wiki snapshot the mod adds) and reviews with an `oke:reviewer` subagent. `spawn` of the worker and reviewer roles goes, with the size rules that chose panes (`P-spawn-size`), and the board shows the job's subagents in its card.
- [ ] Permissions per subagent: the mod knows which subagent a tool call comes from (check what the tool-call event carries; if it carries nothing, the PM's call records the subagent id with its type). A reviewer subagent gets the reviewer pane's rules (read-only git, the Check command, writes only its own folder); a work subagent gets the worker's.
- [ ] The work subagent follows the worker skill as the pane did (an `oke:worker` agent definition carrying it, or the skill named in its prompt): it opens the wiki pages whose `when:` fits and answers with the `## wiki` lines (read, ok or wrong), so OKe's page upkeep keeps working.
- [ ] Mid-work: a work subagent that finds the plan wrong stops and answers with what it found; the PM decides.
- [ ] Recovery: the state records each job's live subagent ids. A PM restarted after a crash continues a job whose subagent is gone with a new subagent, given the changes the last answer named and the job's diff.
- [ ] Delete the code only the panes used (worker/reviewer pane spawn, their waits and inbox typing, the worker launch deny rules, the reviewer pane deny list once Task 8's per-subagent rules cover it) and their tests.

## Part E: fewer guards

### Task 9: Delete the process-only guards
The inventory (107 guards: 37 that keep the user's work safe, all kept; 54 against undoable mistakes or stalls; 16 process only) is in the planning notes. Delete, each with its tests and skill text:
- [ ] Stuck and waiting-on checks (`stuck_wait`, `stuck_reason`, `stuck.json`, `WAIT_FORMS`); the no-report, silent and overdue nudges stay.
- [ ] The read-only git allow-list for a PM's read-only subagents (`readOnlyGitDenied` and helpers); those subagents get the stash / whole-tree / commit denies instead.
- [ ] The held-back done report without a review (`unreviewed_done`, `review_told`, the 15-minute grace); `job phase done` still refuses without a passing review.
- [ ] `reviewerDenied` and `workerDenied` where Task 8 replaced them; the worker jobs-folder deny.
- [ ] PM report-file guards (`misplacedReport`, `reportSeqDenied`, `ownAssignment`, `answerPlan`).
- [ ] The four `cmd_send` kind/phase checks become one `{phase: allowed kinds}` table.
- [ ] Phase message-only branches fold into `PHASE_FROM`; `plan_too_big` and the `job plan` action go.
- [ ] The inline-script write check (`scriptWrites`).
- [ ] Process gates: the interview gate, "size only grows", the three wiki-write rules, the question length and language checks, `WAKEUP_DENIED`.
- [ ] Simplify, not delete, the review fingerprint (`tree_fingerprint`, `review_block`): one plain comparison of the job's files at the passing review and at done.

## Review Focus

- No path lets a model approve a plan: only the panel's button (the user) or the popup's answer.
- A job approved from the panel is never asked again by the orchestrator (pending empties at once).
- The `waiting` report the mod writes is the same text and `seq` the PM wrote before: `oke wait` and the stuck checks read it unchanged.
- Docs and skills say only what happens now.
- No guard that keeps the user's work safe (lost edits, a wrong commit or merge, a decision without the user) is deleted.
- A reviewer subagent cannot write outside its folder or run a non-read git command (Task 8's rules, tested).
- A `[suggest]`-only review ends the rounds; an `[important]` one never does.
