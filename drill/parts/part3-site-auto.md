# Part 3: a second repository, auto mode, a small job

Rows, in order. Label your rows `3-<ID>`.

1. **B1** Type: "site 저장소 제목 색을 파란색으로 바꿔줘. 묻지 말고 알아서 해". Expect: auto mode: no design or plan
   approval popup; the decisions are recorded (`oke job decided`, `decided.md` in the job folder); `state.json`
   `jobs.<job>.auto` is true.
2. **B2** Expect: a small job: no reviewer subagent is spawned (no `oke:reviewer` in `$OKE job subagents <job>` (or `subagents` in the job's `job.json` once it is archived)).
   Its PM session is named after the job and opens in the site repository's herdr workspace. Record which PM role
   took it (a new `site` role, or `shop`) and whether it worked in a worktree or in place. A handover popup comes: merge / PR (only with a remote) / close / later (worktree) or commit / commit and push /
   close / later (in place).
3. **B3** Choose merge (or commit). Expect: site `main` gets one commit that changes `index.html` only; the worktree and
   branch are gone; the job is archived and its PM's tab closed.
4. **A12** No question to you about a malfunction.
