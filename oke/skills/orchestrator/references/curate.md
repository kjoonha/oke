# Orchestrator: wiki curation

OKe archives pages nobody read for 30 days by itself. When the user asks to clean up a wiki:

A PM's wiki: give that PM `kind: curate`. It needs a job: `$OKE job new <name> --pm <pm>`, no path, no PM question needed, no interview needed: run `$OKE interview <job> --goal 1 --constraints 1 --criteria 1`, then phase `planning`. The PM ends it as an answer: its `done` report is an `answer` queue item.

The shared wiki you curate yourself, with no job: do the steps of `${CLAUDE_PLUGIN_ROOT}/skills/pm/references/curate.md`, each `$OKE wiki` command with `--wiki shared` and no `--job`. Tell the user in one line what changed.
