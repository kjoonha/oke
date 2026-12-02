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
const board = atom({ plugin: 'oke', key: 'board' } as const, [] as BoardPm[], { shape: 'board-3' })
// open rows of the board: an agent by its name, a job as `job:<name>`
const expanded = atom({ plugin: 'oke', key: 'expanded' } as const, [] as string[], { shape: 'expanded-1' })
const since = atom({ plugin: 'oke', key: 'since' } as const, {} as Record<string, Since>, { shape: 'since-1' })
const todos = atom({ plugin: 'oke', key: 'todos' } as const, [] as Todo[], { shape: 'todos-1' })
const answeredSeen = atom({ plugin: 'oke', key: 'answered' } as const, [] as string[], { shape: 'answered-1' })
const bandOpen = atom({ plugin: 'oke', key: 'bandOpen' } as const, false as boolean, { shape: 'band-open-1' })
// what this plain session's PM learned, as `oke learned --session <id> --json` printed it; null: not bound
type Learned = { pm: string, today: number, lines: { text: string }[] }
const learned = atom({ plugin: 'oke', key: 'learned' } as const, null as Learned | null, { shape: 'learned-1' })
const learnedOpen = atom({ plugin: 'oke', key: 'learnedOpen' } as const, false as boolean, { shape: 'learned-open-1' })
// the PM's learned lines the open band lists
const LEARNED_SHOWN = 5
// the board's PM sections the user folded, by name
const folded = atom({ plugin: 'oke', key: 'folded' } as const, [] as string[], { shape: 'folded-1' })
// the role survives a hot reload here: until the first tick, the guards below depend on it
const who = atom({ plugin: 'oke', key: 'who' } as const, null as { role: string, folder: string | null, named: boolean } | null, { shape: 'who-2' })
// the secret the mod passes to the oke calls that record the user's own decisions (env, never an argument
// or a file): only its hash is in OKe's state, and the session keeps it across a reload. `held`: oke.py
// holds it; until then (a token made at this session's start, finding none: Claude Code started again,
// `--resume` keeps the session id) the tick asks oke.py to take it in place of the session's old one, also
// after a reload before that tick
const secret = atom({ plugin: 'oke', key: 'token' } as const, null as { token: string, held: boolean } | null,
  { shape: 'token-2' })
let token: string | null = null
let tokenNew = false
// a PM's work and review subagents (jobSubagents), kept across a hot reload so its guards hold before the first tick
const subagentsKept = atom({ plugin: 'oke', key: 'subagents' } as const, {} as Record<string, JobSubagent>,
  { shape: 'subagents-1' })
// the module that runs now: a wait an older copy started (before a hot reload) hands its result to the file
const live = atom({ plugin: 'oke', key: 'live' } as const, '' as string, { shape: 'live-1' })
const GENERATION = crypto.randomUUID()

// Module state starts over on a reload; session.start runs again then.
let pane: string | undefined
/** This Claude session's id: OKe matches the agent by it when herdr knows no session. */
let sessionId: string | undefined
let role: string | null = null
let named = false  // role and folder came from the first prompt, not yet from oke
let folder: string | null = null
let home: string | null = null
let claudeDir: string | null = null
let wiki: string | null = null
// [real path, the path OKe names] of OKe's folders a symbolic link leads elsewhere (tick)
let aliases: [string, string][] = []
let theme: string | null = null  // config.json `theme`: the band's characters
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
// the folders under OKe's home this agent may write (tick): its own folder, OKe's tmp/, a PM's open jobs'
let homeAreas: string[] = []
let memoryDirs: string[] = []  // the cwd's memory folder and, in git, the repository's shared one
// false once the main loop's turn ended, true from the next prompt; null after a reload
// (unknown: the waits deliver as before until the next turn ends)
let inTurn: boolean | null = null
let reviewerModel: string | null = null  // `models.reviewer` (tick): every review subagent runs on it
const subagentTypes = new Map<string, string>()  // a subagent's id: the type it was spawned as (`fork` for a fork)
// a PM's work and review subagents by id: their job, type and (a reviewer's) review assignment. Kept in
// OKe's state too (`oke job subagent`), so a reload of the mod knows them again from tick
export type JobSubagent = { job: string, type: string, target?: string | null, ended?: boolean }
const jobSubagents = new Map<string, JobSubagent>()
// a PM's open jobs (tick): where each works, its phase and the plan's Check command
export type JobInfo = { cwd: string | null, phase: string, check: string | null }
let jobInfo: Record<string, JobInfo> = {}
// a PM's subagents by id, for the `waiting` report OKe writes when the PM starts or messages one
const waitOn = new Map<string, { job: string, kind: string }>()
// a PM's subagents by id: the job each works for (its prompt named it), whose usage.csv gets its turns
const usageJobs = new Map<string, string>()
// a PM's review subagents by id, once each answered: whether OKe reported the job done itself (`oke job
// reviewed`), so the answer's task notification starts no PM turn
const doneByCode = new Map<string, Promise<boolean>>()
const pmNotes: string[] = []  // what OKe did for the PM meanwhile: they go with its next prompt
const learnedJobs = new Set<string>()  // jobs whose learning fork OKe asked for
const learnStarted = new Set<string>()  // those whose learning fork OKe started: the PM starts none of its own
const learnForks = new Set<string>()  // their ids: a learning fork's answer needs nothing from the PM

/** A finished job's learning: `oke job learn` says whether its reports learned anything; then OKe starts
 * the PM's learning fork itself (a general-purpose subagent where a fork is refused). */
async function learnFrom($: any, job: string): Promise<void> {
  if (learnedJobs.has(job)) return
  const out = await oke($, ['job', 'learn', job])
  if (!out?.learn || typeof out.prompt !== 'string') return
  learnedJobs.add(job)
  for (const subagentType of ['fork', 'general-purpose']) {
    // its id goes in learnForks and ownSpawns (agent.spawn): its answer comes to no one but this mod
    spawningOwn.set(out.prompt, { job, kind: 'learn', prompt: out.prompt })
    try {
      const r: any = await $.agent.spawn({ prompt: out.prompt, subagentType, description: `Learn from job ${job}` })
      if (r && r.deny === undefined) {
        learnStarted.add(job)
        return
      }
    } catch {
      // refused: try the next kind
    } finally {
      spawningOwn.delete(out.prompt)
    }
  }
  // OKe marked the job learned: only the PM can start it now. An idle PM may get no prompt for a long time:
  // the note starts its turn (OKe's other notes ride along)
  const note = LEARN_FAILED_NOTE(job, out.prompt)
  if (role === 'pm' && inTurn === false) await wakePm($, note)
  else pmNotes.push(note)
}

export const LEARN_FAILED_NOTE = (job: string, prompt: string) => `OKe could not start the learning fork of job ${job}: `
  + 'start it yourself now, in the background (a fork of yourself; general-purpose where a fork is refused), with '
  + `this prompt:\n${prompt}`

/** The subagents this mod started itself (a review round, a learning fork) by id. The runtime sends no
 * completion notification for them to anyone (seen live: a review OKe started answered `changes`, and its
 * PM waited ten minutes): whatever of their answer code does not settle wakes the PM (`wakePm`). */
export type OwnSpawn = { job: string, kind: 'review' | 'learn', seq?: number, prompt?: string }
const ownSpawns = new Map<string, OwnSpawn>()
// those being started, by prompt: the agent.spawn hook moves each to ownSpawns under the id it got
const spawningOwn = new Map<string, OwnSpawn>()
// prompts for an idle PM: submitted as mail is, else at its turn's end or the next tick
const pmWakes: string[] = []
// (job, subagent) pairs a PM was woken for: a stall (tick's `stalled`) wakes it once for each
const stallWoken = new Set<string>()

/** Submit `text` as the PM's prompt, OKe's notes in its text (a prompt this mod submits does not pass its
 * own prompt.submit hook: seen live, a note that a job was done missed the inbox prompt after it). Whether
 * the prompt went in; the notes stay for the next prompt when it did not. */
async function submitPm($: any, text: string): Promise<boolean> {
  const notes = pmNotes.splice(0)
  inTurn = true
  let dropped = true
  try {
    // a refused prompt resolves with { drop }
    dropped = (await $.prompt.submit({ text: notes.length ? `${text}\n\n${notes.join('\n')}` : text }))?.drop !== undefined
  } catch {
    // dropped stays true
  }
  if (dropped) {
    inTurn = false
    pmNotes.unshift(...notes)
  }
  return !dropped
}

/** Wake the PM with `text`: now when it is idle, else as its turn ends or at the mail timer's next look
 * (takeMail). */
async function wakePm($: any, text: string): Promise<void> {
  pmWakes.push(text)
  await deliverWakes($)
}

async function deliverWakes($: any): Promise<void> {
  if (!pmWakes.length || role !== 'pm' || inTurn !== false || taking || naming || pending) return
  taking = true
  try {
    const text = pmWakes.splice(0).join('\n\n')
    if (!(await submitPm($, text))) pmWakes.unshift(text)
  } finally {
    taking = false
  }
}

/** What the PM is told when a review OKe started answered and OKe did not finish the job. */
export function reviewWake(job: string, id: string, seq: number | undefined, reason: string, answer: string,
  file: string | null, saved: boolean, why: string | null): string {
  const round = `the review of job ${job} that OKe started (round ${seq ?? '?'}, review subagent ${id})`
  if (saved) {
    const verdict = /^verdict:\s*(pass|changes)\b/m.exec(answer)?.[1] ?? '?'
    return `OKe: ${round} answered \`verdict: ${verdict}\`, and OKe did not finish the job`
      + `${why ? `: ${why}` : ''}. Its report is ${file}. Act on it now as on a review's answer (your skill's `
      + '**Review**: `changes` findings go to the work subagent; a `pass` with something left to do: finish.md).'
  }
  const text = answer.trim()
  return `OKe: ${round} ended with no report OKe could read (${reason === 'answer' ? 'no `type`, `seq` and '
    + '`verdict` lines' : `it ended: ${reason}`}), so it is no review. `
    + (text ? `Its answer:\n${text.length > 4000 ? `${text.slice(0, 4000)}\n... (cut)` : text}\n` : 'It gave no answer. ')
    + `Call the review again now (\`Review job ${job}.\`, the same round).`
}

export const LEARN_ENDED_NOTE = (job: string, reason: string, prompt: string) => `OKe: the learning fork of job ${job} `
  + `that OKe started ended with no answer (${reason}): start it yourself now, in the background (a fork of `
  + `yourself; general-purpose where a fork is refused), with this prompt:\n${prompt}`

/** A work subagent answered done for a job that needs its review: `oke job autoreview` writes the next review
 * round (the files git shows the job changed, the earlier findings, the round limit), and OKe starts the
 * review subagent itself, as the PM's own call would (the agent.spawn hook runs it in the job's folder on
 * models.reviewer and writes the PM's `waiting` report). Whether it started one. */
async function reviewByCode($: any, job: string): Promise<boolean> {
  const out = await oke($, ['job', 'autoreview', job])
  if (!out?.review || typeof out.prompt !== 'string') return false
  let prompt: string = out.prompt
  if (agentName) {  // as the PM's own call gets it (tool.call): what the wikis hold now
    const snap = await oke($, ['wiki', 'snapshot', '--wiki', agentName])
    if (typeof snap?.text === 'string') prompt = withSnapshot(prompt, snap.text)
  }
  spawningOwn.set(prompt, { job, kind: 'review', seq: Number(out.seq) || undefined })  // agent.spawn: ownSpawns
  try {
    const r: any = await $.agent.spawn({ prompt, subagentType: 'oke:reviewer', description: `Review job ${job}` })
    if (!r || r.deny !== undefined) return false
  } catch {
    return false  // the PM gets the work answer and calls the review itself (the same round)
  } finally {
    spawningOwn.delete(prompt)
  }
  pmNotes.push(AUTO_REVIEW_NOTE(job, out.seq))
  return true
}

/** The job whose PM report a Write, an Edit or a Bash write (`bashWrites`) changes
 * (`.../jobs/<job>/pm/report.md`), else null. */
export function pmReportJob(e: any): string | null {
  const files = e?.tool === 'Bash' ? bashWrites(String(e.command ?? ''))
    : e?.tool === 'Write' || e?.tool === 'Edit' ? [String(e.file_path ?? '')] : []
  for (const f of files) {
    const m = /[\\/]jobs[\\/]([a-z0-9][a-z0-9-]*)[\\/]pm[\\/]report\.md$/.exec(f)
    if (m) return m[1]!
  }
  return null
}
let taking = false
let naming = false  // a tick run by takeMail to learn agentName

/** Whether `file` is `dir` or lies under it: slashes ignored, and as oke.py's
 * normalize_path does, case and a Git Bash `/c/...` form only on Windows. */
/** `text` with each real path of `aliases` written as the path OKe names it: a folder reached
 * through a symbolic link has two names, and the guards compare OKe's. */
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

