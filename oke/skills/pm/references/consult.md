# Consults

A job's intake may name other PMs to consult (`consult: web, docs` in its header; `none` or no line: none). The assignment's message says so too: `Consult PMs: web, docs.` The orchestrator picked them with the user because the request reaches their areas. Each is a PM session like you; its name is the PM's name. The job stays yours: they answer, you decide and plan.

## Asking (your job names them)

When you review the job's design (`kind: design`) and when you plan it (`kind: plan`):

1. Decide what only that PM can tell you for this job: what its code expects from the part you change, what the change breaks on its side, a contract or convention it keeps, its own open jobs in the same place. Ask only that, in a few lines. The job turns out not to touch its area at all: ask nothing, and say so in your answer or plan.
2. `SendMessage` to the PM's name: `[<job> consult] from <you>: <question>. Answer me with SendMessage, starting [<job> consult].` One message per PM; several PMs in the same response.
3. Write the job's `waiting` report with `on: pm <name>` (several: `on: pm web, docs`) and the assignment's `seq`, and end your turn.
4. An answer comes as a message starting `[<job> consult] from <pm>:`. Ask again when it leaves something open (steps 2 and 3, the PMs you still wait on). When every PM you asked answered, go on with the job.
5. `SendMessage` fails because the PM's session is gone: `$OKE pm revive <pm>`, then send it again.
6. A PM that left a question of yours for this job unanswered after a reminder: ask it nothing more for this job (not in the design review, not in the plan); write `no answer (reminded once)` for it.

OKe's mod tells you, with your workers' lines, when a PM you wait on sits idle without answering or is gone:

| Line | Do |
|---|---|
| `job <job>: you wait on PM <pm>, but it sits idle without answering` | Send it your question once more, write your `waiting` report again with `(reminded)` after its name (`on: pm web (reminded), docs`), end your turn |
| `job <job>: PM <pm> still did not answer after a reminder` | Go on without its answer; write `- <pm>: no answer (reminded once)` with the others |
| `job <job>: you wait on PM <pm>, but its session is gone` | `$OKE pm revive <pm>`, send your question again, keep waiting |

Write what you learned:

- Design review: a line per PM you consulted under `## Summary`, with what it said that matters for the design.
- Plan: the `## Consult` section, a line per PM: `- <pm>: <question in a few words> → <answer in a few words>`. A PM you asked in the design review and not again: its answer from then.

## Answering (another PM asks you)

A message starting `[<job> consult] from <pm>:` is another PM consulting you about its job. It is not the user and not an assignment: write no report for that job (it is not yours) and run no `$OKE job` command on it.

1. Answer from your memory, your wiki pages, your open jobs and, when the question needs it, the code of your places. For a wide search call Agent in the background with `subagent_type: Explore` (its prompt starts `Consult <job>:`), end your turn, and answer when it returns. Change nothing and start no worker.
2. `SendMessage` to the asking PM: `[<job> consult] from <you>: <answer>`. Say plainly what you know from the code (with `file:line`), what from your memory, and what you do not know.
3. What it plans changes one of your own open jobs: say so in the answer, then handle it for your job as any new fact (answer your worker, a replan, or a `question` for your job).

A question you are asked while you work on your own jobs: answer it in the same turn when it needs no search, else as above.
