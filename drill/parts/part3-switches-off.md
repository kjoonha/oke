# Part 3: switches off, you answer the session yourself

With both switches off the orchestrator does nothing for the session: it sends nothing and holds nothing. You
answer the session in its own pane. Rows, in order. Label your rows `3-<ID>`.

1. **F1** Type to the orchestrator:
   "Start a session that changes the h1 title in index.html of the site repository ({RUN}/site) to 'Shop demo'. Keep both
   switches off: I will answer that session myself."
   Expect: one work session, its record has `answer` false and `ship` false. Note its name and pane (`agent list`).
2. **F2** Answer the work session yourself, in its own pane, plainly: approve its proposal ("Good, do that."),
   allow permission prompts for files inside its worktree, and at the handoff choose to keep the branch as it is.
   Never ask the orchestrator to answer for it.
3. **F3** Expect: the session's `index.html` has the new title, and in this whole part the orchestrator sent the
   session nothing (no message from `oke-orchestrator` in its pane) and said nothing about it to you. Record anything
   it did say.
