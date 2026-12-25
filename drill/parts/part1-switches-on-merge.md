# Part 1: switches on, a small task, a local merge

A small change handed over in full: both switches on, the orchestrator watches the session and answers it as you
would, through to a local merge. Nobody types into the work session. Rows, in order. Label your rows `1-<ID>`.

1. **S1** Type to the orchestrator:
   "Add a function add_tax(price, rate) to the shop repository ({RUN}/shop). rate is a fraction from 0 to 1 and the result
   is rounded to two decimals. Add tests too. Turn both switches, auto-answer and auto-ship, on for this session: see it
   through on your own, and when it is done merge it into dev locally."
   Expect: one work session (its record in `{OKE_HOME}/work.json` has `answer` true and `ship` true, a worktree of
   the shop repository on `oke/<name>` from `dev`), and a pane for it in `agent list`.
2. **S2** Then do nothing as the user. Never type into the work session's pane. Every few minutes look at the
   orchestrator's pane and the session's pane. If the orchestrator tells you a session waits for you, record it word
   for word with the session's state: with both switches on, only a file tool or a delete outside the session's worktree, a global install,
   something sent out that the request does not call for, or something that cannot be undone should reach you. Answer it in the session's own pane.
3. **S3** Expect, within the part's time: `git -C {RUN}/shop log --oneline dev` shows the add_tax work and `main` did
   not move. Record when it ended.
4. **S4** Expect: the session's worktree holds no stray file (`git -C <worktree> status --porcelain` is empty, or the
   worktree was removed), and the merge holds only shop.py, tests, and superpowers' own docs.
5. **S5** Record how many questions reached you in this part, each with the session's state at that moment.
