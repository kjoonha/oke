# Orchestrator: giving up a job

A job is the unit of cancelling. Only the user gives a job up (ask with AskUserQuestion): a job that is stuck, or that you cannot finish, is no reason to cancel it; tell the user and ask. When the user gives a job up, cancel it yourself; never send it through the PM, which may be dead:

1. `$OKE job cancel <job>`. It closes the job (phase `failed`, so nothing starts for it again), archives its folder and closes its job PM (with the job PM's subagents). It refuses a job that is done; to throw its work away, `$OKE job clean <job> --force` on the user's word. Its worktree and branch go when they hold no work (no commit its base lacks, no file in no commit: `worktree_closing` in its output); otherwise they stay (`kept_worktree`, with why): tell the user where. `deferred` in the output: its job PM still runs, or a process still holds its folder, and OKe archives it at a later look; nothing to do. `archive_failed` in the output: run `$OKE job archive <job>` once more.
2. `job cancel` prints `tell` when its job PM still runs: send it (SendMessage "Job <job> was cancelled ..." to the job, its job PM's name); a dead one is not started for it.
