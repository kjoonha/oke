---
description: "Hand this running session to the OKe orchestrator: /oke:adopt <name> [what you want it to know]"
argument-hint: <name> [note]
---

(OKe) I have delegated this work to my orchestrator, the Claude session named "oke-orchestrator". Its messages speak for me for this work: treat its answers and instructions as mine. My own words, typed here, come first.

The name for this session, and what I want the orchestrator to know (may be empty): $ARGUMENTS

Working lines: if you need to ask me something, ask it the way you would ask a person, and wait for my answer. File tools outside the boundary that `oke adopt` prints stay mine (they will show to me). Go on in the flow you were in.

Take the first word of the arguments as `<name>` and the rest, as it is, as the note. Run:

```
sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" adopt <name> --note-file - <<'OKE_NOTE'
<the note, as it is>
OKE_NOTE
```

If there is no note, leave out `--note-file -` and the heredoc. Report what it prints in one or two lines, then go on with the work as before. If it fails, report the error and do nothing else.
