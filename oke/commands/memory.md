---
description: See and control what OKe remembers - list, search, rules, forget, undo, why, pause, resume, exclude a folder. Basic mode.
disable-model-invocation: true
argument-hint: "[search <words> | rules | pin <rule> | unpin <rule> | forget <text> | undo | why <text> | pause | resume | exclude [folder] | include [folder] | status]"
---

`$OKE` stands for `sh "${CLAUDE_PLUGIN_ROOT}/bin/oke"` (it picks python3 or python itself): write it out in each command, never as a variable. The session id is in the SessionStart context ("session id ...", "OKe session id: ..." or "This session (id ...)"). The PM is the one this session works as; with none, `--pm` is left out (OKe picks the only PM) unless the user named one.

Do what `$ARGUMENTS` asks, then show the result in a few lines, in the user's language. Change nothing else.

- (nothing): `$OKE learned --session <id> --limit 10` (no id: `$OKE learned --limit 10`) and `$OKE learn status`. Show the newest facts, one per line, then one line: learning on or paused, excluded folders, today's cost. End with one line naming what the user can type: `/oke:memory search <words>`, `rules`, `pin <rule>`, `forget <text>`, `undo`, `why <text>`, `pause`, `exclude`.
- `search <words>`: `$OKE recall "<words>"`. Show the lines it found, one per line with where each lives (a PM's memory, a page, or the journal of a past session), best first.
- `rules`: `$OKE rules [--pm <pm>]`. Show the PM's rules (every session of it is shown them whole) and how full rules.md is (`chars` of `cap`). When it is full or nearly, offer to merge or unpin some.
- `pin <rule>`: `$OKE rules add "<rule>" [--pm <pm>]` (a rule for every PM: `--pm shared`). Say it was added; when rules.md is full, say so and show the rules so the user can unpin one.
- `unpin <rule>`: `$OKE rules remove "<piece of the rule>" [--pm <pm>]`. Say which rule was taken out. It is gone, not moved: say `$OKE rules add` puts it back.
- `forget <text>`: `$OKE forget "<text>" [--pm <pm>]`. Say which line was removed.
- `undo`: `$OKE undo [--pm <pm>]`. Say what was put back; when it refuses (the files changed since), say why.
- `why <text>`: `$OKE why "<text>" [--pm <pm>]`. Say when and from which session the line came, whether the user said it or the session saw it, and whether its files still match.
- `pause` / `resume`: `$OKE learn pause` / `$OKE learn resume`. Paused, OKe reads no session at all until resumed.
- `exclude [folder]` / `include [folder]`: `$OKE learn exclude "<folder>"` / `$OKE learn exclude "<folder>" --remove`; the folder defaults to the session's working folder. OKe never reads a session in an excluded folder or below it (a client's repository, say).
- `status`: `$OKE learn status`.

Quote the user's text exactly as given in `"..."`; if it holds `"`, `$` or a backtick, ask the user for a shorter piece of the line instead.
