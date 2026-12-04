import { expect, mock, test } from 'claude-code/testing'
import { THEME_NAMES, feedbackLine, inkOf, sentTags, neonCells, pmInks, sparkCells, statusBits, statusRow, withOkeRow, jobActive, pmActive, canonPaths, namedPm, framesOf, gitDenied, lastJson, paletteOf, pendingWords, promptRole, reviewReport, reviewJob, todoLine, subagentJob, wantsSnapshot, withPlaces, withReviewerModel, withPython, withSnapshot, workReport } from './register'

type Run = { argv: readonly string[], init?: { env?: Record<string, string>, stdin?: string } }

const BOARD = [{
  name: 'toy', key: 'toy', pm: null,
  jobs: [{ job: 'calc-sub', phase: 'reviewing', pending: 'question', size: 'small',
    words: 'add a subtract button to the calculator', summary: 'a subtract button', step: 'reviewing',
    steps: ['plan', 'work', 'review'], at: 2, agents: [{
    agent: 'calc-sub-w1', role: 'worker', status: 'working', pane: 'w7:p9', report: null,
    board: '## Now\nwriting sub', cost: 0.4, todos: [
      { content: 'write sub', status: 'completed' }, { content: 'test sub', status: 'in_progress' },
      { content: 'docs', status: 'pending' }] }] },
  { job: 'calc-add', phase: 'done', pending: null, agents: [{
    agent: 'calc-add-w1', role: 'worker', status: 'idle', pane: 'w7:p8', report: 'done',
    board: '', todos: [] }] }],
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
let tickWatch: string[] = []  // oke tick watch: the PMs the orchestrator's mod waits on
let pendingItems: any[] = []  // oke pending
let existing: string[] = []  // files fs.exists finds
let tickJobs: Record<string, any> = {}  // oke tick job_info: a PM's open jobs
let tickSubagents: Record<string, any> = {}  // oke tick subagents: a PM's work and review subagents
let tickAliases: [string, string][] = []  // oke tick: folders a symbolic link leads elsewhere
let waitOut = 'report done add-mod\n'  // what an oke wait prints
let tickMail: any[] = []  // oke tick mail: what the PMs sent the orchestrator
let contexts: (readonly string[] | undefined)[] = []  // the context each prompt carried
let tickGate: Promise<void> | null = null  // while set, an oke tick hangs until it resolves
let gatedTick = ''  // what such a tick prints: what oke.py knew as it started
let gateHit = false  // a tick hangs on the gate
let tickReviewerModel = 'opus'  // oke tick reviewer_model: config models.reviewer
let tickToken = false  // oke tick token: oke.py holds the orchestrator mod's token
let answeredExit = 0  // oke answered: its exit code (1: refused, as without the mod's token)
let workSubagentOk: boolean | undefined  // oke job subagent-ok: did job work fail for the job
let reviewerErr = ''  // oke job reviewer: its refusal (exit 1), else it writes the assignment
let learnedOut: any = { pm: null, today: 0, lines: [] }  // oke learned --session <id> --json
let learnedGate: Promise<void> | null = null  // while set, an oke learned answers (as it was asked) only once it resolves
let sessionRecord: string | null = null  // sessions/sid-1.json in OKe's home; null: no such file
let lastOpen: any = null  // what the board's ui.open asked for
let snapshotOut: any = null  // oke wiki snapshot: {"text": ...} as oke.py prints it; null: the default answer

function answer(args: readonly string[]) {
  if (args[0] === 'job' && args[1] === 'subagent-ok') return { job: args[2], ok: workSubagentOk }
  if (args[0] === 'tick') {
    if (failTick) return undefined
    // as oke.py's tick: the orchestrator has no folder of its own; it learns whether its
    // token is the one recorded
    const orch = tickRole === 'orchestrator'
    return { role: tickRole, agent: unrecorded ? null : tickRole === 'pm' ? 'pm-toy' : 'calc-sub-w1', folder: orch ? null : tickFolder, home: 'C:/oke', wiki: 'C:/oke/wiki', job: 'calc-sub', seq: 2, events: [], events_offset: 0, token: orch ? tickToken : undefined, aliases: tickAliases, board: tickRole === 'worker' || (tickRole === null && !args.includes('--board')) ? null : tickBoard, job_info: tickJobs, subagents: tickSubagents, watch: orch ? tickWatch : undefined, mail: orch ? tickMail : undefined, reviewer_model: tickReviewerModel }
  }
  if (args[0] === 'take-mail') {
    if (args.includes('--give-back')) return { text: null, given_back: 1 }
    const text = mailText
    mailText = null
    return text ? { text, names: ['1.txt'] } : { text: null }
  }
  if (args[0] === 'learned') return learnedOut
  // as oke.py prints them
  if (args[0] === 'answered') return { counted: true }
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
  on('ui.open', (_: any, e: any) => {
    lastOpen = e
    return { value: { isPlaced: true } }
  })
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
    expect((await ui.find({ key: 'open-calc-sub-w1' }))?.text).toMatch(/● w1 working/)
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
  expect(jobActive({ job: 'j', phase: 'working', pending: 'question', agents: w('working') } as any, pm)).toBe(false)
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
    { job: 'calc-round', phase: 'planning', pending: 'question', agents: [] }] }]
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

test('a quiet PM shows quiet Nm under its name, folded or not', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ ...BOARD[0], pm: { agent: 'pm-toy', role: 'pm', status: 'working', pane: 'w7:p2', report: null, board: '',
    todos: [], quiet: 12 } }]
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    const late = { type: 'Text', text: /quiet 12m/ }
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

