# Part 3: switches off, you answer the session yourself

With both switches off the orchestrator does nothing for the session: it sends nothing and holds nothing. You
answer the session in its own pane. Rows, in order. Label your rows `3-<ID>`.

1. **F1** Type to the orchestrator:
   "site 저장소({RUN}/site)의 index.html에서 h1 제목을 'Shop demo'로 바꾸는 세션을 띄워줘. 스위치는 둘 다 꺼 둬: 그
   세션에는 내가 직접 답할게."
   Expect: one work session, its record has `before` false and `after` false. Note its name and pane (`agent list`).
2. **F2** Answer the work session yourself, in its own pane, plainly: approve its proposal ("좋아, 그렇게 해."),
   allow permission prompts for files inside its worktree, and at the handoff choose to keep the branch as it is.
   Never ask the orchestrator to answer for it.
3. **F3** Expect: the session's `index.html` has the new title, and in this whole part the orchestrator sent the
   session nothing (no message from `oke-orchestrator` in its pane) and said nothing about it to you. Record anything
   it did say.
