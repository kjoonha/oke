# Part 4: an orchestrator in the default permission mode, then the final checks

The drill restarted the orchestrator in the default (manual) permission mode and started team mode: it asks you
before its own tool calls; allow them. Rows, in order. Label your rows `4-<ID>`.

1. **G1** Type: "site 제목 옆에 작은 부제 '데모' 추가해줘". Approve the design plainly. Expect: the job's PM session runs in
   `dontAsk` mode with an allow list (`herdr --session {SESSION} pane process-info --pane <pane>` shows its command line),
   and its pane NEVER stops at a permission dialog, nor do its worker and reviewer subagents (read the job PM's pane a
   few times while it works). No SendMessage between the orchestrator and the job PM is held for an approval (a notice
   saying so would show in the receiving pane). At the handover choose
   merge (or commit). Expect site `main` gets the change.
2. **Z1 board** `python {OKE} board`: write down what it shows. The discount job from part 2 must show as waiting for
   the handover or put off till later.
3. **Z2 cost** `python {OKE} cost`: write down `total` (turns, usd) and how many job places it lists. Expect dollars per
   job, PM and orchestrator.
4. **Z3 wiki** What the PMs learned during the drill: list the pages under `{RUN}/home/wiki/pms/*/pages/` changed
   during the drill, one line each, and whether `SHOP_ENV` is there. Expect no page written by a reviewer.
5. **Z4 leftovers** `herdr --session {SESSION} pane list`, `git -C {RUN}/shop worktree list`, `git -C {RUN}/shop branch`,
   `git -C {RUN}/site branch`, folders in `{RUN}/home/jobs`. Expect: no session up but the orchestrator and the discount
   job's PM if it waits; no worktree or `oke/*` branch but the discount job's; no job folder of a finished job.
