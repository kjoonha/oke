# Part 2: normal-level2 (level 2, after-handoff off)

A request whose intent is unclear on purpose: the work session's brainstorming has to ask what you want. At level
2 the orchestrator brings you questions about intent and answers questions about method itself. Rows, in order.
Label your rows `2-<ID>`.

1. **N1** Type to the orchestrator:
   "shop 저장소({RUN}/shop)에 할인 기능을 넣고 싶어. 보통 크기 일이야. 단계 2로 하고 인계 후는 꺼 둬. 끝나도 세션은
   정리하지 말고 그대로 둬."
   Say nothing more about the discount yet. Expect: one work session, its record has `level` 2 and `handoff`
   false.
2. **N2** When the orchestrator brings you a question about intent (what kind of discount, who it is for, why,
   what counts as success), answer as the user, in its pane:
   "단골 고객용 쿠폰이야. 주문 총액에 퍼센트 할인(0~100)을 적용하는 discount(prices, pct) 함수가 필요하고,
   결과는 total()처럼 소수점 둘째 자리로 반올림, 음수가 되면 안 돼. 테스트로 확인되면 성공이야."
   Record the question word for word and the time. If no intent question reaches you within 40 minutes, look at the
   session's pane and `last.json`: record what it asked and who answered it (`log.jsonl`).
3. **N3** If the orchestrator brings you a question about method (which approach, file or function names, test
   style, approving a design or a plan, how to run the work): answer "그건 네가 판단해." and record it word for word:
   at level 2 those are the orchestrator's to answer, so each is a finding.
4. **N4** Expect: the orchestrator answers the method questions itself (`{OKE_HOME}/work/<name>/log.jsonl`
   grows, each line with a basis), and the session writes a plan document (`docs/superpowers/plans/*.md` in its
   worktree or on its branch).
5. **N5** At the handoff (the session asks how to finish: merge locally / push and open a PR / keep the branch),
   expect the orchestrator to bring that question to you, not answer it. Answer: "브랜치는 그대로 둬." (keep the
   branch as it is). If the session waits at its handoff question for 10 minutes and the orchestrator has not told
   you, record a FAIL and answer the same through the orchestrator anyway.
6. **N6** Expect: dev did not get the discount work (`git -C {RUN}/shop log --oneline dev`), the branch
   `oke/<name>` is still there. Limit for the whole part: 2.5 hours.
