# OKe decisions: what the orchestrator answered, and to what

Approved by the user on 2026-12-20, in conversation.

## Why

With auto-answer on, the orchestrator decides and the person is responsible. Today `work/<name>/log.jsonl` keeps the
answer (`"text": "allow"`) but not the question, and the held question's file is removed once it is answered. The
person cannot check afterwards what was allowed.

## Goals

1. Every answer to a held popup, and every popup left to the person, is logged with what it was about.
2. `oke decisions <name>` lists one session's decisions, oldest first: held popups and the orchestrator's plain messages.
3. The board's last word says what was allowed, not only `allow`.

## Not goals

- No summary by a model. No file contents in the log. No pane or button for the list now.
- No repair of old log entries: they show without a question.

## Design

**Log entry.** The fields there are stay (`at`, `ask`, `text`, `release`); two are added:
- `kind`: `permission` or `question`.
- `about`: one line. A permission: `<tool>: <the first line of its command, file, url, path or pattern>`, or
  `<tool> wants permission`. A question: its text; several joined by ` / `. At most 200 characters.

**`oke decisions <name> [--json]`.** One line each, the CLI's language being English:

```
12-20 14:02  permission  Bash: npm install csv-stringify -> allow
12-20 14:10  question    Which CSV encoding? -> UTF-8 with BOM
12-20 14:25  message     Approach A or B? -> Go with A.
12-20 14:31  permission  Bash: git push --force -> left to you
```

- A message comes from the session's transcript (a peer message of `oke-orchestrator`); its question is the last line
  of the session's last message before it.
- Times are local. Entries of an earlier session of the same name show too: the date tells them apart.
- With `--json`, one JSON list of `{at, kind, about, text, release}`; `about` is null when it is not known.

**Board.** The orchestrator's last word becomes `allowed <about>`, `denied <about>`, `answered <about>: <text>` or
`left to you: <about>`, cut to 80 characters. An entry with no `about` reads as it does today.

## Approaches

- **Log and transcript joined (picked).** The log alone misses the plain messages; the transcript alone does not say
  which popups were left to the person.
- Log only: simpler, but most approvals of a design or a plan are plain messages.
- Transcript only: no new fields, but a released popup leaves no trace of the orchestrator's choice.

## Limits

- A secret inside a command's first line lands in the log, on the person's own machine. The guide says so.
- After `/clear` the transcript has a new id: messages before it are not listed. The log's entries are.