export function underDir(file: string, dir: string | null | undefined, win = false): boolean {
  if (!dir) return false
  const norm = (p: string) => {
    let out = p.replace(/\\/g, '/').replace(/\/+$/, '')
    if (win) out = out.replace(/^\/([a-z])(\/|$)/i, '$1:/').toLowerCase()
    return out
  }
  const f = norm(file)
  return f === norm(dir) || f.startsWith(norm(dir) + '/')
}

// files only OKe writes, also in a folder the agent may write (oke.py's GATE_FILE)
const GATE_FILE = /^(interview\.json|peers\.(json|md)|intake\.md|children\.json|(lean-|bg-)?settings\.json|mcp\.json)$/i

// what an agent does about a write it may not make
const NEXT_STEP: Record<string, string> = {
  // seen live: a PM refused an Edit rewrote the file with a script and committed it itself
  pm: 'A PM never changes a repository itself, by any tool (no Bash, script or git commit either): while the job '
    + 'plans, write its plan.md and report done; once it is approved, its work subagent (`oke:worker`) makes the change.',
  worker: 'A work subagent writes only in its job\'s folder: if the job needs more, stop and answer with what you found.',
}

/** The refusal for a PM's Edit or Write of `file`, else null. Under OKe's home only its home areas
 * (never a file only OKe writes); never a wiki; always its memory folders; elsewhere only a job's work
 * subagent (`writer`), and only in that job's folder (`cwd`): the PM itself never changes a repository.
 * An absolute path counts only in its plain form (`..`, `//`, a trailing dot or space or an 8.3 name
 * could fool a prefix); a relative one is in the agent's own cwd. Windows is told by the drive letter
 * of OKe's home. */
export function writeDenied(file: string, dirs: { home: string | null, wiki: string | null, areas: string[],
  memories: string[] }, role: string | null, writer = false, cwd: string | null = null): string | null {
  const win = /^[a-z]:/i.test(dirs.home ?? '')
  const target = file.replace(/\\/g, '/').toLowerCase()
  const next = NEXT_STEP[writer ? 'worker' : role ?? ''] ?? ''
  const absolute = /^([a-z]:)?\//.test(target)
  if (absolute && !(/^([a-z]:)?\/[^/]/.test(target) && !/(^|\/)\.{1,2}(\/|$)|\/\/|[. ](\/|$)|~\d/.test(target))) {
    return `OKe: write ${file} by its plain absolute path (no \`..\`, \`//\`, 8.3 short name or trailing dot or space).`
  }
  if (absolute && underDir(file, dirs.wiki, win)) {
    return `OKe: ${file} is in a wiki: change wiki pages with \`$OKE wiki\` (read it, then write it --from a file).`
  }
  if (absolute && dirs.areas.some(a => underDir(file, a, win))) {
    return GATE_FILE.test(target.split('/').pop() ?? '')
      ? `OKe: ${file} is written only by OKe (\`oke\` commands keep it): leave it. ${next}` : null
  }
  if (absolute && underDir(file, dirs.home, win)) {
    return `OKe: ${file} is OKe's own file, not this agent's to write. It may write in: ${dirs.areas.join(', ')}. ${next}`
  }
  if (absolute && dirs.memories.some(m => underDir(file, m, win))) return null
  if (writer && cwd && underDir(file, cwd, win)) return null
  // a work subagent runs in its job's folder: a relative path without `..` stays in it
  if (writer && cwd && !absolute && !/(^|\/)\.\.(\/|$)/.test(target)) return null
  if (writer) return `OKe: ${file} is outside the job's folder ${cwd ?? '(none yet)'}. ${next}`
  return `OKe: ${file} is not this agent's to change. ${next}`
}

/** Shell words of one command, quotes taken off (`quoted` set for those). */
function words(segment: string): { v: string, quoted: boolean }[] {
  const out: { v: string, quoted: boolean }[] = []
  // a word joins quoted and plain parts (`>>"a b.txt"`)
  const re = /(?:"(?:\\.|[^"\\])*"|'[^']*'|[^\s"'])+/g
  let m: RegExpExecArray | null
  while ((m = re.exec(segment))) {
    out.push({ v: m[0].replace(/"((?:\\.|[^"\\])*)"|'([^']*)'/g, (_, d, q) => d ?? q), quoted: /^["']/.test(m[0]) })
  }
  return out
}

const NOT_A_FILE = /^(?:\/dev\/(?:null|stdout|stderr)|\$null|nul|&\d|\d)$/i

/** The files a Bash command writes in its common forms: `>`/`>>` redirects, `tee`, `sed -i`,
 * PowerShell's Set-Content, Add-Content and Out-File, `cp`/`mv` targets. Relative paths are joined
 * to a leading `cd <dir>`, else left out (they are in the agent's own cwd). Seen live: PMs refused
 * an Edit wrote the same file with sed, PowerShell and a heredoc. Not every write: a script's own
 * writes are not seen. */
