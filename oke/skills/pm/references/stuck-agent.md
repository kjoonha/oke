# An agent that did nothing

For the orchestrator (a PM OKe's watch says did nothing) and for a PM (a worker or reviewer that did not answer
`where is it?`). `<name>` is the agent's name: the PM's, the job's name for its worker, `<job>-rv` for its reviewer.

1. Read its screen: `$OKE read <name>`.
2. At a dialog: a folder-trust dialog in its own folder (`Do you trust the files in this folder?`) gets
   `$OKE keys <name> enter` (Esc there ends its session); a permission question for what its job needs gets
   `$OKE keys <name> enter`, anything else `$OKE keys <name> esc`. Never a second key for the same dialog.
3. Still at work in one long command: leave it.
4. Its last turn ended on an API error, its session is gone, or it did not answer by the next line about it: start
   it again in a new conversation, never its old one (one that fails on every request stays broken when resumed):
   - a PM: `$OKE pm revive <pm> --fresh`, then send each message its `tell` names;
   - a worker: `$OKE job work <job> --fresh`, then SendMessage it what it was doing (its plan step, what is left);
   - a reviewer: tell the worker `[<job>] your reviewer stopped: run job review <job> --fresh with your OKe
     command, and send it ready again`.
