// OKe mod: a thin shell around bin/oke.py. It ticks the watcher every 10 s
// (orchestrator and job PMs only), tells the orchestrator once its turn ended what the
// PMs it watches cannot say themselves (the watch's nudges), keeps a job PM's worker and
// reviewer subagents to their job, and draws the /oke:board pane. All decisions live in
// oke.py, where they are tested against a fake herdr.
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
let activeAt = 0  // when this session last wrote its heartbeat (touchActive)
let agentName: string | null = null
// false once the main loop's turn ended, true from the next prompt; null after a reload
// (unknown: nothing is put in until the next turn ends)
let inTurn: boolean | null = null
// a job PM's one open job (tick): where it works, its phase, the review round `job review` last opened and the
// reviewer's prompt it printed for that round
export type JobInfo = { cwd: string | null, phase: string, review_round?: number | null, reviewer_prompt?: string | null }
let jobInfo: Record<string, JobInfo> = {}
// the role whose wiki a job PM's worker subagents get (the tick's `pm`, else the board row that holds its job)
let wikiName: string | null = null

/** A job PM's one job: the one key of its job_info; null for anyone else, or a PM whose job is closed. */
export function pmJob(info: Record<string, JobInfo>): string | null {
  const jobs = Object.keys(info ?? {})
  return jobs.length === 1 ? jobs[0]! : null
}

const WORKER = 'oke:worker'
const REVIEWER = 'oke:reviewer'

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
// the shell tools whose `command` the report guards read
const SHELL_TOOLS = ['Bash', 'PowerShell', 'Monitor']
// the Agent tool, and its older name: a spawn guard missed under either is no guard
const AGENT_TOOLS = ['Agent', 'Task']

/** `command` as the report guards read it: quotes, backslashes and carets gone (`"job" ver"dict"`, `job\ verdict`
 * and cmd's `ver^dict` all read `job verdict`), brackets, commas and shell operators as blanks, blanks collapsed,
 * lower case. A model that takes a shortcut writes the plain words; one that hides them meant to. */
