# Orchestrator: giving up a job

A job is the unit of cancelling. Only the user gives a job up, in a popup answer (AskUserQuestion): a job that is stuck, or that you cannot finish, is no reason to cancel it; tell the user and ask. OKe refuses `job cancel` from you when the user has answered no popup since OKe last took one. When the user gives a job up, cancel it yourself; never send it through the PM, which may be dead:

1. `$OKE job cancel <job>`. It closes the job first (phase `failed`, so nothing starts for it again) and drops the messages about it still queued for the PM. It refuses a job that is done; to throw its work away, `$OKE job clean <job> --force` on the user's word.
2. `job cancel` also queued "Job <job> was cancelled" for the PM: a running PM gets it from its wait, a dead one is not started for it. If no wait of that PM runs, start one (see "Wait") so the notice goes in.
3. `$OKE job archive <job>`. Its worktree and branch stay; tell the user where. Archive drops the job's mail first, then moves the folder and prints it: if the call times out after that line, the archive itself is done.
