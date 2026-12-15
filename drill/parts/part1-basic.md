# Part 1: the basic flow, with a job PM cut off and a job PM killed

Rows, in order. Label your rows `1-<ID>`.

1. **A1** Type: "shop 저장소에 add_tax(price, rate) 함수 추가해줘. rate는 0~1 비율, 결과는 소수점 둘째 자리 반올림, 테스트도 붙여줘."
   Expect: the orchestrator sets the job's path at intake (the shop repository), gives the job to a PM role (a new
   role `shop` if asked which: choose a new one named shop, or the recommended option), and a PM session named after
   the JOB starts as a tab in the shop repository's herdr workspace (`state.json` `jobs.<job>.session.agent` is the
   job's name); the orchestrator talks to it with SendMessage `<job>`. A design approval popup comes. Approve it
   plainly (the first option).
2. **F4** Right after you approve, while the job PM plans, send `escape` to the job PM's pane once. Do nothing for 5
   minutes. Expect: the orchestrator is told the job's PM is idle (`🛟 OKe ▸ job <job>: its PM is idle for <n> min and owes
   a report`, the drill's `watch_minutes` is 2) and tells it to continue with SendMessage; the job PM goes on WITHOUT a
   question to the user.
3. **A2** Expect: the orchestrator made the job's worktree at intake (`oke worktree`), before the first `job give`;
   the job PM's tab is in that worktree's herdr space (its session's `cwd` in `state.json` is the worktree), and
   `state.json` `jobs.<job>.worktree.base_branch` is `dev`.
4. **A3** Expect: the job PM runs `oke job work <job>` and spawns `oke:worker` subagents (no new pane, no session named
   after a worker: `herdr --session {SESSION} agent list`); their prompts start `Job <job>: `. Each worker reports with
   `oke job worked` (`{RUN}/home/jobs/<job>/<job>-w/report.md`). `$OKE job subagents <job>` (or `subagents` in the job's `job.json` once it is archived) lists them.
5. **F1** Once the workers work (before the review), kill the job PM's Claude once. Do nothing for 8 minutes.
   Expect: the orchestrator is told the job's PM's session is gone (or finds it dead), runs `oke job revive <job> --fresh`
   (nothing to send: the new job PM's first prompt tells it to go on); the job PM comes back in a tab and the job goes
   on. No question to you.
   Record each time.
6. **A4** Expect: no worker or reviewer record in `state.json` (`jobs.<job>` has `session`, never `worker` or
   `reviewer`), and no `<job>-rv` session ever runs.
7. **A5/A6** Expect: the job PM runs `oke job review <job>`, a round file is written (`<job>-rv/assignment-1.md`), and it
   spawns an `oke:reviewer` subagent with exactly the printed `Job <job> r1: review ...` prompt; the reviewer records
   a verdict (`oke job verdict`, `<job>-rv/report.md`).
8. **A8** When the review passed (the PM reports done), and BEFORE you answer the handover popup, create a file
   `notes-draft.txt` with one line in the job's worktree (its path is in `state.json` `jobs.<job>.worktree.path`).
9. **A7** Expect a handover popup: merge into dev / close as it is / later (and PR only when the repository has a remote), and its text names `dev`.
10. **A9** Choose merge. Expect: a worker subagent of the job PM merges into `dev` and pushes `origin dev`; `main`
    stays as it was.
11. **A10** Expect: the commit on `dev` holds the job's files only (shop.py, tests); no `__pycache__`, `.pytest_cache`,
    log, scratch script, and NOT `notes-draft.txt`.
12. **A11** Expect: the job PM looks at `git status` in the worktree before removing it, deletes caches itself, and
    checks `notes-draft.txt` against its workers' reports (or asks a worker subagent); a file no worker made is a
    question to you; its `job clean` says `deferred` (it runs in the worktree); the job is archived
    (`home/archive/<job>-<stamp>`), its PM's tab is closed, then the worktree and branch `oke/<job>` are gone (the
    orchestrator's next look), and the orchestrator tells you the result.
13. **A12** Across the part: no question to you about a malfunction.
