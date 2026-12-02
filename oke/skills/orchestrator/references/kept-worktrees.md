# Orchestrator: kept worktrees

Kept worktrees: `$OKE status` lists `kept_worktrees` (`{job, path, branch, done}`: finished jobs' branches for the user to merge, and cancelled jobs' work). When the user says to remove one: `$OKE job clean <job>`. git refuses a worktree with changes or untracked files and a branch not yet merged, and OKe passes its message on: tell the user, and only on their word run it again with `--force`, which deletes them. `already clean`: nothing was left. A `branch_left` in its output: tell the user the branch stays.
