# OKe: a work session stays one across `/clear`

Date: 2026-12-23. Status: approved 2026-12-23.

## Intent

`/clear` gives a session a new id, and OKe's record names the old one. So an adopted session loses its band and its
connection, and a session released from the name `oke start` gave it, then adopted under another, falls back to the old
name (`OKE_WORK`). After this change the record follows the session through `/clear`.

## Measured (Claude Code 2.1.357)

- `/clear` runs `SessionEnd` (`reason: clear`, the old id), then `SessionStart` (`source: clear`, the new id). Both get
  the same `CLAUDE_PID`.
- `SessionEnd` hooks have 1.5 s in all; a plugin hook's `timeout` does not raise it. A shell line takes about 0.1 s
  here, a Python hook about 0.2 s.
- That `SessionStart` comes after the `SessionEnd` hooks is what was seen; the documentation does not promise it.

## Approaches

- **A. Two hooks that hand the old id over (picked).** Exact: the old id is the one that was cleared.
- **B. The process id on the record.** After a `/resume` inside the process, the `/clear` of another conversation would
  take the record.
- **C. The mod sees the id change.** It looks every 10 s; a popup in between is missed.

## Design

1. `SessionEnd`, matcher `clear`: `bin/clear-end` (shell only, no Python) keeps the hook input in
   `$OKE_HOME/clear/<CLAUDE_PID>`. Nothing without an OKe home or a `CLAUDE_PID`.
2. `SessionStart`, matcher `clear`: the record with the old id gets the new one, and the file is deleted. No file, one
   older than 60 s, or one that cannot be read: nothing changes (as before this change).
3. The old id is kept in the name's `released.jsonl`, marked `cleared`, so `oke decisions` still reads what was said
   before the `/clear`. Marked, it is not released: a started session that `/resume`s it is still that work session.
   A release lets go of the cleared ids too, and a released session stays released under its new id.
4. A request `oke start` could not deliver, but that has reached the session since, stays delivered: the new transcript
   is empty.

## Limits

- `/clear` empties the conversation, so the line that said the orchestrator speaks for the person is gone from it. The
  band, the switches and held popups go on; a message from the orchestrator may not be taken as the person's word. No
  hook types that line again: the delegation must be the person's own input. Started sessions are the same.
- `CLAUDE_PID` needs Claude Code 2.1.214. Without it, `/clear` does what it did before.
- The orchestrator's own `/clear` still ends its role.
- An adopted session that `/clear`s and then `/resume`s the earlier conversation is not adopted there: the record is on
  the new one. `/oke:adopt` under the same name takes it back.
- The board's last word of the orchestrator starts over after `/clear`, with the conversation.
