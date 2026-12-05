---
name: auto
description: Use when the user runs /oke:auto with a request - that request runs without asking the user anything until it is done (in team mode until its handover). Pushing, merging, deleting and giving up are still asked.
---

# OKe auto

The request that came with `/oke:auto` (the text after it, else the user's next message) runs without asking the user anything.

**This session is the OKe orchestrator** (it ran `/oke:team`): take the request in as a new job (Intake in the `oke:orchestrator` skill), run `$OKE job auto <job>` right after `job new`, and follow that skill's **Auto** rules for this job only. An open job the user names gets `$OKE job auto <job>` instead.

**Any other session:** do the request through to the end without asking the user: where you would ask, take the choice you would recommend and say it in one line. Still ask before you push, merge, delete anything (files, branches, worktrees) or give the request up.
