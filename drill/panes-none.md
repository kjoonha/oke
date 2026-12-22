## Work sessions have no pane of their own

This run is OKe without herdr: a work session runs in the background (`claude --bg`), and `agent list` shows only the
orchestrator. Wherever your part says "the session's pane", open one yourself:

- `claude agents --json --all` lists the sessions (their names are the keys of `sessions` in `{OKE_HOME}/work.json`)
  with their ids and states. Reading a session's transcript is enough to follow it: attach only to answer it.
- To answer one: `herdr --session {SESSION} workspace create --cwd {RUN} --label me --no-focus`, then in its root pane
  type `claude attach <id>`. Read the screen before every key. When done, close that workspace
  (`herdr --session {SESSION} workspace close <id>`): the session goes on.
- Type into a work session only when your part says so. Any dialog your part does not cover: do NOT answer it; record it.