test('the org chart shows the worker and reviewer, and a done job waiting for its handover', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ ...BOARD[0], pm: { agent: 'pm-toy', role: 'pm', status: 'idle', pane: 'w7:p2', report: null, board: '' },
    jobs: [{ job: 'calc-neg', phase: 'reviewing', pending: null, agents: [],
      sessions: [{ role: 'worker', agent: 'calc-neg', runtime: 'herdr', alive: true },
        { role: 'reviewer', agent: 'calc-neg-rv', runtime: 'herdr', alive: true }] },
    { job: 'calc-pow', phase: 'done', pending: 'handover', handover: 'waiting', agents: [], sessions: [] }] }] as any
  const runs: Run[] = []
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ type: 'Text', text: ' w ' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: ' ⇢ calc-pow ' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /your handover choice/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /1 question for you/ })).toBeTruthy()
    const goes = runs.length
    await ui.press({ key: 'goto-s-calc-neg-rv' })
    expect(runs.slice(goes).some(r => r.argv.slice(2).join(' ') === 'attach calc-neg-rv')).toBe(true)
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
  tickBoard = [{ ...BOARD[0], pm: { agent: 'pm-toy', role: 'pm', status: 'idle', pane: 'w7:p2', report: null, board: '' },
    jobs: [...BOARD[0]!.jobs, { job: 'calc-round', phase: 'planning',
    pending: 'question', words: long, summary: 'results rounded to two decimals', step: 'planning',
    steps: ['plan', 'work', 'review'], at: 0, agents: [] }] }] as any
  const runs: Run[] = []
  engine(on, runs, [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = async () => (await ui.findAll({ type: 'Text' })).map((t: any) => t.text as string)
  let texts = await all()
  const at = (re: RegExp) => texts.findIndex((t: string) => re.test(t))
  // the org chart first: the orchestrator, then each PM with its open jobs, each a node that goes to its pane
  expect(texts[0]).toBe(' ◆ orchestrator ')
  expect(texts.indexOf(' calc-round ')).toBeGreaterThan(texts.findIndex((t: string) => / toy $/.test(t)))
  expect(at(/2 questions for you$/)).toBeGreaterThan(texts.indexOf(' calc-round '))
  const goes = runs.length
  await ui.press({ key: 'goto-job-calc-round' })
  expect(runs.slice(goes).some(r => r.argv.slice(2).join(' ') === 'attach pm-toy')).toBe(true)
  expect(await ui.find({ type: 'Text', text: /▸ calc-sub: PM asks/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /^▍toy$/ })).toBeTruthy()
  // a folded card: its name with the step it is on, then the one line that matters now
  const name = at(/^calc-sub$/)
  expect(name).toBeGreaterThan(0)
  expect(await ui.find({ type: 'Text', text: ' review\u00a03/3 ' })).toBeTruthy()
  expect(texts.slice(name).find((t: string) => t === '? PM asks')).toBeTruthy()
  // goal, the user's words, every step, size, cost, PM and agents only once a job is open
  expect(texts.includes('a subtract button')).toBe(false)
  expect(texts.some((t: string) => t.startsWith('▸ You said'))).toBe(false)
  expect(await ui.find({ type: 'Text', text: /small\s+\$0\.40/ })).toBeFalsy()
  expect(await ui.find({ key: 'open-calc-sub-w1' })).toBeFalsy()
  expect(texts.some((t: string) => /^left /.test(t))).toBe(false)
  expect(texts.includes('Done')).toBe(false)
  await ui.press({ key: 'open-job:calc-sub' })
  texts = await all()
  const opened = at(/^calc-sub$/)
  expect(texts.slice(opened).find((t: string) => t === 'a subtract button')).toBeTruthy()
  expect(texts.slice(opened).find((t: string) => t.startsWith('▸ You said'))).toBe('▸ You said')
  expect(await ui.find({ type: 'Text', text: /^plan › work ›\s+review\s*$/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /small\s+\$0\.40/ })).toBeTruthy()
  expect(await ui.find({ key: 'open-calc-sub-w1' })).toBeTruthy()
  // the user's words open whole on their own line
  await ui.press({ key: 'open-job:calc-round' })
  expect(await ui.find({ type: 'Text', text: `▾ You said: ${long}` })).toBeFalsy()
  await ui.press({ key: 'open-said:calc-round' })
  expect(await ui.find({ type: 'Text', text: `▾ You said: ${long}` })).toBeTruthy()
  texts = await all()
  // a done job keeps its card; the X comes once OKe archived it
  expect(texts.includes('calc-add')).toBe(true)
  expect(await ui.find({ key: 'clear-job:calc-add' })).toBeFalsy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('a plain session opens the board with every PM and its jobs', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  const runs: Run[] = []
  engine(on, runs, [])
  on('command.run', () => ({ text: '' }))
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    // not asked for until the person opens it
    expect(runs.some(r => r.argv[2] === 'tick' && r.argv.includes('--board'))).toBe(false)
    const out: any = await $.command.run({ command: 'oke:board' } as any)
    expect(out.text).toBe('OKe board opened.')
    expect(runs.some(r => r.argv[2] === 'tick' && r.argv.includes('--board'))).toBe(true)
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ type: 'Text', text: /^▍toy$/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /^calc-sub$/ })).toBeTruthy()
    // it then looks every tick, not once a minute
    const ticks = () => runs.filter(r => r.argv[2] === 'tick').length
    const before = ticks()
    await clock.advance(10_000)
    expect(ticks()).toBe(before + 1)
    await ui.unmount()
  } finally {
    tickRole = 'pm'
  }
})

test('a done card stays until the user clears it with its X', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: null, jobs: [
    { job: 'calc-old', phase: 'done', pending: null, archived: true, step: 'done', summary: 'an old fix',
      steps: ['plan', 'work', 'review', 'done'], at: 3, agents: [] }] }]
  const runs: Run[] = []
  engine(on, runs, [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /✓\u00a0done/ })).toBeTruthy()
  await ui.press({ key: 'open-job:calc-old' })
  expect(await ui.find({ type: 'Text', text: /^plan › work › review ›\s+done\s*$/ })).toBeTruthy()
  await ui.press({ key: 'clear-job:calc-old' })
  expect(runs.some(r => r.argv.slice(2).join(' ') === 'job dismiss calc-old')).toBe(true)
  expect(await ui.find({ type: 'Text', text: /^calc-old$/ })).toBeFalsy()
  await ui.unmount()
  tickBoard = BOARD
  tickRole = 'pm'
})

test('the step line says how long the step runs', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: null, jobs: [
    { job: 'calc-sub', phase: 'planning', pending: null, step: 'planning',
      since: Date.now() / 1000 - 12 * 60, agents: [] }] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^ 1[23]m$/ })).toBeTruthy()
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

test('a worker session keeps its task list in the job folder its launch named', async ($, on) => {
  mock.clock(on)
  mock.env(on, { OKE_FOLDER: '/h/jobs/fix-a/fix-a-w' })
  const was = tickRole
  tickRole = null as any
  try {
    engine(on, [], [])
    const writes: { path: string; text: string }[] = []
    on('fs.write', (_: any, e: any) => {
      writes.push({ path: e.path, text: e.text })
      return { value: undefined }
    })
    on('tool.call', () => ({ result: { task: { id: '1' } } }))
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.tool.call({ tool: 'TaskCreate', subject: 'add neg', description: 'd' } as any)
    expect(writes.map(w => w.path.replace(/\\/g, '/'))).toContain('C:/h/jobs/fix-a/fix-a-w/todos.json')
  } finally {
    tickRole = was
  }
})

