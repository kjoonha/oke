/** One work session's row on the board (`oke board --json`, bin/board.py). */
export type BoardRow = {
  name: string
  /** What the runtime reports, judged by nothing else: stopped (not running), waiting (an OKe ask is open), else
   * herdr's agent_status or `claude agents`' status: working, blocked (at a dialog), idle, done. unknown: OKe could
   * not list the running sessions (herdr or `claude agents` failed) and no ask is open. */
  state: 'working' | 'waiting' | 'blocked' | 'idle' | 'done' | 'stopped' | 'unknown'
  /** waiting: the ask's first line; idle or done: the last line of the session's last message as it is ("error: "
   * and its first line after a turn that ended in an error); otherwise empty (80 characters at most). */
  line: string
  level: number
  handoff: boolean
  /** Set by the check after a macro: the worktree holds uncommitted changes. */
  warning: string | null
  runtime: string | null
  /** How many of the orchestrator's answers were guesses. */
  guesses: number
  /** The orchestrator's last answer for the session in one line ("guess: " first for a guess; "passed a question to
   * you" for a hand-back), 80 characters at most; null before its first. */
  last_answer: string | null
}

/** The board's top line: whether an orchestrator runs, and the defaults of new sessions. */
export type BoardHeader = { orchestrator: 'alive' | 'none' | 'unknown'; defaults: { level: number; handoff: boolean } }

declare module 'claude-code' {
  interface PluginState {
    oke: {
      /** The board mod's last `oke board --json`. */
      work: Shaped<{ header: BoardHeader, rows: BoardRow[] }>
      /** The board mod's state per work session at its last look, so a change notifies once. */
      seen: Shaped<Record<string, string>>
      /** Each work session's guess count at the board mod's last look, so a new guess notifies once. */
      guessed: Shaped<Record<string, number>>
    }
  }
}
