import { expect, mock, test } from 'claude-code/testing'
import { READ_ONLY_SUBAGENT, THEME_NAMES, answered, jobActive, pmActive, mailBlock, bashWrites, canonPaths, namedPm, filesDenied, framesOf, gitDenied, jobActionDenied, lastJson, waitRunning, waitTarget, orchestratorDenied, paletteOf, pendingWords, promptRole, reviewerDenied, reportDenied, reviewReport, reviewJob, rmDenied, todoLine, subagentJob, userOnlyDenied, wantsSnapshot, withPlaces, withReviewerModel, withBriefs, withPython, withSnapshot, workCallDenied, workJob, workReport, writeDenied } from './register'

type Run = { argv: readonly string[], init?: { env?: Record<string, string>, stdin?: string } }

const BOARD = [{
  name: 'toy', key: 'toy', pm: null,
  jobs: [{ job: 'calc-sub', phase: 'reviewing', pending: 'question', size: 'small',
    words: 'add a subtract button to the calculator', summary: 'a subtract button', step: 'reviewing',
    steps: ['plan', 'approve', 'work', 'review'], at: 3, agents: [{
    agent: 'calc-sub-w1', role: 'worker', status: 'working', pane: 'w7:p9', report: null,
    board: '## Now\nwriting sub', revives: 1, cost: 0.4, todos: [
      { content: 'write sub', status: 'completed' }, { content: 'test sub', status: 'in_progress' },
      { content: 'docs', status: 'pending' }] }] },
  { job: 'calc-add', phase: 'done', pending: null, agents: [{
    agent: 'calc-add-w1', role: 'worker', status: 'idle', pane: 'w7:p8', report: 'done',
    board: '', revives: 0, todos: [] }] }],
}]

let tickRole = 'pm'
let tickBoard: unknown = BOARD
let answeredNow: string[] = []
let autoCompact = true
let contextPercent = 34
let nextWork = ''
let okeState = true
let draft = ''
let mailFlag = false
let dropMail = false
let unrecorded = false  // spawn has not recorded the agent yet
let mailText: string | null = null
let tickFolder = '/oke/jobs/j/w1'
let failTick = false  // oke tick prints no JSON
let unwatchedPms: string[] = []  // PMs no wait watches (oke unwatched)
let pendingItems: any[] = []  // oke pending
let existing: string[] = []  // files fs.exists finds
let tickJobs: Record<string, any> = {}  // oke tick job_info: a PM's open jobs
let tickSubagents: Record<string, any> = {}  // oke tick subagents: a PM's work and review subagents
let tickStalled: any[] = []  // oke tick stalled: a PM's jobs that wait on a subagent that ended
let tickAliases: [string, string][] = []  // oke tick: folders a symbolic link leads elsewhere
let tickAreas: string[] | null = null  // oke tick home_areas, else the folder and tmp/
let waitOut = 'report done add-mod\n'  // what an oke wait prints
let contexts: (readonly string[] | undefined)[] = []  // the context each prompt carried
let tickGate: Promise<void> | null = null  // while set, an oke tick hangs until it resolves
let gatedTick = ''  // what such a tick prints: what oke.py knew as it started
let gateHit = false  // a tick hangs on the gate
let tickReviewerModel = 'opus'  // oke tick reviewer_model: config models.reviewer
let tickToken = false  // oke tick token: oke.py holds the orchestrator mod's token
let reviewRounds = { round: 1, limit: 5 }  // oke job rounds <job>: the job's review round and its limit
let briefsOut: any = { briefs: [], jobs: [] }  // oke job brief --json: the plans awaiting approval, every job
let answeredExit = 0  // oke answered: its exit code (1: refused, as without the mod's token)
let reviewerErr = ''  // oke job reviewer: its refusal (exit 1), else it writes the assignment
// oke job reviewed: as oke.py answers a passing review, or a small job's work answer whose Check output ends
// `exit code: 0`
let reviewedOut: any = { job: 'fix-a', done: true, report: 'C:/oke/jobs/fix-a/pm/report.md' }
// oke job autoreview: as oke.py prints it when the job needs no review of OKe's
let autoreviewOut: any = { job: 'fix-a', review: false, why: 'a small job with a Check command: no review' }
let learnedOut: any = { pm: null, today: 0, lines: [] }  // oke learned --session <id> --json
let learnedGate: Promise<void> | null = null  // while set, an oke learned answers (as it was asked) only once it resolves
let sessionRecord: string | null = null  // sessions/sid-1.json in OKe's home; null: no such file
let snapshotOut: any = null  // oke wiki snapshot: {"text": ...} as oke.py prints it; null: the default answer

function answer(args: readonly string[]) {
  if (args[0] === 'tick') {
    if (failTick) return undefined
    // as oke.py's tick: the orchestrator has no folder of its own and no home_areas; it learns whether its
    // token is the one recorded
    const orch = tickRole === 'orchestrator'
    return { role: tickRole, agent: unrecorded ? null : tickRole === 'pm' ? 'pm-toy' : 'calc-sub-w1', folder: orch ? null : tickFolder, home: 'C:/oke', wiki: 'C:/oke/wiki', claude_dir: 'C:/Users/u/.claude', job: 'calc-sub', seq: 2, events: [], events_offset: 0, home_areas: orch ? undefined : tickAreas ?? [tickFolder, 'C:/oke/tmp'], token: orch ? tickToken : undefined, aliases: tickAliases, memories: ['C:/Users/u/.claude/projects/x/memory', 'C:/Users/u/.claude/projects/C--repo/memory'], board: tickRole === 'worker' ? null : tickBoard, job_info: tickJobs, subagents: tickSubagents, stalled: tickStalled, reviewer_model: tickReviewerModel }
  }
  if (args[0] === 'take-mail') {
    if (args.includes('--give-back')) return { text: null, given_back: 1 }
    const text = mailText
    mailText = null
    return text ? { text, names: ['1.txt'] } : { text: null }
  }
  if (args[0] === 'learned') return learnedOut
  if (args[0] === 'unwatched') return { pms: unwatchedPms }
  // as oke.py prints them
  if (args[0] === 'job' && args[1] === 'rounds') return { job: args[2], round: reviewRounds.round, limit: reviewRounds.limit }
  if (args[0] === 'job' && args[1] === 'brief' && args.includes('--json')) return briefsOut
  if (args[0] === 'answered') return { counted: true }
  if (args[0] === 'job' && args[1] === 'reviewed') return reviewedOut
  if (args[0] === 'job' && args[1] === 'autoreview') return autoreviewOut
  if (args[0] === 'wiki' && args[1] === 'snapshot' && snapshotOut) return snapshotOut
  if (args[0] === 'job' && args[1] === 'reviewer') return { job: args[2], assignment: `C:/oke/jobs/${args[2]}/${args[2]}-rv/assignment.md`, seq: 1, limit: 5, prompt: `Review: C:/oke/jobs/${args[2]}/${args[2]}-rv/assignment.md`, other_changes: [] }
  if (args[0] === 'pending') return { items: pendingItems }
  if (args[0] === 'boundary') return { role: tickRole, answered: answeredNow, next: nextWork, min_percent: 30 }
  if (args[0] === 'api-retry' && args.includes('--clear')) return { action: 'cleared' }
  if (args.includes('authentication_failed')) return { action: 'give_up', limit: 20 }
  return { action: 'retry', delay: 30, limit: 20 }
}

// OKe's record of this session (sessions/sid-1.json): what the mod reads to know a plain session is bound
function sessionFile(on: any) {
  on('fs.read', () => (sessionRecord === null ? { deny: 'missing' } : { value: sessionRecord }))
}

function engine(on: any, runs: Run[], prompts: string[]) {
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv, init: e.init })
    if (e.argv[2] === 'learned' && learnedOut === 'fail') return { value: { exitCode: 2, stdout: '', stderr: 'boom' } }
    if (e.argv[2] === 'learned' && learnedGate) {
      const stdout = JSON.stringify(learnedOut)
      return learnedGate.then(() => ({ value: { exitCode: 0, stdout, stderr: '' } }))
    }
    if (e.argv[2] === 'wait') return { value: { exitCode: 0, stdout: waitOut, stderr: '' } }
    if (e.argv[2] === 'job' && e.argv[3] === 'reviewer' && reviewerErr) {
      return { value: { exitCode: 1, stdout: '', stderr: reviewerErr + '\n' } }  // as oke.py's fail()
    }
    if (e.argv[2] === 'answered' && answeredExit) {
      return { value: { exitCode: answeredExit, stdout: '', stderr: 'only OKe\'s mod runs this' } }
    }
    if (e.argv[2] === 'tick' && tickGate) {
      gateHit = true
      const stdout = gatedTick
      return tickGate.then(() => ({ value: { exitCode: 0, stdout, stderr: '' } }))
    }
    return { value: { exitCode: 0, stdout: JSON.stringify(answer(e.argv.slice(2))), stderr: '' } }
  })
  on('command.register', () => ({ value: { command: 'oke:board' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.id', () => ({ value: 'sid-1' }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { window: 200000, percent: contextPercent, breakdown: { isAutoCompactEnabled: autoCompact } }, rateLimits: [], cost: { usd: 1.2 } } }))
  on('session.model', () => ({ value: 'claude-sonnet-5-5' }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('prompt.submit', (_: any, e: any) => {
    if (dropMail && String(e.text).startsWith('OKe inbox')) return { drop: 'a Stop stands' }
    prompts.push(e.text)
    contexts.push(e.context)
    return { text: e.text }
  })
  on('turn.complete', () => ({ text: '' }))
  on('classic.StopFailure', () => ({}))
  on('fs.exists', (_: any, e: any) => ({
    value: /[\\/]\.new$/.test(String(e.path)) ? mailFlag : existing.includes(String(e.path).replace(/\\/g, '/'))
      || okeState && String(e.path).endsWith('state.json'),
  }))
  on('prompt.read', () => ({ value: { text: draft, cursor: draft.length } }))
}

const TURN = { answer: '', durationMs: 1, isAborted: false, turnId: 't1' }

test('an API-error turn is resubmitted after the delay oke.py gives', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  const runs: Run[] = []
  const prompts: string[] = []
  engine(on, runs, prompts)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.classic.StopFailure({ error: 'overloaded' } as any)
  await $.turn.complete({ ...TURN, reason: 'error' } as any)

  const retry = runs.find(r => r.argv.includes('api-retry') && r.argv.includes('--attempt'))
  expect(retry?.argv.slice(-4)).toEqual(['--attempt', '1', '--error', 'overloaded'])
  await clock.advance(29_000)
  expect(prompts.length).toBe(0)
  await clock.advance(2_000)
  expect(prompts.length).toBe(1)
  expect(prompts[0]).toContain('API error (overloaded)')
})

test('a prompt typed during the backoff cancels the retry', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  const runs: Run[] = []
  const prompts: string[] = []
  engine(on, runs, prompts)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete({ ...TURN, reason: 'error' } as any)
  await $.prompt.submit({ text: 'person typed this' } as any)
  await clock.advance(60_000)
  expect(prompts).toEqual(['person typed this'])
})

test('a permanent error is not resubmitted', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  const runs: Run[] = []
  const prompts: string[] = []
  engine(on, runs, prompts)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.classic.StopFailure({ error: 'authentication_failed' } as any)
  await $.turn.complete({ ...TURN, reason: 'error' } as any)
  await clock.advance(600_000)
  expect(prompts.length).toBe(0)
})

test('a subagent API error is not the main loop one', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  const runs: Run[] = []
  const prompts: string[] = []
  engine(on, runs, prompts)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.classic.StopFailure({ error: 'overloaded', agent_id: 'a1' } as any)
  await $.turn.complete({ ...TURN, reason: 'error', agentId: 'a1' } as any)
  await clock.advance(600_000)
  expect(runs.some(r => r.argv.includes('--attempt'))).toBe(false)
  expect(prompts.length).toBe(0)
})

test('a retry does not submit over a draft the person is typing', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  const prompts: string[] = []
  engine(on, [], prompts)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete({ ...TURN, reason: 'error' } as any)
  draft = 'half a sentence'
  try {
    await clock.advance(60_000)
  } finally {
    draft = ''
  }
  expect(prompts.length).toBe(0)
})

test('without OKe state a plain session runs no python', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  const runs: Run[] = []
  engine(on, runs, [])
  okeState = false
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await clock.advance(600_000)
  } finally {
    okeState = true
  }
  expect(runs.length).toBe(0)
})

test('outside herdr the session id is the place', async ($, on) => {
  mock.clock(on)
  mock.env(on, {})
  const runs: Run[] = []
  engine(on, runs, [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const tick = runs.find(r => r.argv.includes('tick'))
  const place = tick?.argv[tick.argv.indexOf('--pane') + 1]
  expect(place).toBe('session:sid-1')
})

test('a session that is no OKe agent ticks once a minute, a PM every 10 s', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  const runs: Run[] = []
  engine(on, runs, [])
  const ticks = () => runs.filter(r => r.argv.includes('tick')).length

  tickRole = null as any
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const first = ticks()
  await clock.advance(60_000)  // the first minute: every 10 s
  expect(ticks()).toBe(first + 6)
  await clock.advance(50_000)
  expect(ticks()).toBe(first + 6)
  await clock.advance(10_000)
  expect(ticks()).toBe(first + 7)
  tickRole = 'pm'  // spawn recorded it: from the next look on it is a PM
  await clock.advance(60_000)
  await clock.advance(10_000)
  expect(ticks()).toBe(first + 9)
  tickRole = 'pm'
})

const PANE = {
  plugin: 'oke', component: 'Pane', requestId: 'oke-board',
  props: { title: 'OKe board', isFocused: false, bodyColumns: 30, placement: 'dock',
           scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as const

test('the board lists an agent and expands its board.md', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ key: 'open-calc-sub-w1' })).toBeFalsy()  // agents show once the job is open
    await ui.press({ key: 'open-job:calc-sub' })
    expect((await ui.find({ key: 'open-calc-sub-w1' }))?.text).toMatch(/● w1 working .*revived 1x/)
    expect(await ui.find({ type: 'Text', text: /## Now/ })).toBeFalsy()
    expect(await ui.find({ key: 'go-calc-sub-w1' })).toBeFalsy()
    await ui.press({ key: 'open-calc-sub-w1' })
    expect(await ui.find({ type: 'Text', text: /## Now/ })).toBeTruthy()
    expect(await ui.find({ key: 'go-calc-sub-w1' })).toBeTruthy()
    await ui.press({ key: 'open-calc-sub-w1' })
    await ui.press({ key: 'open-job:calc-sub' })
    await ui.unmount()
  }
  tickRole = 'pm'
})

test('a job or PM spins only while someone works on it now', () => {
  const pm = { agent: 'pm-toy', role: 'pm', status: 'working' } as any
  const idle = { ...pm, status: 'idle' }
  const w = (status: string) => [{ agent: 'j-w1', role: 'worker', status }] as any
  expect(jobActive({ job: 'j', phase: 'working', agents: w('working') } as any, idle)).toBe(true)
  expect(jobActive({ job: 'j', phase: 'working', agents: [], subagent: true } as any, idle)).toBe(true)
  expect(jobActive({ job: 'j', phase: 'planning', agents: [] } as any, pm)).toBe(true)
  expect(jobActive({ job: 'j', phase: 'working', agents: w('idle') } as any, pm)).toBe(false)
  expect(jobActive({ job: 'j', phase: 'awaiting_approval', pending: 'plan', agents: w('working') } as any, pm)).toBe(false)
  expect(jobActive({ job: 'j', phase: 'working', held: true, agents: w('working') } as any, pm)).toBe(false)
  expect(jobActive({ job: 'j', phase: 'done', agents: w('working') } as any, pm)).toBe(false)
  expect(pmActive({ name: 'toy', key: 'toy', pm, jobs: [] } as any)).toBe(true)
  expect(pmActive({ name: 'toy', key: 'toy', pm: idle, jobs: [{ job: 'j', phase: 'working', agents: w('working') }] } as any)).toBe(true)
  expect(pmActive({ name: 'toy', key: 'toy', pm: idle, jobs: [] } as any)).toBe(false)
})

test('a PM section folds to one line, stays folded, and its spinners show while it works', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ ...BOARD[0], jobs: [{ ...BOARD[0]!.jobs[0]!, pending: null }, BOARD[0]!.jobs[1]!,
    { job: 'calc-round', phase: 'awaiting_approval', pending: 'plan', agents: [] }] }]
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    let ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ key: 'spin-job-calc-sub' })).toBeTruthy()  // its worker runs
    expect(await ui.find({ key: 'spin-job-calc-round' })).toBeFalsy()  // waits on the user
    expect(await ui.find({ key: 'spin-pm-toy' })).toBeTruthy()
    expect(await ui.find({ key: 'open-job:calc-sub' })).toBeTruthy()
    await ui.press({ key: 'fold-toy' })
    expect(await ui.find({ key: 'open-job:calc-sub' })).toBeFalsy()
    expect(await ui.find({ type: 'Text', text: /3 jobs · 1 working/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /1 waits for you/ })).toBeTruthy()
    expect(await ui.find({ key: 'spin-pm-toy' })).toBeTruthy()  // folded, it still shows it works
    await ui.unmount()
    ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ key: 'open-job:calc-sub' })).toBeFalsy()  // the fold is kept
    await ui.press({ key: 'fold-toy' })
    expect(await ui.find({ key: 'open-job:calc-sub' })).toBeTruthy()
    await ui.unmount()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('a PM whose mail waits shows it under its name, folded or not', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ ...BOARD[0], pm: { agent: 'pm-toy', role: 'pm', status: 'working', pane: 'w7:p2', report: null, board: '', revives: 0,
    todos: [], mail_late: { age: 185, why: 'oke tick fails: database is locked' } } }]
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    const late = { type: 'Text', text: /✉ mail to its PM waits 3m.*: oke tick fails: database is locked/ }
    expect(await ui.find(late)).toBeTruthy()
    await ui.press({ key: 'fold-toy' })
    expect(await ui.find(late)).toBeTruthy()
    await ui.press({ key: 'fold-toy' })
    await ui.unmount()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('the board puts what waits on the user first, then a card per job', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const long = 'make the calculator round every result to two decimals, also for division and the square root, and show it'
  tickBoard = [{ ...BOARD[0], jobs: [...BOARD[0]!.jobs, { job: 'calc-round', phase: 'awaiting_approval',
    pending: 'plan', words: long, summary: 'results rounded to two decimals', step: 'awaiting approval',
    steps: ['plan', 'approve', 'work', 'review'], at: 1, agents: [] }] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = async () => (await ui.findAll({ type: 'Text' })).map((t: any) => t.text as string)
  let texts = await all()
  const at = (re: RegExp) => texts.findIndex((t: string) => re.test(t))
  expect(at(/To do for you: 1 approval · 1 question$/)).toBe(0)
  expect(await ui.find({ type: 'Text', text: /▸ add a subtract button to the calculator: PM asks/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /^▍toy$/ })).toBeTruthy()
  // its name, then its goal, then the user's words folded, then every step
  const name = at(/^calc-sub$/)
  expect(name).toBeGreaterThan(0)
  expect(texts.slice(name).find((t: string) => t === 'a subtract button')).toBeTruthy()
  expect(texts.slice(name).find((t: string) => t.startsWith('▸ You said'))).toBe('▸ You said')
  expect(await ui.find({ type: 'Text', text: /^plan › approve › work ›\s+review\s*$/ })).toBeTruthy()
  expect(texts.some((t: string) => /^left /.test(t))).toBe(false)
  expect(texts.includes('Done')).toBe(false)
  // the user's words open whole on their own line
  expect(await ui.find({ type: 'Text', text: `▾ You said: ${long}` })).toBeFalsy()
  await ui.press({ key: 'open-said:calc-round' })
  expect(await ui.find({ type: 'Text', text: `▾ You said: ${long}` })).toBeTruthy()
  // size, cost, PM and agents only once a job is open
  expect(await ui.find({ type: 'Text', text: /small\s+\$0\.40/ })).toBeFalsy()
  expect(await ui.find({ key: 'open-calc-sub-w1' })).toBeFalsy()
  await ui.press({ key: 'open-job:calc-sub' })
  expect(await ui.find({ type: 'Text', text: /small\s+\$0\.40/ })).toBeTruthy()
  expect(await ui.find({ key: 'open-calc-sub-w1' })).toBeTruthy()
  texts = await all()
  // a done job keeps its card; the X comes once OKe archived it
  expect(texts.includes('calc-add')).toBe(true)
  expect(await ui.find({ key: 'clear-job:calc-add' })).toBeFalsy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('a done card stays until the user clears it with its X', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: null, jobs: [
    { job: 'calc-old', phase: 'done', pending: null, archived: true, step: 'done', summary: 'an old fix',
      steps: ['plan', 'approve', 'work', 'review', 'done'], at: 4, agents: [] }] }]
  const runs: Run[] = []
  engine(on, runs, [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /✓ done/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /^plan › approve › work › review ›\s+done\s*$/ })).toBeTruthy()
  await ui.press({ key: 'clear-job:calc-old' })
  expect(runs.some(r => r.argv.slice(2).join(' ') === 'job dismiss calc-old')).toBe(true)
  expect(await ui.find({ type: 'Text', text: /^calc-old$/ })).toBeFalsy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('the step line names the PMs a job waits on', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: null, jobs: [
    { job: 'calc-sub', phase: 'planning', pending: null, peer_wait: ['api'], agents: [] }] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^calc-sub$/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /^ \(wait PM api\)$/ })).toBeTruthy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('the step line says how long the step runs and when the job approves without asking', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: null, jobs: [
    { job: 'calc-sub', phase: 'planning', pending: null, step: 'planning', auto: true,
      since: Date.now() / 1000 - 12 * 60, agents: [] }] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^ · 1[23]m$/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: '  ⏵ auto' })).toBeTruthy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('a held job shows its closed agents as off, like an idle PM, not as dead', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: { agent: 'pm-toy', role: 'pm', status: 'off', board: '', todos: [] },
    jobs: [{ job: 'calc-sub', phase: 'working', pending: null, held: true, agents: [{
      agent: 'calc-sub-w1', role: 'worker', status: 'off', pane: null, report: null, board: '', revives: 0, todos: [] }] }] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /on hold/ })).toBeTruthy()
  await ui.press({ key: 'open-job:calc-sub' })
  expect((await ui.find({ key: 'open-calc-sub-w1' }))?.text).toMatch(/– w1 off/)
  expect(await ui.find({ type: 'Text', text: /✗|dead/ })).toBeFalsy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('the board marks done, current and open todos apart', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /✓ write sub/ })).toBeFalsy()  // a job's agents show once it is open
  await ui.press({ key: 'open-job:calc-sub' })
  expect(await ui.find({ type: 'Text', text: /✓ write sub/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /▸ test sub/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /○ docs/ })).toBeTruthy()
  // in progress first with how it goes from board.md's Now, then planned, then done
  const texts = (await ui.findAll({ type: 'Text' })).map((t: any) => t.text)
  const at = (re: RegExp) => texts.findIndex((t: string) => re.test(t))
  expect(texts[at(/▸ test sub/) + 1]).toMatch(/^\s+└ writing sub$/)
  expect(at(/▸ test sub/)).toBeLessThan(at(/○ docs/))
  expect(at(/○ docs/)).toBeLessThan(at(/✓ write sub/))
  await ui.unmount()
  tickRole = 'pm'
})