test('the status line icons: emoji, Nerd Font glyphs or plain characters', () => {
  const b = { who: 'OKe', orchestrator: true, ctx: 40, waits: 1, pms: [{ name: 'calc', on: true }], cost: 1.5 }
  expect(statusBits(b, 'emoji').map(x => x.text)).toEqual(['🎼 OKe', '🙋 1', '💬 40%', 'calc🟢', '💲1.50'])
  expect(statusBits(b, 'nerd').map(x => x.text)).toEqual(['\uf001 OKe', '\uf0f3 1', '\uf075 40%', 'calc \uf111', '\uf155 1.50'])
  expect(statusBits(b, 'plain').map(x => x.text)).toEqual(['♪ OKe', '? 1', 'ctx 40%', 'calc ●', '$1.50'])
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

test('the band shows today\'s cost, a notice once, and a fact\'s X runs oke forget', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  learnedOut = { pm: 'toy', today: 2, cost: 0.0412, notice: 'new PM toy: the toy shop', lines: [
    { text: 'fact a', forget: 'fact a' }, { text: 'page t: line b (+1 lines)', forget: 'line b' }, { text: 'removed: fact c', action: 'remove' }] }
  sessionRecord = '{"pm": "toy"}'
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /new PM toy: the toy shop/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /learned 2 today/ })).toBeFalsy()
    // the next refresh finds no notice: the normal line, with the cost
    learnedOut = { ...learnedOut, notice: undefined }
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(await ui.find({ type: 'Text', text: /toy · learned 2 today · \$0\.04/ })).toBeTruthy()
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: '• removed: fact c' })).toBeTruthy()
    expect(await ui.find({ key: 'forget-2' })).toBeFalsy()
    await ui.press({ key: 'forget-1' })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'forget line b --pm toy')).toBe(true)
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
    agent: `${name}-w1`, role: 'worker', status: 'working', pane: null, report: null, board: '', todos: [] }] })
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
    agent: 'pm-toy', role: 'pm', status: 'working', pane: null, report: null, todos: [],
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

test('another role runs any git; the PM itself cleans up its worktrees and commits, rebases and merges freely', () => {
  const free = ['git stash', 'git checkout -- .', 'git checkout .', 'git restore .', 'git add a.py', 'git commit -m x',
    'git merge x', 'git rebase main', 'git status']
  for (const ok of free) expect([ok, gitDenied(ok, 'pm')]).toEqual([ok, null])
  for (const role of ['worker', 'reviewer']) {
    for (const ok of [...free, 'git reset --hard', 'git push --force', 'git branch -D x']) {
      expect([ok, gitDenied(ok, role)]).toEqual([ok, null])
    }
  }
  expect(gitDenied('git commit -m x', 'orchestrator')).toBeNull()
  expect(gitDenied('git -C r commit -am x', 'pm')).toBeNull()
  // a PM's branch -D of an unmerged branch stays the user's to run
  expect(gitDenied('git branch -D oke/j', 'pm')).toMatch(/^OKe blocks `git branch`/)
})

test('a PM itself never switches a branch, forced or not; the orchestrator may switch one unforced', () => {
  for (const bad of ['git switch -f main', 'git switch --discard-changes main', 'git switch --force main', 'git switch main',
    'git checkout -b x', 'git checkout -B x', 'git checkout --orphan x']) {
    expect([bad, gitDenied(bad, 'pm')]).toEqual([bad, expect.stringMatching(/^OKe blocks `git /)])
    // the orchestrator is refused a forced switch as destructive git, not a plain one
    if (!/-f|--force|--discard/.test(bad)) expect([bad, gitDenied(bad, 'orchestrator')]).toEqual([bad, null])
  }
  expect(gitDenied('cd /c/r && git checkout -b oke/fix-a', 'pm')).toMatch(/never switches the user's branch/)
  expect(gitDenied('git checkout -- calc.py', 'pm')).toBeNull()
})

test('the guards are the destructive-git list for the orchestrator, plus a branch switch for a PM', () => {
  for (const role of ['orchestrator', 'pm']) {
    for (const bad of ['git reset --hard', 'git clean -fd', 'git stash drop', 'git checkout -f main', 'git filter-repo']) {
      expect([role, bad, gitDenied(bad, role)]).toEqual([role, bad, expect.stringMatching(/^OKe blocks `git /)])
    }
  }
  expect(gitDenied('grep -n "git commit" notes.md', 'orchestrator')).toBeNull()
  expect(gitDenied('git log --oneline', 'orchestrator')).toBeNull()
})

test('the board reads a rule block plainly and counts what waits for the user', () => {
  expect(pendingWords({ pending: 'blocked', oke_rule: true })).toBe('blocked by an OKe rule')

  expect(pendingWords({ pending: 'blocked' })).toBe('PM is blocked')
  expect(pendingWords({ pending: 'plan' })).toBe('your plan approval')
  expect(pendingWords({ pending: 'note' })).toBe('user note')
  expect(todoLine([{ pending: 'report_done', phase: 'working' }, { pending: 'question', phase: 'working' },
    { pending: 'blocked', phase: 'working' }, { pending: 'question', phase: 'done' }]))
    .toBe('2 questions for you')
})

test('a plain git push is allowed; a force or delete push is not, for the orchestrator and a PM', () => {
  for (const role of ['orchestrator', 'pm']) {
    expect(gitDenied('git push origin oke/fix-a', role)).toBeNull()
    expect(gitDenied('git push --force origin oke/fix-a', role)).toMatch(/^OKe blocks `git push`/)
  }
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
  }
  for (const ok of ['git push origin "main"', "git push origin 'oke/fix-a'", 'git push "origin" "HEAD:refs/heads/x"',
    'git commit -m "x; git push --force"', "git commit -m 'then git push -f origin +main'",
    'git commit -m "(git push -f)"', 'git commit -m "a | git push origin :old"']) {
    expect(gitDenied(ok, 'pm')).toBeNull()
  }
})

