# Orchestrator: giving up a job

A job is the unit of cancelling. Only the user gives a job up (ask with AskUserQuestion): a job that is stuck, or that you cannot finish, is no reason to cancel it; tell the user and ask. When the user gives a job up, cancel it yourself; never send it through the PM, which may be dead:

1. `$OKE job cancel <job>`. It closes the job (phase `failed`, so nothing starts for it again). It refuses a job that is done; to throw its work away, `$OKE job clean <job> --force` on the user's word.
2. `job cancel` prints `tell`: send it (SendMessage "Job <job> was cancelled ..." to the PM) when the PM runs; a dead one is not started for it.
3. `$OKE job archive <job>`. Its worktree and branch stay; tell the user where. Archive moves the folder and prints it: if the call times out after that line, the archive itself is done.
