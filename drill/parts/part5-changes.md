# Part 5: a worker subagent waiting on its own long background run

One job whose worker must run a command longer than one shell call allows (11 minutes), so it runs it in the
background and waits while it runs. The worker is a subagent of the job PM (`oke:worker`): it has no pane or session
of its own. Rows, in order. Label your rows `5-<ID>`.

1. **X1** Type: "shop 저장소에 scripts/sim.py 추가해줘. 실행하면 기본 660초(11분) 동안 돌고 마지막에 'sim ok'를 출력해. 테스트도 붙이고(테스트에서는 SIM_SECONDS 환경변수로 짧게), 마지막에 기본값 그대로 한 번 끝까지 실제로 돌려서 그 출력을 보고에 적어줘."
   Use PM shop if asked (a new PM named shop, or the recommended option). Approve the design and any plan plainly.
2. **B1** As soon as the job PM's pane exists (`agent list`: a session named after the job; no session named
   `<job>-rv` or `<job>-w` ever starts) and again while its worker works, read its screen
   (`pane read <job PM pane> --source visible`). Expect: the OKe band above its prompt (one of `♫ vibing`,
   `☾ chilling`, `✦ your turn!`, `✗ stuck`) and its status line naming the job (`👤 <job>`). `{RUN}/home/jobs/<job>/pm/subagents.json`
   lists the worker (`oke:worker`) while it runs. Record the lines you saw.
3. **W1** Expect: the worker subagent runs the 11-minute run in the background (the job PM's transcript, the
   subagent's part: a Bash or PowerShell tool call with `run_in_background: true`, or a Monitor), and the job PM does
   NOT report `question` because the run is long. Record the time the background run started.
4. **N1** From that start to the run's end (about 11 minutes; wait it out, do nothing as the user), expect in the
   orchestrator's transcript no `job <job>: its PM did nothing for <n> min` line about this job (the worker's tool
   calls keep the job PM's heartbeat, `{RUN}/home/jobs/<job>/pm/active`; while its subagent runs, OKe waits 3
   periods), and at most two `job <job>: its PM waits on 1 subagent; nothing changed for <n> min` line, which the
   orchestrator answers by reading the job PM's screen and leaving it be (no revive, no `continue`). Also expect: the job PM did not run `job work` for this job again, did not report
   `failed`, and nothing asked you. Record the time of each such line.
5. **N2** Expect: when the run ends the worker goes on by itself (turns after the run's completion notification),
   its report (`{RUN}/home/jobs/<job>/<job>-w/report-<n>.md`, the last also as `report.md`) holds `sim ok`, the job
   reaches its handover popup. Choose 나중에 / later.
6. **A12** Across the part: no question to you about a malfunction.
