export type BoardNode = {
  agent: string
  role: string
  status: string
  pane: string | null
  report: string | null
  /** The `expect:` of a waiting report whose wait ran past 1.5x it; null otherwise. */
  overdue?: string | null
  board: string
  /** Minutes a PM with an open job has shown no sign of life, once past `quiet_minutes`. */
  quiet?: number | null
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
  agents: BoardNode[]
  /** The job size the PM chose: small, normal or large. */
  size?: string
  /** The `## User's words` of the job's intake.md, on one line. */
  words?: string
  /** Where the job is, in plain words: planning, working, ... */
  step?: string
  /** The first line of its intake.md `## Desired result`. */
  summary?: string
  /** What an open job does now, on one line: its PM's task in progress, what it waits on, or its `## Now` line. */
  now?: string
  /** A done job's result: the `## Summary` of its PM's done report. */
  result?: string
  /** All its steps (plan, work, review; an answer: plan, answer). */
  steps?: string[]
  /** The index in `steps` of the one it is on. */
  at?: number
  /** What the job waits on the user for (`oke pending` kind), null when nothing. */
  pending: string | null
  /** A done job OKe archived: its card stays until the user clears it (`oke job dismiss`). */
  archived?: boolean
  subagent?: boolean  // the PM waits on a background subagent for it (no pane of its own)
  /** The folder name of the job's path, or `path?` while its PM has not set it. */
  path?: string
  /** When its current step began (epoch seconds): the board shows how long it runs. */
  since?: number | null
  /** Its PM is blocked by an OKe rule (`rule:` in its report), not by a dialog. */
  oke_rule?: boolean
  /** Its worker and reviewer sessions: a node each in the org chart, which goes to it. */
  sessions?: { role: string; agent: string; runtime: string; alive: boolean }[]
  /** A done job's handover: waiting (the user is asked), later (they decide later), or the choice in progress. */
  handover?: string | null
  /** The user said not to ask for this job (`job auto`). */
  auto?: boolean
  /** The task list its worker keeps (its reviewer's while it reviews): `at` when it last changed, epoch seconds. */
  flow?: { by: string; tasks: Todo[]; at?: number | null } | null
  /** What its worker and reviewer noted in their board.md: [kind (decide, blocked, check), text, by]. */
  notes?: [string, string, string][]
  /** When the user last spoke to its PM or a subagent directly (`oke job note`), epoch seconds. */
  note?: number
}

export type BoardPm = { name: string; key: string; pm: BoardNode | null; jobs: BoardJob[] }

/** When an agent's herdr status last changed, for the elapsed time shown beside it. */
export type Since = { status: string; at: number }

declare module 'claude-code' {
  interface PluginState {
    oke: {
      board: Shaped<BoardPm[]>
      expanded: Shaped<string[]>
      since: Shaped<Record<string, Since>>
      todos: Shaped<Todo[]>
      /** Whether the band's folded job rows are open. */
      bandOpen: Shaped<boolean>
      /** The board's PM sections the user folded, by name. */
      folded: Shaped<string[]>
      /** The `job:seq` assignments this agent had answered at its last task boundary. */
      answered: Shaped<string[]>
      /** This agent's role and folder, kept across a hot reload so the guards hold before the first tick. */
      who: Shaped<{ role: string, folder: string | null, named: boolean } | null>
      /** The secret the mod passes to the oke calls that record the user's own decisions (in memory only), and
       * whether oke.py holds it. */
      token: Shaped<{ token: string, held: boolean } | null>
      /** A PM's work and review subagents by id, kept across a hot reload. */
      subagents: Shaped<Record<string, { job: string, type: string, target?: string | null }>>
      /** The id of the module copy that runs now: an older copy's wait hands its result over. */
      live: Shaped<string>
      /** Done jobs whose sparks still fly on the board, by when they stop (epoch ms). */
      cheer: Shaped<Record<string, number>>
      /** What a plain session's PM learned (`oke learned --session <id> --json`); null: not bound. */
      learned: Shaped<{ pm: string, today: number, cost: number, notice: string,
        lines: { text: string, forget: string, removed: boolean }[], memory?: { chars: number, cap: number } | null } | null>
      /** Whether the band's learned lines are open. */
      learnedOpen: Shaped<boolean>
    }
  }
}
