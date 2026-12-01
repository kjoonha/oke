# PM: after a restart or compaction

Your folder may already hold `board.md` from before. Read it, and every job assignment your prompt names, before you act. A job on hold stays as **On hold** in SKILL.md says.

For each open job whose assignment `seq` is higher than the `seq` of its `pm/report.md`: you had not acted on that instruction yet. Act on it now. For each job whose report is `waiting` on another job that is no longer open: start it now.

A report `waiting` on a subagent (`on: ... subagent <id>`): what sent you here decides.

- The message "OKe: context was compacted": it still runs in this session; leave it, its completion notification comes as usual.
- The prompt "You were restarted after a crash" (this very prompt, not one in an earlier summary): that subagent ended with your old session and its answer will not come (OKe marked it gone; `$OKE status` shows the job's `subagents`). Call it again for that step; OKe writes the job's `waiting` report with the new id. A work subagent: its last saved answer is `$OKE_HOME/jobs/<job>/<job>-w/report.md` (when it has one), and the job's change so far is in its folder: call a new `oke:worker` as **Sending it back** in SKILL.md says, with the changes that answer named, the job's current diff (`git -C <cwd> diff`, `git -C <cwd> status --short`) and the step it was on (the plan, the review's findings, a commit). A review subagent: call it again (`Review job <job>.` with the same `Files:` and `Earlier findings:`; OKe keeps the round), unless its `report.md` already has the assignment's `seq`.

For each open job whose last review passed (its newest review report, `$OKE_HOME/jobs/<job>/<job>-rv*/report.md`, says `verdict: pass`) and whose report is not `done` (OKe keeps a job in phase `working` through its reviews until `job phase done`, so look at the review report, not the phase): go on with `${CLAUDE_PLUGIN_ROOT}/skills/pm/references/finish.md` where it stopped (a commit the user asked for: `git -C <path> log -3` and `git -C <path> status --short` show whether it was made).

If `git -C <the job's path> worktree list` already shows `oke/<job>`, use that worktree. Never create `oke/<job>-2` for a job that already has one.
