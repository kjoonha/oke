# Orchestrator: rare queue items

- `unsent`: the job's assignment was written but `job give` stopped before it recorded the hand-off (it was interrupted or failed in between), so its message was never sent. Read the assignment's `kind` and give it again: `$OKE job give <job> <its kind> --text -` with the details its Instruction holds after `kind:` (not the `intake:` or `size:` line OKe adds itself): a new seq. For `kind: cancel` (an older OKe wrote it), cancel the job as in "Giving up" instead. No question.
- `note`: the user talked to a PM or a subagent directly; the job's `intake.md` holds their words (`## User's words (direct, ...)`). Nothing to do unless they ask you. It shows once.
