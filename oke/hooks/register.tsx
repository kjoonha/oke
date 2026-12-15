// OKe mod: a thin shell around bin/oke.py. It ticks the watcher every 10 s
// (orchestrator and job PMs only), tells the orchestrator once its turn ended what the
// PMs it watches cannot say themselves (the watch's nudges), keeps a job PM's worker and
// reviewer subagents to their job, and draws the /oke:board pane. All decisions live in
// oke.py, where they are tested against a fake herdr.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { BoardJob, BoardNode, BoardPm, Learned, Memory, Todo } from '../types'

const PANE = 'oke-board'
const TICK_MS = 10_000
const UNKNOWN_EVERY = 6 // ticks: a session that is not (yet) an OKe agent is checked every 60 s
// a plain session opened the board: it looks every tick and asks for every PM's jobs
let boardShown = false
const board = atom({ plugin: 'oke', key: 'board' } as const, [] as BoardPm[], { shape: 'board-3' })
// open rows of the board: an agent by its name, a job as `job:<name>`
const expanded = atom({ plugin: 'oke', key: 'expanded' } as const, [] as string[], { shape: 'expanded-1' })
const todos = atom({ plugin: 'oke', key: 'todos' } as const, [] as Todo[], { shape: 'todos-1' })
const answeredSeen = atom({ plugin: 'oke', key: 'answered' } as const, [] as string[], { shape: 'answered-1' })
const bandOpen = atom({ plugin: 'oke', key: 'bandOpen' } as const, false as boolean, { shape: 'band-open-1' })
// what this plain session's PM learned, as `oke learned --session <id> --json` printed it; null: not bound
const learned = atom({ plugin: 'oke', key: 'learned' } as const, null as Learned | null, { shape: 'learned-1' })
// the band's learned list is open
const learnedOpen = atom({ plugin: 'oke', key: 'learnedOpen' } as const, false as boolean, { shape: 'learned-open-1' })
// the PM's learned lines the open band lists
const LEARNED_SHOWN = 5
// the board's PM sections the user folded, by name
const folded = atom({ plugin: 'oke', key: 'folded' } as const, [] as string[], { shape: 'folded-1' })
// a job PM's worker and reviewer subagents: each one's secret key, by subagent id. Its `--by` carries it and its
// row in OKe (`job subagent`) only the key's sha256: the job PM holds no key
const keys = atom({ plugin: 'oke', key: 'keys' } as const, {} as Record<string, string>, { shape: 'keys-1' })
// this session's subagents by id: the type each was spawned as (agent.spawn), for the guards on their own reports and a
// resume's key; kept across a reload, as `keys` (a resume names no type, and nothing else here knows it)
const subtypes = atom({ plugin: 'oke', key: 'subtypes' } as const, {} as Record<string, string>, { shape: 'subtypes-1' })
const SUBTYPES_KEPT = 200  // the newest ids kept: a session spawns a few a job
// a job PM's subagents by id: settles once the subagent's row (and key's hash) is in OKe. Its own report waits on it
const rowReady = new Map<string, Promise<void>>()
// the role survives a hot reload here: until the first tick, the guards below depend on it
const who = atom({ plugin: 'oke', key: 'who' } as const, null as { role: string, folder: string | null, named: boolean } | null, { shape: 'who-2' })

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
// a PM's own memory.md and what it learned today (tick), for the status line
let pmStats: { memory?: Memory | null, today?: number } | null = null
let statusDrawn = false  // the status line carries OKe's row: the band leaves its own status line out
let bandId: string | null = null
let mood: Mood = 'rest'
let frame = 0
let python: string | null = null
let eventsOffset: number | null = null
let ticking: Promise<void> | null = null  // the tick in flight
let agentName: string | null = null
// false once the main loop's turn ended, true from the next prompt; null after a reload
// (unknown: nothing is put in until the next turn ends)
let inTurn: boolean | null = null
let firstAsked = false  // this process asked oke for the wiki lines of its first prompt once bound (oke keeps it once per session)
// a job PM's one open job (tick): its phase, and the reviewer's prompt `job review` printed for its current round
export type JobInfo = { phase: string, reviewer_prompt?: string | null }
let jobInfo: Record<string, JobInfo> = {}
// the role whose wiki a job PM's worker subagents get (the tick's `pm`, else the board row that holds its job)
let wikiName: string | null = null
// the model and effort per subagent type a job PM's Agent call gets (the tick's `subagents`: config `models`
// and `effort` of worker and reviewer)
export type SubagentSettings = Record<string, { model?: string, effort?: string }>
let subagentCfg: SubagentSettings = {}

/** A job PM's one job: the one key of its job_info; null for anyone else, or a PM whose job is closed. */
export function pmJob(info: Record<string, JobInfo>): string | null {
  const jobs = Object.keys(info ?? {})
  return jobs.length === 1 ? jobs[0]! : null
}

const WORKER = 'oke:worker'
const REVIEWER = 'oke:reviewer'

/** The Agent call `e` with the model and effort config gives its subagent type, over what the PM passed: the
 * user's choice per role, not the PM's. A type config names nothing for keeps the call as it is. */
export function withSubagentSettings(e: any, cfg: SubagentSettings): any {
  const one = cfg?.[String(e?.subagent_type ?? '')]
  if (!one) return e
  const fix: Record<string, string> = {}
  if (typeof one.model === 'string' && one.model && e.model !== one.model) fix.model = one.model
  if (typeof one.effort === 'string' && one.effort && e.effort !== one.effort) fix.effort = one.effort
  return Object.keys(fix).length ? { ...e, ...fix } : e
}

/** The refusal for an Agent call starting `type` with `prompt`, else null. Only a job PM starts a worker or a
 * reviewer, each for its own job; a reviewer only with the prompt `job review` printed for the job's current
 * round, so the PM cannot steer what it checks (the reviewer's independence). */
export function spawnDenied(who: string | null, info: Record<string, JobInfo>, type: string, prompt: string): string | null {
  if (type !== WORKER && type !== REVIEWER) return null
  if (who !== 'pm') return `OKe: only a job's PM starts ${type} subagents.`
  const job = pmJob(info)
  if (!job) return `OKe: ${type} works for your one open job, and OKe lists none open for you now.`
  const text = String(prompt ?? '').replace(/^\s+/, '')
  if (type === WORKER) {
    return text.startsWith(`Job ${job}:`) ? null
      : `OKe: an oke:worker's prompt starts with \`Job ${job}:\` (your job), then its task.`
  }
  // the very line `job review` printed for the job's current round (the tick's reviewer_prompt), nothing added
  const want = info[job]?.reviewer_prompt
  return typeof want === 'string' && want.trim() !== '' && String(prompt ?? '').trim() === want.trim() ? null
    : `OKe: run \`job review ${job}\` and spawn oke:reviewer with exactly the reviewer_prompt it printed.`
}

// the oke commands only one kind of subagent runs: its own report, which OKe holds as what it said
const OWN_REPORTS: Record<string, [string, string]> = {
  verdict: [REVIEWER, 'only the round\'s oke:reviewer subagent runs `job verdict` (the reviewer gives its own verdict; the job PM never does). Spawn one with the reviewer_prompt `job review` printed.'],
  worked: [WORKER, 'only an oke:worker subagent runs `job worked` (a worker writes its own report). Have a worker report its work.'],
}
// the shell tools whose `command` the report guards read, and whose python3 before oke.py withPython mends
const SHELL_TOOLS = ['Bash', 'PowerShell', 'Monitor']

/** `command` as the report guards read it: quotes, backslashes and carets gone (`"job" ver"dict"`, `job\ verdict`
 * and cmd's `ver^dict` all read `job verdict`), brackets, commas and shell operators as blanks, blanks collapsed,
 * lower case. A model that takes a shortcut writes the plain words; one that hides them meant to. */
export function normCommand(command: string): string {
  return String(command ?? '').replace(/['"`\\^]/g, '').replace(/[,;()[\]{}|&+<>=]/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase()
}

/** `text`'s sha256, in hex. */
async function sha256(text: string): Promise<string> {
  const bytes = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))
  return [...bytes].map(b => b.toString(16).padStart(2, '0')).join('')
}

/** Whether `command` runs the oke CLI: `oke.py` or the `bin/oke` launcher, the `$OKE` / `%OKE%` / `$env:OKE`
 * variable, or the plugin's bin folder `bin`. Never the bare letters "oke", which "invoke", "token" and "broken" hold. */