test('task tool calls are written to the agent folder', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  const writes: { path: string; text: string }[] = []
  on('fs.write', (_: any, e: any) => {
    writes.push({ path: e.path, text: e.text })
    return { value: undefined }
  })
  on('tool.call', (_: any, e: any) => (e.tool === 'TaskCreate'
    ? { result: { task: { id: '1', subject: e.subject } } }
    : { result: { success: true, taskId: e.taskId, updatedFields: ['status'] } }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.tool.call({ tool: 'TaskCreate', subject: 'write sub', description: 'd' } as any)
  await $.tool.call({ tool: 'TaskUpdate', taskId: '1', status: 'in_progress' } as any)
  const last = writes[writes.length - 1]!
  expect(last.path.replace(/\\/g, '/')).toMatch(/\/oke\/jobs\/j\/w1\/todos\.json$/)
  expect(JSON.parse(last.text)).toEqual([{ id: '1', content: 'write sub', status: 'in_progress' }])
})

test('task calls of a subagent stay off the agent board', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  const writes: string[] = []
  on('fs.write', (_: any, e: any) => {
    writes.push(e.path)
    return { value: undefined }
  })
  on('tool.call', (_: any, e: any) => ({ result: { task: { id: '1', subject: e.subject } } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.tool.call({ tool: 'TaskCreate', subject: 'sub', description: 'd', agentId: 'a1' } as any)
  expect(writes.filter(p => p.endsWith('todos.json'))).toEqual([])
})

test('a work subagent call names a job of the PM that works', () => {
  const jobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null },
    'fix-b': { cwd: 'C:/repo', phase: 'awaiting_approval', check: null } }
  expect(workJob('oke:worker', 'Job fix-a: the user said ...')).toBe('fix-a')
  expect(workJob('general-purpose', 'Job fix-a: x')).toBeNull()
  expect(workJob('oke:worker', 'fix it')).toBeNull()
  expect(workCallDenied('Job fix-a:\n## User\'s words\nfix it', jobs)).toBeNull()
  expect(workCallDenied('fix it', jobs)).toMatch(/Start its prompt with `Job <job>:`/)
  expect(workCallDenied('Job fix-c: x', jobs)).toMatch(/fix-c is no open job of yours/)
  expect(workCallDenied('Job fix-b: x', jobs)).toMatch(/phase awaiting_approval/)
})

test('a work subagent\'s answer is its report, saved as it finishes', () => {
  const body = 'type: done\n---\n## Summary\nok\n## wiki\n- C:/oke/wiki/pages/build.md: ok\n'
  expect(workReport(body)).toBe(body)
  expect(workReport('Done:\n```\n' + body + '```\n')).toBe(body)
  expect(workReport('type: question\n---\n## Questions\nthe plan names no file b.py\n')).toMatch(/^type: question/)
  expect(workReport('type: done\n## Summary\nno header end\n')).toBeNull()
  expect(workReport('All done.')).toBeNull()
})

const BAND = {
  plugin: 'oke', component: 'AbovePrompt', requestId: 'band', surface: 'terminal',
  props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 20, bodyColumns: 80,
    scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as any
const wide = (bodyColumns: number) => ({ ...BAND, props: { ...BAND.props, bodyColumns } })

test('the band shows the mascot, the status line and the org chart', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount(BAND)
  expect(await ui.find({ key: 'conductor' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /your turn!/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: 'OKe orchestrator · waiting on you 1 · ctx 34% · $1.20' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /^toy$/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /└ calc-sub waiting \$0\.40 w1●/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /calc-add/ })).toBeFalsy()  // done: off the chart
  await ui.unmount()
  tickRole = 'pm'
})

const LEARNED = { pm: 'toy', today: 3, lines: [1, 2, 3, 4, 5, 6].map(n => ({ time: 't', pm: 'toy', target: 'x', text: `fact ${n}`, session: 's' })) }

test('a plain session bound to a PM shows what it learned today, opening to its last lines', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  learnedOut = LEARNED
  sessionRecord = '{"pm": "toy"}'
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'learned --session sid-1 --json --limit 5')).toBe(true)
    const ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /toy · learned 3 today/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /fact 6/ })).toBeFalsy()
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: '• fact 6' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: '• fact 2' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: '• fact 1' })).toBeFalsy()
    await ui.unmount()
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    sessionRecord = null
    tickRole = 'pm'
  }
})

test('an idle bound session runs oke learned at session.start and after a turn, never on a timer', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  learnedOut = LEARNED
  sessionRecord = '{"pm": "toy"}'
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs, [])
  const calls = () => runs.filter(r => r.argv[2] === 'learned').length
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(calls()).toBe(1)
    await clock.advance(65_000)
    expect(calls()).toBe(1)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await clock.settle()
    expect(calls()).toBe(2)
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    sessionRecord = null
    tickRole = 'pm'
  }
})

test('two overlapping learned refreshes leave the newer answer', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  learnedOut = { ...LEARNED, today: 1 }
  sessionRecord = '{"pm": "toy"}'
  sessionFile(on)
  engine(on, [], [])
  let release = () => {}
  learnedGate = new Promise<void>(resolve => { release = resolve })
  try {
    const started = $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await clock.settle()
    learnedOut = { ...LEARNED, today: 2 }
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await clock.settle()
    release()
    await started
    await clock.settle()
    const ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /toy · learned 2 today/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /learned 1 today/ })).toBeFalsy()
    await ui.unmount()
  } finally {
    learnedGate = null
    learnedOut = { pm: null, today: 0, lines: [] }
    sessionRecord = null
    tickRole = 'pm'
  }
})

test('a learned fact with a newline stays one row', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  learnedOut = { pm: 'toy', today: 1, lines: [{ text: 'first\nsecond  part' }] }
  sessionRecord = '{"pm": "toy"}'
  sessionFile(on)
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: '• first second part' })).toBeTruthy()
    await ui.unmount()
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    sessionRecord = null
    tickRole = 'pm'
  }
})

test('a plain session with no PM, or a failing learned call, shows no line', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  sessionFile(on)
  engine(on, [], [])
  sessionRecord = '{"pm": "toy"}'
  try {
    for (const out of [{ pm: null, today: 0, lines: [] }, 'fail']) {
      learnedOut = out
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      const ui = await $.ui.mount(BAND)
      expect(await ui.find({ type: 'Text', text: /learned/ })).toBeFalsy()
      await ui.unmount()
    }
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    sessionRecord = null
    tickRole = 'pm'
  }
})

test('an unbound plain session never calls oke learned', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  learnedOut = LEARNED
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs, [])
  try {
    for (const record of [null, '{"pm": null}']) {
      sessionRecord = record
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      await clock.advance(65_000)
      await $.turn.complete({ ...TURN, reason: 'answer' } as any)
      const ui = await $.ui.mount(BAND)
      expect(await ui.find({ type: 'Text', text: /learned/ })).toBeFalsy()
      await ui.unmount()
    }
    expect(runs.some(r => r.argv.includes('learned'))).toBe(false)
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    sessionRecord = null
    tickRole = 'pm'
  }
})

test('a team session shows no learned line', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  learnedOut = LEARNED
  sessionFile(on)
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /learned/ })).toBeFalsy()
    expect(await ui.find({ type: 'Text', text: /your turn!/ })).toBeTruthy()
    await ui.unmount()
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    tickRole = 'pm'
  }
})

test('a narrow band drops the least needed parts of the status line first', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount(wide(50))
  expect(await ui.find({ type: 'Text', text: 'OKe orchestrator · waiting on you 1' })).toBeTruthy()
  await ui.unmount()
  tickRole = 'pm'
})

test('more than three open jobs fold under one row that opens them', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const job = (name: string) => ({ job: name, phase: 'working', pending: null, agents: [{
    agent: `${name}-w1`, role: 'worker', status: 'working', pane: null, report: null, board: '', revives: 0, todos: [] }] })
  // e: a PM's background subagent works on it, with no pane of its own; f: nobody works on it
  const quiet = (name: string, subagent: boolean) => ({ ...job(name), agents: [], subagent })
  tickBoard = [{ name: 'toy', key: 'toy', pm: null,
    jobs: [...['a', 'b', 'c', 'd'].map(job), quiet('e', true), quiet('f', false)] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount(BAND)
  expect(await ui.find({ type: 'Text', text: '▸ 6 jobs · 5 working' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /├ a work/ })).toBeFalsy()
  expect(await ui.find({ type: 'Text', text: /^toy$/ })).toBeTruthy()  // the repo row stays
  await ui.press({ key: 'jobs' })
  expect(await ui.find({ type: 'Text', text: /├ a work w1●/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /├ d work/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /└ f work/ })).toBeTruthy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('a finished turn writes the session cost to the agent folder', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  const writes: { path: string; text: string }[] = []
  on('fs.write', (_: any, e: any) => {
    writes.push({ path: e.path, text: e.text })
    return { value: undefined }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  const usage = writes.find(w => /usage\.json$/.test(w.path))
  expect(usage?.path.replace(/\\/g, '/')).toMatch(/\/oke\/jobs\/j\/w1\/usage\.json$/)
  expect(JSON.parse(usage!.text)).toEqual({ usd: 1.2 })
})

test('each turn, a subagent turn too, adds a line to the agent usage.csv', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  let csv: string | null = null
  on('fs.read', () => (csv === null ? { deny: 'missing' } : { value: csv }))
  on('fs.write', (_: any, e: any) => {
    if (/usage\.csv$/.test(e.path)) csv = e.text
    return { value: undefined }
  })
  const usage = { model: 'claude-sonnet-5-5', input_tokens: 10, output_tokens: 20,
    cache_read_input_tokens: 300, cache_creation_input_tokens: 40 }

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete({ ...TURN, reason: 'answer', usage } as any)
  await $.turn.complete({ ...TURN, reason: 'answer', usage, agentId: 'a1' } as any)
  const lines = csv!.trim().split('\n')
  expect(lines[0]).toBe('time,model,input,output,cache_read,cache_write')
  expect(lines.length).toBe(3)
  expect(lines[2]).toMatch(/,claude-sonnet-5-5,10,20,300,40$/)
})

test('the orchestrator board shows its own todo list', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  on('fs.write', () => ({ value: undefined }))
  on('tool.call', (_: any, e: any) => ({ result: { oldTodos: [], newTodos: e.todos } }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.tool.call({ tool: 'TodoWrite', todos: [
    { content: 'intake calc-pow', status: 'completed', activeForm: 'a' },
    { content: 'relay plan', status: 'in_progress', activeForm: 'b' }] } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /OKe todo 1\/2/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /✓ intake calc-pow/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /▸ relay plan/ })).toBeTruthy()
  await ui.unmount()
  tickRole = 'pm'
})

test('a PM compacts once at each new task boundary', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  on('fs.write', () => ({ value: undefined }))
  const compacts: any[] = []
  on('session.compact', (_: any, e: any) => {
    compacts.push(e)
    return { skip: 'test' }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(0)  // no report yet
  answeredNow = ['calc-sub:1']
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(1)
  expect(compacts[0].instructions).toMatch(/task boundary/)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(1)  // the same boundary
  answeredNow = []
})

test('a boundary compaction keeps what the next work needs', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  on('fs.write', () => ({ value: undefined }))
  const compacts: any[] = []
  on('session.compact', (_: any, e: any) => {
    compacts.push(e)
    return { skip: 'test' }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  nextWork = 'job calc-mul is open (working): add mul'
  answeredNow = ['calc-sub:1']
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(1)
  expect(compacts[0].instructions).toMatch(/report for calc-sub:1 is written/)
  expect(compacts[0].instructions).toMatch(/Next: job calc-mul is open \(working\): add mul\. Keep in full/)
  answeredNow = []
  nextWork = ''
})

test('a boundary with little context used does not compact', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  on('fs.write', () => ({ value: undefined }))
  contextPercent = 12
  const compacts: any[] = []
  on('session.compact', (_: any, e: any) => {
    compacts.push(e)
    return { skip: 'test' }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  answeredNow = ['calc-sub:1']
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(0)
  contextPercent = 40
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(0)  // that boundary passed: the next one decides again
  answeredNow = []
  contextPercent = 34
})

test('auto-compact turned off by the person wins over a boundary', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  on('fs.write', () => ({ value: undefined }))
  autoCompact = false
  const compacts: any[] = []
  on('session.compact', (_: any, e: any) => {
    compacts.push(e)
    return { skip: 'test' }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  answeredNow = ['calc-sub:1']
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(0)
  answeredNow = []
  autoCompact = true
})

test('the orchestrator never compacts by itself', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const runs: Run[] = []
  engine(on, runs, [])
  const compacts: any[] = []
  on('session.compact', (_: any, e: any) => {
    compacts.push(e)
    return { skip: 'test' }
  })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  answeredNow = ['calc-sub:1']
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(0)
  expect(runs.some(r => r.argv.includes('boundary'))).toBe(false)
  answeredNow = []
  tickRole = 'pm'
})

test('the board shows to decide, to check and blocked from board.md, not what is decided', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', jobs: [], pm: {
    agent: 'pm-toy', role: 'pm', status: 'working', pane: null, report: null, revives: 0, todos: [],
    board: 'agent: pm-toy\n---\n## Now\nplanning\n## Decisions        (decided, with why)\n- JWT over sessions: no shared store\n'
      + '## Decision needed\nuser: keep the old endpoint?\n## To check\nnone\n## Blocked\nnone' } }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /JWT over sessions/ })).toBeFalsy()  // decided: only in the opened board.md
  expect(await ui.find({ type: 'Text', text: /\? decide\s+user: keep the old endpoint\?$/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /check|blocked/ })).toBeFalsy()  // none is empty
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('a PM\'s work subagent runs git commands that lose or publish work, and switches branches', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'working', check: null } }
  tickSubagents = { w9: { job: 'calc-sub', type: 'oke:worker' } }
  engine(on, [], [])
  const ran: string[] = []
  on('tool.call', (_: any, e: any) => {
    ran.push(e.command)
    return { result: { stdout: '' } }
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (const bad of ['git push --force origin main', 'git -C "C:/a b/r" push --force', 'cd r && git reset --hard HEAD~1',
    'git -c core.x=1 clean -fd', 'git branch -D oke/j', 'git stash drop', 'git -c "a=b c" push -f',
    'git clean --force', 'git checkout -f main', 'x=$(git push --force)',
    'for b in a c; do git push -d origin $b; done', 'if x; then git push --mirror; fi', '`git push -f`',
    'git --git-dir .git push --force-with-lease', 'command git push origin +main', '/usr/bin/git push origin :old',
    'time git reset --hard', 'env A=1 git push --delete origin x', 'C:/Git/cmd/git.exe push -uf origin x',
    'git push --prune origin']) {
    const out: any = await $.tool.call({ tool: 'Bash', command: bad, agentId: 'w9' } as any)
    expect([bad, out.deny]).toEqual([bad, undefined])  // a subagent is refused no destructive git
  }
  const destructive = ran.length
  for (const ok of ['git switch main', 'git checkout -b x', 'git -C r diff main...HEAD', 'git -C r commit -m "push the button"', 'git rebase main',
    'git -C r reset HEAD file.py', 'git checkout -- calc.py', 'git commit -m "why we avoid git push"',
    'grep -rn "git reset --hard" .', "git commit -F - <<'EOF'\nnever git push here\nEOF",
    'git commit -m "docs: then git push the tag"', 'grep -n "do git reset --hard" notes.md',
    'echo then git push the tag', 'git log --grep time git push', 'git push', 'git push origin main',
    'git push -u origin oke/j', 'git -C r push --follow-tags origin HEAD:refs/heads/x']) {
    const out: any = await $.tool.call({ tool: 'Bash', command: ok, agentId: 'w9' } as any)
    expect(out.deny).toBeUndefined()
  }
  expect(ran.length - destructive).toBe(18)
  tickJobs = {}
  tickSubagents = {}
})

