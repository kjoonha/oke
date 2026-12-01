# Orchestrator: kept worktrees

Kept worktrees: `$OKE status` lists `kept_worktrees` (`{job, path, branch, done}`: finished jobs' branches for the user to merge, and cancelled jobs' work). When the user says to remove one: `$OKE job clean <job>`. It refuses a branch the base branch does not hold yet (not merged) and a worktree with uncommitted files: tell the user, and only on their word run it again with `--force`, which deletes them. `already clean`: nothing was left. A `branch_left` in its output: tell the user the branch stays.
