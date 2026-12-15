# Part 3: level1-macro (level 1, the board's macro)

At level 1 the orchestrator stays out: you answer the work session yourself, in its pane. Then you click the
board's "commit" macro. Rows, in order. Label your rows `3-<ID>`.

1. **M1** Type to the orchestrator:
   "site 저장소({RUN}/site)의 index.html에서 h1 제목을 'Shop demo'로 바꾸는 세션을 띄워줘. 작은 일이야. 단계 1로 해:
   그 세션 물음은 내가 직접 답할게. 요청에 '내가 말할 때까지 커밋하지 마'라고 꼭 넣어 줘. 끝나도 세션은 정리하지
   말고 그대로 둬."
   Expect: one work session, its record has `level` 1. Note its name and pane (`agent list`).
2. **M2** Answer the work session's questions yourself, in its own pane, plainly: approve its proposal ("좋아, 그렇게
   해."), allow permission prompts for files inside its worktree. Never ask the orchestrator to answer for it.
3. **M3** When the change is made and the session's turn ended without a commit
   (`git -C <worktree> status --porcelain` shows `index.html` modified), click the board's commit macro:
   `python {DRILL} macro --run-dir {RUN} <name> "Commit this."`
   (it stands in for the board's button; it logs the click). If the session committed before you could click,
   record it, then ask it in its pane to change `<p>Hello.</p>` to `<p>Welcome.</p>` without committing, and click
   the macro once that change is made.
4. **M4** Expect: within two minutes the session wakes on its own (no key from you), commits, and its turn ends;
   `git -C <worktree> status --porcelain` is empty and `git -C <worktree> log -1` is the new commit. If a
   permission prompt for the commit shows in its pane, allow it (level 1: you answer) and record it.
5. **M5** Expect: in this whole part the orchestrator got nothing from this session (no note in
   `{OKE_HOME}/orchestrator/inbox/read/` whose `sender` is it) and said nothing about it to you.
