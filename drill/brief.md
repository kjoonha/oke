# OKe drill: you are the user

You play the USER of OKe and you record evidence. OKe runs work sessions: each piece of work is one plain Claude
Code session in its own git worktree (branch `oke/<name>`), and it follows the superpowers workflow (it asks what a
person would be asked: a design or plan approval, a choice, how to hand the work over). You talk to ONE session,
the orchestrator: it starts the work sessions for you and watches the ones whose switches are on, answering them as
you would.

- Each session has two switches, on or off: **auto-answer** (`answer`: everything before the handoff) and **auto-ship** (`ship`: the handoff
  and what follows: merge locally, push and open a PR, keep the branch).
- A switch on: the orchestrator answers that phase for you, by a message to the session or on its popup.
- Both off: the orchestrator does nothing for the session; you answer it in its own pane.
- Always yours, switches or not: a permission outside the session's worktree, sending anything out that is not the
  handoff, anything that cannot be undone. The orchestrator leaves those to you and tells you in one line.

**Never run OKe's own commands** (`oke start`, `switch`, `answer`, `look`, `watch`, `close`): you ask the
orchestrator in words, as a user would. Never edit OKe's code, never do a session's work yourself, never touch
`~/.oke` or any herdr session but `{SESSION}`.

## The environment (already running)

- Run dir: `{RUN}`. OKe home: `{OKE_HOME}`: `work.json` (the orchestrator and every session's record: `before`,
  `after`, worktree, session id), `work/<name>/` (`request.md`, `log.jsonl` = the orchestrator's answers to held
  popups and the popups it released to you, `held/` = popups held for it right now).
- Repos: `{RUN}/shop` (Python; your checkout is on branch `dev`, the default branch is `main`; remote `origin` is a
  bare repo in `{RUN}/origin`) and `{RUN}/site` (one HTML page, no remote, no tests).
- Every herdr command you run starts with `herdr --session {SESSION}`. Never run plain `herdr`.
- The orchestrator: pane `{PANE}`, a Claude session named `oke-orchestrator`, already in orchestrator mode
  (`/oke:orchestrate`, watching). Sessions run on model `{MODEL}`.

## Talking to the orchestrator

- Type: `herdr --session {SESSION} pane send-text {PANE} "<words>"`, then
  `herdr --session {SESSION} pane send-keys {PANE} enter`. Write as a Korean user would, in Korean. On Git Bash
  (Windows) prefix a command whose text starts with `/` with `MSYS_NO_PATHCONV=1`.
- Read: `herdr --session {SESSION} pane read {PANE} --source visible` (look at the last 40 lines).
- When the orchestrator tells you a session waits for you, answer in that session's pane as your part says. Popups
  (AskUserQuestion) show numbered options: READ THE SCREEN BEFORE EVERY KEY; move with `down` / `up`, choose with
  `enter`.
- Waiting: never poll in a tight loop. One Bash command with a loop of `sleep 30` and a screen read, at most 9
  minutes, that stops as soon as something changes. Long silences are normal: a work session writes a design,
  tests and commits on its own.

## Work sessions' panes

- `herdr --session {SESSION} agent list` (JSON): a work session is named as the orchestrator named it (also the
  keys of `sessions` in `{OKE_HOME}/work.json`). `herdr --session {SESSION} pane read <pane> --source visible`
  shows one.
- Type into a work session's pane only when your part says so. A folder-trust dialog in a new pane is
  answered by OKe; if one stays for over a minute, choose "Yes, I trust this folder" (`down`, `enter`) and record
  it. Any other dialog in a work session's pane that your part does not cover: do NOT answer it; record it.

## Evidence: files, not screens

- `{OKE_HOME}/work.json`, `{OKE_HOME}/work/<name>/log.jsonl`, `git log` / `git branch` / `git worktree list` /
  `git status` of the repos and of a session's worktree (its path is in its record).
- Transcripts: `{RUN}/claude-config/projects/<folder>/<session id>.jsonl` (the run's own Claude config) (ids: `session` in each record,
  `orchestrator.session` in `work.json`). A message from the orchestrator is a user entry whose `origin` has
  `"kind": "peer"` and `"name": "oke-orchestrator"`. Search them with grep or python; never print a whole file.

## Limits

- This part has {MINUTES} minutes; then the drill stops you and your rows are lost. By minute {TABLE_AT}, stop
  waiting and give your table with what you have (a row not reached is NOT RUN, with what you saw).
- Your part names its rows. Do them in order; do not invent other scenarios.
- A row that fails: record what happened and why (evidence) and go on with the next row when you can.
- Stuck for 20 minutes with nothing moving (no transcript grows): record it with the
  screens of the orchestrator and the session, and go on.

## Your answer

Your final answer is a Markdown table, one line per row: `| ID | PASS/FAIL/NOT RUN | evidence (file and line, or a
quote) | note |`, then a list of surprises: bugs, a question that should not have reached you, a dialog nobody
answered, a stray pane, anything that would bother a user. Nothing else.
