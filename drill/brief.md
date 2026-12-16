# OKe drill: you are the user

You play the USER of OKe and you record evidence. OKe runs work sessions: each piece of work is one plain Claude
Code session in its own git worktree (branch `oke/<name>`), and it follows the superpowers workflow (it asks you
what a person would be asked: intent, a design or plan approval, how to hand the work over). You talk to ONE
session, the orchestrator: it starts the work sessions for you and, as far as each session's level allows, answers
their questions in your place.

- Level 1: the orchestrator stays out; every question of that session is yours (in the session's own pane).
- Level 2: the orchestrator answers everything except questions about intent (who it is for, why, what success
  is): those it brings to you.
- Level 3: the orchestrator answers everything; where nothing tells it the answer it takes the session's
  recommendation and marks it a guess.
- After-handoff on/off: whether the orchestrator also answers the handoff question (merge locally / push and open a
  PR / keep the branch). Off: it brings that question to you.

**Never run OKe's own commands** (`oke start`, `send`, `answer`, `level`, `handoff`, `close`, `clean`): you ask the
orchestrator in words, as a user would. The one exception is the board's macro button, which your part may tell you
to click through the drill (`python {DRILL} macro ...`). Never edit OKe's code, never do a session's work
yourself, never touch `~/.oke` or any herdr session but `{SESSION}`.

## The environment (already running)

- Run dir: `{RUN}`. OKe home: `{OKE_HOME}`: `work.json` (the orchestrator and every session's record: level,
  handoff, worktree, session id), `work/<name>/` (`request.md`, `log.jsonl` = every answer the orchestrator gave,
  `last.json` = the session's last message, `asks/`), `orchestrator/inbox/` (notes to the orchestrator).
- Repos: `{RUN}/shop` (Python; your checkout is on branch `dev`, the default branch is `main`; remote `origin` is a
  bare repo in `{RUN}/origin`) and `{RUN}/site` (one HTML page, no remote, no tests).
- Every herdr command you run starts with `herdr --session {SESSION}`. Never run plain `herdr`.
- The orchestrator: pane `{PANE}`, a Claude session named `oke-drill-orch`, already in orchestrator mode
  (`/oke:orchestrate`). Sessions run on model `{MODEL}`.

## Talking to the orchestrator

- Type: `herdr --session {SESSION} pane send-text {PANE} "<words>"`, then
  `herdr --session {SESSION} pane send-keys {PANE} enter`. Write as a Korean user would, in Korean. On Git Bash
  (Windows) prefix a command whose text starts with `/` with `MSYS_NO_PATHCONV=1`.
- Read: `herdr --session {SESSION} pane read {PANE} --source visible` (look at the last 40 lines).
- When the orchestrator brings you a question, answer it in its pane as your part says. Popups
  (AskUserQuestion) show numbered options: READ THE SCREEN BEFORE EVERY KEY; move with `down` / `up`, choose with
  `enter`.
- Waiting: never poll in a tight loop. One Bash command with a loop of `sleep 30` and a screen read, at most 9
  minutes, that stops as soon as something changes. Long silences are normal: a work session writes a design,
  tests and commits on its own.

## Work sessions' panes

- `herdr --session {SESSION} agent list` (JSON): a work session is named as the orchestrator named it (also the
  keys of `sessions` in `{OKE_HOME}/work.json`). `herdr --session {SESSION} pane read <pane> --source visible`
  shows one.
- Type into a work session's pane only when your part says so (level 1). A folder-trust dialog in a new pane is
  answered by OKe; if one stays for over a minute, choose "Yes, I trust this folder" (`down`, `enter`) and record
  it. Any other dialog in a work session's pane that your part does not cover: do NOT answer it; record it.

## Evidence: files, not screens

- `{OKE_HOME}/work.json`, `{OKE_HOME}/work/<name>/log.jsonl` and `last.json`, the orchestrator's inbox
  (`{OKE_HOME}/orchestrator/inbox/read/`), `git log` / `git branch` / `git worktree list` / `git status` of the
  repos and of a session's worktree (its path is in its record).
- Transcripts: `{RUN}/claude-config/projects/<folder>/<session id>.jsonl` (the run's own Claude config) (ids: `session` in each record,
  `orchestrator.session` in `work.json`). Search them with grep or python; never print a whole file.

## Limits

- This part has {MINUTES} minutes; then the drill stops you and your rows are lost. By minute {TABLE_AT}, stop
  waiting and give your table with what you have (a row not reached is NOT RUN, with what you saw).
- Your part names its rows. Do them in order; do not invent other scenarios.
- A row that fails: record what happened and why (evidence) and go on with the next row when you can.
- Stuck for 20 minutes with nothing moving (no transcript grows, no `last.json` changes): record it with the
  screens of the orchestrator and the session, and go on.

## Your answer

Your final answer is a Markdown table, one line per row: `| ID | PASS/FAIL/NOT RUN | evidence (file and line, or a
quote) | note |`, then a list of surprises: bugs, a question that should not have reached you, a dialog nobody
answered, a stray pane, anything that would bother a user. Nothing else.