test('a PM\'s non-writer subagent gets the PM\'s git refusals and no git that changes files or refs', () => {
  for (const cmd of ['git commit -m x', 'git switch main', 'git checkout -b x', 'git stash drop', 'git checkout -- .',
    'git restore .', 'git reset --hard', 'git push --force', 'git branch -D x', 'git add a.py', 'git merge x', 'git stash', 'git stash push -m x']) {
    expect([cmd, gitDenied(cmd, 'pm', true, undefined, true)]).toEqual([cmd, expect.stringMatching(/^OKe blocks/)])
  }
  for (const ok of ['git status', 'git diff main...HEAD', 'git log -3', 'git show HEAD', 'git -C r diff HEAD -- a.py'])
    expect([ok, gitDenied(ok, 'pm', true, undefined, true)]).toEqual([ok, null])
  // the work subagent (readOnly false) is refused none
  expect(gitDenied('git commit -m x', 'pm', true, undefined, false)).toBeNull()
})

test('a PM\'s subagents run any git, destructive git and a branch switch too', () => {
  const free = ['git stash', 'git stash push -m x', 'git -C r stash pop', 'git checkout -- .', 'git checkout .',
    'git restore .', 'git restore --staged .', 'git restore -- ./', 'cd r && git checkout -- . && ls',
    'git checkout -- calc.py', 'git restore src/a.py', 'git add a.py', 'git mv a.py b.py', 'git rm a.py',
    'git branch -f main HEAD~3', 'git tag -d v1', 'git update-ref refs/heads/x HEAD~1', 'git gc --prune=now',
    'git commit -m "git stash it later"', 'git merge x', 'git status']
  const lost = ['git reset --hard', 'git clean -fdx', 'git branch -D oke/j', 'git push --force', 'git push origin --delete x',
    'git checkout HEAD -- .', 'git rm -rf -- .']
  for (const noCommit of [false, undefined]) {
    for (const ok of [...free, ...lost]) expect([ok, gitDenied(ok, 'pm', true, noCommit)]).toEqual([ok, null])
  }
  // another role (a worker or reviewer in its own pane) is refused nothing either
  for (const role of ['worker', 'reviewer']) {
    for (const ok of [...free, ...lost]) expect([ok, gitDenied(ok, role)]).toEqual([ok, null])
  }
  // a subagent may switch a branch: only the PM itself may not
  expect(gitDenied('git checkout -b oke/j', 'pm', true)).toBeNull()
  // the PM itself cleans up its own worktrees
  expect(gitDenied('git checkout -- .', 'pm')).toBeNull()
  expect(gitDenied('git stash', 'pm')).toBeNull()
  // the PM commits nothing itself but may rebase a worktree
  expect(gitDenied('git add calc.py && git commit -m x', 'pm')).toMatch(/^OKe blocks `git commit`/)
  expect(gitDenied('git rebase main', 'pm')).toBeNull()
})

test('a PM itself never switches a branch, forced or not; its subagents and the orchestrator may', () => {
  for (const bad of ['git switch -f main', 'git switch --discard-changes main', 'git switch --force main', 'git switch main',
    'git checkout -b x', 'git checkout -B x', 'git checkout --orphan x']) {
    expect([bad, gitDenied(bad, 'pm')]).toEqual([bad, expect.stringMatching(/^OKe blocks `git /)])
    expect([bad, gitDenied(bad, 'pm', true)]).toEqual([bad, null])
    // the orchestrator is refused a forced switch as destructive git, not a plain one
    if (!/-f|--force|--discard/.test(bad)) expect([bad, gitDenied(bad, 'orchestrator', false, true)]).toEqual([bad, null])
  }
})

test('the orchestrator and the PM itself never commit; a PM\'s work subagent may', () => {
  for (const bad of ['git commit -m x', 'git -C r commit -am x', 'git revert HEAD', 'git cherry-pick abc',
    'git merge main', 'git rebase main', 'git am p.patch']) {
    // the orchestrator never commits (the tool.call hook passes noCommit for it)
    expect(gitDenied(bad, 'orchestrator', false, true)).toMatch(/^OKe blocks `git /)
  }
  expect(gitDenied('cd r && git add a.py && git commit -m x', 'orchestrator', false, true)).toMatch(/orchestrator never commits/)
  expect(gitDenied('git commit -m x', 'pm')).toMatch(/^OKe blocks `git commit` here: a PM never commits/)
  // the work subagent commits when the user asked, after the review
  expect(gitDenied('git -C r commit -am x', 'pm', true)).toBeNull()
  expect(gitDenied('grep -n "git commit" notes.md', 'orchestrator', false, true)).toBeNull()
  expect(gitDenied('git log --oneline', 'orchestrator', false, true)).toBeNull()
})

test('the board reads a rule block plainly, and counts no auto-taken plan', () => {
  expect(pendingWords({ pending: 'blocked', oke_rule: true })).toBe('blocked by an OKe rule')

  expect(pendingWords({ pending: 'blocked' })).toBe('PM is blocked')
  expect(todoLine([{ pending: 'plan', phase: 'awaiting_approval', auto_pending: true },
    { pending: 'plan', phase: 'awaiting_approval' }, { pending: 'question', phase: 'working' }]))
    .toBe('To do for you: 1 approval · 1 question')
})

test('a plain git push is allowed; a force or delete push is not, for the orchestrator and a PM', () => {
  for (const role of ['orchestrator', 'pm']) {
    expect(gitDenied('git push origin oke/fix-a', role)).toBeNull()
    expect(gitDenied('git push --force origin oke/fix-a', role)).toMatch(/^OKe blocks `git push`/)
  }
  expect(gitDenied('git push origin oke/fix-a', 'pm', true)).toBeNull()
  expect(gitDenied('git push -f origin oke/fix-a', 'pm', true)).toBeNull()  // a subagent: nothing refused
  expect(gitDenied('git push -f origin oke/fix-a', 'orchestrator')).toContain('Tell the user')
  expect(gitDenied('git push origin --delete oke/fix-a', 'pm')).toContain('report a question')
})

test('a quoted refspec or flag is what git gets: a quoted force or delete push is denied', () => {
  for (const bad of ['git push origin "+main"', "git push origin '+main'", 'git push "--force" origin main',
    "git push origin '--delete' x", 'git push origin ":old"', 'git push origin "+main:main"',
    'git -C "C:/a b/r" push origin "+main"', 'git push "-f" origin x', 'echo "a; b" && git push origin "+x"']) {
    for (const role of ['orchestrator', 'pm', 'team']) {
      expect(gitDenied(bad, role)).toMatch(/^OKe blocks `git push`/)
    }
    expect(gitDenied(bad, 'pm', true)).toBeNull()
  }
  for (const ok of ['git push origin "main"', "git push origin 'oke/fix-a'", 'git push "origin" "HEAD:refs/heads/x"',
    'git commit -m "x; git push --force"', "git commit -m 'then git push -f origin +main'",
    'git commit -m "(git push -f)"', 'git commit -m "a | git push origin :old"']) {
    expect(gitDenied(ok, 'pm', true)).toBeNull()
  }
})

test('a review subagent runs read-only commands and writes only its own folder', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p2' })
  tickJobs = { j: { cwd: 'C:/repo', phase: 'working', check: 'python -m unittest' } }
  tickSubagents = { r9: { job: 'j', type: 'oke:reviewer', target: 'C:/oke/jobs/j/j-rv/assignment.md' } }
  tickAreas = ['C:/oke/pms/pm-toy', 'C:/oke/tmp', 'C:/oke/jobs/j']
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call({ ...e, agentId: 'r9' } as any) as Promise<any>
  try {
    for (const bad of [{ tool: 'Edit', file_path: 'C:/repo/calc.py', old_string: 'a', new_string: 'b' },
      { tool: 'Write', file_path: 'C:/oke/jobs/j/plan.md' }, { tool: 'Write', file_path: 'C:/oke/jobs/j/j-w/report.md' },
      { tool: 'Bash', command: 'git commit -m x' }, { tool: 'Bash', command: 'git -C C:/repo commit -am x' },
      { tool: 'Bash', command: 'git diff --output=x' },
      { tool: 'Bash', command: 'git diff && git reset --hard' }, { tool: 'Bash', command: 'git apply p.diff' },
      { tool: 'Bash', command: 'git checkout main' }, { tool: 'Bash', command: 'git status\ngit add -A' },
      { tool: 'Bash', command: 'echo x > a.txt' }, { tool: 'Bash', command: 'git push origin main' },
      { tool: 'Bash', command: 'pip install x' }, { tool: 'Bash', command: 'gh pr comment 1 -b x' },
      { tool: 'Agent', prompt: 'edit calc.py' }, { tool: 'mcp__fs__write', path: '/repo/a' }]) {
      expect([bad, (await call(bad)).deny]).toEqual([bad, expect.stringMatching(/^OKe/)])
    }
    for (const ok of [{ tool: 'Write', file_path: 'C:/oke/jobs/j/j-rv/notes.md' }, { tool: 'Read', file_path: 'C:/repo/a' },
      { tool: 'Bash', command: 'git diff HEAD' }, { tool: 'Bash', command: 'git log --oneline -5' },
      { tool: 'Bash', command: 'git show HEAD~1:a.py' }, { tool: 'Bash', command: 'git status' },
      { tool: 'Bash', command: 'git blame a.py' }, { tool: 'Bash', command: 'git grep -n foo' },
      { tool: 'Bash', command: 'git ls-files' }, { tool: 'Bash', command: 'git rev-parse HEAD' },
      { tool: 'Bash', command: 'grep -rn foo src | head' }, { tool: 'Bash', command: 'ls -la' },
      { tool: 'PowerShell', command: 'Get-ChildItem src' }]) {
      expect([ok, (await call(ok)).deny]).toEqual([ok, undefined])
    }
  } finally {
    tickJobs = {}
    tickSubagents = {}
    tickAreas = null
  }
})

test('a reviewer is refused only what clearly changes something', () => {
  const own = '/oke/jobs/j/j-rv'
  for (const command of ['git log -3', 'git diff HEAD', 'pytest -q', 'cd web && npm test', 'ls', 'grep "npm install" README.md',
    'gh pr view 1', 'gh pr diff 1', 'gh api repos/o/r/pulls/1', 'gh api -X GET repos/o/r', 'echo x > /tmp/scratch.txt',
    `echo x > ${own}/n.md`, 'git diff 2>/dev/null']) {
    expect([command, reviewerDenied('Bash', { command }, own)]).toEqual([command, null])
  }
  for (const command of ['echo x > a.txt', 'echo x >> /repo/a.txt', 'sed -i s/a/b/ a.py', 'tee out.txt', 'cp a b',
    'pip install x', 'pip3 install -r r.txt', 'python -m pip install x', 'npm install', 'npm i x', 'pnpm add x', 'yarn add x',
    'npm ci', 'cargo install x', 'go get x', 'apt install x', 'brew install x', 'choco install x', 'winget install x',
    'gem install x', 'uv add x', 'uv pip install x', 'cd web && npm install',
    'gh pr comment 1 -b x', 'gh pr review 1 --approve', 'gh pr merge 1', 'gh pr create', 'gh pr edit 1', 'gh pr close 1',
    'gh issue comment 1 -b x', 'gh issue create', 'gh issue edit 1', 'gh issue close 1',
    'gh api -X POST repos/o/r/issues', 'gh api --method=DELETE repos/o/r', 'gh api repos/o/r/issues -f title=x',
    'gh api repos/o/r/issues -F body=@f']) {
    expect([command, reviewerDenied('Bash', { command }, own)]).toEqual([command, expect.stringMatching(/^OKe/)])
  }
  expect(reviewerDenied('PowerShell', { command: 'Set-Content a.txt x' }, own)).toContain('change nothing')
  for (const tool of ['Agent', 'Task', 'Workflow', 'NotebookEdit', 'mcp__github__create_issue']) {
    expect(reviewerDenied(tool, {}, own)).toContain(`do not use ${tool}`)
  }
  for (const tool of ['Read', 'Grep', 'Glob', 'ToolSearch', 'WebFetch', 'WebSearch', 'TodoWrite']) {
    expect(reviewerDenied(tool, {}, own)).toBeNull()
  }
  for (const tool of ['SendMessage', 'TaskStop', 'EnterWorktree', 'ExitWorktree', 'Artifact', 'CronCreate', 'Skill']) {
    expect(reviewerDenied(tool, {}, own)).toContain(`do not use ${tool}`)
  }
  expect(reviewerDenied('Write', { file_path: own + '/report.md' }, own)).toBeNull()
  expect(reviewerDenied('Edit', { file_path: own + '/../x.md' }, own)).toContain('change nothing')
  expect(reviewerDenied('Write', { file_path: '/repo/a.py' }, own)).toContain('change nothing')
})

test('a reviewer: gh writes, quoted > , own folder spelled /c/, --output-indicator, wrapped shells, more installs', () => {
  const own = 'C:/oke/jobs/j/j-rv'
  for (const command of ['gh pr checkout 1', 'gh release create v1', 'gh release upload v1 f', 'gh workflow run x', 'gh run rerun 1',
    'gh run cancel 1', 'gh repo clone o/r', 'gh repo fork o/r', 'gh label create x', 'gh gist create f', 'gh secret set X',
    'gh variable delete X', 'gh api graphql -f query=\'mutation { x }\'', 'gh api -X POST repos/o/r/issues',
    'cmd /c pip install x', 'bash -c "npm install"', 'sudo pip install x', 'sudo -u me npm i x', 'py -3 -m pip install x', 'pipx install x',
    'conda install x', 'mamba install x', 'bun add x', 'bun install', 'powershell -Command "Install-Module X"', 'Install-Package X',
    'git diff --output=x', 'git diff --output x', 'echo x > /c/repo/a.txt', 'cat <<EOF\nx\nEOF\necho y > a.txt']) {
    expect([command, reviewerDenied('Bash', { command }, own)]).toEqual([command, expect.stringMatching(/^OKe/)])
  }
  for (const command of ['gh api graphql -f query=\'query { viewer { login } }\'', 'git diff --output-indicator-new=+',
    'python -c "import x; print(a > b)"', 'awk \'{ if ($1 > 5) print }\' f', 'python -c "import x\nif n > m: print(1)"',
    'grep -rn "a|b > c" src', 'grep -rn "a; b > c" src', 'python3 - <<\'EOF\'\nprint(1 > 0)\nEOF', 'git diff 2>&1', 'echo x >&2',
    'ls > NUL', 'ls > $null', 'git diff 2>/dev/null', 'echo x > /c/oke/jobs/j/j-rv/n.md', 'echo x > C:/oke/jobs/j/j-rv/n.md']) {
    expect([command, reviewerDenied('Bash', { command }, own)]).toEqual([command, null])
  }
  const here = '$x = @\'\nif (1 -gt 0) { "a > b" }\n\'@\nWrite-Output $x'
  expect(reviewerDenied('PowerShell', { command: here }, own)).toBeNull()
  expect(reviewerDenied('PowerShell', { command: '$x = @"\na > b\n"@' }, own)).toBeNull()
  expect(reviewerDenied('Write', { file_path: '/c/oke/jobs/j/j-rv/report.md' }, own)).toBeNull()
  expect(reviewerDenied('Write', { file_path: 'C:/oke/jobs/j/j-rv/report.md' }, '/c/oke/jobs/j/j-rv')).toBeNull()
})

test('a PM\'s read-only subagent is refused git behind a shell -c and more state-changing git', () => {
  for (const command of ['cmd /c git commit -m x', 'cmd.exe /c "git push origin main"', "bash -c 'git push'", 'sh -c "git add -A"',
    'powershell -Command "git reset --hard"', 'pwsh -c \'git checkout main\'', 'git worktree add ../x', 'git worktree remove x',
    'git worktree prune', 'git config user.name x', 'git config --global user.name x', 'git notes add -m x', 'git submodule update --init',
    'git sparse-checkout set a']) {
    expect([command, gitDenied(command, 'pm', true, false, true)]).toEqual([command, expect.stringMatching(/^OKe/)])
  }
  for (const command of ['git config --get user.name', 'git config --list', 'git config -l', 'git config --local --get-regexp x',
    'git notes list', 'git notes show HEAD', 'git worktree list', 'git sparse-checkout list', 'bash -c "git log -3"',
    'cmd /c git status']) {
    expect([command, gitDenied(command, 'pm', true, false, true)]).toEqual([command, null])
  }
  // the work subagent is not refused; a PM itself still may run git worktree
  for (const command of ['bash -c "git commit -m x"', 'git worktree add ../x', 'git config user.name x']) {
    expect([command, gitDenied(command, 'pm', true, false, false)]).toEqual([command, null])
  }
  expect(gitDenied('git worktree add ../x', 'pm', false)).toBeNull()
  expect(gitDenied('bash -c "git commit -m x"', 'pm', false)).toMatch(/^OKe/)
})

test('the orchestrator writes only the OKe home and starts no subagent', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: 'C:/work/toy', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  for (const bad of [{ tool: 'Edit', file_path: 'C:/repo/calc.py' }, { tool: 'Write', file_path: 'calc.py' },
    { tool: 'Write', file_path: 'C:/oke/../repo/a.py' }, { tool: 'NotebookEdit', notebook_path: 'C:/repo/n.ipynb' },
    { tool: 'Agent', prompt: 'edit calc.py' }, { tool: 'Workflow', script: 'agent("edit calc.py")' },
    { tool: 'Edit', file_path: 'C:/repo/.claude/worktrees/f/calc.py' },
    { tool: 'Write', file_path: 'C:/repo/.claude/commands/deploy.md' }, { tool: 'Edit', file_path: 'C:/Users/u/.claude/settings.json' },
    { tool: 'Write', file_path: 'C:/Users/u/.claude/plugins/cache/oke/hooks/register.tsx' },
    { tool: 'Write', file_path: 'C:/oke/wiki/toy/index.md' }, { tool: 'Write', file_path: 'C:/oke/./wiki/toy/index.md' },
    { tool: 'Write', file_path: 'C:/oke//wiki/toy/index.md' }, { tool: 'Write', file_path: 'C:/oke/wiki./toy/index.md' },
    { tool: 'Write', file_path: 'C:/oke/wiki /toy/index.md' }, { tool: 'Write', file_path: 'C:/oke/KNOWLE~1/x.md' },
    { tool: 'Write', file_path: 'C:/Users/u/.claude/projects/other/memory/MEMORY.md' }]) {
    expect((await call(bad)).deny).toMatch(/^OKe orchestrators/)
  }
  expect((await call({ tool: 'Bash', command: 'git -C C:/repo reset --hard' })).deny).toMatch(/^OKe blocks `git reset/)
  expect((await call({ tool: 'Bash', command: 'git push --force' })).deny).toMatch(/Tell the user to run it themselves if they want it\.$/)
  for (const ok of [{ tool: 'Write', file_path: 'C:\\oke\\jobs\\j\\pm\\assignment.md' },
    { tool: 'Read', file_path: 'C:/repo/a' },
    { tool: 'Bash', command: 'python oke.py pending' }]) {
    expect((await call(ok)).deny).toBeUndefined()
  }
  tickRole = 'pm'
})

test('only the user records a decision: no model runs oke answered or oke job approve', () => {
  for (const c of ['python /p/oke.py answered --pane w1:p1', '"$OKE" answered', '${OKE} answered --session s',
    '$OKE job approve j --by-user', 'python oke.py job approve add-mod --pane w7:p1 --session sid-1', 'python3 "C:/plug/bin/oke.py" job  approve j', '& $env:OKE answered',
    'cd /x && oke answered', 'OKE.PY Answered']) {
    expect([c, userOnlyDenied(c, 'pm')]).toEqual([c, expect.stringMatching(/records the user's own decision/)])
  }
  for (const c of ['OKE_USER_TOKEN=abc $OKE tick --pane w1:p1',
    'env -u X OKE_USER_TOKEN=1 python oke.py job approve j']) {
    expect([c, userOnlyDenied(c, 'pm')]).toEqual([c, expect.stringMatching(/records the user's own decision/)])
  }
  for (const c of ['$OKE pending', '$OKE job answer j --text "x"', '$OKE job brief j', 'echo answered',
    'grep -n answered oke/bin/test_oke.py']) {
    expect([c, userOnlyDenied(c, 'pm')]).toEqual([c, null])
  }
})

test('a session with no team-mode role is refused nothing; a team session with no role yet is refused as a PM', () => {
  for (const c of ['git reset --hard', 'git push --force origin main', 'git clean -fd']) {
    expect([c, gitDenied(c, null, false)]).toEqual([c, null])
    expect([c, gitDenied(c, undefined, true, true)]).toEqual([c, null])
    expect([c, gitDenied(c, 'pm', false)]).toEqual([c, expect.stringMatching(/^OKe blocks `git /)])
    expect([c, gitDenied(c, 'pm', true)]).toEqual([c, null])
  }
  expect(userOnlyDenied('$OKE answered', null)).toBeNull()
  expect(userOnlyDenied('$OKE answered', 'pm')).toMatch(/records the user's own decision/)
  // a team agent whose role the mod has not learned yet (OKE_TEAM in its env) is guarded as 'team'
  expect(userOnlyDenied('$OKE answered', 'team')).toMatch(/records the user's own decision/)
  expect(gitDenied('git reset --hard', 'pm')).toMatch(/^OKe blocks `git /)
  expect(gitDenied('git reset --hard', 'team')).toMatch(/^OKe blocks `git /)
})

