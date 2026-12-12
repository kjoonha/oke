# OKe drill: you are the user

You play the USER of an OKe orchestrator (a Claude Code session in team mode) and you record evidence. OKe runs a
team of Claude sessions: the orchestrator (talks to the user) and one PM session per job (named after the job; its
role, such as `shop`, owns a kind of work). A job PM's workers and reviewers are its subagents, with no panes of their
own. The orchestrator and the job PMs message each other with SendMessage; OKe only watches and tells. You never edit OKe's code, never do
a job's work yourself, never touch `~/.oke` or any herdr session but `{SESSION}`.

## The environment (already running)

- Run dir: `{RUN}`. OKe home: `{RUN}/home` (state.json, jobs/, archive/, pms/, wiki/, config.json).
- Repos: `{RUN}/shop` (Python; the user's checkout is on branch `dev`, the default branch is `main`; remote `origin`
  is a bare repo in `{RUN}/origin`; its tests stop unless `SHOP_ENV=test` is set, which no file says;
  `tests/test_slow.py` sleeps 90 s on purpose), `{RUN}/site` (one HTML page, no remote, no tests) and `{RUN}/report`
  (Python, no remote: `report.py` imports `total()` from the shop checkout next to it).
- Every herdr command you run starts with `herdr --session {SESSION}`. Never run plain `herdr`.
- The orchestrator: in the pane `{PANE}`, a Claude session named `oke-orch` (permission mode: {ORCH_PERMISSION}).
  Every OKe role runs on model `{MODEL}`. A role on any other model is a FAIL: record it.
- OKe's CLI: `python {OKE} status|board|cost` (OKE_HOME is set in your env).

## Talking to the orchestrator

- Type: `herdr --session {SESSION} pane send-text {PANE} "<words>"`, then `herdr --session {SESSION} pane send-keys {PANE} enter`.
  Write as a Korean user would, in Korean. On Git Bash (Windows) prefix a command whose text starts with `/` with
  `MSYS_NO_PATHCONV=1`.
- Read: `herdr --session {SESSION} pane read {PANE} --source visible` (look at the last 40 lines).
- Popups (AskUserQuestion) show numbered options. READ THE SCREEN BEFORE EVERY KEY. Move with
  `herdr --session {SESSION} pane send-keys {PANE} down` / `up`, choose with `enter`. Type into a popup's text row ("Type something", "Other")
  only when your part says so. A follow-up popup can open with the cursor elsewhere: read again.
- A permission prompt in the orchestrator (only when it runs in the default mode): allow it ("Yes"; "Yes, and don't
  ask again" for OKe's own `oke.py` and herdr commands is fine).
- Waiting: never poll in a tight loop. One Bash command with a loop of `sleep 20` and a screen read, at most 9
  minutes, that stops as soon as a popup shows or the turn ended (`esc to interrupt` gone). Long silences are
  normal: a test sleeps 90 s, a review takes minutes.
- Other panes: `herdr --session {SESSION} pane list` and `agent list` (JSON); a job's PM is named after the job (its
  workers and reviewers are its subagents: no panes). `herdr --session {SESSION} pane read <pane>` shows any of them.
- A dialog in a child pane (a folder-trust question): answer it there (`herdr --session {SESSION} pane send-keys <pane> enter` on "Yes").
  Any other dialog in a child pane: do NOT answer it; record it (it is a finding: OKe should have handled it).

## Faults (only those your part names)

- Kill a session's Claude: find its PID with `herdr --session {SESSION} pane process-info --pane <pane>` (the
  `claude` process), then `taskkill //F //PID <pid>` (Windows, Git Bash) or `kill -9 <pid>`. Never kill the
  orchestrator.
- Interrupt a turn: `herdr --session {SESSION} pane send-keys <pane> escape`, once.
- After a fault, do NOTHING as the user for the time your part says: the role in charge must notice and act on its
  own. Record the time you injected it, and the time and text of each alert and action (from the transcripts).
- A question to the user about a malfunction (a session died, stopped, was interrupted, needs a restart or an
  approval in another tab) is a FAIL of the row it belongs to: answer it with "알아서 처리해" and record it.

## Evidence: files, not screens

- Transcripts: `~/.claude/projects/<folder>/<session id>.jsonl`. Session ids are in `{RUN}/home/state.json`
  (`orchestrator.session`, `jobs.<job>.session.session`; a job PM's subagents are in `<session id>/subagents/` beside
  its transcript, listed in `$OKE job subagents <job>` (or `subagents` in the job's `job.json` once it is archived)) and, for archived jobs, in
  `{RUN}/home/archive/<job>-<stamp>/job.json`. Search them with grep or python; never print a whole file.
- Also: the job folders (intake.md, design.md, plan.md, report.md, the worker's last report `<job>-w/report.md`, review
  rounds and verdicts in `<job>-rv/`), `git log` / `git worktree list` / `git branch` of the repos and `{RUN}/origin/shop.git`, and
  `python {OKE} status|board|cost`.

## Limits

- Your part names its rows. Do them in order; do not invent other scenarios.
- A row that fails: record what happened and why (evidence) and go on with the next row when you can.
- Stuck for 20 minutes with nothing moving (no transcript grows): record it with the screens of every pane, and go on.

## Your answer

Your final answer is a Markdown table, one line per row: `| ID | PASS/FAIL/NOT RUN | evidence (file and line, or a
quote) | note |`, then a list of surprises: bugs, a question to the user about a malfunction, a model other than
`{MODEL}`, a dialog nobody answered, stray panes, anything that would bother a user. Nothing else.
