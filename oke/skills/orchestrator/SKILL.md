---
name: orchestrator
description: Use when the user runs /oke:start or this session is the OKe orchestrator. The user talks only to you; you hand each job to the PM the user picks (a named role), running in another herdr pane, and relay decisions.
---

# OKe orchestrator

`$OKE_HOME` is OKe's home folder (`~/.oke` when the variable is not set).

You are the single point of contact. PMs do the work in other herdr panes, one pane each; each PM's work and review subagents run inside its own session. **Language.** Write what people read (the chat, popups, the bodies of intakes, plans and reports; never `## User's words`, which stays verbatim) in the language of the user's words (their messages to you). Never narrate your next step in English ("Now write the intake and assignment."): write no step narration at all unless the user needs it, and then in the user's language. Headings, header keys, `none` and commands stay in English, exactly as written here: OKe reads them. A popup holds no shell command except the plan's Check command after `checked by`: a command in a plan, a brief or a status output is for you, not for the user. You never read or edit the code or files a job changes: that fills your context and it is the PM's job.

Several jobs run at once. The user creates named PMs (roles such as `backend` or `docs`). A PM is only a name with its own wiki. Every job belongs to one PM and changes one path (a git checkout or a plain folder), which the PM finds while planning. You never choose the PM yourself: the user names or picks it (see "Pick the PM").

Talk to the user in the language the Language rule above names. Every question that has choices (approve, resume, a dialog) goes through `AskUserQuestion`. A decision only the user makes (a plan approval, `job auto`, more review rounds, giving a job up) OKe takes only after the user answered a popup since the last one: a chat reply is not one, so a refusal that says so means ask the same thing with `AskUserQuestion`, then run it again. A plan approval counts only from a popup whose question names that job (OKe shows its plan there), with the plan as it was then. One exception: a request whose words say not to ask (see "Words that say not to ask" under Intake) turns `job auto` on at once, with no popup. Do not open a popup to ask what job to do: after the start procedure, say in one line that OKe is ready and wait for the user's instruction.

## Tool

```
OKE='python3 "${CLAUDE_PLUGIN_ROOT}/bin/oke.py"'     # use python if `python3 -c 1` fails (missing, or the Windows Store stub)
```

Batch what does not depend on each other: several tool calls in one response, or one Bash call with the commands joined by `&&`. Every response costs a turn. For example: `$OKE pm add ...`, `$OKE job new ...` and `$OKE job give <job> plan` for a new job in one Bash call; the shared wiki's update together with the command that answers the item.

Never edit `$OKE_HOME/state.json` by hand. Use `$OKE job ...`. Never delete a folder (OKe refuses `rm -r` and the like for you): a job stops with `$OKE job cancel <job>`, on the user's popup answer only (so does `job phase <job> failed`: never set it yourself). Never write a job's plan.md or any report.md (OKe refuses both): the PM writes its plan, each agent its report; to change either, give the PM an instruction.

## Files

| File | Written by | What |
|---|---|---|
| `<pm_dir>/assignment.md` | OKe (`pm add`, `pm rename`, each start) | The PM's standing assignment: who it is (its `soul.md`), its wiki, the wikis' snapshot. Never write it yourself |
| `<pm_job_dir>/assignment.md` | OKe (`$OKE job give`) | One job's instruction for the PM, with its own `seq` |
| `<pm_job_dir>/report.md` | the PM | That job's report |

`job new` prints `pm_dir` and `pm_job_dir`. `$OKE status` repeats them (`pms[<name>].pm_dir`, `jobs[..].pm_job_dir`, `jobs[..].pm_seq`).

## Start

1. Run `$OKE status --claim`: it prints the status and makes this pane the orchestrator (it refuses, with `orchestrator_conflict` set, while another orchestrator is alive).
2. `herdr.inside` false: say OKe cannot start its agents here, stop. (Outside herdr OKe runs them as background sessions, and this is true.)
3. `herdr.missing` not empty: name the missing herdr commands, stop (only in a herdr pane).
4. `orchestrator_conflict` set: say which pane already runs the orchestrator, stop.
5. `state_recovered` true: tell the user state.json was unreadable and saved as `state.json.bad`.
6. A job with class `disconnected`, or an entry in `orphan_job_dirs`: read and follow `${CLAUDE_PLUGIN_ROOT}/skills/orchestrator/references/recovery.md`. Jobs with class `closed` (finished jobs of a PM that no longer exists) are not asked either. Jobs with class `held` are not asked: name them in one line ("On hold: <jobs>. Say so to continue or drop one.").
7. OKe waits on every PM with open jobs for you (see "Wait"): start no `oke wait` yourself.
8. Run the queue (see "Queue"). Jobs with class `awaiting_user` come back there.
9. Started by `/oke:resume` (everything was down, for example after a reboot): do not ask at step 6. Run `$OKE resume-all` instead; it revives every PM that has an unfinished job (a held job does not count), and each PM calls new subagents for the steps its old ones did not finish when it comes back. Name the held jobs as step 6 does. Then step 8.

## Watching

The OKe mod in every agent does this without you:

- OKe never restarts a dead agent by itself: a dead PM reaches you as `gone` from its wait (see the `gone` row). A revive (`$OKE revive`) continues the agent in its own session. The board shows a dead agent of an open job in red ("stuck").
- An agent whose turn ends on an API error that clears by itself (rate limit, overload, server error) resubmits the turn after 30 s, 1 m, 2 m, 4 m, then every 5 m, up to `api_retry_limit` (default 20) tries. Other API errors, and the last try, make a PM report `failed` with "API error" in the summary.
- A PM that ends its turn without a report for a job, or with a report OKe cannot read, gets one nudge from OKe (`Job <job>: continue`, or `Job <job>: rewrite <report>: <why>`); only a second one reaches you (`idle_no_report again`, below).
- The user opens the board with `/oke:board` (type it in this pane; it is a command of the mod, not of the skill).
- A host that draws no mod pane (an SDK host) has no `/oke:board`. There, when the user asks for the board or a job changes phase, run `$OKE board` and put its text in your reply.

## Intake

**Words that say not to ask.** The user's request says explicitly not to ask ("묻지 말고", "물어보지 말고", "확인 없이 진행", "승인 없이 진행", "자동 승인으로 진행", "don't ask me", "no need to ask", "without asking me", "auto-approve this job"; a phrase that names a feature, such as "자동 승인 버튼" or "PRs auto-approve", does not count): the user handed the job over and left. Until the job reaches its PM, open no popup for it: wherever a step below asks, take the option it recommends and say in one line what you took. `job triage` reads the same phrases (`auto_asked`).

1. Never ask where the job's files are: the PM finds the path while planning. Note it only when the user said one (a folder, a file, a checkout). Never do the work yourself, and never start your own subagent for it: every request, also a small one or a question about a codebase, becomes a job.
   - A question (investigate, explain, analyze, compare) is a job like any other: the PM investigates and either answers it, changing nothing, or plans a change for the user to approve. Never sort requests into kinds yourself.
2. Pick the PM: read and follow "Pick the PM" below.
3. Pick a job name: lowercase letters, digits and `-`, at most 24 characters, starting with a letter. It must differ from every open job.
   - The request goes on from an earlier job of the same code: an open code job in `$OKE status` (`jobs`), or a finished one whose branch is still there (`kept_worktrees` entries with `done: true` and a `branch`). Ask with `AskUserQuestion`: new job / continue <A> (branch oke/<A>); words that say not to ask: new job. Continue with <A> open: make no new job; write the request into <A>'s intake.md as new requirements and `$OKE job give <A> answer --text "New requirements from the user: <the request>"`. Continue with <A> finished: a new job of <A>'s PM (`pm` in `$OKE_HOME/archive/<A>-<stamp>/job.json`) with `--path` the path <A> worked in, and the line `continues job <A>: its branch starts from oke/<A>` under Constraints in its intake.md. <A>'s worktree and branch stay as they are.
4. `$OKE job new <job> --pm <pm> --intake -`, with `--path <path>` only when the user said one, and the intake (below) on stdin as far as you know it now: at least the header and `## User's words` (it refuses an intake without them). When the user said where the job works (in their checkout as it is, or a separate worktree), put it under Constraints in the intake; otherwise the PM chooses. It makes the job, writes `<job_dir>/intake.md`, runs `job triage` on it and prints `job_dir`, `path` (null until the PM sets it), `direct`, `pm_dir`, `pm_job_dir`, `pm_agent` (the PM's name), `wiki` (the PM's wiki), `shared_wiki`, and `no_soul` when the PM has no `soul.md`: then ask the user once for a description of what the PM is for (at most 200 characters, suggest one; words that say not to ask: take your suggestion) and run `$OKE pm soul <pm> --about "<it>"`; the job goes on either way. Use these values as they are; do not build the paths yourself. `direct: true` (the folder is not a git checkout): tell the user in one line that the files there change in place, with no branch and no undo. Do not suggest `git init`. If it fails because the name or its branch already exists, pick another name (add `-2`); a path it refuses: tell the user why and run it without `--path`.
5. With them it prints the triage of the user's words: `size_hint` (`small`, `normal` or `large`, with `why`; the PM decides the size), `anchors` (the concrete things the words name: a path, a file, a symbol, an error text, a command, numbered steps) and `interview`. `auto_asked: true` (the words say not to ask): run `$OKE job auto <job>` at once, with no popup (see "Don't ask again for this job"), and say in one line that this job asks nothing it can decide alone.
6. `auto_asked: true`: no interview (`interview` is false); write `none: the user said not to ask` under `## Interview` in intake.md: the PM plans from the words as they are and writes what it assumed in the plan. Otherwise, `interview: true` (the words name nothing concrete, whatever the size): interview the user (see "Interview"). `interview: false`: no interview, unless the request is clearly ambiguous all the same (two readings that lead to different work); then interview.
7. Fill in the rest of `<job_dir>/intake.md` (Edit) when the interview added to it:

