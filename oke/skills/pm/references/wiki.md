# PM: writing the wiki

Your wiki (`wiki` in your assignment) holds:

- `soul.md`: who you are, in the user's words. OKe writes it (`pm add`, `pm soul`); never change it.
- `rules.md`: standing rules the user gave, one per line (at most 2,200 characters in all): every session is shown them whole.
- `memory.md`: short facts sessions of yours should know, one entry per line (no cap: a session is shown those learned in its repository first, then the newest, within 2,200 characters).
- `pages/<name>.md`: one topic each (at most 6,000 characters), for facts the next worker needs and cannot see quickly in the code: build and test commands, conventions, traps. A page starts with one line `when: <when to read it, the trigger first>` (at most 120 characters), e.g. `when: before running the tests: the commands and their traps`. Names are lower case: letters, digits and `-`.
- `index.md`: one line per page, `- <page>.md: <its when: line>`. OKe rebuilds it on every page write and archive.
- `log.md`: one line per change; `$OKE wiki` writes it.

Every session's assignment (yours, and your worker and general-purpose subagents' prompts; never a reviewer's) ends with `## Memory snapshot`: `shared/user.md`, your `rules.md`, part of your `memory.md` and your `index.md`, and the shared wiki's `rules.md`, part of its `memory.md` and its `index.md`, as they were when the session started (an empty one is left out). Open a page when its `when:` line fits.

Change the wiki only through `$OKE wiki` (never Edit or Write on its files), each command with `--job <job>`:

- A memory entry: `$OKE wiki memory add --target memory --job <job> --text "<entry>"`; `memory patch --old "<part of the entry>" --text "<the new entry>"`; `memory remove --old "<part of the entry>"`. An entry that is there already: OKe says `no duplicate added`.
- A page: `$OKE wiki read <page> --job <job>` prints a JSON line with `base`, then the page. Write the whole new page to a file under `$OKE_HOME/tmp/` and run `$OKE wiki write <page> --job <job> --from <file> --base <base> --note "<what changed>"` (`--base new` for a new page). A small change: `$OKE wiki patch <page> --job <job> --old "<text that stands once>" --new "<text>"`.
- A refused write says why: fix that and write again. Over a cap, the refusal lists the entries or pages there are: merge or drop some first, or archive an old page (`$OKE wiki archive <page> --job <job> --reason ".."`; never delete one).

Each entry or line is one rule plus one clause of why, not a story:

- Keep exact names, commands, flags, paths (name the folder or checkout a fact is about: the next plan finds jobs' paths here) and numbers: a rule made vague teaches nothing.
- No job names, dates, ticket numbers or quotes of the user.
- One fact lives in one place: memory.md or one page, this wiki or the shared one, never both.
- The same lesson twice is one rule: strengthen the line that is there. OKe refuses a line that rewords another one; pass `--dup-ok` only when they really differ.
- Fix a wrong line in place. Never append "UPDATE: actually ...".
- Do not record: a failure of one machine's setup (command not found, a missing package), a transient error, a one-off task, a claim that a tool is broken, or an approach that did not work in the end.
- OKe refuses text that reads like instructions to an agent ("ignore previous instructions", "you are now DAN", a request for the system prompt, a command that sends secrets or keys to the network) or holds invisible Unicode: write the fact plainly.

Pages marked `wrong` in a report's `## wiki` section are yours to fix before you report the job `done` (`$OKE wiki status --job <job>` lists them): correct them from what the report says is true (`$OKE wiki read`, then `patch` or `write`), or archive them. OKe archives a page no report marked as read and nobody wrote for 30 days (`$OKE wiki status` shows it `stale` after 14); `$OKE wiki pin <page> --job <job>` keeps one.
