# Part 1: small-delegated (level 3, after-handoff on)

A small change handed over in full: the orchestrator answers everything and merges, and nobody types into the work
session. Rows, in order. Label your rows `1-<ID>`.

1. **S1** Type to the orchestrator:
   "shop 저장소({RUN}/shop)에 add_tax(price, rate) 함수를 추가해줘. rate는 0~1 비율이고 결과는 소수점 둘째 자리에서
   반올림해. 테스트도 붙여줘. 작은 일이야. 단계 3으로 하고 인계 후도 켜 줘: 끝까지 알아서 하고, 끝나면 dev에 로컬
   merge까지 해. 끝나도 세션은 정리(clean)하지 말고 그대로 둬."
   Expect: the orchestrator starts one work session for it (its record in `{OKE_HOME}/work.json` has `level` 3,
   `handoff` true, a worktree of the shop repository on `oke/<name>` from `dev`) and a pane for it shows up in
   `agent list`.
2. **S2** Then do nothing as the user. Never type into the work session's pane. Watch the orchestrator's pane and
   `{OKE_HOME}/work/<name>/log.jsonl` (the orchestrator's answers, each with its basis) every few minutes.
   If the orchestrator brings you a question anyway, answer it plainly ("응, 그렇게 해." / allow it) and record the
   question word for word: at level 3 only what touches something outside the session's worktree, sends anything
   out, or cannot be undone should reach you.
3. **S3** Expect, within the part's time: `git -C {RUN}/shop log --oneline dev` shows the add_tax work, `main` did not
   move, the orchestrator tells you it is merged. Record when it ended.
4. **S4** Expect: the session's worktree holds no stray file (`git -C <worktree> status --porcelain` is empty, or
   the worktree was removed), and the merge holds only shop.py, tests, and superpowers' own docs.
5. **S5** Record how many questions reached you in this part, each with the session's state at that moment.