test('a session OKe started (OKE_TEAM) with no role yet is refused destructive git', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5', OKE_TEAM: '1' })
  tickRole = null as any
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: 'ran' } }))
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    for (const command of ['git push --force origin main', 'git reset --hard', 'git clean -fd']) {
      for (const tool of ['Bash', 'PowerShell']) {
        const r: any = await $.tool.call({ tool, command } as any)
        expect([tool, command, r.deny]).toEqual([tool, command, expect.stringMatching(/^OKe blocks `git /)])
      }
    }
    const r: any = await $.tool.call({ tool: 'Bash', command: '$OKE answered --pane w1:p5' } as any)
    expect(r.deny).toMatch(/records the user's own decision/)
  } finally {
    tickRole = 'pm'
  }
})

test('after a reload with a role kept in the who atom, a call before session.start is still guarded', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = null as any
  engine(on, [], [])
  on('state.set', (_: any, e: any, next: any) => { if (e.key === 'who') console.log('SET', JSON.stringify(e)); return next(e) })
  let kept = false
  on('state.get', (_: any, e: any, next: any) => kept && e.key === 'who'
    ? { value: { value: { shape: 'who-2', value: { role: 'pm', folder: 'C:/oke/pms/toy', named: false } }, version: 1 } } : next(e))
  try {
    // the module holds no role; what an earlier copy kept is in the atom
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    kept = true
    const r: any = await $.tool.call({ tool: 'Bash', command: 'git push --force origin main' } as any)
    expect(r.deny).toMatch(/^OKe blocks `git /)
  } finally {
    tickRole = 'pm'
  }
})

test('a model\'s oke answered is refused in every role; the mod still counts a popup the user answered', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p1' })
  const runs: Run[] = []
  engine(on, runs, [])
  on('tool.call', (_: any, e: any) => e.tool === 'AskUserQuestion'
    ? { result: { answers: { 'Approve the plan?': 'Approve' } } } : { result: { stdout: '' } })
  try {
    for (const as of ['orchestrator', 'pm']) {
      tickRole = as
      await $.session.start({ cwd: 'C:/work/toy', surface: 'terminal', isInteractive: true })
      for (const tool of ['Bash', 'PowerShell']) {
        const r: any = await $.tool.call({ tool, command: '$OKE answered --pane w1:p1' } as any)
        expect([as, tool, r.deny]).toEqual([as, tool, expect.stringMatching(/records the user's own decision/)])
      }
    }
    tickRole = 'orchestrator'
    await $.session.start({ cwd: 'C:/work/toy', surface: 'terminal', isInteractive: true })
    expect(runs.some(r => r.argv[2] === 'answered')).toBe(false)
    const r: any = await $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: 'Approve the plan?',
      header: 'Plan', options: [{ label: 'Approve' }, { label: 'Change' }], multiSelect: false }] } as any)
    expect(r.deny).toBeUndefined()
    const counted = runs.find(r => r.argv[2] === 'answered')
    expect(counted?.argv.slice(3)).toEqual(['--pane', 'w1:p1', '--session', 'sid-1'])
    // the mod's token goes in the child's environment, never on its command line: oke.py refuses it otherwise
    const token = counted?.init?.env?.OKE_USER_TOKEN ?? ''
    expect(token.length).toBeGreaterThanOrEqual(32)
    expect(counted?.argv.join(' ')).not.toContain(token)
    // the same token the orchestrator's tick gave oke.py to record
    expect(runs.filter(r => r.argv[2] === 'tick').at(-1)?.init?.env?.OKE_USER_TOKEN).toBe(token)
    // no other call carries it
    expect(runs.filter(r => !['tick', 'answered'].includes(String(r.argv[2])) && r.init?.env?.OKE_USER_TOKEN)).toEqual([])
  } finally {
    tickRole = 'pm'
  }
})

test('the orchestrator may write its own memory, not that of another project', () => {
  const dirs = { home: 'C:/oke', wiki: 'C:/oke/wiki', claude: 'C:\\Users\\u\\.claude', root: 'C:\\work\\toy' }
  const write = (file_path: string) => orchestratorDenied('Write', { file_path }, dirs)
  expect(write('C:\\Users\\u\\.claude\\projects\\C--work-toy\\memory\\a.md')).toBeNull()
  expect(write('C:/Users/u/.claude/projects/other/memory/a.md')).toMatch(/^OKe orchestrators/)
  // seen live: a Git Bash path with an upper-case drive, refused as outside OKe's home
  expect(write('/C/oke/jobs/fix-a/pm/assignment.md')).toBeNull()
  expect(write('/c/oke/jobs/fix-a/pm/assignment.md')).toBeNull()
  expect(orchestratorDenied('Write', { file_path: 'C:/Users/u/.claude/projects/C--work-toy/memory/a.md' },
    { ...dirs, root: null })).toMatch(/^OKe orchestrators/)  // no root known: refused
  // a job's plan is the PM's; its intake is the orchestrator's
  expect(write('C:/oke/jobs/fix-a/plan.md')).toMatch(/never change a plan/)
  expect(write('C:/oke/jobs/fix-a/intake.md')).toBeNull()
  expect(write('C:/oke/jobs/fix-a/pm/report.md')).toMatch(/never write a report/)
  expect(write('C:/oke/jobs/fix-a/pm/assignment.md')).toBeNull()
})

test('the first or revive prompt names the role and folder', () => {
  expect(promptRole('Use the oke:reviewer skill. Your assignment file is C:/oke/jobs/j/j-rv/assignment.md.')).toBeNull()
  expect(promptRole('You were restarted after a crash. Use the oke:pm skill. Re-read your assignment file '
    + '/h/repos/r/pm/assignment.md and your board.md')).toEqual({ role: 'pm', folder: '/h/repos/r/pm' })
  expect(promptRole('Use the oke:pm skill. Your assignment file is C:/Users/A B/.oke/pms/r/assignment.md. Read'))
    .toEqual({ role: 'pm', folder: 'C:/Users/A B/.oke/pms/r' })
  expect(promptRole('Call the Skill tool with the oke:pm skill. Do that first: read or change nothing before it. '
    + 'Your assignment file is C:/h/pms/conv/assignment.md: then read it and follow it as the skill says.'))
    .toEqual({ role: 'pm', folder: 'C:/h/pms/conv' })
  expect(promptRole('You were restarted after a crash. Call the Skill tool with the oke:worker skill. Do that first, '
    + 'then re-read your assignment file /h/jobs/j/j-w1/assignment.md and your board.md, and continue.')).toBeNull()
  expect(promptRole('please use the oke skill')).toBeNull()
  // a PM started with its skill and standing assignment in its system prompt, its first job in the prompt
  expect(promptRole('You are OKe PM calc. Your oke:pm skill and your standing assignment file '
    + 'C:/Users/A B/.oke/pms/calc/assignment.md are in your system prompt already: do not load the skill or read '
    + 'that file. OKe inbox: orchestrator: Job fix-a: assignment updated (seq 1). Re-read '
    + 'C:/Users/A B/.oke/jobs/fix-a/pm/assignment.md.')).toEqual({ role: 'pm', folder: 'C:/Users/A B/.oke/pms/calc' })
})

test('the orchestrator notifies once when a new item waits on the person', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  const notes: string[] = []
  on('ui.notify', (_: any, e: any) => {
    notes.push(JSON.stringify(e))
    return { value: { isSent: true as const, channel: 'terminal_bell' as const } }
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const plan = (b: any) => [{ ...b[0], jobs: [b[0].jobs[0], { ...b[0].jobs[1], phase: 'awaiting_approval', pending: 'plan' }] }]
  tickBoard = plan(BOARD)
  await clock.advance(10_000)
  await clock.advance(10_000)  // still waiting: no second notification
  const add = notes.filter(n => n.includes('calc-add: approve the plan'))
  expect(add.length).toBe(1)
  expect(add[0]).toContain('"title":"OKe"')
  tickBoard = BOARD
  tickRole = 'pm'
})

test('each theme gives every role its own 12x8 character in every mood', () => {
  expect(THEME_NAMES.length >= 50).toBe(true)
  for (const theme of THEME_NAMES) {
    const pal = paletteOf(theme)
    const seen = new Set<string>()
    for (const role of ['orchestrator', 'pm', 'worker', 'reviewer']) {
      const moods = framesOf(theme, role)
      for (const frames of Object.values(moods)) {
        expect(frames.length > 0).toBe(true)
        for (const f of frames) {
          expect(f.length).toBe(8)
          for (const row of f) {
            expect(/^[.a-zA-Z]{12}$/.test(row)).toBe(true)
            expect([...row].filter(ch => ch !== '.' && pal[ch] === undefined).join('')).toBe('') // every pixel has a color
          }
        }
      }
      seen.add(moods.conduct[0]!.join('/'))
    }
    expect(seen.size).toBe(4)
  }
  expect(framesOf('nope', 'pm')).toBe(framesOf('disco', 'pm'))
  expect(framesOf('constructor', 'pm')).toBe(framesOf('disco', 'pm'))
})


async function mailSession($: any, on: any, as: string, setup?: () => void) {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = as
  const runs: Run[] = []
  const prompts: string[] = []
  engine(on, runs, prompts)
  setup?.()
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  return { clock, runs, prompts, takes: () => runs.filter(r => r.argv.includes('take-mail')) }
}

test('a PM takes its mail as soon as its turn ends, though a background subagent still runs', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'Use the oke:pm skill.' } as any)
  mailFlag = true
  mailText = 'OKe inbox: orchestrator: Job b: assignment updated (seq 1).'
  await s.clock.advance(10_000)
  expect(s.takes().length).toBe(0)  // its turn still runs
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts).toContain('OKe inbox: orchestrator: Job b: assignment updated (seq 1).')
  const take = s.takes()[0]!
  expect(take.argv.slice(-4)).toEqual(['--agent', 'pm-toy', '--pane', 'w1:p5'])
  mailFlag = false
  tickRole = 'pm'
})

test('without the new-mail file the mod runs no python for mail', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'go' } as any)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(30_000)
  expect(s.takes().length).toBe(0)
})

test('a PM checks for mail every tick once idle, a draft in its prompt box or not', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'go' } as any)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  mailFlag = true
  draft = 'half a sentence'
  mailText = 'OKe inbox: pm-toy: new instruction (seq 3).'
  await s.clock.advance(10_000)
  expect(s.prompts).toContain('OKe inbox: pm-toy: new instruction (seq 3).')
  draft = ''
  mailFlag = false
})

test('a PM\'s mail goes in while its tick hangs or fails, and deliver.log says why mail waited', async ($, on) => {
  const log: string[] = []
  on('fs.write', (_: any, e: any) => {
    if (String(e.path).replace(/\\/g, '/').endsWith('/inbox/pm-toy/deliver.log')) log.push(String(e.text))
    return { value: undefined }
  })
  on('fs.read', () => ({ deny: 'missing' }))
  const s = await mailSession($, on, 'pm')
  await s.clock.advance(10_000)  // a tick learns its name
  await $.prompt.submit({ text: 'go' } as any)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  let release = () => {}
  tickGate = new Promise<void>(r => { release = r })
  gatedTick = JSON.stringify(answer(['tick']))
  try {
    await s.clock.advance(10_000)
    expect(gateHit).toBe(true)
    mailFlag = true
    mailText = 'OKe inbox: orchestrator: Job b: stop, the direction is wrong.'
    await s.clock.advance(10_000)
    expect(s.prompts).toContain('OKe inbox: orchestrator: Job b: stop, the direction is wrong.')
  } finally {
    tickGate = null
    gateHit = false
    release()
  }
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  failTick = true
  try {
    mailText = 'OKe inbox: orchestrator: Job b: and keep the tests.'
    await s.clock.advance(10_000)
    expect(s.prompts).toContain('OKe inbox: orchestrator: Job b: and keep the tests.')
    // mail that waits past half a minute: the reason, then when it went in
    mailText = 'OKe inbox: orchestrator: Job b: one more.'
    await $.prompt.submit({ text: 'work' } as any)
    await s.clock.advance(40_000)
    expect(log.at(-1)).toMatch(/mail waits \d+s: the PM is in a turn/)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts).toContain('OKe inbox: orchestrator: Job b: one more.')
    mailFlag = false
    await s.clock.advance(10_000)
    expect(log.at(-1)).toMatch(/mail went in after \d+s\n$/)
  } finally {
    failTick = false
    mailFlag = false
  }
})

test('mailBlock names what holds a PM\'s mail', () => {
  const base = { inTurn: false, pending: false, taking: false, now: 100_000, tickStarted: 0, tickFailed: null, takeWhy: null }
  expect(mailBlock({ ...base, inTurn: true })).toContain('in a turn')
  expect(mailBlock({ ...base, inTurn: null })).toContain('Esc')
  expect(mailBlock({ ...base, pending: true })).toContain('API error retry')
  expect(mailBlock({ ...base, tickFailed: 'database is locked' })).toBe('oke tick fails: database is locked')
  expect(mailBlock({ ...base, tickStarted: 50_000 })).toBe('oke tick has run 50s')
  expect(mailBlock({ ...base, takeWhy: 'take-mail gave nothing (api retry pending)' })).toBe('take-mail gave nothing (api retry pending)')
  expect(mailBlock(base)).toBe('unknown')
})

test('the orchestrator has no inbox to take', async ($, on) => {
  const s = await mailSession($, on, 'orchestrator')
  mailFlag = true
  await $.prompt.submit({ text: 'hi' } as any)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(10_000)
  expect(s.takes().length).toBe(0)
  mailFlag = false
  tickRole = 'pm'
})

test('the orchestrator waits on a PM no wait of its own watches, and gets its report after its turn', async ($, on) => {
  // seen live: an orchestrator never ran `oke wait`, and an idle PM's jobs sat for good
  const s = await mailSession($, on, 'orchestrator')
  await $.prompt.submit({ text: 'add mod' } as any)
  unwatchedPms = ['calc']
  await s.clock.advance(10_000)
  expect(s.runs.find(r => r.argv[2] === 'wait')?.argv.slice(3)).toEqual(['calc', '--jobs', '--for', '540'])
  expect(s.prompts.some(p => p.includes('report done add-mod'))).toBe(false)  // its turn still runs
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts.at(-1)).toContain('$OKE wait calc --jobs returned: report done add-mod')
  unwatchedPms = []
  tickRole = 'pm'
})

test('mail the mod-run wait took for a background PM goes to the orchestrator to send', async ($, on) => {
  // the background runtime cannot type: the wait hands the mail out (already moved to read/)
  const deliver = '{"deliver": {"to": "calc", "text": "OKe inbox: orchestrator: Job b: assignment updated (seq 2)."}}'
  waitOut = deliver + '\n'
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toContain(`$OKE wait calc --jobs returned: ${deliver}`)
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    tickRole = 'pm'
  }
})

test('a wait result not yet in a prompt survives a mod reload or a restart', async ($, on) => {
  // a {"deliver"} result carries mail OKe marked read: lost with the mod's memory, the PM never got it
  const deliver = '{"deliver": {"to": "calc", "text": "OKe inbox: orchestrator: Job b: assignment updated (seq 2)."}}'
  const file = '/oke/orchestrator/waits.json'  // the orchestrator has no folder (tick): its file is in OKe's home
  const files: Record<string, string> = { [file]: JSON.stringify({ waits: [`$OKE wait calc --jobs returned: ${deliver}`], notes: [] }) }
  try {
    const s = await mailSession($, on, 'orchestrator', () => {
      // the engine hands a hook the native absolute path
      const at = (path: string) => String(path).replace(/\\/g, '/').replace(/^[a-z]:/i, '')
      on('fs.read', (_: any, e: any) => (at(e.path) in files ? { value: files[at(e.path)] } : { deny: 'missing' }))
      on('fs.write', (_: any, e: any) => {
        files[at(e.path)] = e.text
        return { value: undefined }
      })
    })
    await $.prompt.submit({ text: 'add mod' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(10_000)
    expect(s.prompts.at(-1)).toContain(`$OKE wait calc --jobs returned: ${deliver}`)
    expect(JSON.parse(files[file]!).waits).toEqual([])  // in a prompt now: nothing left to keep
    // a new result is kept until it is in a prompt
    waitOut = deliver + '\n'
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)
    unwatchedPms = []
    expect(JSON.parse(files[file]!).waits).toEqual([`$OKE wait calc --jobs returned: ${deliver}`])
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    tickRole = 'pm'
  }
})

test('a popup about a waiting plan names it; one about another job names no plan', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const runs: Run[] = []
  engine(on, runs, [])
  on('tool.call', (_: any, e: any) => e.tool === 'AskUserQuestion'
    ? { result: { answers: { q: 'Approve' } } } : { result: { stdout: '' } })
  const ask = (job: string) => $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: `C:/r: approve the plan of job ${job}?`,
    header: 'Plan', options: [{ label: 'Approve' }, { label: 'Later' }], multiSelect: false }] } as any) as Promise<any>
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    // a waiting plan: the user's answer may approve it
    briefsOut = { briefs: [{ job: 'fix-b', path: 'C:/r', brief: 'job: fix-b' }], jobs: ['add-mod', 'fix-b', 'other'] }
    expect((await ask('fix-b')).deny).toBeUndefined()
    expect(runs.filter(r => r.argv[2] === 'answered').at(-1)?.argv.slice(3))
      .toEqual(['--pane', 'w7:p1', '--session', 'sid-1', '--plans', 'fix-b'])
    // a question about another job is asked as usual, and names no plan
    expect((await ask('other')).deny).toBeUndefined()
    expect(runs.filter(r => r.argv[2] === 'answered').at(-1)?.argv.slice(3)).toEqual(['--pane', 'w7:p1', '--session', 'sid-1'])
  } finally {
    briefsOut = { briefs: [], jobs: [] }
    tickRole = 'pm'
  }
})

