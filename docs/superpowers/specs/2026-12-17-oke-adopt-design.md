# OKe adopt: hand a running session to the orchestrator, and the band

Date: 2026-12-17. Status: approved 2026-12-17.

## Intent

The user is partway through work in a Claude Code session they opened themselves (a plain terminal session or a
herdr tab). From now on they want the orchestrator to watch it and answer it as they would, the same as a session
`oke start` made. Today OKe only knows sessions it started itself.

Two things come with it:

- **`/oke:adopt`**: typed in the running session by the user, it makes that session an OKe work session.
- **The band**: a small animated strip above the prompt, so with one session tab open the user can tell at a glance
  whether the orchestrator is watching it. It comes back from OKe before 1.0 (removed with team mode in `bfc3f40`),
  much smaller.

## Goals

- A session the user is already working in becomes a work session with one command typed in it, without restarting it
  and without losing its context.
- From then on everything that works for a started session works for it: board row, switches, held popups, watch
  lines, `oke look`, the orchestrator's answers.
- The orchestrator judges for an adopted session from the user's own words, as for a started one.
- In any work session (started or adopted) and in the orchestrator, the band shows the session's state at a glance.

## Non-goals

- Adopting from the orchestrator ("take over that session"). The user goes to the session and types the command. A
  shortcut on the orchestrator's side can come later, and would at most tell the user to do this.
- Moving an adopted session into a new worktree. It stays where it is.
- The final character art. This change brings the band and its animation back with the old disco character; a simpler
  character that still reads at the small size comes later.
- Themes other than disco (slime, mushroom and so on).

## Anti-goals (a failure even if it works)

- A session obeying the orchestrator without the user having said so in that session. The delegation must reach the
  model as the user's own turn.
- OKe editing a settings file of the user's to make adoption work (that is always the user's call).
- A band that gets in the way: it takes a fixed small height and never grows with the number of sessions.

## Constraints found in the code

- `work.caller()` (`oke/bin/work.py`) already tells a work session by `OKE_WORK` or by its `session` id in
  `work.json`. `watch.row_of()` matches a `claude agents` row by name or by `sessionId`. So a record with the
  session's id is enough for the hooks and the watch; an adopted session has no `OKE_WORK` and is known by id only.
- A started session gets `crossSessionInbound: accept` and `OKE_WORK` from a per-session settings file at launch.
  A running session cannot get either afterwards.
- A started session gets its name from `--name`. An adopted one keeps whatever name it had; the board mod
  (`oke/hooks/board.tsx`) already renames the orchestrator's session with `$.command.run({command: 'rename'})`, which
  lands once the session is idle.
- On the developer's machine the installed `oke@oke` is disabled at user scope to avoid a double load. In a session
  without OKe loaded, `/oke:adopt` does not exist. Users install OKe at user scope (README), so their sessions have it.
  Testing uses a fresh Claude config dir with OKe enabled.