export function bashWrites(command: string): string[] {
  const text = command.replace(/<<-?\s*['"]?(\w+)['"]?([^\n]*)\n[\s\S]*?\n\s*\1\b/g, '<<_$2')
  const files: string[] = []
  let dir: string | null = null
  for (const seg of text.split(/&&|\|\||;|\n|\|/)) {
    const all = words(seg.trim())
    if (!all.length) continue
    if (all[0]!.v === 'cd' && all[1]) { dir = all[1].v; continue }
    for (let i = 0; i < all.length; i++) {
      // a quoted `>` is text (grep ">" x), not a redirect
      const r = all[i]!.quoted ? null : /^\d?>>?(.*)$/.exec(all[i]!.v)
      if (r && !r[1]!.startsWith('&')) {
        const t = r[1] || all[i + 1]?.v
        if (t && !NOT_A_FILE.test(t)) files.push(t)
      }
    }
    const w = all.map(x => x.v)
    const cmd = w[0]!.toLowerCase()
    const args = w.slice(1).filter(a => !/^\d?>/.test(a))
    if (cmd === 'tee') files.push(...args.filter(a => !a.startsWith('-')))
    else if (cmd === 'sed' && args.some(a => /^-[a-z]*i/.test(a) || a.startsWith('--in-place'))) {
      const last = args[args.length - 1]
      if (last && !last.startsWith('-')) files.push(last)
    } else if (['set-content', 'add-content', 'out-file'].includes(cmd)) {
      const at = args.findIndex(a => /^-(?:path|filepath|literalpath)$/i.test(a))
      const t = at >= 0 ? args[at + 1] : args.find(a => !a.startsWith('-'))
      if (t) files.push(t)
    } else if (cmd === 'cp' || cmd === 'mv' || cmd === 'copy-item' || cmd === 'move-item') {
      const plain = args.filter(a => !a.startsWith('-'))
      if (plain.length >= 2) files.push(plain[plain.length - 1]!)
    }
  }
  const abs = (f: string) => /^([A-Za-z]:)?[\\/]/.test(f)
  return files.filter(f => !NOT_A_FILE.test(f)).map(f => abs(f) || !dir ? f : `${dir}/${f}`)
    .filter(abs).map(f => f.replace(/\\/g, '/'))
    // a scratch file in a temporary folder is nobody's work
    .filter(f => !/^\/tmp\/|\/temp\//i.test(f))
}

/** The refusal for a Bash command that deletes a folder tree, from the orchestrator, else null.
 * Seen live: an orchestrator cancelled a job, then removed job folders in OKe's home with rm -rf. */
export function rmDenied(command: string): string | null {
  const text = unquoted(command)
  const tree = /(?:^|[\s;&|(])(?:rm\s+(?:-\w*[rR]\w*|--recursive)|remove-item\b[^;&|\n]*-r(?:ecurse)?\b|rmdir\s+\/s|rd\s+\/s)/i
  if (!tree.test(text) && !/shutil\.rmtree/.test(command)) return null
  return 'OKe orchestrators never delete folders: they hold the jobs\' records. To stop a job: `$OKE job cancel <job>`; '
    + 'a finished job\'s leftovers: `$OKE job clean <job>`, only when the user says so.'
}

/** The refusal for an Edit or Write `writeDenied` refuses, else null. A Bash write is
 * checked for the files `bashWrites` finds. `writer`: a job's work subagent, which writes in `cwd`. */
export function filesDenied(tool: string, input: any, dirs: { home: string | null, wiki: string | null,
  areas: string[], memories: string[] }, who: string | null, writer: boolean, cwd: string | null = null): string | null {
  const files = tool === 'Bash' ? bashWrites(String(input.command ?? ''))
    : ['Edit', 'Write', 'NotebookEdit'].includes(tool) ? [String(input.file_path ?? input.notebook_path ?? '')] : []
  const readOnly = who === 'pm' && loopId(input) && !writer
  for (const file of files.filter(Boolean)) {
    const denied = writeDenied(file, dirs, who, writer, cwd)
    if (denied) return readOnly ? `${denied} ${READ_ONLY_SUBAGENT}` : denied
  }
  return null
}

function pathDenied(tool: string, input: any, work: { job: string, cwd: string | null } | null): string | null {
  if (!pane) return null
  if (!work) return filesDenied(tool, input, { home, wiki, areas: homeAreas, memories: memoryDirs }, role, false)
  // a work subagent: under OKe's home only its job's -w folder and tmp/
  const areas = home ? [`${home}/jobs/${work.job}/${work.job}-w`, `${home}/tmp`].map(d => d.replace(/\\/g, '/')) : []
  return filesDenied(tool, input, { home, wiki, areas, memories: [] }, role, true, work.cwd)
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

/** The prompt with the snapshot `text` (from `oke wiki snapshot`) at its end. */
export function withSnapshot(prompt: string, text: string): string {
  return prompt.includes(SNAPSHOT_HEAD) || !text.trim() ? prompt : `${prompt.replace(/\s+$/, '')}\n\n${text.trim()}\n`
}

/** The id of the subagent loop a tool call runs in, absent on the main loop. */
function loopId(e: any): string | undefined {
  return e?.agentId ?? e?.agent_id ?? undefined
}

export const READ_ONLY_SUBAGENT = 'A PM\'s subagents read only (the planning fork, planner, reviewer, researcher, '
  + 'Explore, general-purpose): only a job\'s work subagent (`oke:worker`) changes the job\'s folder or commits, '
  + 'while that job works.'

/** A PM's write of a work subagent's or reviewer's report.md, else null: seen live, a PM wrote its
 * worker's report and a passing review itself, so done saw a review nobody made. OKe saves each
 * subagent's answer there as it finishes; a reviewer may write its own (`subType` null: a subagent
 * whose type is unknown is let through). */
export function reportDenied(file: string, subagent: boolean, subType: string | null): string | null {
  const parts = file.replace(/\\/g, '/').toLowerCase().split('/')
  if (parts.pop() !== 'report.md') return null
  const owner = parts[parts.length - 1] ?? ''
  if (/-w\d*$/.test(owner)) {
    return `OKe: ${file} is the work subagent's answer: OKe saves it there as that subagent finishes. A PM never `
      + 'writes it.'
  }
  if (/-rv\d*$/.test(owner) && !(subagent && (subType === null || subType === 'oke:reviewer'))) {
    return `OKe: ${file} is the reviewer's report: OKe saves the reviewer's answer there as it finishes. A PM `
      + 'never writes it: call the Agent tool with `subagent_type: oke:reviewer` and the prompt `Review: <the full '
      + 'path of that folder\'s assignment.md>`.'
  }
  return null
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

/** The job an `oke:worker` call's prompt names (`Job <job>:` on its first line), else null. */
export function workJob(type: string, prompt: string): string | null {
  if (type !== 'oke:worker') return null
  const m = /^\s*Job\s+([a-z0-9][a-z0-9-]*)\s*:/i.exec(prompt)
  return m ? m[1]!.toLowerCase() : null
}

/** The job a PM's Agent call works for and the kind of subagent it starts (planner, work, review,
 * research, explore; null for the learning fork, which nobody waits on), else null: its prompt does
 * not name a job in a form OKe reads. */
export function subagentJob(type: string, prompt: string): { job: string, kind: string | null } | null {
  const review = reviewAssignment({ subagent_type: type, prompt })
  if (review) return { job: review.job, kind: 'review' }
  const plan = /^\s*Plan job\s+([a-z0-9][a-z0-9-]*)/i.exec(prompt)
  if (plan) return { job: plan[1]!.toLowerCase(), kind: 'planner' }
  const learn = /^\s*Learn from job\s+([a-z0-9][a-z0-9-]*)/i.exec(prompt)
  if (learn) return { job: learn[1]!.toLowerCase(), kind: null }
  const work = /^\s*Job\s+([a-z0-9][a-z0-9-]*)\s*:/i.exec(prompt)
  if (!work) return null
  const kind = type === 'oke:worker' ? 'work' : type === 'oke:researcher' ? 'research'
    : type === 'oke:planner' ? 'planner' : 'explore'
  return { job: work[1]!.toLowerCase(), kind }
}

export const JOB_FORM = 'OKe: every subagent of yours works for one job, and its prompt says which, so OKe '
  + 'writes the job\'s `waiting` report for you: start the prompt with `Plan job <job>.` (planning), '
  + '`Job <job>:` (work, research, explore), or, for oke:reviewer, `Review job <job>.`. A subagent for no job of yours (a peer answer\'s search) runs '
  + 'in the foreground (`run_in_background: false`) with no such line.'

/** The refusal of a PM's own learning fork for a job whose learning fork OKe started. */
export const LEARN_STARTED = (job: string) => `OKe: OKe started the learning fork of job ${job} already: start none `
  + 'of your own.'

/** The refusal of a subagent whose prompt names a job that is not one of this PM's open jobs. */
export const NOT_MY_JOB = (job: string) => `OKe: job ${job} is no open job of yours, so this subagent cannot work `
  + 'for it. For a peer answer (another PM\'s job), call it in the foreground (`run_in_background: false`) '
  + 'with no `Job <job>:` line.'

/** Whether a PM's Agent call may go without naming a job: a foreground search or helper (the PM waits in its
 * own turn, so no report says it waits), never a work or review subagent. */
export function joblessCall(e: any): boolean {
  const type = String(e?.subagent_type ?? 'general-purpose')
  return e?.run_in_background === false && !['oke:worker', 'oke:reviewer'].includes(type)
}

/** A planning prompt with the PM's places and its other open jobs (where each works) added, unless it
 * has them. */
export function withPlaces(prompt: string, places: string[], jobs: Record<string, JobInfo>, job: string): string {
  if (!/^\s*Plan job\s/i.test(prompt) || /\bPlaces:/.test(prompt)) return prompt
  const open = Object.entries(jobs).filter(([j]) => j !== job).map(([j, i]) => `${j} (${i.cwd ?? 'no path yet'})`)
  return `${prompt.replace(/\s+$/, '')}\nPlaces: ${places.join(', ') || 'none'}. Open jobs: ${open.join(', ') || 'none'}.`
}

/** The refusal for a PM's `oke:worker` call, else null: it names a job of this PM that works. */
export function workCallDenied(prompt: string, jobs: Record<string, JobInfo>): string | null {
  const job = workJob('oke:worker', prompt)
  if (!job) return WORK_PROMPT
  const info = jobs[job]
  if (!info) return `OKe: ${job} is no open job of yours. ${WORK_PROMPT}`
  if (info.phase !== 'working' && info.phase !== 'reviewing') {
    return `OKe: job ${job} is in phase ${info.phase}: its work starts once the user approved its plan and the `
      + 'orchestrator sent `kind: execute`. While it plans, write its plan.md and report done.'
  }
  return null
}

export const WORK_PROMPT = 'OKe: a work subagent (`oke:worker`) works for one job. Start its prompt with `Job <job>:`, '
  + 'then the user\'s words, the path of plan.md, the folder it works in and what to do now.'

/** The work report in an oke:worker's answer (from its `type:` line on, fences dropped), or null
 * when it holds none: no `type` (done, question or failed) and `---` lines. */
export function workReport(answer: string): string | null {
  const text = answer.replace(/^\s*```[a-z]*\s*$/gm, '')
  const at = text.search(/^type:\s*(done|question|failed)\b/m)
  if (at < 0) return null
  const report = text.slice(at).trimEnd() + '\n'
  return /^---\s*$/m.test(report) ? report : null
}

/** The type subagent `id` was spawned as: recorded at its spawn, else the session's agent list. */
async function subagentType($: any, id: string): Promise<string | null> {
  const known = subagentTypes.get(id)
  if (known) return known
  try {
    const found = ((await $.agent.list()) as any[]).find(a => a?.id === id)
    if (found?.type) {
      subagentTypes.set(id, String(found.type))
      return String(found.type)
    }
  } catch {
    // no list here: the small job decides alone
  }
  return null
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

/** This session's token, made once (a reload finds it in the session's state). */
async function userToken($: any): Promise<string> {
  if (token) return token
  const kept = await read($, secret)
  if (kept?.token) {
    tokenNew = !kept.held
    return (token = kept.token)
  }
  const t = `${crypto.randomUUID()}${crypto.randomUUID()}`.replace(/-/g, '')
  await update($, secret, () => ({ token: t, held: false }))
  tokenNew = true
  return (token = t)
}

/** What `$.process.run` gets beside the argv: with `mine`, the token in the child's environment (oke.py
 * takes it out of its own at once, so nothing it starts has it) and `stdin`. */
async function runInit($: any, mine?: { token?: boolean, stdin?: string }): Promise<any> {
  const init: any = { timeoutMs: 300_000 }
  if (mine?.token) init.env = { OKE_USER_TOKEN: await userToken($) }
  if (mine?.stdin !== undefined) init.stdin = mine.stdin
  return init
}

/** Run `oke.py <args>` and parse its JSON line; null when it failed. */
async function oke($: any, args: string[], mine?: { token?: boolean, stdin?: string }): Promise<any> {
  const script = `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/')
  // the name that runs `-c 1`: seen live, the Windows Store's python3 stub exited 1, so a name
  // taken from oke.py's own exit made every call fail and no session knew its role
  const py = await findPython($)
  if (!py) return null
  try {
    const r = await $.process.run([py, script, ...args], await runInit($, mine))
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
async function okeCall($: any, args: string[], mine?: { token?: boolean, stdin?: string }): Promise<{ ok: boolean, out: any, err: string }> {
  const script = `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/')
  const py = await findPython($)
  if (!py) return { ok: false, out: null, err: 'no python' }
  try {
    const r = await $.process.run([py, script, ...args], await runInit($, mine))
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
  if (role !== null || !sessionId) return
  let next: Learned | null = null
  try {
    if (await sessionBound($)) {
      const out = await oke($, ['learned', '--session', sessionId, '--json', '--limit', String(LEARNED_SHOWN)])
      if (out && typeof out.pm === 'string' && out.pm) {
        next = { pm: out.pm, today: Number(out.today) || 0, lines: Array.isArray(out.lines) ? out.lines.map((l: any) => ({ text: String(l?.text ?? '') })) : [] }
      }
    }
  } catch {
    next = null
  }
  // the same answer redraws nothing
  await update($, learned, old => JSON.stringify(old) === JSON.stringify(next) ? old : next)
}

/** Whether this session's record in OKe's home names a PM: read directly, so an unbound session runs no python. */
async function sessionBound($: any): Promise<boolean> {
  const base = home ?? (await $.env.get('OKE_HOME'))
    ?? `${(await $.env.get('USERPROFILE')) || (await $.env.get('HOME'))}/.oke`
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
  const base = home ?? (await $.env.get('OKE_HOME'))
    ?? `${(await $.env.get('USERPROFILE')) || (await $.env.get('HOME'))}/.oke`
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
    tickStarted = await $.clock.now()
    if (role === null && !(await okeRunning($))) return
    const args = ['tick', ...here(), '--board']
    if (eventsOffset !== null) args.push('--events-from', String(eventsOffset))
    await userToken($)
    if (tokenNew) args.push('--new-token')
    // the token: the orchestrator's tick records its hash (a PM's is not looked at)
    const call = await okeCall($, args, { token: true })
    const out = call.ok ? call.out : null
    tickFailed = out ? null : (call.err.split('\n').filter(Boolean).pop() ?? 'no output').slice(0, 200)
    if (!out) return
    if (out.token === true && tokenNew) {
      tokenNew = false
      const t = token
      if (t) await update($, secret, () => ({ token: t, held: true }))
    }
    // a role the first prompt named stays until spawn has recorded the agent
    if (out.role || !named) {
      role = out.role
      folder = out.folder ?? null
      named = false
      await update($, who, () => (role ? { role, folder, named: false } : null))
    }
    home = out.home ?? home
    claudeDir = out.claude_dir ?? claudeDir
    wiki = out.wiki ?? wiki
    aliases = out.aliases ?? aliases
    theme = out.theme ?? theme
    job = out.job ?? null
    seq = out.seq ?? null
    agentName = out.agent ?? null
    // every folder in the names the guards compare (the tool call's paths are rewritten to them):
    // oke.py resolves some through their links (seen live: a PM refused its own job folder)
    homeAreas = ((out.home_areas ?? []) as string[]).map(d => canonPaths(d, aliases))
    memoryDirs = ((out.memories ?? []) as string[]).map(d => canonPaths(d, aliases))
    if (folder) folder = canonPaths(folder, aliases)
    jobInfo = out.job_info && typeof out.job_info === 'object' ? out.job_info : {}
    for (const [id, s] of Object.entries((out.subagents ?? {}) as Record<string, any>)) {
      // ended: as OKe's state says, or as this mod saw it end before its `--ended` reached OKe
      if (s?.job && s?.type) {
        jobSubagents.set(id, { job: String(s.job), type: String(s.type), target: s.target ?? null,
          ended: !!s.ended || !!jobSubagents.get(id)?.ended })
      }
    }
    await keepSubagents($)
    reviewerModel = typeof out.reviewer_model === 'string' ? out.reviewer_model : null
    if (role === 'pm' && inTurn === false) {
      // its report waits on a subagent that ended, and nothing woke it (seen live: ten minutes idle)
      for (const st of (Array.isArray(out.stalled) ? out.stalled : []) as any[]) {
        const key = `${st?.job}:${st?.id}`
        if (!st?.job || !st?.id || stallWoken.has(key) || typeof st.text !== 'string') continue
        stallWoken.add(key)
        pmWakes.push(`OKe: ${st.text}`)
      }
    }
    eventsOffset = out.events_offset
    if (role === 'orchestrator') {
      for (const line of out.events as string[]) $.ui.toast(`OKe: ${line.replace(/^\S+ /, '')}`, { timeoutMs: 8000 })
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
      await update($, board, () => out.board)
      if (role === 'orchestrator') await notifyAsks($, out.board)
    }
  } finally {
    ticking = null
    tickStarted = 0
    finished()
  }
}

/** Type the agent's queued mail in once its turn ended. The runtime may still call the
 * agent working (a background subagent or task runs): the waits then cannot deliver,
 * and a new job would sit until that work is done. */
async function takeMail($: any) {
  if (taking || naming || inTurn !== false || pending || !pane) return
  if (role !== 'pm') return
  await deliverWakes($)  // what OKe must tell the PM goes before its mail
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
      takeWhy = out ? `take-mail gave nothing${out.why ? ` (${out.why})` : ''}` : 'take-mail failed'
      return
    }
    takeWhy = null
    const back = () => oke($, ['take-mail', '--agent', agentName as string, '--pane', pane as string,
      '--give-back', ...(out.names as string[])])
    if (inTurn !== false) {
      await back()  // a turn started while we looked: the next end takes it
      return
    }
    // a refused prompt (or one that throws): the mail goes back
    if (!(await submitPm($, out.text))) {
      takeWhy = 'the PM\'s prompt was refused'
      await back()
    } else {
      tookMail = true
    }
  } finally {
    taking = false
  }
}

// Mail that waits: since when, and the last reason written to its deliver.log
const MAIL_LATE_MS = 30_000
let mailSince: number | null = null
let mailLogged = ''
let takeWhy: string | null = null  // what the last take-mail answered when it took nothing
let tookMail = false  // takeMail typed mail in since watchMail last looked
let tickStarted = 0  // when the tick that runs now began (0: none runs)
let tickFailed: string | null = null  // why the last `oke tick` gave nothing (null: it answered)

/** Why a PM's mail has not gone in yet, in a few words for its deliver.log. */
export function mailBlock(s: { inTurn: boolean | null, pending: boolean, taking: boolean, now: number,
  tickStarted: number, tickFailed: string | null, takeWhy: string | null }): string {
  if (s.inTurn === true) return 'the PM is in a turn: it goes in as the turn ends'
  if (s.inTurn === null) return 'the person stopped the PM\'s turn (Esc) or it compacts: it goes in after its next turn'
  if (s.pending) return 'an API error retry is armed: it goes in after the retry\'s turn'
  if (s.taking) return 'a delivery is running'
  const why = [s.takeWhy, s.tickFailed ? `oke tick fails: ${s.tickFailed}` : '',
    s.tickStarted && s.now - s.tickStarted > 20_000 ? `oke tick has run ${Math.round((s.now - s.tickStarted) / 1000)}s` : '']
  return why.filter(Boolean).join('; ') || 'unknown'
}

/** Add a line to the PM's deliver.log (its last 200 lines kept). */
async function logMail($: any, line: string) {
  const file = `${home}/inbox/${agentName}/deliver.log`.replace(/\\/g, '/')
  let old = ''
  try {
    old = String(await $.fs.read(file))
  } catch {
    // a new log
  }
  try {
    await $.fs.write(file, [...old.split('\n').filter(Boolean).slice(-199), line].join('\n') + '\n')
  } catch {
    // the log only explains a delay
  }
}

/** A PM's own timer, apart from its tick (a tick that fails or hangs held its mail, seen live): take the
 * inbox, and write to deliver.log why mail waits past half a minute and when it went in. */
async function watchMail($: any) {
  if (role !== 'pm' || !pane) return
  await takeMail($)
  if (!home || !agentName) return
  const now = await $.clock.now()
  const up = await $.fs.exists(`${home}/inbox/${agentName}/.new`.replace(/\\/g, '/'))
  const took = tookMail
  tookMail = false
  if (took || !up) {
    // what waited went in, or left the inbox another way (the orchestrator's wait, a cancelled job)
    if (mailLogged && mailSince !== null) {
      await logMail($, `${new Date(now).toISOString()} mail ${took ? 'went in' : 'left the inbox'} after `
        + `${Math.round((now - mailSince) / 1000)}s`)
    }
    mailSince = null
    mailLogged = ''
    takeWhy = null
    if (!up) return
  }
  mailSince ??= now
  if (now - mailSince < MAIL_LATE_MS) return
  const why = mailBlock({ inTurn, pending: !!pending, taking, now, tickStarted, tickFailed, takeWhy })
  if (why === mailLogged) return
  mailLogged = why
  await logMail($, `${new Date(now).toISOString()} mail waits ${Math.round((now - mailSince) / 1000)}s: ${why}`)
}

// The orchestrator's PMs that no wait of its own watches: the mod waits on them (seen live:
// an orchestrator ended its turns without `oke wait`, and an idle PM was never nudged).
const ownWaits = new Set<string>()
const waitResults: string[] = []
// Queue items still there when the orchestrator's turn ended: a popup would have held the turn, so
// no popup asked the user (seen live: a plan shown in chat with "approve?" and no popup). Once each.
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
    // an item `job auto` takes is no question for the user: the orchestrator takes it as `auto` says
    if (it.deferred || it.auto || nudged.has(key)) continue
    if (dismissed) {
      // a popup did ask about the jobs it named; the others wait for the next turn's end, not right after the Esc
      if (popupJobs.includes(it.job)) nudged.add(key)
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
const PAUSE = /^(blocked|gone|deliver_failed)\b/
// plans OKe approved without asking, and jobs OKe finished: the orchestrator's next prompt says so
const approvalNotes: string[] = []
const FINISHED_NOTE = 'OKe finished job'
const ESC_QUIET_MS = 15_000  // after an Esc in the orchestrator, no wait result goes in sooner
let quietUntil = 0
// lines on their way into a prompt: the file still holds them until it is written, and a read meanwhile
// must not take them back
const delivering = new Set<string>()

/** The orchestrator's own file of wait results and approval notes not yet in a prompt: a `{"deliver"}` result
 * carries mail OKe marked read, so a mod reload or a restart must not lose it. */
function waitsFile(): string | null {
  // the orchestrator has no folder of its own (tick says null): its file is in OKe's home
  return role === 'orchestrator' && home ? `${home}/orchestrator/waits.json`.replace(/\\/g, '/') : null
}

/** The file as this module keeps it: what it read there first (an earlier copy's, or a wait that copy
 * still ran), then its own lines. */
async function keepWaits($: any) {
  const file = waitsFile()
  if (!file) return
  await restoreWaits($)
  try {
    await $.fs.write(file, JSON.stringify({ waits: waitResults, notes: approvalNotes }))
  } catch {
    // kept in memory until the next write
  }
}

/** What the file holds and this module does not: an earlier copy's lines (before a reload or a restart), or
 * one its wait added since. Lines on their way into a prompt stay out. */
async function restoreWaits($: any) {
  const file = waitsFile()
  if (!file) return
  try {
    const kept = JSON.parse(await $.fs.read(file))  // none there: the read throws
    for (const w of (Array.isArray(kept?.waits) ? kept.waits : []) as unknown[]) {
      if (typeof w === 'string' && !waitResults.includes(w) && !delivering.has(w)) waitResults.push(w)
    }
    for (const n of (Array.isArray(kept?.notes) ? kept.notes : []) as unknown[]) {
      if (typeof n === 'string' && !approvalNotes.includes(n) && !delivering.has(n)) approvalNotes.push(n)
    }
  } catch {
    // no readable file: nothing was left
  }
}

/** A wait an older copy of this module started (before a hot reload): its result goes into the file, where
 * the copy that runs now reads it. */
async function handOver($: any, line: string) {
  const file = waitsFile()
  if (!file) return
  try {
    let kept: any = {}
    try {
      kept = JSON.parse(await $.fs.read(file))
    } catch {
      // none yet
    }
    const waits = Array.isArray(kept?.waits) ? kept.waits : []
    if (!waits.includes(line)) waits.push(line)
    await $.fs.write(file, JSON.stringify({ waits, notes: Array.isArray(kept?.notes) ? kept.notes : [] }))
  } catch {
    // the copy that runs now has no way to get it
  }
}

/** The orchestrator's PMs are all watched by the mod: one wait per PM with open jobs, started again on
 * the next tick after one ends. Its results come to the orchestrator as a prompt, with the queue. */
async function watchPms($: any) {
  if (role !== 'orchestrator' || !python) return
  await restoreWaits($)
  const out = await oke($, ['unwatched'])
  for (const pm of (out?.pms ?? []) as string[]) {
    if (ownWaits.has(pm) || paused.has(pm)) continue
    ownWaits.add(pm)
    void (async () => {
      let text = ''
      try {
        // a run lasts ten minutes at most: the wait ends before, and the next tick starts another
        const script = `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/')
        const args = ['wait', pm, '--jobs', '--for', '540']
        if (afterBlocked.delete(pm)) args.push('--after-blocked')
        const r = await $.process.run([python as string, script, ...args], { timeoutMs: 600_000 })
        text = r.exitCode === 0 ? r.stdout.trim() : ''
      } catch {
        text = ''
      } finally {
        ownWaits.delete(pm)
      }
      // a newer wait took over, or no job is left: nothing for the orchestrator to do. A `{"deliver"}`
      // (a background PM) carries mail already marked read: only the orchestrator's SendMessage sends it
      if (text.startsWith('superseded') || text === 'no_jobs') return
      if (text && text !== 'still') {
        let stale = false
        try {
          stale = (await read($, live)) !== GENERATION
        } catch {
          // unsure: this copy keeps it
        }
        if (stale) return void await handOver($, `$OKE wait ${pm} --jobs returned: ${text}`)
        const auto = /^auto_approved (\S+)/.exec(text)
        if (auto) {
          // a plan the user said not to ask about: OKe gave its PM the work, and the orchestrator has nothing
          // to do; a note goes with its next prompt
          approvalNotes.push(`OKe approved the plan of job ${auto[1]} without asking (the user said not to ask `
            + 'for this job) and gave its PM the work (`kind: execute`): ask nothing about this plan and do not '
            + 'hand it the work again.')
          await keepWaits($)
          return
        }
        const finished = /^finished (\S+)/.exec(text)
        if (finished && (inTurn !== false || (await $.prompt.read()).text.trim())) {
          // OKe finished a done job for the orchestrator: mid-conversation, a note with the report waits for the
          // turn's end, and goes with the person's prompt when they are typing (flushWaits)
          approvalNotes.push(`${FINISHED_NOTE} ${finished[1]} (its PM reported it done; run no \`job finish\`). `
            + `Act as the oke:orchestrator skill's Flow says for it (the shared wiki, then tell the user it is done), `
            + `from its report:\n${text.split('\n').slice(1).join('\n')}`)
          await keepWaits($)
          return void await flushWaits($)
        }
        if (PAUSE.test(text)) {
          paused.set(pm, 'waiting')
          if (text.startsWith('blocked')) afterBlocked.add(pm)
        }
        waitResults.push(`$OKE wait ${pm} --jobs returned: ${text}`)
        await keepWaits($)
        await flushWaits($)
      }
    })()
  }
}

/** Whether a prompt of its own is due: wait results, nudges, or a job OKe finished (the user is told). Another
 * note alone starts no turn: it goes with the next prompt, the user's own included. */
function promptDue(): boolean {
  return !!(waitResults.length || nudges.length || approvalNotes.some(n => n.startsWith(FINISHED_NOTE)))
}

/** Wait results, nudges and finished jobs as one orchestrator prompt once its turn ended, with the approval
 * notes; not while the person types. */
async function flushWaits($: any) {
  if (!promptDue() || inTurn !== false || pending || taking) return
  if (quietUntil && (await $.clock.now()) < quietUntil) return  // just after an Esc: the person may type
  if ((await $.prompt.read()).text.trim()) return  // the person is typing here
  // what the orchestrator would look up next: the queue, with each item's report or plan brief
  const queue = waitResults.length || approvalNotes.length ? await oke($, ['pending', '--full']) : null
  if (inTurn !== false || !promptDue()) return
  const parts: string[] = []
  if (approvalNotes.length) parts.push(approvalNotes.join('\n'))
  if (waitResults.length) {
    parts.push('OKe waits on your PMs for you (start no `oke wait` yourself). These waits returned:\n'
      + waitResults.join('\n'))
  }
  if (nudges.length) {
    parts.push('Your turn ended with these still in `$OKE pending`, so no popup asked the user:\n'
      + nudges.join('\n') + '\nAsk the user a decision only with AskUserQuestion (a popup), never in chat.')
  }
  if (queue) {
    const items = ((queue.items ?? []) as any[]).filter(i => !i.deferred)
    parts.push(items.length
      ? 'The queue now (what `$OKE pending --full` prints, in the order to handle it; no need to run it):\n'
        + JSON.stringify(items, null, 1)
      : 'The queue is empty: nothing waits for you or the user.')
  }
  const text = parts.join('\n\n') + '\nAct on each as the oke:orchestrator skill says.'
  const sent = waitResults.splice(0)
  const sentNudges = nudges.splice(0)
  const sentNotes = approvalNotes.splice(0)
  for (const l of [...sent, ...sentNotes]) delivering.add(l)
  inTurn = true
  try {
    if ((await $.prompt.submit({ text }))?.drop === undefined) {
      for (const [pm, how] of paused) if (how === 'waiting') paused.set(pm, 'sent')
      await keepWaits($)
      return
    }
  } catch {
    // goes back below
  } finally {
    for (const l of [...sent, ...sentNotes]) delivering.delete(l)
  }
  inTurn = false
  waitResults.unshift(...sent)
  nudges.unshift(...sentNudges)
  approvalNotes.unshift(...sentNotes)
}

/** jobSubagents into the session's state, when it changed: a reload knows them before its first tick. */
async function keepSubagents($: any) {
  if (role !== 'pm') return
  const now = Object.fromEntries(jobSubagents)
  const was = await read($, subagentsKept)
  if (JSON.stringify(was) !== JSON.stringify(now)) await update($, subagentsKept, () => now)
}

/** A PM started or wrote to subagent `id`: its job's report says the PM waits on it. */
async function waitingOn($: any, id: string) {
  if (role !== 'pm' || !id) return
  const known = jobSubagents.get(id)
  const w = waitOn.get(id) ?? (known ? { job: known.job, kind: known.type === 'oke:reviewer' ? 'review' : 'work' } : null)
  if (w) await oke($, ['job', 'waiting', w.job, '--on', `${w.kind} subagent ${id}`, ...here()])
}

let shownPlans: string[] = []  // the plans the orchestrator's last popup showed
let popupJobs: string[] = []  // the jobs the orchestrator's last popup named

let asked: Set<string> | null = null

/** A new item waiting on the person raises a native notification at once (they may be
 * away, on their phone). The first look only learns what already waited. */
async function notifyAsks($: any, tree: BoardPm[]) {
  if (!tree.length) return  // a failed read, not "nothing waits": keep what was asked
  const jobs = tree.flatMap(r => r.jobs)
  const words = new Map<string, string>()
  const now = new Set(jobs
    .filter(j => j.pending && !j.auto_pending && ASKS_USER.includes(j.pending))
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

/** The board's colors: the mascot's neon pastels, bright enough on a dark terminal. */
const INK = {
  pink: '#ff7ad9', lavender: '#b9a6ff', cyan: '#5fe3ea', green: '#7ee8a6', yellow: '#ffd866',
  red: '#ff6b6b', magenta: '#e58bff', white: '#f4f1ff', dim: '#6b6880', ink: '#1a1626',
}

/** herdr agent status: mark, word, color. */
const STATUS: Record<string, [string, string, string | undefined]> = {
  working: ['●', 'working', INK.green],
  idle: ['○', 'idle', undefined],
  blocked: ['!', 'blocked', INK.yellow],
  dead: ['✗', 'dead', INK.red],
  off: ['–', 'off', INK.dim],
}

/** `oke pending` kinds, as the person reads them. */
const PENDING: Record<string, string> = {
  plan: 'approve the plan',
  question: 'PM asks',
  peer: 'a PM did not answer',
  blocked: 'PM is blocked',
  failed: 'PM reports a failure',
  silent: 'PM is silent',
  stalled: 'PM waits on a subagent that ended',
  report_done: 'read the PM report',
  answer: 'read the answer',
  unsent: 'assignment not sent',
  unassigned: 'assignment not written',
  split: 'a PM split a job',
}


/** What a job waits on the person for, as they read it: a block by an OKe rule is no dialog. */
export function pendingWords(job: { pending: string | null, oke_rule?: boolean }): string {
  if (job.pending === 'blocked' && job.oke_rule) return 'blocked by an OKe rule'
  return PENDING[job.pending as string] ?? (job.pending as string)
}

/** Pending kinds that wait on the person (the rest the orchestrator handles itself). */
const ASKS_USER = ['plan', 'question', 'blocked', 'failed']
/** The board's "To do for you" counts: approvals, and every other decision the person makes. */
const APPROVALS = ['plan']
const QUESTIONS = ['question', 'blocked', 'failed', 'peer', 'silent']
/** Characters of the user's words a folded job shows. */
const WORDS_SHORT = 100

/** The user's words for a job, cut at WORDS_SHORT unless the job is open. */
export function jobWords(job: { job: string, words?: string }, full = false): string {
  const words = job.words || `job ${job.job}`  // no intake yet: its name is all there is
  return full || words.length <= WORDS_SHORT ? words : `${words.slice(0, WORDS_SHORT).trimEnd()}…`
}

/** The frame's label for the user's own words (none before intake: the job's name is not theirs). */
export const SAID = 'You said: '

/** "To do for you: N approvals · N questions" from the board's jobs. What the orchestrator takes
 * without asking (`oke job auto`) is not the person's to do. */
export function todoLine(jobs: { pending: string | null, phase: string, auto_pending?: boolean }[]): string {
  const open = jobs.filter(j => j.phase !== 'done' && j.phase !== 'failed' && !j.auto_pending)
  const n = (kinds: string[]) => open.filter(j => j.pending && kinds.includes(j.pending)).length
  const plural = (k: number, word: string) => `${k} ${word}${k === 1 ? '' : 's'}`
  return `To do for you: ${plural(n(APPROVALS), 'approval')} · ${plural(n(QUESTIONS), 'question')}`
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

// Workers, reviewers and every subagent also leave uncommitted work alone as a whole: the user's
// own files share the checkout. One path of its own (`git checkout -- calc.py`) stays allowed.
// The whole tree: `.`, `./`, `*`, `:/` (the top), `:(top)`, also after a revision or options
// (`git checkout HEAD -- .`, `git restore -s HEAD .`, `git rm -r .`).
const WHOLE_TREE = String.raw`(?:--\s+)?(?:\.[\\/]?|\*|:\/[*.]?|:\(top\)[*.]?)(?=\s|$|[;&|)\x60])`
const WORDS = String.raw`(?:[^\s;&|\x60]+\s+)*?`
const AGENT_GIT_DENIED = new RegExp(
  GIT_START
  + String.raw`(stash\b(?!\s+(?:list|show)(?![\w-]))|checkout\s+${WORDS}${WHOLE_TREE}|restore\s+${WORDS}${WHOLE_TREE}|rm\s+${WORDS}${WHOLE_TREE})`,
)
// git commands that make or move commits: the orchestrator runs none of them, and a PM never commits
const PM_COMMIT_DENIED =new RegExp(GIT_START + String.raw`(commit)(?![\w-])`)
// seen live: a planning PM ran `git checkout -b` in the user's checkout: OKe makes a job's branch and worktree
const PM_BRANCH_DENIED = new RegExp(GIT_START + String.raw`(switch|checkout\s+(?:-[bB]|--orphan))(?![\w-])`)
const COMMIT_DENIED = new RegExp(GIT_START + String.raw`(commit|revert|cherry-pick|merge|am|rebase)(?![\w-])`)
// git that changes the checkout's files: a PM's read-only subagent runs none of it (the user's own
// uncommitted lines are there)
// and git that moves, deletes or drops refs and commits (`branch -f`, `update-ref`, `reflog expire`, `gc`,
// `prune`, `tag -d`) or stages files (`add`)
const READ_ONLY_GIT_DENIED = new RegExp(GIT_START + String.raw`(checkout|switch|restore|reset|rm|mv|apply|pull|checkout-index|read-tree|update-index`
  + String.raw`|add|bisect|update-ref|gc|prune|reflog(?=\s+(?:expire|delete)\b)`
  + String.raw`|branch(?=[^;&|\n]*?\s(?:-[a-zA-Z]*[fdDmMcC](?![\w-])|--(?:force|delete|move|copy|set-upstream-to|unset-upstream|edit-description)\b))`
  + String.raw`|tag(?=[^;&|\n]*?\s(?:-[a-zA-Z]*[df](?![\w-])|--(?:delete|force)\b)))(?![\w-])`)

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

/** The note a PM gets with its next prompt once OKe reported a job done after its review passed. */
export const REVIEWED_NOTE = (job: string) => `OKe: job ${job} is done: OKe wrote your \`done\` report `
  + `(pm/report.md) and the orchestrator has it. Nothing is left for you to do on it.`

/** The refusal of a review call for a job whose review subagent `id` has not answered yet. */
export const REVIEW_RUNNING = (job: string, id: string) => `OKe: job ${job}'s review subagent ${id} has not `
  + 'answered yet: wait for its answer (its completion notification, or OKe\'s prompt for a review OKe started) '
  + 'and start no other review of the job.'

/** The note a PM gets with its next prompt once OKe started a job's review on its work subagent's done. */
export const AUTO_REVIEW_NOTE = (job: string, seq: unknown) => `OKe: job ${job}'s work subagent answered done, so `
  + `OKe started its review (round ${seq}) as your \`Review job ${job}.\` call would. Its answer comes to OKe, `
  + 'not as a completion notification: OKe finishes the job, or gives you the answer in a prompt.'

export const SUB_STARTS_JOB_AGENT = 'OKe: only the PM itself starts a job\'s work subagent (oke:worker) or review '
  + 'subagent (oke:reviewer), never one of its subagents: answer with what you found, and the PM starts it.'

// seen live: a PM gave its reviewer a prompt of its own, so no <job>-rv/report.md came and done was refused
const REVIEW_PROMPT = 'OKe: an oke:reviewer subagent works from a review assignment OKe writes. Start its prompt '
  + 'with `Review job <job>.`, then `Files: <file> <file>` (the files the job changed, new ones too; not in the '
  + 'job\'s own worktree) and, from round 2, `Earlier findings:` with each earlier finding and the work subagent\'s answer.'

/** The refusal for a git command an agent must not run, else null. `noCommit`: the orchestrator and a
 * PM's read-only subagents (no commit, revert, merge or rebase). A PM itself never commits but may
 * rebase; a job's work subagent commits when the user asked for it. A PM and its subagents never
 * switch a branch. A PM's read-only subagent also changes no file of the checkout through git. */
export function gitDenied(command: string, role?: string | null, subagent?: boolean, noCommit?: boolean): string | null {
  if (!role) return null  // a session with no team-mode role is never refused: the user owns its safety net
  const text = unquoted(command)
  const readOnly = role === 'pm' && subagent && noCommit
  const m = GIT_DENIED.exec(text) ?? PUSH_DENIED.exec(pushText(command))
    ?? (subagent ? AGENT_GIT_DENIED.exec(text) : null)
  // a PM never commits a job's work itself (seen live: one committed a job the orchestrator had
  // cancelled straight onto the user's main); it may still rebase a worktree
  const c = m ? null : noCommit ? COMMIT_DENIED.exec(text) ?? (readOnly ? READ_ONLY_GIT_DENIED.exec(text) : null)
    : role === 'pm' && !subagent ? PM_COMMIT_DENIED.exec(text) : null
  const b = !m && !c && role === 'pm' ? PM_BRANCH_DENIED.exec(text) : null
  if (b) {
    return `OKe blocks \`git ${b[1]!.split(/\s/)[0]}\` here: ` + (subagent
      ? 'a PM\'s subagent works on the branch it finds: OKe made the job\'s branch and worktree.'
      : 'a PM never switches the user\'s branch. OKe makes a job\'s branch and worktree when its plan is approved; '
        + 'while it plans, only write plan.md and report done.')
  }
  if (c) {
    return `OKe blocks \`git ${c[1]}\` here: `
      + (role === 'orchestrator' ? 'the orchestrator never commits. When the user asked for a commit, the job\'s PM has '
        + 'it made after the review passed; the user commits their own work themselves.'
        : readOnly ? READ_ONLY_SUBAGENT
        : 'a PM never commits. When the user asked for a commit, the job\'s work subagent commits after the review '
          + 'passed, when you tell it to.')
  }
  return m ? `OKe blocks \`git ${m[1]!.split(/\s/)[0]}\` here: it can lose work, in the checkout or on the remote. `
    + (role === 'orchestrator' ? 'Tell the user to run it themselves if they want it.'
      : 'If you really need it, report a question instead.') : null
}

// `oke job` actions only the orchestrator runs (oke.py's ORCHESTRATOR_ACTIONS), by oke.py or $OKE
// (`job rounds <job>` alone reads the round and the limit: anyone may)
const ORCH_JOB = new RegExp(String.raw`(?:oke\.py|\$\{?OKE\}?)["']?\s+job\s+(phase|auto|rounds(?=\s+[^\s;&|]+\s+\d))\b`)

/** The PM a command's `oke wait <pm> --jobs` waits on, else null. */
export function waitTarget(command: string): string | null {
  const m = new RegExp(String.raw`(?:oke\.py|\$\{?OKE\}?)["']?\s+wait\s+([A-Za-z0-9][\w-]*)\b[^;&|\n]*--jobs\b`).exec(command)
  return m ? m[1]! : null
}

/** Whether a wait mark (`$OKE_HOME/waits/<pm>`, written `mtimeMs`) is a wait still running at `now`:
 * not ended, and it looked within the last 30 s (a wait looks every 2 to 10 s). */
export function waitRunning(mark: any, mtimeMs: number, now: number): boolean {
  return !!mark && typeof mark === 'object' && !mark.ended && now - mtimeMs < 30_000
}

// seen live: an orchestrator started a wait each time the one it replaced ended, and never ended its turn
export const waitRunningDenied = (pm: string) => `A wait on ${pm} runs already: end your turn now. It types `
  + `${pm}'s mail in and wakes you with its report; a new wait would only replace it.`

// `oke job` actions only a PM runs
const PM_JOB = new RegExp(String.raw`(?:oke\.py|\$\{?OKE\}?)["']?\s+job\s+answer\b`)

/** The refusal for an `oke job` action only the orchestrator runs, from another role, else null.
 * oke.py refuses it as well, by who calls. */
export function jobActionDenied(command: string, role: string | null): string | null {
  if (role === 'orchestrator') {
    // seen live: an orchestrator whose PM had not reported ended a change job as an answer itself
    return PM_JOB.test(command) ? 'Only the job\'s PM runs `oke job answer`, once it investigated the job: wait '
      + 'for its report (`$OKE wait <pm> --jobs`, then end your turn).' : null
  }
  const m = ORCH_JOB.exec(command)
  if (m?.[1] === 'rounds') {
    return 'Only the OKe orchestrator sets a job\'s review round limit, once the user allowed more rounds: report '
      + '`question` with the open findings and the line `asks: review_cap`.'
  }
  return m ? `Only the OKe orchestrator runs \`oke job ${m[1]}\`: report to it instead (a question for `
    + "the user's answer, or your done report)." : null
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

// `oke` commands that record the user's own decision: only the mod runs them, on the user's answer. OKe
// itself refuses them without the mod's token; this catches the plain spellings early with a reason.
const USER_ONLY = new RegExp(String.raw`(?:\boke(?:\.py)?|\$\{?(?:env:)?OKE\}?)["']?\s+(answered|job\s+approve)\b|(OKE_USER_TOKEN)`, 'i')

/** The refusal for a model's command that would record a decision as the user's, else null. Any
 * role, subagents too: only the user's answer in a popup (the mod then runs it) counts. */
export function userOnlyDenied(command: string, role: string | null): string | null {
  if (!role) return null  // only team-mode agents are guarded
  const m = USER_ONLY.exec(command)
  return m ? `\`${m[2] ?? `oke ${m[1]!.replace(/\s+/g, ' ')}`}\` records the user's own decision: OKe runs it when the user `
    + 'answers. Ask the user with AskUserQuestion (the orchestrator), or report a question.' : null
}

// no `-c`: `-c core.pager=<cmd>` and the like run commands
const REVIEWER_GIT = /^\s*git(?:\s+(?:-C\s+\S+|--no-pager))*\s+(?:diff|log|show|status)\b/
// Tools a review subagent uses at all; anything else, Agent and MCP tools included, is refused.
const REVIEWER_TOOLS = ['Read', 'Grep', 'Glob', 'ToolSearch', 'Bash', 'Edit', 'Write']

/** The role and folder an OKe first or revive prompt names, else null: the mod knows
 * them from the first turn on, before `oke spawn` has recorded the agent. */
export function promptRole(text: string): { role: string, folder: string } | null {
  // a path may hold spaces (a user folder): it ends at assignment.md
  const m = /oke:(pm) skill\b[\s\S]*?assignment file (?:is )?(\S.*?assignment\.md)/.exec(text)
  return m ? { role: m[1]!, folder: m[2]!.replace(/[\\/][^\\/]*$/, '') } : null
}

/** `command` without a leading `cd <cwd> &&` into the job's folder `cwd` (quotes, slashes and, on
 * Windows, case aside), else null when it starts with another `cd`. */
function inJobFolder(command: string, cwd: string | null): string | null {
  const m = /^\s*cd\s+("[^"]*"|'[^']*'|\S+)\s*&&\s*([\s\S]*)$/.exec(command)
  if (!m) return command
  const norm = (p: string) => p.replace(/^["']|["']$/g, '').replace(/\\/g, '/').replace(/\/+$/, '')
    .replace(/^\/([a-z])\//i, '$1:/').toLowerCase()
  return cwd && norm(m[1]!) === norm(cwd) ? m[2]! : null
}

/** The refusal for a review subagent's tool call that could change anything, else null. It writes
 * only its own folder (`own`, its review assignment's), runs read-only git (diff, log, show, status)
 * and the plan's Check command (`check`) exactly as written, in the job's folder (`cwd`: plain, or
 * after `cd <cwd> &&`). */
export function reviewerDenied(tool: string, input: any, own: string | null, check?: string | null,
  cwd: string | null = null): string | null {
  if (!REVIEWER_TOOLS.includes(tool)) return `OKe reviewers do not use ${tool}: read, review and report.`
  if (tool === 'Edit' || tool === 'Write') {
    const norm = (p: string) => p.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
    const target = norm(String(input.file_path ?? ''))
    // an absolute path without `..`: a prefix check is then enough
    const plain = /^([a-z]:)?\//.test(target) && !/(^|\/)\.\.(\/|$)/.test(target)
    if (own && plain && target.startsWith(norm(own) + '/')) return null
    return 'OKe reviewers change nothing: answer with your review, OKe saves it.'
  }
  if (tool !== 'Bash') return null
  // the Check command as written, its own `cd` too (`cd web && npm test`)
  if (check && String(input.command ?? '').trim() === check.trim()) return null
  const raw = inJobFolder(String(input.command ?? ''), cwd) ?? ''
  if (check && raw.trim() === check.trim()) return null
  const cmd = unquoted(raw)
  // `$`, backticks and line breaks act inside double quotes too, so they count before unquoting
  const safe = !/[`$\r\n]/.test(raw) && !/[;&|<>]|--output|--ext-diff/.test(cmd)
  if (safe && REVIEWER_GIT.test(cmd)) return null
  return 'OKe reviewers run only read-only git (git diff, log, show or status, one command, without --output) '
    + (check ? 'and the plan\'s Check command exactly as written, with nothing added (no `; echo $?`, pipe or '
        + `redirect: the result shows a failure): ${check} (in ${cwd ?? 'the job\'s folder'}: `
        + `plain, or after \`cd ${cwd ?? '<folder>'} &&\`).`
      : 'and the plan\'s Check command, which this plan does not name.')
}

/** The refusal for an orchestrator tool call that does a job's work itself, else null.
 * Every request becomes a job, so plan approval and review are never skipped. It writes only OKe's home outside the wikis (those change through `oke wiki`)
 * and its own memory (<claude config>/projects/<project>/memory/). */
export type Brief = { job: string, path: string, brief: string }

/** The jobs of `jobs` a popup's questions name. */
export function jobsNamed(questions: any[], jobs: string[]): string[] {
  const words = questions.map(q => withoutPaths(`${q?.question ?? ''} ${q?.header ?? ''}`.toLowerCase().replace(/\\/g, '/')))
    .join(' ')
  return jobs.filter(j => holdsWord(words, j.toLowerCase()))
}

/** Whether `text` holds `word` whole: not inside a longer name or path. */
function holdsWord(text: string, word: string): boolean {
  const esc = word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return new RegExp(`(^|[^a-z0-9_.-])${esc}(?![a-z0-9_-]|\\.[a-z0-9_])`).test(text)
}

/** `text` without its absolute paths: a job named like its repo folder is not named by the path. */
function withoutPaths(text: string): string {
  return text.replace(/(^|[^a-z0-9_.-])([a-z]:)?\/[\x21-\x7e]*/g, '$1 ')
}

/** The briefs of the jobs awaiting approval that question `q` names (see withBriefs). */
function briefsOf(q: any, briefs: Brief[], jobs: string[]): Brief[] {
  if (!q || q.multiSelect || !Array.isArray(q.options) || !q.options.length) return []
  const norm = (s: string) => s.toLowerCase().replace(/\\/g, '/')
  const text = norm(`${q.question ?? ''} ${q.header ?? ''}`)
  const words = withoutPaths(text)
  const hit = briefs.filter(b => holdsWord(words, b.job.toLowerCase()))
  if (!hit.length && !jobs.some(j => holdsWord(words, j.toLowerCase()))) {
    const byPath = briefs.filter(b => b.path && holdsWord(text, norm(b.path)))
    if (byPath.length === 1) return byPath
  }
  return hit
}

/** The jobs awaiting approval whose plans a popup shows (its questions name them): the user's answer to it
 * may approve those plans (`oke answered --plans`). */
export function plansShown(questions: any[], briefs: Brief[], jobs: string[] = []): string[] {
  return [...new Set(questions.flatMap(q => briefsOf(q, briefs, jobs).map(b => b.job)))].sort()
}

/** The plan approval popup shows the plan itself: a question that names a job awaiting
 * approval gets that job's `oke job brief` as its first option's preview. Seen live:
 * orchestrators wrote only a line of summary there and in the chat. A question names a job
 * by its name; by its path only when no other job's name is in it and no other awaiting
 * job shares that path (jobs in one repo share it). null when no question names one. */
export function withBriefs(questions: any[], briefs: Brief[], jobs: string[] = []): any[] | null {
  let changed = false
  const out = questions.map(q => {
    const hit = briefsOf(q, briefs, jobs)
    if (!hit.length) return q
    changed = true
    const preview = hit.map(b => b.brief).join('\n\n')
    return { ...q, options: q.options.map((o: any, i: number) => (i === 0 ? { ...o, preview } : o)) }
  })
  return changed ? out : null
}

export function orchestratorDenied(tool: string, input: any,
  dirs: { home: string | null, wiki?: string | null, claude?: string | null, root?: string | null }): string | null {
  const why = 'OKe orchestrators never do the work: make it a job (`oke job new`) and give it to the PM.'
  if (tool === 'Agent' || tool === 'Task' || tool === 'Workflow') return `${why} No subagents either.`
  if (tool !== 'Edit' && tool !== 'Write' && tool !== 'NotebookEdit') return null
  // a Git Bash `/c/...` form too, either case (seen live: `/C/Users/...`, refused as outside OKe's home)
  const norm = (p: string) => p.replace(/\\/g, '/').replace(/\/+$/, '').replace(/^\/([a-zA-Z])(\/|$)/, '$1:/').toLowerCase()
  const under = (dir: string | null | undefined) => dir ? target.startsWith(norm(dir) + '/') : false
  const target = norm(String(input.file_path ?? input.notebook_path ?? ''))
  // only a canonical absolute path: `.`, `..`, `//` or a name ending in a dot or space
  // (Windows drops those) or an 8.3 short name (KNOWLE~1) could reach the wiki past the
  // prefix checks
  const plain = /^([a-z]:)?\/[^/]/.test(target) && !/(^|\/)\.{1,2}(\/|$)|\/\/|[. ](\/|$)|~\d/.test(target)
  // Claude Code names a project's folder after its root, every other character a dash; a
  // root it names otherwise (a git root above it) only refuses: never a foreign memory
  const memory = !!dirs.claude && !!dirs.root
    && under(`${dirs.claude}/projects/${dirs.root.replace(/[^A-Za-z0-9]/g, '-')}/memory`)
  // a report is its author's: seen live, an orchestrator wrote a PM's done report for it
  if (plain && under(dirs.home && `${dirs.home}/jobs`) && /\/report\.md$/.test(target)) {
    return 'OKe orchestrators never write a report: each agent writes its own. Wait for the PM\'s report, '
      + 'or give the PM an instruction (`kind: answer`).'
  }
  // a job's plan is the PM's and the user approved it as it is: seen live, an orchestrator rewrote
  // the acceptance criteria after the approval
  if (plain && under(dirs.home && `${dirs.home}/jobs`) && /\/plan\.md$/.test(target)) {
    return 'OKe orchestrators never change a plan: plan.md is the PM\'s, and the user approves it as the PM wrote it. '
      + 'To change it, send it back to the PM (`kind: plan`, saying what to change).'
  }
  if (plain && ((under(dirs.home) && !under(dirs.wiki)) || memory)) return null
  return `${why} You may write only under ${dirs.home ?? '$OKE_HOME'} (a scratch file: its tmp/ folder; `
    + 'never a wiki: use `oke wiki`) and in your own memory folder.'
}

const STEPS = ['plan', 'approve', 'work', 'review', 'done']
const PHASE_STEP: Record<string, number> = {
  intake: 0, planning: 0, awaiting_approval: 1, working: 2, reviewing: 3, done: 4,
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
  pending: ['○', undefined],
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
      || (c >= 0xac00 && c <= 0xd7a3) ? 2 : 1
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

/** A job someone works on now: its work or review subagent runs, or its PM runs while the job is in its
 * PM's hands (intake, planning). Not while it waits on the user, nor on hold. */
export function jobActive(j: BoardJob, pm: BoardNode | null): boolean {
  if (!isOpen(j) || j.held || (j.pending && !j.auto_pending && [...APPROVALS, ...QUESTIONS].includes(j.pending))) return false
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

/** The board's spinners turn on a timer that runs only while a render drew some: stopped when the next
 * render draws none, or when the board is gone (a blit refused). */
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
      void $.ui.blit({ requestId: boardId, key, cells: spinCells(spinAt) })
        .then((r: any) => { if (r?.deny) spinTo($, []) }, () => spinTo($, []))
    }
  })
}

function spinCells(i: number): string {
  const words = new Uint32Array([SPIN.codePointAt(i % SPIN.length)!, parseInt(INK.green.slice(1), 16), DEFAULT])
  return (new Uint8Array(words.buffer) as any).toBase64()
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
/** Registers theme `name`: sprite `s` once per role in that role's coat (with a light and a shade). */
function cast(name: string, s: Sprite, coats = COATS, extra: Record<string, number> = {}) {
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
  // a held job's dead agents and PM are expected: they are not stuck
  const open = jobs.filter(j => j.phase !== 'done' && j.phase !== 'failed' && !j.held)
  if (open.some(j => j.agents.some(n => n.status === 'dead')) || tree.some(r => r.pm?.status === 'dead' && r.jobs.some(j => open.includes(j)))) {
    return 'stop'
  }
  return working || all.some(n => n.status === 'working') ? 'conduct' : 'rest'
}

async function openBoard($: any) {
  return $.ui.open({ id: PANE, title: 'OKe board' })
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    // herdr pane, else this Claude session (bg children)
    // the process env has no session id (seen live): ask the session itself
    sessionId = await $.session.id()
    pane = (await $.env.get('HERDR_PANE_ID')) || `session:${sessionId}`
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
    await update($, live, () => GENERATION)
    await tick($)
    if (role === 'orchestrator') {
      // what an earlier copy left unsent, before anything writes the file; and this copy's own waits now,
      // which end the older copy's (`superseded`)
      await restoreWaits($)
      void watchPms($).then(() => flushWaits($))
    }
    if (role === 'orchestrator') {
      const opened = await openBoard($)
      if (!opened.isPlaced) $.ui.status('OKe: /oke:board opens the board')
    }
    // An unknown pane may become a PM once spawn
    // records it, or the orchestrator after /oke:start: look at it only every minute,
    // so the many non-OKe sessions inside herdr do not run python every 10 s.
    // The first minute ticks every time: spawn records a new PM a moment after it starts.
    let skipped = 0
    let early = UNKNOWN_EVERY
    $.clock.every(TICK_MS, () => {
      if (role === null && --early < 0 && ++skipped < UNKNOWN_EVERY) return
      skipped = 0
      if (role === 'orchestrator') void watchPms($).then(() => flushWaits($))
      return tick($)
    })
    // a plain session's learned line: now, then every 30 s (and after each turn, in turn.complete)
    await refreshLearned($)
    $.clock.every(30_000, () => refreshLearned($))
    // a PM's mail on its own timer: a tick that fails or runs long does not hold it
    $.clock.every(TICK_MS, () => watchMail($))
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
      // a PM's subagent writes and commits only as a working job's work subagent; a review subagent
      // runs by the reviewer's rules; the others read only
      const mine = role === 'pm' && sub !== undefined ? jobSubagents.get(sub) : undefined
      const info = mine ? jobInfo[mine.job] : undefined
      const writer = mine?.type === 'oke:worker' && (info?.phase === 'working' || info?.phase === 'reviewing')
      const work = writer ? { job: mine!.job, cwd: info!.cwd } : null
      // still no role: a session OKe started carries OKE_TEAM in its env, and its guards stay on
      const team = role === null && (e.tool === 'Bash' || e.tool === 'PowerShell')
        && (await $.env.get('OKE_TEAM')) === '1'
      if (e.tool === 'Bash' || e.tool === 'PowerShell') {
        const denied = userOnlyDenied(String(e.command ?? ''), team ? 'team' : role)
        if (denied) return { deny: denied }
      }
      if ((e.tool === 'Bash' || e.tool === 'PowerShell') && (role === 'orchestrator' || role === 'pm' || team)) {
        // an orchestrator never commits: seen live, one committed the user's uncommitted files onto main
        const noCommit = role === 'orchestrator' || (role === 'pm' && sub !== undefined && !writer)
        const denied = gitDenied(String(e.command ?? ''), role ?? 'team',
          sub !== undefined, noCommit)
          ?? jobActionDenied(String(e.command ?? ''), role)
        if (denied) return { deny: denied }
      }
      if (mine?.type === 'oke:reviewer') {
        const own = mine.target ? mine.target.replace(/\\/g, '/').replace(/\/[^/]*$/, '') : null
        const denied = reviewerDenied(e.tool, e, own, info?.check ?? null, info?.cwd ?? null)
        if (denied) return { deny: denied }
      }
      if (role === 'pm') {
        const denied = pathDenied(e.tool, e, work)
        if (denied) return { deny: denied }
      }
      if (role === 'pm') {
        const files = e.tool === 'Bash' ? bashWrites(String(e.command ?? ''))
          : ['Edit', 'Write'].includes(e.tool) ? [String(e.file_path ?? '')] : []
        const type = sub !== undefined && files.some(f => /report\.md$/i.test(f)) ? await subagentType($, sub) : null
        const denied = files.map(f => reportDenied(f, sub !== undefined, type)).find(Boolean)
        if (denied) return { deny: denied }
      }
      const waited = role === 'orchestrator' && e.tool === 'Bash' && !sub && home
        ? waitTarget(String(e.command ?? '')) : null
      if (waited) {
        try {
          const mark = `${home}/waits/${waited}`.replace(/\\/g, '/')
          const [text, stat] = await Promise.all([$.fs.read(mark), $.fs.stat(mark)])
          if (waitRunning(JSON.parse(String(text)), Number(stat?.mtimeMs ?? 0), Date.now())) {
            return { deny: waitRunningDenied(waited) }
          }
        } catch {
          // no mark: no wait runs on it
        }
      }
      if (role === 'orchestrator') {
        let root: string | null = null  // asked on each write: /cd or a worktree move changes it
        if (['Edit', 'Write', 'NotebookEdit'].includes(e.tool)) {
          try {
            root = await $.session.root()
          } catch {
            // no root: its memory is refused too, never a foreign one allowed
          }
        }
        const dirs = { home, wiki, claude: claudeDir, root }
        const denied = orchestratorDenied(e.tool, e, dirs)
          ?? (e.tool === 'Bash' ? rmDenied(String(e.command ?? '')) : null)
          ?? (e.tool === 'Bash' ? bashWrites(String(e.command ?? ''))
            .map(f => orchestratorDenied('Write', { file_path: f }, dirs)).find(Boolean) ?? null : null)
        if (denied) return { deny: denied }
        if (e.tool === 'AskUserQuestion' && Array.isArray((e as any).questions)) {
          const out = await oke($, ['job', 'brief', '--json'])
          const briefs: Brief[] = Array.isArray(out?.briefs) ? out.briefs : []
          const jobs: string[] = Array.isArray(out?.jobs) ? out.jobs : []
          shownPlans = plansShown((e as any).questions, briefs, jobs)
          popupJobs = [...new Set([...shownPlans, ...jobsNamed((e as any).questions, jobs)])]
          const questions = briefs.length ? withBriefs((e as any).questions, briefs, jobs) : null
          // not returned here: the answer below is still counted
          if (questions) e = { ...e, questions }
        }
      }
      if (role === 'pm' && e.tool === 'Agent' && sub !== undefined
        && ['oke:worker', 'oke:reviewer'].includes(String(e.subagent_type ?? ''))) {
        // the checks below (the review's assignment and round limit, the job's phase) are the PM's own calls'
        return { deny: SUB_STARTS_JOB_AGENT }
      }
      if (role === 'pm' && e.tool === 'Agent' && !sub && String(e.subagent_type ?? '') === 'oke:reviewer' && !e.resume
        && !reviewAssignment(e)) {
        // `Review job <job>.`: OKe writes the round's review assignment itself (`job reviewer`), from the
        // prompt's `Files:` line and `Earlier findings:`
        const asked = /^\s*Review job\s+([a-z0-9][a-z0-9-]*)/i.exec(String(e.prompt ?? ''))
        if (asked) {
          // another PM's job gets no review round written for it
          const reviewed = asked[1]!.toLowerCase()
          if (!(reviewed in jobInfo)) await tick($, true)  // a job given to this PM a moment ago
          if (!(reviewed in jobInfo)) return { deny: NOT_MY_JOB(reviewed) }
          // one review at a time: a second reviewer would read the same round (seen in review: after a reload
          // the PM called the review OKe had started)
          const running = [...jobSubagents].find(([, s]) => s.job === reviewed && s.type === 'oke:reviewer' && !s.ended)
          if (running) return { deny: REVIEW_RUNNING(reviewed, running[0]) }
          const r = await okeCall($, ['job', 'reviewer', reviewed, '--prompt', '-'],
            { stdin: String(e.prompt) })
          if (!r.ok || typeof r.out?.prompt !== 'string') {
            return { deny: `OKe: ${r.err || 'the review assignment could not be written'}` }
          }
          e = { ...e, prompt: `${r.out.prompt}\n\n${e.prompt}` }
        }
      }
      if (role === 'pm' && e.tool === 'Agent' && !sub) {
        const review = reviewAssignment(e)
        if (String(e.subagent_type ?? '') === 'oke:reviewer') {
          let there = !!review
          try {
            if (review) there = await $.fs.exists(review.path.replace(/\\/g, '/').replace(/^\/([a-zA-Z])\//, '$1:/'))
          } catch {
            // unsure: the prompt names one
          }
          if (!there) return { deny: review ? `${REVIEW_PROMPT} (${review.path} does not exist.)` : REVIEW_PROMPT }
          if (review) {
            // a job's reviews stop at its round limit: then the PM asks the user
            const rounds = await oke($, ['job', 'rounds', review.job])
            if (rounds && typeof rounds.limit === 'number' && rounds.round > rounds.limit) {
              return { deny: `OKe: job ${review.job}: review round ${rounds.round} is past its limit of ${rounds.limit}: `
                + 'report `question` for the job now, one block with the open findings and how the rounds went and the line '
                + '`asks: review_cap`; the user may allow more.' }
            }
          }
          e = withReviewerModel(e, reviewerModel)
        }
        const job = review?.job ?? null
        const named = subagentJob(String(e.subagent_type ?? 'general-purpose'), String(e.prompt ?? ''))
        if (!named && !e.resume && !joblessCall(e)) return { deny: JOB_FORM }
        if (named && named.kind === null && learnStarted.has(named.job)) return { deny: LEARN_STARTED(named.job) }
        if (named?.kind && !(named.job in jobInfo)) {
          await tick($, true)  // a job given to this PM a moment ago
          if (!(named.job in jobInfo)) return { deny: NOT_MY_JOB(named.job) }
        }
        if (named?.kind === 'planner' && agentName) {
          const pms = await oke($, ['pm', 'list'])
          const me = Array.isArray(pms) ? pms.find((p: any) => p?.name === agentName) : null
          e = { ...e, prompt: withPlaces(String(e.prompt ?? ''), (me?.places ?? []) as string[], jobInfo, named.job) }
        }
        if (String(e.subagent_type ?? '') === 'oke:worker') {
          // a work subagent starts right after an approval: know the job is working (and where: its
          // worktree) before its first write
          await tick($, true)
          const denied = workCallDenied(String(e.prompt ?? ''), jobInfo)
          if (denied) return { deny: denied }
          // the job's folder as it is before its work: OKe tells the job's files from the user's own by it
          const working = workJob('oke:worker', String(e.prompt ?? ''))
          if (working && !e.resume) await oke($, ['job', 'workbase', working])
        }
        // as a session's assignment does, its prompt carries what the wikis hold now (frozen for it)
        if (agentName && wantsSnapshot(e)) {
          const snap = await oke($, ['wiki', 'snapshot', '--wiki', agentName])
          if (typeof snap?.text === 'string') e = { ...e, prompt: withSnapshot(String(e.prompt ?? ''), snap.text) }
        }
      }
      const ran: any = await next(e)
      // a popup the user answered: OKe takes a user-only decision (approval, their files, a failing
      // check) only after one (seen live: an orchestrator approved and included files unasked)
      if (role === 'orchestrator' && pane && e.tool === 'AskUserQuestion' && !sub) popupDismissed = !answered(ran)
      if (role === 'orchestrator' && pane && e.tool === 'AskUserQuestion' && !sub && answered(ran)) {
        // the plans the popup showed: the answer may approve those, and no other
        const plansArg = shownPlans.length ? ['--plans', shownPlans.join(',')] : []
        const r = await okeCall($, ['answered', ...here(), ...plansArg], { token: true })
        if (!r.ok || r.out?.counted !== true) {
          // the user's answer is not counted: the decision it was for will be refused
          $.ui.status(`OKe: could not record the user's popup answer${r.err ? `: ${r.err.split('\n').pop()}` : ''}`)
        }
      }
      // /oke:start in a session older than a minute: an unknown pane ticks only every 60 s,
      // so look right after its oke call instead of leaving the band dark for up to a minute
      if (role === null && e.tool === 'Bash' && String(e.command ?? '').includes('oke.py')) void tick($)
      if (role === 'pm' && !sub && e.tool === 'SendMessage' && ran?.deny === undefined && !ran?.isError) {
        await waitingOn($, String(e.to ?? e.recipient ?? ''))
      }
      // a job's done report the PM wrote: OKe starts its learning fork when the job learned something
      const reported = role === 'pm' && !sub && ran?.deny === undefined && !ran?.isError ? pmReportJob(e) : null
      if (reported) await learnFrom($, reported)
      const tool: string = e.tool
      // a subagent's tasks are its own: only the agent's main loop fills its board
      if (!pane || !TASK_TOOLS.includes(tool) || sub || ran.deny !== undefined || ran.isError) return ran
      const list = await update($, todos, old => applyTask(old, tool, e, ran.result))
      if (folder) {
        try {
          await $.fs.write(`${folder}/todos.json`.replace(/\\/g, '/'), JSON.stringify(list))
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
            <Text dimColor wrap="truncate-end"><Text color="magenta">✦</Text>{` ${got.pm} · learned ${got.today} today`}</Text>
          </Button>
          {open ? got.lines.slice(-LEARNED_SHOWN).map(l => <Text dimColor wrap="truncate-end">{`• ${l.text}`}</Text>) : null}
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
            <Text bold>{r.repo.name}</Text>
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
          {job.held
            ? <Text dimColor>{' on hold'}</Text>
            : <Text color={job.pending ? 'yellow' : 'cyan'}>{` ${job.pending ? 'waiting' : job.step ?? STEPS[step(job)] ?? 'done'}`}</Text>}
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
          <Text dimColor>{line}</Text>
          {chart}
          {toggle}
        </Box>
      </Box>
    )
  })

  // /oke:board is the plugin's command (commands/board.md): with the mod loaded it opens the pane
  on('command.run', { command: 'oke:board' }, async $ => {
    await tick($)
    const opened = await openBoard($)
    if (opened.isPlaced) $.ui.status(undefined)
    return { text: role ? 'OKe board opened.' : 'This session is not an OKe orchestrator or PM.' }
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
    const job = ownLoop ? (review?.job ?? workJob(type, String(e.prompt ?? ''))) : null
    const named = ownLoop ? subagentJob(type, String(e.prompt ?? '')) : null
    const cwd = job ? jobInfo[job]?.cwd : null
    let spawn = cwd ? { ...e, cwd } : e
    // every review subagent runs on `models.reviewer`, a full model id too
    if (role === 'pm' && type === 'oke:reviewer' && !e.resume && reviewerModel) spawn = { ...spawn, model: reviewerModel }
    // a resumed subagent answers again: what OKe did with its last answer does not hold for the next
    if (e.resume?.agentId) doneByCode.delete(String(e.resume.agentId))
    const own = e.resume ? undefined : spawningOwn.get(String(e.prompt ?? ''))
    const r: any = await next(spawn)
    const id = r?.agentId ? String(r.agentId) : null
    if (id) subagentTypes.set(id, type)
    if (id && own) ownSpawns.set(id, own)
    if (id && e.resume) doneByCode.delete(id)
    const known = id && e.resume ? jobSubagents.get(id) : undefined
    const mine: JobSubagent | null = id && job ? { job, type, target: review?.path ?? null }
      : known ? { ...known, ended: false } : null
    if (id && mine) {
      jobSubagents.set(id, mine)
      await keepSubagents($)
      void oke($, ['job', 'subagent', mine.job, id, '--type', mine.type, ...(mine.target ? ['--target', mine.target] : [])])
    }
    // the PM waits on it: OKe writes the job's `waiting` report (a resumed one: the same again)
    if (id && named?.kind) waitOn.set(id, { job: named.job, kind: named.kind })
    if (id && named && named.kind === null) learnForks.add(id)  // a learning fork: nobody waits on it
    // the job's own steps (not the learning fork, which may outlive the job's folder)
    const usageJob = mine?.job ?? (named?.kind ? named.job : null)
    if (id && usageJob) usageJobs.set(id, usageJob)
    if (id && (named?.kind || e.resume)) await waitingOn($, id)
    return r
  })

  on('classic.StopFailure', async ($, e: any, next) => {
    if (e.agent_id) return next(e)  // a subagent's error is not the main turn's
    lastError = String(e.error ?? '')
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (role === 'pm' && (e as any).origin?.kind === 'task-notification') {
      // the answer of a review whose job OKe reported done: nothing is left for the PM to do
      const ids = [...String((e as any).text ?? '').matchAll(/<task-id>([^<]+)<\/task-id>/g)].map(m => m[1]!.trim())
      // and a learning fork's: it changes the PM's wiki alone
      if (ids.length && (await Promise.all(ids.map(id => learnForks.has(id) || (doneByCode.get(id) ?? false))))
        .every(Boolean)) {
        for (const id of ids) doneByCode.delete(id)  // that answer's notification came: its next one is the PM's
        return { drop: 'OKe handled what the PM\'s subagent answered' }
      }
    }
    inTurn = true
    if (role === 'pm' && pmNotes.length) {
      e = { ...e, context: [...((e as any).context ?? []), pmNotes.splice(0).join('\n')] } as any
    }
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
    if (role === 'orchestrator' && pane && ['composer', 'bridge'].includes((e as any).origin?.kind)) {
      // the user's own prompt (typed, or from their phone)
      if (approvalNotes.length) {
        // what OKe noted since the orchestrator's last prompt goes with this one
        const notes = approvalNotes.splice(0)
        for (const n of notes) delivering.add(n)
        try {
          await keepWaits($)
        } finally {
          for (const n of notes) delivering.delete(n)
        }
        e = { ...e, context: [...((e as any).context ?? []), notes.join('\n')] } as any
      }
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
      // one this mod started itself: no completion notification takes its answer to anyone
      const own = ownSpawns.get(id)
      ownSpawns.delete(id)
      const reason = String(e.reason ?? (e.isAborted ? 'aborted' : 'answer'))
      // subagents' turns too: they are part of the agent's cost. Not awaited before doneByCode knows the
      // answer: its notification may come in meanwhile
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
          // the round it reviewed: as OKe started it, else its assignment's `seq:`
          report = reviewReport(answer, own?.seq ?? (mine.target ? await assignmentSeq($, mine.target) : null))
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
        if ((mine.type === 'oke:reviewer' || mine.type === 'oke:worker') && role === 'pm') {
          // a passing review (a small job: the work subagent's done) of a job with nothing else to do: OKe
          // reports it done, no PM turn needed
          // after the usage line: OKe may archive the job's folder
          doneByCode.set(id, Promise.all([saved, usage]).then(async ([ok]) => {
            const out = ok ? await oke($, ['job', 'reviewed', mine.job]) : null
            if (out?.done) {
              pmNotes.push(REVIEWED_NOTE(mine.job))
              await learnFrom($, mine.job)
              return true
            }
            if (own?.kind === 'review') {
              // a review OKe started that OKe did not finish: the PM gets its answer, or it waits forever
              stallWoken.add(`${mine.job}:${id}`)
              await wakePm($, reviewWake(mine.job, id, own.seq, reason, ok ? report ?? '' : answer,
                file ? file.replace(/\\/g, '/') : null, ok,
                ok ? (typeof out?.why === 'string' ? out.why : 'OKe could not check it') : null))
              return false
            }
            // a job that needs its review: OKe starts it, and the work answer needs nothing from the PM
            return ok && mine.type === 'oke:worker' ? reviewByCode($, mine.job) : false
          }))
        }
      }
      if (own?.kind === 'learn' && (reason !== 'answer' || !String(e.answer ?? '').trim())) {
        // a learning fork OKe started that ended with no answer: the PM starts it itself
        const note = LEARN_ENDED_NOTE(own.job, reason === 'answer' ? 'an empty answer' : reason, own.prompt ?? '')
        if (role === 'pm' && inTurn === false) await wakePm($, note)
        else pmNotes.push(note)
      }
      await usage
      await saved
      await doneByCode.get(id)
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
        inTurn = null  // the person stepped in (Esc) and may type next: a PM's mail waits for its next turn
      } else if (!compacting) {
        inTurn = false
        for (const [pm, how] of paused) if (how === 'sent') paused.delete(pm)
        // after this turn has settled
        $.clock.after(0, () => (role === 'orchestrator' ? void checkPending($).then(() => flushWaits($)) : takeMail($)))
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
    const spins: string[] = []
    const spinner = (key: string) => {
      spins.push(key)
      return <Raster key={key} columns={1} rows={1} cells={spinCells(spinAt)} />
    }
    const tree = await read($, board)
    const open = await read($, expanded)
    const shut = await read($, folded)
    const times = await read($, since)
    // the orchestrator's own task list: the person watches this session most of the time
    const mine = role === 'orchestrator' ? await read($, todos) : []
    const now = Date.now()
    if (tree.length === 0 && mine.length === 0) {
      spinTo($, [])
      return <Text dimColor>No OKe work yet.</Text>
    }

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
      if (out?.hint) $.ui.status(`OKe: ${out.hint}`)
    }

    // One row per agent, the row itself toggles it open: a second row of buttons per
    // agent doubled the height, and buttons beside text squeezed it away (seen live).
    const agentBlock = (n: BoardNode, name: string) => {
      const t = times[n.agent]
      const [mark, word, color] = STATUS[n.status] ?? ['·', n.status, undefined]
      const extra = [n.report ? `report ${n.report}` : '', n.overdue ? `over expected ${n.overdue}` : '',
        n.revives ? `revived ${n.revives}x` : ''].filter(Boolean)
      const isOpen = open.includes(n.agent)
      const notes = NOTES.flatMap(([title, mark, label, noteColor]) =>
        section(n.board, title, 5).map(line => (
          <Text>{chip(`${mark} ${label}`, noteColor)}<Text>{` ${line}`}</Text></Text>
        )))
      return (
        <Box flexDirection="column" marginTop={1}>
          <Button key={`open-${n.agent}`} plain onPress={() => toggle(n.agent)}>
            <Text color={color} dimColor={n.status === 'idle'}>{`${mark} `}</Text>
            <Text bold color={INK.white}>{name}</Text>
            <Text color={color} dimColor={n.status === 'idle'}>{` ${word}`}</Text>
            <Text dimColor>{`${t ? ` ${elapsed(now - t.at)}` : ''}${extra.length ? ` · ${extra.join(', ')}` : ''}`}</Text>
            <Text dimColor>{isOpen ? '  ▾' : '  ▸'}</Text>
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
                      <Text dimColor={!line.startsWith('##')} color={line.startsWith('##') ? INK.lavender : undefined} bold={line.startsWith('##')}>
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

    const cards = []
    const openJobs = tree.flatMap(repo => repo.jobs.filter(isOpen))
    // only what the person decides: the orchestrator handles the other queue items itself
    const waiting = openJobs.filter(j => j.pending && !j.auto_pending && [...APPROVALS, ...QUESTIONS].includes(j.pending))
    if (openJobs.length || waiting.length) {
      cards.push(
        <Box flexDirection="column" borderStyle="round" borderColor={waiting.length ? INK.yellow : INK.dim} paddingX={1}>
          <Text bold color={waiting.length ? INK.yellow : undefined} dimColor={!waiting.length}>{`✦ ${todoLine(openJobs)}`}</Text>
          {waiting.map(j => <Text wrap="truncate-end">{`▸ ${jobWords(j)}: ${pendingWords(j)}`}</Text>)}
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
      // a done job keeps its card until the user clears it
      const jobs = [...running, ...repo.jobs.filter(j => j.phase === 'done')]
      const pm = repo.pm
      const [pmMark, , pmColor] = pm ? STATUS[pm.status] ?? ['·', pm.status, undefined] : ['', '', undefined]
      const isShut = shut.includes(repo.name)
      const busy = running.filter(j => jobActive(j, pm)).length
      const waits = running.filter(j => j.pending && !j.auto_pending && [...APPROVALS, ...QUESTIONS].includes(j.pending)).length
      cards.push(
        <Box flexDirection="column" marginTop={1}>
          <Box flexDirection="row">
            <Button key={`fold-${repo.name}`} plain onPress={() =>
              void update($, folded, list => (list.includes(repo.name) ? list.filter(n => n !== repo.name) : [...list, repo.name]))}>
              <Text dimColor>{isShut ? '▸ ' : '▾ '}</Text>
              <Text bold color={INK.pink}>{`▍${repo.name}`}</Text>
              {pm ? <Text color={pmColor} dimColor={pm.status === 'idle'}>{` PM${pmMark}`}</Text> : ''}
            </Button>
            {pmActive(repo) ? [<Text> </Text>, spinner(`spin-pm-${repo.name}`)] : []}
            {isShut
              ? <Text>
                  <Text dimColor>{`  ${jobs.length} job${jobs.length === 1 ? '' : 's'} · ${busy} working`}</Text>
                  {waits ? <Text color={INK.yellow}>{` · ${waits} wait${waits === 1 ? 's' : ''} for you`}</Text> : ''}
                </Text>
              : ''}
          </Box>
          {pm?.mail_late
            ? <Text color={INK.yellow} wrap="truncate-end">
                {`  ✉ mail to its PM waits ${elapsed(pm.mail_late.age * 1000)}${pm.mail_late.why ? `: ${pm.mail_late.why}` : ''}`}
              </Text>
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
        const peers = job.peer_wait ?? []
        const done = job.phase === 'done'
        const hurt = !done && !job.held && job.agents.some(n => n.status === 'dead')
        const cost = job.agents.reduce((sum, n) => sum + (n.cost ?? 0), 0)
        cards.push(
          <Box flexDirection="column" borderStyle="round" borderColor={job.pending ? INK.yellow : hurt ? INK.red : done ? INK.green : INK.lavender} paddingX={1} marginTop={1}>
            <Box flexDirection="row">
              {jobActive(job, pm) ? [spinner(`spin-job-${job.job}`), <Text> </Text>] : []}
              <Button key={`open-${key}`} plain onPress={() => toggle(key)}>
                <Text bold color={INK.pink}>{job.job}</Text>
                {done ? <Text color={INK.green}>{'  ✓ done'}</Text> : ''}
                {job.since && !done ? <Text dimColor>{` · ${elapsed(Date.now() - job.since * 1000)}`}</Text> : ''}
                {job.auto ? <Text color={INK.green}>{'  ⏵ auto'}</Text> : ''}
                {job.pending && PENDING[job.pending] ? <Text color={INK.yellow}>{` ${pendingWords(job)}`}</Text> : ''}
                {peers.length ? <Text color={INK.yellow} dimColor>{` (wait PM ${peers.join(', ')})`}</Text> : ''}
                {job.held ? <Text color={INK.dim}>{'  ⏸ on hold'}</Text> : ''}
                {hurt ? <Text color={INK.red}>{'  ✗ stuck'}</Text> : ''}
                <Text dimColor>{isOpenJob ? '  ▾' : '  ▸'}</Text>
              </Button>
            </Box>
            {job.summary ? <Text color={INK.white} wrap={isOpenJob ? 'wrap' : 'truncate-end'}>{job.summary}</Text> : ''}
            {job.words
              ? <Button key={`open-${saidKey}`} plain onPress={() => toggle(saidKey)}>
                  <Text dimColor wrap={isOpenSaid ? 'wrap' : 'truncate-end'}>
                    {isOpenSaid ? `▾ ${SAID}${job.words}` : `▸ ${SAID.trimEnd().replace(/:$/, '')}`}
                  </Text>
                </Button>
              : ''}
            <Text>
              {steps.flatMap((name, i) => [
                i ? <Text dimColor>{' › '}</Text> : '',
                i === at
                  ? <Text color={INK.ink} backgroundColor={job.pending ? INK.yellow : done ? INK.green : INK.cyan} bold>{` ${name} `}</Text>
                  : <Text dimColor={i > at} color={i < at ? INK.green : undefined}>{name}</Text>,
              ])}
            </Text>
            {isOpenJob
              ? [
                  <Text>
                    {job.size ? <Text color={INK.dim}>{job.size}</Text> : ''}
                    {cost ? <Text dimColor>{`  ${usd(cost)}`}</Text> : ''}
                  </Text>,
                  job.path ? <Text color={INK.dim} wrap="wrap">{job.path}</Text> : '',
                  ...(pm && !done ? [agentBlock(pm, 'PM')] : []),
                  ...job.agents.map(n => agentBlock(n, short(n, job))),
                ]
              : []}
            {done && job.archived
              ? <Box flexDirection="row">
                  <Button key={`clear-${key}`} label="✕" onPress={() => void dismiss(job.job)} />
                </Box>
              : ''}
          </Box>,
        )
      }
    }
    spinTo($, spins)
    return <Box flexDirection="column">{cards}</Box>
  })
}
