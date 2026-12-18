/** One work session's row on the board (`oke board --json`, bin/board.py). */
export type BoardRow = {
  name: string
  /** As `claude agents` reports it: busy, idle, waiting; stopped when the session does not run; unknown when OKe
   * could not list the sessions. */
  state: 'busy' | 'idle' | 'waiting' | 'stopped' | 'unknown'
  /** What a waiting session waits for, as `claude agents` says it ("permission prompt", "input needed"...). */
  waiting_for: string | null
  /** The session's last message as it is (its transcript). */
  message: string
  /** The last non-empty line of `message` (80 characters at most). */
  line: string
  /** The first held popup in one line: its question, or "<tool> wants permission"; null when none is held. */
  held: string | null
  before: boolean
  after: boolean
  /** Whether the person's own session was adopted as a work session (not started by OKe). */
  adopted: boolean
  /** The orchestrator's last message to the session in one line: a message it sent, or its answer to a held
   * popup, whichever came last; null before its first. */
  orchestrator_said: string | null
  runtime: string | null
}

/** `oke band --session <id> --json`: one session's band, from work.json and the watch heartbeat only. */
export type BandInfo = {
  role: 'orchestrator' | 'work' | null
  name: string | null
  adopted: boolean
  state: 'watching' | 'resting' | 'unwatched' | null
  before: boolean
  after: boolean
  /** The orchestrator's band: how many sessions have a switch on. */
  watched: number
  size: 'small' | 'medium' | 'large' | 'off'
  /** Who the band shows (`band_mascot`): one of hooks/band.ts's MASCOTS. */
  mascot: string
}

/** The board's top line: whether an orchestrator runs and watches, and the switches of new sessions. */
export type BoardHeader = {
  orchestrator: 'alive' | 'none' | 'unknown'
  watching: boolean
  defaults: { before: boolean; after: boolean }
}

declare module 'claude-code' {
  interface PluginState {
    oke: {
      /** The board mod's last `oke board --json`. */
      work: Shaped<{ header: BoardHeader, rows: BoardRow[] }>
      /** The board mod's state per work session at its last look, so a change notifies once. */
      seen: Shaped<Record<string, string>>
      /** Whether this session took the orchestrator's name (`oke where --json`: orchestrator_name). */
      named: Shaped<boolean>
      /** The board rows whose message shows only its last line. */
      folded: Shaped<Record<string, boolean>>
      /** The board mod's last `oke band --session <id> --json`; null before it, or when it failed. */
      band: Shaped<BandInfo | null>
      /** The name the board mod last gave this session as an adopted work session; null before. */
      workName: Shaped<string | null>
    }
  }
}