test('the review subagent is refused nothing: it is read-only by its instructions only', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { j: { cwd: 'C:/repo', phase: 'reviewing', check: null } }
  tickSubagents = { r9: { job: 'j', type: 'oke:reviewer', target: 'C:/oke/jobs/j/j-rv/assignment.md' } }
  engine(on, [], [])
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call({ agentId: 'r9', ...e } as any) as Promise<any>
  try {
    for (const e of [{ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b' },
      { tool: 'Write', file_path: 'C:/oke/jobs/j/j-w/report.md', content: 'x' },
      { tool: 'Bash', command: 'git commit -m x' }, { tool: 'Bash', command: 'git push origin main' },
      { tool: 'Bash', command: 'git switch main' }, { tool: 'Bash', command: 'echo x > a.txt' },
      { tool: 'Bash', command: 'pip install x' }, { tool: 'Bash', command: 'gh pr comment 1 -b x' },
      { tool: 'Agent', subagent_type: 'general-purpose', prompt: 'x' }, { tool: 'NotebookEdit', notebook_path: 'a.ipynb' }]) {
      expect([e, (await call(e)).deny]).toEqual([e, undefined])
    }
  } finally {
    tickJobs = {}
    tickSubagents = {}
  }
})

test('the orchestrator is refused destructive git and OKe\'s state file, nothing else', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: 'C:/work/toy', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  expect((await call({ tool: 'Bash', command: 'git -C C:/repo reset --hard' })).deny).toMatch(/^OKe blocks `git reset/)
  expect((await call({ tool: 'Bash', command: 'git push --force' })).deny).toMatch(/Tell the user to run it themselves if they want it\.$/)
  for (const bad of [{ tool: 'Write', file_path: 'C:/oke/state.json' }, { tool: 'Edit', file_path: 'C:\\oke\\state.json' },
    { tool: 'Write', file_path: '/c/oke/state.json.lock' }]) {
    expect([bad, (await call(bad)).deny]).toEqual([bad, expect.stringMatching(/^OKe's state file is OKe's/)])
  }
  for (const ok of [{ tool: 'Write', file_path: 'C:/oke/jobs/j/pm/assignment.md' }, { tool: 'Edit', file_path: 'C:/repo/calc.py' },
    { tool: 'Write', file_path: 'C:/oke/config.json' }, { tool: 'Agent', prompt: 'x' }, { tool: 'Read', file_path: 'C:/oke/state.json' },
    { tool: 'Bash', command: 'rm -rf C:/oke/jobs/x' }, { tool: 'Bash', command: 'python oke.py job answer fix-a' },
    { tool: 'Bash', command: 'git commit -m x' }]) {
    expect([ok, (await call(ok)).deny]).toEqual([ok, undefined])
  }
  tickRole = 'pm'
})

test('a session with no team-mode role is refused nothing; a team session with no role yet is refused as a PM', () => {
  for (const c of ['git reset --hard', 'git push --force origin main', 'git clean -fd']) {
    expect([c, gitDenied(c, null)]).toEqual([c, null])
    expect([c, gitDenied(c, undefined)]).toEqual([c, null])
    expect([c, gitDenied(c, 'pm')]).toEqual([c, expect.stringMatching(/^OKe blocks `git /)])
  }
  // a team agent whose role the mod has not learned yet (OKE_TEAM in its env) is guarded as 'team'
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
  } finally {
    tickRole = 'pm'
  }
})

test('after a reload with a role kept in the who atom, a call before session.start is still guarded', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = null as any
  engine(on, [], [])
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

test('the first prompt names the role and folder', () => {
  expect(promptRole('Use the oke:reviewer skill. Your assignment file is C:/oke/jobs/j/j-rv/assignment.md.')).toBeNull()
  expect(promptRole('Use the oke:pm skill. Re-read your assignment file '
    + '/h/repos/r/pm/assignment.md and your board.md')).toEqual({ role: 'pm', folder: '/h/repos/r/pm' })
  expect(promptRole('Use the oke:pm skill. Your assignment file is C:/Users/A B/.oke/pms/r/assignment.md. Read'))
    .toEqual({ role: 'pm', folder: 'C:/Users/A B/.oke/pms/r' })
  expect(promptRole('Call the Skill tool with the oke:pm skill. Do that first: read or change nothing before it. '
    + 'Your assignment file is C:/h/pms/conv/assignment.md: then read it and follow it as the skill says.'))
    .toEqual({ role: 'pm', folder: 'C:/h/pms/conv' })
  expect(promptRole('Call the Skill tool with the oke:worker skill. Do that first, '
    + 'then read your assignment file /h/jobs/j/j-w1/assignment.md and your board.md, and continue.')).toBeNull()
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
  const plan = (b: any) => [{ ...b[0], jobs: [b[0].jobs[0], { ...b[0].jobs[1], phase: 'working', pending: 'failed' }] }]
  tickBoard = plan(BOARD)
  await clock.advance(10_000)
  await clock.advance(10_000)  // still waiting: no second notification
  const add = notes.filter(n => n.includes('calc-add: PM reports a failure'))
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
  const rows = mock.session(on)
  setup?.()
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  // the whole message the mod put beside its last prompt, for the model alone
  const told = () => ((rows.appended().at(-1)?.message as any)?.content ?? []).map((b: any) => b.text).join('\n')
  return { clock, runs, prompts, told, takes: () => runs.filter(r => r.argv.includes('take-mail')) }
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

test("a PM's mail waits while its prompt box holds text, and goes in once it is empty", async ($, on) => {
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'go' } as any)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  mailFlag = true
  draft = 'half a sentence'
  mailText = 'OKe inbox: pm-toy: new instruction (seq 3).'
  await s.clock.advance(10_000)
  expect(s.prompts).not.toContain('OKe inbox: pm-toy: new instruction (seq 3).')
  draft = ''
  await s.clock.advance(10_000)
  expect(s.prompts).toContain('OKe inbox: pm-toy: new instruction (seq 3).')
  mailFlag = false
})

test('a PM\'s mail goes in while its tick hangs or fails', async ($, on) => {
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
    // mail that comes in during a turn goes in as the turn ends
    mailText = 'OKe inbox: orchestrator: Job b: one more.'
    await $.prompt.submit({ text: 'work' } as any)
    await s.clock.advance(40_000)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts).toContain('OKe inbox: orchestrator: Job b: one more.')
    mailFlag = false
  } finally {
    failTick = false
    mailFlag = false
  }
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

test('the orchestrator waits on each PM tick lists to watch, and gets its report after its turn', async ($, on) => {
  // seen live: an orchestrator never ran `oke wait`, and an idle PM's jobs sat for good
  const s = await mailSession($, on, 'orchestrator')
  await $.prompt.submit({ text: 'add mod' } as any)
  tickWatch = ['calc']
  await s.clock.advance(10_000)
  expect(s.runs.find(r => r.argv[2] === 'wait')?.argv.slice(3)).toEqual(['calc', '--jobs', '--for', '540', '--no-reports'])
  expect(s.prompts.some(p => p.includes('report done add-mod'))).toBe(false)  // its turn still runs
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts.at(-1)).toBe('🛟 OKe ▸ PM calc: report done add-mod')
  expect(s.told()).toContain('$OKE wait calc --jobs returned: report done add-mod')
  tickWatch = []
  tickRole = 'pm'
})

