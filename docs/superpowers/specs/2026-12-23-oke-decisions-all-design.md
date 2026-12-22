# OKe decisions: every session at once

Approach and `--since` forms approved by the user on 2026-12-23, in conversation. The user waived reading this
document and the plan.

## Why

After a night of auto-answer the person wants to read, in one go, everything the orchestrator decided.

## Goals

1. `oke decisions` with no name lists the decisions of every work session, released ones included, oldest first.
2. `--since` cuts the list, with a name or without.

## Not goals

- No summary by a model, no pane or button.
- A session released before this change has no kept session id: only its popup answers show.

## Design

**Release keeps the session ids.** `oke release` appends `{"at", "session"}` to `work/<name>/released.jsonl`, one line
for each id it knows: the record's and, while the session runs, its row's (a `/clear` gave it a new one).

**Adopting a name again** with another session keeps the replaced one's id the same way.

**The sessions of a name** are the record's (as now) and every id in `released.jsonl`. Messages are read from each id's
transcript; an id seen twice (released, then adopted again) is read once. `oke decisions <name>` works for a released
name too; a name with neither a record nor a folder with a log or a release is an unknown session.

**All names** are those in `work.json` and every folder of `work/` with a `log.jsonl` or `released.jsonl`.

**Output.** Without a name each line has the session's name after the time, and each `--json` item a `name`:

```
12-22 23:02  login-fix   permission  Bash: npm install csv-stringify -> allow
12-22 23:10  csv-export  message     Approach A or B? -> Go with A.
```

With a name, the output is as it was.

**`--since`** takes `8h`, `30m` (that long ago), `23:00` (the latest 23:00 that has passed), `12-22 23:00`, `12-22`
(its midnight; a month-day ahead of now is last year's), `2026-12-22` and `2026-12-22 23:00`. Times are local. Anything
else is an error that names the forms.

**A failed start** no longer removes an earlier `log.jsonl` or `released.jsonl` of the same name.

## Approaches

- **A file per session folder (picked).** `work.json`, the board and the watch stay as they are.
- A `released` list in `work.json`: changes a file every command and hook shares, and it only grows.
- Keep the record, marked released: board, watch and hooks would all have to skip it; one miss and the orchestrator
  acts on a released session again.

## Limits

- After `/clear`, messages of the earlier transcript are not listed (as now). The log's entries are.
