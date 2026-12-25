/** One work session's row on the board (`oke board --json`, bin/board.py). */
export type BoardRow = {
  name: string
  /** As `claude agents` reports it: busy, idle, waiting; stopped when the session does not run; unknown when OKe
   * could not list the sessions; queued when it has yet to start (`oke start --after`). */
  state: 'busy' | 'idle' | 'waiting' | 'stopped' | 'unknown' | 'queued'
  /** Whose turn it is: needs_you (only the person will answer), orchestrator (a switch is on, the orchestrator
   * watches and the session waits on it), working (busy), queued (it starts once
   * another's work is merged), done (not running). The board groups by it. */
  group: 'needs_you' | 'orchestrator' | 'working' | 'queued' | 'done'
  /** What a waiting session waits for, as `claude agents` says it ("permission prompt", "input needed"...). */
  waiting_for: string | null
  /** The session's last message as it is (its transcript). */
  message: string
  /** The last non-empty line of `message` (80 characters at most). */
  line: string
  /** The first held popup in one line: its question; for a permission, the tool and what it would run ("Bash: npm
   * install x", "Edit: src/app.py"), or "<tool> wants permission"; null when none is held. */
  held: string | null
  answer: boolean
  ship: boolean
  /** Whether the person's own session was adopted as a work session (not started by OKe). */
  adopted: boolean
  /** The orchestrator's last message to the session in one line: a message it sent, or its answer to a held
   * popup, whichever came last; null before its first. */
  orchestrator_said: string | null
  /** When it said it, in seconds since the epoch; null when unknown. */
  said_at: number | null
  /** Since when a session that needs you has waited (its transcript: its last assistant entry, or a later
   * interruption), in seconds since the epoch; null in every other group and when unknown. */
  waiting_since: number | null
  /** What it asks its person: a dialog no hook holds. */
  asks?: string[]
  /** It ended in the middle of its work: `oke resume` goes on with it. */
  cut_off?: boolean
  runtime: string | null
  /** The person's own memo on the session, its lines as typed; null when there is none. */
  memo: string | null
  /** Whether `oke diff` can show what the session changed: OKe started it, in a git repository. */
  diff: boolean
  /** The other sessions that changed the same files, and which (20 at most). */
  overlaps: { name: string; files: string[] }[]
  /** Tokens it used: written, read, and read from the cache; null when none. */
  usage: { out: number; in: number; cached: number } | null
}

/** One file of `oke diff <name> --json` (bin/diff.py). */
export type DiffFile = {
  path: string
  /** Its name before, when it was renamed. */
  old: string | null
  /** git's letter: M, A, D, R, T. */
  status: string
  /** Lines added and removed; null for a binary file. */
  added: number | null
  removed: number | null
  /** Whether its last change is in a commit. */
  committed: boolean
}

/** A file's hunks (`oke diff <name> --patch --json`); `cut` when lines were left out. */
export type DiffPatch = { path: string; patch: string; cut: boolean }

/** The diff shown in the board's place. */
export type DiffView = {
  name: string
  /** `oke diff <name> --json`; null until it is there. */
  summary: { base: string; head: string; to: string; files: DiffFile[]; notices?: string[] } | null
  /** Why there is none. */
  error: string | null
  /** The files shown open, by path. */
  open: Record<string, DiffPatch>
}

/** `oke band --session <id> --json`: one session's band, from work.json and the watch heartbeat only. */
export type BandInfo = {
  role: 'orchestrator' | 'work' | null
  name: string | null
  adopted: boolean
  /** A work session's: when its record was made, anew at each adoption. */
  started?: string | null
  state: 'watching' | 'resting' | 'unwatched' | null
  answer: boolean
  ship: boolean
  /** The orchestrator's band: how many sessions have a switch on. */
  watched: number
  size: 'small' | 'medium' | 'large' | 'off'
  /** Who the band shows (`band_mascot`): one of hooks/band.ts's MASCOTS. */
  mascot: string
  /** The colors of the board and of the band's line (`theme`): auto, light or dark. */
  theme: string
}

/** The background the terminal has (null while nothing tells), the one Claude Code's own theme is made for, and whether
 * the terminal itself ever told its own. */
export type Seen = { terminal: 'light' | 'dark' | null; claude: 'light' | 'dark'; told: boolean }

/** The board's top line: whether an orchestrator runs and watches, and the switches of new sessions. */
export type BoardHeader = {
  orchestrator: 'alive' | 'none' | 'unknown'
  watching: boolean
  defaults: { answer: boolean; ship: boolean }
  /** `theme` and `band_mascot` from config.json: the board draws with them. */
  theme: string
  mascot: string
  /** What shows a diff (`diff_tool`): the board itself, or a program `oke diff <name> --open` starts. */
  diff_tool: 'board' | 'gitk' | 'git gui' | 'command'
}

declare module 'claude-code' {
  interface PluginState {
    oke: {
      /** The board mod's last `oke board --json`. */
      work: Shaped<{ header: BoardHeader, rows: BoardRow[] }>
      /** Whether this session took the orchestrator's name (`oke where --json`: orchestrator_name). */
      named: Shaped<boolean>
      /** The board row shown open, its whole message and its buttons; null when none is. */
      opened: Shaped<string | null>
      /** How often a memo was sent from the board: the key of its field. */
      memoSaves: Shaped<number>
      /** The diff shown in the board's place; null while the board shows. */
      diff: Shaped<DiffView | null>
      /** Whether the board shows the switches new sessions start with. */
      showDefaults: Shaped<boolean>
      /** Whether the board shows the sessions that are closed. */
      showClosed: Shaped<boolean>
      /** The board mod's last `oke band --session <id> --json`; null before it, or when it failed. */
      band: Shaped<BandInfo | null>
      /** The adoption (name and time) the board mod last named this session for; null before. */
      workName: Shaped<string | null>
      /** Whether what is behind the text is light or dark: in this session's terminal, and in Claude Code's theme. */
      seen: Shaped<Seen>
      /** What the board's pane was last opened with behind it; null before. */
      paneBg: Shaped<string | null>
    }
  }
}