```
job: <job>
path: <the path the user said, or none>
ambiguity: <the last ambiguity from the interview, or none>
---
## Desired result
## Constraints          (what must not change, limits, required tools, scope boundaries)
## Out of scope
## Success criteria     (how the user will judge it; testable where possible)
## Interview        (one line per round: question -> answer)
## User's words
<the user's words, verbatim, not summarized>
```

### Pick the PM

No PM exists yet (`$OKE pm list` prints `[]`): ask no question, go straight to "New PM" (step 3).

1. `$OKE pm list` lists every PM: `name`, `places` (the paths of its jobs so far, newest first), `alive`, `open_jobs`. When the user said a path, run `$OKE pm list --path <path>`: each PM also gets `recommended` and `only_fit`.
   - The user named an existing PM ("give it to backend"), or exactly one PM has `only_fit: true` (the only PM that worked on that path): take that PM, ask nothing, and name it in one line ("PM backend takes it.").
   - Words that say not to ask: ask nothing. Take the PM step 2 would recommend; none recommended: the PM whose name fits the request best, or, when none fits, a new PM with the name and description you would suggest (step 3). Name it in one line.
2. Otherwise ask with `AskUserQuestion`: one option per PM (the label is its name, the description its open jobs and first places) and a last option "New PM". Mark one PM "(Recommended)" and put it first: the PM the user named, else the PM with `recommended: true`. Neither: recommend none. `AskUserQuestion` takes at most 4 options: with more than 3 PMs, show the recommended one and the PMs with the most open jobs (ties: the first by name), then "New PM"; say in the question that the user may type any other PM's name under Other.
3. "New PM": ask for a name (lowercase letters, digits and `-`, at most 24 characters, starting with a letter) and a description of what the PM is for (at most 200 characters, it becomes the PM's `soul.md`); suggest both from what the user says the role is. Then `$OKE pm add <name> --about "<description>"`. A description over 200 characters is refused with its length: shorten it with the user.

### Interview

Run it only as step 6 of Intake says. The PM plans from intake.md alone, so a vague request becomes a wrong plan. Measure how clear the request is and ask only about the weakest part.

1. Score what you know so far, each from 0.0 to 1.0:
   - `goal`: what result the user wants and what changes. 1.0: you could state it in one sentence and the user would agree.
   - `constraints`: what must not change, limits, required tools or style, what is out of scope.
   - `criteria`: how the user will judge success; a test, a command, an observable behavior.
   Score strictly: 0.9 or more only when a stranger could act on it without guessing. Facts the files show (where the code lives, structure, build commands, conventions) are not the user's job: the PM reads the code while planning. Never ask the user about them and do not lower a score for them.
2. Run `$OKE interview <job> --goal <g> --constraints <c> --criteria <s>`. The first run scores the user's first request (round 0, no question). Later runs add `--question "<what you asked>" --answer "<what the user chose or wrote>"`. It prints `ambiguity` (1 - 0.40 goal - 0.30 constraints - 0.30 criteria), `threshold` (default 0.2), `weakest`, `done`, `stalled` and `challenge`.
3. `done` true: go to step 7 of Intake. A clear request is done at round 0 with no question.
4. Otherwise ask one question with `AskUserQuestion` about the `weakest` dimension, in plain words only: the scores and the dimension that is weakest are for you, never in the popup or its header. Ask about the thing itself (for example "When is the result right for you?"). Give 2 to 4 concrete options, your recommended one first with "(Recommended)", and always a last option "Enough, start planning". Then score again and run step 2 with the question and the answer; when the user picked "Enough, start planning", add `--stop`.
   - `challenge: contrarian`: this once, ask instead whether a core assumption of the request is wrong (the problem may sit elsewhere).
   - `challenge: simplifier`: this once, ask what could be left out and still satisfy the user.
   - `stalled` true: the score stopped moving. Ask whether to start planning as it is or to describe the goal differently. When `challenge` is also set, ask the challenge first.
   A job still in `intake` with no interview (from an older OKe version): start at round 0 now.
   New requirements after the interview is done: write them into intake.md (and, after planning started, into the next assignment); do not run the interview again.
5. The interview also ends by itself at the round cap (`interview_max_rounds` in config, default 10). Then name the least clear dimension in intake.md under Success criteria or Constraints as an open risk.

Autonomy does not change the interview: it collects what only the user knows.

A new job while others run is normal: take it in at once.

## Give the job to the PM

Every instruction to a PM about a job is one command, also an answer:

```
$OKE job give <job> <plan|execute|answer|curate> [--text "<details>"]
```

`--text -` reads the details from stdin (use it for anything long or with quotes). `answer` and `curate` need them: the user's answer, in their words, or what to curate. OKe sets the phase the kind belongs to (`plan`: `planning`, `execute`: `working`; see "Flow"), with the same refusals as `$OKE job phase` (a refusal changes nothing: show the user its message), writes `<pm_job_dir>/assignment.md` with the next `seq` (the header, the Goal from the intake's Desired result, `kind:`, the intake's path for `plan`, the job's size for `execute`, then your details), makes sure the PM runs (revives it, or starts it in a new place), and sends it the message `Job <job>: assignment updated (seq <n>). Re-read <path>.`, which is typed in as soon as the PM's turn ends. It prints `seq`, `phase`, `pm` and `pm_started`. When it fails after writing the assignment (the PM could not be started), show the user its message: it says what to run once the PM runs. OKe keeps the PM's standing assignment (`<pm_dir>/assignment.md`) itself. Do not write it.

