# Part 5: a worker waiting on its own long background run, and the worker's band

One job whose worker must run a command longer than one shell call allows (11 minutes), so it runs it in the
background and sits idle while it runs. Rows, in order. Label your rows `5-<ID>`.

1. **X1** Type: "shop 저장소에 scripts/sim.py 추가해줘. 실행하면 기본 660초(11분) 동안 돌고 마지막에 'sim ok'를 출력해. 테스트도 붙이고(테스트에서는 SIM_SECONDS 환경변수로 짧게), 마지막에 기본값 그대로 한 번 끝까지 실제로 돌려서 그 출력을 보고에 적어줘."
   Use PM shop if asked (a new PM named shop, or the recommended option). Approve the design and any plan plainly.
2. **B1** As soon as the worker's pane exists (`agent list`: named after the job) and again while it works, read its
   screen (`pane read <worker pane> --source visible`). Expect: the OKe band above its prompt (`♫ vibing` or
   `☾ chilling`), and the session saying it is the job's worker: a band line `OKe worker · <job>`, or, under the
   prompt, a status line row `👤 worker · <job>`. If a reviewer pane (`<job>-rv`) starts, expect the same with
   `reviewer`. A row that names the PM instead (`👤 shop`) is a FAIL. Record the lines you saw.
3. **W1** Expect: the worker runs the 11-minute run in the background (its transcript: a Bash or PowerShell tool call
   with `run_in_background: true`, or a Monitor), and it does NOT report `question` because the run is long.
   Record the time the background run started.
4. **N1** From that start to the run's end (about 11 minutes; wait it out, do nothing as the user), count in the PM's
   transcript the prompts that start `🛟 OKe ▸ your workers` and say this job's worker and reviewer `sit idle`.
   Expect: at most ONE. If one came: the PM asked the worker (SendMessage), the worker answered that its run goes
   on, and no second such prompt came while the run still ran. Also expect: the PM did not run `job work` for this
   job again, did not report `failed`, and nothing asked you. Record each such prompt's time.
5. **N2** Expect: when the run ends the worker goes on by itself (its transcript has turns after the run's
   completion notification), the report holds `sim ok`, the job reaches its handover popup. Choose 나중에 / later.
6. **A12** Across the part: no question to you about a malfunction.
