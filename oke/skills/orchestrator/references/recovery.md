# Orchestrator: disconnected jobs at start

For each job with class `disconnected`, and each entry of `orphan_job_dirs`, ask: resume / archive. Ask once per PM, not once per job: the jobs of one PM share it.

- resume: `$OKE revive <pm agent> --reset`. It restarts the PM in its own session and tells it to re-read its assignments. `revived` or `alive`: go on. `unknown` (never spawned): `$OKE place <pm>` prints a `place`; then `$OKE spawn <pm_dir>/assignment.md --pane <place>`. `failed`: show the last line of `$OKE_HOME/events.log` to the user.
- archive: `$OKE job cancel <job>`, then `$OKE job archive <job>`; an `orphan_job_dirs` entry has no job to cancel: only `job archive`. If `job cancel` refuses (the job is done), tell the user why and leave that job. Never delete a worktree or branch. Report the worktree path and `git -C <worktree> status --short | wc -l`.
