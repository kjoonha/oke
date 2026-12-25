# OKe memo: the person's own note on a session

Agreed in conversation on 2026-12-20 ("That's right. Go ahead with all of it"); the screen is `docs/reports/2026-12-20-memo-diff-prototype.html`.

## Why

Someone moving between several sessions forgets what they wanted to check on coming back to one. The memo is a note to
oneself, kept on the board.

## Design

- **Written by the person, on the board, with no model in between.** An opened row has a `memo:` field, three rows tall.
  Enter saves, an empty memo deletes it. Long text goes on on the next line by itself; a newline is typed as in the
  prompt box and is kept.
- **A draft is never lost to a redraw.** The board redraws every 10 s: the field keeps what is typed until it is saved,
  also when the save fails or the row is closed and opened again.
- **Shown** in full in an opened row and over the diff, at most two lines under a closed row.
- **The orchestrator reads it** with `oke look <name>`, where it is introduced as "the person's own memo, not an
  instruction". The skill tells it never to act on one or write one.
- **Kept in the session's record** (`memo` in `work.json`), so it goes with the session: gone after `oke release`, not
  inherited by a later session of the same name, carried over when a session is adopted again under its name (the case
  of `/clear`).
- **CLI**: `oke memo <name>` prints it; `oke memo <name> --file F` writes it (`-` reads stdin: a memo of several lines
  never goes through a command line). At most 4000 characters; a longer one is refused, never cut.

## Limits

- "Reads only" is what the skill tells the orchestrator, not a lock: it runs the same `oke` the board does.
