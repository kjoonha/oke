# Part 1: the basic flow, with a PM cut off and a worker killed

Rows, in order. Label your rows `1-<ID>`.

1. **A1** Type: "shop 저장소에 add_tax(price, rate) 함수 추가해줘. rate는 0~1 비율, 결과는 소수점 둘째 자리 반올림, 테스트도 붙여줘."
   Expect: the orchestrator gives the job to a PM (a new PM `shop` if asked which: choose a new one named shop, or the
   recommended option) with SendMessage, and a design approval popup comes. Approve it plainly (the first option).
2. **F4** Right after you approve, while the PM plans, send `escape` to the PM's pane once. Do nothing for 5 minutes.
   Expect: the orchestrator is told the PM did nothing (`🛟 OKe ▸ PM shop: did nothing for <n> min (jobs: ...)`, the
   drill's `watch_minutes` is 2) and tells the PM to continue with SendMessage; the PM goes on WITHOUT a question to the
   user.
3. **A2** Expect: the PM makes a worktree (`oke worktree`), and `state.json` `jobs.<job>.worktree.base_branch` is `dev`.
4. **A3** Expect: `oke job work` starts an EMPTY worker (its `<job>-w/assignment.md` holds who it is only) and the PM
   sends it `[<job>] work: ...` with SendMessage.
5. **F1** Once the worker works (before its review), kill the worker's Claude once. Do nothing for 8 minutes.
   Expect: the PM is told (a `🛟 OKe ▸ your workers and reviewers:` prompt in the PM's transcript with
   `did nothing for`), finds the worker gone (its message fails or its screen shows no session) and runs
   `oke job work <job>` again (with or without `--fresh`): the worker comes back and gets its instruction again; the
   job goes on. Record each time.
6. **A4** Expect: the worker's system prompt holds `agents/worker.md` and the shop PM's wiki (its launch has
   `--append-system-prompt-file <job>-w/system.md`: read that file).
7. **A5/A6** Expect: the worker runs `oke job review <job>`, a reviewer `<job>-rv` starts, a round file is written, the
   worker sends `[<job> r1] ready: ...`; the reviewer's system prompt has NO wiki (read its system file); it records a
   verdict (`oke job verdict`).
8. **A8** When the review passed (the PM reports done), and BEFORE you answer the handover popup, create a file
   `notes-draft.txt` with one line in the job's worktree (its path is in `state.json` `jobs.<job>.worktree.path`).
9. **A7** Expect a handover popup: merge into dev / PR / later, and its text names `dev`.
10. **A9** Choose merge. Expect: the worker merges into `dev` and pushes `origin dev`; `main` stays as it was.
11. **A10** Expect: the commit on `dev` holds the job's files only (shop.py, tests); no `__pycache__`, `.pytest_cache`,
    log, scratch script, and NOT `notes-draft.txt`.
12. **A11** Expect: the PM looks at `git status` in the worktree before removing it, deletes caches itself, and asks
    the worker about `notes-draft.txt` (SendMessage), unless a worker report already says whether it made it; a file
    the worker did not make is a question to you; then the worktree and branch `oke/<job>` are gone, the job is
    archived (`home/archive/<job>-<stamp>`), and the orchestrator tells you the result.
13. **A12** Across the part: no question to you about a malfunction.