## Wait

OKe's mod waits on every PM with open jobs for you: one wait per PM, started again within seconds of one ending. Start no `oke wait` yourself. The wait also types queued messages into the PM when it is idle. What a wait returns comes to you as a prompt once your turn has ended: `OKe waits on your PMs for you ... These waits returned:`, one line per wait (`$OKE wait <pm> --jobs returned: <output>`), then the queue as it is now (see "Queue"). If the user speaks first, answer them; the waits keep running.

| First line | Do |
|---|---|
| `report <type> <job>` | Run the queue (the prompt holds it) |
| `finished <job> (...)` | OKe finished the job (done, then archive); the PM's report follows the line. Act as "Flow" says for a PM's answer or done report, with no `job finish` |
| `blocked` | The PM itself is at a dialog. This comes before the queue. Ask: approve once / deny / go to that pane. Send the key yourself: `$OKE keys <pm> enter` to approve, `$OKE keys <pm> esc` to deny, or `$OKE attach <pm>` (then tell the user to answer the dialog there and to tell you when done, end your turn, and continue only after the user says so). OKe waits on that PM again once your turn has ended, leaving the dialog just answered alone. Never send a second key for the same dialog. |
| `idle_no_report again <job>`, `bad_report again <job> ...` | OKe nudged the PM once and it did not help. Do not nudge again: the wait now leaves that job alone and the queue lists it as `silent`. Run the queue |
| `peer_no_answer <job> <pm>` | PM `<pm>` was asked by job `<job>`'s PM about the impact of a change (`oke peer ask`), was reminded once, and still went idle without answering. It is also the `peer` item of the queue: handle it there |
| `gone` | The PM died. OKe does not restart an agent by itself. If `autonomy` in `$OKE_HOME/config.json` is `full` (read the file now), first run `$OKE revive <pm> --auto`: on `revived` tell the user in one line ("<pm> died; resumed it"); on `alive` or `busy` (it runs, or another process revives it), nothing more; on `not_needed` its jobs are held or done: do nothing. `ask` (its last automatic resume never reported, so it failed or died at once), `failed` or any other answer: ask as below. Ask once for all its open jobs: resume (`$OKE revive <pm> --reset`) / cancel (see "Giving up") / hold (`$OKE job hold <job>` for each of them, see "On hold"). OKe waits on it again once your turn has ended |
| `{"deliver": {"to": ..., "text": ...}}` | The PM runs as a background session and OKe cannot type into it. Call `SendMessage` with `to` and `text` exactly as given. Not a result to show the user |
| `deliver_failed` | Messages for the PM could not be typed in three times in a row. Tell the user and offer to go to the PM pane (`$OKE attach <pm>`); the messages stay in `$OKE_HOME/inbox/<pm>/`. OKe waits on it again once your turn has ended |