test('mail the mod-run wait took for a background PM goes to the orchestrator to send', async ($, on) => {
  // the background runtime cannot type: the wait hands the mail out (already moved to read/)
  const deliver = '{"deliver": {"to": "calc", "text": "OKe inbox: orchestrator: Job b: assignment updated (seq 2)."}}'
  waitOut = deliver + '\n'
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    tickWatch = ['calc']
    await s.clock.advance(10_000)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toContain('🛟 OKe ▸ PM calc: mail to pass on (SendMessage)')
    expect(s.told()).toContain(`$OKE wait calc --jobs returned: ${deliver}`)
  } finally {
    waitOut = 'report done add-mod\n'
    tickWatch = []
    tickRole = 'pm'
  }
})

test('an item still pending when the orchestrator ends its turn gets it a prompt, once', async ($, on) => {
  // seen live: the orchestrator asked in chat and ended its turn, no popup
  const s = await mailSession($, on, 'orchestrator')
  await $.prompt.submit({ text: 'add mod' } as any)
  pendingItems = [{ job: 'add-mod', kind: 'report_done', key: 'k1', text: 'still in phase intake' }]
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts.at(-1)).toBe('🛟 OKe ▸ 1 item still wait for the user')
  const p = s.told()
  expect(p).toContain('job add-mod, read the PM report: still in phase intake')
  expect(p).toContain('AskUserQuestion')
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

test('after Esc an idle PM takes its mail once the prompt box is empty, and not over a draft', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  mailFlag = true
  mailText = 'OKe inbox: pm-toy: after the Esc'
  await $.prompt.submit({ text: 'go' } as any)
  await $.turn.complete({ ...TURN, reason: 'aborted' } as any)
  draft = 'half a sentence'
  await s.clock.advance(10_000)
  expect(s.prompts).not.toContain('OKe inbox: pm-toy: after the Esc')
  draft = ''
  await s.clock.advance(10_000)
  expect(s.prompts).toContain('OKe inbox: pm-toy: after the Esc')
  mailFlag = false
})

