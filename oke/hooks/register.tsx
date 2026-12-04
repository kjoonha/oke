// OKe mod: a thin shell around bin/oke.py. It ticks the watcher every 10 s
// (orchestrator and PM only), resubmits a turn that ended on an API error after
// the delay oke.py decides, types the agent's own inbox in once its turn ended,
// and draws the /oke:board pane. All decisions live in oke.py, where they are
// tested against a fake herdr.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { BoardJob, BoardNode, BoardPm, Since, Todo } from '../types'

const PANE = 'oke-board'
const TICK_MS = 10_000
const UNKNOWN_EVERY = 6 // ticks: a session that is not (yet) an OKe agent is checked every 60 s
// a plain session opened the board: it looks every tick and asks for every PM's jobs
let boardShown = false
const board = atom({ plugin: 'oke', key: 'board' } as const, [] as BoardPm[], { shape: 'board-3' })
// open rows of the board: an agent by its name, a job as `job:<name>`
const expanded = atom({ plugin: 'oke', key: 'expanded' } as const, [] as string[], { shape: 'expanded-1' })
const since = atom({ plugin: 'oke', key: 'since' } as const, {} as Record<string, Since>, { shape: 'since-1' })
const todos = atom({ plugin: 'oke', key: 'todos' } as const, [] as Todo[], { shape: 'todos-1' })
const answeredSeen = atom({ plugin: 'oke', key: 'answered' } as const, [] as string[], { shape: 'answered-1' })
const bandOpen = atom({ plugin: 'oke', key: 'bandOpen' } as const, false as boolean, { shape: 'band-open-1' })
// what this plain session's PM learned, as `oke learned --session <id> --json` printed it; null: not bound
type Learned = { pm: string, today: number, cost: number, notice: string, lines: { text: string, forget: string, removed: boolean }[],
  memory?: Memory | null }
/** A PM's memory.md: its characters and its cap. */
type Memory = { chars: number, cap: number }
const learned = atom({ plugin: 'oke', key: 'learned' } as const, null as Learned | null, { shape: 'learned-1' })
// done jobs whose sparks fly on the board, by when they stop ($.clock ms): set as a tick sees a job finish
const cheer = atom({ plugin: 'oke', key: 'cheer' } as const, {} as Record<string, number>, { shape: 'cheer-1' })
const learnedOpen = atom({ plugin: 'oke', key: 'learnedOpen' } as const, false as boolean, { shape: 'learned-open-1' })
// the PM's learned lines the open band lists
const LEARNED_SHOWN = 5
// the board's PM sections the user folded, by name
const folded = atom({ plugin: 'oke', key: 'folded' } as const, [] as string[], { shape: 'folded-1' })
// the role survives a hot reload here: until the first tick, the guards below depend on it
const who = atom({ plugin: 'oke', key: 'who' } as const, null as { role: string, folder: string | null, named: boolean } | null, { shape: 'who-2' })
// a PM's work and review subagents (jobSubagents), kept across a hot reload so its guards hold before the first tick
const subagentsKept = atom({ plugin: 'oke', key: 'subagents' } as const, {} as Record<string, JobSubagent>,
  { shape: 'subagents-1' })
// the module that runs now: a wait an older copy started (before a hot reload) hands its result to the file

// Module state starts over on a reload; session.start runs again then.
let pane: string | undefined
/** This Claude session's id: OKe matches the agent by it when herdr knows no session. */
let sessionId: string | undefined
let role: string | null = null
let named = false  // role and folder came from the first prompt, not yet from oke
let folder: string | null = null
let home: string | null = null
// [real path, the path OKe names] of OKe's folders a symbolic link leads elsewhere (tick)
let aliases: [string, string][] = []
let theme: string | null = null  // config.json `theme`: the band's characters
let statusOn = true  // config.json `statusline`: OKe's row on the status line
let icons = 'emoji'  // config.json `icons`: emoji, nerd or plain
// a worker's or reviewer's session (no role of its own): the job folder its launch named, where its task list goes
let childFolder: string | null = null
// a PM's own memory.md and what it learned today (tick), for the status line
let pmStats: { memory?: Memory | null, today?: number } | null = null
let statusDrawn = false  // the status line carries OKe's row: the band leaves its own status line out
let bandId: string | null = null
let mood: Mood = 'rest'
let frame = 0
let python: string | null = null
let eventsOffset: number | null = null
let ticking: Promise<void> | null = null  // the tick in flight
let attempt = 0
let lastError = ''
let pending: { cancel: () => void } | null = null
let job: string | null = null
let seq: number | null = null
let agentName: string | null = null
// false once the main loop's turn ended, true from the next prompt; null after a reload
// (unknown: the waits deliver as before until the next turn ends)
let inTurn: boolean | null = null
let reviewerModel: string | null = null  // `models.reviewer` (tick): every review subagent runs on it
// a PM's work and review subagents by id: their job, type and (a reviewer's) review assignment. Kept in
// OKe's state too (`oke job subagent`), so a reload of the mod knows them again from tick
export type JobSubagent = { job: string, type: string, target?: string | null, ended?: boolean }
const jobSubagents = new Map<string, JobSubagent>()
// a PM's open jobs (tick): where each works, its phase and the plan's Check command
export type JobInfo = { cwd: string | null, phase: string }
let jobInfo: Record<string, JobInfo> = {}
// a PM's subagents by id: the job each works for (its prompt named it), whose usage.csv gets its turns
const usageJobs = new Map<string, string>()