- `/clear` gives a session a new id. For the orchestrator that ends the role silently; for an adopted session it ends
  the adoption the same way (the record's id no longer matches).

## Approaches considered

- **A. A plain slash command, `oke/commands/adopt.md` (chosen).** Its text enters the session as the user's turn, so
  the delegation line is the user's own word. The model then runs `oke adopt`. The mod renames the session and draws
  the band. Cost: one model turn.
- **B. A mod-handled command.** Instant and no model turn, but the model never hears of the delegation from the user;
  anything the mod injects does not read as the user's own input. Rejected: the trust is the point.
- **C. Adopt from the orchestrator.** No trip to the session, but the session would hear of the delegation from the
  orchestrator itself, which it has no reason to trust, and the session has to be picked out of `claude agents`.
  Rejected for now (see non-goals).

## Design

### `/oke:adopt <name> [note]`

`oke/commands/adopt.md`, typed by the user in the session to hand over. Its prompt:

1. The delegation line, the same text as `launch.DELEGATION` (so it does not drift, the command text says the same
   words; a test checks they match).
2. The user's note, if any, as it is.
3. The working lines a started session gets, minus what does not fit a running session: ask what you need to ask
   the way you would ask a person, and wait for the answer; file tools outside `<git top or folder>` stay the user's.
   It does not tell the session to start following superpowers: it goes on in whatever flow it was in. (Our call:
   the switches and held popups only help a session that asks, and forcing a flow change mid-work would disturb it.)
4. An instruction to run `sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" adopt <name> [--note-file <f> | --note "<text>"]` and
   report its one-line result, then go on with the work as before.

### `oke adopt` (Python)

In `oke/bin/`, beside `launch.start`:

- Who: `CLAUDE_CODE_SESSION_ID` from the environment. Refused without it, refused when `OKE_WORK` is set (already a
  started work session), refused when the id is the orchestrator's.
- Name: same rule as `start` (`work.NAME`), and not taken (a record, or a running session by that name other than this
  one). Adopting the same session again under the same name updates its note; under another name it is refused
  ("already adopted as X"). One exception to "taken": an **adopted** record whose session no longer runs (for example
  after `/clear` or a resume gave the session a new id) is replaced by the new adopt. (Our call: the simplest way back
  after `/clear`; until then the board shows that row as stopped. No SessionStart hook: its input does not carry the
  old id.)
- Record: `work.new_record` with `request` = the note, or `(adopted)` without one (it is what `oke sessions` prints:
  the full text lives only in `request.md`; our call), `path` and `cwd` = the session's current folder,
  `repo` = its git top (or None), `worktree` = None, `session` = the id, `agent` = the name, `adopted` = true,
  `runtime` = `herdr` with `pane` = `HERDR_PANE_ID` when inside herdr, else `interactive`, switches from the defaults.
- Request: `$OKE_HOME/work/<name>/request.md`, written once at adopt time:
  - the note, if any, under a line saying it is what the user said when handing over;
  - then every message the user typed in this session so far, in order, as they are (from the transcript:
    `transcript.find(session_id)`, user entries that are typed text, not tool results, not command expansions, not
    peer messages, not sidechains).
- `crossSessionInbound`: read the effective value (managed, project local, project, user settings, as
  `launch.installed` reads `enabledPlugins`). When it is not `accept`, adopt still goes through and its output adds one
  line: messages from the orchestrator will ask before they reach this session, and where to set it. OKe never
  writes the setting.
  - To check first (in a fresh config dir with `crossSessionInbound` unset): what the receiving session shows for a
    held peer message, and whether it offers to allow that sender from then on. The line's wording follows what is
    found (one approval after adopting, or setting `accept`). Held popups are not affected: they go through the hook
    and `~/.oke`, not messages.
- Output: one line, `adopted <name>` plus the inbound line when needed. `--json` for the mod and tests.

### Where the worktree boundary is

The hooks hold only permissions inside the session's worktree (`hooks.outside_worktree`). For an adopted session
without a worktree the boundary is its git top, else its folder. The permission hook already falls back to `cwd` when
there is no worktree; adopt sets `cwd` to the git top when there is one.

### Name

The board mod, on each tick, checks whether `work.json` has a record whose `session` is this session's id and
`adopted` is true. If so, and the session's name is not the record's name, it asks `rename` once (the same guard as
the orchestrator's: one pending rename at a time, retried on the next tick). Started sessions already carry their name.
The mod cannot read the session's name: it remembers the adoption it named the session for (name and the record's
`started`), so each new adoption gives the name again, however it was asked for (the session may have been renamed
since, as the orchestrator or with `/rename`).

### Other commands on an adopted session

- `oke look`, `answer`, `switch`, `sessions`, `board`: unchanged; they work from the record and the `claude agents`
  row matched by id.
- `oke attach`: for `interactive` it says the session is the user's own terminal (no attach line); for `herdr` it
  focuses the pane as for a started one.
- `oke close` (run only when the user tells the orchestrator to close a session): it does what was said, for an
  adopted session too. A `herdr` one has its pane closed, as for a started one. An `interactive` one cannot be stopped
  by OKe: `close` stops nothing and says, in one line, that this is the user's own terminal session and to end it
  there. `launch.close` branches on `adopted` before it picks a runtime (`interactive` would otherwise fall through to
  `BgRuntime` and try `claude agents` on it). As today, `close` keeps the record (the board shows it stopped).
- `oke release <name>` (new; for any work session, started or adopted): the session leaves OKe and keeps running.
  It releases the session's held popups first (they show to the user at once), then removes the record from
  `work.json`. The files under `work/<name>/` stay (log, request); a later start or adopt of that name writes over
  `request.md`. With no record the band disappears from that session and the watch, hooks and board leave it alone; a
  started session's `OKE_WORK` without a record holds nothing (`any_switch` is false). The orchestrate skill and the
  README list it beside `close`: "stop watching X" or "let me take X back" means release.

### The band

Drawn by the board mod in `ui.render` of `AbovePrompt`, in the orchestrator's session and in every work session
(started or adopted). Nothing in any other session.

- **Layout:** one `Raster` of the character on the left, one line of text beside it on the band's first row. Fixed
  height: the character's rows. Nothing else in the band (no list of sessions: the board has that).
- **Size:** `band_size` in `~/.oke/config.json`: `small` (4x4 px, 2 rows), `medium` (6x6 px, 3 rows, the default),
  `large` (8x8 px, 4 rows). Square sprites at each size. `off` hides the band.
- **Characters:** square sprites (the old 12-wide frame's spark columns 10-11 are dropped, so the band is as wide as
  the character), letters as in the old palette (`p` headphones, `c` body, `v` visor, `w` white, `m` mouth):

  ```
  large 8x8                                medium 6x6                       small 4x4
  .pppppp. p.cccc.p pccccccp pvwvvwvp      .pppp. p.cc.p pwvvwp             .pp. pwwp
  .cccccc. .ccmmcc. .cccccc. .c....c.      .cccc. .cmmc. .c..c.             cmmc c..c
  ```

  Busy frames: the sprite, then the sprite moved down one pixel (top row empty). Idle: the same, at half speed. Orchestrator in lavender (`c`), work sessions in the old PM's blue (`e`). The art is
  known to be weak at `small`; it is replaced later without touching the band code.
- **Animation:** frames every 400 ms through `$.ui.blit` as before; a two-frame bob while busy, slower while idle.
- **Text and states** (a work session):
  - watching: a switch is on and the orchestrator's watch runs, e.g. `login-fix ♫ orchestrator watching · before on · after off`
  - resting: both switches off, e.g. `login-fix ☾ yours (switches off)`
  - no orchestrator: a switch is on but the watch does not run, e.g. `login-fix ✗ no orchestrator watching`
  - the orchestrator: `oke-orchestrator ♫ watching · N sessions switched on`, or `☾` when none is on.
- The state comes from `oke board --json`, which the mod already runs every 10 s in the orchestrator; a work session's
  mod asks for its own row only (a cheaper `oke band --json` or `board --json` filtered, builder's call).

### Config and README

- `core.load_config` gains `band_size` (default `medium`).
- README (English and Korean): a `/oke:adopt` section beside "Starting sessions"; a "Configuration" section with a
  `config.json` example carrying every key:

  ```json
  {
    "ask_wait_seconds": 300,
    "permission_mode": null,
    "band_size": "medium"
  }
  ```

  with one line per key. The skill `orchestrate/SKILL.md` says adopted sessions exist, have no worktree of OKe's, and
  that `request.md` holds the user's own messages.

## Testing

- Python unit tests beside the existing ones: adopt refusals, record fields, request.md from a fixture transcript
  (typed text only), the inbound line, close of an adopted session.
- Mod tests in `board.test.tsx`: rename of an adopted session, band states and sizes.
- An end-to-end run in a fresh Claude config dir with OKe enabled: open a session, work a little, `/oke:adopt`, turn
  `before` on, see the orchestrator answer a popup.

## Left to the builder

- The exact transcript filter for "typed by the user" (`transcript.py` has the entry readers).
- Whether the band's per-session look is a new `oke band --json` or a filtered board.
- The medium and small sprite frames beyond the previews.