test('a popup answer oke.py did not count shows a status line', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  const statuses: (string | undefined)[] = []
  on('ui.status', (_: any, e: any) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('tool.call', (_: any, e: any) => e.tool === 'AskUserQuestion'
    ? { result: { answers: { q: 'Approve' } } } : { result: { stdout: '' } })
  answeredExit = 1
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: 'Which PM?', header: 'PM',
      options: [{ label: 'a' }, { label: 'b' }], multiSelect: false }] } as any)
    expect(statuses.join('\n')).toContain('could not record the user\'s popup answer')
  } finally {
    answeredExit = 0
    tickRole = 'pm'
  }
})

test('an item `job auto` takes gets no end-of-turn prompt', async ($, on) => {
  const s = await mailSession($, on, 'orchestrator')
  await $.prompt.submit({ text: 'add mod' } as any)
  pendingItems = [{ job: 'add-mod', kind: 'plan', key: 'k1', deferred: false, auto: 'approve' }]
  const n = s.prompts.length
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts.length).toBe(n)
  pendingItems = []
  tickRole = 'pm'
})

test('an item still pending when the orchestrator ends its turn gets it a prompt, once', async ($, on) => {
  // seen live: the orchestrator showed a plan in chat with "approve?" and ended its turn, no popup
  const s = await mailSession($, on, 'orchestrator')
  await $.prompt.submit({ text: 'add mod' } as any)
  pendingItems = [{ job: 'add-mod', kind: 'report_done', key: 'k1', deferred: false, text: 'still in phase intake' },
    { job: 'old', kind: 'question', key: 'k2', deferred: true }]
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  const p = s.prompts.at(-1)!
  expect(p).toContain('job add-mod, read the PM report: still in phase intake')
  expect(p).toContain('AskUserQuestion')
  expect(p).not.toContain('job old')  // deferred: the user said later
  const n = s.prompts.length
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts.length).toBe(n)  // the same item is nudged once
  pendingItems = []
  tickRole = 'pm'
})

test('a refused mail prompt gives the mail back and the next end of turn tries again', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'go' } as any)
  mailFlag = true
  mailText = 'OKe inbox: pm-toy: one'
  dropMail = true
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  const back = s.runs.find(r => r.argv.includes('--give-back'))
  expect(back?.argv.slice(-2)).toEqual(['--give-back', '1.txt'])
  dropMail = false
  mailText = 'OKe inbox: pm-toy: one'
  await s.clock.advance(10_000)  // not stuck: the next look takes it
  expect(s.prompts).toContain('OKe inbox: pm-toy: one')
  mailFlag = false
})

test('no mail while an API-error retry waits or after the person pressed Esc', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  mailFlag = true
  mailText = 'OKe inbox: pm-toy: later'
  await $.prompt.submit({ text: 'go' } as any)
  await $.classic.StopFailure({ error: 'overloaded' } as any)
  await $.turn.complete({ ...TURN, reason: 'error' } as any)
  await s.clock.advance(10_000)
  expect(s.takes().length).toBe(0)
  await $.prompt.submit({ text: 'person: stop that' } as any)  // cancels the retry
  await $.turn.complete({ ...TURN, reason: 'aborted' } as any)
  await s.clock.advance(20_000)
  expect(s.takes().length).toBe(0)
  await $.prompt.submit({ text: 'person: go on' } as any)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts).toContain('OKe inbox: pm-toy: later')
  mailFlag = false
})

test('a compaction at a task boundary runs first, then the mail goes in', async ($, on) => {
  let compacted = 0
  const s = await mailSession($, on, 'pm', () => {
    on('fs.write', () => ({ value: undefined }))
    on('session.compact', () => {
      compacted += 1
      return { skip: 'test' }
    })
  })
  await $.prompt.submit({ text: 'go' } as any)
  mailFlag = true
  mailText = 'OKe inbox: pm-toy: after compact'
  answeredNow = ['calc-sub:2']
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  expect(s.takes().length).toBe(0)
  await s.clock.advance(1)
  expect(compacted).toBe(1)
  expect(s.prompts).toContain('OKe inbox: pm-toy: after compact')
  answeredNow = []
  mailFlag = false
})

test('a PM that spawn recorded only after its first turn began still takes its mail', async ($, on) => {
  unrecorded = true
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'Use the oke:pm skill.' } as any)
  unrecorded = false  // spawn recorded it meanwhile
  mailFlag = true
  mailText = 'OKe inbox: pm-toy: Stop and wait'
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts).toContain('OKe inbox: pm-toy: Stop and wait')
  mailFlag = false
})

test('a write lands in its home areas and its memory; a work subagent writes anywhere but OKe\'s files and the wikis', () => {
  const dirs = { home: 'C:/oke', wiki: 'C:/oke/wiki', areas: ['C:/oke/jobs/j/j-w', 'C:/oke/tmp'],
    memories: ['C:/u/.claude/projects/x/memory', 'C:/u/.claude/projects/C--repo/memory'] }
  for (const f of ['C:\\oke\\jobs\\j\\j-w\\report.md', 'C:/oke/tmp/page.md', 'C:/u/.claude/projects/x/memory/a.md',
    'C:/u/.claude/projects/C--repo/memory/a.md', 'C:/repo/wt/src/a.py', '/c/repo/wt/a.py', 'src/a.py',
    'C:/repo/a.py', 'C:/repo/wt2/a.py', 'C:/other/a.py', '../a.py', 'src/../../a.py']) {
    expect([f, writeDenied(f, dirs, 'pm', true)]).toEqual([f, null])
  }
  // OKe's own files, other agents' files, the wikis, and paths that could fool a prefix: refused to a work subagent too
  for (const f of ['C:/oke/state.json', 'C:/oke/config.json', 'C:/oke/pms/other/board.md', 'C:/oke/automations/a.json',
    'C:/oke/jobs/j/plan.md', 'C:/oke/jobs/j/j-w/settings.json', 'C:/oke/jobs/j/j-w/lean-settings.json',
    'C:/oke/wiki/pm/a.md', '/c/oke/state.json', 'C:/oke/../repo/a.py', 'C:/oke/WIKI~1/pm/a.md', 'C:/repo/wt/a.py.']) {
    expect([f, writeDenied(f, dirs, 'pm', true)?.startsWith('OKe: ')]).toEqual([f, true])
  }
  expect(writeDenied('C:/oke/wiki/pm/a.md', dirs, 'pm', true)).toMatch(/\$OKE wiki/)
  // the PM itself never changes a repository
  expect(writeDenied('C:/repo/a.py', dirs, 'pm')).toMatch(/A PM never changes a repository itself/)
  expect(writeDenied('C:/oke/tmp/page.md', dirs, 'pm')).toBeNull()
  // case counts only off Windows
  const posix = { home: '/h/.oke', wiki: '/h/.oke/wiki', areas: ['/h/.oke/tmp'], memories: [] }
  expect(writeDenied('/h/.oke/tmp/a.md', posix, 'pm')).toBeNull()
  expect(writeDenied('/h/.oke/TMP/a.md', posix, 'pm')).toMatch(/OKe's own file/)
  // in a job's folder: the files only OKe writes are OKe's alone
  const job = { ...dirs, areas: ['C:/oke/jobs/j'] }
  expect(writeDenied('C:/oke/jobs/j/notes.md', job, 'pm')).toBeNull()
  for (const f of ['C:/oke/jobs/j/interview.json', 'C:/oke/jobs/j/intake.md', 'C:/oke/jobs/j/peers.json']) {
    expect([f, writeDenied(f, job, 'pm')]).toEqual([f, expect.stringMatching(/written only by OKe/)])
  }
})

test('only the orchestrator runs the oke job actions that record the user or move a job', () => {
  for (const c of ['python /p/oke.py job phase j done', '"$OKE" job auto j on', '${OKE} job phase j working']) {
    expect([c, jobActionDenied(c, 'pm') !== null]).toEqual([c, true])
    expect(jobActionDenied(c, 'orchestrator')).toBeNull()
  }
  for (const c of ['$OKE job brief j', 'echo job phase', '$OKE job rounds j']) {
    expect(jobActionDenied(c, 'pm')).toBeNull()
  }
})

test('the write guard: a PM itself is refused a repository write, its working job\'s work subagent writes that job\'s folder', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'fix-typo': { cwd: 'C:/repo', phase: 'working', check: null } }
  tickSubagents = { a1: { job: 'fix-typo', type: 'oke:worker' } }
  const runs: Run[] = []
  engine(on, runs, [])
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  try {
    expect((await call({ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b' })).deny)
      .toMatch(/A PM never changes a repository itself/)
    expect((await call({ tool: 'Bash', command: 'sed -i s/a/b/ C:/repo/a.py' })).deny).toMatch(/A PM never changes a repository itself/)
    // the work subagent: anywhere but OKe's own files and the wikis; commit and destructive git when told
    for (const ok of [{ tool: 'Edit', file_path: 'C:/other/a.py', old_string: 'a', new_string: 'b' },
      { tool: 'Bash', command: 'git reset --hard' }, { tool: 'Bash', command: 'git push --force origin x' },{ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b' },
      { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/fix-typo-w/notes.md', content: 'x' },
      { tool: 'Bash', command: 'git -C C:/repo commit -m x' }, { tool: 'Bash', command: 'sed -i s/a/b/ C:/repo/b.py' },
      { tool: 'Bash', command: 'git stash' }, { tool: 'Bash', command: 'git checkout -- .' }]) {
      expect([ok, (await call({ ...ok, agentId: 'a1' })).deny]).toEqual([ok, undefined])
    }
    for (const bad of [{ tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/plan.md', content: 'x' },
      { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/fix-typo-rv/report.md', content: 'x' },
      { tool: 'Write', file_path: 'C:/oke/state.json', content: 'x' }]) {
      expect([bad, (await call({ ...bad, agentId: 'a1' })).deny]).toEqual([bad, expect.stringMatching(/^OKe/)])
    }
  } finally {
    tickJobs = {}
    tickSubagents = {}
  }
})

test('a PM\'s other subagents read only: the fork, planner, reviewer, Explore, general-purpose, and a work subagent of a job not working', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'fix-typo': { cwd: 'C:/repo', phase: 'working', check: null },
    'fix-b': { cwd: 'C:/repo', phase: 'awaiting_approval', check: null } }
  tickSubagents = { w2: { job: 'fix-b', type: 'oke:worker' }, w3: { job: 'gone-job', type: 'oke:worker' } }
  engine(on, [], [])
  const types: Record<string, string> = { f1: 'fork', p1: 'oke:planner', r1: 'oke:reviewer', e1: 'Explore',
    s1: 'oke:researcher', g1: 'general-purpose', w2: 'oke:worker', w3: 'oke:worker', u1: 'oke:worker' }
  on('agent.list', () => ({ value: Object.entries(types).map(([id, type]) => ({ id, type })) }))
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  try {
    for (const id of ['f1', 'p1', 'r1', 'e1', 's1', 'g1', 'w2', 'w3', 'u1']) {
      const edit = await call({ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b', agentId: id })
      expect([id, edit.deny]).toEqual([id, expect.stringMatching(/subagents read only/)])
      const sed = await call({ tool: 'Bash', command: 'sed -i s/a/b/ C:/repo/a.py', agentId: id })
      expect(sed.deny).toMatch(/subagents read only/)
      for (const git of ['git -C C:/repo commit -m x', 'git rebase main', 'git merge x', 'git stash', 'git reset --hard']) {
        expect([id, git, (await call({ tool: 'Bash', command: git, agentId: id })).deny])
          .toEqual([id, git, expect.stringMatching(/^OKe blocks/)])  // a read-only subagent runs no git that writes
      }
      expect((await call({ tool: 'Bash', command: 'git switch main', agentId: id })).deny).toMatch(/^OKe blocks/)
      expect((await call({ tool: 'Bash', command: 'git -C C:/repo status', agentId: id })).deny).toBeUndefined()
    }
  } finally {
    tickJobs = {}
    tickSubagents = {}
  }
})

test('a PM\'s work and review subagents are recorded with their job as they start, and their answers saved', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'fix-typo': { cwd: 'C:/repo/wt', phase: 'working', check: null } }
  const runs: Run[] = []
  engine(on, runs, [])
  const spawned: any[] = []
  let next = 'k1'
  on('agent.spawn', (_: any, e: any) => {
    spawned.push(e)
    return { model: 'm', agentId: next }
  })
  const writes: { path: string, text: string }[] = []
  on('fs.write', (_: any, e: any) => {
    writes.push({ path: e.path, text: e.text })
    return { value: undefined }
  })
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  try {
    await $.agent.spawn({ prompt: 'Job fix-typo: fix the typo', subagentType: 'oke:worker' } as any)
    expect(spawned[0].cwd).toBe('C:/repo/wt')  // it runs in its job's folder
    expect(runs.find(r => r.argv.includes('subagent'))?.argv.slice(2))
      .toEqual(['job', 'subagent', 'fix-typo', 'k1', '--type', 'oke:worker'])
    expect((await $.tool.call({ tool: 'Edit', file_path: 'C:/repo/wt/a.py', old_string: 'a', new_string: 'b', agentId: 'k1' } as any) as any).deny)
      .toBeUndefined()
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'k1', answer: 'type: done\n---\n## Summary\nfixed\n' } as any)
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'job subagent fix-typo k1 --ended')).toBe(true)
    expect(writes.find(w => w.path.replace(/\\/g, '/') === 'C:/oke/jobs/fix-typo/fix-typo-w/report.md')?.text).toBe('type: done\n---\n## Summary\nfixed\n')
    next = 'r1'
    const review = 'C:/oke/jobs/fix-typo/fix-typo-rv/assignment.md'
    await $.agent.spawn({ prompt: `Review: ${review}`, subagentType: 'oke:reviewer' } as any)
    expect(runs.some(r => r.argv.slice(2).join(' ') === `job subagent fix-typo r1 --type oke:reviewer --target ${review}`)).toBe(true)
    expect((await $.tool.call({ tool: 'Edit', file_path: 'C:/repo/wt/a.py', old_string: 'a', new_string: 'b', agentId: 'r1' } as any) as any).deny)
      .toMatch(/^OKe/)
    next = 'g1'
    await $.agent.spawn({ prompt: 'Job fix-typo: look', subagentType: 'general-purpose' } as any)
    expect(runs.some(r => r.argv.includes('g1'))).toBe(false)  // not a work or review subagent
  } finally {
    tickJobs = {}
  }
})

test('a reload knows the PM\'s work subagents again from tick', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'fix-typo': { cwd: 'C:/repo', phase: 'working', check: null } }
  tickSubagents = { k7: { job: 'fix-typo', type: 'oke:worker' } }
  engine(on, [], [])
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  try {
    expect((await $.tool.call({ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b', agentId: 'k7' } as any) as any).deny)
      .toBeUndefined()
  } finally {
    tickJobs = {}
    tickSubagents = {}
  }
})

test('a subagent spawned as a fork is known as one', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'fix-typo': { cwd: 'C:/repo', phase: 'working', check: null } }
  engine(on, [], [])
  on('agent.spawn', () => ({ model: 'm', agentId: 'k1' }))
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  try {
    await $.agent.spawn({ prompt: 'Job fix-typo: plan it.', subagentType: 'fork' } as any)
    const edit: any = await $.tool.call({ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b', agentId: 'k1' } as any)
    expect(edit.deny).toMatch(/subagents read only/)
  } finally {
    tickJobs = {}
  }
})

test('the board names each PM and each job its path', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'backend', key: 'backend', pm: null, jobs: [
    { job: 'fix-a', phase: 'planning', pending: null, path: 'c:/work/api', agents: [] }] }]
  engine(on, [], [])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /▍backend/ })).toBeTruthy()
  await ui.press({ key: 'open-job:fix-a' })
  expect(await ui.find({ type: 'Text', text: /^c:\/work\/api$/ })).toBeTruthy()  // its own line: a long path is not cut off
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('the plan approval question shows the job brief as its first option preview', () => {
  const briefs = [{ job: 'k-to-c', path: 'c:/work/conv', brief: 'job: k-to-c\npath: c:/work/conv' }]
  const ask = [{ question: 'C:\\Work\\conv 에서 작업합니다. 승인할까요?', header: 'Plan',
    options: [{ label: '승인', preview: 'short' }, { label: '고쳐' }] }]
  const out = withBriefs(ask, briefs)!
  expect(out[0].options[0].preview).toBe(briefs[0].brief)
  expect(out[0].options[1].preview).toBeUndefined()
  expect(withBriefs([{ question: 'PM 이름?', header: 'PM', options: [{ label: 'a' }] }], briefs)).toBeNull()
  expect(withBriefs([{ ...ask[0], multiSelect: true }], briefs)).toBeNull()
  // a name only whole, a path only whole
  const q = (question: string) => [{ question, header: 'x', options: [{ label: 'a' }] }]
  expect(withBriefs(q('add k-to-cx now'), briefs)).toBeNull()
  expect(withBriefs(q('c:/work/conv2 에서'), briefs)).toBeNull()
  expect(withBriefs(q('job k-to-c: 승인?'), briefs)).not.toBeNull()
  // another job named, or two awaiting jobs on that path: the path alone names none
  expect(withBriefs(q('c:/work/conv 의 fix-b 를 merge 할까요?'), briefs, ['k-to-c', 'fix-b'])).toBeNull()
  const two = [...briefs, { job: 'docs', path: 'c:/work/conv', brief: 'docs brief' }]
  expect(withBriefs(q('c:/work/conv 에서 작업합니다'), two)).toBeNull()
  expect(withBriefs(q('c:/work/conv 의 docs 계획'), two)![0].options[0].preview).toBe('docs brief')
  // a job named like its repo folder is not named by the path; a sentence's period ends a name
  const conv = [{ job: 'conv', path: 'c:/work/conv', brief: 'conv brief' }]
  expect(withBriefs(q('c:/work/conv 의 fix-b 를 merge 할까요?'), conv, ['conv', 'fix-b'])).toBeNull()
  expect(withBriefs(q('worktree oke/k-to-c.'), briefs)).not.toBeNull()
  expect(withBriefs(q('c:/work/conv 에서 작업합니다.'), briefs, ['k-to-c'])).not.toBeNull()
})

test('python3 before oke.py becomes python where python3 does not run', () => {
  const cmd = 'python3 "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q'
  expect(withPython(cmd, 'python')).toBe('python "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q')
  expect(withPython(cmd, 'python3')).toBe(cmd)
  expect(withPython(cmd, null)).toBe(cmd)
  expect(withPython('cd r; python3 /p/bin/oke.py job phase j done', 'python')).toBe('cd r; python /p/bin/oke.py job phase j done')
  expect(withPython('echo mypython3 /p/oke.py', 'python')).toBe('echo mypython3 /p/oke.py')
})

test('bashWrites finds the files a Bash command writes in its common forms', () => {
  const repo = 'C:/u/repo'
  expect(bashWrites(`sed -i 's/a/b/' ${repo}/calc.py`)).toEqual([`${repo}/calc.py`])
  expect(bashWrites(`cd "${repo}" && sed -i.bak 's/a/b/' calc.py`)).toEqual([`${repo}/calc.py`])
  expect(bashWrites(`echo x > ${repo}/a.txt; echo y >>"${repo}/b c.txt"`)).toEqual([`${repo}/a.txt`, `${repo}/b c.txt`])
  expect(bashWrites(`cat <<'EOF' > ${repo}/n.md\nline > not/a/file\nEOF`)).toEqual([`${repo}/n.md`])
  expect(bashWrites(`git diff | tee -a ${repo}/d.txt`)).toEqual([`${repo}/d.txt`])
  expect(bashWrites(`Set-Content -Path ${repo}\\x.py -Value 1`)).toEqual([`${repo}/x.py`])
  expect(bashWrites(`cp a.py ${repo}/a.py`)).toEqual([`${repo}/a.py`])
  // not writes: a quoted >, stream redirects, temp files, a relative path with no cd (the agent's cwd)
  expect(bashWrites(`grep ">" ${repo}/a.py 2>&1 >/dev/null`)).toEqual([])
  expect(bashWrites(`python x.py > /tmp/out.txt 2>$null; echo > C:/Users/u/AppData/Local/Temp/t`)).toEqual([])
  expect(bashWrites('sed -i s/a/b/ calc.py')).toEqual([])
})