export function normCommand(command: string): string {
  return String(command ?? '').replace(/['"`\\^]/g, '').replace(/[,;()[\]{}|&+<>=]/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase()
}

/** Whether `command` runs the oke CLI: `oke.py`, the `$OKE` / `%OKE%` / `$env:OKE` variable, or the plugin's
 * bin folder `bin`. Never the bare letters "oke", which "invoke", "token" and "broken" hold. */
export function runsOke(command: string, bin?: string): boolean {
  const c = fwd(String(command ?? '')).toLowerCase()
  return /oke\.py\b/.test(c) || /\$\{?oke\b|%oke%|\$env:oke\b/.test(c) || (!!bin && c.includes(fwd(bin).toLowerCase()))
}

export type ReportGuard = { deny: string } | { command: string } | null

/** What the mod does with a shell command `command` run by loop `id` (undefined: the session's own loop) of
 * subagent type `caller` (null: the session's own loop, or a subagent OKe cannot tell): null when it gives no
 * `job verdict` / `job worked`; else `{ deny }`, or for the one subagent type whose own report it is, `{ command }`
 * with ` --by <id>` put after the words, which oke.py checks against the job PM's subagents.json. So a PM cannot
 * give the verdict on its own job's change, nor write a worker's report, and a forgery would have to be meant. */
export function reportGuard(command: string, caller: string | null, id: string | undefined, bin?: string): ReportGuard {
  const text = String(command ?? '')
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
  return { command: `${text.slice(0, at)} --by ${id}${text.slice(at)}` }
}

// a language's inline code (`python -c`, `node -e`, `pwsh -Command`): what it runs is in the command itself
const INLINE_CODE = /\b(?:python[\d.]*|py|node|deno|perl|ruby|bash|sh|zsh|pwsh|powershell)(?:\.exe)?\b[^|;&]*?\s-(?:c|e|command|encodedcommand)\b/i
// a script file a command runs
const SCRIPT_FILE = /(?:^|[\s'"=(&;|])((?:[A-Za-z]:)?[^\s'"&;|()<>]*\.(?:sh|ps1|py|bat|cmd))(?=$|[\s'"&;|)<>])/gi
const REPORT_WORD = /\b(?:verdict|worked)\b/

/** The code each inline-code flag in `command` runs: a quoted argument whole (it may span lines), else the rest
 * of its line. Only that: a report a PM writes with a heredoc in the same command, which says `verdict: pass`,
 * is no code (seen live: `cat > report.md <<EOF ... EOF` then `python3 -c 1` to find python, refused). */
export function inlineCode(command: string): string[] {
  const out: string[] = []
  const re = new RegExp(INLINE_CODE.source, 'gi')
  let m: RegExpExecArray | null
  while ((m = re.exec(command))) {
    const rest = command.slice(m.index + m[0].length).replace(/^[ \t]+/, '')
    const q = rest[0]
    if (q === '"' || q === "'") {
      // a double-quoted argument may hold escaped quotes (`\"`, PowerShell's `` `" ``): skip them
      let end = 1
      while (end < rest.length && rest[end] !== q) end += q === '"' && (rest[end] === '\\' || rest[end] === '`') ? 2 : 1
      const code = rest.slice(0, end + 1)
      // code held in a variable (`"$C"`) is not in the command: read the whole command then
      out.push(q === '"' && /\$/.test(code) ? command : code)
    } else {
      out.push(rest.split(/\r?\n/)[0]!)
    }
  }
  return out
}

/** The refusal for a job PM's shell command that runs inline code mentioning a verdict or a work report (the
 * words, after normCommand), else null: code that runs `job verdict` is no shortcut a model takes by mistake. */
export function inlineDenied(command: string): string | null {
  return inlineCode(String(command ?? '')).some(code => REPORT_WORD.test(normCommand(code)))
    ? 'OKe: inline code that mentions a verdict or a work report is refused to a job PM: `job verdict` is its reviewer\'s and `job worked` its workers\'.'
    : null
}

/** The script files a shell command runs (`.sh`, `.ps1`, `.py`, `.bat`, `.cmd`), but OKe's own (under `bin`). */
export function scriptPaths(command: string, bin?: string): string[] {
  const own = bin ? fwd(bin).toLowerCase() : null
  return [...String(command ?? '').matchAll(SCRIPT_FILE)].map(m => m[1]!)
    .filter(p => !(own && fwd(p).toLowerCase().startsWith(own)))
}

/** Whether a script's text mentions a verdict or a work report (after normCommand). */
export function scriptMentions(text: string): boolean {
  return REPORT_WORD.test(normCommand(text))
}

/** The refusal for an Edit or Write of a review round's files (`jobs/<job>/<job>-rv/`, OKe's and the reviewer's)
 * in a job PM's session, else null: what the reviewer reads is what `job review` wrote, unsteered. */
export function reviewFilesDenied(tool: string, input: any, home: string | null): string | null {
  if (!home || !['Edit', 'Write', 'MultiEdit', 'NotebookEdit'].includes(tool)) return null
  const win = /^[a-z]:/i.test(home)
  const norm = (p: string) => (win ? nativePath(p).toLowerCase() : nativePath(p))
  const file = norm(String(input?.file_path ?? input?.notebook_path ?? ''))
  const jobs = norm(home).replace(/\/+$/, '') + '/jobs/'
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

/** The OKe commands a session may run with no permission prompt: binding itself to a PM (`be`, which basic
 * mode asks of every session) and commands that only read OKe's own files. Changing memory (`forget`,
 * `undo`, `learn pause`) still goes through the person's permission mode. */
const OWN_COMMANDS = /^(?:be|learned|why|learn\s+status|pm\s+list|wiki\s+read)(?:\s|$)/

function unquote(s: string): string {
  return /^(["']).*\1$/.test(s) ? s.slice(1, -1) : s
}

/** Whether `command` is `<python> <this plugin's oke.py> <one of OWN_COMMANDS>`, and nothing else: no shell
 * operator, substitution or redirection, so no other command rides along. `script`: okeScript's path. */
export function ownOkeCommand(command: string, script: string): boolean {
  const c = command.trim()
  if (/[;&|`$<>(){}\n\r]/.test(c)) return false
  const m = c.match(/^("[^"]+"|'[^']+'|\S+)\s+("[^"]+"|'[^']+'|\S+)\s+(.+)$/)
  if (!m) return false
  const exe = fwd(unquote(m[1]!)).split('/').pop()!.toLowerCase()
  if (!/^python(?:3(?:\.\d+)?)?(?:\.exe)?$/.test(exe)) return false
  const same = (a: string, b: string) => /^[a-z]:\//i.test(b) ? a.toLowerCase() === b.toLowerCase() : a === b
  return same(fwd(unquote(m[2]!)), fwd(script)) && OWN_COMMANDS.test(m[3]!)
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
    // every folder in the names the guards compare (the tool call's paths are rewritten to them):
    // oke.py resolves some through their links (seen live: a PM refused its own job folder)
    if (folder) folder = canonPaths(folder, aliases)
    jobInfo = out.job_info && typeof out.job_info === 'object' ? out.job_info : {}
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

// OKe's watch, by time (oke.py quiet_nudges): the job PMs that owe an answer and did nothing for a while, told to
// the orchestrator (a job PM's subagents are its own to watch). Each
// nudge's key changes after 1, 2, 4, 8, ... quiet periods and with any activity: told once, and only while the
// last tick still lists it. Why, and what to do, is the one told's (its skill).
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

/** This job PM did something: its heartbeat in its folder, which OKe's watch reads. Its subagents' tool calls
 * count too: they work for it. Tool calls only: a session that fails on every request calls none. */
async function touchActive($: any) {
  const dir = role === 'pm' ? folder : null
  if (!dir) return
  const now = Date.now()
  if (now - activeAt < ACTIVE_EVERY_MS) return
  activeAt = now
  try {
    if (!(await folderThere($, dir))) return
    await $.fs.write(fwd(`${dir}/active`), String(Math.floor(now / 1000)))
  } catch {
    activeAt = 0  // the next tool call tries again
  }
}
const ACTIVE_EVERY_MS = 30_000

/** One row of a job PM's subagents.json: a subagent it started, and when it ended (null while it runs). The
 * board counts the running ones on the job's card. */
export type SubagentRow = { id: string, type: string, started: number, ended: number | null }
const SUBAGENTS_KEPT_S = 86_400  // an ended subagent stays a day: the file stays small

/** subagents.json's rows after subagent `id` started (`type` given: a new row, or a resumed one running again) or
 * ended (`type` undefined); rows that ended over a day before `now` (epoch seconds) dropped. */
export function subagentRows(old: unknown, id: string, type: string | undefined, now: number): SubagentRow[] {
  const rows = (Array.isArray(old) ? old : []).filter((r: any) => r && typeof r.id === 'string') as SubagentRow[]
  const at = rows.findIndex(r => r.id === id)
  let out = rows
  if (type !== undefined) {
    out = at < 0 ? [...rows, { id, type, started: now, ended: null }]
      : rows.map((r, i) => (i === at ? { ...r, ended: null } : r))
  } else if (at >= 0 && rows[at]!.ended == null) {
    out = rows.map((r, i) => (i === at ? { ...r, ended: now } : r))
  }
  return out.filter(r => r.ended == null || now - r.ended < SUBAGENTS_KEPT_S)
}

let subagentsWrite: Promise<void> = Promise.resolve()
// this session's subagents by id: the type each was spawned as (agent.spawn), for the guards on their own reports
const subTypes = new Map<string, string>()

/** The subagent type of this session's agent `id` (an id, or the name SendMessage addresses it by), else null:
 * what its spawn said, else the engine's list, else the job PM's subagents.json (kept across a reload). */
async function subagentType($: any, id: string): Promise<string | null> {
  const known = subTypes.get(id)
  if (known) return known
  try {
    const list: any[] = (await $.agent.list()) ?? []
    const found = list.find(a => a?.id === id || (a?.name && a.name === id))
    if (found?.type) {
      if (found.id === id) subTypes.set(id, String(found.type))
      return String(found.type)
    }
  } catch {
    // no list here: the file below
  }
  if (role !== 'pm' || !folder) return null
  try {
    const rows = JSON.parse(String(await $.fs.read(fwd(`${folder}/subagents.json`))))
    const row = Array.isArray(rows) ? rows.find((r: any) => r?.id === id) : null
    return row?.type ? String(row.type) : null
  } catch {
    return null
  }
}

/** A job PM's subagent started (`type` given) or ended: written into its folder's subagents.json, one write at a
 * time (a spawn and an end may come together). Never throws: a missed row only shows a wrong count a while. */
function noteSubagent($: any, id: string, type?: string): Promise<void> {
  const dir = role === 'pm' ? folder : null
  if (!dir) return subagentsWrite
  subagentsWrite = subagentsWrite.then(async () => {
    if (!(await folderThere($, dir))) return
    const path = fwd(`${dir}/subagents.json`)
    let old: unknown = []
    try {
      old = JSON.parse(String(await $.fs.read(path)))
    } catch {
      old = []  // none yet
    }
    await $.fs.write(path, JSON.stringify(subagentRows(old, id, type, Math.floor(Date.now() / 1000))))
  }).catch(() => {})
  return subagentsWrite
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
    // MIGRATION job-pms (delete once the user confirms the move at work): shown once, here or in `status`
    const tells = ((queue.tells ?? []) as unknown[]).filter(t => typeof t === 'string')
    if (tells.length) {
      parts.push('Send each line once, as a `tell` of `job give` is sent (an OKe update moved these jobs to job PMs of their own):\n'
        + tells.join('\n'))
    }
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
/** The frame's label for the user's own words (none before intake: the job's name is not theirs). */
export const SAID = 'You said: '

/** "N questions for you" from the board's jobs. */
export function todoLine(jobs: { pending: string | null, phase: string, handover?: string | null }[]): string {
  // a done job waiting for its handover choice waits on the person too
  const open = jobs.filter(j => j.phase !== 'done' && j.phase !== 'failed' || j.handover === 'waiting')
  const k = open.filter(j => j.pending && QUESTIONS.includes(j.pending)).length
  return `${k} question${k === 1 ? '' : 's'} for you`
}


/** The refusal for an Edit or Write of OKe's state file (or its lock) in a team session, else null. */
export function stateDenied(tool: string, input: any, dir: string | null): string | null {
  if (!dir || !['Edit', 'Write', 'NotebookEdit'].includes(tool)) return null
  const win = /^[a-z]:/i.test(dir)
  const norm = (p: string) => (win ? nativePath(p).toLowerCase() : nativePath(p))
  const file = norm(String(input.file_path ?? input.notebook_path ?? ''))
  const state = norm(dir).replace(/\/+$/, '') + '/state.json'
  return file === state || file === state + '.lock'
    ? "OKe's state file is OKe's; use the `oke` command." : null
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

const STEPS = ['plan', 'work', 'review', 'done']
const PHASE_STEP: Record<string, number> = {
  intake: 0, planning: 0, working: 1, reviewing: 2, done: 3,
}

/** The step a job is on. */
function step(job: BoardJob): number {
  return PHASE_STEP[job.phase] ?? 0
}

/** A job's node as the board names it: its job PM (named after the job) is `PM`; another agent of the job
 * goes by what its name adds to the job's (`calc-sub-w1`: `w1`). */
export function nodeName(n: BoardNode, job: string): string {
  if (n.agent === job) return 'PM'
  return n.agent.startsWith(`${job}-`) ? n.agent.slice(job.length + 1) : n.agent
}

/** A job's own PM: its node named after the job (an older board: none). */
export function jobPm(j: BoardJob): BoardNode | null {
  return j.agents.find(n => n.agent === j.job) ?? j.agents.find(n => n.role === 'pm') ?? null
}

/** A job PM's running subagents, as the board counts them (`job.subagents`): `2 subagents`, or '' for none. */
export function subagentsLine(j: BoardJob): string {
  const k = Math.max(0, Math.floor(Number(j.subagents) || 0))
  return k ? `${k} subagent${k === 1 ? '' : 's'}` : ''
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
const todoMarks = (): Record<string, [string, string | undefined]> => ({
  completed: ['✓', INK.green],
  in_progress: ['▸', INK.pink],
  pending: ['○', INK.white],
})
const TODO = todoMarks()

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

/** board.md sections shown under an agent's todos: title, mark, label, color. Decisions (made already) asks
 * nothing of the person: it shows only in the opened board.md. */
const noteMarks = (): [string, string, string, string][] => [
  ['Decision needed', '?', 'decide', INK.yellow],
  ['Blocked', '✗', 'blocked', INK.red],
  ['To check', '!', 'check', INK.magenta],
]
const NOTES = noteMarks()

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
  waits?: number, working?: number, jobs?: number, pms?: { name: string, on: boolean }[],
}
type Bit = Part & { color?: string }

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

/** A job someone works on now: its job PM runs, or a subagent of it does, or (an older board) its role's PM runs
 * while the job is in its hands (intake, planning). Not while it waits on the user. */
export function jobActive(j: BoardJob, pm: BoardNode | null): boolean {
  if (!isOpen(j) || (j.pending && QUESTIONS.includes(j.pending))) return false
  if (j.subagent || (j.subagents ?? 0) > 0 || j.agents.some(n => n.status === 'working')) return true
  return pm?.status === 'working' && ['intake', 'planning'].includes(j.phase)
}

/** A role's section that works now: one of its jobs' PMs or subagents does. */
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
  Object.assign(STATUS, statusMarks())
  Object.assign(TODO, todoMarks())
  NOTES.splice(0, NOTES.length, ...noteMarks())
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
      void touchActive($)  // a subagent's call too: the agent is at work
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
        await restoreWho($)
      }
      const sub = loopId(e)
      if (AGENT_TOOLS.includes(e.tool)) {
        const type = String(e.subagent_type ?? '')
        let denied = spawnDenied(role, jobInfo, type, String(e.prompt ?? ''))
        // the PM may have run `job review` (a new round) or got its job a moment ago: what oke.py says now
        if (denied && role === 'pm') {
          await tick($, true)
          denied = spawnDenied(role, jobInfo, type, String(e.prompt ?? ''))
        }
        if (denied) {
          logFeedback($, 'deny', `${type} refused to ${role ?? 'a session'}: ${denied}`, agentName ?? undefined)
          return { deny: denied }
        }
      }
      if (role && SHELL_TOOLS.includes(e.tool) && typeof e.command === 'string') {
        // a verdict is the round's reviewer's and a work report a worker's: who runs it is the loop's type, and
        // oke.py checks the `--by` the mod adds against the job PM's subagents.json
        const caller = sub ? await subagentType($, String(sub)) : null
        const bin = okeBin($)
        const guard = reportGuard(e.command, caller, sub ? String(sub) : undefined, bin)
        let denied = guard && 'deny' in guard ? guard.deny : null
        if (guard && 'command' in guard) {
          if (role === 'pm') await noteSubagent($, String(sub), caller!)  // its row, for oke.py to find
          e = { ...e, command: guard.command }
        } else if (!denied && role === 'pm' && caller !== WORKER && caller !== REVIEWER) {
          // a job PM (or a subagent of its own that is no worker or reviewer) running code that gives one
          denied = inlineDenied(e.command)
          for (const path of denied ? [] : scriptPaths(e.command, bin)) {
            let text = ''
            try {
              text = String(await $.fs.read(fwd(path)))
            } catch {
              continue  // not a file it can read: oke.py's own check stands
            }
            if (scriptMentions(text)) {
              denied = `OKe: ${path} mentions a verdict or a work report: a job PM runs no script that gives one (\`job verdict\` is its reviewer's, \`job worked\` its workers').`
              break
            }
          }
        }
        if (denied) {
          logFeedback($, 'deny', `${e.tool} refused to ${role}${sub ? ' subagent' : ''}: ${denied}`, agentName ?? undefined)
          return { deny: denied }
        }
      }
      if (role === 'pm' && e.tool === 'SendMessage' && typeof e.to === 'string' && e.to) {
        const denied = sendDenied(e.to, await subagentType($, e.to))
        if (denied) {
          logFeedback($, 'deny', `SendMessage refused to ${role}: ${denied}`, agentName ?? undefined)
          return { deny: denied }
        }
      }
      if (role === 'pm') {
        const denied = reviewFilesDenied(e.tool, e, home)
        if (denied) {
          logFeedback($, 'deny', `${e.tool} refused to ${role}: ${denied}`, agentName ?? undefined)
          return { deny: denied }
        }
      }
      if (role) {
        const denied = stateDenied(e.tool, e, home)
        if (denied) {
          logFeedback($, 'deny', `${e.tool} refused to ${role}: ${denied}`, agentName ?? undefined)
          return { deny: denied }
        }
      }
      if (role === 'pm' && AGENT_TOOLS.includes(e.tool) && !sub) {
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
      if (AGENT_TOOLS.includes(e.tool) && ran?.deny === undefined) {
        // a spawn whose agent.spawn answered no id (a background start): its result names it, and the type the
        // spawn was made as (kept by the call's id) goes with it, so its reviewer's verdict gets through
        const aid = ran?.result?.agentId ? String(ran.result.agentId) : null
        const type = subTypes.get(`tool:${e.tool_use_id}`)
        if (aid && type && !subTypes.has(aid)) {
          subTypes.set(aid, type)
          if (role === 'pm') await noteSubagent($, aid, type)
        }
      }
      // a popup the user dismissed: it did ask, so the end of the turn nudges nothing it was about
      if (role === 'orchestrator' && pane && e.tool === 'AskUserQuestion' && !sub) popupDismissed = !answered(ran)
      // /oke:team in a session older than a minute: an unknown pane ticks only every 60 s,
      // so look right after its oke call instead of leaving the band dark for up to a minute
      if (role === null && e.tool === 'Bash' && String(e.command ?? '').includes('oke.py')) void tick($)
      const tool: string = e.tool
      // a subagent's tasks are its own: only the agent's main loop fills its board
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
      return <Text color={color} dimColor={n.status === 'idle'}>{` ${nodeName(n, job.job)}${mark}`}</Text>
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
          {job.subagents ? <Text color="cyan">{` +${job.subagents}`}</Text> : ''}
        </Text>
      )
    })
    // a job PM's subagents work without a pane of their own
    const working = org.filter(r => r.job && (r.job.subagent || (r.job.subagents ?? 0) > 0
      || r.job.agents.some(n => n.status === 'working'))).length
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

  // a job PM's subagent (a worker, a reviewer, research): a row in its folder's subagents.json, which the board
  // counts; a resumed one (a SendMessage follow-up) runs again
  on('agent.spawn', async ($, e: any, next) => {
    // a spawn of the mod's own may come with the Agent tool's field name
    const type = e.fork ? 'fork' : String(e.subagentType ?? e.subagent_type ?? '')
    const r: any = await next(e)
    const id = r?.agentId ? String(r.agentId) : e.resume?.agentId ? String(e.resume.agentId) : null
    // a resume (a SendMessage follow-up) names no type: the one it was spawned as stays. Kept by the Agent
    // call's id too: a start that answers no id here names it in the call's result (tool.call maps it)
    if (r?.deny === undefined && !e.resume && e.tool_use_id) subTypes.set(`tool:${e.tool_use_id}`, type || 'general-purpose')
    if (id && r?.deny === undefined && !e.resume) subTypes.set(id, type || 'general-purpose')
    if (id && role === 'pm' && r?.deny === undefined) await noteSubagent($, id, type || 'general-purpose')
    return r
  })

  // a subagent's run ended (done, failed or stopped): its row says so
  on('agent.report', async ($, e: any, next) => {
    if (role === 'pm' && e.agentId) await noteSubagent($, String(e.agentId))
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    inTurn = true
    quietUntil = 0  // the person typed after their Esc: the next turn's end delivers as usual
    // a new PM's first turn can run before spawn records it: its guardrails hold from the first tool call
    const said = role === null ? promptRole(String((e as any).text ?? '')) : null
    if (said) {
      role = said.role
      folder = said.folder
      named = true
      await update($, who, () => ({ role: said.role, folder: said.folder, named: true }))
    }
    // a plain session: what its PM learned elsewhere goes in beside the prompt (the mod, not a hook, so a
    // prompt with no news starts no Python)
    const news = await learnedNews($)
    if (news) return next({ ...e, context: [...((e as any).context ?? []), news] } as any)
    return next(e)
  })

  // binding a session to its PM, and reading OKe's own files, asks the person nothing
  on('tool.check', { tool: 'Bash' }, async ($, e: any, next) => {
    const command = String(e.input?.command ?? '')
    return command.includes('oke.py') && ownOkeCommand(command, okeScript($))
      ? { decision: 'allow', reason: 'OKe binds the session to its PM or reads its own files' }
      : next(e)
  })

  on('turn.complete', async ($, e: any, next) => {
    if (e.agentId === undefined) void refreshLearned($)
    // a subagent's turn ends with its own turn.complete: compaction is the main loop's
    if (e.agentId !== undefined) {
      await logUsage($, e)  // subagents' turns too: they are part of the agent's cost
      if (role === 'pm') await noteSubagent($, String(e.agentId))  // its last turn: it ended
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

    // One row per agent, the row itself toggles it open: a second row of buttons per
    // agent doubled the height, and buttons beside text squeezed it away (seen live).
    const agentBlock = (n: BoardNode, name: string) => {
      const t = times[n.agent]
      const [mark, word, color] = STATUS[n.status] ?? ['·', n.status, INK.dim]
      const extra = n.report ? [`report ${n.report}`] : []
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

    // the org chart on top: the orchestrator, each role, each role's open jobs. A job's node is its job PM and goes
    // to it; the pointer on any node of a role lights that role's whole branch (one hover scope per role)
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
          // a role has no session of its own: its mark says whether any of its jobs works now
          const [mark] = STATUS[repo.pm?.status ?? (pmActive(repo) ? 'working' : 'idle')] ?? ['·']
          // a role's node folds or opens its section below (an older board's role PM: goes to it)
          const goRole = () => void (repo.pm ? focus(repo.pm.agent)
            : update($, folded, list => (list.includes(repo.name) ? list.filter(n => n !== repo.name) : [...list, repo.name])))
          // open jobs, and done ones still waiting for (or delivering) the user's handover choice
          const live = repo.jobs.filter(j => isOpen(j) || (!!j.handover && !j.archived))
          return (
            <Box flexDirection="row" flexWrap="wrap">
              <Text color={INK.dim}>{i === tree.length - 1 ? ' └' : ' ├'}</Text>
              {orgNode(`pm-${repo.name}`, `${mark} ${repo.name}`, own, goRole, scope)}
              {live.length ? <Text color={INK.dim}>─</Text> : ''}
              {live.map(j => {
                // its job PM's status (dead: dimmed), and how many subagents it runs now
                const jpm = jobPm(j)
                const [jmark] = jpm ? STATUS[jpm.status] ?? ['·'] : ['']
                const subs = j.subagents ? ` +${j.subagents}` : ''
                const color = j.handover === 'waiting' ? INK.yellow : jpm?.status === 'dead' ? INK.dim : INK.white
                return orgNode(`job-${j.job}`,
                  `${j.handover === 'waiting' || j.handover === 'later' ? '⇢ ' : ''}${jmark ? `${jmark} ` : ''}${j.job}${subs}`,
                  color, () => void focus(j.job), scope)
              })}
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
                  {/* its job PM's subagents at work now (workers, a reviewer): they have no pane to show */}
                  {subagentsLine(job) && !done ? <Text color={INK.cyan}>{` · ${subagentsLine(job)}`}</Text> : ''}
                  {hurt ? <Text color={INK.red}>{'  ✗ stuck'}</Text> : ''}
                  <Text color={INK.dim}>{isOpenJob ? '  ▾' : '  ▸'}</Text>
                </Button>
                {cheers ? [<Text> </Text>, <Raster key={`spark-${job.job}`} columns={3} rows={1} cells={sparkCells(spinAt)} />] : []}
              </Box>
              <Box flexDirection="row" flexShrink={0}>
                {/* auto or not, and the switch: shown on every open job */}
                {!done ? <Button key={`auto-${key}`} label={job.auto ? 'auto' : 'ask'}
                  onPress={() => void toggleAuto(job.job, !job.auto)} /> : ''}
                {/* to the session that works the job: its job PM, named after it */}
                {!job.archived ? <Button key={`go-${key}`} label="go" onPress={() => void focus(job.job)} /> : ''}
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
                  ...job.agents.map(n => agentBlock(n, nodeName(n, job.job))),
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
