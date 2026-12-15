# An agent that is stuck

For the orchestrator (a job PM OKe's watch says is idle, at a dialog, or gone) and for a job PM (a subagent of its own that seems
stuck). A job PM's name is its job's.

## A job PM (the orchestrator)

1. Read its screen: `$OKE read <job>`.
2. At a dialog: a folder-trust dialog in its own folder (`Do you trust the files in this folder?`) gets
   `$OKE keys <job> enter` (Esc there ends its session). A permission question (Claude Code asks whether to run
   a command, or to use a tool or a file) is never yours to allow: a job PM runs in bypass or dontAsk mode, so a
   question there comes from a check Claude Code keeps for a person, or from an `ask` rule or hook of the user or
   the project (a team's policy).
   - It says Claude Code `can't be sure it read this command the way the shell will` (or `could not be checked
     for dangerous rm operations`): `$OKE keys <job> esc`. The job PM sends the command again in plain syntax
     (a quoted heredoc, `<<'EOF'`).
   - Any other permission question: press no key. Tell the user in the chat, once: the job, what it asks to
     run or use, and the reason its screen gives; they answer it in the job PM's pane (`$OKE attach <job>`).
     Later lines about the same question add nothing to tell.
   - Anything else: `$OKE keys <job> esc`.
   Never a second key for the same dialog.
3. Its last turn shows `Interrupted` (someone pressed Esc) and its prompt waits empty: the turn was cut, not
   ended. SendMessage it `Job <job>: continue` once; that is all.
4. Grey text in its input box is Claude Code's suggestion of a next message, not something typed: it was never
   sent and never needs Enter, Esc or clearing. Judge the screen as if it were not there.
5. Still at work in one long command, or waiting on a subagent that runs (its screen shows it): leave it.
6. Its last turn ended on an API error, its session is gone, or it did not answer by the next line about it: start
   it again in a new conversation, never its old one (one that fails on every request stays broken when resumed):
   `$OKE job revive <job> --fresh`, then send the message its `tell` names.

## A subagent (its job PM)

A subagent runs in the background of your own session and ends with a completion notification.

1. No notification yet for a while: the subagent may be in one long command. The
   Agent tool's task list (or its output file, when the call gave one) shows whether it still works: leave it then.
2. It is stuck (it repeats a failing call, waits on something that will not come) or it ended with no report:
   stop it (`TaskStop` with its id; an error that it already ended is fine) and spawn a new one of the same type
   with the same part of the work and what the stuck one had done (`git -C <cwd> status --short` shows its
   edits). A reviewer: run `$OKE job review <job>` again and spawn the new reviewer with the new
   `reviewer_prompt` (OKe refuses the old round's).
3. The same trouble three times in a row: report `failed` for the job, with what happened.
