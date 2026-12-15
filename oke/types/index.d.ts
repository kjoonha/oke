export type BoardNode = {
  agent: string
  role: string
  status: string
  board: string
  /** US dollars the agent's session has cost, from its usage.json; null before its first turn. */
  cost?: number | null
  /** The agent's own task list (TaskCreate/TaskUpdate/TodoWrite), from its todos.json. */
  todos: Todo[]
}

/** One task: pending, in_progress or completed. `id` is TaskCreate's, absent for TodoWrite. */
export type Todo = { id?: string; content: string; status: string }

export type BoardJob = {
  job: string
  phase: string
  /** Its job PM's node (named after the job); empty before the job PM starts. */
  agents: BoardNode[]
  /** The job size the PM chose: small, normal or large. */
  size?: string
  /** The `## User's words` of the job's intake.md, on one line. */
  words?: string
  /** Where the job is, in plain words: planning, working, ... */
  step: string
  /** The first line of its intake.md `## Desired result`. */
  summary?: string
  /** What an open job does now, on one line: its PM's task in progress, or its `## Now` line. */
  now?: string
  /** A done job's result: the `## Summary` of its PM's done report. */
  result?: string
  /** All its steps, in the order the user meets them: design (when it has one), plan, work, review (not a small
   * job), handover, done; an answer: plan, answer, done. */
  steps: string[]
  /** The index in `steps` of the one it is on. */
  at: number
  /** What the job waits on the user for (`oke pending` kind), null when nothing. */
  pending: string | null
  /** A done job OKe archived: its card stays until the user clears it (`oke job dismiss`). */
  archived?: boolean
  /** The folder name of the job's path, or `path?` while its PM has not set it. */
  path?: string
  /** When its current step began (epoch seconds): the board shows how long it runs. */
  since?: number | null
  /** Its PM is blocked by an OKe rule (`rule:` in its report), not by a dialog. */
  oke_rule?: boolean
  /** Its PM's worker and reviewer subagents, running or ended, oldest first (`started`, `ended`: epoch seconds). */
  crew?: { role: string, running: boolean, started?: number | null, ended?: number | null,
    /** what it was given to do (its Agent call's description), and what it does now (its task in progress) */
    task?: string | null, now?: string | null }[]
  /** What the user put off for it ("later"): design, plan or handover; OKe asks it no more. */
  later?: string | null
  /** How many subagents its job PM runs now (workers, a reviewer, research), from its job's rows in OKe (`job subagent`). */
  subagents?: number
  /** A done job's handover: waiting (the user is asked), later (they decide later), or the choice in progress. */
  handover?: string | null
  /** The user said not to ask for this job (`job auto`). */
  auto?: boolean
  /** What its worker and reviewer noted in their board.md: [kind (decide, blocked, check), text, by]. */
  notes?: [string, string, string][]
  /** When the user last spoke to its PM or a subagent directly (`oke job note`), epoch seconds. */
  note?: number
}

/** A role's line: its jobs (a role has no session of its own: each job has its job PM). */
export type BoardPm = { name: string; key: string; jobs: BoardJob[] }

/** One work session's row on the board (`oke board --json`, bin/board.py). */
export type BoardRow = {
  name: string
  /** stopped > waiting > done > working, the first that holds. Known gap: an AskUserQuestion popup at level 1
   * (no ask is held) shows idle in herdr, so it is waiting only when the last message ends with a question mark. */
  state: 'working' | 'waiting' | 'done' | 'stopped'
  /** waiting: the ask's first line, "waiting at a dialog", or (by a question mark) the last message's last non-empty
   * line; done: the last message's first line; stopped by an error: its first line (80 characters at most). */
  line: string
  level: number
  handoff: boolean
  /** Set by the check after a macro: the worktree holds uncommitted changes. */
  warning: string | null
  runtime: string | null
  /** How many of the orchestrator's answers were guesses. */
  guesses: number
}

/** The board's top line: whether an orchestrator runs, and the defaults of new sessions. */
export type BoardHeader = { orchestrator: 'alive' | 'none'; defaults: { level: number; handoff: boolean } }

declare module 'claude-code' {
  interface PluginState {
    oke: {
      board: Shaped<BoardPm[]>
      /** The board mod's last `oke board --json`. */
      work: Shaped<{ header: BoardHeader, rows: BoardRow[] }>
      /** The board mod's state per work session at its last look, so a change notifies once. */
      seen: Shaped<Record<string, string>>
      expanded: Shaped<string[]>
      todos: Shaped<Todo[]>
      /** Whether the band's folded job rows are open. */
      bandOpen: Shaped<boolean>
      /** The board's PM sections the user folded, by name. */
      folded: Shaped<string[]>
      /** The `job:seq` assignments this agent had answered at its last task boundary. */
      answered: Shaped<string[]>
      /** This agent's role and folder, kept across a hot reload so the guards hold before the first tick. */
      who: Shaped<{ role: string, folder: string | null, named: boolean } | null>
      /** Done jobs whose sparks still fly on the board, by when they stop (epoch ms). */
      cheer: Shaped<Record<string, number>>
      /** A job PM's worker and reviewer subagents' secret keys, by subagent id (their `--by`). */
      keys: Shaped<Record<string, string>>
      /** This session's subagents' types, by subagent id (the newest 200), as agent.spawn gave them. */
      subtypes: Shaped<Record<string, string>>
    }
  }
}