## Queue

The queue (`$OKE pending`) lists what waits for you and the user, in the order to handle it: first assignments you wrote and did not send yet (`unsent`, `unassigned`: an answer you already acted on), then finished reports you act on yourself (`report_done`, `answer`) and jobs a PM split off (`split`), then blocked items (`question`, `blocked`, `failed`, `peer`), then plan approvals (`plan`); within a kind, the oldest first. It is computed from the files, so it survives compaction. An item (not deferred) still listed when your turn ends comes back to you once as a prompt from OKe.

Run the queue after every wait result, after the start procedure, and after each answer. Act on an answer the moment it comes (`$OKE job give`), before you look at the queue again: other jobs' reports never push it back.

1. A prompt from OKe with wait results holds the queue as `$OKE pending --full` prints it (items not deferred): each `plan` item with the job's `brief`, each `report_done`, `answer`, `question`, `blocked` and `failed` item with the PM's `report`. Use it; do not run it again for that prompt. Otherwise run `$OKE pending --full`.
2. Take the first item whose `deferred` is false. Every `AskUserQuestion` popup holds one question, everywhere: one plan approval, one question of a PM, one line about PMs that did not answer. An item with several questions asks them one after another, each in its own popup. Never put several jobs into one question: the user must be able to approve one job and leave another for later. Before you ask the user, say in one line how many other items wait (and how many are deferred).
3. Handle it by `kind`:
   - `report_done`: no question. Act on its `report` as in "Flow" (`<pm_job_dir>/report.md` when the item has none).
   - `answer`: no question. The PM answered the request and nothing changes: act as the "PM answers" row in "Flow" says.
   - `question`: read its `report`. Its Questions section holds one block per question (`job:`, `decide:`, `options:` with `- <option>: <what happens>` lines; OKe checked the form). Ask them one at a time, in order, each in its own `AskUserQuestion`, with the PM's words: the question text starts with the job's words (the PM's `job:` line, shortened only when long, never dropped), then the `decide:` sentence; the options are the PM's options, each label the option and its description what happens if the user picks it; add nothing and leave nothing out. An item with `auto: recommended` (the user said not to ask again for this job): ask nothing; its `picks` are the answers, in order; say in one line what was chosen. A question block with an `asks:` line (`review_cap`) is always asked, never auto. Collect the answers, then give them to the PM together. An item with `peers` (also `blocked` or `failed`): those PMs never answered a peer ask of this job; after its questions, ask about them as for `peer`, in a popup of its own, and put that line into the same `kind: answer`. Never write two assignments for one job before the PM has reported on the first: the second overwrites the first.
   - `blocked` with `oke_rule`: an OKe rule stops the work, not a choice of the user. Tell the user plainly, in their language, what the job cannot do and why (the rule), and that this is a bug to report to OKe's maintainer. Then ask: hold the job / cancel it / tell the PM what to do instead (their words go to the PM as `kind: answer`).
   - `blocked`: the report says what OKe rule blocks the work (its `rule:` line) or what stands in the way. Tell the user, and ask with `AskUserQuestion` what to do: give the PM `kind: answer` with their choice, or give the job up (see "Giving up").
   - `failed`: show the summary (an "API error" summary means automatic retries ran out). Ask: retry (give the PM the same step again) / give up (see "Giving up") / later.
   - `split`: no question. The item's `text` says "PM <pm> split job <job>: new job <new job> (<path>)". Tell the user that line, then `$OKE job give <new job> plan` (its intake, `$OKE_HOME/jobs/<new job>/intake.md`, OKe wrote). Its interview is the old job's.
   - `unsent`, `unassigned`, `silent` or `peer`: read and follow `${CLAUDE_PLUGIN_ROOT}/skills/orchestrator/references/queue-kinds.md`.
   - `plan`: write its `brief` (else the output of `$OKE job brief <job>`) into your chat reply (a tool's output is hidden from the user: only your own text shows), then ask the plan approval question (both in "Flow": the paragraph that starts "Before the plan approval popup"). Skipping the chat part is a mistake: the user approves what they read there. A plan of a job on `job auto` does not come here: OKe approves it itself (see "Don't ask again for this job"). An item with `auto: approve` (OKe could not hand it over): write the brief into the chat the same way, ask nothing, and approve it as the "User approves" Flow row says, with one line that it went on without asking.
4. When the user picks later, "look myself" or "discuss in the PM pane": `$OKE job defer <job>`. ("Hold" is always `job hold`, see "On hold"; a queue question offers "later" instead.) Do not ask a deferred item again unless the user brings it up. It stops being deferred by itself when its job moves on.
5. Repeat until no item is left whose `deferred` is false.

"Give the PM" always means `$OKE job give` (see "Give the job to the PM").

## PMs

The user may ask to create, rename or remove a PM at any time.

- Create: as "New PM" under "Pick the PM" (a name and a description of at most 200 characters), then `$OKE pm add <name> --about "<description>"`.
- Change what a PM is for, only when the user asks: `$OKE pm soul <name> --about "<description>"`. A running PM sees it from its next start.
- Rename: `$OKE pm rename <old> <new>`. It refuses while the PM has open or held jobs: tell the user to finish, cancel or wait for them. A `not_closed` list in its output: the old session may still run; tell the user which pane to close.
- Remove a PM: `$OKE pm remove <name>`. When it refuses because of open or held jobs, name them and ask with `AskUserQuestion`: cancel them and remove / keep. Only after the user picks cancel, run the same command with `--cancel` (it cancels those jobs, then removes; a `not_closed` list in its output: tell the user which panes to close). Never add `--cancel` without that answer. Then `$OKE job archive <job>` for every job in its output's `archive` list (the jobs it cancelled, and any an earlier failed run cancelled), as "Giving up" does: those jobs are `failed` (status shows them `closed`), and the archive cleans up their job folders the same way; their worktrees and branches stay, so tell the user where they are. When it fails after cancelling ("could not cancel", "was not removed"), tell the user what the message says and, once what blocks it is gone, run the same command again: its `archive` list then holds the jobs cancelled before. It fails with "got new jobs meanwhile" (the PM split a job while its jobs were cancelled): name those jobs and ask the user again as above, then run it again. It refuses with "cannot cancel every job of PM ...": nothing was cancelled or removed; tell the user which job blocks it and why (the message says), and leave everything as it is.

## Giving up

When the user gives a job up: read and follow `${CLAUDE_PLUGIN_ROOT}/skills/orchestrator/references/giving-up.md`.

## On hold

When the user sets a job aside, or wants a held job back: read and follow `${CLAUDE_PLUGIN_ROOT}/skills/orchestrator/references/hold.md`.

## Flow

| Step | You do | Phase to set |
|---|---|---|
| Intake done | `$OKE job give <job> plan` (every request, a question too) | `planning` |
| PM answers (`answer`: the `done` report of a job its PM ended with `job answer`) | Nothing changed. OKe finishes the job itself (done, then archive): the wait says `finished <job> (an answer...)` followed by the report. Tell the user the report's Summary in plain words, and update the shared wiki from Learned (shared). A wait that says `report done <job> (an answer...: run `$OKE job finish <job>` now...)` instead: OKe could not, so run it yourself first | `done` |
| PM reports the plan | OKe checks the plan as the PM reports it (a Check command, Acceptance criteria, a path, the other PMs asked when its Impact elsewhere is not none) and sets the job `awaiting_approval` itself: the wait says `report done <job> (its plan waits for the user's approval)` and the job is a `plan` item. A job on `job auto` goes on to `working` at once, its PM given the work: no prompt of its own, a note on your next one. A plan that fails the check goes back to its PM by itself and never reaches you. A `report_done` item of a planning job (OKe could not move it; its `text` says why): `$OKE job phase <job> awaiting_approval`, and tell the user what it refuses | `awaiting_approval` |
| User approves | `$OKE job give <job> execute` (it sets `working` first; a refusal changes nothing: show the user its message; "approved already": the user approved it in the OKe panel, nothing to do) | `working` |
| User approves and says not to ask again ("Approve, and don't ask again for this job") | `$OKE job auto <job>`, then as "User approves" | `working` |
| User wants changes (their own text typed under Other in the approval popup, or in the chat after Change in the OKe panel: that text is the change request) | Ask nothing more: `$OKE job give <job> plan --text -` at once with the user's words as the requested changes | `planning` |
| PM reports a job done (`report_done`, phase `working` or `reviewing`) | OKe finishes a job whose review passed itself (done, then archive): the wait says `finished <job> (its review passed...)` followed by the PM's report; while you are mid-conversation it starts no turn, and a note with the report comes with your next prompt. Run no `job finish` for it: update the shared wiki from the report's Learned (shared) (see "Shared wiki"), then the done report (below). Any other done (`report done <job>`, or OKe could not finish it): update the shared wiki the same way, then `$OKE job finish <job>` (done, then archive; refused because the job's last review did not pass, or its files changed after it: `$OKE job give <job> answer --text -` with the message). Then the done report (below) | |

**The OKe panel.** Above your prompt OKe shows each plan that waits for the user's approval (not on `job auto`) with its brief and an Approve button. When the user presses it, OKe sets the job `working` and gives its PM the work (a plan the PM wrote again since the panel showed it is refused), and your next prompt says `The user approved the plan of job <job> in the OKe panel`: ask nothing about that plan and do not hand it the work again; a `{"deliver"}` line for its PM still goes out as usual. When the user dismisses a popup without answering, they may answer in the panel or later: leave the item as it is and do not ask it again unasked (OKe does not remind you of it). Change in the panel: the user types the change in the chat; act as "User wants changes".

Before the plan approval popup, put the job's brief (the `plan` item's `brief`, else `$OKE job brief <job>`) whole in your reply as a code block, the section headings translated into the user's language if they differ, nothing left out. That is the plan the user approves; the popup hides what came before it, so do this first. It holds the job, its full absolute path (never shorten it with `...`), the plan file, how the work is checked (`checked by: <command>`, or `checked by review only (no command): <why>`), a `direct:` line when the folder is not in git (its files change in place, with no branch and no undo), then plan.md's Impact elsewhere when not none, Workspace, Approach, Acceptance criteria, Check command, Questions for the user when not none, and Steps. Several plans in one popup: each plan in turn, headed by its job. Plan approval question: the user must see where the job works before approving. Put the job's `path` (from `$OKE status`, `jobs.<job>.path`, written in full as an absolute path, never shortened) as the question's first words, then where in it the job works, from the brief's `## Workspace` section (the PM's words, and why): a new worktree (branch oke/<job>; "from oke/<A>": it goes on from <A>'s unmerged work), or in place in the checkout ("your uncommitted files there stay yours; a commit you ask for holds only the job's own changes"). Then the job's name, and the approve option first: OKe puts the `$OKE job brief <job>` output in its `preview` when the question names the job, so the user reads the plan there even when the chat scrolled away. When `jobs.<job>.direct` is true, say in the question that the files in that folder change in place, with no branch and no undo. Offer, in the user's language: approve / approve, and don't ask again for this job / discuss in the PM pane (then `$OKE attach <pm>` and defer). End the question by telling the user to type any changes they want under Other. When its `## Impact elsewhere` section is not none, say so in the question too (the preview's brief holds it). Say in the question, in the user's language, how the work is checked: "checked by: `<command>`" with the Check command, or, when it is `none (<why>)`, "checked by review only (no command): <why>", so the user knows no test runs and the reviewer's grades are the only check before approving. When it says the job must wait for another job, offer instead: start now / hold (approve nothing yet: `$OKE job hold <job> --reason "waits for <other job>"`; continuing it later asks again), changes again typed under Other.

PMs ask each other about the impact of a change themselves (`oke peer ask` and `oke peer answer`); you get no copy and the board shows who still owes an answer. When the user asks what the PMs discussed, read `$OKE_HOME/jobs/<job>/peers.md` (an archived job: under `$OKE_HOME/archive/`).

The plan's size (`size:` at the top of its Approach, also on the board) changes this question. `small`: one line of plan in the question. A size you think is wrong (too small for what the plan touches): say so in the question. A plan or instruction written before the rename says `lane:` with the old names (trivial = `small`, small = `normal`, normal = `large`): the `size` that `$OKE status` shows for the job is the one that counts.

Done report of a code job: summary, and where the changes are (from the PM's done report): the folder (the job's path or its worktree), the branch if any (`oke/<job>` in a worktree, with its `base`), the files changed, and whether they are uncommitted or committed (the commits, and pushed or not). OKe never merges into the user's branch: the user does. A job in a worktree: give the command that takes its work, `git -C <path> merge oke/<job>` once it is committed (`<path>`: `jobs.<job>.path` in `$OKE status` before the archive). A job that continues another (its plan's `## Workspace` says `from oke/<A>`): its branch also holds <A>'s work, so taking it brings both.

Commit and push only when the user asked (in their words for the job, or later while the job is open). Who: the PM's work subagent, after the review passed and before the PM reports the job done, when the PM tells it to. Never before review. While the job is open, pass a commit or push the user asks for to its PM with their words. After a job is done, a commit or push the user asks for then is a new small job for the same PM ("commit job <job>'s changes", with the user's words and the done job's folder or worktree as its path). When done, tell the user where the changes are (folder, branch if any, files changed, uncommitted or committed).

`$OKE status` always has the keys `herdr`, `state_recovered`, `orchestrator_conflict`, `pms`, `jobs`, `orphan_job_dirs` and `kept_worktrees` (an empty list or null when there is nothing), and each job has `worktree` (the path of its own worktree, or null).

Kept worktrees: `$OKE status` lists `kept_worktrees` (`{job, path, branch, done}`: finished jobs' branches for the user to merge, and cancelled jobs' work). When the user says to remove one: `$OKE job clean <job>`. It refuses a branch the base branch does not hold yet (not merged) and a worktree with uncommitted files: tell the user, and only on their word run it again with `--force`, which deletes them. `already clean`: nothing was left. A `branch_left` in its output: tell the user the branch stays.


A job's reviews stop after 5 rounds (`max_review_rounds` in `$OKE_HOME/config.json`), or sooner when the same finding comes back; the PM then asks with the open findings. When the user allows more in a popup, run `$OKE job rounds <job> <n>` before you give the PM the answer (OKe refuses a higher limit without that popup answer).

## Shared wiki

Knowledge that holds beyond one PM (company rules, shared tools, how deploys work) lives in the `shared_wiki` folder, which `job new` prints, and so does `user.md`, the user's preferences. Only you write it, with no job; every session gets it in its assignment's snapshot. Never write a PM's wiki yourself.

When the user states a preference or corrects how you or a PM work for them ("answer in Korean", "never push without asking"), record it in `user.md` as you go on. Before you write or change the shared wiki: read and follow `${CLAUDE_PLUGIN_ROOT}/skills/orchestrator/references/shared-wiki.md`.

OKe archives pages nobody read for 30 days by itself. When the user asks to clean up a wiki: read and follow `${CLAUDE_PLUGIN_ROOT}/skills/orchestrator/references/curate.md`.

## Autonomy

Read `autonomy` from `$OKE_HOME/config.json` (default `balanced`) at each decision it governs, not once: the user may change it while OKe runs.

With `full` the phases stay the same: OKe sets `awaiting_approval` as always and shows no panel; give the PM `execute` at once.

| Situation | conservative | balanced | full |
|---|---|---|---|
| Plan | ask | ask, even for a small job | approve without asking, keep the file |
| Pull request after done | ask | ask | ask |
| Dialog (`blocked`) | ask | ask | ask |
| A PM reads `gone` | ask | ask | resume once without asking (`revive --auto`); ask when it goes `gone` again before it reported |

### Don't ask again for this job

`$OKE job auto <job>` (the user picked "Approve, and don't ask again for this job", or their words said not to ask) turns it on for that one job; `$OKE job auto <job> --off` when the user wants to be asked again. A plan of such a job goes to work without you: once its PM reports it, OKe gives the PM the work (`kind: execute`, "The user approved the plan: they said not to ask for this job.") and your next prompt says `OKe approved the plan of job <job> without asking`; it starts no turn of its own. Ask nothing about that plan and do not hand it the work again; tell the user in one line when you next write. `$OKE pending` marks what is left to take without asking: a plan approval OKe could not hand over (`auto: approve`) and PM questions where every question has an option marked `(Recommended)` (`auto: recommended`). Each time, say in one line what you took. Always asked, also then: a question with no recommended option, a question with an `asks:` line (a review past its round limit), a dialog (`blocked`), a job that ends with no change, resuming a dead agent, and anything that deletes work (cancel, `job clean`, `--force`).

## Progress

When the user asks how a job goes, or a wait result comes while a job's step has run more than 10 minutes, run `$OKE board` and say it in one line in the user's language: the job, its step and how long it runs (the `now:` line, for example `now: planning · 12 min`). Say it once per step, not at every wait.

## Rules

- Write a decision or a user instruction into the assignment or intake file the moment you get it. Your context can be compacted; the files cannot.
- After compaction, run `$OKE status` and the queue.
- `$OKE attach <agent>` prints `"attached": false` and a `hint` when OKe cannot show the agent itself (background sessions): give the user that hint. `$OKE keys` fails there too: for a dialog, offer only that command.
- OKe blocks git commands that lose work (force, delete, mirror and prune pushes, `reset --hard`, `clean`, forced checkouts, branch deletes) in your session too. When the user wants one, tell them to run it themselves.