/** The `[job #seq]` tags in a message a PM sent: the `oke job tell` lines it carried. */
export function sentTags(text: string): Array<[string, number]> {
  return [...text.matchAll(/\[([a-z0-9][a-z0-9-]*) #(\d+)\]/g)].map(m => [m[1], Number(m[2])] as [string, number])
}

/** A PM's turn ended: OKe mails the orchestrator each `job tell` line the PM never sent itself (it keeps
 * them in state.json until a SendMessage carries them, so a reload or a death loses none). */
async function flushTold($: any) {
  if (sessionId) await okeCall($, ['job', 'tell', '--flush', '--session', sessionId])
}

/** Submit `text` as the PM's prompt. Whether the prompt went in. */
async function submitPm($: any, text: string): Promise<boolean> {
  inTurn = true
  let dropped = true
  try {
    // a refused prompt resolves with { drop }
    dropped = (await $.prompt.submit({ text }))?.drop !== undefined
  } catch {
    // dropped stays true
  }
  if (dropped) {
    inTurn = false
  }
  return !dropped
}

let taking = false
let escaped = false  // the person pressed Esc in this PM: inTurn is null until a turn or an empty prompt box says idle
let naming = false  // a tick run by takeMail to learn agentName

/** `text` with each real path of `aliases` written as the path OKe names it: a folder reached
 * through a symbolic link has two names, and the state-file guard compares OKe's. */
export function canonPaths(text: string, aliases: [string, string][]): string {
  let out = text
  for (const [real, shown] of [...aliases].sort((a, b) => b[0].length - a[0].length)) {
    for (const form of new Set([real, real.replace(/\//g, '\\')])) {
      const at = new RegExp(form.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?=[\\\\/\'"\\s]|$)', 'g')
      const to = form.includes('\\') ? shown.replace(/\//g, '\\') : shown
      out = out.replace(at, () => to)
    }
  }
  return out
}

// a PM's subagents whose prompt gets the wikis' snapshot: they start with no context of the PM's
// (a fork inherits it; the researcher and Explore need no memory)
const SNAPSHOT_TYPES = ['general-purpose', 'oke:worker', 'oke:reviewer', 'oke:planner']
const SNAPSHOT_HEAD = '## Memory snapshot'

/** Whether a PM's Agent call `e` starts a subagent that gets the wikis' snapshot in its prompt. */
export function wantsSnapshot(e: any): boolean {
  return SNAPSHOT_TYPES.includes(String(e?.subagent_type ?? 'general-purpose'))
    && !String(e?.prompt ?? '').includes(SNAPSHOT_HEAD)
}

/** The line every OKe subagent gets: how to log a problem with OKe itself (`cmd` runs `oke.py`). */
export function feedbackLine(cmd: string): string {
  return `## OKe feedback\nIf OKe itself gets in your way (a tool you needed was not given, an OKe rule or command blocked or misled you), log one line with \`${cmd} feedback --from <your role> --job <job> "<what happened>"\` (in PowerShell, put \`& \` before it) and go on with your work. Only problems with OKe, not with the task.`
}

/** Log one automatic OKe feedback line (a guard's refusal); fire and forget, never throws. */
function logFeedback($: any, kind: string, text: string, who?: string): void {
  void okeCall($, ['feedback', '--auto', kind, ...(who ? ['--from', who] : []), '-'], { stdin: text }).catch(() => {})
}

/** The prompt with the snapshot `text` (from `oke wiki snapshot`) at its end. */
export function withSnapshot(prompt: string, text: string): string {
  return prompt.includes(SNAPSHOT_HEAD) || !text.trim() ? prompt : `${prompt.replace(/\s+$/, '')}\n\n${text.trim()}\n`
}

/** The id of the subagent loop a tool call runs in, absent on the main loop. */
function loopId(e: any): string | undefined {
  return e?.agentId ?? e?.agent_id ?? undefined
}

/** The PM the user's prompt hands its request to ("calc PM", "PM calc"), else null: seen live, an
 * orchestrator told "ask the calc PM" read the code and answered itself. */
export function namedPm(text: string, names: string[]): string | null {
  for (const name of names) {
    const n = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    if (new RegExp(`(^|[^\\w-])(${n}\\s*PM|PM\\s*${n})(?![\\w-])`, 'i').test(text)) return name
  }
  return null
}

export const NAMED_PM_NOTE = (pm: string) => `\n\n(OKe: the user named PM ${pm}. Hand this request to it with `
  + '`$OKE job new`, a question too.)'

/** The job a PM's Agent call works for and the kind of subagent it starts (planner, work, review,
 * research, explore), else null: its prompt does
 * not name a job in a form OKe reads. */
export function subagentJob(type: string, prompt: string): { job: string, kind: string } | null {
  const review = reviewAssignment({ subagent_type: type, prompt })
  if (review) return { job: review.job, kind: 'review' }
  const plan = /^\s*Plan job\s+([a-z0-9][a-z0-9-]*)/i.exec(prompt)
  if (plan) return { job: plan[1]!.toLowerCase(), kind: 'planner' }
  const work = /^\s*Job\s+([a-z0-9][a-z0-9-]*)\s*:/i.exec(prompt)
  if (!work) return null
  const kind = type === 'oke:worker' ? 'work' : type === 'oke:researcher' ? 'research'
    : type === 'oke:planner' ? 'planner' : 'explore'
  return { job: work[1]!.toLowerCase(), kind }
}

/** A planning prompt with the PM's places and its other open jobs (where each works) added, unless it
 * has them. */
export function withPlaces(prompt: string, places: string[], jobs: Record<string, JobInfo>, job: string): string {
  if (!/^\s*Plan job\s/i.test(prompt) || /\bPlaces:/.test(prompt)) return prompt
  const open = Object.entries(jobs).filter(([j]) => j !== job).map(([j, i]) => `${j} (${i.cwd ?? 'no path yet'})`)
  return `${prompt.replace(/\s+$/, '')}\nPlaces: ${places.join(', ') || 'none'}. Open jobs: ${open.join(', ') || 'none'}.`
}

/** The work report in an oke:worker's answer (from its `type:` line on, fences dropped), or null
 * when it holds none: no `type` (done, question or failed) and `---` lines. */
export function workReport(answer: string): string | null {
  const text = answer.replace(/^\s*```[a-z]*\s*$/gm, '')
  const at = text.search(/^type:\s*(done|question|failed)\b/m)
  if (at < 0) return null
  const report = text.slice(at).trimEnd() + '\n'
  return /^---\s*$/m.test(report) ? report : null
}

/** Did an AskUserQuestion call come back with the user's answers? */
export function answered(ran: any): boolean {
  if (!ran || ran.deny !== undefined || ran.isError) return false
  const answers = ran.result?.answers
  return !!answers && typeof answers === 'object' && Object.values(answers).some(v => String(v ?? '').trim() !== '')
}

/** `--pane` and `--session` for oke.py's mod commands: who this agent is. */
function here(): string[] {
  return sessionId ? ['--pane', pane as string, '--session', sessionId] : ['--pane', pane as string]
}

/** `command` with `python3` before an `oke.py` path changed to `python` when `python3` does not
 * run here (missing, or the Windows Store stub). Seen live: agents told "use python if
 * python3 fails" kept calling python3, then did the job by hand. */
export function withPython(command: string, py: string | null): string {
  if (py !== 'python') return command
  return command.replace(/(^|[\s;&|(`$])python3(?=\s+["']?[^\s"']*oke\.py)/g, '$1python')
}

/** The Python that runs here, found once: python3, else python; null when neither does. */
async function findPython($: any): Promise<string | null> {
  if (python) return python
  for (const py of ['python3', 'python']) {
    try {
      const r = await $.process.run([py, '-c', '1'], { timeoutMs: 30_000 })
      if (r.exitCode === 0) return (python = py)
    } catch {
      // not on PATH: try the next name
    }
  }
  return null
}

/** What `$.process.run` gets beside the argv: `stdin`, when given. */
function runInit(mine?: { stdin?: string }): any {
  const init: any = { timeoutMs: 300_000 }
  if (mine?.stdin !== undefined) init.stdin = mine.stdin
  return init
}

/** Run `oke.py <args>` and parse its JSON line; null when it failed. */
async function oke($: any, args: string[], mine?: { stdin?: string }): Promise<any> {
  const script = `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/')
  // the name that runs `-c 1`: seen live, the Windows Store's python3 stub exited 1, so a name
  // taken from oke.py's own exit made every call fail and no session knew its role
  const py = await findPython($)
  if (!py) return null
  try {
    const r = await $.process.run([py, script, ...args], runInit(mine))
    if (r.exitCode !== 0) return null
    return lastJson(r.stdout)
  } catch {
    return null  // a timeout, or output that is no JSON
  }
}

/** The JSON a command printed last: its last line, or all of its output when that is one indented JSON
 * value (`oke pending`). Throws when neither is JSON. */
export function lastJson(stdout: string): any {
  const text = String(stdout ?? '').trim()
  try {
    return JSON.parse(text.split('\n').pop() || 'null')
  } catch (e) {
    if (text.startsWith('{') || text.startsWith('[')) return JSON.parse(text)
    throw e
  }
}

/** Run `oke.py <args>`: its exit code, last stdout line parsed (null when no JSON) and stderr. */
async function okeCall($: any, args: string[], mine?: { stdin?: string }): Promise<{ ok: boolean, out: any, err: string }> {
  const script = `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/')
  const py = await findPython($)
  if (!py) return { ok: false, out: null, err: 'no python' }
  try {
    const r = await $.process.run([py, script, ...args], runInit(mine))
    let out: any = null
    try {
      out = lastJson(r.stdout)
    } catch {
      // not JSON
    }
    return { ok: r.exitCode === 0, out, err: String(r.stderr ?? '').trim() }
  } catch (e) {
    return { ok: false, out: null, err: String(e) }
  }
}

/** A plain session's learned summary into `learned`: the PM it is bound to and what that PM learned today.
 * Nothing (not bound, no OKe, a failing CLI) clears it; it never throws. */
async function refreshLearned($: any): Promise<void> {
  // one call runs at a time; a call made meanwhile waits for it and the run goes once more, so the newest answer stays
  if (learnedRun) {
    learnedAgain = true
    return learnedRun
  }
  learnedRun = (async () => {
    do {
      learnedAgain = false
      await refreshLearnedOnce($)
    } while (learnedAgain)
  })().finally(() => { learnedRun = null })
  return learnedRun
}
/** The X of a learned fact: OKe forgets that one entry, and the line shows what was removed. */
async function forget($: any, text: string): Promise<void> {
  const pm = (await read($, learned))?.pm
  if (!pm || !(await oke($, ['forget', text, '--pm', pm]))) return $.ui.status('OKe: could not forget that')
  await refreshLearned($)
}
let learnedRun: Promise<void> | null = null
let learnedAgain = false

async function refreshLearnedOnce($: any): Promise<void> {
  if (role !== null || !sessionId) return
  try {
    let next: Learned | null = null
    if (await sessionBound($)) {
      const out = await oke($, ['learned', '--session', sessionId, '--json', '--limit', String(LEARNED_SHOWN)])
      if (out && typeof out.pm === 'string' && out.pm) {
        if (typeof out.statusline === 'boolean') statusOn = out.statusline
        if (typeof out.icons === 'string') icons = out.icons
        if (typeof out.theme === 'string') retint(theme = out.theme)
        next = {
          pm: out.pm, today: Number(out.today) || 0, cost: Number(out.cost) || 0, notice: String(out.notice ?? ''),
          memory: memoryOf(out.memory),
          lines: Array.isArray(out.lines) ? out.lines.map((l: any) => ({ text: String(l?.text ?? ''), forget: String(l?.forget ?? l?.text ?? ''), removed: l?.action === 'remove' })) : [],
        }
      }
    }
    // the same answer redraws nothing; a notice is said once, so the refresh that finds none brings the normal line back
    await update($, learned, old => JSON.stringify(old) === JSON.stringify(next) ? old : next)
  } catch {
    // a failing call or write leaves the line as it was
  }
}

/** A memory size as oke.py prints it ({chars, cap}), else null. */
function memoryOf(m: any): Memory | null {
  return m && Number(m.cap) > 0 ? { chars: Number(m.chars) || 0, cap: Number(m.cap) } : null
}

/** Whether this session's record in OKe's home names a PM: read directly, so an unbound session runs no python. */
async function sessionBound($: any): Promise<boolean> {
  const base = home || (await $.env.get('OKE_HOME'))
    || `${(await $.env.get('USERPROFILE')) || (await $.env.get('HOME'))}/.oke`
  try {
    const path = `${base}/sessions/${sessionId}.json`.replace(/\\/g, '/').replace(/^\/([a-zA-Z])\//, '$1:/')
    return Boolean(JSON.parse(String(await $.fs.read(path)))?.pm)
  } catch {
    return false  // no record yet: not bound
  }
}

/** Whether OKe runs on this machine at all: without its state.json no session is an
 * OKe agent, and the many plain sessions need not run python. */
async function okeRunning($: any): Promise<boolean> {
  const base = home || (await $.env.get('OKE_HOME'))
    || `${(await $.env.get('USERPROFILE')) || (await $.env.get('HOME'))}/.oke`
  try {
    // a Git Bash style /c/x home, as oke.py's native_path reads it
    return await $.fs.exists(`${base}/state.json`.replace(/\\/g, '/').replace(/^\/([a-zA-Z])\//, '$1:/'))
  } catch {
    return true  // unsure: look as before
  }
}

/** One watcher round. A tick already in flight answers a plain call; with `fresh`, the caller needs what
 * oke.py says now (a job given a moment ago): it waits for that tick, then runs its own. */
async function tick($: any, fresh = false) {
  if (!pane) return
  if (ticking && !fresh) return
  while (ticking) await ticking
  let finished = () => {}
  ticking = new Promise<void>(resolve => { finished = resolve })
  try {
    if (role === null && !(await okeRunning($))) return
    // a plain session asks for the board only while it has opened one
    const args = ['tick', ...here(), ...(role !== null || boardShown ? ['--board'] : [])]
    // a PM between turns tells the orchestrator itself what it reported
    if (role === 'pm' && inTurn === false) args.push('--report-out')
    if (eventsOffset !== null) args.push('--events-from', String(eventsOffset))
    const call = await okeCall($, args)
    const out = call.ok ? call.out : null
    if (!out) return
    // a role the first prompt named stays until spawn has recorded the agent
    if (out.role || !named) {
      role = out.role
      folder = out.folder ?? null
      named = false
      await update($, who, () => (role ? { role, folder, named: false } : null))
    }
    home = out.home ?? home
    aliases = out.aliases ?? aliases
    theme = out.theme ?? theme
    retint(theme)
    statusOn = out.statusline ?? statusOn
    icons = typeof out.icons === 'string' ? out.icons : icons
    pmStats = out.self && typeof out.self === 'object' ? out.self : null
    job = out.job ?? null
    seq = out.seq ?? null
    agentName = out.agent ?? null
    // every folder in the names the guards compare (the tool call's paths are rewritten to them):
    // oke.py resolves some through their links (seen live: a PM refused its own job folder)
    if (folder) folder = canonPaths(folder, aliases)
    jobInfo = out.job_info && typeof out.job_info === 'object' ? out.job_info : {}
    watchList = role === 'orchestrator' && Array.isArray(out.watch) ? out.watch.filter((a: unknown) => typeof a === 'string') : []
    for (const [id, s] of Object.entries((out.subagents ?? {}) as Record<string, any>)) {
      // ended: as OKe's state says, or as this mod saw it end before its `--ended` reached OKe
      if (s?.job && s?.type) {
        jobSubagents.set(id, { job: String(s.job), type: String(s.type), target: s.target ?? null,
          ended: !!s.ended || !!jobSubagents.get(id)?.ended })
      }
    }
    await keepSubagents($)
    reviewerModel = typeof out.reviewer_model === 'string' ? out.reviewer_model : null
    eventsOffset = out.events_offset
    if (role === 'orchestrator') {
      for (const line of out.events as string[]) $.ui.toast(`OKe: ${line.replace(/^\S+ /, '')}`, { timeoutMs: 8000 })
      for (const m of (Array.isArray(out.mail) ? out.mail : []) as PmMail[]) {
        if (!m?.name || mailSeen.has(m.name)) continue
        mailSeen.add(m.name)
        pmMail.push({ name: String(m.name), from: String(m.from ?? '?'), text: String(m.text ?? '') })
      }
    }
    if (out.board) {
      const now = Date.now()
      await update($, since, old => {
        const next: Record<string, Since> = {}
        for (const n of nodes(out.board)) {
          const prev = old[n.agent]
          next[n.agent] = prev && prev.status === n.status ? prev : { status: n.status, at: now }
        }
        return next
      })
      // a job that finished since the last look: its card shows sparks for a moment
      const before = new Map((await read($, board)).flatMap(r => r.jobs).map(j => [j.job, j.phase]))
      const finished = (out.board as BoardPm[]).flatMap(r => r.jobs)
        .filter(j => j.phase === 'done' && before.has(j.job) && before.get(j.job) !== 'done').map(j => j.job)
      if (finished.length) {
        const until = (await $.clock.now()) + CHEER_MS
        await update($, cheer, old => ({ ...old, ...Object.fromEntries(finished.map(j => [j, until])) }))
        // then the card is drawn again without them
        $.clock.after(CHEER_MS, async () => {
          const at = await $.clock.now()
          await update($, cheer, old => Object.fromEntries(Object.entries(old).filter(([, t]) => t > at)))
        })
      }
      await update($, board, () => out.board)
      if (role === 'orchestrator') await notifyAsks($, out.board)
    }
  } finally {
    ticking = null
    finished()
  }
}

/** Type the agent's queued mail in once its turn ended. The runtime may still call the
 * agent working (a background subagent or task runs): the waits then cannot deliver,
 * and a new job would sit until that work is done. */
async function takeMail($: any) {
  if (taking || naming || (inTurn !== false && !escaped) || pending || !pane) return
  if (role !== 'pm') return
  if ((await $.prompt.read()).text.trim()) return  // the person is typing here: mail waits for the next tick
  // an Esc ended the turn and no turn ends after it while the PM sits idle: an empty prompt box is idle
  if (escaped && inTurn === null) {
    inTurn = false
    escaped = false
  }
  if (inTurn !== false) return
  if (!agentName) {
    // a PM's first turn can run before spawn records it: its ticks then knew no name
    naming = true
    try {
      await tick($)
    } finally {
      naming = false
    }
  }
  if (!home || !agentName || inTurn !== false) return
  taking = true
  try {
    const flag = `${home}/inbox/${agentName}/.new`.replace(/\\/g, '/')
    if (!(await $.fs.exists(flag))) return
    const out = await oke($, ['take-mail', '--agent', agentName, '--pane', pane])
    if (!out?.text) {
      return
    }
    const back = () => oke($, ['take-mail', '--agent', agentName as string, '--pane', pane as string,
      '--give-back', ...(out.names as string[])])
    if (inTurn !== false) {
      await back()  // a turn started while we looked: the next end takes it
      return
    }
    // a refused prompt (or one that throws): the mail goes back
    if (!(await submitPm($, out.text))) await back()
  } finally {
    taking = false
  }
}

// The orchestrator's PMs with open work (tick's `watch`): the mod waits on each (seen live: an
// orchestrator ended its turns without `oke wait`, and an idle PM was never nudged).
let watchList: string[] = []
const ownWaits = new Set<string>()
const waitResults: string[] = []
// Queue items still there when the orchestrator's turn ended: a popup would have held the turn, so
// no popup asked the user (seen live: a question shown in chat and no popup). Once each.
const nudged = new Set<string>()
const nudges: string[] = []
// the user dismissed the orchestrator's last popup (Esc, or no answer): a popup did ask, and they chose
// later; what is pending at the next turn's end gets no nudge
let popupDismissed = false

async function checkPending($: any) {
  if (role !== 'orchestrator' || !python) return
  const out = await oke($, ['pending'])
  const dismissed = popupDismissed
  popupDismissed = false
  for (const it of (out?.items ?? []) as any[]) {
    const key = `${it.job}|${it.kind}|${it.key ?? it.since}`
    if (nudged.has(key)) continue
    if (dismissed) {
      // a popup did ask, and the user chose later: no nudge for what is pending now
      nudged.add(key)
      continue
    }
    nudged.add(key)
    nudges.push(`- job ${it.job}, ${pendingWords({ pending: it.kind, oke_rule: it.oke_rule })}`
      + (it.text ? `: ${it.text}` : ''))
  }
}

// A PM whose wait returned what the orchestrator settles with the user first (a dialog, a dead PM, mail
// that cannot go in): its next wait starts once the orchestrator's turn that got it has ended ('sent').
const paused = new Map<string, 'waiting' | 'sent'>()
const afterBlocked = new Set<string>()  // its next wait leaves the dialog just answered alone
const PAUSE = /^(blocked|gone)\b/
const ESC_QUIET_MS = 15_000  // after an Esc in the orchestrator, no message goes in sooner
let quietUntil = 0
// what the PMs' own sessions sent the orchestrator (oke tick's `mail`), not yet submitted
type PmMail = { name: string, from: string, text: string }
const pmMail: PmMail[] = []
const mailSeen = new Set<string>()
const FROM_PM = '📨 PM'
const FROM_OKE = '🛟 OKe'

/** The orchestrator's PMs are all watched by the mod, for what a PM cannot say itself: its session died,
 * it sits at a dialog, it stopped without a report. Its own reports its session sends (pmMail). One wait
 * per PM with open jobs, started again on the next tick after one ends. */
async function watchPms($: any) {
  if (role !== 'orchestrator' || !python) return
  for (const pm of watchList) {
    if (ownWaits.has(pm) || paused.has(pm)) continue
    ownWaits.add(pm)
    void (async () => {
      let text = ''
      try {
        // a run lasts ten minutes at most: the wait ends before, and the next tick starts another
        const script = `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/')
        const args = ['wait', pm, '--jobs', '--for', '540', '--no-reports']
        if (afterBlocked.delete(pm)) args.push('--after-blocked')
        const r = await $.process.run([python as string, script, ...args], { timeoutMs: 600_000 })
        text = r.exitCode === 0 ? r.stdout.trim() : ''
      } catch {
        text = ''
      } finally {
        ownWaits.delete(pm)
      }
      // no job is left: nothing for the orchestrator to do. A `{"deliver"}` (a background PM) carries
      // mail already marked read: only the orchestrator's SendMessage sends it
      if (text === 'no_jobs') return
      if (text && text !== 'still') {
        if (PAUSE.test(text)) {
          paused.set(pm, 'waiting')
          if (text.startsWith('blocked')) afterBlocked.add(pm)
        }
        waitResults.push(`$OKE wait ${pm} --jobs returned: ${text}`)
        await flushWaits($)
      }
    })()
  }
}

/** Whether a prompt of its own is due: a PM's message, a wait result or a nudge. */
function promptDue(): boolean {
  return !!(pmMail.length || waitResults.length || nudges.length)
}

/** The short line the person sees for one wait result: who sent it, and what. */
export function okeLine(result: string): string {
  const m = /^\$OKE wait (\S+) --jobs returned: ([^\n]*)/.exec(result)
  if (!m) return `${FROM_OKE} ▸ ${result.split('\n')[0]}`
  const [, pm, first] = m
  const what = first!.startsWith('{"deliver"') ? 'mail to pass on (SendMessage)'
    : first!.startsWith('gone') ? 'its session is gone'
      : first!.startsWith('blocked') ? 'stuck at a dialog'
        : first!.replace(/^(idle_no_report|bad_report) again (\S+).*/, 'job $2: stopped with no report')
  return `${FROM_OKE} ▸ PM ${pm}: ${what}`
}

/** The short line the person sees for a PM's own message. */
export function pmLine(mail: { from: string, text: string }): string {
  return `${FROM_PM} ${mail.from} ▸ ${mail.text.split('\n')[0]!.replace(/ \(.*$/, '')}`
}

/** PM messages, wait results and nudges as one orchestrator prompt once its turn ended: the person sees
 * one short line for each, who sent it first; the model gets the whole of it beside them. */
async function flushWaits($: any) {
  if (!promptDue() || inTurn !== false || pending || taking) return
  if (quietUntil && (await $.clock.now()) < quietUntil) return  // just after an Esc: the person may type
  // what the orchestrator would look up next: the queue, with each item's report
  const queue = pmMail.length || waitResults.length ? await oke($, ['pending', '--full']) : null
  if (inTurn !== false || !promptDue()) return
  const lines: string[] = []
  const parts: string[] = []
  if (pmMail.length) {
    lines.push(...pmMail.map(pmLine))
    parts.push('Your PMs sent you (each line `<PM>: <message>`):\n'
      + pmMail.map(m => `${m.from}: ${m.text}`).join('\n'))
  }
  if (waitResults.length) {
    lines.push(...waitResults.map(okeLine))
    parts.push('OKe watches your PMs for what they cannot say themselves (start no `oke wait` yourself). '
      + 'These waits returned:\n' + waitResults.join('\n'))
  }
  if (nudges.length) {
    lines.push(`${FROM_OKE} ▸ ${nudges.length} item${nudges.length === 1 ? '' : 's'} still wait for the user`)
    parts.push('Your turn ended with these still in `$OKE pending`, so no popup asked the user:\n'
      + nudges.join('\n') + '\nAsk the user a decision only with AskUserQuestion (a popup), never in chat.')
  }
  if (queue) {
    const items = (queue.items ?? []) as any[]
    parts.push(items.length
      ? 'The queue now (what `$OKE pending --full` prints, in the order to handle it; no need to run it):\n'
        + JSON.stringify(items, null, 1)
      : 'The queue is empty: nothing waits for you or the user.')
  }
  const text = lines.join('\n')
  pmMail.splice(0)
  waitResults.splice(0)
  nudges.splice(0)
  inTurn = true
  try {
    // the whole message as a row the model reads with this prompt's turn; the person sees the short lines
    await $.session.append({ message: { type: 'user', content: [{ type: 'text',
      text: parts.join('\n\n') + '\nAct on each as the oke:orchestrator skill says.' }] } })
    if ((await $.prompt.submit({ text }))?.drop === undefined) {
      for (const [pm, how] of paused) if (how === 'waiting') paused.set(pm, 'sent')
      return
    }
  } catch {
    // below
  }
  // refused: the row already waits and goes to the model with the next turn, whoever starts it; nothing is
  // put back, so nothing reaches it twice
  inTurn = false
}

/** jobSubagents into the session's state, when it changed: a reload knows them before its first tick. */
async function keepSubagents($: any) {
  if (role !== 'pm') return
  const now = Object.fromEntries(jobSubagents)
  const was = await read($, subagentsKept)
  if (JSON.stringify(was) !== JSON.stringify(now)) await update($, subagentsKept, () => now)
}

let asked: Set<string> | null = null

/** A new item waiting on the person raises a native notification at once (they may be
 * away, on their phone). The first look only learns what already waited. */
async function notifyAsks($: any, tree: BoardPm[]) {
  if (!tree.length) return  // a failed read, not "nothing waits": keep what was asked
  const jobs = tree.flatMap(r => r.jobs)
  const words = new Map<string, string>()
  const now = new Set(jobs
    .filter(j => j.pending && ASKS_USER.includes(j.pending))
    .map(j => {
      words.set(`${j.job}:${j.pending}`, pendingWords(j))
      return `${j.job}:${j.pending}`
    }))
  // a wait past 1.5x its expected time: told once, nothing is stopped
  for (const j of jobs) for (const n of j.agents) if (n.overdue) now.add(`${n.agent}:overdue:${n.overdue}`)
  const fresh = asked ? [...now].filter(k => !asked!.has(k)) : []
  asked = now
  for (const k of fresh) {
    const [jobName, kind, expect] = k.split(':') as [string, string, string?]
    const text = kind === 'overdue' ? `waiting longer than expected (${expect})` : words.get(k) ?? PENDING[kind] ?? kind
    try {
      await $.ui.notify(`${jobName}: ${text}`, { title: 'OKe', key: `oke-${jobName}` })
    } catch {
      // no channel, or the person turned notifications off
    }
  }
}

/** The compaction instructions at a task boundary: what comes next decides what to keep. */
function compactNote(done: string[], next: string): string {
  return `OKe task boundary: the report for ${done.join(', ')} is written. `
    + (next ? `Next: ${next}. Keep in full what that next work needs; of the finished task keep only what it still needs. `
      : '')
    + 'Keep the role, the assignment paths and seqs, decisions made and why, open questions and the files touched. '
    + 'Drop tool output and exploration details.'
}

/** At a task boundary (a report for an assignment's current seq, new since the last
 * look) a PM compacts, unless the person turned auto-compact off or the context is still
 * less full than config `compact_min_percent`. */
async function compactAtBoundary($: any): Promise<boolean> {
  if (role !== 'pm') return false
  const out = await oke($, ['boundary', ...here()])
  if (!out) return false
  const seen = await read($, answeredSeen)
  const done = (out.answered as string[]).filter(a => !seen.includes(a))
  await update($, answeredSeen, () => out.answered)
  if (!done.length) return false
  try {
    const u = await $.session.usage({ breakdown: 'summary' })
    if (u.context?.breakdown?.isAutoCompactEnabled === false) return false
    // little used: the finished task's details cost little and may still help
    if (typeof u.context?.percent === 'number' && u.context.percent < (out.min_percent ?? 30)) return false
  } catch {
    return false
  }
  // after this turn has settled, not inside its hook. No mail while it compacts.
  inTurn = null
  escaped = false
  $.clock.after(0, async () => {
    try {
      await $.session.compact({ instructions: compactNote(done, out.next ?? '') })
    } finally {
      if (inTurn === null) {
        inTurn = false
        await takeMail($)
      }
    }
  })
  return true
}

const USAGE_HEAD = 'time,model,input,output,cache_read,cache_write'

/** One line per turn in the agent's usage.csv (the orchestrator's in the OKe home), which
 * `oke cost` adds up. A PM's subagent working for one of its open jobs writes its turns into that job's
 * folder instead (archived with it); the PM's own turns and its other subagents' stay in its folder. */
async function logUsage($: any, e: any) {
  const u = e.usage
  const sub = e.agentId !== undefined ? String(e.agentId) : null
  const forJob = sub ? jobSubagents.get(sub)?.job ?? usageJobs.get(sub) ?? null : null
  let dir = folder ?? (role === 'orchestrator' ? home : null)
  // an open job only (tick): an archived job's folder is gone, and a write would make it again
  if (forJob && home && forJob in jobInfo) dir = `${home}/jobs/${forJob}`
  if (!pane || !u || !dir) return
  const path = `${dir}/usage.csv`.replace(/\\/g, '/')
  const line = [new Date().toISOString(), u.model ?? '', u.input_tokens ?? 0, u.output_tokens ?? 0,
    u.cache_read_input_tokens ?? 0, u.cache_creation_input_tokens ?? 0].join(',')
  try {
    let old = ''
    try {
      old = await $.fs.read(path)
    } catch {
      old = `${USAGE_HEAD}\n`
    }
    await $.fs.write(path, `${old}${old.endsWith('\n') ? '' : '\n'}${line}\n`)
  } catch {
    // a missed line only makes the totals read lower
  }
}

async function submitRetry($: any, kind: string) {
  pending = null
  // the person is typing: their own turn replaces the retry (prompt.submit cancels it)
  if ((await $.prompt.read()).text.trim()) {
    $.ui.status('OKe: API error retry waits for your prompt')
    return
  }
  $.ui.status(undefined)
  await $.prompt.submit({
    text: `Your previous turn ended with an API error (${kind || 'unknown'}). Continue where you left off.`,
  })
}

async function clearRetry($: any) {
  pending?.cancel()
  pending = null
  if (attempt > 0) $.ui.status(undefined)
  if (!pane) return
  // Keep the count until the marker is really gone, so the next good turn clears again.
  if ((await oke($, ['api-retry', ...here(), '--clear'])) !== null) attempt = 0
}

/** The board's colors: the mascot's neon pastels, bright enough on a dark terminal. A theme with a color
 * scheme of its own (tokyo-night, dracula, ...) swaps them for its own (`retint`). */
type Ink = { pink: string, lavender: string, cyan: string, green: string, yellow: string, red: string,
  magenta: string, white: string, dim: string, ink: string }
const DISCO_INK: Ink = {
  pink: '#ff7ad9', lavender: '#b9a6ff', cyan: '#5fe3ea', green: '#7ee8a6', yellow: '#ffd866',
  red: '#ff6b6b', magenta: '#e58bff', white: '#f4f1ff', dim: '#6b6880', ink: '#1a1626',
}
const INK: Ink = { ...DISCO_INK }
/** A board node under the pointer: a lift of the board's own dark ground. */
const INK_HOVER = '#3a3152'
/** The orchestrator's agent name (oke.py ORCH_NAME). */
const ORCH_AGENT = 'oke-orch'
let tinted: string | null = null  // the theme INK was last made for

/** herdr agent status: mark, word, color. */
const STATUS: Record<string, [string, string, string | undefined]> = {
  working: ['●', 'working', INK.green],
  idle: ['○', 'idle', INK.dim],
  blocked: ['!', 'blocked', INK.yellow],
  dead: ['✗', 'dead', INK.red],
  off: ['–', 'off', INK.dim],
}

/** `oke pending` kinds, as the person reads them. */
const PENDING: Record<string, string> = {
  question: 'PM asks',
  blocked: 'PM is blocked',
  failed: 'PM reports a failure',
  silent: 'PM is silent',
  report_done: 'read the PM report',
  answer: 'read the answer',
  unsent: 'assignment not sent',
  note: 'user note',
  handover: 'your handover choice',
  plan: 'your plan approval',
}


/** Epoch seconds as local HH:MM. */
function hhmm(sec: number): string {
  const d = new Date(sec * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

/** What a job waits on the person for, as they read it: a block by an OKe rule is no dialog. */
export function pendingWords(job: { pending: string | null, oke_rule?: boolean }): string {
  if (job.pending === 'blocked' && job.oke_rule) return 'blocked by an OKe rule'
  return PENDING[job.pending as string] ?? (job.pending as string)
}

/** Pending kinds that wait on the person (the rest the orchestrator handles itself). */
const ASKS_USER = ['question', 'blocked', 'failed']
/** The board's "To do for you" count: every decision the person makes. */
const QUESTIONS = ['question', 'blocked', 'failed', 'silent', 'handover', 'plan']
/** Characters of the user's words a folded job shows. */
const WORDS_SHORT = 100

/** The user's words for a job, cut at WORDS_SHORT unless the job is open. */
export function jobWords(job: { job: string, words?: string }, full = false): string {
  const words = job.words || `job ${job.job}`  // no intake yet: its name is all there is
  return full || words.length <= WORDS_SHORT ? words : `${words.slice(0, WORDS_SHORT).trimEnd()}…`
}

/** The frame's label for the user's own words (none before intake: the job's name is not theirs). */
export const SAID = 'You said: '

/** "N questions for you" from the board's jobs. */
export function todoLine(jobs: { pending: string | null, phase: string, handover?: string | null }[]): string {
  // a done job waiting for its handover choice waits on the person too
  const open = jobs.filter(j => j.phase !== 'done' && j.phase !== 'failed' || j.handover === 'waiting')
  const k = open.filter(j => j.pending && QUESTIONS.includes(j.pending)).length
  return `${k} question${k === 1 ? '' : 's'} for you`
}

/** Git commands no OKe agent runs, the orchestrator included: they lose work, here or on the
 * remote. A plain `git push` is allowed; a force, delete, mirror or prune push is not. `git -C <dir>`,
 * `-c k=v` and `--git-dir <dir>` may come first, and a wrapper word (`time`, `command`, ...) or a path. */
// only where git starts a command: not inside a commit message or a grep pattern
// a wrapper word or VAR=x counts only right where a command starts
// (`timeout` takes its duration, `sudo -u <user>` its user; an option may take a number: `nice -n 5`)
const GIT_PRE = String.raw`(?:^|[;&|(\n\x60]|\$\()\s*(?:(?:then|do|else|elif|if|while|until|time|command|env|exec|nohup|xargs|nice|sudo)`
  + String.raw`(?:\s+-[ugCDhpRrT]\s+[^\s-]\S*|\s+-\S+(?:\s+\d+)?)*\s+|timeout(?:\s+-\S+(?:\s+\w+)?)*\s+\S+\s+|[!{]\s*|\w+=\S*\s+)*`
  + String.raw`(?:\S*[\\/])?git(?:\.exe)?`
const GIT_OPTS = String.raw`(?:\s+(?:-C\s+\S+|-c\s+\S+|--(?:git-dir|work-tree|namespace)\s+\S+|--[\w-]+(?:=\S+)?))*`
const GIT_START = GIT_PRE + GIT_OPTS + String.raw`\s+`
// a push that forces (`--force`, `-f`, `+ref`), deletes (`--delete`, `-d`, `:ref`), mirrors or prunes
const PUSH = String.raw`push\b(?=[^;&|\n]*(?:\s--(?:force|delete|mirror|prune)\b|\s-[a-zA-Z0-9]*[fd][a-zA-Z0-9]*(?![\w-])|\s[+:]\S))`
const PUSH_DENIED = new RegExp(GIT_START + `(${PUSH})`)
const GIT_DENIED = new RegExp(
  GIT_START
  + `(${PUSH}`
  + String.raw`|reset\s[^;&|\n]*--(?:hard|merge)\b|clean\s[^;&|\n]*(?:-\w*f|--force)`
  + String.raw`|branch\s[^;&|\n]*(?:-D\b|--delete\s+--force|--force\s+--delete|-d\s+-f\b)`
  + String.raw`|checkout\s[^;&|\n]*(?:-f\b|--force)|switch\s[^;&|\n]*(?:-f\b|--force|--discard-changes)`
  + String.raw`|stash\s+(?:drop|clear)\b|update-ref\s[^;&|\n]*-d\b`
  + String.raw`|filter-(?:branch|repo)\b|worktree\s+remove\s[^;&|\n]*--force)`,
)

// a shell started with a command string: `cmd /c ...`, `bash -c '...'`, `powershell -Command "..."`
const SHELL_C = new RegExp(String.raw`(?:^|[;&|(\n]\s*)(?:\S*[\\/])?(?:cmd(?:\.exe)?\s+(?:\/[a-z]\s+)*\/[ck]`
  + String.raw`|(?:ba|z|da)?sh(?:\.exe)?\s+(?:-\w+\s+)*-\w*c|(?:powershell|pwsh)(?:\.exe)?\s+(?:-\w+\s+)*-(?:c|command))`
  + String.raw`\s+("(?:\\.|[^"\\])*"|'[^']*'|[^\n]*)`, 'gi')

/** The command with the command strings of the shells it starts (`bash -c '...'`) added as lines of
 * their own, so a check for git or an install reads them as commands. */
function withInner(command: string, depth = 0): string {
  let out = command
  if (depth > 3) return out
  for (const m of command.matchAll(SHELL_C)) {
    out += '\n' + withInner(m[1]!.replace(/^(["'])([\s\S]*)\1$/, '$2'), depth + 1)
  }
  return out
}

/** The command with quoted text and heredoc bodies blanked: what git would see as words. A
 * quoted pathspec that names the whole tree (`'*'`, `":/"`) stays, unquoted. */
function unquoted(command: string): string {
  return command
    .replace(/<<-?\s*['"]?(\w+)['"]?[^\n]*\n[\s\S]*?\n\s*\1\b/g, '<<_')
    .replace(/(['"])(\*|\.[\\/]?|:\/[*.]?|:\(top\)[*.]?)\1/g, '$2')
    .replace(/"(?:\\.|[^"\\])*"|'[^']*'/g, '""')
}

/** The command as the push check reads it: heredoc bodies blanked, quote characters taken off but
 * their content kept (git gets `"+main"` as `+main`). Inside quotes, spaces and the characters that
 * start a command become `_`: a quoted word stays one word, and a commit message that names a push
 * is no push. */
function pushText(command: string): string {
  return command
    .replace(/<<-?\s*['"]?(\w+)['"]?[^\n]*\n[\s\S]*?\n\s*\1\b/g, '<<_')
    .replace(/"((?:\\.|[^"\\])*)"|'([^']*)'/g, (_, d, q) => String(d ?? q).replace(/[\s;&|()$\x60]/g, '_'))
}

/** The job of a PM's review subagent call (`subagent_type: oke:reviewer`, prompt
 * `Review: <...>/jobs/<job>/<job>-rv/assignment.md`), else null. */
export function reviewJob(e: any): string | null {
  return reviewAssignment(e)?.job ?? null
}

/** The review assignment an `oke:reviewer` call's prompt names, and its job. */
export function reviewAssignment(e: any): { job: string, path: string } | null {
  if (String(e?.subagent_type ?? '') !== 'oke:reviewer') return null
  const m = /[^\s`'"()]*[\\/]jobs[\\/]([a-z0-9][a-z0-9-]*)[\\/][^\\/\s]*-rv\d*[\\/]assignment\.md/.exec(String(e?.prompt ?? ''))
  return m ? { job: m[1]!, path: m[0] } : null
}

/** The review report in an oke:reviewer's answer (from its `type:` line on, fences dropped), or null
 * when it holds none: no `verdict` line. Seen live: PMs left a reviewer's answer unsaved twice, and done
 * was refused; OKe now saves it as the reviewer finishes. An answer without its `type`, `seq` and `---`
 * lines is still the reviewer's report (seen live: one began at `verdict: changes`): with the round `seq`
 * known, OKe writes them before its `verdict:` line. */
export function reviewReport(answer: string, seq?: number | null): string | null {
  const text = answer.replace(/^\s*```[a-z]*\s*$/gm, '')
  const at = text.search(/^type:\s*\S/m)
  if (at >= 0) {
    const report = text.slice(at).trimEnd() + '\n'
    if (/^seq:\s*\d+\s*$/m.test(report) && /^---\s*$/m.test(report) && /^verdict:\s*(pass|changes)\b/m.test(report)) {
      return report
    }
  }
  const verdict = text.search(/^\s*\**verdict\**:\s*\**\s*(pass|changes)\b/im)
  if (verdict < 0 || !seq) return null
  const body = text.slice(verdict).replace(/^\s*\**verdict\**:\s*\**\s*(pass|changes)\b\**/i,
    (_m, v: string) => `verdict: ${v.toLowerCase()}`)
  return `type: done\nseq: ${seq}\n---\n${body.trimEnd()}\n`
}

/** The `seq:` of a review assignment (the round a reviewer reviewed), or null. */
async function assignmentSeq($: any, path: string): Promise<number | null> {
  try {
    const text = String(await $.fs.read(path.replace(/\\/g, '/').replace(/^\/([a-zA-Z])\//, '$1:/')))
    const m = /^seq:\s*(\d+)\s*$/m.exec(text.split(/^---\s*$/m)[0] ?? '')
    return m ? Number(m[1]) : null
  } catch {
    return null
  }
}

// seen live: a planning PM ran `git checkout -b` in the user's checkout: OKe makes a job's branch and worktree
const PM_BRANCH_DENIED = new RegExp(GIT_START + String.raw`(switch|checkout\s+(?:-[bB]|--orphan))(?![\w-])`)

// git that makes or moves commits, and git that changes the checkout's files or refs: a PM's read-only
// subagent (planner fork, researcher, explore) runs none of it (the user's own uncommitted lines are there)
const COMMIT_DENIED = new RegExp(GIT_START + String.raw`(commit|revert|cherry-pick|merge|am|rebase)(?![\w-])`)
// git that changes the checkout's files: a PM's read-only subagent runs none of it (the user's own
// uncommitted lines are there)
// and git that pushes, moves, deletes or drops refs and commits (`branch -f`, `update-ref`, `reflog expire`, `gc`,
// `prune`, `tag -d`) or stages files (`add`)
const READ_ONLY_GIT_DENIED = new RegExp(GIT_START + String.raw`(push|checkout|switch|restore|reset|rm|mv|apply|pull|checkout-index|read-tree|update-index`
  + String.raw`|worktree\s+(?:add|remove|move|prune)|submodule\s+(?:update|add|deinit)|sparse-checkout(?!\s+list(?![\w-]))`
  + String.raw`|config(?![^;&|\n]*\s(?:--get|--get-all|--get-regexp|--list|-l)(?![\w-]))|notes(?!\s*(?:$|[;&|\n]|(?:list|show)(?![\w-])))`
  + String.raw`|add|bisect|stash(?![\w-])(?!\s+(?:list|show)(?![\w-]))|update-ref|gc|prune|reflog(?=\s+(?:expire|delete)\b)`
  + String.raw`|branch(?=[^;&|\n]*?\s(?:-[a-zA-Z]*[fdDmMcC](?![\w-])|--(?:force|delete|move|copy|set-upstream-to|unset-upstream|edit-description)\b))`
  + String.raw`|tag(?=[^;&|\n]*?\s(?:-[a-zA-Z]*[df](?![\w-])|--(?:delete|force)\b)))(?![\w-])`)

/** The refusal for a git command the orchestrator or a PM's main loop must not run, else null: destructive
 * git (GIT_DENIED, PUSH_DENIED), and for a PM a branch switch. A subagent is refused none of it; a session
 * with no team-mode role is never refused (the user owns its safety net). */
export function gitDenied(command: string, role?: string | null, readOnly?: boolean): string | null {
  if (!role || !['orchestrator', 'pm', 'team'].includes(role)) return null
  const text = unquoted(withInner(command))
  const m = GIT_DENIED.exec(text) ?? PUSH_DENIED.exec(pushText(withInner(command)))
  if (m) {
    return `OKe blocks \`git ${m[1]!.split(/\s/)[0]}\` here: it can lose work, in the checkout or on the remote. `
      + (role === 'orchestrator' ? 'Tell the user to run it themselves if they want it.'
        : 'If you really need it, report a question instead.')
  }
  const c = readOnly ? COMMIT_DENIED.exec(text) ?? READ_ONLY_GIT_DENIED.exec(text) : null
  if (c) {
    return `OKe blocks \`git ${c[1]}\` here: only the job's work subagent commits, switches a branch or changes `
      + 'files and refs through git; this subagent reads. Report what you found; the PM tells the work subagent.'
  }
  const b = role === 'pm' ? PM_BRANCH_DENIED.exec(text) : null
  return b ? `OKe blocks \`git ${b[1]!.split(/\s/)[0]}\` here: a PM never switches the user's branch. `
    + "OKe makes a job's branch and worktree when its plan is recorded." : null
}

export const WORKER_IS_A_SESSION = (job: string) => `OKe: a job's worker is a session of its own: run \`$OKE job work ${job}\` `
  + `(its output names the worker). A work subagent is only for a job whose \`job work\` failed.`
export const SUB_STARTS_JOB_AGENT = 'OKe: only the PM itself starts a job\'s work subagent (oke:worker) or review '
  + 'subagent (oke:reviewer), never one of its subagents: answer with what you found, and the PM starts it.'

/** The refusal for an Edit or Write of OKe's state file (or its lock) in a team session, else null. */
export function stateDenied(tool: string, input: any, dir: string | null): string | null {
  if (!dir || !['Edit', 'Write', 'NotebookEdit'].includes(tool)) return null
  const win = /^[a-z]:/i.test(dir)
  const norm = (p: string) => {
    const out = p.replace(/\\/g, '/').replace(/^\/([a-z])\//i, '$1:/')
    return win ? out.toLowerCase() : out
  }
  const file = norm(String(input.file_path ?? input.notebook_path ?? ''))
  const state = norm(dir).replace(/\/+$/, '') + '/state.json'
  return file === state || file === state + '.lock'
    ? "OKe's state file is OKe's; use the `oke` command." : null
}

// the models the Agent tool's `model` takes
const AGENT_MODELS = ['opus', 'sonnet', 'haiku']

/** A PM's `oke:reviewer` Agent call with the model `models.reviewer` names, whatever the PM passed:
 * a PM never reviews with a weaker model. A configured model the Agent tool cannot take (a full
 * model name): the PM's own `model` is dropped, so the subagent runs on the PM's model. */
export function withReviewerModel(e: any, configured: string | null): any {
  const { model: _, ...rest } = e
  return configured && AGENT_MODELS.includes(configured) ? { ...rest, model: configured } : rest
}

/** The role and folder an OKe first prompt names, else null: the mod knows
 * them from the first turn on, before `oke spawn` has recorded the agent. */
export function promptRole(text: string): { role: string, folder: string } | null {
  // a path may hold spaces (a user folder): it ends at assignment.md
  const m = /oke:(pm) skill\b[\s\S]*?assignment file (?:is )?(\S.*?assignment\.md)/.exec(text)
  return m ? { role: m[1]!, folder: m[2]!.replace(/[\\/][^\\/]*$/, '') } : null
}

const STEPS = ['plan', 'work', 'review', 'done']
const PHASE_STEP: Record<string, number> = {
  intake: 0, planning: 0, working: 1, reviewing: 2, done: 3,
}

/** The step a job is on. */
function step(job: BoardJob): number {
  return PHASE_STEP[job.phase] ?? 0
}

function nodes(tree: BoardPm[]): BoardNode[] {
  const out: BoardNode[] = []
  for (const repo of tree) {
    if (repo.pm) out.push(repo.pm)
    for (const job of repo.jobs) out.push(...job.agents)
  }
  return out
}

function elapsed(ms: number): string {
  const m = Math.floor(ms / 60_000)
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h${m % 60}m`
}

/** How a todo shows on the board: mark and color by status. */
const TODO: Record<string, [string, string | undefined]> = {
  completed: ['✓', INK.green],
  in_progress: ['▸', INK.pink],
  pending: ['○', INK.white],
}

const TODO_ORDER = ['in_progress', 'pending', 'completed']

/** The lines of one `## <title>` section of a board.md, an empty marker (none, -) dropped. */
function section(board: string, title: string, max: number): string[] {
  const lines = board.split(/\r?\n/).map(l => l.trim())
  const at = lines.findIndex(l => l.startsWith('##') && l.slice(2).replace(/\(.*$/, '').trim() === title)
  if (at < 0) return []
  const end = lines.findIndex((l, i) => i > at && l.startsWith('## '))
  return lines.slice(at + 1, end < 0 ? undefined : end)
    .map(l => l.replace(/^[-*]\s+/, ''))
    .filter(l => l && !/^(none|-)$/i.test(l))
    .slice(0, max)
}

/** board.md sections shown under an agent's todos: title, mark, label, color. */
const NOTES: [string, string, string, string][] = [
  ['Decision needed', '?', 'decide', INK.yellow],
  ['Blocked', '✗', 'blocked', INK.red],
  ['To check', '!', 'check', INK.magenta],
]  // Decisions (made already) asks nothing of the person: it shows only in the opened board.md

const TASK_TOOLS = ['TaskCreate', 'TaskUpdate', 'TodoWrite']

/** Apply one task tool call to the list, as the tool itself did. */
function applyTask(list: Todo[], tool: string, input: any, result: any): Todo[] {
  if (tool === 'TodoWrite') {
    const next = result?.newTodos ?? input.todos ?? []
    return next.map((t: any) => ({ content: t.content, status: t.status }))
  }
  if (tool === 'TaskCreate') {
    const id = result?.task?.id
    return id ? [...list, { id: String(id), content: input.subject, status: 'pending' }] : list
  }
  // TaskUpdate
  if (result?.success === false) return list
  if (input.status === 'deleted') return list.filter(t => t.id !== input.taskId)
  return list.map(t => (t.id === input.taskId
    ? { ...t, content: input.subject ?? t.content, status: input.status ?? t.status }
    : t))
}

// ---------------------------------------------------------------- status line
/** One piece of the status line; a higher `drop` goes first when the line is too wide. */
type Part = { text: string; drop: number }

/** Terminal cells a string takes: Hangul and CJK take two. */
function cellWidth(s: string): number {
  let n = 0
  for (const ch of s) {
    const c = ch.codePointAt(0) ?? 0
    n += (c >= 0x1100 && c <= 0x115f) || (c >= 0x3130 && c <= 0x318f) || (c >= 0x4e00 && c <= 0x9fff)
      || (c >= 0xac00 && c <= 0xd7a3) || (c >= 0x1f300 && c <= 0x1faff) || c === 0x2728 || c === 0x26aa || c === 0x26ab ? 2 : 1
  }
  return n
}

const SEP = ' · '

/** The parts in their order, the least needed dropped until the line fits `width`. */
function fit(parts: Part[], width: number | undefined): string {
  let kept = parts
  const len = (list: Part[]) => cellWidth(list.map(p => p.text).join(SEP))
  while (width && kept.length > 1 && len(kept) > width) {
    const worst = Math.max(...kept.map(p => p.drop))
    const at = kept.map(p => p.drop).lastIndexOf(worst)
    kept = kept.filter((_, i) => i !== at)
  }
  return kept.map(p => p.text).join(SEP)
}

const usd = (n: number) => `$${n.toFixed(2)}`

type Self = { model: string; percent?: number; cost?: number }

/** The status line: for orchestrator and PM the work they watch. */
function statusParts(role: string, tree: BoardPm[], self: Self): Part[] {
  const own = [
    self.percent !== undefined ? { text: `ctx ${self.percent}%`, drop: 2 } : null,
    self.cost !== undefined ? { text: usd(self.cost), drop: 4 } : null,
  ]
  const waiting = tree.flatMap(r => r.jobs).filter(j => j.pending).length
  return [
    { text: `OKe ${role}`, drop: 0 },
    waiting ? { text: `waiting on you ${waiting}`, drop: 1 } : null,
    ...own,
  ].filter((p): p is Part => p !== null)
}

const isOpen = (j: BoardJob) => j.phase !== 'done' && j.phase !== 'failed'

/** What OKe's status line row shows: who works (a PM, or the orchestrator), the context and memory used,
 * facts learned today and, for the orchestrator, who waits on the person and what runs. */
export type StatusBits = {
  who: string, orchestrator?: boolean, ctx?: number, memory?: Memory | null, today?: number, cost?: number,
  waits?: number, working?: number, jobs?: number, pms?: { name: string, on: boolean }[],
}
type Bit = Part & { color?: string }

/** A plan approval popup shows the plan itself: its first option's preview, for a question that names a job whose
 * plan waits for approval. The orchestrator need not paste it (seen live: it did not). */
async function withPlanPreview($: any, e: any): Promise<any> {
  const waiting = (await read($, board)).flatMap(r => r.jobs).filter(j => j.pending === 'plan').map(j => j.job)
  if (!waiting.length || !home || !Array.isArray(e.questions)) return e
  let changed = false
  const questions = await Promise.all(e.questions.map(async (q: any) => {
    const job = waiting.find(j => new RegExp(`(^|[^\\w-])${j.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}([^\\w-]|$)`)
      .test(String(q?.question ?? '')))
    const first = Array.isArray(q?.options) ? q.options[0] : null
    if (!job || !first || first.preview || q.multiSelect) return q
    try {
      const plan = String(await $.fs.read(`${home}/jobs/${job}/plan.md`.replace(/\\/g, '/'))).trim()
      if (!plan) return q
      changed = true
      return { ...q, options: [{ ...first, preview: plan.length > PLAN_PREVIEW ? `${plan.slice(0, PLAN_PREVIEW)}\n…` : plan },
        ...q.options.slice(1)] }
    } catch {
      return q
    }
  }))
  return changed ? { ...e, questions } : e
}
const PLAN_PREVIEW = 6000  // characters of a plan its popup shows

/** The status line's icons per config `icons`: emoji; nerd, a Nerd Font's Font Awesome glyphs (the same code points in
 * every Nerd Font version); plain, characters any font has. */
export const ICONS: Record<string, Record<string, string>> = {
  emoji: { oke: '🎼', who: '👤', waits: '🙋', ctx: '💬', mem: '🧠', today: '✨', working: '🏃', jobs: '📦', on: '🟢', off: '⚪', cost: '💲' },
  nerd: {
    oke: '\uf001', who: '\uf007', waits: '\uf0f3', ctx: '\uf075', mem: '\uf1c0', today: '\uf005', working: '\uf013',
    jobs: '\uf1b2', on: '\uf111', off: '\uf10c', cost: '\uf155',
  },
  plain: { oke: '♪', who: '@', waits: '?', ctx: 'ctx', mem: 'mem', today: '+', working: '>', jobs: '#', on: '●', off: '○', cost: '$' },
}

/** A percentage's color: green while there is room, yellow when it gets full, red near the top. */
const level = (p: number) => (p < 60 ? INK.green : p < 85 ? INK.yellow : INK.red)

/** The row's parts, in emoji and numbers; a higher `drop` goes first when the row is too narrow. */
export function statusBits(b: StatusBits, set: string = icons): Bit[] {
  const mem = b.memory ? Math.round(100 * b.memory.chars / b.memory.cap) : null
  const I = ICONS[set] ?? ICONS.emoji!
  const pm = set === 'emoji' ? '' : ' '  // a glyph of one cell needs its space; an emoji has its own width
  const bits: (Bit | null)[] = [
    { text: b.orchestrator ? `${I.oke} OKe` : `${I.who} ${b.who}`, drop: 0, color: INK.lavender },
    b.waits ? { text: `${I.waits} ${b.waits}`, drop: 1, color: INK.yellow } : null,
    b.ctx !== undefined ? { text: `${I.ctx} ${b.ctx}%`, drop: 2, color: level(b.ctx) } : null,
    mem !== null ? { text: `${I.mem} ${mem}%`, drop: 3, color: level(mem) } : null,
    b.today ? { text: `${I.today} ${b.today}`, drop: 4, color: INK.magenta } : null,
    b.working ? { text: `${I.working} ${b.working}`, drop: 5, color: INK.cyan } : null,
    b.jobs ? { text: `${I.jobs} ${b.jobs}`, drop: 5, color: INK.cyan } : null,
    b.pms?.length ? { text: b.pms.map(p => `${p.name}${pm}${p.on ? I.on : I.off}`).join(' '), drop: 6, color: INK.white } : null,
    b.cost ? { text: `${I.cost}${set === 'nerd' ? ' ' : ''}${b.cost.toFixed(2)}`, drop: 7, color: INK.dim } : null,
  ]
  return bits.filter((p): p is Bit => p !== null)
}

const ROW_SEP = '  '

/** The row as the status line draws it: the parts that fit `width`, each in its color (SGR). */
export function statusRow(bits: Bit[], width?: number): string {
  let kept = bits
  const len = (list: Bit[]) => cellWidth(list.map(p => p.text).join(ROW_SEP))
  while (width && kept.length > 1 && len(kept) > width) {
    const worst = Math.max(...kept.map(p => p.drop))
    const at = kept.map(p => p.drop).lastIndexOf(worst)
    kept = kept.filter((_, i) => i !== at)
  }
  const sgr = (color: string) => {
    const n = parseInt(color.slice(1), 16)
    return `\x1b[38;2;${(n >> 16) & 255};${(n >> 8) & 255};${n & 255}m`
  }
  return kept.map(p => (p.color ? `${sgr(p.color)}${p.text}\x1b[39m` : p.text)).join(ROW_SEP)
}

/** The status line's text with OKe's row under the command's own (or after its last row, when the line
 * has no row to spare). */
export function withOkeRow(theirs: string | null, row: string, maxRows: number): string {
  const rows = theirs ? theirs.replace(/\n+$/, '').split('\n') : []
  if (rows.length < maxRows) return [...rows, row].join('\n')
  return [...rows.slice(0, maxRows - 1), `${rows[maxRows - 1]}${ROW_SEP}${row}`].join('\n')
}

/** A job someone works on now: its work or review subagent runs, or its PM runs while the job is in its
 * PM's hands (intake, planning). Not while it waits on the user. */
export function jobActive(j: BoardJob, pm: BoardNode | null): boolean {
  if (!isOpen(j) || (j.pending && QUESTIONS.includes(j.pending))) return false
  if (j.subagent || j.agents.some(n => n.status === 'working')) return true
  return pm?.status === 'working' && ['intake', 'planning'].includes(j.phase)
}

/** A PM section that works now: the PM's session runs, or one of its jobs' subagents does. */
export function pmActive(r: BoardPm): boolean {
  return r.pm?.status === 'working' || r.jobs.some(j => jobActive(j, r.pm))
}

// the board's spinners: one-cell Rasters the clock repaints, so the board itself is not drawn again
const SPIN = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
let boardId: string | null = null
let spinKeys: string[] = []
let spinAt = 0
let spinTimer: { cancel: () => void } | null = null

// the neon strip's width (the pane's body), and the done jobs whose sparks still fly, by when they stop
let neonWidth = 1
let cheering: Record<string, number> = {}
/** How long a job that just finished shows its sparks. */
const CHEER_MS = 3000

/** The board's moving parts (spinners, the neon strip, a finished job's sparks) move on a timer that runs
 * only while a render drew some: stopped when the next render draws none, or when the board is gone (a
 * blit refused). */
function spinTo($: any, keys: string[]) {
  spinKeys = keys
  if (!keys.length) {
    spinTimer?.cancel()
    spinTimer = null
    return
  }
  if (spinTimer) return
  spinTimer = $.clock.every(120, () => {
    if (!boardId || !spinKeys.length) return spinTo($, [])
    spinAt += 1
    for (const key of spinKeys) {
      const cells = key === 'neon' ? neonCells(spinAt, neonWidth) : key.startsWith('spark-') ? sparkCells(spinAt) : spinCells(spinAt)
      void $.ui.blit({ requestId: boardId, key, cells })
        .then((r: any) => { if (r?.deny) spinTo($, []) }, () => spinTo($, []))
    }
  })
}

const rgb = (color: string) => parseInt(color.slice(1), 16)
const toCells = (words: number[]) => (new Uint8Array(Uint32Array.from(words).buffer) as any).toBase64()

function spinCells(i: number): string {
  return toCells([SPIN.codePointAt(i % SPIN.length)!, rgb(INK.green), DEFAULT])
}

/** The neon strip at frame `i`: a thin line of half blocks, pink to lavender to cyan and back, flowing left. */
export function neonCells(i: number, width: number): string {
  const stops = [INK.pink, INK.lavender, INK.cyan, INK.lavender, INK.pink].map(rgb)
  const words: number[] = []
  for (let x = 0; x < width; x++) {
    const t = (((x / Math.max(width, 24)) + i / 90) % 1) * (stops.length - 1)
    const at = Math.floor(t)
    words.push(0x2580, mix(stops[at]!, stops[Math.min(at + 1, stops.length - 1)]!, t - at), rgb(INK.ink))
  }
  return toCells(words)
}

const SPARK = ['✦', '✧', '+', '✧']
/** A finished job's three sparks at frame `i`, twinkling in turn. */
export function sparkCells(i: number): string {
  const colors = [INK.yellow, INK.pink, INK.cyan].map(rgb)
  return toCells([0, 1, 2].flatMap(k => [SPARK[(i + k) % SPARK.length]!.codePointAt(0)!, colors[(i + k) % 3]!, DEFAULT]))
}
/** More open jobs than this fold under one row the person clicks open. */
const FOLD_AT = 3

/** The org chart under the status line: a repo with its PM, then one row per open job
 * with its step, its cost and its agents. A PM sees its own repo, so no repo row. */
function orgRows(role: string, tree: BoardPm[]): { repo?: BoardPm; job?: BoardJob; last: boolean }[] {
  const rows: { repo?: BoardPm; job?: BoardJob; last: boolean }[] = []
  for (const repo of tree) {
    const jobs = repo.jobs.filter(isOpen)
    if (role === 'orchestrator' && (repo.pm || jobs.length)) rows.push({ repo, last: false })
    jobs.forEach((job, i) => rows.push({ job, last: i === jobs.length - 1 }))
  }
  return rows
}

async function selfUsage($: any): Promise<Self> {
  try {
    const u = await $.session.usage()
    return { model: await $.session.model(), percent: u.context?.percent, cost: u.cost?.usd }
  } catch {
    return { model: '' }
  }
}

// ---------------------------------------------------------------- mascot band
// 12x8 pixel characters drawn as a 12x4 Raster: each cell's upper half block takes the
// top pixel as its foreground, the bottom as background. Columns 10-11 hold effects.
// `theme` in config.json picks the set; each role has its own character and color.
type Mood = 'conduct' | 'rest' | 'wave' | 'stop'
const W = 12
const DEFAULT = 0x01000000
const PALETTE: Record<string, number> = {
  p: 0xff7ad9, c: 0xb9a6ff, v: 0x2de2e6, w: 0xffffff, m: 0xff5c8a, d: 0x2b2140,
  n: 0xffe66d, y: 0x6ff7ff, h: 0xff4d8d, z: 0x8a8fa8, r: 0xff5c5c,
  // disco bodies for the other roles
  e: 0x6aa0ff, g: 0x7ee8a6, O: 0xffa24d,
  // slime (body, shine) and mushroom (cap, stem, feet); k: eyes
  s: 0x7bd84f, l: 0xdcffc8, k: 0x1a1626, b: 0x4f9dff, B: 0xc8e4ff,
  a: 0xff8fc8, A: 0xffdcef, i: 0xffd84a, I: 0xfff3bf,
  o: 0xff8c2e, G: 0x4fbf55, P: 0xb38cff, t: 0xffe3b3, u: 0xe0bf8f,
  // cast sprites: f leaf, j brown, q dark grey, x light grey
  f: 0x5cc85c, j: 0x8a5a3c, q: 0x3a3a48, x: 0xd8d8e4,
}
/** Per-theme colors over PALETTE: the cast themes' role coats and color-scheme overrides. */
const PAL: Record<string, Record<string, number>> = {}
/** `a` mixed toward `b` by `t` (0..1), per RGB channel. */
const mix = (a: number, b: number, t: number) =>
  [16, 8, 0].reduce((n, s) => n | Math.round(((a >> s) & 255) * (1 - t) + ((b >> s) & 255) * t) << s, 0)
/** `frame` with pixels set at [row, col, color]. */
function put(frame: string[], dots: [number, number, string][]): string[] {
  const rows = frame.map(r => r.split(''))
  for (const [r, c, ch] of dots) rows[r]![c] = ch
  return rows.map(r => r.join(''))
}
/** `frame` with each color letter in `map` swapped. */
function paint(frame: string[], map: Record<string, string>): string[] {
  return frame.map(r => r.replace(/./g, ch => map[ch] ?? ch))
}
/** Stuck: the whole character turns red, its eyes (k, d) stay. */
function stuck(frame: string[]): string[] {
  return frame.map(r => r.replace(/[^.kd]/g, 'r'))
}
const SPARKS: [number, number, string][][] = [
  [[0, 10, 'n'], [2, 11, 'y'], [5, 9, 'w']],
  [[1, 11, 'y'], [3, 10, 'n'], [0, 9, 'w']],
  [[1, 9, 'y'], [4, 11, 'n'], [0, 11, 'w']],
  [[0, 10, 'n'], [2, 9, 'w'], [5, 11, 'y']],
]

// disco: a blob with headphones and a neon visor; the body color tells the role
const BLOB = [
  '..pppppp....',
  '.p.cccc.p...',
  '.pccccccp...',
  '.pvwvvwvp...',
  '..cccccc....',
  '..ccmmcc....',
  '..cccccc....',
  '..c....c....',
]
function disco(body: string): Record<Mood, string[][]> {
  const blob = paint(BLOB, { c: body })
  const bob = ['............', ...blob.slice(0, 7)]
  const sleepy = put(blob, [[3, 2, 'd'], [3, 3, 'd'], [3, 4, body], [3, 5, body], [3, 6, 'd'], [3, 7, 'd']])
  return {
    conduct: [blob, bob, blob, bob].map((f, i) => put(f, SPARKS[i]!)),
    rest: [put(sleepy, [[2, 10, 'z']]), put(sleepy, [[1, 10, 'z'], [0, 11, 'z']])],
    wave: [
      put(blob, [[4, 8, body], [3, 9, body], [2, 10, body], [0, 10, 'h'], [0, 11, 'h']]),
      put(blob, [[4, 8, body], [4, 9, body], [3, 10, body], [1, 11, 'h']]),
    ],
    stop: [stuck(put(BLOB, [[3, 3, 'd'], [3, 6, 'd']]))],
  }
}

// slime and mushroom: a hopping slime (s body, l shine, k eyes) and a mushroom (o cap, w spots,
// t stem, k eyes). Each hop: rest, squash, leap (stretched), land.
const SLIME = {
  rest: [
    '............',
    '...sss......',
    '..sssss.....',
    '.slsssss....',
    '.sksssks....',
    '.sssmsss....',
    'sssssssss...',
    '.sssssss....',
  ],
  squash: [
    '............',
    '............',
    '..ssssss....',
    '.slssssss...',
    '.skssssks...',
    'ssssmsssss..',
    'ssssssssss..',
    '.ssssssss...',
  ],
  leap: [
    '...sss......',
    '..sssss.....',
    '.slsssss....',
    '.sksssks....',
    '.sssmsss....',
    '.sssssss....',
    '..sssss.....',
    '............',
  ],
}
const SHROOM = {
  rest: [
    '...oooo.....',
    '.oooowooo...',
    'oowoooooo...',
    'oooooowoo...',
    '..ttttt.....',
    '..tktkt.....',
    '..ttttt.....',
    '..u...u.....',
  ],
  squash: [
    '............',
    '...oooo.....',
    '.oooowooo...',
    'oowoooooo...',
    'oooooowoo...',
    '..tktkt.....',
    '.ttttttt....',
    '.u.....u....',
  ],
  leap: [
    '..oooo......',
    'oooowooo....',
    'owoooooo....',
    'ooooowoo....',
    '.ttttt......',
    '.tktkt......',
    '.ttttt......',
    '..u.u.......',
  ],
}
function hopper(sprite: typeof SLIME, map: Record<string, string>, eye: string): Record<Mood, string[][]> {
  const [rest, squash, leap] = [sprite.rest, sprite.squash, sprite.leap].map(f => paint(f, map))
  // eyes shut: the eye row's dark pixels turn into the skin around them
  const sleepy = (f: string[]) => f.map(r => r.includes('k') ? r.replace(/k/g, eye) : r)
  const shout: [number, number, string][] = [[0, 10, 'n'], [1, 10, 'n'], [2, 10, 'n'], [4, 10, 'n']]
  return {
    conduct: [rest!, squash!, leap!, squash!].map((f, i) => put(f, i === 2 ? SPARKS[i]! : [])),
    rest: [put(sleepy(squash!), [[2, 10, 'z']]), put(sleepy(squash!), [[1, 10, 'z'], [0, 11, 'z']])],
    wave: [put(leap!, shout), put(rest!, shout)],
    stop: [stuck(rest!)],
  }
}

// cast: the generic builder. A sprite draws c (body), l (light) and s (shade) once; each role
// repaints them with its coat. k are eyes (shut while sleeping), d other dark details.
// Rows may stop before column 12: the rest is empty.
type Sprite = {
  a: string[]            // the pose; stop is this pose turned red
  b?: string[]           // conduct's second frame; default: `a` bobbed down a row
  conduct?: string[][]   // conduct's frames instead of a, b, a, b
  sleep?: string[]       // rest's pose; default: `a` with its eyes turned to `lid`
  lid?: string           // the color around the eyes; default c
  wave?: string[][]      // wave's frames; default: a and b
}
const ROLES = ['orchestrator', 'pm', 'worker', 'reviewer']
const COATS = [0xb9a6ff, 0x6aa0ff, 0x7ee8a6, 0xffa24d] // the disco role colors
const SHOUT: [number, number, string][] = [[0, 10, 'n'], [1, 10, 'n'], [2, 10, 'n'], [4, 10, 'n']]
/** `frame` with effect pixels set only where it is empty. */
const fx = (frame: string[], dots: [number, number, string][]) => put(frame, dots.filter(([r, c]) => frame[r]?.[c] === '.'))
function moods(s: Sprite): Record<Mood, string[][]> {
  const pad = (f: string[]) => Array.from({ length: 8 }, (_, i) => (f[i] ?? '').padEnd(W, '.'))
  const a = pad(s.a)
  const b = pad(s.b ?? ['', ...s.a.slice(0, 7)])
  const shut = pad(s.sleep ?? s.a.map(r => r.replace(/k/g, s.lid ?? 'c')))
  return {
    conduct: (s.conduct?.map(pad) ?? [a, b, a, b]).map((f, i) => fx(f, SPARKS[i % 4]!)),
    rest: [fx(shut, [[2, 10, 'z']]), fx(shut, [[1, 10, 'z'], [0, 11, 'z']])],
    wave: (s.wave?.map(pad) ?? [a, b]).map(f => fx(f, SHOUT)),
    stop: [stuck(a)],
  }
}
/** Each theme's four role coats: the board gives its PMs these in turn. */
const COATS_OF: Record<string, number[]> = {}
/** A famous color scheme's background (k), foreground (w), pink or red (a) and yellow (i): the board takes them. */
const SCHEME_OF: Record<string, { k: number, w: number, a: number, i: number }> = {}
/** Registers theme `name`: sprite `s` once per role in that role's coat (with a light and a shade). */
function cast(name: string, s: Sprite, coats = COATS, extra: Record<string, number> = {}) {
  COATS_OF[name] = coats
  const { k, w, a, i } = extra
  if (k !== undefined && w !== undefined && a !== undefined && i !== undefined) SCHEME_OF[name] = { k, w, a, i }
  const m = moods(s)
  const pal: Record<string, number> = { ...PALETTE, ...extra }
  THEMES[name] = Object.fromEntries(ROLES.map((role, i) => {
    const [c, l, sh] = ['QRST'[i]!, 'UVWX'[i]!, 'EFHJ'[i]!]
    Object.assign(pal, { [c]: coats[i]!, [l]: mix(coats[i]!, 0xffffff, 0.55), [sh]: mix(coats[i]!, 0, 0.3) })
    const map = { c, l, s: sh }
    return [role, Object.fromEntries(Object.entries(m).map(([k, fs]) => [k, fs.map(f => paint(f, map))])) as Record<Mood, string[][]>]
  }))
  PAL[name] = pal
}
const THEMES: Record<string, Record<string, Record<Mood, string[][]>>> = {
  disco: { orchestrator: disco('c'), pm: disco('e'), worker: disco('g'), reviewer: disco('O') },
  slime: {
    orchestrator: hopper(SLIME, { s: 's', l: 'l' }, 's'),
    pm: hopper(SLIME, { s: 'b', l: 'B' }, 'b'),
    worker: hopper(SLIME, { s: 'a', l: 'A' }, 'a'),
    reviewer: hopper(SLIME, { s: 'i', l: 'I' }, 'i'),
  },
  mushroom: {
    orchestrator: hopper(SHROOM, { o: 'P' }, 't'),
    pm: hopper(SHROOM, { o: 'b' }, 't'),
    worker: hopper(SHROOM, { o: 'o' }, 't'),
    reviewer: hopper(SHROOM, { o: 'G' }, 't'),
  },
}

// puppy: floppy ears (s), wagging tail; curls up to sleep
const DOG = [
  '..ccccc...',
  'scccccccs.',
  'sckccckcs.',
  'sacldlcas.',
  's.ccccc.s.',
  '..clllc.c.',
  '..clllcc..',
  '..cc.cc...',
]
const DOG_B = put(DOG, [[5, 8, '.'], [6, 8, 'c']])
cast('cute-dog', {
  a: DOG,
  conduct: [DOG, DOG_B, put(DOG, [[2, 2, 'c'], [2, 6, 'c']]), put(DOG_B, [[4, 0, '.'], [3, 0, '.'], [0, 1, 's']])],
  sleep: ['', '', '', '.cccc.....', 'sccccccc..', 'scssccccc.', 'dllccccccc', '..cllllcc.'],
  wave: [put(DOG, [[4, 1, 'l'], [5, 1, 'c']]), put(DOG_B, [[4, 0, '.'], [3, 0, '.'], [0, 1, 's']])],
}, [0xe8a85a, 0x9a6a44, 0xf0dcb0, 0x8a8fa0])

// kitten: pointy ears, whiskers (w), swishing tail; curls up with its tail around it
const CAT = [
  '.c.....c..',
  '.ca...ac..',
  '.ccccccc..',
  'wckccckcw.',
  'wcccacccw.',
  '..clllc..c',
  '..clllc.c.',
  '..cc.ccc..',
]
const CAT_B = put(CAT, [[5, 9, '.'], [5, 8, 'c'], [4, 9, 'c']])
const KITTEN: Sprite = {
  a: CAT,
  conduct: [CAT, CAT_B, put(CAT, [[3, 2, 'c'], [3, 6, 'c']]), put(CAT_B, [[0, 7, '.'], [0, 8, 'c']])],
  sleep: ['', '', '', '.c..c.....', 'cccccccc..', 'csccsccccc', 'ccaacccccc', 'sssssssc..'],
  wave: [put(CAT, [[5, 1, 'c'], [4, 0, 'l']]), put(CAT_B, [[5, 1, 'c'], [4, 0, 'l']])],
}
cast('cute-cat', KITTEN, [0xf2a65a, 0x9ba7c0, 0xf4f0e8, 0xd9b98c])

const GHOST: Sprite = {
  a: ['...cccc', '..cccccc', '.cckcckcc', '.caccccac', '.cccccccc', '.cccccccc', '.cccccccc', '.cc.cc.cc'],
  b: ['..cccc', '.cccccc', 'cckcckcc', 'caccccac', 'cccccccc', 'cccccccc', 'cccccccc', 'c.cc.cc.c'],
}
const ROBOT: Sprite = {
  a: ['....i', '....x', '.cccccccc', 'xclkllklcx', 'xcllddllcx', '.cccccccc', '..cscsc', '..ss..ss'],
  b: ['....m', '....x', '.cccccccc', 'xclkllklcx', 'xcllddllcx', '.cccccccc', 'x.cscsc.x', '..ss..ss'],
  lid: 'l',
}
const FROG: Sprite = {
  a: ['', '.cc...cc', 'cwkc.cwkc', 'ccccccccc', 'cacccccac', 'ccdddddcc', '.clllllc', 'cc.....cc'],
  b: ['', '', '.cc...cc', 'cwkc.cwkc', 'ccccccccc', 'cacdddcac', 'cclllllcc', 'c.c...c.c'],
  sleep: ['', '', '.cc...cc', 'cccc.cccc', 'ccccccccc', 'cacdddcac', 'cclllllcc', 'c.c...c.c'],
}
const PENGUIN: Sprite = {
  a: ['...cccc', '..cccccc', '.ccwwwwcc', '.cwkwwkwc', '.cwwoowwc', 'ccwwwwwwcc', '.cwwwwwwc', '..oo..oo'],
  b: ['', '...cccc', '..cccccc', '.ccwwwwcc', 'ccwkwwkwcc', 'c.cwoowc.c', '.cwwwwwwc', '..oo..oo'],
  lid: 'w',
}
const BUNNY: Sprite = {
  a: ['..ca..ac', '..ca..ac', '..cc..cc', '.cccccccc', '.cckcckcc', '.cacmmcac', '..cccccc', '..ll..ll'],
  b: ['..ca', '..ca..accc', '..cc..cc', '.cccccccc', '.cckcckcc', '.cacmmcac', '..cccccc', '..ll..ll'],
}
const BEAR: Sprite = {
  a: ['.cc....cc', '.csccccsc', '.cccccccc', '.cckcckcc', '.cclddlcc', '.acllllca', '.cccccccc', '.cc....cc'],
}
const DUCK: Sprite = {
  a: ['...ccc', '..ccccc', '..ckccc', 'ooocccc', '...cccc..c', '..cccccccc', '..clllccc', '...ccccc'],
  b: ['', '...ccc', '..ccccc', '..ckccc', 'ooocccc..c', '..ccclllcc', '..cccccc', '...ccccc'],
}
const OCTOPUS: Sprite = {
  a: ['...cccc', '..cccccc', '.cccccccc', '.cckcckcc', '.caccccac', '.cccccccc', '.cc.cc.cc', 'c..c..c..c'],
  b: ['', '...cccc', '..cccccc', '.cccccccc', '.cckcckcc', '.caccccac', 'cccccccccc', '.c..c..c'],
}
const ALIEN: Sprite = {
  a: ['.l....l', '..c..c', '..cccc', '.cccccc', 'ckkcckkc', '.cccccc', '..cmmc', '...cc'],
  b: ['l......l', '.c....c', '..cccc', '.cccccc', 'ckkcckkc', '.cccccc', '..cddc', '...cc'],
}
const CACTUS: Sprite = {
  a: ['....pp', '...cccc', '..cccccc', 'c.ckcckc.c', 'ccaccccacc', '..cccccc', '.oooooooo', '..oooooo'],
  b: ['....pp', '...cccc', 'c.cccccc.c', 'c.ckcckc.c', 'ccaccccacc', '..cccccc', '.oooooooo', '..oooooo'],
}
const JELLY: Sprite = {
  a: ['...cccc', '..clcccc', '.cccccccc', '.cckcckcc', '.caccccac', '.c.c..c.c', '..c.cc.c', '.c..c..c'],
  b: ['', '...cccc', '..clcccc', '.cccccccc', '.cckcckcc', '.caccccac', '..c.cc.c', '.c.c..c.c'],
}
const FOX: Sprite = {
  a: ['c.......c', 'cc.....cc', 'ccccccccc', 'cckccckcc', 'wwwcdcwww', '.wwwwwww.c', '..ccccc.cc', '..c...c.cw'],
  b: ['c.......c', 'cc.....cc', 'ccccccccc', 'cckccckcc', 'wwwcdcwww', '.wwwwwww', '..ccccc.cc', '..c...cccw'],
}
const PANDA: Sprite = {
  a: ['.qq....qq', '.qwwwwwwq', '.wwwwwwww', '.wqkwwkqw', '.wwwddwww', '.cccccccc', '.qwwwwwwq', '..qq..qq'],
  lid: 'q',
}
const HAMSTER: Sprite = {
  a: ['', '..cc..cc', '.cccccccc', 'cckcccckcc', 'caclddlcac', 'cllllllllc', '.cllllllc', '..aa..aa'],
  b: ['', '', '..cc..cc', '.cccccccc', 'cckcccckcc', 'aaclddlcaa', 'cllllllllc', '.caa..aac'],
}
const OWL_A = ['.c......c', '.cccccccc', '.cwwccwwc', '.cwkcckwc', '.cccooccc', '.cllllllc', '.cllllllc', 'jjojjjjojj']
const OWL: Sprite = {
  a: OWL_A,
  b: put(OWL_A.map(r => r.padEnd(10, '.')), [[2, 0, 'c'], [3, 0, 'c'], [4, 0, 'c'], [2, 9, 'c'], [3, 9, 'c'], [4, 9, 'c']]),
  sleep: OWL_A.map((r, i) => (i === 2 ? r.replace(/w/g, 'c') : i === 3 ? r.replace(/[wk]/g, 's') : r)),
}
const WHALE: Sprite = {
  a: ['..e.e', '...e', '..ccccc..c', '.ccccccccc', 'cckccccccc', 'calllllcc', '.llllllc', ''],
  b: ['...e', '..e.e', '..ccccc', '.cccccccc', 'cckccccccc', 'calllllccc', '.llllllc.c', ''],
}
const DINO: Sprite = {
  a: ['.....cccc', '.....ckccc', '.....ccccc', 'c...cccc', 'cc.ccccl', '.cccllll', '..cccccc', '..cc..cc'],
  b: ['.....cccc', '.....ckccc', '.....ccddd', 'c...cccc', 'cc.cccc.l', '.cccllll', '..cccccc', '..c..cc'],
}
const STAR: Sprite = {
  a: ['....cc', '....cc', 'cccccccccc', '.cckcckcc', '..caccac', '..cccccc', '.ccc..ccc', '.cc....cc'],
  b: ['....cc', 'w...cc...w', '.cccccccc', '.cckcckcc', '..caccac', '..cccccc', '.ccc..ccc', 'cc......cc'],
}
const HEART: Sprite = {
  a: ['.ccc..ccc', 'cwcccccccc', 'cccccccccc', 'cckcccckcc', '.cacddcac', '..cccccc', '...cccc', '....cc'],
  b: ['', '..cc..cc', '.cwcccccc', '.cckcckcc', '.cacddcac', '..cccccc', '...cccc', '....cc'],
}
const COFFEE: Sprite = {
  a: ['...x.x', '..x.x', '.cjjjjjc', '.ckccckcc', '.cacdcac.c', '.cccccccc', '..ccccc', '.xxxxxxxx'],
  b: ['..x.x', '...x.x', '.cjjjjjc', '.ckccckcc', '.cacdcac.c', '.cccccccc', '..ccccc', '.xxxxxxxx'],
}
const ONIGIRI: Sprite = {
  a: ['....ww', '...wwww', '..wwwwww', '..wkwwkw', '.wawwwwaw', 'wwwwddwwww', 'wwccccccww', '.wccccccw'],
  lid: 'w',
}
const AXOLOTL: Sprite = {
  a: ['.s......s', 's.cccccc.s', 'sccccccccs', 'scckcckccs', '.cacddcac', '..cccccc', '..cllllc', '..c.cc.c'],
  b: ['s........s', '.scccccccs', 'sccccccccs', '.cckcckcc', 'scacddcacs', '..cccccc', '..cllllc', '.c..cc..c'],
}
const BEE: Sprite = {
  a: ['..d....d', '...d..d', 'ww.cccc.ww', 'wwckcckcww', '..cccccc', '..qqqqqq', '..cccccc', '....qq'],
  b: ['..d....d', 'ww.d..d.ww', 'ww.cccc.ww', '..ckcckc', '..cccccc', '..qqqqqq', '..cccccc', '....qq'],
}
const SNAIL: Sprite = {
  a: ['.k.k', '.t.t.cccc', '.t.tccsscc', '.tttcsccsc', '.tttcscscc', '.tttccsscc', 'tttttttttt', ''],
  b: ['', '.k.k.cccc', '.t.tccsscc', '.tttcsccsc', '.tttcscscc', '.tttccsscc', 'tttttttttt', ''],
  lid: 't',
}
const CHICK: Sprite = {
  a: ['....cc', '...cccc', '..cccccc', '.cckcckcc', '.cacoocac', '.lccccccl', '..cccccc', '...o..o'],
  b: ['....cc', '...cccc', '..cccccc', 'lcckcckccl', '.cacoocac', '.cccccccc', '..cccccc', '...o..o'],
}
const SAKURA: Sprite = {
  a: ['....cc', '.cc.cc.cc', '.cciiiicc', '..ikiiki', '.ccimmicc', '.cc.cc.cc', '....ff', '..fffff'],
  b: ['', '....cc', '.cc.cc.cc', '.cciiiicc', '..ikiiki', '.ccimmicc', '.cc.ff.cc', '..fffff'],
  lid: 'i',
}

for (const [name, s] of [
  ['ghost', GHOST], ['robot', ROBOT], ['frog', FROG], ['penguin', PENGUIN], ['bunny', BUNNY], ['bear', BEAR],
  ['duck', DUCK], ['octopus', OCTOPUS], ['alien', ALIEN], ['cactus', CACTUS], ['jellyfish', JELLY], ['fox', FOX],
  ['panda', PANDA], ['hamster', HAMSTER], ['owl', OWL], ['whale', WHALE], ['dino', DINO], ['star', STAR],
  ['pixel-heart', HEART], ['coffee', COFFEE], ['onigiri', ONIGIRI], ['axolotl', AXOLOTL], ['bee', BEE],
  ['snail', SNAIL], ['chick', CHICK], ['sakura', SAKURA],
] as [string, Sprite][]) cast(name, s)
// claude: a square critter with two eyes, arm nubs and four legs; throws its arms up, crouches to sleep
const CLAUDE = ['', '.cccccccc', '.ckcccckc', 'cccccccccc', '.cccccccc', '.cssssssc', '.c.c..c.c', '.c.c..c.c']
const CLAUDE_UP = ['c........c', 'ccccccccc', '.ckcccckc', '.cccccccc', '.cccccccc', '.cssssssc', '.c.c..c.c', '.c.c..c.c']
cast('claude', {
  a: CLAUDE,
  conduct: [CLAUDE, CLAUDE_UP, CLAUDE, ['', '.cccccccc', '.ckcccckc', 'cccccccccc', '.cccccccc', '.cssssssc', '..c.cc.c', '..c.cc.c']],
  sleep: ['', '', '', '.cccccccc', '.cccccccc', 'cccccccccc', '.cssssssc', '.c.c..c.c'],
  wave: [['.........c', '.cccccccc.', '.ckcccckc', 'ccccccccc', '.cccccccc', '.cssssssc', '.c.c..c.c', '.c.c..c.c'], CLAUDE],
}, [0xd97757, 0x6a9bcc, 0x788c5d, 0xe3dacc])
// palette variants of the sprites above
cast('pastel', BUNNY, [0xffc8dd, 0xbde0fe, 0xcaffbf, 0xfdffb6])
cast('candy', HEART, [0xff8fc8, 0xff5c8a, 0xffc2e2, 0xc86bff])
cast('ocean', WHALE, [0x2a6fdb, 0x2ec4b6, 0x5ab0ff, 0x7ef0c8])
cast('autumn', FOX, [0xd9534f, 0xf08a24, 0xc9a227, 0xa0703c])
cast('midnight', OWL, [0x5b5fc7, 0x3d7ea6, 0x7a5ba6, 0x9aa5c8])

// famous color schemes: role coats from the scheme's accents; k/d (eyes, details) its background,
// w its foreground, a its pink or red, o its orange, i its yellow
const scheme = (bg: number, fg: number, a: number, o: number, i: number) => ({ k: bg, d: bg, w: fg, a, m: a, p: a, o, i })
cast('tokyo-night', JELLY, [0xbb9af7, 0x7aa2f7, 0x9ece6a, 0xff9e64], scheme(0x1a1b26, 0xc0caf5, 0xf7768e, 0xff9e64, 0xe0af68))
cast('catppuccin', KITTEN, [0xcba6f7, 0x89b4fa, 0xa6e3a1, 0xfab387], scheme(0x11111b, 0xcdd6f4, 0xf5c2e7, 0xfab387, 0xf9e2af))
cast('github', ROBOT, [0xbc8cff, 0x58a6ff, 0x3fb950, 0xf0883e], { ...scheme(0x0d1117, 0xe6edf3, 0xff7b72, 0xffa657, 0xd29922), x: 0x8b949e, m: 0xff7b72 })
cast('dracula', GHOST, [0xbd93f9, 0x8be9fd, 0x50fa7b, 0xffb86c], scheme(0x282a36, 0xf8f8f2, 0xff79c6, 0xffb86c, 0xf1fa8c))
cast('nord', PENGUIN, [0xb48ead, 0x81a1c1, 0xa3be8c, 0xd08770], scheme(0x2e3440, 0xeceff4, 0xbf616a, 0xd08770, 0xebcb8b))
cast('gruvbox', BEAR, [0xd3869b, 0x83a598, 0xb8bb26, 0xfe8019], scheme(0x282828, 0xebdbb2, 0xfb4934, 0xfe8019, 0xfabd2f))
cast('solarized', STAR, [0x6c71c4, 0x268bd2, 0x859900, 0xcb4b16], scheme(0x002b36, 0xfdf6e3, 0xd33682, 0xcb4b16, 0xb58900))
cast('one-dark', ALIEN, [0xc678dd, 0x61afef, 0x98c379, 0xd19a66], scheme(0x282c34, 0xabb2bf, 0xe06c75, 0xd19a66, 0xe5c07b))
cast('monokai', FROG, [0xae81ff, 0x66d9ef, 0xa6e22e, 0xfd971f], scheme(0x272822, 0xf8f8f2, 0xf92672, 0xfd971f, 0xe6db74))
cast('rose-pine', BUNNY, [0xc4a7e7, 0x9ccfd8, 0xebbcba, 0xf6c177], scheme(0x191724, 0xe0def4, 0xeb6f92, 0xebbcba, 0xf6c177))
cast('everforest', CACTUS, [0xd699b6, 0x7fbbb3, 0xa7c080, 0xe69875], scheme(0x2d353b, 0xd3c6aa, 0xe67e80, 0xe69875, 0xdbbc7f))
cast('kanagawa', WHALE, [0x957fb8, 0x7e9cd8, 0x98bb6c, 0xffa066], { ...scheme(0x1f1f28, 0xdcd7ba, 0xd27e99, 0xffa066, 0xe6c384), e: 0x7fb4ca })
cast('ayu', FOX, [0xd2a6ff, 0x59c2ff, 0xaad94c, 0xff8f40], scheme(0x0b0e14, 0xbfbdb6, 0xf07178, 0xff8f40, 0xe6b450))
cast('material', OWL, [0xc792ea, 0x82aaff, 0xc3e88d, 0xf78c6c], { ...scheme(0x263238, 0xeeffff, 0xf07178, 0xffcb6b, 0xffcb6b), j: 0x546e7a })
cast('synthwave-84', HEART, [0xff7edb, 0x36f9f6, 0x72f1b8, 0xfede5d], scheme(0x262335, 0xffffff, 0xfe4450, 0xf97e72, 0xfede5d))

/** Every theme name `theme` in config.json takes. */
export const THEME_NAMES = Object.keys(THEMES)
const known = (name: string | null) => (name && Object.hasOwn(THEMES, name) ? name : 'disco')
/** The band's frames for this session's theme and role. */
export function framesOf(name: string | null, who: string | null): Record<Mood, string[][]> {
  const set = THEMES[known(name)]!
  return set[who ?? ''] ?? set.orchestrator!
}
/** The colors of the theme's pixel letters. */
export function paletteOf(name: string | null): Record<string, number> {
  return PAL[known(name)] ?? PALETTE
}
Object.assign(COATS_OF, {
  disco: COATS,
  slime: [PALETTE.s!, PALETTE.b!, PALETTE.a!, PALETTE.i!],
  mushroom: [PALETTE.P!, PALETTE.b!, PALETTE.o!, PALETTE.G!],
})

const hex = (n: number) => `#${n.toString(16).padStart(6, '0')}`

/** The board's colors for theme `name`: a color scheme theme's own, else the disco neon. */
export function inkOf(name: string | null): Ink {
  const k = known(name)
  const s = SCHEME_OF[k]
  const coats = COATS_OF[k] ?? COATS
  if (!s) return { ...DISCO_INK }
  return {
    pink: hex(s.a), lavender: hex(coats[0]!), cyan: hex(coats[1]!), green: hex(coats[2]!), yellow: hex(s.i),
    red: DISCO_INK.red, magenta: hex(mix(s.a, coats[0]!, 0.5)), white: hex(s.w), dim: hex(mix(s.w, s.k, 0.55)), ink: hex(s.k),
  }
}

/** The colors of theme `name`'s PMs on the board, the first PM the first: its role coats in turn. */
export function pmInks(name: string | null): string[] {
  return (COATS_OF[known(name)] ?? COATS).map(hex)
}

/** The board's colors for theme `name`, where the board and its marks read them. */
function retint(name: string | null) {
  if (tinted === known(name)) return
  tinted = known(name)
  Object.assign(INK, inkOf(name))
  Object.assign(STATUS, {
    working: ['●', 'working', INK.green], idle: ['○', 'idle', INK.dim], blocked: ['!', 'blocked', INK.yellow],
    dead: ['✗', 'dead', INK.red], off: ['–', 'off', INK.dim],
  })
  Object.assign(TODO, { completed: ['✓', INK.green], in_progress: ['▸', INK.pink], pending: ['○', INK.white] })
  NOTES.splice(0, NOTES.length, ['Decision needed', '?', 'decide', INK.yellow], ['Blocked', '✗', 'blocked', INK.red],
    ['To check', '!', 'check', INK.magenta])
}

/** A PM's color on the board: its place among the board's PMs picks a coat. */
function pmInk(tree: BoardPm[], name: string): string {
  const inks = pmInks(theme)
  const at = Math.max(0, tree.findIndex(r => r.name === name))
  return inks[at % inks.length]!
}

function cells(pixels: string[], pal: Record<string, number>): string {
  const words = new Uint32Array(W * 4 * 3)
  for (let row = 0; row < 4; row++) {
    for (let col = 0; col < W; col++) {
      const top = pal[pixels[row * 2]?.[col] ?? '.']
      const bottom = pal[pixels[row * 2 + 1]?.[col] ?? '.']
      const at = (row * W + col) * 3
      if (top === undefined && bottom === undefined) words.set([0x20, DEFAULT, DEFAULT], at)
      else if (top === undefined) words.set([0x2584, bottom ?? DEFAULT, DEFAULT], at) // ▄
      else words.set([0x2580, top, bottom ?? DEFAULT], at) // ▀
    }
  }
  return (new Uint8Array(words.buffer) as any).toBase64()
}

function frameCells(m: Mood, i: number): string {
  const list = framesOf(theme, role)[m]
  return cells(list[Math.floor(i) % list.length] ?? [], paletteOf(theme))
}

/** The band's mood from the board and the agent's own turn. */
function moodOf(tree: BoardPm[], working: boolean): Mood {
  const jobs = tree.flatMap(r => r.jobs)
  if (jobs.some(j => j.pending)) return 'wave'
  const all = nodes(tree)
  const open = jobs.filter(j => j.phase !== 'done' && j.phase !== 'failed')
  if (open.some(j => j.agents.some(n => n.status === 'dead')) || tree.some(r => r.pm?.status === 'dead' && r.jobs.some(j => open.includes(j)))) {
    return 'stop'
  }
  return working || all.some(n => n.status === 'working') ? 'conduct' : 'rest'
}

/** What OKe's status line row shows for this session, or null: a session that is no OKe PM or orchestrator. */
async function statusOf($: any): Promise<StatusBits | null> {
  // a session that is no OKe agent and bound to no PM asks nothing more: every session draws the status line
  const got = role === null ? await read($, learned) : null
  if (role === null && !got) return null
  const me = await selfUsage($)
  const ctx = me.percent
  const at = (n: number | undefined) => (typeof n === 'number' ? Math.round(n) : undefined)
  if (got) return { who: got.pm, ctx: at(ctx), memory: got.memory ?? null, today: got.today, cost: got.cost }
  const tree = await read($, board)
  if (role === 'pm' && agentName) {
    const jobs = tree.flatMap(r => r.jobs).filter(isOpen).length
    return { who: agentName, ctx: at(ctx), memory: pmStats?.memory ?? null, today: pmStats?.today, jobs }
  }
  if (role !== 'orchestrator') return null
  const open = tree.flatMap(r => r.jobs.filter(isOpen).map(j => ({ j, pm: r.pm })))
  const handovers = tree.flatMap(r => r.jobs).filter(j => j.handover === 'waiting').length
  return {
    who: 'OKe', orchestrator: true, ctx: at(ctx),
    waits: open.filter(({ j }) => j.pending && QUESTIONS.includes(j.pending)).length + handovers,
    working: open.filter(({ j, pm }) => jobActive(j, pm)).length,
    pms: tree.filter(r => r.pm).map(r => ({ name: r.name, on: pmActive(r) })),
    cost: me.cost,
  }
}

async function openBoard($: any) {
  // the board's own dark ground: its neon colors read the same on a light terminal
  // wide enough for a card's name, step and go on one row (seen live: the default share was 23 columns)
  return $.ui.open({ id: PANE, title: 'OKe board', backgroundColor: INK.ink, columns: 44 })
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    // herdr pane, else this Claude session (bg children)
    // the process env has no session id (seen live): ask the session itself
    sessionId = await $.session.id()
    pane = (await $.env.get('HERDR_PANE_ID')) || `session:${sessionId}`
    childFolder = (await $.env.get('OKE_FOLDER')) || null
    if (!pane) return r
    // A process that died during a backoff leaves its marker; this one starts clean.
    if (await okeRunning($)) await clearRetry($)
    if (role === null) {
      // a hot reload cleared the module state: the guards hold again before the tick answers
      const was = await read($, who)
      if (was) {
        role = was.role
        folder = was.folder
        named = was.named  // a role oke recorded clears again when oke stops naming it
        // the agent was at work before the reload: an idle one never ends a turn again, so its mail
        // would wait for good (seen live: a PM reloaded at a turn's end got no job for an hour). A
        // turn still running takes a submitted prompt after it ends.
        if (inTurn === null) inTurn = false
      }
      if (!jobSubagents.size) {
        for (const [id, s] of Object.entries((await read($, subagentsKept)) ?? {})) jobSubagents.set(id, s)
      }
    }
    await tick($)
    if (role === 'orchestrator') {
      void watchPms($).then(() => flushWaits($))
    }
    if (role === 'orchestrator') {
      const opened = await openBoard($)
      if (!opened.isPlaced) $.ui.status('OKe: /oke:board opens the board')
    }
    // An unknown pane may become a PM once spawn
    // records it, or the orchestrator after /oke:team: look at it only every minute,
    // so the many non-OKe sessions inside herdr do not run python every 10 s.
    // The first minute ticks every time: spawn records a new PM a moment after it starts.
    let skipped = 0
    let early = UNKNOWN_EVERY
    $.clock.every(TICK_MS, () => {
      if (role === null && !boardShown && --early < 0 && ++skipped < UNKNOWN_EVERY) return
      skipped = 0
      if (role !== 'orchestrator') return tick($)
      return tick($).then(() => watchPms($)).then(() => flushWaits($))
    })
    // a plain session's learned line: now, and after each turn (in turn.complete)
    await refreshLearned($)
    // a PM's mail on its own timer: a tick that fails or runs long does not hold it
    $.clock.every(TICK_MS, () => takeMail($))
    // The conductor moves while there is something to show; rest breathes at half speed.
    $.clock.every(400, () => {
      if (!bandId || mood === 'stop') return
      frame += 1
      if (mood === 'rest' && frame % 2) return
      void $.ui.blit({ requestId: bandId, key: 'conductor', cells: frameCells(mood, mood === 'rest' ? frame / 2 : frame) })
    })
    return r
  })

  // Each agent's own task list goes to its folder, where the board reads it.
  on('tool.call', async ($, e: any, next) => {
      if (aliases.length) {
        const fix: Record<string, string> = {}
        for (const k of ['file_path', 'notebook_path', 'path', 'command']) {
          if (typeof e[k] === 'string' && canonPaths(e[k], aliases) !== e[k]) fix[k] = canonPaths(e[k], aliases)
        }
        if (Object.keys(fix).length) e = { ...e, ...fix }
      }
      if (e.tool === 'Bash' && /python3\s/.test(String(e.command ?? '')) && /oke\.py/.test(String(e.command))) {
        const command = withPython(String(e.command), await findPython($))
        if (command !== e.command) e = { ...e, command }
      }
      if (role === null) {
        // a reload cleared the module state and a team agent's call came before session.start restored its
        // role: ask the kept role first. Only a session with none kept is unguarded.
        const was = await read($, who)
        if (was) {
          role = was.role
          folder = was.folder
          named = was.named
        }
      }
      const sub = loopId(e)
      // still no role: a session OKe started carries OKE_TEAM in its env, and its guards stay on
      const team = role === null && (e.tool === 'Bash' || e.tool === 'PowerShell')
        && (await $.env.get('OKE_TEAM')) === '1'
      // destructive git is refused to the main loops; a PM's work and review subagents run any git, its other
      // subagents (planner fork, researcher, explore) read only
      const readOnly = role === 'pm' && sub !== undefined && !['oke:worker', 'oke:reviewer'].includes(jobSubagents.get(sub)?.type ?? '')
      if ((e.tool === 'Bash' || e.tool === 'PowerShell')
        && (sub === undefined && (role === 'orchestrator' || role === 'pm' || team) || readOnly)) {
        const denied = gitDenied(String(e.command ?? ''), role ?? 'team', readOnly)
        if (denied) {
          logFeedback($, 'deny', `${e.tool} refused to ${role ?? 'team'}${readOnly ? ' (read-only subagent)' : ''}: ${denied}`, agentName ?? undefined)
          return { deny: denied }
        }
      }
      if (role === 'pm' && e.tool === 'Agent' && sub !== undefined
        && ['oke:worker', 'oke:reviewer'].includes(String(e.subagent_type ?? ''))) {
        logFeedback($, 'deny', `a PM subagent tried to start ${e.subagent_type}`, agentName ?? undefined)
        return { deny: SUB_STARTS_JOB_AGENT }
      }
      if (role) {
        const denied = stateDenied(e.tool, e, home)
        if (denied) {
          logFeedback($, 'deny', `${e.tool} refused to ${role}: ${denied}`, agentName ?? undefined)
          return { deny: denied }
        }
      }
      if (role === 'pm' && e.tool === 'Agent' && !sub && String(e.subagent_type ?? '') === 'oke:reviewer' && !e.resume
        && !reviewAssignment(e)) {
        // `Review job <job>.`: OKe writes the round's review assignment itself (`job reviewer`), from the
        // prompt's `Files:` line and `Earlier findings:`
        const asked = /^\s*Review job\s+([a-z0-9][a-z0-9-]*)/i.exec(String(e.prompt ?? ''))
        if (asked) {
          const reviewed = asked[1]!.toLowerCase()
          const r = await okeCall($, ['job', 'reviewer', reviewed, '--prompt', '-'],
            { stdin: String(e.prompt) })
          if (!r.ok || typeof r.out?.prompt !== 'string') {
            logFeedback($, 'deny', `review assignment for ${reviewed} failed: ${r.err || 'unknown'}`, agentName ?? undefined)
            return { deny: `OKe: ${r.err || 'the review assignment could not be written'}` }
          }
          e = { ...e, prompt: `${r.out.prompt}\n\n${e.prompt}` }
        }
      }
      if (role === 'orchestrator' && e.tool === 'AskUserQuestion' && !sub) e = await withPlanPreview($, e)
      if (role === 'pm' && e.tool === 'Agent' && !sub && String(e.subagent_type ?? '') === 'oke:worker' && !e.resume) {
        const named = subagentJob('oke:worker', String(e.prompt ?? ''))
        const ok = named ? await oke($, ['job', 'subagent-ok', named.job]) : null
        if (named && ok && ok.ok === false) {
          logFeedback($, 'deny', `PM started a work subagent for ${named.job} without job work`, agentName ?? undefined)
          return { deny: WORKER_IS_A_SESSION(named.job) }
        }
      }
      if (role === 'pm' && e.tool === 'Agent' && !sub) {
        if (String(e.subagent_type ?? '') === 'oke:reviewer') e = withReviewerModel(e, reviewerModel)
        const named = subagentJob(String(e.subagent_type ?? 'general-purpose'), String(e.prompt ?? ''))
        if (named?.kind === 'planner' && agentName) {
          const pms = await oke($, ['pm', 'list'])
          const me = Array.isArray(pms) ? pms.find((p: any) => p?.name === agentName) : null
          e = { ...e, prompt: withPlaces(String(e.prompt ?? ''), (me?.places ?? []) as string[], jobInfo, named.job) }
        }
        if (String(e.subagent_type ?? '') === 'oke:worker') await tick($, true)  // its job's worktree, for its cwd
        // as a session's assignment does, its prompt carries what the wikis hold now (frozen for it)
        if (agentName && wantsSnapshot(e)) {
          const snap = await oke($, ['wiki', 'snapshot', '--wiki', agentName])
          const py = await findPython($)
          const script = `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/')
          // the planner runs no command: it gets no feedback line
          const cmd = py && String(e.subagent_type ?? '') !== 'oke:planner' ? `"${py}" "${script}"` : ''
          if (typeof snap?.text === 'string') {
            const text = cmd ? `${snap.text.trim()}\n\n${feedbackLine(cmd)}` : snap.text
            e = { ...e, prompt: withSnapshot(String(e.prompt ?? ''), text) }
          }
        }
      }
      const ran: any = await next(e)
      // a popup the user dismissed: it did ask, so the end of the turn nudges nothing it was about
      if (role === 'orchestrator' && pane && e.tool === 'AskUserQuestion' && !sub) popupDismissed = !answered(ran)
      // /oke:team in a session older than a minute: an unknown pane ticks only every 60 s,
      // so look right after its oke call instead of leaving the band dark for up to a minute
      if (role === null && e.tool === 'Bash' && String(e.command ?? '').includes('oke.py')) void tick($)
      if (role === 'pm' && !sub && ran.deny === undefined && !ran.isError) {
        // the PM tells the orchestrator itself: each `job tell` line its SendMessage carried is sent
        if (e.tool === 'SendMessage' && ran.result?.success !== false) {
          for (const [job, seq] of sentTags(String(e.message ?? ''))) {
            void okeCall($, ['job', 'tell', job, '--sent', String(seq)])
          }
        }
      }
      const tool: string = e.tool
      // a subagent's tasks are its own: only the agent's main loop fills its board
      if (!pane || !TASK_TOOLS.includes(tool) || sub || ran.deny !== undefined || ran.isError) return ran
      const list = await update($, todos, old => applyTask(old, tool, e, ran.result))
      const keep = role === null && childFolder ? childFolder : folder
      if (keep) {
        try {
          await $.fs.write(`${keep}/todos.json`.replace(/\\/g, '/'), JSON.stringify(list))
        } catch {
          // the board just shows the older list
        }
      }
      return ran
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)
    if (!role) {
      // a plain session bound to a PM: one line of what the PM learned today, opening to its last lines
      const got = await read($, learned)
      if (!got) return next(e)
      const { Box, Text, Button } = $.ui.resolve(e) as any
      const open = await read($, learnedOpen)
      return (
        <Box flexDirection="column">
          <Button key="learned" plain onPress={() => void update($, learnedOpen, v => !v)}>
            <Text dimColor wrap="truncate-end"><Text color="magenta">✦</Text>{got.notice
              ? ` ${got.notice.replace(/\s+/g, ' ')}`
              : ` ${got.pm} · learned ${got.today} today${got.cost > 0 ? ` · $${got.cost.toFixed(2)}` : ''}`}</Text>
          </Button>
          {open ? got.lines.slice(-LEARNED_SHOWN).map((l, i) => (
            <Box key={`fact-${i}`}>
              <Text dimColor wrap="truncate-end">{`• ${l.text.replace(/\s+/g, ' ')}`}</Text>
              {l.removed ? '' : <Button key={`forget-${i}`} label=" ✕" onPress={() => void forget($, l.forget)} />}
            </Box>
          )) : null}
        </Box>
      )
    }
    const { Box, Text, Raster, Button } = $.ui.resolve(e) as any
    const tree = await read($, board)
    const unfolded = await read($, bandOpen)
    mood = moodOf(tree, e.props.isWorking)
    bandId = e.requestId
    const words: Record<Mood, [string, string | undefined]> = {
      conduct: ['♫ vibing', 'magenta'], rest: ['☾ chilling', 'cyan'], wave: ['✦ your turn!', 'yellow'], stop: ['✗ stuck', 'red'],
    }
    const width = e.props.bodyColumns - W - 1
    const line = fit(statusParts(role, tree, await selfUsage($)), width)

    const agentDots = (job: BoardJob) => job.agents.map(n => {
      const [mark, , color] = STATUS[n.status] ?? ['·', n.status, undefined]
      const name = n.agent.startsWith(`${job.job}-`) ? n.agent.slice(job.job.length + 1) : n.agent
      return <Text color={color} dimColor={n.status === 'idle'}>{` ${name}${mark}`}</Text>
    })
    const org = orgRows(role, tree)
    const jobCount = org.filter(r => r.job).length
    const folded = jobCount > FOLD_AT && !unfolded
    // folded, the repos and their PMs stay: who is alive is still on screen
    const chart = org.filter(r => !folded || r.repo).map(r => {
      if (r.repo) {
        const pm = r.repo.pm
        const [mark, , color] = pm ? STATUS[pm.status] ?? ['·', pm.status, undefined] : ['', '', undefined]
        return (
          <Text wrap="truncate-end">
            <Text bold color={pmInk(tree, r.repo.name)}>{r.repo.name}</Text>
            {pm ? <Text color={color} dimColor={pm.status === 'idle'}>{` PM${mark}`}</Text> : ''}
          </Text>
        )
      }
      const job = r.job as BoardJob
      const cost = job.agents.reduce((sum, n) => sum + (n.cost ?? 0), 0)
      return (
        <Text wrap="truncate-end">
          <Text dimColor>{role === 'orchestrator' ? (r.last ? '└ ' : '├ ') : '• '}</Text>
          {job.job}
          <Text color={job.pending ? 'yellow' : 'cyan'}>{` ${job.pending ? 'waiting' : job.step ?? STEPS[step(job)] ?? 'done'}`}</Text>
          {job.pending === 'note' && job.note ? <Text dimColor>{` user note ${hhmm(job.note)}`}</Text> : ''}
          {cost ? <Text dimColor>{` ${usd(cost)}`}</Text> : ''}
          {agentDots(job)}
        </Text>
      )
    })
    // a PM's background subagent works without a pane of its own
    const working = org.filter(r => r.job && (r.job.subagent || r.job.agents.some(n => n.status === 'working'))).length
    const toggle = jobCount > FOLD_AT
      ? [<Button key="jobs" plain onPress={() => void update($, bandOpen, v => !v)}>
          <Text dimColor>{`${unfolded ? '▾' : '▸'} ${jobCount} jobs · ${working} working`}</Text>
        </Button>]
      : []
    const [word, color] = words[mood]
    return (
      <Box flexDirection="row">
        <Raster key="conductor" columns={W} rows={4} cells={frameCells(mood, frame)} />
        <Box flexDirection="column" marginLeft={1}>
          <Text bold color={color}>{word}</Text>
          {statusDrawn ? '' : <Text dimColor>{line}</Text>}
          {chart}
          {toggle}
        </Box>
      </Box>
    )
  })

  // OKe's row on the status line, under the person's own statusLine command (terminal only): a plain session's
  // PM, a PM, or the orchestrator's team, in emoji and numbers. config.json `statusline: false` leaves it out.
  on('ui.render', { component: 'StatusLine' }, async ($, e: any, next) => {
    const bits = statusOn && e.props.maxRows > 0 ? await statusOf($) : null
    statusDrawn = !!bits
    if (!bits) return next(e)
    // after the command's last row when no row is spare: only what that row leaves of the width
    const rows = e.props.text ? String(e.props.text).replace(/\n+$/, '').split('\n') : []
    const last = rows.length >= e.props.maxRows ? rows[e.props.maxRows - 1] ?? '' : null
    const width = last === null ? e.props.columns
      : Math.max(1, e.props.columns - cellWidth(last.replace(/\x1b\[[0-9;]*m/g, '')) - ROW_SEP.length)
    const row = statusRow(statusBits(bits), width)
    return next({ ...e, props: { ...e.props, text: withOkeRow(e.props.text, row, e.props.maxRows) } })
  })

  // /oke:board is the plugin's command (commands/board.md): with the mod loaded it opens the pane
  on('command.run', { command: 'oke:board' }, async $ => {
    boardShown = true  // a plain session too: every PM's jobs
    await tick($, true)
    const opened = await openBoard($)
    if (opened.isPlaced) $.ui.status(undefined)
    return { text: 'OKe board opened.' }
  })

  // a closed board: a plain session goes back to looking once a minute, without the board
  on('ui.close', async ($, e: any, next) => {
    if (e.id === PANE) boardShown = false
    return next(e)
  })

  // what each subagent was spawned as: a PM's work subagent writes, its review subagent reviews, the
  // others read only. A work or review subagent runs in its job's folder, and OKe's state keeps its id
  on('agent.spawn', async ($, e: any, next) => {
    // a spawn of the mod's own may come with the Agent tool's field name
    const type = e.fork ? 'fork' : String(e.subagentType ?? e.subagent_type ?? '')
    // only the PM's own main loop starts a job's work or review subagent (its Agent calls are checked); one a
    // subagent starts is never recorded as the job's
    const ownLoop = role === 'pm' && !e.resume && !e.parentAgentId
    const review = ownLoop ? reviewAssignment({ subagent_type: type, prompt: e.prompt }) : null
    const named = ownLoop ? subagentJob(type, String(e.prompt ?? '')) : null
    const job = ownLoop ? (review?.job ?? (named?.kind === 'work' ? named.job : null)) : null
    const cwd = job ? jobInfo[job]?.cwd : null
    let spawn = cwd ? { ...e, cwd } : e
    // every review subagent runs on `models.reviewer`, a full model id too
    if (role === 'pm' && type === 'oke:reviewer' && !e.resume && reviewerModel) spawn = { ...spawn, model: reviewerModel }
    const r: any = await next(spawn)
    const id = r?.agentId ? String(r.agentId) : null
    const known = id && e.resume ? jobSubagents.get(id) : undefined
    const mine: JobSubagent | null = id && job ? { job, type, target: review?.path ?? null }
      : known ? { ...known, ended: false } : null
    if (id && mine) {
      jobSubagents.set(id, mine)
      await keepSubagents($)
      void oke($, ['job', 'subagent', mine.job, id, '--type', mine.type, ...(mine.target ? ['--target', mine.target] : [])])
    }
    const usageJob = mine?.job ?? (named?.kind ? named.job : null)
    if (id && usageJob) usageJobs.set(id, usageJob)
    return r
  })

  on('classic.StopFailure', async ($, e: any, next) => {
    if (e.agent_id) return next(e)  // a subagent's error is not the main turn's
    lastError = String(e.error ?? '')
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    inTurn = true
    escaped = false
    quietUntil = 0  // the person typed after their Esc: the next turn's end delivers as usual
    // The person typed during a backoff: their turn replaces the retry.
    pending?.cancel()
    pending = null
    // a new PM's first turn can run before spawn records it: its guardrails hold from the first tool call
    const said = role === null ? promptRole(String((e as any).text ?? '')) : null
    if (said) {
      role = said.role
      folder = said.folder
      named = true
      await update($, who, () => ({ role: said.role, folder: said.folder, named: true }))
    }
    if (role === 'orchestrator' && pane) {
      const text = String((e as any).text ?? '')
      const pms = /PM/i.test(text) ? await oke($, ['pm', 'list']) : null
      const pm = Array.isArray(pms) ? namedPm(text, pms.map((p: any) => String(p?.name ?? '')).filter(Boolean)) : null
      if (pm) return next({ ...e, text: text + NAMED_PM_NOTE(pm) })
    }
    return next(e)
  })

  on('turn.complete', async ($, e: any, next) => {
    if (e.agentId === undefined) void refreshLearned($)
    // a subagent's turn ends with its own turn.complete: retry and compaction are the main loop's
    if (e.agentId !== undefined) {
      const id = String(e.agentId)
      const mine = jobSubagents.get(id)
      const reason = String(e.reason ?? (e.isAborted ? 'aborted' : 'answer'))
      // subagents' turns too: they are part of the agent's cost
      const usage = logUsage($, e)
      let saved: Promise<boolean> = Promise.resolve(false)
      if (mine) {
        jobSubagents.set(id, { ...mine, ended: true })
        void keepSubagents($)
        void oke($, ['job', 'subagent', mine.job, id, '--ended'])
        // its answer is the job's work or review report: saved here, so no PM can leave it unsaved
        const answer = e.isAborted ? '' : String(e.answer ?? '')
        let report = mine.type === 'oke:reviewer' ? reviewReport(answer) : workReport(answer)
        if (!report && mine.type === 'oke:reviewer' && answer.trim()) {
          // the round it reviewed: its assignment's `seq:`
          report = reviewReport(answer, mine.target ? await assignmentSeq($, mine.target) : null)
        }
        const file = mine.type === 'oke:reviewer'
          ? mine.target?.replace(/assignment\.md$/, 'report.md')
          : home ? `${home}/jobs/${mine.job}/${mine.job}-w/report.md` : null
        saved = (async () => {
          if (!report || !file) return false
          try {
            await $.fs.write(file.replace(/\\/g, '/').replace(/^\/([a-zA-Z])\//, '$1:/'), report)
          } catch {
            // the PM has the answer all the same
          }
          return true
        })()
      }
      await usage
      await saved
      return next(e)
    }
    await logUsage($, e)
    const r = await next(e)
    if (!pane) {
      inTurn = false
      return r
    }
    if (folder) {
      // the job's cost on the PM's and the orchestrator's status line
      const self = await selfUsage($)
      if (self.cost !== undefined) {
        try {
          await $.fs.write(`${folder}/usage.json`.replace(/\\/g, '/'), JSON.stringify({ usd: self.cost }))
        } catch {
          // the job's cost just lags
        }
      }
    }
    if (e.reason !== 'error') {
      if (attempt > 0 || e.reason === 'aborted') await clearRetry($)
      // a compaction about to run goes first; it takes the mail when it is done
      const compacting = e.reason !== 'aborted' && await compactAtBoundary($)
      if (e.reason === 'aborted' && role === 'orchestrator') {
        // the person stepped in (Esc) and may type next: the waits' results go in once the prompt box has
        // stayed empty for a while (a tick looks again), never right away
        inTurn = false
        quietUntil = (await $.clock.now()) + ESC_QUIET_MS
        $.clock.after(ESC_QUIET_MS, () => void flushWaits($))
      } else if (e.reason === 'aborted') {
        inTurn = null  // the person stepped in (Esc) and may type next: mail waits while the prompt box holds text
        escaped = true
      } else if (!compacting) {
        inTurn = false
        escaped = false
        for (const [pm, how] of paused) if (how === 'sent') paused.delete(pm)
        // after this turn has settled
        $.clock.after(0, () => (role === 'orchestrator' ? void checkPending($).then(() => flushWaits($))
          : role === 'pm' ? void flushTold($).then(() => tick($, true)).then(() => takeMail($)) : takeMail($)))
      }
      return r
    }
    attempt += 1
    const kind = lastError
    lastError = ''
    const out = await oke($, ['api-retry', ...here(), '--attempt', String(attempt), '--error', kind])
    if (out?.action === 'retry') {
      $.ui.status(`OKe: API error (${kind || 'unknown'}), retry ${attempt}/${out.limit} in ${out.delay}s`)
      pending?.cancel()
      pending = $.clock.after(out.delay * 1000, () => void submitRetry($, kind))
    } else if (out?.action === 'give_up') {
      attempt = 0
      $.ui.status(`OKe: API error (${kind || 'unknown'}), automatic retry stopped`)
      if (role === 'orchestrator') void $.ui.notify(`OKe orchestrator stopped on an API error: ${kind || 'unknown'}`)
    } else {
      attempt = 0  // not an OKe session
    }
    inTurn = false  // a retry armed above holds the mail (pending)
    return r
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button, Raster } = $.ui.resolve(e) as any
    boardId = e.requestId
    boardShown = true  // drawn, so open: also after a reload cleared the flag
    retint(theme)
    const spins: string[] = []
    const spinner = (key: string) => {
      spins.push(key)
      return <Raster key={key} columns={1} rows={1} cells={spinCells(spinAt)} />
    }
    const tree = await read($, board)
    const open = await read($, expanded)
    const shut = await read($, folded)
    const times = await read($, since)
    cheering = await read($, cheer)
    // an entry whose timer was lost (a reload within its moment) is past its time all the same
    const clockNow = await $.clock.now()
    // the orchestrator's own task list: the person watches this session most of the time
    const mine = role === 'orchestrator' ? await read($, todos) : []
    const now = Date.now()
    if (tree.length === 0 && mine.length === 0) {
      spinTo($, [])
      return <Text color={INK.dim}>No OKe work yet.</Text>
    }
    // the neon strip across the top: it flows while someone works, and stands still otherwise
    neonWidth = Math.max(1, Math.min(512, e.props.bodyColumns || 1))
    if (tree.some(pmActive)) spins.push('neon')
    const neon = <Raster key="neon" columns={neonWidth} rows={1} cells={neonCells(spinAt, neonWidth)} />

    // in progress first, each with how it goes (board.md's Now), then planned, then done
    const todoRows = (list: Todo[], now: string[] = []) => TODO_ORDER.flatMap(status =>
      list.filter(t => (TODO[t.status] ? t.status : 'pending') === status).flatMap(t => {
        const [tm, tc] = TODO[status]!
        return [
          <Text color={tc} dimColor={status === 'completed'} bold={status === 'in_progress'}>
            {`${tm} ${t.content}`}
          </Text>,
          ...(status === 'in_progress' ? now : []).map((line, i) => (
            <Text color={INK.cyan} italic>{`  ${i ? '  ' : '└ '}${line}`}</Text>
          )),
        ]
      }))
    // a label chip on its own color, then the line: scanned by color, read in plain text
    const chip = (label: string, color: string) => <Text backgroundColor={color} color={INK.ink} bold>{` ${label} `}</Text>
    const progress = (list: Todo[]) => {
      const done = list.filter(t => t.status === 'completed').length
      const bar = '▰'.repeat(done) + '▱'.repeat(Math.max(0, list.length - done))
      return <Text color={INK.green}>{` ${bar.length <= 12 ? bar : ''} ${done}/${list.length}`}</Text>
    }

    // a PM's own check and blocked lines: only those that name a job still on the board (they piled up)
    const onBoard = tree.flatMap(r => r.jobs).filter(j => !j.archived).map(j => j.job)
    const namesJob = (line: string) => onBoard.some(j =>
      new RegExp(`(^|[^\\w-])${j.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}([^\\w-]|$)`).test(line))
    const noteChip = chip
    // a worker's steps in their order: done, the one in progress, the ones to come
    const flowRows = (list: Todo[]) => list.map(t => {
      const [tm, tc] = TODO[TODO[t.status] ? t.status : 'pending']!
      return <Text color={tc} dimColor={t.status === 'completed'} bold={t.status === 'in_progress'}>{`${tm} ${t.content}`}</Text>
    })
    const noteRows = (notes: [string, string, string][], wrap: 'wrap' | 'truncate-end', max: number) => notes.slice(0, max).map(([kind, text]) => {
      const [, mark, label, noteColor] = NOTES.find(n => n[2] === kind)
        ?? (kind === 'decided' ? ['', '✓', 'decided', INK.cyan] : ['', '!', kind, INK.magenta])
      return <Text wrap={wrap}>{noteChip(`${mark} ${label}`, noteColor)}<Text color={INK.white}>{` ${text}`}</Text></Text>
    })

    const toggle = (agent: string) =>
      void update($, expanded, list => (list.includes(agent) ? list.filter(a => a !== agent) : [...list, agent]))
    // the X of a finished job's card: it leaves the board, its archive stays
    const dismiss = async (job: string) => {
      if (!(await oke($, ['job', 'dismiss', job]))) return $.ui.status(`OKe: could not clear job ${job}`)
      await update($, board, t => t.map(r => ({ ...r, jobs: r.jobs.filter(j => !(j.job === job && j.archived)) })))
    }
    // herdr focuses the pane; a background session can only be attached by the user
    const focus = async (agent: string) => {
      const out = await oke($, ['attach', agent])
      if (out?.hint) $.ui.toast(`OKe: ${out.hint}`)
    }

    // One row per agent, the row itself toggles it open: a second row of buttons per
    // agent doubled the height, and buttons beside text squeezed it away (seen live).
    const agentBlock = (n: BoardNode, name: string) => {
      const t = times[n.agent]
      const [mark, word, color] = STATUS[n.status] ?? ['·', n.status, INK.dim]
      const extra = [n.report ? `report ${n.report}` : '', n.overdue ? `over expected ${n.overdue}` : ''].filter(Boolean)
      const isOpen = open.includes(n.agent)
      const notes = NOTES.flatMap(([title, mark, label, noteColor]) =>
        section(n.board, title, 100).filter(line => n.role !== 'pm' || label === 'decide' || namesJob(line)).slice(0, 5).map(line => (
          <Text>{chip(`${mark} ${label}`, noteColor)}<Text color={INK.white}>{` ${line}`}</Text></Text>
        )))
      return (
        <Box flexDirection="column" marginTop={1}>
          <Button key={`open-${n.agent}`} plain onPress={() => toggle(n.agent)}>
            <Text color={color}>{`${mark} `}</Text>
            <Text bold color={INK.white}>{name}</Text>
            <Text color={color}>{` ${word}`}</Text>
            <Text color={INK.dim}>{`${t ? ` ${elapsed(now - t.at)}` : ''}${extra.length ? ` · ${extra.join(', ')}` : ''}`}</Text>
            <Text color={INK.dim}>{isOpen ? '  ▾' : '  ▸'}</Text>
          </Button>
          <Box flexDirection="column" paddingLeft={2}>
            {todoRows(n.todos ?? [], section(n.board, 'Now', 3))}
            {notes}
            {isOpen
              ? [
                  <Box flexDirection="row" marginTop={1}>
                    <Button key={`go-${n.agent}`} label="go" onPress={() => void focus(n.agent)} />
                  </Box>,
                  <Box flexDirection="column" borderStyle="single" borderColor={INK.dim} paddingX={1}>
                    {(n.board || '(no board.md)').split('\n').map(line => (
                      <Text color={line.startsWith('##') ? INK.lavender : INK.dim} bold={line.startsWith('##')}>
                        {line || ' '}
                      </Text>
                    ))}
                  </Box>,
                ]
              : []}
          </Box>
        </Box>
      )
    }

    // the org chart on top: the orchestrator, each PM, each PM's open jobs. A node goes to its pane; the
    // pointer on any node of a PM lights that PM's whole branch (one hover scope per PM)
    const orgNode = (key: string, label: string, color: string, go: () => void, scope?: string) => (
      <Box key={`org-${key}`} hover={{ backgroundColor: INK_HOVER, ...(scope ? { scope } : {}) }}>
        <Button key={`goto-${key}`} plain onPress={go}><Text bold color={color}>{` ${label} `}</Text></Button>
      </Box>
    )
    const org = (
      <Box flexDirection="column" borderStyle="round" borderColor={INK.dim} paddingX={1}>
        <Box flexDirection="row">
          {role === 'orchestrator'
            ? orgNode('orch', '◆ orchestrator', INK.lavender, () => void focus(ORCH_AGENT))
            : <Text bold color={INK.lavender}>{' ◆ you '}</Text>}
        </Box>
        {tree.map((repo, i) => {
          const scope = `oke-org-${repo.name}`
          const own = pmInk(tree, repo.name)
          const [mark] = STATUS[repo.pm?.status ?? 'off'] ?? ['·']
          const goPm = () => void (repo.pm ? focus(repo.pm.agent) : $.ui.status(`OKe: PM ${repo.name} has no session`))
          // open jobs, and done ones still waiting for (or delivering) the user's handover choice
          const live = repo.jobs.filter(j => isOpen(j) || (!!j.handover && !j.archived))
          return (
            <Box flexDirection="row" flexWrap="wrap">
              <Text color={INK.dim}>{i === tree.length - 1 ? ' └' : ' ├'}</Text>
              {orgNode(`pm-${repo.name}`, `${mark} ${repo.name}`, own, goPm, scope)}
              {live.length ? <Text color={INK.dim}>─</Text> : ''}
              {live.map(j => [
                orgNode(`job-${j.job}`, `${j.handover === 'waiting' || j.handover === 'later' ? '⇢ ' : ''}${j.job}`,
                  j.handover === 'waiting' ? INK.yellow : INK.white, goPm, scope),
                // its worker and reviewer sessions: each goes to its tab (herdr) or says how to attach (bg)
                ...(j.sessions ?? []).map(s => orgNode(`s-${s.agent}`, s.role === 'reviewer' ? 'rv' : 'w',
                  s.alive ? (s.role === 'reviewer' ? INK.lavender : INK.green) : INK.dim,
                  () => void focus(s.agent), scope)),
              ])}
            </Box>
          )
        })}
      </Box>
    )

    const cards = [org]
    // a done job waiting for its handover choice is open for the person: it waits on them
    const openJobs = tree.flatMap(repo => repo.jobs.filter(j => isOpen(j) || j.handover === 'waiting'))
    // only what the person decides: the orchestrator handles the other queue items itself
    const asks = (j: BoardJob) => !!j.pending && QUESTIONS.includes(j.pending)
    const waiting = openJobs.filter(asks)
    // only while something waits on the person: an empty count is noise
    if (waiting.length) {
      cards.push(
        <Box flexDirection="column" borderStyle="round" borderColor={INK.yellow} paddingX={1} marginTop={1}>
          <Text bold color={INK.yellow}>{`✦ ${todoLine(openJobs)}`}</Text>
          {waiting.map(j => <Text color={INK.white} wrap="truncate-end">{`▸ ${j.job}: ${j.now || pendingWords(j)}`}</Text>)}
        </Box>,
      )
    }
    if (mine.length) {
      const done = mine.filter(t => t.status === 'completed').length
      cards.push(
        <Box flexDirection="column" borderStyle="round" borderColor={INK.lavender} paddingX={1} marginTop={cards.length ? 1 : 0}>
          <Text><Text bold color={INK.lavender}>{`OKe todo ${done}/${mine.length}`}</Text>{progress(mine)}</Text>
          {todoRows(mine)}
        </Box>,
      )
    }
    const short = (n: BoardNode, job: BoardJob) => (n.agent.startsWith(`${job.job}-`) ? n.agent.slice(job.job.length + 1) : n.agent)
    for (const repo of tree) {
      const running = repo.jobs.filter(isOpen)
      // what waits on the person first, then the rest; a done job keeps its card until the user clears it
      const jobs = [...running.filter(asks), ...running.filter(j => !asks(j)), ...repo.jobs.filter(j => j.phase === 'done')]
      const pm = repo.pm
      const own = pmInk(tree, repo.name)
      const isShut = shut.includes(repo.name)
      const busy = running.filter(j => jobActive(j, pm)).length
      const waits = running.filter(asks).length + repo.jobs.filter(j => j.handover === 'waiting').length
      const pmDown = pm && ['dead', 'blocked'].includes(pm.status) ? STATUS[pm.status] : null
      cards.push(
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="row">
            <Button key={`fold-${repo.name}`} plain onPress={() =>
              void update($, folded, list => (list.includes(repo.name) ? list.filter(n => n !== repo.name) : [...list, repo.name]))}>
              <Text color={INK.dim}>{isShut ? '▸ ' : '▾ '}</Text>
              <Text bold color={own}>{`▍${repo.name}`}</Text>
              {pmDown ? <Text color={pmDown[2]}>{` PM${pmDown[0]}`}</Text> : ''}
            </Button>
            <Text wrap="truncate-end">
              <Text color={INK.dim}>{`  ${jobs.length} job${jobs.length === 1 ? '' : 's'} · ${busy} working`}</Text>
              {waits ? <Text color={INK.yellow}>{` · ${waits} wait${waits === 1 ? 's' : ''} for you`}</Text> : ''}
            </Text>
            {pmActive(repo) ? [<Text> </Text>, spinner(`spin-pm-${repo.name}`)] : []}
          </Box>
          {pm?.quiet
            ? <Text color={INK.yellow} wrap="truncate-end">{`  quiet ${pm.quiet}m`}</Text>
            : []}
          {pm && !running.length && !isShut ? <Box flexDirection="column" paddingLeft={1}>{agentBlock(pm, 'PM')}</Box> : []}
        </Box>,
      )
      if (isShut) continue
      for (const job of jobs) {
        const key = `job:${job.job}`
        const saidKey = `said:${job.job}`
        const isOpenJob = open.includes(key)
        const isOpenSaid = open.includes(saidKey)
        const steps = job.steps ?? STEPS
        const at = job.at ?? step(job)
        const done = job.phase === 'done'
        const hurt = !done && job.agents.some(n => n.status === 'dead')
        const cost = job.agents.reduce((sum, n) => sum + (n.cost ?? 0), 0)
        const cheers = done && (cheering[job.job] ?? 0) > clockNow
        if (cheers) spins.push(`spark-${job.job}`)
        // the one step it is on, with where that is among its steps
        // no-break spaces: a narrow card wraps around the chip, never through it
        const chip = done ? ' ✓\u00a0done ' : ` ${steps[at] ?? job.phase}\u00a0${Math.min(at + 1, steps.length)}/${steps.length} `
        const chipColor = asks(job) ? INK.yellow : done ? INK.green : INK.cyan
        const wrap = isOpenJob ? 'wrap' : 'truncate-end'
        // the one line that matters now: what it asks, what it does, or what it came to
        const result = job.result ? (isOpenJob ? job.result : job.result.split('\n').find(l => l.trim())?.trim() ?? '') : ''
        const focusLine = asks(job)
          ? <Text color={INK.yellow} wrap={wrap}>{`? ${job.now || pendingWords(job)}`}</Text>
          : done
            ? (result ? <Text color={INK.green} wrap={wrap}>{`✓ ${result}`}</Text> : '')
            : job.now ? <Text color={INK.white} wrap={wrap}>{`▸ ${job.now}`}</Text> : ''
        cards.push(
          <Box flexDirection="column" borderStyle="round" borderColor={asks(job) ? INK.yellow : hurt ? INK.red : done ? INK.green : own} paddingX={1} marginTop={1}>
            <Box flexDirection="row" justifyContent="space-between">
              <Box flexDirection="row" flexShrink={1}>
                {jobActive(job, pm) ? [spinner(`spin-job-${job.job}`), <Text> </Text>] : []}
                <Button key={`open-${key}`} plain onPress={() => toggle(key)}>
                  <Text bold color={own}>{job.job}</Text>
                  <Text> </Text>
                  <Text color={INK.ink} backgroundColor={chipColor} bold>{chip}</Text>
                  {job.since && !done ? <Text color={INK.dim}>{` ${elapsed(Date.now() - job.since * 1000)}`}</Text> : ''}
                  {hurt ? <Text color={INK.red}>{'  ✗ stuck'}</Text> : ''}
                  {job.auto && !done ? <Text color={INK.dim}>{'  auto'}</Text> : ''}
                  <Text color={INK.dim}>{isOpenJob ? '  ▾' : '  ▸'}</Text>
                </Button>
                {cheers ? [<Text> </Text>, <Raster key={`spark-${job.job}`} columns={3} rows={1} cells={sparkCells(spinAt)} />] : []}
              </Box>
              <Box flexDirection="row" flexShrink={0}>
                {/* to the session that works the job: its PM's */}
                {pm ? <Button key={`go-${key}`} label="go" onPress={() => void focus(pm.agent)} /> : ''}
                {/* the X of a finished job's card, on its top right */}
                {done && job.archived ? <Button key={`clear-${key}`} label="✕" onPress={() => void dismiss(job.job)} /> : ''}
              </Box>
            </Box>
            {focusLine}
            {job.flow?.tasks?.length && !done
              ? <Text wrap="truncate-end">
                  <Text color={INK.dim}>{job.flow.by === 'reviewer' ? 'rv' : 'w'}</Text>
                  {progress(job.flow.tasks)}
                  {job.flow.at ? <Text color={INK.dim}>{` · ${elapsed(Date.now() - job.flow.at * 1000)} ago`}</Text> : ''}
                </Text>
              : ''}
            {noteRows(job.notes ?? [], wrap, isOpenJob ? 20 : 3)}
            {isOpenJob
              ? [
                  ...(job.flow?.tasks?.length ? [<Box flexDirection="column" paddingLeft={1}>{flowRows(job.flow.tasks)}</Box>] : []),
                  job.summary ? <Text color={INK.white} wrap="wrap">{job.summary}</Text> : '',
                  job.words
                    ? <Button key={`open-${saidKey}`} plain onPress={() => toggle(saidKey)}>
                        <Text color={INK.dim} wrap={isOpenSaid ? 'wrap' : 'truncate-end'}>
                          {isOpenSaid ? `▾ ${SAID}${job.words}` : `▸ ${SAID.trimEnd().replace(/:$/, '')}`}
                        </Text>
                      </Button>
                    : '',
                  <Text>
                    {steps.flatMap((name, i) => [
                      i ? <Text color={INK.dim}>{' › '}</Text> : '',
                      i === at
                        ? <Text color={INK.ink} backgroundColor={chipColor} bold>{` ${name} `}</Text>
                        : <Text color={i < at ? INK.green : INK.dim}>{name}</Text>,
                    ])}
                  </Text>,
                  <Text>
                    {job.size ? <Text color={INK.dim}>{job.size}</Text> : ''}
                    {cost ? <Text color={INK.dim}>{`  ${usd(cost)}`}</Text> : ''}
                  </Text>,
                  job.path ? <Text color={INK.dim} wrap="wrap">{job.path}</Text> : '',
                  ...(pm && !done ? [agentBlock(pm, 'PM')] : []),
                  ...job.agents.map(n => agentBlock(n, short(n, job))),
                ]
              : []}
          </Box>,
        )
      }
    }
    spinTo($, spins)
    return <Box flexDirection="column">{neon}{cards}</Box>
  })
}