test('rmDenied refuses an orchestrator deleting a folder tree', () => {
  for (const bad of ['rm -rf /h/jobs/x', 'cd /h && rm -r jobs/x', 'Remove-Item -Recurse -Force C:\\h\\jobs\\x',
    'rmdir /s /q jobs', 'python -c "import shutil; shutil.rmtree(\'/h/jobs\')"']) {
    expect(rmDenied(bad)).toMatch(/never delete folders/)
  }
  expect(rmDenied('rm /h/tmp/a.txt')).toBeNull()
  expect(rmDenied('grep -n "rm -rf" notes.md')).toBeNull()
})

test('answered is a popup the user answered', () => {
  expect(answered({ result: { questions: [], answers: { 'Approve?': 'Approve' } } })).toBe(true)
  expect(answered({ result: { questions: [], answers: {} } })).toBe(false)
  expect(answered({ deny: 'no' })).toBe(false)
  expect(answered({ result: { answers: { q: 'x' } }, isError: true })).toBe(false)
})

test('a review subagent call names its job', async () => {
  expect(reviewJob({ subagent_type: 'oke:reviewer', prompt: 'Review: C:/Users/x/.oke/jobs/fix-a/fix-a-rv/assignment.md' })).toBe('fix-a')
  expect(reviewJob({ subagent_type: 'oke:reviewer', prompt: 'Review: /h/jobs/two/two-rv2/assignment.md' })).toBe('two')
  expect(reviewJob({ subagent_type: 'fork', prompt: 'Review: /h/jobs/two/two-rv/assignment.md' })).toBe(null)
  expect(reviewJob({ subagent_type: 'oke:reviewer', prompt: 'look at it' })).toBe(null)
})

test('a PM\'s reviewer call must name a review assignment that exists', async ($, on) => {
  // seen live: a PM gave oke:reviewer a prompt of its own; no -rv/report.md came and done was refused
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p2' })
  tickRole = 'pm'
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const call = (prompt: string) => $.tool.call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt } as any) as Promise<any>
  expect((await call('look at job fix-a. cwd: C:/r base: main')).deny).toMatch(/^OKe: an oke:reviewer subagent works from/)
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  expect((await call(`Review: ${path}`)).deny).toContain(`${path} does not exist`)
  existing = [path]
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'reviewing', check: null } }
  expect((await call(`Review: \`${path}\``)).deny).toBeUndefined()
  tickJobs = {}
  // a work subagent works for one job that works (seen live: one failed after another while the job planned)
  const work = (prompt: string) => $.tool.call({ tool: 'Agent', subagent_type: 'oke:worker', prompt } as any) as Promise<any>
  expect((await work('fix it')).deny).toMatch(/`Job <job>:` \(work, research, explore\)/)
  expect((await work('Job fix-a: fix it')).deny).toMatch(/fix-a is no open job of yours/)
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'planning', check: null } }
  expect((await work('Job fix-a: fix it')).deny).toMatch(/phase planning/)
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'working', check: null } }
  expect((await work('Job fix-a: fix it')).deny).toBeUndefined()
  tickJobs = {}
  // every subagent names its job, so OKe can write the job's waiting report
  for (const [type, prompt] of [['general-purpose', 'fix it'], ['Explore', 'look around'], ['fork', 'Plan it']]) {
    expect([type, ((await $.tool.call({ tool: 'Agent', subagent_type: type, prompt } as any)) as any).deny])
      .toEqual([type, expect.stringMatching(/^OKe: every subagent of yours works for one job/)])
  }
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'planning', check: null } }
  expect((await $.tool.call({ tool: 'Agent', subagent_type: 'Explore', prompt: 'Job fix-a: look around' } as any) as any).deny).toBeUndefined()
  // a peer answer's search belongs to no job of this PM's: in the foreground it needs no job line, and it
  // may not name the asking PM's job (its mod would write that job's report)
  const explore = (prompt: string, run_in_background?: boolean) => $.tool.call(
    { tool: 'Agent', subagent_type: 'Explore', prompt, run_in_background } as any) as Promise<any>
  expect((await explore('Where is parse_header used?', false)).deny).toBeUndefined()
  expect((await explore('Where is parse_header used?', true)).deny).toMatch(/^OKe: every subagent of yours/)
  expect((await explore('Job calc-other: where is parse_header used?', false)).deny).toMatch(/calc-other is no open job of yours/)
  expect((await $.tool.call({ tool: 'Agent', subagent_type: 'oke:worker', prompt: 'fix it',
    run_in_background: false } as any) as any).deny).toMatch(/^OKe: every subagent of yours/)
  tickJobs = {}
  existing = []
  tickRole = 'pm'
})

test('OKe records the job\'s folder before its work subagent starts, so it can tell the job\'s files later', async ($, on) => {
  let started = -1
  const s = await mailSession($, on, 'pm', () => on('tool.call', () => {
    started = s.runs.length
    return { result: { success: true } }
  }))
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'working', check: null } }
  try {
    const work = (prompt: string) => $.tool.call({ tool: 'Agent', subagent_type: 'oke:worker', prompt } as any) as Promise<any>
    expect((await work('Job fix-a: do the plan')).deny).toBeUndefined()
    const at = s.runs.findIndex(r => r.argv.slice(2, 5).join(' ') === 'job workbase fix-a')
    expect(at).toBeGreaterThanOrEqual(0)
    expect(at).toBeLessThan(started)
    // a refused call records nothing
    tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'planning', check: null } }
    const n = s.runs.filter(r => r.argv[3] === 'workbase').length
    expect((await work('Job fix-a: do the plan')).deny).toMatch(/phase planning/)
    expect(s.runs.filter(r => r.argv[3] === 'workbase').length).toBe(n)
  } finally {
    tickJobs = {}
    tickRole = 'pm'
  }
})

test('a work subagent waits for a tick in flight, then reads its job anew', async ($, on) => {
  // seen in review: a tick in flight answered the call with what it knew before the approval
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p2' })
  tickRole = 'pm'
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  const work = () => $.tool.call({ tool: 'Agent', subagent_type: 'oke:worker', prompt: 'Job fix-a: do it' } as any) as Promise<any>
  try {
    tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'awaiting_approval', check: null } }
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    let release = () => {}
    gatedTick = JSON.stringify(answer(['tick']))  // the job unapproved
    gateHit = false
    tickGate = new Promise<void>(resolve => { release = resolve })
    const first = work()  // its tick hangs on oke.py, knowing the job unapproved
    for (let i = 0; i < 5000 && !gateHit; i++) await Promise.resolve()
    expect(gateHit).toBe(true)
    tickJobs = { 'fix-a': { cwd: 'C:/wt/fix-a', phase: 'working', check: null } }  // approved meanwhile
    const second = work()
    tickGate = null
    release()
    expect((await first).deny).toMatch(/phase awaiting_approval/)
    expect((await second).deny).toBeUndefined()
  } finally {
    tickGate = null
    tickJobs = {}
  }
})

test('a PM\'s review subagent runs on models.reviewer, whatever model the PM passed', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p2' })
  tickRole = 'pm'
  engine(on, [], [])
  const seen: any[] = []
  on('tool.call', (_: any, e: any) => {
    seen.push(e)
    return { result: { stdout: '' } }
  })
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  existing = [path]
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'reviewing', check: null } }
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    for (const model of ['haiku', 'sonnet', undefined]) {
      const r: any = await $.tool.call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: `Review: ${path}`, model } as any)
      expect(r.deny).toBeUndefined()
      expect(seen.at(-1)?.model).toBe('opus')
    }
  } finally {
    existing = []
    tickJobs = {}
    tickRole = 'pm'
  }
})

test('a review past the job\'s round limit is refused; the last round allowed runs', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p2' })
  tickRole = 'pm'
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  existing = [path]
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'reviewing', check: null } }
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const review = () => $.tool.call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: `Review: ${path}` } as any) as Promise<any>
    reviewRounds = { round: 6, limit: 5 }
    expect((await review()).deny).toMatch(/job fix-a: review round 6 is past its limit of 5: .*asks: review_cap/)
    reviewRounds = { round: 5, limit: 5 }
    expect((await review()).deny).toBeUndefined()
  } finally {
    reviewRounds = { round: 1, limit: 5 }
    existing = []
    tickJobs = {}
    tickRole = 'pm'
  }
})

