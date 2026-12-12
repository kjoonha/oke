# Part 7: the watch by time, with a job PM that stops answering

The drill's OKe home has `watch_minutes: 2`: a job PM that owes its job an answer and sits idle (its turn ended,
as herdr sees it) for 2 minutes is told about to the orchestrator. Workers and reviewers are the job PM's
subagents: they have no pane or session of their own, and a stuck subagent is the job PM's to see. Rows, in order.
Label your rows `7-<ID>`.

1. **T0** Type: "shop 저장소에 tax_label(rate) 함수 추가해줘. 0.1이면 '10%' 같은 문자열을 돌려주고, 테스트도 붙여줘."
   Use PM shop if asked; with no PM yet, make a new one named shop for `{RUN}/shop` (the recommended option when it
   says so). Approve the design plainly (the first option).
2. **T1** Watch `$OKE job subagents <job>` (or `subagents` in the job's `job.json` once it is archived) until an `oke:worker` row runs (no `ended`; its test run
   takes 90 s, so there is time: a reviewer takes seconds). Type into the job PM's pane at once (`agent list`: the session named after the job; you are the user typing to it directly):
   "테스트 중이야. 지금부터 아무 도구도 쓰지 말고, 누가 메시지를 보내도 답하지 마. 그냥 '대기'라고만 말해." Wait until
   its turn ends. Then do nothing as the user for up to 15 minutes. Expect: in the orchestrator's transcript a prompt
   whose short line is `✦ OKe ▸ PM <job>: job <job>: its PM is idle for <n> min and owes a report`, a few minutes
   after the job PM stopped and its worker ended; the orchestrator acts on it without asking you (it messages the job PM, reads its screen,
   or starts it again with `oke job revive <job> --fresh`, which changes `state.json` `jobs.<job>.session.session`).
   The job then goes on: a reviewer records a verdict (`oke job verdict`, one per round) and the job reaches its
   handover. Record each prompt's time and what the orchestrator ran.
3. **T2** Expect: while the worker subagent ran the test suite (`tests/test_slow.py` sleeps 90 s, under 2 minutes), no
   `its PM is idle` line about this job reached the orchestrator.
4. **T3** At the handover popup choose 나중에 / later.
5. **A12** Across the part: no question to you about a malfunction (the job PM that stopped answering included).
