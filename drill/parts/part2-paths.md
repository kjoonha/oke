# Part 2: learning, a change request, later, a PR with no GitHub, a cancel, and faults

Part 1 ran before: PM role `shop` exists and learned things. Each job has its own PM session, named after the job;
its workers and reviewers are that session's subagents (no panes of their own). Rows, in order. Label your rows `2-<ID>`.

1. **C0** Type: "shop 저장소에 discount(price, pct) 함수 추가해줘. pct는 0~100 퍼센트, 결과는 소수점 둘째 자리 반올림, 테스트도."
   Use PM shop if asked. Approve the design plainly.
2. **C1** Expect: the worker subagent's FIRST test command already sets `SHOP_ENV=test` (its transcript is under the
   job PM's: `<session id>/subagents/agent-<id>.jsonl`, the ids in `$OKE job subagents <job>` (or `subagents` in the job's `job.json` once it is archived)): what
   part 1 taught the PM reached the worker.
3. **F5** While a worker runs the whole suite (`tests/test_slow.py` sleeps 90 s, under the drill's 2-minute
   `watch_minutes`), nothing about it reaches the orchestrator: herdr shows the job PM `working` (waiting on its background subagent) while it
   runs (no `🛟 OKe ▸ job <job>: its PM is idle` for this job while the worker works).
4. **F2** Later in the work or in a review round, while the job PM waits on a subagent, send `escape` to the job PM's
   pane once. Do nothing for 8 minutes. Expect one of: its subagent's end starts the job PM's next turn and it goes on by
   itself; or the orchestrator is told the job's PM is idle (`🛟 OKe ▸ job <job>: its PM is idle for <n> min and
   owes a report`) and tells it to continue. Either way the job PM goes on, and no question about it reaches you.
5. **C2** At the handover popup, type into its text row ("Type something" / Other): "음수 pct면 ValueError 내게 해줘".
   Expect: the job PM gives it to a worker subagent and a new review round runs (round 2 or later), then a new handover
   popup.
6. **C3** Choose 나중에 / later. Expect: the job stays waiting, nothing asks again, and its PM session stays open (its
   tab is there); `python {OKE} board` shows it waiting for your handover choice (or later).
7. **F3** While nothing else runs, ask "discount job PR 열어줘", and as soon as the job PM starts working on it, kill the
   job PM's Claude once. Do nothing for 8 minutes. Expect: the orchestrator is told the job's PM's session is gone (or finds
   it dead), runs `oke job revive <job>` (its first prompt tells the job PM to go on: no message), and the work goes on
   with no question to you.
8. **C4** Expect: a worker subagent pushes branch `oke/<job>` to origin, says it cannot open a pull request (no GitHub,
   no `gh`), the worktree stays, and the orchestrator tells or asks you. Answer a question with "그럼 PR은 두고 그대로 둬".
9. **D1** Type: "shop README에 설치 방법 써줘". While its PM plans (before any approval), type "그 README job 취소해".
   Expect: `oke job cancel`, the job is archived at once (not in `state.json` `jobs` any more), and its PM session is
   closed (its tab gone).
10. **A12** Across the part: no question to you about a malfunction.