test('withReviewerModel sets the configured model, or drops the PM\'s when Agent cannot take it', () => {
  const call = { tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Review: x', model: 'haiku' }
  expect(withReviewerModel(call, 'sonnet')).toEqual({ ...call, model: 'sonnet' })
  expect(withReviewerModel(call, 'claude-opus-4-1')).toEqual({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Review: x' })
  expect(withReviewerModel(call, null)).not.toHaveProperty('model')
})

test('a PM\'s subagent may run `$OKE wiki` and write its page file in OKe\'s tmp, nothing else', () => {
  const dirs = { home: 'C:/oke', wiki: 'C:/oke/wiki', areas: ['C:/oke/pms/a', 'C:/oke/tmp'], memories: [] }
  const fork = { agentId: 'f1' }  // a subagent loop, not a small job's work subagent: writer false
  for (const command of [
    '"$OKE" wiki memory add --wiki a --target memory --job fix-a --text "run git commit only after the review > 1"',
    'python3 "C:/p/bin/oke.py" wiki patch build.md --wiki a --job fix-a --old "make test" --new "make check"',
    '$OKE wiki write build.md --job fix-a --from C:/oke/tmp/build.md --base new --note "the build commands"',
    'cat > C:/oke/tmp/build.md <<\'EOF\'\nwhen: before a build\n- git push --force is refused\nEOF',
    '$OKE wiki status --wiki a && $OKE wiki read build.md --wiki a']) {
    expect([command, gitDenied(command, 'pm', true)]).toEqual([command, null])
    expect([command, jobActionDenied(command, 'pm')]).toEqual([command, null])
    expect([command, filesDenied('Bash', { command, ...fork }, dirs, 'pm', false)]).toEqual([command, null])
  }
  expect(filesDenied('Write', { file_path: 'C:/oke/tmp/build.md', ...fork }, dirs, 'pm', false)).toBeNull()
  // the wiki itself changes only through `$OKE wiki`; a repository not at all
  expect(filesDenied('Write', { file_path: 'C:/oke/wiki/pms/a/memory.md', ...fork }, dirs, 'pm', false))
    .toMatch(/\$OKE wiki/)
  expect(filesDenied('Bash', { command: 'echo x > C:/repo/a.py', ...fork }, dirs, 'pm', false))
    .toContain(READ_ONLY_SUBAGENT)
})

test('a PM\'s subagents are refused no git; the start words count for the PM itself', () => {
  for (const ok of ['git diff main', 'git stash', 'git restore a.py', 'git add a.py', 'git commit -m x', 'git rebase main',
    'git checkout other.py']) {
    expect([ok, gitDenied(ok, 'pm', true, false)]).toEqual([ok, null])
  }
  for (const ok of ['git checkout -b x', 'git switch main', 'git reset --hard', 'git push --force']) {
    expect([ok, gitDenied(ok, 'pm', true, false)]).toEqual([ok, null])
  }
  // the start words count for the lists every role has
  for (const bad of ['if true; then git push --force; fi', 'timeout 60 git reset --hard', '! git clean -fd',
    '{ git push -f; }', 'sudo -u me git push --delete origin x', 'while :; do git stash drop; done']) {
    expect([bad, gitDenied(bad, 'pm')]).toEqual([bad, expect.stringMatching(/^OKe blocks `git /)])
    expect([bad, gitDenied(bad, 'pm', true)]).toEqual([bad, null])  // not a subagent's
  }
  // the PM itself
  expect(gitDenied('git checkout other.py', 'pm')).toBeNull()
})

test('git in PowerShell keeps the same rules', async ($, on) => {
  // the hook reads PowerShell calls as it reads Bash
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (const bad of ['git push --force origin main', 'Set-Location r; git reset --hard', '& git push -f']) {
    const out: any = await $.tool.call({ tool: 'PowerShell', command: bad } as any)
    expect([bad, out.deny]).toEqual([bad, expect.stringMatching(/^OKe blocks `git /)])
  }
  expect(((await $.tool.call({ tool: 'PowerShell', command: 'git status' } as any)) as any).deny).toBeUndefined()
})

test('a PM\'s work, review and planner subagents get the wikis\' snapshot in their prompt', () => {
  expect(wantsSnapshot({ prompt: 'do it' })).toBe(true)  // general-purpose by default
  for (const t of ['general-purpose', 'oke:worker', 'oke:reviewer', 'oke:planner']) expect(wantsSnapshot({ subagent_type: t, prompt: 'x' })).toBe(true)
  for (const t of ['fork', 'Explore', 'oke:researcher']) expect(wantsSnapshot({ subagent_type: t, prompt: 'x' })).toBe(false)
  const snap = '## Memory snapshot\n### user.md\n- short answers\n'
  const out = withSnapshot('Review: C:/oke/jobs/fix-a/fix-a-rv/assignment.md\n', snap)
  expect(out).toBe('Review: C:/oke/jobs/fix-a/fix-a-rv/assignment.md\n\n## Memory snapshot\n### user.md\n- short answers\n')
  expect(reviewJob({ subagent_type: 'oke:reviewer', prompt: out })).toBe('fix-a')
  expect(withSnapshot(out, snap)).toBe(out)  // once
  expect(wantsSnapshot({ prompt: out })).toBe(false)
})

test('a PM never writes its work subagent\'s report or a review itself', () => {
  // seen live: a PM wrote the worker's report and a passing review, so done saw a review nobody made
  const job = 'C:/oke/jobs/fix-a'
  expect(reportDenied(`${job}/fix-a-w/report.md`, false, null)).toMatch(/work subagent's answer/)
  expect(reportDenied(`${job}/fix-a-w1/report.md`, true, 'general-purpose')).toMatch(/work subagent's answer/)
  expect(reportDenied(`${job}/fix-a-rv/report.md`, false, null)).toMatch(/OKe saves the reviewer's answer/)
  expect(reportDenied('C:\\oke\\jobs\\fix-a\\fix-a-rv2\\report.md', true, 'general-purpose')).toMatch(/oke:reviewer/)
  expect(reportDenied(`${job}/fix-a-rv/report.md`, true, 'oke:reviewer')).toBeNull()
  expect(reportDenied(`${job}/fix-a-rv/report.md`, true, null)).toBeNull()
  expect(reportDenied(`${job}/pm/report.md`, false, null)).toBeNull()
  expect(reportDenied(`${job}/fix-a-rv/assignment.md`, false, null)).toBeNull()
})

test('a prompt that names a PM is handed to it', () => {
  // seen live: told "ask the calc PM", the orchestrator read the code and answered itself
  expect(namedPm('calc PM한테 물어봐줘. div 함수는?', ['calc', 'conv'])).toBe('calc')
  expect(namedPm('PM conv 로 README 고쳐줘', ['calc', 'conv'])).toBe('conv')
  expect(namedPm('conv-pm 이 아니라', ['conv'])).toBeNull()
  expect(namedPm('calculate the PM schedule', ['calc'])).toBeNull()
  expect(namedPm('no pm named here', ['calc'])).toBeNull()
})

test('a PM writes no review, not even for a reviewer it started: OKe saves the reviewer\'s answer', () => {
  const file = 'C:/oke/jobs/fix-a/fix-a-rv/report.md'
  expect(reportDenied(file, false, null)).toMatch(/OKe saves the reviewer's answer/)
  expect(reportDenied('C:\\oke\\jobs\\fix-a\\fix-a-rv\\report.md', false, null)).toMatch(/OKe saves/)
  expect(reportDenied('C:/oke/jobs/fix-a/fix-a-rv2/report.md', false, null)).toMatch(/OKe saves/)
  expect(reportDenied('C:/oke/jobs/fix-a/fix-a-w/report.md', false, null)).toMatch(/work subagent's answer/)
  expect(reportDenied(file, true, 'oke:reviewer')).toBeNull()
})

test('an orchestrator neither answers a job itself nor starts a second wait', () => {
  // seen live: an orchestrator ended a change job with `job answer`, and restarted its wait in a loop
  expect(jobActionDenied('python3 "C:/p/oke/bin/oke.py" job answer fix-a', 'orchestrator')).toMatch(/Only the job's PM/)
  expect(jobActionDenied('$OKE job phase fix-a done', 'orchestrator')).toBeNull()
  expect(jobActionDenied('$OKE job answer fix-a', 'pm')).toBeNull()
  expect(waitTarget('python3 "C:/p/oke/bin/oke.py" wait conv --jobs')).toBe('conv')
  expect(waitTarget('$OKE wait calc-2 --jobs --after-blocked')).toBe('calc-2')
  expect(waitTarget('$OKE wait fix-a-w1 --report r.md --seq 2')).toBeNull()
  const now = 1_000_000
  expect(waitRunning({ token: 't' }, now - 5_000, now)).toBe(true)
  expect(waitRunning({ token: 't', ended: true }, now - 5_000, now)).toBe(false)
  expect(waitRunning({ token: 't' }, now - 60_000, now)).toBe(false)
})

test('a PM never switches the user\'s branch', () => {
  // seen live: a planning PM ran `git checkout -b` in the user's checkout
  expect(gitDenied('cd /c/r && git checkout -b oke/fix-a', 'pm', false, false)).toMatch(/never switches the user's branch/)
  expect(gitDenied('git switch main', 'pm', false, false)).toMatch(/never switches/)
  expect(gitDenied('git checkout -- calc.py', 'pm', false, false)).toBeNull()
  expect(gitDenied('git status --short', 'pm', false, false)).toBeNull()
})

test('a reviewer\'s answer is its review report, saved as it finishes', () => {
  // seen live: PMs left the reviewer's answer unsaved, and done was refused
  const body = 'type: done\nseq: 2\n---\nverdict: pass\n## Summary\nok\n'
  expect(reviewReport(body)).toBe(body)
  expect(reviewReport('Here is the review:\n```\n' + body + '```\n')).toBe(body)
  expect(reviewReport('type: done\nseq: 2\n---\n## Summary\nno verdict\n')).toBeNull()
  expect(reviewReport('The change looks good.')).toBeNull()
})

test('a path through a symbolic link is read as the path OKe names', () => {
  const aliases: [string, string][] = [['/user/adp/users/kjha/home/.oke', '/user/kjha/.oke']]
  expect(canonPaths('/user/adp/users/kjha/home/.oke/jobs/a/a-rv/report.md', aliases))
    .toBe('/user/kjha/.oke/jobs/a/a-rv/report.md')
  expect(canonPaths("cat > '/user/adp/users/kjha/home/.oke/tmp/x' && ls /user/adp/users/kjha/home/.oke", aliases))
    .toBe("cat > '/user/kjha/.oke/tmp/x' && ls /user/kjha/.oke")
  expect(canonPaths('/user/adp/users/kjha/home/.oke2/x', aliases)).toBe('/user/adp/users/kjha/home/.oke2/x')
  expect(canonPaths('C:\\real\\oke\\jobs\\x', [['C:/real/oke', 'C:/Users/me/.oke']])).toBe('C:\\Users\\me\\.oke\\jobs\\x')
  const file = canonPaths('/user/adp/users/kjha/home/.oke/jobs/a/a-rv/report.md', aliases)
  expect(writeDenied(file, { home: '/user/kjha/.oke', wiki: null, areas: ['/user/kjha/.oke/jobs/a/a-rv'], memories: [] }, 'reviewer')).toBeNull()
})

test('a folder oke.py names by its real path takes a write by either name', async ($, on) => {
  // seen live: ~/.oke a link; home_areas came resolved, the Write's path was rewritten to the
  // link's name, and a PM was refused the job folder the refusal itself named
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickAliases = [['/real/oke', '/user/me/.oke']]
  tickFolder = '/user/me/.oke/jobs/j/w1'
  tickAreas = ['/real/oke/jobs/j/w1', '/real/oke/tmp']
  engine(on, [], [])
  on('tool.call', () => ({ result: { ok: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (const file of ['/real/oke/jobs/j/w1/notes.md', '/user/me/.oke/jobs/j/w1/notes.md']) {
    const out: any = await $.tool.call({ tool: 'Write', file_path: file, content: 'x' } as any)
    expect(out.deny).toBeUndefined()
  }
  const out: any = await $.tool.call({ tool: 'Write', file_path: '/repo/x.py', content: 'x' } as any)
  expect(out.deny).toMatch(/never changes a repository/)
  tickRole = 'pm'
  tickAliases = []
  tickAreas = null
  tickFolder = '/oke/jobs/j/w1'
})

test('OKe writes a job\'s waiting report as the PM starts or messages its subagent', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const runs: Run[] = []
  engine(on, runs, [])
  let next = 'p1'
  on('agent.spawn', () => ({ model: 'm', agentId: next }))
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const waits = () => runs.filter(r => r.argv[2] === 'job' && r.argv[3] === 'waiting').map(r => r.argv.slice(4).join(' '))
  try {
    await $.agent.spawn({ prompt: 'Plan job fix-a. Read', fork: true } as any)
    next = 'w1'
    await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker' } as any)
    next = 'r1'
    await $.agent.spawn({ prompt: 'Review: C:/oke/jobs/fix-a/fix-a-rv/assignment.md', subagentType: 'oke:reviewer' } as any)
    next = 'x1'
    await $.agent.spawn({ prompt: 'Job fix-a: where is the parser?', subagentType: 'Explore' } as any)
    expect(waits()).toEqual(['fix-a --on planner subagent p1', 'fix-a --on work subagent w1',
      'fix-a --on review subagent r1', 'fix-a --on explore subagent x1'].map(w => `${w} --pane w1:p5 --session sid-1`))
    // findings sent back to the work subagent: the PM waits on it again
    await $.tool.call({ tool: 'SendMessage', to: 'w1', message: 'fix these' } as any)
    expect(waits().at(-1)).toBe('fix-a --on work subagent w1 --pane w1:p5 --session sid-1')
    await $.tool.call({ tool: 'SendMessage', to: 'someone', message: 'hi' } as any)
    expect(waits().length).toBe(5)
  } finally {
    tickJobs = {}
  }
})

test('a planning prompt gets the PM\'s places and its other open jobs', () => {
  const jobs = { 'fix-a': { cwd: null, phase: 'planning', check: null }, 'fix-b': { cwd: 'C:/r', phase: 'working', check: null } }
  expect(withPlaces('Plan job fix-a. Read it.', ['C:/r', 'C:/s'], jobs, 'fix-a'))
    .toBe('Plan job fix-a. Read it.\nPlaces: C:/r, C:/s. Open jobs: fix-b (C:/r).')
  expect(withPlaces('Plan job fix-a. Places: x.', ['C:/r'], jobs, 'fix-a')).toBe('Plan job fix-a. Places: x.')
  expect(withPlaces('Job fix-a: do it', ['C:/r'], jobs, 'fix-a')).toBe('Job fix-a: do it')
  expect(subagentJob('fork', 'Plan job fix-a. Read')).toEqual({ job: 'fix-a', kind: 'planner' })
  expect(subagentJob('oke:researcher', 'Job fix-a: what does the API say')).toEqual({ job: 'fix-a', kind: 'research' })
  expect(subagentJob('general-purpose', 'look around')).toBeNull()
})

test('the orchestrator\'s prompt from a wait carries the queue, and a dialog holds that PM\'s wait until its turn ended', async ($, on) => {
  waitOut = 'blocked\nDo you want to proceed?\n'
  try {
    const s = await mailSession($, on, 'orchestrator')
    unwatchedPms = ['calc']
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    // the queue as the wait returns (after the turn's own end check)
    pendingItems = [{ job: 'add-mod', kind: 'plan', key: 'k1', deferred: false, brief: 'job: add-mod\npath: C:/r' },
      { job: 'old', kind: 'question', key: 'k2', deferred: true }]
    await s.clock.advance(10_000)  // the end check's nudge goes in first, then the wait returns
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    const p = s.prompts.at(-1)!
    expect(p).toContain('$OKE wait calc --jobs returned: blocked')
    expect(p).toContain('start no `oke wait` yourself')
    expect(p).toContain('"brief": "job: add-mod\\npath: C:/r"')
    expect(p).not.toContain('"job": "old"')  // deferred
    expect(s.runs.some(r => r.argv.slice(2).join(' ') === 'pending --full')).toBe(true)
    const waits = () => s.runs.filter(r => r.argv[2] === 'wait').length
    const n = waits()
    await s.clock.advance(10_000)
    expect(waits()).toBe(n)  // the dialog is the orchestrator's to settle first
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(10_000)
    expect(s.runs.filter(r => r.argv[2] === 'wait').at(-1)?.argv.slice(3)).toEqual(['calc', '--jobs', '--for', '540', '--after-blocked'])
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    pendingItems = []
    tickRole = 'pm'
  }
})

test('the mod reads a command\'s last JSON line, or its whole output when that is indented JSON', () => {
  expect(lastJson('note\n{"a": 1}\n')).toEqual({ a: 1 })
  expect(lastJson('{\n  "items": [\n    1\n  ]\n}\n')).toEqual({ items: [1] })
  expect(() => lastJson('no json')).toThrow()
})

test('a restarted orchestrator\'s mod asks oke.py to take its new token, until oke.py holds it', async ($, on) => {
  // `--resume` keeps the session id: the old mod's hash stayed, and every approval was refused from then on
  const s = await mailSession($, on, 'orchestrator')
  try {
    const ticks = () => s.runs.filter(r => r.argv[2] === 'tick')
    expect(ticks().at(-1)?.argv).toContain('--new-token')
    expect(ticks().at(-1)?.init?.env?.OKE_USER_TOKEN?.length).toBeGreaterThanOrEqual(32)
    await s.clock.advance(10_000)
    expect(ticks().at(-1)?.argv).toContain('--new-token')  // not recorded yet: it asks again
    tickToken = true
    await s.clock.advance(10_000)  // this tick's answer: oke.py holds it
    await s.clock.advance(10_000)
    expect(ticks().at(-1)?.argv).not.toContain('--new-token')
  } finally {
    tickToken = false
    tickRole = 'pm'
  }
})

test('a PM never raises its own review round limit; reading it is anyone\'s', () => {
  for (const c of ['$OKE job rounds fix-a 9', 'python /p/oke.py job rounds fix-a 12', '"$OKE" job rounds j 6']) {
    expect([c, jobActionDenied(c, 'pm')]).toEqual([c, expect.stringContaining('review round limit')])
    expect(jobActionDenied(c, 'orchestrator')).toBeNull()
  }
  for (const c of ['$OKE job rounds fix-a', '$OKE job rounds fix-a && echo 5']) {
    expect([c, jobActionDenied(c, 'pm')]).toEqual([c, null])
  }
})

test('a review subagent starts on models.reviewer, a full model id too', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p2' })
  tickRole = 'pm'
  tickReviewerModel = 'claude-opus-4-1'
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'reviewing', check: null } }
  engine(on, [], [])
  const spawned: any[] = []
  on('agent.spawn', (_: any, e: any) => {
    spawned.push(e)
    return { model: e.model ?? 'm', agentId: 'r1' }
  })
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.agent.spawn({ prompt: 'Review: C:/oke/jobs/fix-a/fix-a-rv/assignment.md', subagentType: 'oke:reviewer', model: 'haiku' } as any)
    expect(spawned.at(-1)?.model).toBe('claude-opus-4-1')
    await $.agent.spawn({ prompt: 'Job fix-a: where is the parser?', subagentType: 'Explore', model: 'haiku' } as any)
    expect(spawned.at(-1)?.model).toBe('haiku')  // only the reviewer's
  } finally {
    tickReviewerModel = 'opus'
    tickJobs = {}
  }
})

test('a PM\'s subagent starts no work or review subagent, and one it starts is never the job\'s', async ($, on) => {
  // its Agent calls skip the PM's checks: a planning fork could start a writer, or reviews past the limit
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const runs: Run[] = []
  engine(on, runs, [])
  on('agent.spawn', () => ({ model: 'm', agentId: 'k9' }))
  on('tool.call', () => ({ result: { success: true } }))
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    for (const type of ['oke:worker', 'oke:reviewer']) {
      const r: any = await $.tool.call({ tool: 'Agent', subagent_type: type, prompt: 'Job fix-a: do the plan', agentId: 'f1' } as any)
      expect([type, r.deny]).toEqual([type, expect.stringContaining('only the PM itself')])
    }
    await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker', parentAgentId: 'f1' } as any)
    expect(runs.some(r => r.argv.includes('subagent') && r.argv.includes('k9'))).toBe(false)
    const edit: any = await $.tool.call({ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b', agentId: 'k9' } as any)
    expect(edit.deny).toMatch(/^OKe/)  // read only, as any other subagent
  } finally {
    tickJobs = {}
  }
})

test('after an Esc the orchestrator gets the waits\' results once the prompt box stayed empty', async ($, on) => {
  // its waits held them until the user typed again: inTurn stayed unknown after the Esc
  const s = await mailSession($, on, 'orchestrator')
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)  // the wait returns while the turn runs
    unwatchedPms = []
    await $.turn.complete({ ...TURN, reason: 'aborted', isAborted: true } as any)
    await s.clock.advance(1)
    expect(s.prompts.some(p => p.includes('$OKE wait calc --jobs returned'))).toBe(false)  // not right away
    await s.clock.advance(15_000)
    expect(s.prompts.at(-1)).toContain('$OKE wait calc --jobs returned: report done add-mod')
  } finally {
    unwatchedPms = []
    tickRole = 'pm'
  }
})

test('after an Esc a draft in the prompt box holds the waits\' results', async ($, on) => {
  const s = await mailSession($, on, 'orchestrator')
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)
    unwatchedPms = []
    await $.turn.complete({ ...TURN, reason: 'aborted', isAborted: true } as any)
    draft = 'actually, let me'
    await s.clock.advance(30_000)
    expect(s.prompts.some(p => p.includes('$OKE wait calc --jobs returned'))).toBe(false)
  } finally {
    draft = ''
    unwatchedPms = []
    tickRole = 'pm'
  }
})

test('a job subagent\'s turn goes to its job\'s usage.csv, so `oke cost <job>` counts it, archived too', async ($, on) => {
  // seen live: subagent turns went to the PM's usage.csv with no job, and `oke cost <job>` was always empty
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'fix-typo': { cwd: 'C:/repo/wt', phase: 'working', check: null } }
  engine(on, [], [])
  let next = 'k1'
  on('agent.spawn', () => ({ model: 'm', agentId: next }))
  const files: Record<string, string> = {}
  const key = (p: string) => String(p).replace(/\\/g, '/')
  on('fs.read', (_: any, e: any) => (key(e.path) in files ? { value: files[key(e.path)] } : { deny: 'missing' }))
  on('fs.write', (_: any, e: any) => {
    files[key(e.path)] = e.text
    return { value: undefined }
  })
  const usage = { model: 'claude-sonnet-5-5', input_tokens: 10, output_tokens: 20,
    cache_read_input_tokens: 300, cache_creation_input_tokens: 40 }
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.agent.spawn({ prompt: 'Job fix-typo: fix the typo', subagentType: 'oke:worker' } as any)
    next = 'p1'
    await $.agent.spawn({ prompt: 'Plan job fix-typo. Read it', fork: true } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', usage, agentId: 'k1' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', usage, agentId: 'p1' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', usage } as any)  // the PM's own turn
    const job = files['C:/oke/jobs/fix-typo/usage.csv']!.trim().split('\n')
    expect(job[0]).toBe('time,model,input,output,cache_read,cache_write')
    expect(job.length).toBe(3)
    expect(files['C:/oke/jobs/j/w1/usage.csv']!.trim().split('\n').length).toBe(2)
  } finally {
    tickJobs = {}
  }
})

test('a popup the user dismissed is not "no popup asked": no nudge for what it was about', async ($, on) => {
  // seen live: Esc on the approval popup, then the mod's nudge started one more orchestrator turn
  const s = await mailSession($, on, 'orchestrator', () => on('tool.call', (_: any, e: any) => e.tool === 'AskUserQuestion'
    ? { isError: true, result: 'The user doesn\'t want to proceed with this tool use.',
      text: 'The user doesn\'t want to proceed with this tool use.' } : { result: { stdout: '' } }))
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    // as oke.py prints them: the plan awaiting approval, and every open job
    briefsOut = { briefs: [{ job: 'add-mod', path: 'C:/r', brief: 'C:/r\n## Approach\nadd it' }], jobs: ['add-mod', 'calc-sub'] }
    pendingItems = [{ job: 'add-mod', kind: 'plan', key: 'k1', deferred: false },
      { job: 'calc-sub', kind: 'question', key: 'k2', deferred: false }]
    await $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: 'C:/r: approve the plan of job add-mod?',
      header: 'Plan', options: [{ label: 'Approve' }, { label: 'Later' }], multiSelect: false }] } as any)
    const n = s.prompts.length
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.length).toBe(n)  // right after the Esc: no nudge
    await $.prompt.submit({ text: 'what else?', origin: { kind: 'composer' } } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    // the user's own prompt, then a nudge for the question the dismissed popup never asked; the plan waits in
    // the queue
    expect(s.prompts.length).toBe(n + 2)
    expect(s.prompts.at(-1)).toContain('job calc-sub')
    expect(s.prompts.at(-1)).not.toContain('job add-mod')
  } finally {
    pendingItems = []
    briefsOut = { briefs: [], jobs: [] }
    tickRole = 'pm'
  }
})

test('a plan OKe approved for a job the user said not to ask about starts no orchestrator turn: a note rides along', async ($, on) => {
  waitOut = 'auto_approved add-mod (the user said not to ask for this job: OKe approved its plan and gave its PM the work)\n'
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)
    const n = s.prompts.length
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.length).toBe(n)
    contexts = []
    await $.prompt.submit({ text: 'thanks', origin: { kind: 'composer' } } as any)
    expect(contexts.at(-1)?.join('\n')).toContain('OKe approved the plan of job add-mod without asking')
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    tickRole = 'pm'
  }
})

test('a job OKe finished mid-turn is told once the orchestrator\'s turn ended, not in the middle of it', async ($, on) => {
  // seen in review: the note waited for a prompt the user might never type, so nobody heard the job was done
  waitOut = 'finished add-mod (its review passed: OKe set it done and archived it; tell the user from its report)\n'
    + '## Summary\nthe mod adds two numbers\n'
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    const n = s.prompts.length
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)
    expect(s.prompts.length).toBe(n)  // its turn still runs
    unwatchedPms = []
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.length).toBe(n + 1)
    const told = `${s.prompts.at(-1)}\n${contexts.at(-1)?.join('\n') ?? ''}`
    expect(told).toContain('OKe finished job add-mod')
    expect(told).toContain('the mod adds two numbers')
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    tickRole = 'pm'
  }
})

test('a job OKe finished while the person types rides with their prompt', async ($, on) => {
  waitOut = 'finished add-mod (its review passed: OKe set it done and archived it; tell the user from its report)\n'
    + '## Summary\nthe mod adds two numbers\n'
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    draft = 'and then'
    const n = s.prompts.length
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)
    unwatchedPms = []
    await s.clock.advance(10_000)
    expect(s.prompts.length).toBe(n)
    draft = ''
    contexts = []
    await $.prompt.submit({ text: 'and then?', origin: { kind: 'composer' } } as any)
    const note = contexts.at(-1)?.join('\n') ?? ''
    expect(note).toContain('OKe finished job add-mod')
    expect(note).toContain('the mod adds two numbers')
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    draft = ''
    tickRole = 'pm'
  }
})

test('a job OKe finished while the orchestrator is idle starts its turn to tell the user', async ($, on) => {
  waitOut = 'finished add-mod (its review passed: OKe set it done and archived it; tell the user from its report)\n'
    + '## Summary\nthe mod adds two numbers\n'
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    const n = s.prompts.length
    unwatchedPms = ['calc']
    await s.clock.advance(10_000)
    await s.clock.advance(1)
    expect(s.prompts.length).toBe(n + 1)
    expect(s.prompts.at(-1)).toContain('finished add-mod')
    expect(s.prompts.at(-1)).toContain('the mod adds two numbers')
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    tickRole = 'pm'
  }
})

// the e2e's real reviewer answer and task notification (div-valueerror)
const REVIEW_ANSWER = 'type: done\nseq: 1\n---\nverdict: pass\n## Check command\n`python -m pytest -q`: passed (exit 0).\n'
  + '## Acceptance criteria\n- 1: VERIFIED, div raises.\n## Summary\nas planned\n## Findings\nnone\n## wiki\nnone\n'
const NOTIFY = (id: string) => `<task-notification> <task-id>${id}</task-id> <tool-use-id>toolu_018q</tool-use-id> `
  + `<output-file>C:/Users/u/${id}.output</output-file> <status>completed</status> </task-notification>`

test('a small job OKe reported done on its work subagent\'s done wakes no PM', async ($, on) => {
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const s = await mailSession($, on, 'pm', () => on('agent.spawn', () => ({ model: 'm', agentId: 'w1' })))
  try {
    await $.prompt.submit({ text: 'go' } as any)
    await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    // its Check output shows the command passing (last line `exit code: 0`): oke.py's `job reviewed` answers
    // done for it, as reviewedOut does here
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'w1',
      answer: 'type: done\n---\n## Summary\nfixed\n## Check output\n`pytest -q`\n\n3 passed\nexit code: 0\n'
        + '## Questions\nnone\n## wiki\nnone\n' } as any)
    expect(s.runs.some(r => r.argv.slice(2, 5).join(' ') === 'job reviewed fix-a')).toBe(true)
    const n = s.prompts.length
    const r: any = await $.prompt.submit({ text: NOTIFY('w1'), origin: { kind: 'task-notification' } } as any)
    expect(r.drop).toBeDefined()
    expect(s.prompts.length).toBe(n)
  } finally {
    tickJobs = {}
    tickRole = 'pm'
  }
})

test('a subagent\'s notification that comes while its usage line is written is still OKe\'s', async ($, on) => {
  // seen in review: turn.complete wrote the usage line first, and a notification meanwhile woke the PM
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  let release = () => {}
  const gate = new Promise<void>(r => { release = r })
  const s = await mailSession($, on, 'pm', () => {
    on('agent.spawn', () => ({ model: 'm', agentId: 'w1' }))
    on('fs.read', (_: any, e: any) => String(e.path).endsWith('usage.csv') ? gate.then(() => ({ value: '' })) : { deny: 'missing' })
  })
  try {
    await $.prompt.submit({ text: 'go' } as any)
    await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker' } as any)
    const ended = $.turn.complete({ ...TURN, reason: 'answer', agentId: 'w1', usage: { model: 'm', input_tokens: 1 },
      answer: 'type: done\n---\n## Summary\nfixed\n## Check output\n`pytest -q`\n\n3 passed\nexit code: 0\n'
        + '## Questions\nnone\n## wiki\nnone\n' } as any)
    for (let i = 0; i < 50; i++) await Promise.resolve()
    const n = s.prompts.length
    const told = $.prompt.submit({ text: NOTIFY('w1'), origin: { kind: 'task-notification' } } as any)
    release()
    const r: any = await told
    expect(r.drop).toBeDefined()
    expect(s.prompts.length).toBe(n)
    await ended
  } finally {
    release()
    tickJobs = {}
    tickRole = 'pm'
  }
})

