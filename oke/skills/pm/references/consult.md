# Consults

A job's intake may name other roles to consult (`consult: web, docs` in its header; `none` or no line: none). The assignment's message says so too: `Consult PMs: web, docs.` The orchestrator picked them with the user because the request reaches their areas. To consult a role is to read its wiki, read-only: what the role knows lives there (its memory, its pages, its soul line), whatever job PM of it runs now. You send no message to another PM, and none comes to you: the job stays yours, and you decide and plan.

Consulting reads what a role learned, so a role that learned nothing (`"knows": false` in `$OKE pm list`, or the assignment's message says it is not consulted) gives nothing: read nothing of it, and write `- <role>: learned nothing yet` for it.

When you review the job's design (`kind: design`) and when you plan it (`kind: plan`):

1. Decide what only that role can tell you for this job: what its code expects from the part you change, what the change breaks on its side, a contract or convention it keeps. The job turns out not to touch its area at all: read nothing, and say so in your answer or plan.
2. Read its wiki. The hand-off names where it is; else `$OKE wiki snapshot --wiki <role>` prints its memory and page index, and `$OKE wiki read <page> --wiki <role>` one page (open the pages whose `when:` line fits). `$OKE status` shows the role's open jobs (its other job PMs' work in the same place). Never write its wiki, its jobs' folders or its job PMs' files, and never SendMessage its job PMs.
3. Its wiki does not answer what you need, and only the code can: read the code yourself (or with an Explore subagent, its prompt starting `Job <job>:`), as for your own job. A question only the user can settle goes into the job's report as `question`.

Write what you found:

- Design review: a line per role you consulted under `## Summary`, with what it holds that matters for the design.
- Plan: the `## Consult` section, a line per role: `- <role>: <what its wiki says that matters here>`, or `- <role>: nothing on this`.