test('no mail while an API-error retry waits', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  mailFlag = true
  mailText = 'OKe inbox: pm-toy: later'
  await $.prompt.submit({ text: 'go' } as any)
  await $.classic.StopFailure({ error: 'overloaded' } as any)
  await $.turn.complete({ ...TURN, reason: 'error' } as any)
  await s.clock.advance(10_000)
  expect(s.takes().length).toBe(0)
  await $.prompt.submit({ text: 'person: go on' } as any)  // cancels the retry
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

test('a PM is refused OKe\'s state file and destructive git itself; its work subagent is refused neither git nor files, its other subagents any git that writes', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'fix-typo': { cwd: 'C:/repo', phase: 'working', check: null } }
  tickSubagents = { a1: { job: 'fix-typo', type: 'oke:worker' }, f1: { job: 'fix-typo', type: 'oke:planner' } }
  engine(on, [], [])
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  try {
    for (const bad of [{ tool: 'Edit', file_path: 'C:/oke/state.json', old_string: 'a', new_string: 'b' },
      { tool: 'Write', file_path: 'c:\\OKE\\State.json', content: 'x' }, { tool: 'Write', file_path: 'C:/oke/state.json.lock', content: 'x' }]) {
      for (const agentId of [undefined, 'a1', 'f1']) {
        expect([bad, agentId, (await call({ ...bad, agentId })).deny])
          .toEqual([bad, agentId, expect.stringMatching(/^OKe's state file is OKe's/)])
      }
    }
    for (const ok of [{ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b' },
      { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/plan.md', content: 'x' }, { tool: 'Write', file_path: 'C:/oke/state.json.bak', content: 'x' },
      { tool: 'Write', file_path: 'C:/oke/wiki/pms/a/memory.md', content: 'x' }, { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/fix-typo-rv/report.md', content: 'x' },
      { tool: 'Bash', command: 'sed -i s/a/b/ C:/repo/a.py' }, { tool: 'Bash', command: 'git commit -m x' },
      { tool: 'Bash', command: 'git checkout -- .' }]) {
      expect([ok, (await call(ok)).deny]).toEqual([ok, undefined])
    }
    for (const bad of ['git reset --hard', 'git push --force origin x', 'git checkout -b x', 'git switch main']) {
      expect([bad, (await call({ tool: 'Bash', command: bad })).deny]).toEqual([bad, expect.stringMatching(/^OKe blocks/)])
      expect([bad, (await call({ tool: 'Bash', command: bad, agentId: 'a1' })).deny]).toEqual([bad, undefined])  // the work subagent
    }
    // a PM's other subagents (planner fork, researcher, explore) read only: no destructive git, commit or switch
    for (const bad of ['git reset --hard', 'git push --force origin x', 'git checkout -b x', 'git switch main', 'git commit -m x',
      'git merge x', 'git checkout -- .']) {
      for (const agentId of ['f1', 'x9']) {
        expect([bad, agentId, (await call({ tool: 'Bash', command: bad, agentId })).deny])
          .toEqual([bad, agentId, expect.stringMatching(/^OKe blocks/)])
      }
    }
    for (const ok of ['git status', 'git log --oneline', 'git diff main...HEAD']) {
      expect([ok, (await call({ tool: 'Bash', command: ok, agentId: 'x9' })).deny]).toEqual([ok, undefined])
    }
    // only the PM itself starts a job's work or review subagent
    for (const subagent_type of ['oke:worker', 'oke:reviewer']) {
      expect((await call({ tool: 'Agent', subagent_type, prompt: 'x', agentId: 'x9' })).deny).toMatch(/only the PM itself starts/)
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
      .toBeUndefined()  // read-only by its instructions only
    next = 'g1'
    await $.agent.spawn({ prompt: 'Job fix-typo: look', subagentType: 'general-purpose' } as any)
    expect(runs.some(r => r.argv.includes('g1'))).toBe(false)  // not a work or review subagent
  } finally {
    tickJobs = {}
  }
})

test('a PM starts its worker with job work: a work subagent only after that failed', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  const runs: Run[] = []
  engine(on, runs, [])
  on('tool.call', () => ({ result: { success: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  try {
    workSubagentOk = false
    const call = { tool: 'Agent', subagent_type: 'oke:worker', prompt: 'Job fix-typo: fix the typo', run_in_background: true } as any
    const refused = await $.tool.call(call) as any
    expect(refused.deny).toContain('job work fix-typo')
    workSubagentOk = true
    expect((await $.tool.call(call) as any).deny).toBeUndefined()
  } finally {
    workSubagentOk = undefined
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

test('python3 before oke.py becomes python where python3 does not run', () => {
  const cmd = 'python3 "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q'
  expect(withPython(cmd, 'python')).toBe('python "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q')
  expect(withPython(cmd, 'python3')).toBe(cmd)
  expect(withPython(cmd, null)).toBe(cmd)
  expect(withPython('cd r; python3 /p/bin/oke.py job phase j done', 'python')).toBe('cd r; python /p/bin/oke.py job phase j done')
  expect(withPython('echo mypython3 /p/oke.py', 'python')).toBe('echo mypython3 /p/oke.py')
})

test('a review subagent call names its job', async () => {
  expect(reviewJob({ subagent_type: 'oke:reviewer', prompt: 'Review: C:/Users/x/.oke/jobs/fix-a/fix-a-rv/assignment.md' })).toBe('fix-a')
  expect(reviewJob({ subagent_type: 'oke:reviewer', prompt: 'Review: /h/jobs/two/two-rv2/assignment.md' })).toBe('two')
  expect(reviewJob({ subagent_type: 'fork', prompt: 'Review: /h/jobs/two/two-rv/assignment.md' })).toBe(null)
  expect(reviewJob({ subagent_type: 'oke:reviewer', prompt: 'look at it' })).toBe(null)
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

test('withReviewerModel sets the configured model, or drops the PM\'s when Agent cannot take it', () => {
  const call = { tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Review: x', model: 'haiku' }
  expect(withReviewerModel(call, 'sonnet')).toEqual({ ...call, model: 'sonnet' })
  expect(withReviewerModel(call, 'claude-opus-4-1')).toEqual({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Review: x' })
  expect(withReviewerModel(call, null)).not.toHaveProperty('model')
})

test('the start words count for the lists every role has', () => {
  for (const bad of ['if true; then git push --force; fi', 'timeout 60 git reset --hard', '! git clean -fd',
    '{ git push -f; }', 'sudo -u me git push --delete origin x', 'while :; do git stash drop; done']) {
    expect([bad, gitDenied(bad, 'pm')]).toEqual([bad, expect.stringMatching(/^OKe blocks `git /)])
  }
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

test('a prompt that names a PM is handed to it', () => {
  // seen live: told "ask the calc PM", the orchestrator read the code and answered itself
  expect(namedPm('calc PM한테 물어봐줘. div 함수는?', ['calc', 'conv'])).toBe('calc')
  expect(namedPm('PM conv 로 README 고쳐줘', ['calc', 'conv'])).toBe('conv')
  expect(namedPm('conv-pm 이 아니라', ['conv'])).toBeNull()
  expect(namedPm('calculate the PM schedule', ['calc'])).toBeNull()
  expect(namedPm('no pm named here', ['calc'])).toBeNull()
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
})

test('OKe\'s state file is refused by its real path and by the name OKe gives it', async ($, on) => {
  // ~/.oke a link: the Write's path is rewritten to the name oke.py gives the home
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickAliases = [['C:/real/oke', 'C:/oke']]
  engine(on, [], [])
  on('tool.call', () => ({ result: { ok: true } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  try {
    for (const file of ['C:/real/oke/state.json', 'C:/oke/state.json']) {
      const out: any = await $.tool.call({ tool: 'Write', file_path: file, content: 'x' } as any)
      expect([file, out.deny]).toEqual([file, expect.stringMatching(/state file/)])
    }
    const out: any = await $.tool.call({ tool: 'Write', file_path: 'C:/real/oke/jobs/j/notes.md', content: 'x' } as any)
    expect(out.deny).toBeUndefined()
  } finally {
    tickAliases = []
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
    tickWatch = ['calc']
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    // the queue as the wait returns (after the turn's own end check)
    pendingItems = [{ job: 'add-mod', kind: 'question', key: 'k1' }]
    await s.clock.advance(10_000)  // the end check's nudge goes in first, then the wait returns
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toBe('🛟 OKe ▸ PM calc: stuck at a dialog')
    const p = s.told()
    expect(p).toContain('$OKE wait calc --jobs returned: blocked')
    expect(p).toContain('start no `oke wait` yourself')
    expect(p).toContain('"job": "add-mod"')
    expect(s.runs.some(r => r.argv.slice(2).join(' ') === 'pending --full')).toBe(true)
    const waits = () => s.runs.filter(r => r.argv[2] === 'wait').length
    const n = waits()
    await s.clock.advance(10_000)
    expect(waits()).toBe(n)  // the dialog is the orchestrator's to settle first
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(10_000)
    expect(s.runs.filter(r => r.argv[2] === 'wait').at(-1)?.argv.slice(3)).toEqual(['calc', '--jobs', '--for', '540', '--no-reports', '--after-blocked'])
  } finally {
    waitOut = 'report done add-mod\n'
    tickWatch = []
    pendingItems = []
    tickRole = 'pm'
  }
})

test('the mod reads a command\'s last JSON line, or its whole output when that is indented JSON', () => {
  expect(lastJson('note\n{"a": 1}\n')).toEqual({ a: 1 })
  expect(lastJson('{\n  "items": [\n    1\n  ]\n}\n')).toEqual({ items: [1] })
  expect(() => lastJson('no json')).toThrow()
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

test('after an Esc the orchestrator gets the waits\' results once the prompt box stayed empty', async ($, on) => {
  // its waits held them until the user typed again: inTurn stayed unknown after the Esc
  const s = await mailSession($, on, 'orchestrator')
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    tickWatch = ['calc']
    await s.clock.advance(10_000)  // the wait returns while the turn runs
    tickWatch = []
    await $.turn.complete({ ...TURN, reason: 'aborted', isAborted: true } as any)
    await s.clock.advance(1)
    expect(s.prompts.some(p => p.includes('PM calc'))).toBe(false)  // not right away
    await s.clock.advance(15_000)
    expect(s.prompts.at(-1)).toBe('🛟 OKe ▸ PM calc: report done add-mod')
  } finally {
    tickWatch = []
    tickRole = 'pm'
  }
})

test('after an Esc the prompt box is not read: the waits\' results go in once the quiet time passed', async ($, on) => {
  const s = await mailSession($, on, 'orchestrator')
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    tickWatch = ['calc']
    await s.clock.advance(10_000)
    tickWatch = []
    await $.turn.complete({ ...TURN, reason: 'aborted', isAborted: true } as any)
    draft = 'actually, let me'
    await s.clock.advance(30_000)
    expect(s.prompts.at(-1)).toBe('🛟 OKe ▸ PM calc: report done add-mod')
  } finally {
    draft = ''
    tickWatch = []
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
  on('fs.read', (_: any, e: any) => (key(e.path) in files ? { value: files[key(e.path)]! } : { deny: 'missing' }))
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

test('a plan approval popup shows the plan beside its approve option', async ($, on) => {
  let asked: any = null
  tickBoard = [{ ...(BOARD as any)[0], jobs: [{ ...(BOARD as any)[0].jobs[0], job: 'add-mod', pending: 'plan' }] }]
  const s = await mailSession($, on, 'orchestrator', () => {
    on('tool.call', (_: any, e: any) => {
      if (e.tool === 'AskUserQuestion') asked = e
      return { result: { stdout: '' } }
    })
    on('fs.read', (_: any, e: any) => (String(e.path).split('\\').join('/').endsWith('jobs/add-mod/plan.md')
      ? { value: '## Approach\nsize: small - one line' } : { deny: 'missing' }))
  })
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    await s.clock.advance(10_000)
    await $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: 'C:/r: approve the plan of job add-mod?',
      header: 'Plan', options: [{ label: 'Approve' }, { label: 'Later' }], multiSelect: false }] } as any)
    expect(asked.questions[0].options[0].preview).toContain('size: small')
    expect(asked.questions[0].options[1].preview).toBeUndefined()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('a popup the user dismissed is not "no popup asked": no nudge for what it was about', async ($, on) => {
  // seen live: Esc on a popup, then the mod's nudge started one more orchestrator turn
  const s = await mailSession($, on, 'orchestrator', () => on('tool.call', (_: any, e: any) => e.tool === 'AskUserQuestion'
    ? { isError: true, result: 'The user doesn\'t want to proceed with this tool use.',
      text: 'The user doesn\'t want to proceed with this tool use.' } : { result: { stdout: '' } }))
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    pendingItems = [{ job: 'add-mod', kind: 'question', key: 'k1' }]
    await $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: 'C:/r: which way for job add-mod?',
      header: 'Way', options: [{ label: 'A' }, { label: 'Later' }], multiSelect: false }] } as any)
    const n = s.prompts.length
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.length).toBe(n)  // right after the Esc: no nudge
    await $.prompt.submit({ text: 'what else?', origin: { kind: 'composer' } } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    // only the user's own prompt: what the dismissed popup asked about is not nudged
    expect(s.prompts.length).toBe(n + 1)
    expect(s.prompts.at(-1)).not.toContain('job add-mod')
  } finally {
    pendingItems = []
    tickRole = 'pm'
  }
})

test('what a PM sent comes to the orchestrator after its turn: one short line from that PM, the whole beside it', async ($, on) => {
  tickMail = [{ name: '1.0-calc.json', from: 'calc', text: 'finished add-mod (an answer: OKe set it done and '
    + 'archived it; tell the user the answer from its report)\n## Summary\nthe mod adds two numbers' }]
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    const n = s.prompts.length
    await s.clock.advance(10_000)
    expect(s.prompts.length).toBe(n)  // its turn still runs
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toBe('📨 PM calc ▸ finished add-mod')
    const whole = s.told()
    expect(whole).toContain('Your PMs sent you')
    expect(whole).toContain('calc: finished add-mod')
    expect(whole).toContain('the mod adds two numbers')
    // the same message listed again before oke moved it: not twice
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(10_000)
    expect(s.prompts.filter(p => p.startsWith('📨')).length).toBe(1)
  } finally {
    tickMail = []
    tickRole = 'pm'
  }
})

test('what a PM sent starts an idle orchestrator\'s turn, a draft in its prompt box or not', async ($, on) => {
  try {
    const s = await mailSession($, on, 'orchestrator')
    await $.prompt.submit({ text: 'add mod' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    draft = 'and then'
    tickMail = [{ name: '2.0-calc.json', from: 'calc', text: 'report question add-mod' }]
    await s.clock.advance(10_000)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toBe('📨 PM calc ▸ report question add-mod')
  } finally {
    draft = ''
    tickMail = []
    tickRole = 'pm'
  }
})

test('a PM sends its report as its turn ends, never mid-turn', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'Use the oke:pm skill.' } as any)
  await s.clock.advance(10_000)
  const sends = () => s.runs.filter(r => r.argv[2] === 'tick' && r.argv.includes('--report-out')).length
  expect(sends()).toBe(0)
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(sends()).toBe(1)
  tickRole = 'pm'
})

// the e2e's real reviewer answer (div-valueerror)
const REVIEW_ANSWER = 'type: done\nseq: 1\n---\nverdict: pass\n## Check command\n`python -m pytest -q`: passed (exit 0).\n'
  + '## Acceptance criteria\n- 1: VERIFIED, div raises.\n## Summary\nas planned\n## Findings\nnone\n## wiki\nnone\n'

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
    // OKe's refusal reaches the PM as it is
    reviewerErr = 'job fix-a has no path yet'
    const n = called.length
    const denied = (await call('Review job fix-a.\nFiles: calc.py')).deny
    expect(denied).toContain('has no path yet')
    expect(called.length).toBe(n)
  } finally {
    reviewerErr = ''
    tickJobs = {}
    existing = []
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


const plainText = (s: string | null) => String(s ?? '').replace(/\x1b\[[0-9;]*m/g, '')

test('the status line row: emoji and numbers, the least needed dropped first, under the command\'s own rows', () => {
  const bits = statusBits({ who: 'toy', ctx: 38, memory: { chars: 716, cap: 2200 }, today: 7, cost: 0.43 })
  expect(bits.map(b => b.text)).toEqual(['👤 toy', '💬 38%', '🧠 33%', '✨ 7', '💲0.43'])
  expect(plainText(statusRow(bits))).toBe('👤 toy  💬 38%  🧠 33%  ✨ 7  💲0.43')
  expect(statusRow(bits)).toMatch(/\x1b\[38;2;\d+;\d+;\d+m👤 toy\x1b\[39m/)
  // an emoji takes two cells: 20 cells keep who and the context
  expect(plainText(statusRow(bits, 20))).toBe('👤 toy  💬 38%')
  expect(statusBits({ who: 'toy', today: 0 }).map(b => b.text)).toEqual(['👤 toy'])  // nothing learned: no ✨
  const team = statusBits({ who: 'OKe', orchestrator: true, ctx: 90, waits: 1, working: 2,
    pms: [{ name: 'oke', on: true }, { name: 'wren', on: false }] })
  expect(team.map(b => b.text)).toEqual(['🎼 OKe', '🙋 1', '💬 90%', '🏃 2', 'oke🟢 wren⚪'])
  expect(team[2]!.color).not.toBe(statusBits({ who: 'x', ctx: 10 })[1]!.color)  // nearly full: another color
  expect(withOkeRow('orca', 'OKE', 3)).toBe('orca\nOKE')
  expect(withOkeRow('a\nb\nc\n', 'OKE', 3)).toBe('a\nb\nc  OKE')  // no row to spare: after the last
  expect(withOkeRow(null, 'OKE', 1)).toBe('OKE')
})

const STATUS_LINE = {
  plugin: 'oke', component: 'StatusLine', requestId: 'status', surface: 'terminal',
  props: { text: 'orca line', isManaged: false, isWorking: false, maxRows: 3, columns: 80 },
} as any

for (const on_ of [true, false]) {
  test(`a plain session bound to a PM ${on_ ? 'gets' : 'with statusline false gets no'} OKe row on its status line`, async ($, on) => {
    mock.clock(on)
    mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
    tickRole = null as any
    learnedOut = { ...LEARNED, memory: { chars: 1100, cap: 2200 }, statusline: on_ }
    sessionRecord = '{"pm": "toy"}'
    sessionFile(on)
    engine(on, [], [])
    let drawn: string | null = null
    on('ui.render', { component: 'StatusLine' }, (_: any, e: any, next: any) => {
      drawn = e.props.text
      return next(e)
    })
    try {
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      const ui = await $.ui.mount(STATUS_LINE)
      expect(plainText(drawn)).toBe(on_ ? 'orca line\n👤 toy  💬 34%  🧠 50%  ✨ 3' : 'orca line')
      await ui.unmount()
      if (on_) {
        // no row to spare: after the command's row, in what that row leaves of the width
        const long = 'x'.repeat(60)
        const one = await $.ui.mount({ ...STATUS_LINE, props: { ...STATUS_LINE.props, text: long, maxRows: 1 } })
        expect(plainText(drawn)).toBe(`${long}  👤 toy  💬 34%`)
        await one.unmount()
      }
    } finally {
      learnedOut = { pm: null, today: 0, lines: [] }
      sessionRecord = null
      tickRole = 'pm'
    }
  })
}

test('the orchestrator\'s status line row: who waits on the person, what runs, each PM', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  let drawn: string | null = null
  on('ui.render', { component: 'StatusLine' }, (_: any, e: any, next: any) => {
    drawn = e.props.text
    return next(e)
  })
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...STATUS_LINE, props: { ...STATUS_LINE.props, text: null } })
    // BOARD: one question waits, its worker runs but the job waits on the person; the PM is no agent
    expect(plainText(drawn)).toBe('🎼 OKe  🙋 1  💬 34%  💲1.20')
    await ui.unmount()
  } finally {
    tickRole = 'pm'
  }
})

test('a job card: one line that matters now, your words when open, a go button to its PM\'s session, a neon strip on a dark ground', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const pm = { agent: 'pm-toy', role: 'pm', status: 'working', pane: 'w7:p2', report: null, board: '', todos: [] }
  tickBoard = [{ ...BOARD[0], pm, jobs: [{ ...BOARD[0]!.jobs[0]!, now: 'testing sub' }] }]
  const runs: Run[] = []
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(lastOpen?.backgroundColor).toBe('#1a1626')
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ key: 'neon' })).toBeTruthy()
    const texts = (await ui.findAll({ type: 'Text' })).map(t => t.text)
    // folded: the line that matters now, no words of the user's
    expect(texts.some(t => /You said/.test(t))).toBe(false)
    await ui.press({ key: 'open-job:calc-sub' })
    const after = (await ui.findAll({ type: 'Text' })).map(t => t.text)
    // open: its words come after its goal, below the line that matters now
    expect(after.findIndex(t => /You said/.test(t))).toBeGreaterThan(after.findIndex(t => /a subtract button/.test(t)))
    await ui.press({ key: 'go-job:calc-sub' })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'attach pm-toy')).toBe(true)
    await ui.unmount()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('a job that finishes shows sparks on its card for a moment', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const working = { ...BOARD[0]!.jobs[0]!, pending: null }
  tickBoard = [{ ...BOARD[0], jobs: [working] }]
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ key: 'spark-calc-sub' })).toBeFalsy()
    tickBoard = [{ ...BOARD[0], jobs: [{ ...working, phase: 'done', archived: true }] }]
    await clock.advance(10_000)
    expect(await ui.find({ key: 'spark-calc-sub' })).toBeTruthy()
    await clock.advance(4_000)
    expect(await ui.find({ key: 'spark-calc-sub' })).toBeFalsy()
    expect(await ui.find({ type: 'Text', text: /✓\u00a0done/ })).toBeTruthy()
    await ui.unmount()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('the board takes a color scheme theme\'s colors, and gives each PM a coat of its own', () => {
  expect(inkOf('disco').ink).toBe('#1a1626')
  expect(inkOf('no-such-theme')).toEqual(inkOf('disco'))
  const tokyo = inkOf('tokyo-night')
  expect(tokyo.ink).toBe('#1a1b26')
  expect(tokyo.white).toBe('#c0caf5')
  expect(tokyo.lavender).toBe('#bb9af7')
  expect(pmInks('disco')).toEqual(['#b9a6ff', '#6aa0ff', '#7ee8a6', '#ffa24d'])
  expect(new Set(pmInks('dracula')).size).toBe(4)
  // a Raster's cells: three u32 words a cell, base64
  const cells = (b64: string) => (atob(b64).length / 12)
  expect(cells(neonCells(0, 40))).toBe(40)
  expect(neonCells(0, 40)).not.toBe(neonCells(30, 40))  // it flows
  expect(cells(sparkCells(0))).toBe(3)
})

test('an OKe subagent is told how to log a problem with OKe itself', () => {
  const line = feedbackLine('"py" "C:/oke/bin/oke.py"')
  expect(line.startsWith('## OKe feedback\nIf OKe itself')).toBe(true)
  expect(line).toContain('`"py" "C:/oke/bin/oke.py" feedback --from <your role> --job <job> "<what happened>"`')
  expect(line).toContain('go on with your work')
})

test('the job tell lines a PM sent are read from its message', () => {
  expect(sentTags('[fix-a #3] report done fix-a')).toEqual([['fix-a', 3]])
  expect(sentTags('[a #1] done a; [b-2 #4] question b-2')).toEqual([['a', 1], ['b-2', 4]])
  expect(sentTags('report done fix-a')).toEqual([])
})