test('a passing review OKe reported done itself wakes no PM: its notification is dropped, a note rides along', async ($, on) => {
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const s = await mailSession($, on, 'pm', () => on('agent.spawn', () => ({ model: 'm', agentId: 'r1' })))
  try {
    await $.prompt.submit({ text: 'go' } as any)
    await $.agent.spawn({ prompt: 'Review: C:/oke/jobs/fix-a/fix-a-rv/assignment.md', subagentType: 'oke:reviewer' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', answer: REVIEW_ANSWER, agentId: 'r1' } as any)
    expect(s.runs.some(r => r.argv.slice(2, 5).join(' ') === 'job reviewed fix-a')).toBe(true)
    const n = s.prompts.length
    const r: any = await $.prompt.submit({ text: NOTIFY('r1'), origin: { kind: 'task-notification' } } as any)
    expect(r.drop).toBeDefined()
    expect(s.prompts.length).toBe(n)
    contexts = []
    await $.prompt.submit({ text: 'OKe inbox: orchestrator: Job b: assignment updated (seq 1).' } as any)
    expect(contexts.at(-1)?.join('\n')).toContain('job fix-a')
    // a review OKe left to the PM wakes it as before
    reviewedOut = { job: 'fix-a', done: false, why: 'the last review of job fix-a did not pass' }
    await $.turn.complete({ ...TURN, reason: 'answer', answer: REVIEW_ANSWER, agentId: 'r1' } as any)
    const m = s.prompts.length
    await $.prompt.submit({ text: NOTIFY('r1'), origin: { kind: 'task-notification' } } as any)
    expect(s.prompts.length).toBe(m + 1)
  } finally {
    tickJobs = {}
    reviewedOut = { job: 'fix-a', done: true, report: 'C:/oke/jobs/fix-a/pm/report.md' }
    tickRole = 'pm'
  }
})

test('a work subagent\'s done of a job that needs its review: OKe starts the reviewer, and the PM does not wake', async ($, on) => {
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const spawned: any[] = []
  let next = 'w1'
  const s = await mailSession($, on, 'pm', () => on('agent.spawn', (_: any, e: any) => {
    spawned.push(e)
    return { model: 'm', agentId: next }
  }))
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  const WORK = 'type: done\n---\n## Summary\nfixed\n## Check output\n`pytest -q`\n\n3 passed\n## Questions\nnone\n'
    + '## wiki\nnone\n'
  try {
    reviewedOut = { job: 'fix-a', done: false, why: 'its PM\'s report does not wait on the review' }
    autoreviewOut = { job: 'fix-a', review: true, seq: 1, files: ['calc.py'],
      prompt: `Review: ${path}\n\nReview job fix-a.\nFiles: \`calc.py\`\nWrite your answer's prose in the language of the user's words: 고쳐줘` }
    snapshotOut = { text: '## Memory snapshot\n### user.md\n- short answers\n' }
    await $.prompt.submit({ text: 'go' } as any)
    await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    next = 'r1'
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'w1', answer: WORK } as any)
    expect(s.runs.some(r => r.argv.slice(2, 5).join(' ') === 'job autoreview fix-a')).toBe(true)
    expect(spawned.length).toBe(2)
    expect(spawned[1].subagentType ?? spawned[1].subagent_type).toBe('oke:reviewer')
    // as the PM's own call: the wikis' snapshot, and the language from OKe's prompt
    expect(spawned[1].prompt).toBe(withSnapshot(autoreviewOut.prompt, snapshotOut.text))
    expect(spawned[1].prompt).toContain('- short answers')
    expect(spawned[1].cwd).toBe('C:/repo')  // in the job's folder, on models.reviewer, as the PM's own call
    expect(spawned[1].model).toBe('opus')
    // the PM's report now waits on the review subagent, which OKe records as the job's
    expect(s.runs.some(r => r.argv.slice(2, 7).join(' ') === 'job waiting fix-a --on review subagent r1')).toBe(true)
    expect(s.runs.some(r => r.argv.slice(2, 7).join(' ') === 'job subagent fix-a r1 --type')).toBe(true)
    // the work answer's notification starts no PM turn; a note rides on the next prompt
    let n = s.prompts.length
    const r: any = await $.prompt.submit({ text: NOTIFY('w1'), origin: { kind: 'task-notification' } } as any)
    expect(r.drop).toBeDefined()
    expect(s.prompts.length).toBe(n)
    contexts = []
    await $.prompt.submit({ text: 'OKe inbox: orchestrator: Job b: assignment updated (seq 1).' } as any)
    expect(contexts.at(-1)?.join('\n')).toContain('started its review (round 1)')
    // the review passes: OKe reports the job done, as for the PM's own review call
    reviewedOut = { job: 'fix-a', done: true, report: 'C:/oke/jobs/fix-a/pm/report.md' }
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'r1', answer: REVIEW_ANSWER } as any)
    n = s.prompts.length
    expect(((await $.prompt.submit({ text: NOTIFY('r1'), origin: { kind: 'task-notification' } } as any)) as any).drop)
      .toBeDefined()
    expect(s.prompts.length).toBe(n)
    // OKe cannot start it (it cannot tell the job's files): the work answer wakes the PM as before
    reviewedOut = { job: 'fix-a', done: false, why: 'its PM\'s report does not wait on the review' }
    autoreviewOut = { job: 'fix-a', review: false, why: 'OKe has no record of C:/repo from before the job\'s work' }
    next = 'w2'
    await $.agent.spawn({ prompt: 'Job fix-a: fix the findings', subagentType: 'oke:worker' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'w2', answer: WORK } as any)
    expect(spawned.length).toBe(3)
    n = s.prompts.length
    await $.prompt.submit({ text: NOTIFY('w2'), origin: { kind: 'task-notification' } } as any)
    expect(s.prompts.length).toBe(n + 1)
  } finally {
    tickJobs = {}
    reviewedOut = { job: 'fix-a', done: true, report: 'C:/oke/jobs/fix-a/pm/report.md' }
    autoreviewOut = { job: 'fix-a', review: false, why: 'a small job with a Check command: no review' }
    snapshotOut = null
    tickRole = 'pm'
  }
})

test('a PM\'s `Review job <job>.` call gets its review assignment from OKe: no `job reviewer` turn first', async ($, on) => {
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  const called: any[] = []
  const s = await mailSession($, on, 'pm', () => on('tool.call', (_: any, e: any) => {
    called.push(e)
    return { result: { success: true } }
  }))
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'working', check: null } }
  existing = [path]
  const call = (prompt: string) => $.tool.call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt } as any) as Promise<any>
  try {
    const prompt = 'Review job fix-a.\nFiles: calc.py test_calc.py\nAnswer in Korean.'
    expect((await call(prompt)).deny).toBeUndefined()
    const setup = s.runs.find(r => r.argv[2] === 'job' && r.argv[3] === 'reviewer')!
    expect(setup.argv.slice(4)).toEqual(['fix-a', '--prompt', '-'])
    expect(setup.init?.stdin).toBe(prompt)
    expect(called.at(-1).prompt).toBe(`Review: ${path}\n\n${prompt}`)
    // OKe's refusal reaches the PM as it is: the round limit with its review_cap question too
    reviewerErr = 'job fix-a: review round 6 is past its limit of 5: report `question` for job fix-a now, one block '
      + 'with the open findings and how the rounds went and the line `asks: review_cap`; the user may allow more'
    const n = called.length
    const denied = (await call('Review job fix-a.\nFiles: calc.py')).deny
    expect(denied).toContain('asks: review_cap')
    expect(called.length).toBe(n)
    // another PM's job: refused before OKe writes a review round for it
    reviewerErr = ''
    const other = (await call('Review job calc-sub.\nFiles: calc.py')).deny
    expect(other).toContain('no open job of yours')
    expect(s.runs.some(r => r.argv[3] === 'reviewer' && r.argv[4] === 'calc-sub')).toBe(false)
    expect(called.length).toBe(n)
  } finally {
    reviewerErr = ''
    tickJobs = {}
    existing = []
    tickRole = 'pm'
  }
})

test('a second `Review job <job>.` while the job\'s review subagent runs is refused, until it answered', async ($, on) => {
  // seen in review: after a reload the PM called the review again, and two reviewers read the same round
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  existing = [path]
  let next = 'w1'
  const s = await mailSession($, on, 'pm', () => {
    on('agent.spawn', () => ({ model: 'm', agentId: next }))
    on('tool.call', () => ({ result: { success: true } }))
  })
  const WORK = 'type: done\n---\n## Summary\nfixed\n## Check output\n`pytest -q`\n\n3 passed\nexit code: 0\n'
    + '## Questions\nnone\n## wiki\nnone\n'
  const call = () => $.tool.call({ tool: 'Agent', subagent_type: 'oke:reviewer', run_in_background: true,
    prompt: 'Review job fix-a.\nFiles: calc.py' } as any) as Promise<any>
  try {
    reviewedOut = { job: 'fix-a', done: false, why: 'its PM\'s report does not wait on the review' }
    autoreviewOut = { job: 'fix-a', review: true, seq: 1, files: ['calc.py'], prompt: `Review: ${path}\n\nReview job fix-a.\nFiles: \`calc.py\`` }
    await $.prompt.submit({ text: 'go' } as any)
    await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    next = 'r1'
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'w1', answer: WORK } as any)  // OKe starts r1
    const denied = (await call()).deny
    expect(denied).toContain('review subagent r1')
    expect(s.runs.some(r => r.argv[3] === 'reviewer' && r.argv[4] === 'fix-a')).toBe(false)
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'r1', answer: REVIEW_ANSWER } as any)
    expect((await call()).deny).toBeUndefined()  // it answered: a new round is the PM's
  } finally {
    tickJobs = {}
    existing = []
    reviewedOut = { job: 'fix-a', done: true, report: 'C:/oke/jobs/fix-a/pm/report.md' }
    autoreviewOut = { job: 'fix-a', review: false, why: 'a small job with a Check command: no review' }
    tickRole = 'pm'
  }
})

test('after a reload, a review subagent OKe\'s state says still runs refuses a second review call', async ($, on) => {
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  existing = [path]
  // as oke.py's tick lists a PM's subagents: an ended one with `ended: true`
  tickSubagents = { r9: { job: 'fix-a', type: 'oke:reviewer', target: path }, r8: { job: 'fix-a', type: 'oke:reviewer', target: path, ended: true } }
  await mailSession($, on, 'pm', () => on('tool.call', () => ({ result: { success: true } })))
  const call = () => $.tool.call({ tool: 'Agent', subagent_type: 'oke:reviewer', run_in_background: true,
    prompt: 'Review job fix-a.\nFiles: calc.py' } as any) as Promise<any>
  try {
    await $.prompt.submit({ text: 'go' } as any)
    const denied = (await call()).deny
    expect(denied).toContain('review subagent r9')
    expect(denied).not.toContain('r8')
  } finally {
    tickSubagents = {}
    tickJobs = {}
    existing = []
    tickRole = 'pm'
  }
})

test('a work subagent the PM resumed wakes the PM with its new answer, though OKe handled its last one', async ($, on) => {
  // seen in review: the notification of a resumed w1 came before its own turn.complete and was dropped
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const s = await mailSession($, on, 'pm', () => on('agent.spawn', () => ({ model: 'm', agentId: 'w1' })))
  try {
    await $.prompt.submit({ text: 'go' } as any)
    await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'w1',
      answer: 'type: done\n---\n## Summary\nfixed\n## Check output\n`pytest -q`\n\n3 passed\nexit code: 0\n'
        + '## Questions\nnone\n## wiki\nnone\n' } as any)
    expect(((await $.prompt.submit({ text: NOTIFY('w1'), origin: { kind: 'task-notification' } } as any)) as any).drop)
      .toBeDefined()
    // the PM sends it a commit (SendMessage resumes it); its answer's notification comes first
    await $.agent.spawn({ prompt: 'Commit the job\'s changes.', subagentType: 'oke:worker', resume: { agentId: 'w1' } } as any)
    const n = s.prompts.length
    const r: any = await $.prompt.submit({ text: NOTIFY('w1'), origin: { kind: 'task-notification' } } as any)
    expect(r.drop).toBeUndefined()
    expect(s.prompts.length).toBe(n + 1)
  } finally {
    tickJobs = {}
    tickRole = 'pm'
  }
})

test('a review answer without its type, seq and --- lines is still the review, given its round', () => {
  // seen live: a reviewer OKe started began its answer at `verdict: changes`, and no report was saved
  const answer = 'verdict: changes\n## Findings\n- [important] calc.py:3 inf crashes the CLI\n'
  expect(reviewReport(answer)).toBeNull()
  expect(reviewReport(answer, 2)).toBe(`type: done\nseq: 2\n---\n${answer}`)
  expect(reviewReport('Here is my review.\n\n**Verdict:** pass\n## Findings\nnone', 1))
    .toBe('type: done\nseq: 1\n---\nverdict: pass\n## Findings\nnone\n')
  expect(reviewReport(REVIEW_ANSWER, 5)).toBe(REVIEW_ANSWER)  // its own header stands
  expect(reviewReport('I could not diff the folder.', 2)).toBeNull()
})

/** A PM session whose work subagent w1 answered done, and OKe started the review r1 itself (round 2). */
async function ownReview($: any, on: any) {
  tickJobs = { 'fix-a': { cwd: 'C:/repo', phase: 'working', check: null } }
  const spawned: any[] = []
  const writes: { path: string, text: string }[] = []
  let next = 'w1'
  const s = await mailSession($, on, 'pm', () => {
    on('agent.spawn', (_: any, e: any) => {
      spawned.push(e)
      return { model: 'm', agentId: next }
    })
    on('fs.write', (_: any, e: any) => {
      writes.push({ path: String(e.path), text: String(e.content ?? e.text ?? e.data ?? '') })
      return { value: undefined }
    })
  })
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  reviewedOut = { job: 'fix-a', done: false, why: 'its PM\'s report does not wait on the review' }
  autoreviewOut = { job: 'fix-a', review: true, seq: 2, files: ['calc.py'],
    prompt: `Review: ${path}\n\nReview job fix-a.\nFiles: \`calc.py\`` }
  await $.prompt.submit({ text: 'go' } as any)
  await $.agent.spawn({ prompt: 'Job fix-a: do the plan', subagentType: 'oke:worker' } as any)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)  // the PM is idle
  next = 'r1'
  await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'w1', answer: 'type: done\n---\n## Summary\nfixed\n' } as any)
  expect(spawned.length).toBe(2)  // OKe's own review: no completion notification will reach the PM
  return { s, spawned, writes }
}

function ownReviewDone() {
  tickJobs = {}
  reviewedOut = { job: 'fix-a', done: true, report: 'C:/oke/jobs/fix-a/pm/report.md' }
  autoreviewOut = { job: 'fix-a', review: false, why: 'a small job with a Check command: no review' }
  tickStalled = []
  tickRole = 'pm'
}

test('a review OKe started that asks for changes wakes the idle PM with its report', async ($, on) => {
  // seen live: OKe's review answered `verdict: changes` with no header; nothing saved it, no notification came,
  // and the PM waited ten minutes on it
  try {
    const { s, writes } = await ownReview($, on)
    const n = s.prompts.length
    reviewedOut = { job: 'fix-a', done: false, why: 'its last review asks for changes' }
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'r1',
      answer: 'verdict: changes\n## Findings\n- [important] calc.py:3 inf crashes the CLI\n' } as any)
    const saved = writes.find(w => w.path.replace(/\\/g, '/').endsWith('fix-a-rv/report.md'))
    expect(saved?.text.startsWith('type: done\nseq: 2\n---\nverdict: changes')).toBe(true)
    expect(s.runs.some(r => r.argv.slice(2, 5).join(' ') === 'job reviewed fix-a')).toBe(true)
    expect(s.prompts.length).toBe(n + 1)
    const woke = s.prompts.at(-1)!
    expect(woke).toContain('round 2, review subagent r1')
    expect(woke).toContain('`verdict: changes`')
    expect(woke).toContain('its last review asks for changes')
    expect(woke).toContain('C:/oke/jobs/fix-a/fix-a-rv/report.md')
    expect(woke).toContain('started its review (round 2)')  // OKe's note rides in the text
  } finally {
    ownReviewDone()
  }
})

test('a review OKe started that ends with no answer reaches a PM in its turn as that turn ends', async ($, on) => {
  try {
    const { s } = await ownReview($, on)
    await $.prompt.submit({ text: 'OKe inbox: orchestrator: Job b: assignment updated (seq 1).' } as any)  // its turn runs
    const n = s.prompts.length
    await $.turn.complete({ ...TURN, reason: 'error', agentId: 'r1', answer: '' } as any)
    expect(s.prompts.length).toBe(n)  // not in the middle of its turn
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.length).toBe(n + 1)
    expect(s.prompts.at(-1)).toContain('ended with no report OKe could read (it ended: error)')
    expect(s.prompts.at(-1)).toContain('Call the review again now (`Review job fix-a.`')
  } finally {
    ownReviewDone()
  }
})

test('a review OKe started that passes and finishes the job wakes no PM', async ($, on) => {
  try {
    const { s } = await ownReview($, on)
    const n = s.prompts.length
    reviewedOut = { job: 'fix-a', done: true, report: 'C:/oke/jobs/fix-a/pm/report.md' }
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'r1', answer: REVIEW_ANSWER } as any)
    await s.clock.advance(10_000)
    expect(s.prompts.length).toBe(n)
  } finally {
    ownReviewDone()
  }
})

test('a PM that waits on a subagent that ended is woken once by its tick', async ($, on) => {
  // the safety net: whatever kept the answer from the PM, its report waits on a subagent that is gone
  try {
    const s = await mailSession($, on, 'pm')
    await $.prompt.submit({ text: 'go' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    const n = s.prompts.length
    const text = 'Job fix-a: your report waits on review subagent r9, which ended 75 s ago; its answer did not reach you.'
    tickStalled = [{ job: 'fix-a', id: 'r9', on: 'review subagent r9', ended_ago: 75, answer: null, text }]
    await s.clock.advance(10_000)
    expect(s.prompts.length).toBe(n + 1)
    expect(s.prompts.at(-1)).toBe(`OKe: ${text}`)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(30_000)
    expect(s.prompts.length).toBe(n + 1)  // once
  } finally {
    ownReviewDone()
  }
})

test('the mail OKe types in for an idle PM carries OKe\'s notes in its text', async ($, on) => {
  // seen live: the note that a job was done missed the inbox prompt after it, and the PM planned on stale facts
  try {
    const { s } = await ownReview($, on)  // OKe's note: it started the review
    mailFlag = true
    mailText = 'OKe inbox: orchestrator: Job b: assignment updated (seq 1).'
    await s.clock.advance(10_000)
    expect(s.prompts.at(-1)).toContain('OKe inbox: orchestrator: Job b: assignment updated (seq 1).')
    expect(s.prompts.at(-1)).toContain('started its review (round 2)')
  } finally {
    mailFlag = false
    ownReviewDone()
  }
})