export function runsOke(command: string, bin?: string): boolean {
  const c = fwd(String(command ?? '')).toLowerCase()
  return /oke\.py\b|\/bin\/oke(?![\w.-])/.test(c) || /\$\{?oke\b|%oke%|\$env:oke\b/.test(c)
    // the launcher by its bare name: `cd "$CLAUDE_PLUGIN_ROOT/bin" && sh oke ...`, `./oke ...`, on PATH
    || /(^|[\s;&|("'])(\.\/)?oke["']?\s+[a-z]/.test(c)
    || (!!bin && c.includes(fwd(bin).toLowerCase()))
}

export type ReportGuard = { deny: string } | { command: string } | null

/** What the mod does with a shell command `command` run by loop `id` (undefined: the session's own loop) of
 * subagent type `caller` (null: the session's own loop, or a subagent OKe cannot tell): null when it gives no
 * `job verdict` / `job worked`; else `{ deny }`, or for the one subagent type whose own report it is, `{ command }`
 * with ` --by <id>:<key>` put after the words (`key`: that subagent's secret), which oke.py checks against the
 * key's hash in its job's rows in OKe (`job subagent`). So a PM gives no verdict on its own job's change, nor writes a
 * worker's report, by any shortcut: it holds no key, and a forgery would have to be meant. */
export function reportGuard(command: string, caller: string | null, id: string | undefined, bin?: string, key?: string): ReportGuard {
  const text = String(command ?? '')
  if (/\bjob (subagent|background)(?![\w-])/.test(normCommand(text)) && runsOke(text, bin)) {
    return { deny: 'OKe: `job subagent` and `job background` are your mod\'s reports to OKe, never yours to run.' }
  }
  const said = [...new Set([...normCommand(text).matchAll(/\bjob (verdict|worked)\b/g)].map(m => m[1]!))]
  if (!said.length) return null
  for (const kind of said) {
    const [type, why] = OWN_REPORTS[kind]!
    if (caller !== type || !id) return { deny: `OKe: ${why}` }
  }
  const kind = said[0]!
  if (/(^| )--by\b/.test(normCommand(text))) return { deny: 'OKe: no `--by` of your own: OKe adds who you are.' }
  const m = new RegExp(`\\bjob\\s+${kind}\\b`).exec(text)
  if (!m || !runsOke(text, bin)) {
    return { deny: `OKe: run \`job ${kind}\` plainly, as your prompt's oke command: \`<oke> job ${kind} <job> ...\`.` }
  }
  const at = m.index + m[0].length
  return { command: `${text.slice(0, at)} --by ${id}${key ? `:${key}` : ''}${text.slice(at)}` }
}

// the tools that change a file: the file guards read their `file_path` (`notebook_path`)
const EDIT_TOOLS = ['Edit', 'Write', 'MultiEdit', 'NotebookEdit']

/** [the file an edit tool's `input` changes, `dir`], both as one path form (forward slashes; on Windows lower case),
 * `dir` without a trailing slash: what the file guards compare. */
function editTarget(input: any, dir: string): [string, string] {
  const win = /^[a-z]:/i.test(dir)
  const norm = (p: string) => (win ? nativePath(p).toLowerCase() : nativePath(p))
  return [norm(String(input?.file_path ?? input?.notebook_path ?? '')), norm(dir).replace(/\/+$/, '')]
}

/** The refusal for an Edit or Write of a review round's files (`jobs/<job>/<job>-rv/`, OKe's and the reviewer's)
 * in a job PM's session, else null: what the reviewer reads is what `job review` wrote, unsteered. */
export function reviewFilesDenied(tool: string, input: any, home: string | null): string | null {
  if (!home || !EDIT_TOOLS.includes(tool)) return null
  const [file, base] = editTarget(input, home)
  const jobs = base + '/jobs/'
  if (!file.startsWith(jobs)) return null
  const m = /^([^/]+)\/([^/]+)\//.exec(file.slice(jobs.length))
  return m && m[2] === `${m[1]}-rv`
    ? 'OKe: a review round\'s files are OKe\'s and its reviewer\'s: `job review` writes them, and the reviewer reads them as written.'
    : null
}

/** The refusal for a job PM's SendMessage to `to`, whose subagent type is `type` (null: none OKe knows), else
 * null. A reviewer is never continued: what the PM would tell it is steering, and a new round is a new reviewer. */
export function sendDenied(to: string, type: string | null): string | null {
  return type === REVIEWER
    ? `OKe: a reviewer is never continued (${to} is an oke:reviewer): its verdict stands as given. For another review, run \`job review\` and spawn a new oke:reviewer with the reviewer_prompt it prints.`
    : null
}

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
// (a fork inherits it; the researcher and Explore need no memory). A worker gets it as its session's
// assignment did; a reviewer gets no wiki: it judges the change by what it reads, not by what anyone remembers
const SNAPSHOT_TYPES = ['general-purpose', WORKER]
const SNAPSHOT_HEAD = '## Memory snapshot'

/** Whether a PM's Agent call `e` starts a subagent that gets the wikis' snapshot in its prompt. */
export function wantsSnapshot(e: any): boolean {
  return SNAPSHOT_TYPES.includes(String(e?.subagent_type ?? 'general-purpose'))
    && !String(e?.prompt ?? '').includes(SNAPSHOT_HEAD)
}

/** The line every OKe subagent gets: how to log a problem with OKe itself (`cmd` runs `oke.py`). */
export function feedbackLine(cmd: string): string {
  return `## OKe feedback\nIf OKe itself gets in your way (a tool you needed was not given, an OKe rule or command blocked or misled you), log one line with \`${cmd} feedback --from <your role> --job <job> '<what happened>'\` (in PowerShell, put \`& \` before it) and go on with your work. Only problems with OKe, not with the task.`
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
  return e?.agentId ?? undefined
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

// `python3` before an `oke.py` path, also inside a quoted variable (seen live: `O="python3 C:/.../oke.py"; $O pm add ...`
// ran the Store stub)
const PYTHON3_OKE = /(^|[\s;&|(`$"'=])python3(?=\s+["']?[^\s"']*oke\.py)/g

/** Does `command` run oke.py with `python3`, the name withPython changes? */
function python3Oke(command: string): boolean {
  return command.search(PYTHON3_OKE) >= 0
}

/** `command` with `python3` before an `oke.py` path changed to `python` when `python3` does not
 * run here (missing, or the Windows Store stub). Seen live: agents told "use python if
 * python3 fails" kept calling python3, then did the job by hand. */
export function withPython(command: string, py: string | null): string {
  if (py !== 'python') return command
  return command.replace(PYTHON3_OKE, '$1python')
}

/** The OKe commands a session may run with no permission prompt: binding itself to a PM (`be`, which basic
 * mode asks of every session) and commands that only read OKe's own files. Changing memory (`forget`,
 * `undo`, `learn pause`) still goes through the person's permission mode. */
// `rules` reads only when nothing but `list` and `--pm <name>` follow it: argparse takes `add` or `remove`
// anywhere after the options, and those change what every session follows
const OWN_COMMANDS = /^(?:be|learned|why|recall|rules(?:\s+(?:list|--pm\s+\S+))*$|learn\s+status|pm\s+list|wiki\s+read)(?:\s|$)/

function unquote(s: string): string {
  return /^(["']).*\1$/.test(s) ? s.slice(1, -1) : s
}

/** Whether `command` is `<python> <this plugin's oke.py> <one of OWN_COMMANDS>`, or the launcher the skills and
 * commands use, `sh <this plugin's bin/oke> <one of OWN_COMMANDS>`, and nothing else: no shell operator,
 * substitution or redirection, so no other command rides along. `script`: okeScript's path (the launcher is
 * `oke` beside it). */
export function ownOkeCommand(command: string, script: string): boolean {
  const c = command.trim()
  if (/[;&|`$<>(){}\n\r]/.test(c)) return false
  const m = c.match(/^("[^"]+"|'[^']+'|\S+)\s+("[^"]+"|'[^']+'|\S+)\s+(.+)$/)
  if (!m) return false
  const exe = fwd(unquote(m[1]!)).split('/').pop()!.toLowerCase()
  const target = /^python(?:3(?:\.\d+)?)?(?:\.exe)?$/.test(exe) ? fwd(script)
    : /^(?:ba)?sh(?:\.exe)?$/.test(exe) ? fwd(script).replace(/\.py$/, '') : null
  if (!target) return false
  const same = (a: string, b: string) => /^[a-z]:\//i.test(b) ? a.toLowerCase() === b.toLowerCase() : a === b
  return same(fwd(unquote(m[2]!)), target) && OWN_COMMANDS.test(m[3]!)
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

/** The path of `oke.py`, with forward slashes. */
function okeScript($: any): string {
  return fwd(`${$.plugin.root}/bin/oke.py`)
}

/** The plugin's bin folder, with forward slashes: a command naming it runs the oke CLI. */
function okeBin($: any): string {
  return fwd(`${$.plugin.root}/bin`)
}

/** A path with forward slashes. */
function fwd(p: string): string {
  return p.replace(/\\/g, '/')
}

/** A Git Bash style /c/x path as c:/x (as oke.py's native_path reads it), with forward slashes. */
export function nativePath(p: string): string {
  return fwd(p).replace(/^\/([a-zA-Z])\//, '$1:/')
}

/** OKe's home: the one tick named, else $OKE_HOME, else ~/.oke. */
async function okeBase($: any): Promise<string> {
  return home || (await $.env.get('OKE_HOME'))
    || `${(await $.env.get('USERPROFILE')) || (await $.env.get('HOME'))}/.oke`
}

/** Run `oke.py <args>` and parse its JSON line; null when it failed (a timeout, an exit, output that is no JSON). */
async function oke($: any, args: string[], mine?: { stdin?: string }): Promise<any> {
  const r = await okeCall($, args, mine)
  return r.ok ? r.out : null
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
  // the name that runs `-c 1`: seen live, the Windows Store's python3 stub exited 1, so a name
  // taken from oke.py's own exit made every call fail and no session knew its role
  const py = await findPython($)
  if (!py) return { ok: false, out: null, err: 'no python' }
  try {
    const r = await $.process.run([py, okeScript($), ...args], runInit(mine))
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

/** What the PM this plain session works as learned in other sessions since its last prompt, for the model
 * beside the prompt; null when nothing. Python runs only when learned.log grew past what the session has
 * seen (`sessions/<id>.seen`, which `oke hook prompt` keeps), so a prompt with no news costs one stat. */
async function learnedNews($: any): Promise<string | null> {
  if (role !== null || !sessionId) return null
  try {
    if (!(await sessionBound($))) return null
    const base = await okeBase($)
    const size = (await $.fs.stat(nativePath(`${base}/learn/learned.log`)))?.size
    let seen: number | null = null
    try {
      seen = Number(String(await $.fs.read(nativePath(`${base}/sessions/${sessionId}.seen`))).trim())
    } catch {
      seen = null  // not looked yet: oke starts it at the log's end
    }
    if (seen !== null && Number.isFinite(seen) && seen === size) return null
    const out = await oke($, ['hook', 'prompt'], { stdin: JSON.stringify({ session_id: sessionId }) })
    const text = out?.hookSpecificOutput?.additionalContext
    return typeof text === 'string' && text ? text : null
  } catch {
    return null  // no log yet, or a failing call: the prompt goes in as it is
  }
}

/** On a bound plain session's first prompt, the lines of its PM's wikis that fit the prompt and that its
 * snapshot left out (memory.md has no cap); null when none. Asked once per process; oke answers once per session. */
async function firstRecall($: any, text: string): Promise<string | null> {
  if (role !== null || !sessionId || firstAsked || !text.trim()) return null
  try {
    // a session that binds itself during its first turn (`oke be`) gets the lines with its first prompt after
    if (!(await sessionBound($))) return null
    firstAsked = true
    const out = await oke($, ['hook', 'first-prompt'], { stdin: JSON.stringify({ session_id: sessionId, prompt: text }) })
    const got = out?.hookSpecificOutput?.additionalContext
    return typeof got === 'string' && got ? got : null
  } catch {
    return null  // a failing call: the prompt goes in as it is
  }
}

/** A memory size as oke.py prints it ({chars, cap}), else null. */
function memoryOf(m: any): Memory | null {
  return m && Number(m.cap) > 0 ? { chars: Number(m.chars) || 0, cap: Number(m.cap) } : null
}

/** Whether this session's record in OKe's home names a PM: read directly, so an unbound session runs no python. */
async function sessionBound($: any): Promise<boolean> {
  try {
    const path = nativePath(`${await okeBase($)}/sessions/${sessionId}.json`)
    return Boolean(JSON.parse(String(await $.fs.read(path)))?.pm)
  } catch {
    return false  // no record yet: not bound
  }
}

/** Whether OKe runs on this machine at all: without its state.json no session is an
 * OKe agent, and the many plain sessions need not run python. */
async function okeRunning($: any): Promise<boolean> {
  try {
    return await $.fs.exists(nativePath(`${await okeBase($)}/state.json`))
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
    agentName = out.agent ?? null
    jobInfo = out.job_info && typeof out.job_info === 'object' ? out.job_info : {}
    subagentCfg = out.subagents && typeof out.subagents === 'object' ? out.subagents : {}
    // the role a job PM works for: its wiki is the one its workers get. The tick may name it (`pm`); else the
    // board row (its role's) that holds its job
    const mine = pmJob(jobInfo)
    const row = Array.isArray(out.board) ? (out.board as BoardPm[]).find(r => r.jobs?.some(j => j.job === mine)) : null
    wikiName = role !== 'pm' ? null : typeof out.pm === 'string' && out.pm ? out.pm : row?.name ?? wikiName
    eventsOffset = out.events_offset
    // the watch tells the orchestrator only: a job PM's subagents are its own to watch
    if (role === 'orchestrator') noteNudges(Array.isArray(out.nudges) ? out.nudges : [])
    if (role === 'orchestrator') {
      for (const line of out.events as string[]) $.ui.toast(`OKe: ${line.replace(/^\S+ /, '')}`, { timeoutMs: 8000 })
    }
    if (out.board) {
      await update($, board, () => out.board)
      if (role === 'orchestrator') await notifyAsks($, out.board)
    }
  } finally {
    ticking = null
    finished()
  }
}

// OKe's watch (oke.py watch_nudges): the job PMs that owe an answer and are not at work, as herdr sees them (at
// a dialog, gone, idle a while), told to the orchestrator. Each nudge's key is told once, and only while the last
// tick still lists it. Why, and what to do, is the orchestrator's (its skill).
const NUDGES_KEPT = 200
const nudgeTold = new Set<string>()
let nudgesNow: Nudge[] = []  // the last tick's list

export type Nudge = { key: string, text: string, pm?: string }

/** The nudges of `list` not told yet; `told` keeps the last NUDGES_KEPT keys. */
export function newNudges(list: Array<Partial<Nudge>>, told: Set<string>): Nudge[] {
  const out: Nudge[] = []
  for (const a of list) {
    if (typeof a?.key !== 'string' || typeof a?.text !== 'string' || told.has(a.key)) continue
    told.add(a.key)
    out.push(a as Nudge)
  }
  for (const k of told) {
    if (told.size <= NUDGES_KEPT) break
    told.delete(k)
  }
  return out
}

/** A nudge as the orchestrator reads it: `PM <pm>: <what>`. */
export function nudgeLine(a: Nudge): string {
  return a.pm ? `PM ${a.pm}: ${a.text}` : a.text
}

function noteNudges(list: Array<Partial<Nudge>>) {
  nudgesNow = list.filter((a): a is Nudge => typeof a?.key === 'string' && typeof a?.text === 'string')
}

/** The last tick's nudges not told yet. */
function untold(): Nudge[] {
  return nudgesNow.filter(a => !nudgeTold.has(a.key))
}

/** After a hot reload: the role, folder and naming this session had (kept in `who`); false when none was kept.
 * A role oke recorded clears again when oke stops naming it. */
async function restoreWho($: any): Promise<boolean> {
  const was = await read($, who)
  if (!was) return false
  role = was.role
  folder = was.folder
  named = was.named
  return true
}

/** The folder this session's own files go in (usage, cost): a job PM's, or the orchestrator's home. */
function ownDir(): string | null {
  return folder ?? (role === 'orchestrator' ? home : null)
}

/** Whether the folder `dir` is there: a job PM's folder moves to the archive with its job, and one closing a
 * minute after that must not make jobs/<job>/pm again. */
async function folderThere($: any, dir: string): Promise<boolean> {
  try {
    return !!(await $.fs.exists(fwd(dir)))
  } catch {
    return false
  }
}

// what a job PM's mod tells OKe (`job subagent`, `job background`), one call at a time and in order: a spawn, an
// end and a turn's end may come together
let okeQueue: Promise<void> = Promise.resolve()

/** Run `oke <args>` after the calls queued before it; a failure is logged as OKe feedback (a held lock is
 * waited for in oke itself). Never throws. */
function okeInOrder($: any, args: string[], mine?: { stdin?: string }): Promise<void> {
  okeQueue = okeQueue.then(async () => {
    const r = await okeCall($, args, mine)
    if (!r.ok) logFeedback($, 'report', `the mod's \`${args.slice(0, 2).join(' ')}\` failed: ${r.err.slice(0, 300)}`)
  }).catch(() => {})
  return okeQueue
}

/** A job PM's one job: its tick's, else its folder's (`<home>/jobs/<job>/pm`) before the first tick. */
function myJob(): string | null {
  if (role !== 'pm') return null
  const known = pmJob(jobInfo)
  if (known) return known
  const m = /\/jobs\/([^/]+)\/pm\/?$/.exec(fwd(folder ?? ''))
  return m ? m[1]! : null
}
/** The subagent type of this session's agent `id` (an id, or the name SendMessage addresses it by), else null:
 * what its spawn said, else the engine's list, else its job's rows in OKe (kept across a reload). */
async function subagentType($: any, id: string): Promise<string | null> {
  const known = (await read($, subtypes))[id]
  if (known) return known
  try {
    const list: any[] = (await $.agent.list()) ?? []
    const found = list.find(a => a?.id === id || (a?.name && a.name === id))
    if (found?.type) {
      if (found.id === id) await keepType($, id, String(found.type))
      return String(found.type)
    }
  } catch {
    // no list here: the file below
  }
  const job = myJob()
  if (!job) return null
  const out = await oke($, ['job', 'subagents', job])
  const row = Array.isArray(out?.subagents) ? out.subagents.find((r: any) => r?.id === id) : null
  if (!row?.type) return null
  await keepType($, id, String(row.type))
  return String(row.type)
}

/** Keep `id`'s subagent type (the newest SUBTYPES_KEPT). */
async function keepType($: any, id: string, type: string): Promise<void> {
  await update($, subtypes, old => Object.fromEntries([...Object.entries(old).filter(([k]) => k !== id), [id, type]]
    .slice(-SUBTYPES_KEPT)))
}

/** A job PM's subagent started (`type` given: new, or resumed) or ended: OKe keeps its row in the job (`job
 * subagent`), with `hash`, the sha256 of the key the mod gave it. */
function noteSubagent($: any, id: string, type?: string, hash?: string, task?: string): Promise<void> {
  const job = myJob()
  if (!job) return okeQueue
  const args = ['job', 'subagent', job, id]
  if (type === undefined) args.push('--ended')
  else args.push('--type', type, ...(hash ? ['--key', hash] : []), ...(task ? ['--task', task] : []))
  return okeInOrder($, args)
}

// a job PM's subagents' own task lists, by id: what each does now goes to its row on the board
const subTodos = new Map<string, Todo[]>()
const subNow = new Map<string, string>()

/** A job PM's subagent changed its task list: its item in progress, when it changed, goes to OKe (`job subagent
 * --now`), for the board's row under it. */
function noteSubagentNow($: any, id: string, tool: string, input: any, result: any): Promise<void> | void {
  const job = myJob()
  if (!job) return
  const list = applyTask(subTodos.get(id) ?? [], tool, input, result)
  subTodos.set(id, list)
  const now = list.find(t => t.status === 'in_progress')?.content ?? ''
  if ((subNow.get(id) ?? '') === now) return
  subNow.set(id, now)
  return okeInOrder($, ['job', 'subagent', job, id, '--now', now])
}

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

const ESC_QUIET_MS = 15_000  // after an Esc in the orchestrator, no message goes in sooner
let quietUntil = 0
const FROM_OKE = '✦ OKe'  // every terminal font draws ✦ (the lifebuoy emoji before it, Unicode 14, showed blank)

/** Whether the orchestrator's own prompt is due: a line of the watch, or a queue nudge. */
function promptDue(): boolean {
  return !!(untold().length || nudges.length)
}

/** The short line the person sees for one line of the watch (`PM <pm>: <what>`). */
export function okeLine(result: string): string {
  return `${FROM_OKE} ▸ ${result.split('\n')[0]}`
}

/** The watch's lines (quiet PMs) and queue nudges as one orchestrator prompt once its turn ended: the person sees
 * one short line for each, who sent it first; the model gets the whole of it beside them. */
async function flushWaits($: any) {
  if (!promptDue() || inTurn !== false) return
  if (quietUntil && (await $.clock.now()) < quietUntil) return  // just after an Esc: the person may type
  // what the orchestrator would look up next: the queue, with each item's report
  // with its place: only the orchestrator takes the lines an OKe update queued for it (`tells`)
  const queue = untold().length ? await oke($, ['pending', '--full', ...here()]) : null
  if (inTurn !== false || !promptDue()) return
  const lines: string[] = []
  const parts: string[] = []
  // told once, here: a refused prompt's row still goes to the model with the next turn (below)
  const due = newNudges(untold(), nudgeTold).map(nudgeLine)
  if (due.length) {
    lines.push(...due.map(okeLine))
    parts.push("OKe's watch found:\n" + due.join('\n'))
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
  if (!lines.length) return
  const text = lines.join('\n')
  nudges.splice(0)
  inTurn = true
  try {
    // the whole message as a row the model reads with this prompt's turn; the person sees the short lines
    await $.session.append({ message: { type: 'user', content: [{ type: 'text',
      text: parts.join('\n\n') + '\nAct on each as the oke:orchestrator skill says.' }] } })
    if ((await $.prompt.submit({ text }))?.drop === undefined) return
  } catch {
    // below
  }
  // refused: the row already waits and goes to the model with the next turn, whoever starts it; nothing is
  // put back, so nothing reaches it twice
  inTurn = false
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
  const fresh = asked ? [...now].filter(k => !asked!.has(k)) : []
  asked = now
  for (const k of fresh) {
    const [jobName, kind] = k.split(':') as [string, string]
    const text = words.get(k) ?? PENDING[kind] ?? kind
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
  // after this turn has settled, not inside its hook (a job PM gets no prompt of OKe's, so nothing waits for it)
  $.clock.after(0, async () => {
    try {
      await $.session.compact({ instructions: compactNote(done, out.next ?? '') })
    } catch {
      // not compacted: the next boundary tries again
    }
  })
  return true
}

const USAGE_HEAD = 'time,model,input,output,cache_read,cache_write'

/** `line` added to the file at `path` (made with `head` as its first line): written only while the file is as it
 * was read, and read again when another writer came first. A job PM's subagents end their turns at the same time,
 * into one job's usage.csv: a plain read and write let one of them overwrite another's line. */
export async function appendLine($: any, path: string, head: string, line: string, tries = 5) {
  for (let i = 0; i < tries; i++) {
    let version = 0  // missing: written only while it still is
    try {
      version = (await $.fs.stat(path)).version ?? -1
    } catch {}
    const old = version === 0 ? `${head}\n` : await $.fs.read(path)
    const text = `${old}${old.endsWith('\n') ? '' : '\n'}${line}\n`
    if (version < 0) return void await $.fs.write(path, text)  // no version to write on: a plain write
    const r = await $.fs.write(path, text, { ifVersion: version })
    if (r?.isSet !== false) return
  }
}

/** One line per turn in the agent's usage.csv (the orchestrator's in the OKe home), which
 * `oke cost` adds up. Every subagent of a job PM (its workers, reviewers, research) works for its one job:
 * its turns go into that job's folder (archived with it); the PM's own turns stay in its folder. */
async function logUsage($: any, e: any) {
  const u = e.usage
  const forJob = e.agentId !== undefined && role === 'pm' ? pmJob(jobInfo) : null
  let dir = ownDir()
  // an open job only (tick): an archived job's folder is gone, and a write would make it again
  if (forJob && home && forJob in jobInfo) dir = `${home}/jobs/${forJob}`
  if (!pane || !u || !dir) return
  const path = fwd(`${dir}/usage.csv`)
  const line = [new Date().toISOString(), u.model ?? '', u.input_tokens ?? 0, u.output_tokens ?? 0,
    u.cache_read_input_tokens ?? 0, u.cache_creation_input_tokens ?? 0].join(',')
  try {
    await appendLine($, path, USAGE_HEAD, line)
  } catch {
    // a missed line only makes the totals read lower
  }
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
let tinted: string | null = null  // the theme INK was last made for

/** herdr agent status: mark, word, color (from INK: retint makes them again for a theme). */
const statusMarks = (): Record<string, [string, string, string | undefined]> => ({
  working: ['●', 'working', INK.green],
  idle: ['○', 'idle', INK.dim],
  blocked: ['!', 'blocked', INK.yellow],
  dead: ['✗', 'dead', INK.red],
  off: ['–', 'off', INK.dim],
})
const STATUS = statusMarks()

/** `oke pending` kinds, as the person reads them. */
const PENDING: Record<string, string> = {
  question: 'PM asks',
  blocked: 'PM is blocked',
  failed: 'PM reports a failure',
  rewrite: 'PM rewrites its question',
  report_done: 'read the PM report',
  answer: 'read the answer',
  unsent: 'assignment not sent',
  note: 'user note',
  handover: 'your handover choice',
  plan: 'your plan approval',
  design: 'your design approval',
  design_reply: 'read the PM reply',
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
const QUESTIONS = ['question', 'blocked', 'failed', 'handover', 'plan', 'design']


const HEREDOC_DENY = "OKe refused this command: a heredoc with an unquoted delimiter (<<EOF) runs what its text holds " +
  "in backticks or $( ) as commands, so the text changes, and Claude Code may stop to ask the user about it. " +
  "Send the same command again with the delimiter quoted (<<'EOF'); nothing else changes."
const OKE_HEREDOC_DENY = "OKe refused this command: its text goes in a heredoc with an unquoted delimiter (<<EOF), where " +
  "the shell changes it ($50 and $NAME are replaced, backticks and $( ) run as commands, \\ escapes are read). " +
  "Send the same command again with the delimiter quoted (<<'EOF'); nothing else changes."
const OKE_QUOTED_DENY = "OKe refused this command: the shell changes text in double quotes (backticks and $( ) run as " +
  "commands, $5 is replaced). Put the text in single quotes instead ('...', a ' in it written '\\''), or, for a " +
  "command that reads `--text -` (`job note`: `--stdin`), on stdin after a quoted heredoc (<<'EOF')."
const OKE_PS_DENY = "OKe refused this command: PowerShell changes text in @\"...\"@ and in double quotes ($name and $( ) " +
  "are replaced, backticks are escapes). Put the text in single quotes instead ('...', a ' in it doubled ''), or, " +
  "for a command that reads `--text -` (`job note`: `--stdin`), pipe it from a single-quoted here-string: @' on its " +
  "own line, the text, '@ at the start of a line, then `| & <the same oke command>`."

/** A bash command's heredocs (their bodies, and whether the delimiter was quoted) and its other lines. */
function heredocsOf(command: string): { bodies: { quoted: boolean, text: string }[], rest: string } {
  const lines = command.split('\n')
  const bodies: { quoted: boolean, text: string }[] = []
  const rest: string[] = []
  for (let i = 0; i < lines.length; i++) {
    rest.push(lines[i])
    // a shift in arithmetic, $((1<<2)) or ((x << y)), is no heredoc: its `<<` sits inside an unclosed `((`
    const inMath = (at: number) => {
      const before = lines[i].slice(0, at)
      return (before.match(/\(\(/g) ?? []).length > (before.match(/\)\)/g) ?? []).length
    }
    const ops = [...lines[i].matchAll(/(?<!<)<<(?!<)(-?)[ \t]*([A-Za-z_'"\\][^\s;&|<>()]*)/g)]
      .filter(m => !inMath(m.index!))
    if (!ops.length) continue
    // a line's heredocs take the lines after it, one body after the other
    let j = i + 1
    for (const m of ops) {
      const delim = m[2].replace(/['"\\]/g, '')
      const body: string[] = []
      while (j < lines.length && (m[1] ? lines[j].replace(/^\t+/, '') : lines[j]).replace(/\r$/, '') !== delim) body.push(lines[j++])
      j++
      bodies.push({ quoted: /['"\\]/.test(m[2]), text: body.join('\n') })
    }
    i = j - 1
  }
  return { bodies, rest: rest.join('\n') }
}

/** The refusal for a bash command with a heredoc whose delimiter is unquoted and whose text holds a backtick or
 * `$(`, else null. The shell runs those as commands (markdown's code spans become commands), and a text the
 * shell reads differently than Claude Code parsed it stops the session at a permission question that bypass
 * mode does not skip. A quoted delimiter (<<'EOF', <<"EOF", <<\EOF) keeps the text as it is. `oke`: the
 * command runs OKe, whose text is never meant for the shell: any `$`, backtick or backslash in it is refused. */
export function heredocDenied(command: string, oke = false): string | null {
  for (const b of heredocsOf(command).bodies) {
    if (b.quoted) continue
    if (oke && /[`$\\]/.test(b.text)) return OKE_HEREDOC_DENY
    if (/`|\$\(/.test(b.text)) return HEREDOC_DENY
  }
  return null
}

/** The text of each double-quoted string in bash `s` (outside single quotes and comments), escapes kept. */
function bashDoubleQuoted(s: string): string[] {
  const out: string[] = []
  for (let i = 0; i < s.length; i++) {
    const c = s[i]
    if (c === '\\') i++
    else if (c === "'") { const j = s.indexOf("'", i + 1); i = j < 0 ? s.length : j }
    else if (c === '#' && (i === 0 || /\s/.test(s[i - 1]))) { const j = s.indexOf('\n', i); i = j < 0 ? s.length : j }
    else if (c === '"') {
      let j = i + 1
      while (j < s.length && s[j] !== '"') j += s[j] === '\\' ? 2 : 1
      out.push(s.slice(i + 1, j))
      i = j
    }
  }
  return out
}

/** PowerShell `s`: the bodies of its @"..."@ here-strings, and the text of its other double-quoted strings. */
function psStrings(s: string): { expanding: string[], quoted: string[] } {
  const expanding: string[] = []
  const rest: string[] = []
  const lines = s.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const open = /@(["'])\s*\r?$/.exec(lines[i])
    rest.push(open ? lines[i].slice(0, open.index) : lines[i])
    if (!open) continue
    const body: string[] = []
    let j = i + 1
    while (j < lines.length && !lines[j].startsWith(open[1] + '@')) body.push(lines[j++])
    if (open[1] === '"') expanding.push(body.join('\n'))
    if (j < lines.length) rest.push(lines[j].slice(2))
    i = j
  }
  const quoted: string[] = []
  const r = rest.join('\n')
  for (let i = 0; i < r.length; i++) {
    const c = r[i]
    if (c === '`') i++
    else if (c === "'") { let j = i + 1; while (j < r.length && !(r[j] === "'" && r[j + 1] !== "'")) j += r[j] === "'" ? 2 : 1; i = j }
    else if (c === '#' && (i === 0 || /\s/.test(r[i - 1]))) { const j = r.indexOf('\n', i); i = j < 0 ? r.length : j }
    else if (c === '"') {
      let j = i + 1
      while (j < r.length && !(r[j] === '"' && r[j + 1] !== '"')) j += r[j] === '`' || r[j] === '"' ? 2 : 1
      quoted.push(r.slice(i + 1, j))
      i = j
    }
  }
  return { expanding, quoted }
}

/** The refusal for a shell command whose text the shell would change before it reaches OKe (or, for any
 * command, a heredoc that would stop the session at Claude Code's question: heredocDenied), else null. */
export function textDenied(tool: string, command: string, bin?: string): string | null {
  const oke = runsOke(command, bin)
  if (tool === 'Bash' || tool === 'Monitor') {
    const heredoc = heredocDenied(command, oke)
    if (heredoc || !oke) return heredoc
    // a code span, $( ) or $5 in a double-quoted argument: escaped ones (\`, \$) are kept as they are
    const bad = bashDoubleQuoted(heredocsOf(command).rest).some(t => /`|\$\(|\$\d/.test(t.replace(/\\[\s\S]/g, '')))
    return bad ? OKE_QUOTED_DENY : null
  }
  if (tool === 'PowerShell' && oke) {
    const { expanding, quoted } = psStrings(command)
    if (expanding.some(t => /[`$]/.test(t))) return OKE_PS_DENY
    // `" is the escaped quote: only another backtick is a code span's
    if (quoted.some(t => /`(?!")|\$\(|\$\d/.test(t))) return OKE_PS_DENY
  }
  return null
}

/** The refusal for an Edit or Write of OKe's state file (or its lock) in a team session, else null. */
export function stateDenied(tool: string, input: any, dir: string | null): string | null {
  if (!dir || !EDIT_TOOLS.includes(tool)) return null
  const [file, base] = editTarget(input, dir)
  const state = base + '/state.json'
  return file === state || file === state + '.lock'
    ? "OKe's state file is OKe's; use the `oke` command." : null
}


/** The role and folder a job PM's settings set (OKE_ROLE, OKE_FOLDER: team.agent_env), else null. */
export function envRole(role: string | undefined, dir: string | undefined): { role: string, folder: string } | null {
  return role === 'pm' && dir ? { role, folder: fwd(dir) } : null
}

/** This session works as `said`: known before the tick has it, it stays until spawn has recorded the agent. */
async function nameRole($: any, said: { role: string, folder: string }) {
  role = said.role
  folder = said.folder
  named = true
  await update($, who, () => ({ role: said.role, folder: said.folder, named: true }))
}

/** The role and folder an OKe first prompt names, else null: the mod knows
 * them from the first turn on, before `oke spawn` has recorded the agent. A job PM's folder is its job's
 * `jobs/<job>/pm`, where its assignment is. */
export function promptRole(text: string): { role: string, folder: string } | null {
  // a path may hold spaces (a user folder): it starts as a path does and ends at assignment.md (a job PM's
  // first prompt names its role's standing assignment first, with no path: "...standing assignment are in")
  const m = /oke:(pm) skill\b[\s\S]*?assignment (?:file )?(?:is )?((?:[A-Za-z]:[\\/]|[\\/~])[^\n]*?assignment\.md)/.exec(text)
  return m ? { role: m[1]!, folder: m[2]!.replace(/[\\/][^\\/]*$/, '') } : null
}

function nodes(tree: BoardPm[]): BoardNode[] {
  const out: BoardNode[] = []
  for (const repo of tree) {
    for (const job of repo.jobs) out.push(...job.agents)
  }
  return out
}

function elapsed(ms: number): string {
  const m = Math.floor(ms / 60_000)
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h${m % 60}m`
}

/** The lines of one `## <title>` section of a board.md, an empty marker (none, -) dropped. */
function section(board: string, title: string, max: number): string[] {
  const lines = board.split(/\r?\n/).map(l => l.trim())
  const at = lines.findIndex(l => l.startsWith('##') && l.slice(2).replace(/\(.*$/, '').trim() === title)
  if (at < 0) return []
  const end = lines.findIndex((l, i) => i > at && l.startsWith('## '))
  return lines.slice(at + 1, end < 0 ? undefined : end)
    .map(l => l.replace(/^(?:[-*+]\s+|\d+[.)]\s+)/, ''))
    .filter(l => l && !/^(none|-)$/i.test(l))
    .slice(0, max)
}

/** A job's note's mark on its card, by kind (oke.py's job_notes: kind, text, by); its color is the board's. */
const NOTE_MARKS: Record<string, string> = { decide: '?', blocked: '✗', check: '!', decided: '✓' }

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

/** `parts` in their order, the least needed (highest `drop`, the last of those first) dropped until they fit
 * `width` cells joined by `sep`. */
function dropToFit<T extends Part>(parts: T[], width: number | undefined, sep: string): T[] {
  let kept = parts
  const len = (list: T[]) => cellWidth(list.map(p => p.text).join(sep))
  while (width && kept.length > 1 && len(kept) > width) {
    const worst = Math.max(...kept.map(p => p.drop))
    const at = kept.map(p => p.drop).lastIndexOf(worst)
    kept = kept.filter((_, i) => i !== at)
  }
  return kept
}

/** The parts in their order, the least needed dropped until the line fits `width`. */
function fit(parts: Part[], width: number | undefined): string {
  return dropToFit(parts, width, SEP).map(p => p.text).join(SEP)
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
  waits?: number, working?: number, jobs?: number,
}
type Bit = Part & { color?: string }

/** The status line's icons per config `icons`: emoji; nerd, a Nerd Font's Font Awesome glyphs (the same code points in
 * every Nerd Font version); plain, characters any font has. */
export const ICONS: Record<string, Record<string, string>> = {
  emoji: { oke: '🎼', who: '👤', waits: '🙋', ctx: '💬', mem: '🧠', today: '✨', working: '🏃', jobs: '📦', cost: '💲' },
  nerd: {
    oke: '\uf001', who: '\uf007', waits: '\uf0f3', ctx: '\uf075', mem: '\uf1c0', today: '\uf005', working: '\uf013',
    jobs: '\uf1b2', cost: '\uf155',
  },
  plain: { oke: '♪', who: '@', waits: '?', ctx: 'ctx', mem: 'mem', today: '+', working: '>', jobs: '#', cost: '$' },
}

/** A percentage's color: green while there is room, yellow when it gets full, red near the top. */
const level = (p: number) => (p < 60 ? INK.green : p < 85 ? INK.yellow : INK.red)

/** The row's parts, in emoji and numbers; a higher `drop` goes first when the row is too narrow. */
export function statusBits(b: StatusBits, set: string = icons): Bit[] {
  const mem = b.memory ? Math.round(100 * b.memory.chars / b.memory.cap) : null
  const I = ICONS[set] ?? ICONS.emoji!
  const bits: (Bit | null)[] = [
    { text: b.orchestrator ? `${I.oke} OKe` : `${I.who} ${b.who}`, drop: 0, color: INK.lavender },
    b.waits ? { text: `${I.waits} ${b.waits}`, drop: 1, color: INK.yellow } : null,
    b.ctx !== undefined ? { text: `${I.ctx} ${b.ctx}%`, drop: 2, color: level(b.ctx) } : null,
    mem !== null ? { text: `${I.mem} ${mem}%`, drop: 3, color: level(mem) } : null,
    b.today ? { text: `${I.today} ${b.today}`, drop: 4, color: INK.magenta } : null,
    b.working ? { text: `${I.working} ${b.working}`, drop: 5, color: INK.cyan } : null,
    b.jobs ? { text: `${I.jobs} ${b.jobs}`, drop: 5, color: INK.cyan } : null,
    b.cost ? { text: `${I.cost}${set === 'nerd' ? ' ' : ''}${b.cost.toFixed(2)}`, drop: 7, color: INK.dim } : null,
  ]
  return bits.filter((p): p is Bit => p !== null)
}

const ROW_SEP = '  '

/** The row as the status line draws it: the parts that fit `width`, each in its color (SGR). */
export function statusRow(bits: Bit[], width?: number): string {
  const kept = dropToFit(bits, width, ROW_SEP)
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

/** A job someone works on now: its job PM runs, or a subagent of it does. Not while it waits on the user. */
export function jobActive(j: BoardJob): boolean {
  if (!isOpen(j) || (j.pending && QUESTIONS.includes(j.pending))) return false
  return (j.subagents ?? 0) > 0 || j.agents.some(n => n.status === 'working')
}

/** The widest progress bar, in columns: every job's bar is this wide, its steps share it. */
/** The board's own calm palette, the mockup's, whatever the theme: one accent, the rest by brightness. */
const BOARD: Ink = {
  pink: '#c3b4ff', lavender: '#c3b4ff', cyan: '#c3b4ff', green: '#86c99a', yellow: '#e3b968',
  red: '#ef8a8a', magenta: '#d79be8', white: '#d4d1dc', dim: '#6c6979', ink: '#15141b',
}
const BAR_MAX = 58  // six steps of nine columns: `handover` and a gap fit, as in the mockup's 60 columns
/** The board's own width: a role row and its underline, a job's row and its bar under it. */
const BOARD_MAX = BAR_MAX + 2
/** The column the state of a job's PM, worker and reviewer starts at. */
const CREW_PAD = 10
/** What a job waits on the person for, as its tag reads: the thing to do, not the queue's word. */
const ASK_WORDS: Record<string, string> = {
  design: 'approve the design', plan: 'approve the plan', handover: 'choose the handover',
  question: 'answer the PM', blocked: 'PM is blocked', failed: 'PM reports a failure',
}
/** `a` hex color mixed toward `b` by `t` (0..1). */
const hexMix = (a: string, b: string, t: number) =>
  `#${mix(parseInt(a.slice(1), 16), parseInt(b.slice(1), 16), t).toString(16).padStart(6, '0')}`
/** The board's quietest ink: a future step, the rule under a role. */
const faint = () => hexMix(BOARD.dim, BOARD.ink, 0.45)

/** The short tag on a job's first row, right: what waits on the person, what they put off, or the step and how
 * long it runs. */
export function jobTag(job: BoardJob, asking: boolean, hurt: boolean): [string, string] {
  if (hurt) return ['✗ stuck', BOARD.red]
  if (asking) return [`● ${job.pending === 'blocked' && job.oke_rule ? pendingWords(job) : ASK_WORDS[job.pending as string] ?? pendingWords(job)}`, BOARD.yellow]
  // put off by the user: its bar says so (a dull yellow step), the row needs no word
  if (job.later) return ['', BOARD.dim]
  if (job.phase === 'done') return ['✓ done', BOARD.green]
  if (job.phase === 'failed') return ['✗ stopped', BOARD.red]
  const step = job.steps[job.at] ?? job.phase
  return [job.since ? `${step} · ${elapsed(Date.now() - job.since * 1000)}` : step, BOARD.lavender]
}

/** A job's steps as one bar `width` columns wide: each step's name over its cell. Done steps green, the one it is
 * on yellow when it waits on the person (dashed when they put it off) or cyan while it runs, the rest thin. */
export function stepCells(job: BoardJob, asking: boolean, width: number): { name: string, bar: string, color: string, barColor: string, bold: boolean }[] {
  const n = Math.max(1, job.steps.length)
  const cell = Math.max(2, Math.floor(width / n))
  const done = job.phase === 'done' && !job.later && job.handover !== 'waiting'
  return job.steps.map((name, i) => {
    const past = i < job.at || (done && i === job.at)
    const here = i === job.at && !past
    const color = past ? BOARD.green : !here ? faint() : asking || job.handover === 'waiting' || job.later ? BOARD.yellow : BOARD.lavender
    // a step put off: its bar in a dull yellow, its name still yellow
    const bar = here && job.later ? hexMix(BOARD.yellow, BOARD.ink, 0.55) : color
    // a short bar with soft ends, as the mockup's rounded ones: ╺━━━╸
    const line = cell >= 4 ? `╺${'━'.repeat(cell - 3)}╸` : '━'.repeat(Math.max(1, cell - 1))
    // its name centred over its bar (the cell less the gap after the bar); one too long starts at the cell
    const left = Math.max(0, Math.floor((cell - 1 - name.length) / 2))
    return { name: (' '.repeat(left) + name).padEnd(cell), bar: `${line} `, color, barColor: bar, bold: here }
  })
}

/** The names over a bar of `cells`: every step's when each fits its cell, else (a narrow pane) only the name of
 * the step it is on, from its own cell on: a name cut to two letters reads as nothing. */
export function stepLabels(cells: { name: string, bold: boolean }[], at: number): { text: string, bold: boolean }[] {
  const cell = cells[0]?.name.length ?? 0
  if (cells.every(c => c.name.trim().length < cell)) return cells.map(c => ({ text: c.name, bold: c.bold }))
  at = Math.max(0, Math.min(at, cells.length - 1))
  const room = cell * cells.length - at * cell
  return [{ text: ' '.repeat(at * cell), bold: false }, { text: (cells[at]?.name.trim() ?? '').slice(0, room), bold: !!cells[at]?.bold }]
}

function stepBar(Text: any, job: BoardJob, asking: boolean, width: number) {
  const cells = stepCells(job, asking, width)
  const here = cells[job.at]?.color ?? BOARD.dim
  return [
    // all the names: the one it is on in its color; only that one (a narrow pane): in its color too
    <Text>{stepLabels(cells, job.at).map((l, i, all) => {
      // a past step's name dim, the one it is on in its color, the ones to come faint
      const k = all.length === cells.length ? i : job.at
      const color = l.bold || (all.length === 2 && i === 1) ? here : k < job.at ? BOARD.dim : faint()
      return <Text color={color} bold={l.bold}>{l.text}</Text>
    })}</Text>,
    <Text>{cells.map(c => <Text color={c.barColor}>{c.bar}</Text>)}</Text>,
  ]
}

/** A job's worker and reviewer subagents as rows: [who, mark, what it does, color, its task, what it does now].
 * A reviewer to come shows waiting while the work runs. */
export function crewRows(job: BoardJob): [string, string, string, string, string, string][] {
  const crew = job.crew ?? []
  const count: Record<string, number> = {}
  const rows: [string, string, string, string, string, string][] = crew.map(c => {
    count[c.role] = (count[c.role] ?? 0) + 1
    const who = count[c.role]! > 1 ? `${c.role} ${count[c.role]}` : c.role
    if (!c.running) return [who, '✓', 'done', BOARD.green, c.task ?? '', '']
    const since = c.started ? ` · ${elapsed(Date.now() - c.started * 1000)}` : ''
    return [who, '●', `${c.role === 'reviewer' ? 'reviewing' : 'working'}${since}`, BOARD.green, c.task ?? '', c.now ?? '']
  })
  const working = crew.some(c => c.role === 'worker' && c.running)
  if (working && !crew.some(c => c.role === 'reviewer') && job.steps.includes('review')) {
    rows.push(['reviewer', '○', 'waiting for worker', BOARD.dim, '', ''])
  }
  return rows
}

/** More open jobs than this fold under one row the person clicks open. */
const FOLD_AT = 3

/** The org chart under the status line: a repo with its PM, then one row per open job
 * with its step, its cost and its agents. A PM sees its own repo, so no repo row. */
function orgRows(role: string, tree: BoardPm[]): { repo?: BoardPm; job?: BoardJob; last: boolean }[] {
  const rows: { repo?: BoardPm; job?: BoardJob; last: boolean }[] = []
  for (const repo of tree) {
    const jobs = repo.jobs.filter(isOpen)
    if (role === 'orchestrator' && jobs.length) rows.push({ repo, last: false })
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
const ROLES = ['orchestrator', 'pm']  // the sessions that draw a band (workers and reviewers are subagents)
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
  disco: { orchestrator: disco('c'), pm: disco('e') },
  slime: {
    orchestrator: hopper(SLIME, { s: 's', l: 'l' }, 's'),
    pm: hopper(SLIME, { s: 'b', l: 'B' }, 'b'),
  },
  mushroom: {
    orchestrator: hopper(SHROOM, { o: 'P' }, 't'),
    pm: hopper(SHROOM, { o: 'b' }, 't'),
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
  Object.assign(STATUS, statusMarks())
}

/** A PM's color on the board: its place among the board's PMs picks a coat. */
function pmInk(tree: BoardPm[], name: string): string {
  const inks = pmInks(theme)
  const at = Math.max(0, tree.findIndex(r => r.name === name))
  return inks[at % inks.length]!
}

// a palette's '.' is the band's background: empty pixels take it, and so does the text beside them
PAL.disco = { ...PALETTE, '.': 0x1e1433 }
/** The band's background as a Box color, or undefined for the terminal's own. */
export function bgOf(name: string | null): string | undefined {
  const bg = paletteOf(name)['.']
  return bg === undefined ? undefined : `#${bg.toString(16).padStart(6, '0')}`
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
  const open = jobs.filter(isOpen)
  if (open.some(j => j.agents.some(n => n.status === 'dead'))) return 'stop'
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
  const open = tree.flatMap(r => r.jobs.filter(isOpen))
  const handovers = tree.flatMap(r => r.jobs).filter(j => j.handover === 'waiting').length
  return {
    who: 'OKe', orchestrator: true, ctx: at(ctx),
    waits: open.filter(j => j.pending && QUESTIONS.includes(j.pending)).length + handovers,
    working: open.filter(j => jobActive(j)).length,
    cost: me.cost,
  }
}

async function openBoard($: any) {
  // the board's own dark ground: its neon colors read the same on a light terminal
  // wide enough for a card's name, step and go on one row (seen live: the default share was 23 columns)
  return $.ui.open({ id: PANE, title: 'OKe board', backgroundColor: BOARD.ink, columns: BOARD_MAX + 4 })
}

/** Tell OKe the background work a job PM's turn ended with (`e`: Stop's input), or none (`e` null: a turn started,
 * failed or was interrupted). An empty list is told too: OKe keeps no list from a session before a reload. */
function noteBackground($: any, e: any): void {
  const job = myJob()
  if (!job) return
  const tasks = (Array.isArray(e?.background_tasks) ? e.background_tasks : [])
    .map((t: any) => ({ type: String(t?.type ?? ''), description: String(t?.description ?? '').slice(0, 200) }))
  // a scheduled wake-up (ScheduleWakeup, /loop) starts its next turn as well
  const crons = Array.isArray(e?.session_crons) ? e.session_crons.length : 0
  void okeInOrder($, tasks.length || crons
    ? ['job', 'background', job] : ['job', 'background', job, '--none'], { stdin: JSON.stringify({ tasks, crons }) })
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    // herdr pane, else this Claude session (a bg session)
    // the process env has no session id (seen live): ask the session itself
    sessionId = await $.session.id()
    pane = (await $.env.get('HERDR_PANE_ID')) || `session:${sessionId}`
    if (!pane) return r
    if (role === null) {
      // a hot reload cleared the module state: the guards hold again before the tick answers
      if (await restoreWho($)) {
        // the agent was at work before the reload: an idle one never ends a turn again, so its nudges
        // would wait for good (seen live: a PM reloaded at a turn's end got no job for an hour). A
        // turn still running takes a submitted prompt after it ends.
        if (inTurn === null) inTurn = false
      } else {
        // a job PM OKe started: its settings say so (team.agent_env), before spawn has recorded the agent
        const said = envRole(await $.env.get('OKE_ROLE'), await $.env.get('OKE_FOLDER'))
        if (said) await nameRole($, said)
      }
    }
    await tick($)
    if (role === 'orchestrator') void flushWaits($)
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
      return tick($).then(() => flushWaits($))
    })
    // a plain session's learned line: now, and after each turn (in turn.complete)
    await refreshLearned($)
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
      // a guard's refusal: logged as OKe feedback (`what` says who was refused what), `denied` to the model
      const refuse = (what: string, denied: string) => {
        logFeedback($, 'deny', what, agentName ?? undefined)
        return { deny: denied }
      }
      if (aliases.length) {
        const fix: Record<string, string> = {}
        // the file guards (stateDenied, reviewFilesDenied) compare these with OKe's home as OKe names it. A
        // command, or a search tool's `path`, is compared by no guard since d9dfb50 and 7e47edc: it runs as written
        for (const k of ['file_path', 'notebook_path']) {
          if (typeof e[k] === 'string' && canonPaths(e[k], aliases) !== e[k]) fix[k] = canonPaths(e[k], aliases)
        }
        if (Object.keys(fix).length) e = { ...e, ...fix }
      }
      // only such a command looks for a python: the look runs one at first
      if (SHELL_TOOLS.includes(e.tool) && python3Oke(String(e.command ?? ''))) {
        const command = withPython(String(e.command), await findPython($))
        if (command !== e.command) e = { ...e, command }
      }
      if (role === null) {
        // a reload cleared the module state and a team agent's call came before session.start restored its
        // role: ask the kept role first. Only a session with none kept is unguarded.
        await restoreWho($)
      }
      const sub = loopId(e)
      if (e.tool === 'Agent') {
        const type = String(e.subagent_type ?? '')
        let denied = spawnDenied(role, jobInfo, type, String(e.prompt ?? ''))
        // the PM may have run `job review` (a new round) or got its job a moment ago: what oke.py says now
        if (denied && role === 'pm') {
          await tick($, true)
          denied = spawnDenied(role, jobInfo, type, String(e.prompt ?? ''))
        }
        if (denied) {
          return refuse(`${type} refused to ${role ?? 'a session'}: ${denied}`, denied)
        }
      }
      if (role && SHELL_TOOLS.includes(e.tool) && typeof e.command === 'string') {
        // a verdict is the round's reviewer's and a work report a worker's: who runs it is the loop's type, and
        // oke.py checks the `--by` the mod adds against its job's rows (`job subagent`)
        const caller = sub ? await subagentType($, String(sub)) : null
        const bin = okeBin($)
        const key = sub ? (await read($, keys))[String(sub)] : undefined
        const guard = reportGuard(e.command, caller, sub ? String(sub) : undefined, bin, key)
        const denied = guard && 'deny' in guard ? guard.deny : null
        if (guard && 'command' in guard) {
          e = { ...e, command: guard.command }
          // its row (and key's hash) goes to OKe at its spawn: there before oke.py checks the `--by`
          await rowReady.get(String(sub))
        }
        if (denied) {
          return refuse(`${e.tool} refused to ${role}${sub ? ' subagent' : ''}: ${denied}`, denied)
        }
      }
      if (role && SHELL_TOOLS.includes(e.tool) && typeof e.command === 'string') {
        const denied = textDenied(e.tool, e.command, okeBin($))
        if (denied) {
          return refuse(`${e.tool} refused to ${role}${sub ? ' subagent' : ''}: text the shell would change`, denied)
        }
      }
      if (role === 'pm' && e.tool === 'SendMessage' && typeof e.to === 'string' && e.to) {
        const denied = sendDenied(e.to, await subagentType($, e.to))
        if (denied) {
          return refuse(`SendMessage refused to ${role}: ${denied}`, denied)
        }
      }
      if (role === 'pm') {
        const denied = reviewFilesDenied(e.tool, e, home)
        if (denied) {
          return refuse(`${e.tool} refused to ${role}: ${denied}`, denied)
        }
      }
      if (role) {
        const denied = stateDenied(e.tool, e, home)
        if (denied) {
          return refuse(`${e.tool} refused to ${role}: ${denied}`, denied)
        }
      }
      if (role === 'pm' && e.tool === 'Agent' && !sub) {
        // a worker's and a reviewer's model and effort are the user's (config), whatever the PM passed
        e = withSubagentSettings(e, subagentCfg)
        // as a session's assignment does, its prompt carries what the wikis hold now (frozen for it)
        const wiki = wikiName ?? agentName
        if (wiki && wantsSnapshot(e)) {
          const snap = await oke($, ['wiki', 'snapshot', '--wiki', wiki])
          const py = await findPython($)
          const cmd = py ? `"${py}" "${okeScript($)}"` : ''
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
      if (role === null && e.tool === 'Bash' && runsOke(String(e.command ?? ''), okeBin($))) void tick($)
      const tool: string = e.tool
      // a subagent's tasks are its own: only the agent's main loop fills its board; a job PM's subagent's item in
      // progress goes to its row on the OKe board
      if (sub && role === 'pm' && TASK_TOOLS.includes(tool) && ran.deny === undefined && !ran.isError) {
        await noteSubagentNow($, String(sub), tool, e, ran.result)
      }
      if (!pane || !TASK_TOOLS.includes(tool) || sub || ran.deny !== undefined || ran.isError) return ran
      const list = await update($, todos, old => applyTask(old, tool, e, ran.result))
      if (folder) {
        try {
          if (await folderThere($, folder)) await $.fs.write(fwd(`${folder}/todos.json`), JSON.stringify(list))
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
      const { Box, Text, Button, Raster } = $.ui.resolve(e) as any
      const open = await read($, learnedOpen)
      // a notice (a new PM, the session's first fact, the daily cap) gets the theme's character, waving, for as
      // long as the line says it: a moment, then the band is one quiet line again
      bandId = got.notice ? e.requestId : null
      if (got.notice) mood = 'wave'
      const line = (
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
      if (!got.notice) return line
      return (
        <Box flexDirection="row">
          <Raster key="conductor" columns={W} rows={4} cells={frameCells('wave', frame)} />
          <Box flexDirection="column" marginLeft={1} justifyContent="center">{line}</Box>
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
      return <Text color={color} dimColor={n.status === 'idle'}>{` PM${mark}`}</Text>
    })
    const org = orgRows(role, tree)
    const jobCount = org.filter(r => r.job).length
    const folded = jobCount > FOLD_AT && !unfolded
    // folded, the roles stay
    const chart = org.filter(r => !folded || r.repo).map(r => {
      if (r.repo) return <Text wrap="truncate-end" bold color={pmInk(tree, r.repo.name)}>{r.repo.name}</Text>
      const job = r.job as BoardJob
      const cost = job.agents.reduce((sum, n) => sum + (n.cost ?? 0), 0)
      return (
        <Text wrap="truncate-end">
          <Text dimColor>{role === 'orchestrator' ? (r.last ? '└ ' : '├ ') : '• '}</Text>
          {job.job}
          <Text color={job.pending ? 'yellow' : 'cyan'}>{` ${job.pending ? 'waiting' : job.step}`}</Text>
          {job.pending === 'note' && job.note ? <Text dimColor>{` user note ${hhmm(job.note)}`}</Text> : ''}
          {cost ? <Text dimColor>{` ${usd(cost)}`}</Text> : ''}
          {agentDots(job)}
          {job.subagents ? <Text color="cyan">{` +${job.subagents}`}</Text> : ''}
        </Text>
      )
    })
    // as the status line counts them: a job PM's subagents too, a job that waits on the user not
    const working = org.filter(r => r.job && jobActive(r.job)).length
    const toggle = jobCount > FOLD_AT
      ? [<Button key="jobs" plain onPress={() => void update($, bandOpen, v => !v)}>
          <Text dimColor>{`${unfolded ? '▾' : '▸'} ${jobCount} jobs · ${working} working`}</Text>
        </Button>]
      : []
    const [word, color] = words[mood]
    return (
      <Box flexDirection="row" backgroundColor={bgOf(theme)}>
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

  // a job PM's subagent (a worker, a reviewer, research): a row in its job in OKe (`job subagent`), which the board
  // counts; a resumed one (a SendMessage follow-up) runs again
  on('agent.spawn', async ($, e: any, next) => {
    const type = e.fork ? 'fork' : String(e.subagentType ?? '')
    const r: any = await next(e)
    const id = r?.agentId ? String(r.agentId) : e.resume?.agentId ? String(e.resume.agentId) : null
    // a resume (a SendMessage follow-up) names no type: the one it was spawned as stays
    // set before anything here awaits: the subagent may run a command at once
    let rowIn = () => {}
    if (id && role === 'pm' && r?.deny === undefined) rowReady.set(id, new Promise<void>(res => (rowIn = res)))
    try {
      if (id && r?.deny === undefined && !e.resume) await keepType($, id, type || 'general-purpose')
      if (id && role === 'pm' && r?.deny === undefined) {
        // a worker or a reviewer gets its key; a resumed one keeps its own, or gets one when it has none here
        let hash: string | undefined
        const kind = e.resume ? await subagentType($, id) : type
        if (e.resume && kind) await keepType($, id, kind)  // its place among the newest kept
        if (kind === WORKER || kind === REVIEWER) {
          let key = e.resume ? (await read($, keys))[id] : undefined
          if (!key) {
            const made = crypto.randomUUID()
            await update($, keys, old => ({ ...old, [id]: made }))
            key = made
          }
          hash = await sha256(key)
        }
        await noteSubagent($, id, e.resume ? (kind ?? type) || 'general-purpose' : type || 'general-purpose', hash,
          e.resume ? undefined : String(e.description ?? '').trim() || undefined)
      }
    } finally {
      rowIn()
    }
    return r
  })

  // a job PM's turn ended: the background work it still has running (shells, subagents, monitors), as Claude Code
  // lists it, goes to OKe (`job background`). OKe's watch reads it: a PM idle while its own background work
  // runs is waiting on purpose (that work's end starts its next turn), not stuck
  on('classic.Stop', async ($, e: any, next) => {
    noteBackground($, e)
    return next(e)
  })
  // a turn that ended another way (an API error, an interrupt) leaves no list, nor does one that starts: an old
  // one says nothing
  on('classic.StopFailure', async ($, e: any, next) => {
    noteBackground($, null)
    return next(e)
  })
  on('classic.Interrupt', async ($, e: any, next) => {
    noteBackground($, null)
    return next(e)
  })
  on('classic.UserPromptSubmit', async ($, e: any, next) => {
    noteBackground($, null)
    return next(e)
  })

  // a subagent's run ended (done, failed or stopped): its row says so
  on('agent.report', async ($, e: any, next) => {
    if (role === 'pm' && e.agentId) {
      await noteSubagent($, String(e.agentId))
      // its key goes with its run: a follow-up (SendMessage) gets a new one
      if ((await read($, keys))[String(e.agentId)]) {
        await update($, keys, old => Object.fromEntries(Object.entries(old).filter(([k]) => k !== String(e.agentId))))
      }
    }
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    inTurn = true
    quietUntil = 0  // the person typed after their Esc: the next turn's end delivers as usual
    // a new PM's first turn can run before spawn records it: its guardrails hold from the first tool call
    // its first prompt names it too: a background session in a folder not trusted yet gets no settings env
    const said = role === null ? promptRole(String((e as any).text ?? '')) : null
    if (said) await nameRole($, said)
    // a plain session: what its PM learned elsewhere goes in beside the prompt (the mod, not a hook, so a
    // prompt with no news starts no Python)
    const found = await firstRecall($, String((e as any).text ?? ''))
    const news = await learnedNews($)
    const extra = [found, news].filter((t): t is string => Boolean(t))
    if (extra.length) return next({ ...e, context: [...((e as any).context ?? []), ...extra] } as any)
    return next(e)
  })

  // binding a session to its PM, and reading OKe's own files, asks the person nothing
  on('tool.check', { tool: 'Bash' }, async ($, e: any, next) => {
    const command = String(e.input?.command ?? '')
    return ownOkeCommand(command, okeScript($))
      ? { decision: 'allow', reason: 'OKe binds the session to its PM or reads its own files' }
      : next(e)
  })

  on('turn.complete', async ($, e: any, next) => {
    if (e.agentId === undefined) void refreshLearned($)
    // a subagent's turn ends with its own turn.complete: compaction is the main loop's
    if (e.agentId !== undefined) {
      await logUsage($, e)  // subagents' turns too: they are part of the agent's cost
      return next(e)
    }
    await logUsage($, e)
    const r = await next(e)
    if (!pane) {
      inTurn = false
      return r
    }
    const costDir = ownDir()
    if (costDir) {
      // the job's cost on the PM's and the orchestrator's status line, and `oke cost`'s dollars
      const self = await selfUsage($)
      if (self.cost !== undefined) {
        try {
          if (await folderThere($, costDir)) await $.fs.write(fwd(`${costDir}/usage.json`), JSON.stringify({ usd: self.cost }))
        } catch {
          // the job's cost just lags
        }
      }
    }
    {
      // a compaction about to run goes first; its nudges go in when it is done
      const compacting = e.reason !== 'aborted' && e.reason !== 'error' && await compactAtBoundary($)
      if (e.reason === 'aborted' && role === 'orchestrator') {
        // the person stepped in (Esc) and may type next: OKe's nudges go in once the prompt box has
        // stayed empty for a while (a tick looks again), never right away
        inTurn = false
        quietUntil = (await $.clock.now()) + ESC_QUIET_MS
        $.clock.after(ESC_QUIET_MS, () => void flushWaits($))
      } else if (e.reason === 'aborted') {
        inTurn = false  // the person stepped in (Esc): a nudge still goes in, beside their draft
      } else if (e.reason === 'error') {
        inTurn = false  // an API error: no compaction, no prompt of OKe's into a turn that just failed
      } else if (!compacting) {
        inTurn = false
        // after this turn has settled
        $.clock.after(0, () => (role === 'orchestrator' ? void checkPending($).then(() => flushWaits($))
          : role === 'pm' ? void tick($, true) : undefined))
      }
    }
    return r
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e) as any
    boardShown = true  // drawn, so open: also after a reload cleared the flag
    retint(theme)
    const tree = await read($, board)
    const open = await read($, expanded)
    const shut = await read($, folded)
    // the orchestrator's own task list stays off the board: its chat shows it, and it asks nothing of the person
    if (tree.length === 0) {
      return <Text color={BOARD.dim}>No OKe work yet.</Text>
    }
    // the progress bar's width: the same for every job, whatever its number of steps
    const columns = e.props.bodyColumns || BOARD_MAX
    // one column of air inside the pane's frame, on each side
    const width = Math.max(7, Math.min(BOARD_MAX, columns - 2))
    const barWidth = width - 2
    // a pane too narrow for a job's name, size and tag on one row puts the tag on a row of its own
    const narrow = (job: BoardJob, tag: string) =>
      job.job.length + (job.size ? job.size.length + 2 : 0) + cellWidth(tag) + 2 > width

    // a label chip on its own color, then the line: scanned by color, read in plain text
    const chip = (label: string, color: string) => <Text backgroundColor={color} color={BOARD.ink} bold>{` ${label} `}</Text>

    // a job's notes, as oke.py's job_notes read them from its PM's board.md and its subagents' reports
    const noteRows = (notes: [string, string, string][]) => notes.map(([kind, text]) => {
      const mark = NOTE_MARKS[kind] ?? '!'
      const noteColor = /decide/.test(kind) ? BOARD.yellow : /block/.test(kind) ? BOARD.red : BOARD.magenta
      return <Text wrap="wrap">{chip(`${mark} ${kind}`, noteColor)}<Text color={BOARD.white}>{` ${text}`}</Text></Text>
    })

    const toggle = (agent: string) =>
      void update($, expanded, list => (list.includes(agent) ? list.filter(a => a !== agent) : [...list, agent]))
    // a role's section folds or opens from its own row
    const fold = (name: string) =>
      void update($, folded, list => (list.includes(name) ? list.filter(n => n !== name) : [...list, name]))
    // the X of a finished job's card: it leaves the board, its archive stays
    const dismiss = async (job: string) => {
      if (!(await oke($, ['job', 'dismiss', job]))) return $.ui.status(`OKe: could not clear job ${job}`)
      await update($, board, t => t.map(r => ({ ...r, jobs: r.jobs.filter(j => !(j.job === job && j.archived)) })))
    }
    // a job's auto (no design or plan approval, no questions) on or off from its card, as `job auto` does
    const toggleAuto = async (job: string, want: boolean) => {
      const out = await oke($, want ? ['job', 'auto', job] : ['job', 'auto', job, '--off'])
      if (!out) return $.ui.status(`OKe: could not turn auto ${want ? 'on' : 'off'} for job ${job}`)
      await update($, board, t => t.map(r => ({ ...r, jobs: r.jobs.map(j => (j.job === job ? { ...j, auto: want } : j)) })))
      $.ui.toast(`OKe: job ${job} ${want ? 'runs without asking' : 'asks again'}${out.note ? ` (${out.note})` : ''}`)
    }
    // herdr focuses the pane; a background session can only be attached by the user
    const focus = async (agent: string) => {
      const out = await oke($, ['attach', agent])
      if (out?.hint) $.ui.toast(`OKe: ${out.hint}`)
    }

    // A job's PM: its state, then what it does (its todo in progress) and how that goes (board.md's Now)
    const agentBlock = (n: BoardNode, name: string) => {
      const [mark, word] = STATUS[n.status] ?? (n.status === 'done' ? ['✓', 'done'] : ['·', n.status])
      const color = { '●': BOARD.green, '✓': BOARD.green, '!': BOARD.yellow, '✗': BOARD.red }[mark] ?? BOARD.dim
      const doing = (n.todos ?? []).find(t => t.status === 'in_progress')?.content
      const now = section(n.board, 'Now', 1)[0]
      return (
        <Box flexDirection="column">
          <Text><Text color={BOARD.white}>{name.padEnd(CREW_PAD)}</Text><Text color={color}>{`${mark} ${word}`}</Text></Text>
          {doing ? <Text wrap="truncate-end">{' '.repeat(CREW_PAD + 2)}<Text color={BOARD.lavender}>›</Text><Text color={BOARD.white}>{` ${doing}`}</Text></Text> : ''}
          {now ? <Text color={BOARD.dim} italic wrap="truncate-end">{`${' '.repeat(doing ? CREW_PAD + 4 : CREW_PAD + 2)}${now}`}</Text> : ''}
        </Box>
      )
    }

    const cards = []
    const allJobs = tree.flatMap(repo => repo.jobs)
    // only what the person decides: the orchestrator handles the other queue items itself
    const asks = (j: BoardJob) => !!j.pending && QUESTIONS.includes(j.pending)
    // the jobs not over for the person: open, waiting for their handover choice, or put off by them
    const live = allJobs.filter(j => isOpen(j) || j.handover === 'waiting' || !!j.later)
    const waitingNow = live.filter(asks).length
    cards.push(
      <Text wrap="truncate-end">
        <Text bold color={BOARD.white}>OKe</Text>
        <Text color={BOARD.dim}>{`   ${live.length} job${live.length === 1 ? '' : 's'}`}</Text>
        {waitingNow ? <Text color={BOARD.yellow}>{` · ${waitingNow} waiting on you`}</Text> : ''}
      </Text>,
    )
    const finished: any[] = []
    for (const repo of tree) {
      const running = repo.jobs.filter(j => isOpen(j) || j.handover === 'waiting' || !!j.later)
      // what waits on the person first, then the rest
      const jobs = [...running.filter(asks), ...running.filter(j => !asks(j))]
      const isShut = shut.includes(repo.name)
      const busy = running.filter(j => jobActive(j)).length
      // a finished job: one quiet row at the bottom of the board, with its X
      for (const job of repo.jobs.filter(j => !running.includes(j) && j.phase === 'done')) {
        finished.push(
          <Box flexDirection="row" width={width}>
            <Text color={faint()} wrap="truncate-end">{`✓ ${job.job}  done`}</Text>
            {job.archived ? [<Text> </Text>, <Button key={`clear-job:${job.job}`} label="✕" onPress={() => void dismiss(job.job)} />] : ''}
          </Box>,
        )
      }
      if (!jobs.length) continue
      cards.push(
        <Box flexDirection="column" marginTop={1} width={width}>
          <Box flexDirection="row" justifyContent="space-between">
            <Button key={`fold-${repo.name}`} plain onPress={() => fold(repo.name)}>
              <Text bold color={BOARD.white}>{`${isShut ? '▸ ' : ''}${repo.name}`}</Text>
            </Button>
            <Text color={BOARD.dim} wrap="truncate-end">{`${jobs.length} job${jobs.length === 1 ? '' : 's'} · ${busy} working`}</Text>
          </Box>
          <Text color={faint()}>{'─'.repeat(width)}</Text>
        </Box>,
      )
      if (isShut) continue
      for (const job of jobs) {
        const key = `job:${job.job}`
        const notesKey = `notes:${job.job}`
        const isOpenJob = open.includes(key)
        const done = job.phase === 'done'
        const hurt = !done && job.agents.some(n => n.status === 'dead')
        const [tag, tagColor] = jobTag(job, asks(job), hurt)
        const notes = job.notes ?? []
        const tight = narrow(job, tag)
        cards.push(
          <Box flexDirection="column" marginTop={1} width={width}>
            <Box flexDirection={tight ? 'column' : 'row'} justifyContent="space-between">
              <Box flexDirection="row" flexShrink={1}>
                <Text bold color={BOARD.white} wrap="truncate-end">{job.job}</Text>
                {job.size && !tight ? <Text color={BOARD.dim}>{`  ${job.size}`}</Text> : ''}
              </Box>
              <Text color={tagColor} bold={asks(job)} wrap="truncate-end">{tag}</Text>
            </Box>
            <Box flexDirection="column" paddingLeft={2}>
              {stepBar(Text, job, asks(job), barWidth)}
              {/* right under the bar, no frame: a terminal cell cannot hold a line that hugs a word, and a box of
                  ╭─╮ rows takes three rows of the board for one word */}
              <Box flexDirection="row">
                <Button key={`open-${key}`} plain onPress={() => toggle(key)}>
                  <Text color={BOARD.white}>{isOpenJob ? '▾ Hide Status' : '▸ Show Status'}</Text>
                </Button>
              </Box>
              {isOpenJob
                ? <Box flexDirection="column" marginTop={1}>
                    {job.agents.map(n => agentBlock(n, 'PM'))}
                    {crewRows(job).flatMap(([who, mark, word, color, task, now]) => [
                      <Text>
                        <Text color={BOARD.white}>{who.padEnd(CREW_PAD)}</Text>
                        <Text color={color}>{mark}</Text>
                        <Text color={mark === '●' ? BOARD.white : BOARD.dim}>{` ${word}`}</Text>
                      </Text>,
                      // what it was given, then (while it runs) what it does now: its history, one row each
                      task ? <Text wrap="truncate-end">{' '.repeat(CREW_PAD + 2)}<Text color={BOARD.lavender}>›</Text>
                        <Text color={mark === '●' ? BOARD.white : BOARD.dim}>{` ${task}`}</Text></Text> : '',
                      now ? <Text color={BOARD.dim} italic wrap="truncate-end">{`${' '.repeat(CREW_PAD + 4)}${now}`}</Text> : '',
                    ])}
                    {notes.length
                      ? <Button key={`open-${notesKey}`} plain onPress={() => toggle(notesKey)}>
                          <Text color={BOARD.dim}>{`${open.includes(notesKey) ? '▾' : '▸'} notes ${notes.length}`}</Text>
                        </Button>
                      : ''}
                    {notes.length && open.includes(notesKey) ? noteRows(notes) : []}
                    <Box flexDirection="row">
                      {/* to the session that works the job: its job PM, named after it */}
                      {!job.archived ? <Button key={`go-${key}`} label="go" onPress={() => void focus(job.job)} /> : ''}
                      {/* auto or not, and the switch */}
                      {!done ? <Button key={`auto-${key}`} label={job.auto ? 'auto' : 'ask'}
                        onPress={() => void toggleAuto(job.job, !job.auto)} /> : ''}
                    </Box>
                  </Box>
                : ''}
            </Box>
          </Box>,
        )
      }
    }
    if (finished.length) cards.push(<Box flexDirection="column" marginTop={1}>{finished}</Box>)
    return <Box flexDirection="column" paddingX={1}>{cards}</Box>
  })
}
