import { expect, mock, test } from 'claude-code/testing'
import { THEME_NAMES, jobPm, reportGuard, normCommand, runsOke, inlineDenied, scriptPaths, scriptMentions, reviewFilesDenied, sendDenied, nodeName, pmJob, spawnDenied, subagentRows, subagentsLine, newNudges, nudgeLine, okeLine, feedbackLine, inkOf, neonCells, pmInks, sparkCells, statusBits, statusRow, withOkeRow, jobActive, pmActive, canonPaths, framesOf, lastJson, paletteOf, pendingWords, promptRole, todoLine, wantsSnapshot, withPython, withSnapshot, ownOkeCommand } from './register'

type Run = { argv: readonly string[], init?: { env?: Record<string, string>, stdin?: string } }

const BOARD = [{
  name: 'toy', key: 'toy', pm: null,
  jobs: [{ job: 'calc-sub', phase: 'reviewing', pending: 'question', size: 'small',
    words: 'add a subtract button to the calculator', summary: 'a subtract button', step: 'reviewing',
    steps: ['plan', 'work', 'review'], at: 2, subagents: 2, agents: [{
    agent: 'calc-sub', role: 'pm', status: 'working', pane: 'w7:p9', report: null,
    board: '## Now\nwriting sub', cost: 0.4, todos: [
      { content: 'write sub', status: 'completed' }, { content: 'test sub', status: 'in_progress' },
      { content: 'docs', status: 'pending' }] }] },
  { job: 'calc-add', phase: 'done', pending: null, agents: [{
    agent: 'calc-add', role: 'pm', status: 'idle', pane: 'w7:p8', report: 'done',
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
let unrecorded = false  // spawn has not recorded the agent yet
let tickFolder = '/oke/jobs/j/w1'
let failTick = false  // oke tick prints no JSON
let tickNudges: any[] = []  // oke tick nudges: the PM's quiet jobs, or the orchestrator's quiet PMs
let pendingItems: any[] = []  // oke pending
let pendingTells: string[] = []  // oke pending --full: the lines an OKe update queued for the orchestrator
let existing: string[] = []  // files fs.exists finds
let folderGone = false  // the tick's folder is gone (its job archived)
let tickJobs: Record<string, any> = {}  // oke tick job_info: a PM's open jobs
let tickAliases: [string, string][] = []  // oke tick: folders a symbolic link leads elsewhere
let contexts: (readonly string[] | undefined)[] = []  // the context each prompt carried
let tickGate: Promise<void> | null = null  // while set, an oke tick hangs until it resolves
let gatedTick = ''  // what such a tick prints: what oke.py knew as it started
let gateHit = false  // a tick hangs on the gate
let learnedOut: any = { pm: null, today: 0, lines: [] }  // oke learned --session <id> --json
let learnedGate: Promise<void> | null = null  // while set, an oke learned answers (as it was asked) only once it resolves
let sessionRecord: string | null = null  // sessions/sid-1.json in OKe's home; null: no such file
let lastOpen: any = null  // what the board's ui.open asked for
let snapshotOut: any = null  // oke wiki snapshot: {"text": ...} as oke.py prints it; null: the default answer
let promptHookOut: any = {}  // oke hook prompt: what a plain session's PM learned elsewhere

function answer(args: readonly string[]) {
  if (args[0] === 'tick') {
    if (failTick) return undefined
    // as oke.py's tick: the orchestrator has no folder of its own
    const orch = tickRole === 'orchestrator'
    return { role: tickRole, agent: unrecorded ? null : tickRole === 'pm' ? 'pm-toy' : 'calc-sub-w1', folder: orch ? null : tickFolder, home: 'C:/oke', events: [], events_offset: 0, aliases: tickAliases, board: tickRole === 'worker' || (tickRole === null && !args.includes('--board')) ? null : tickBoard, job_info: tickJobs, nudges: orch || tickRole === 'pm' ? tickNudges : undefined }
  }
  if (args[0] === 'learned') return learnedOut
  if (args[0] === 'hook' && args[1] === 'prompt') return promptHookOut
  // as oke.py prints them
  if (args[0] === 'wiki' && args[1] === 'snapshot' && snapshotOut) return snapshotOut
  if (args[0] === 'pending') return { items: pendingItems, tells: pendingTells }
  if (args[0] === 'boundary') return { role: tickRole, answered: answeredNow, next: nextWork, min_percent: 30 }
  return {}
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
    prompts.push(e.text)
    contexts.push(e.context)
    return { text: e.text }
  })
  on('turn.complete', () => ({ text: '' }))
  on('fs.exists', (_: any, e: any) => ({
    // the tick's folder is there unless a test took it away (archived)
    value: existing.includes(String(e.path).replace(/\\/g, '/')) || (!folderGone && String(e.path).replace(/\\/g, '/').replace(/^[A-Za-z]:/, '') === tickFolder)
      || okeState && String(e.path).endsWith('state.json'),
  }))
  on('prompt.read', () => ({ value: { text: draft, cursor: draft.length } }))
}

const TURN = { answer: '', durationMs: 1, isAborted: false, turnId: 't1' }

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

test('the board lists a job\'s PM and expands its board.md', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ key: 'open-calc-sub' })).toBeFalsy()  // its PM shows once the job is open
    await ui.press({ key: 'open-job:calc-sub' })
    expect((await ui.find({ key: 'open-calc-sub' }))?.text).toMatch(/● PM working/)
    expect(await ui.find({ type: 'Text', text: /## Now/ })).toBeFalsy()
    expect(await ui.find({ key: 'go-calc-sub' })).toBeFalsy()
    await ui.press({ key: 'open-calc-sub' })
    expect(await ui.find({ type: 'Text', text: /## Now/ })).toBeTruthy()
    expect(await ui.find({ key: 'go-calc-sub' })).toBeTruthy()
    await ui.press({ key: 'open-calc-sub' })
    await ui.press({ key: 'open-job:calc-sub' })
    await ui.unmount()
  }
  tickRole = 'pm'
})

test('a job card says auto or ask, and its button switches it with `job auto`', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const runs: Run[] = []
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect((await ui.find({ key: 'auto-job:calc-sub' }))?.text).toMatch(/ask/)
    await ui.press({ key: 'auto-job:calc-sub' })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'job auto calc-sub')).toBe(true)
    expect((await ui.find({ key: 'auto-job:calc-sub' }))?.text).toMatch(/auto/)
    await ui.press({ key: 'auto-job:calc-sub' })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'job auto calc-sub --off')).toBe(true)
    expect((await ui.find({ key: 'auto-job:calc-sub' }))?.text).toMatch(/ask/)
    await ui.unmount()
  } finally {
    tickRole = 'pm'
  }
})

test('a job or PM spins only while someone works on it now', () => {
  const pm = { agent: 'pm-toy', role: 'pm', status: 'working' } as any
  const idle = { ...pm, status: 'idle' }
  const w = (status: string) => [{ agent: 'j-w1', role: 'worker', status }] as any
  expect(jobActive({ job: 'j', phase: 'working', agents: w('working') } as any, idle)).toBe(true)
  expect(jobActive({ job: 'j', phase: 'working', agents: [], subagent: true } as any, idle)).toBe(true)
  expect(jobActive({ job: 'j', phase: 'working', agents: [], subagents: 1 } as any, null)).toBe(true)  // its worker subagent
  expect(jobActive({ job: 'j', phase: 'working', agents: [], subagents: 0 } as any, null)).toBe(false)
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

test('the org chart shows each job PM with its subagents, and a done job waiting for its handover', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ ...BOARD[0], pm: null,
    jobs: [{ job: 'calc-neg', phase: 'reviewing', pending: null, subagents: 1,
      agents: [{ agent: 'calc-neg', role: 'pm', status: 'working', pane: 'w7:p2', report: null, board: '', todos: [] }] },
    { job: 'calc-pow', phase: 'done', pending: 'handover', handover: 'waiting', agents: [] }] }] as any
  const runs: Run[] = []
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ type: 'Text', text: ' ● calc-neg +1 ' })).toBeTruthy()  // its PM works, one subagent runs
    expect(await ui.find({ type: 'Text', text: ' ⇢ calc-pow ' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /your handover choice/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /1 question for you/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: ' · 1 subagent' })).toBeTruthy()  // on its card too
    // no worker or reviewer sessions any more: no node for one
    expect(await ui.find({ key: 'goto-s-calc-neg-rv' })).toBeFalsy()
    const goes = runs.length
    await ui.press({ key: 'goto-job-calc-neg' })
    expect(runs.slice(goes).some(r => r.argv.slice(2).join(' ') === 'attach calc-neg')).toBe(true)
    // a role has no session: its node folds its section
    expect(await ui.find({ key: 'open-job:calc-neg' })).toBeTruthy()
    await ui.press({ key: 'goto-pm-toy' })
    expect(await ui.find({ key: 'open-job:calc-neg' })).toBeFalsy()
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
  expect(runs.slice(goes).some(r => r.argv.slice(2).join(' ') === 'attach calc-round')).toBe(true)  // its job PM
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
  expect(await ui.find({ key: 'open-calc-sub' })).toBeFalsy()
  expect(texts.some((t: string) => /^left /.test(t))).toBe(false)
  expect(texts.includes('Done')).toBe(false)
  await ui.press({ key: 'open-job:calc-sub' })
  texts = await all()
  const opened = at(/^calc-sub$/)
  expect(texts.slice(opened).find((t: string) => t === 'a subtract button')).toBeTruthy()
  expect(texts.slice(opened).find((t: string) => t.startsWith('▸ You said'))).toBe('▸ You said')
  expect(await ui.find({ type: 'Text', text: /^plan › work ›\s+review\s*$/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /small\s+\$0\.40/ })).toBeTruthy()
  expect(await ui.find({ key: 'open-calc-sub' })).toBeTruthy()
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
  expect(await ui.find({ type: 'Text', text: /└ calc-sub waiting \$0\.40 PM● \+2/ })).toBeTruthy()  // its PM, 2 subagents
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

test('a plain session gets its PM\'s news beside the prompt, and a prompt with no news runs no python', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1', OKE_HOME: 'C:/oke' })
  tickRole = null as any
  learnedOut = LEARNED
  let record = '{"pm": "toy"}'
  let seen: string | null = '120\n'
  on('fs.read', (_: any, e: any) => {
    const p = String(e.path)
    if (p.endsWith('sid-1.seen')) return seen === null ? { deny: 'missing' } : { value: seen }
    return p.endsWith('sid-1.json') ? { value: record } : { deny: 'missing' }
  })
  on('fs.stat', (_: any, e: any) => (String(e.path).endsWith('learned.log')
    ? { value: { kind: 'file', size: 120, mtimeMs: 0, isLink: false } } : { deny: 'missing' }))
  const runs: Run[] = []
  contexts = []
  engine(on, runs, [])
  const hooks = () => runs.filter(r => r.argv[2] === 'hook')
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.prompt.submit({ text: 'go' } as any)  // seen is the log's size: nothing new, no python
    expect(hooks().length).toBe(0)
    expect(contexts.at(-1) ?? []).toEqual([])
    seen = '80\n'
    promptHookOut = { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: 'OKe: your PM toy learned this in another session:\n- use pnpm' } }
    await $.prompt.submit({ text: 'go on' } as any)
    expect(hooks().length).toBe(1)
    expect(hooks()[0]!.argv.slice(2)).toEqual(['hook', 'prompt'])
    expect(JSON.parse(String(hooks()[0]!.init?.stdin))).toEqual({ session_id: 'sid-1' })
    expect(contexts.at(-1)).toEqual(['OKe: your PM toy learned this in another session:\n- use pnpm'])
    record = '{"pm": null}'  // unbound: never asked
    await $.prompt.submit({ text: 'and more' } as any)
    expect(hooks().length).toBe(1)
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    promptHookOut = {}
    tickRole = 'pm'
  }
})

test('a notice in a plain session\'s band brings the theme\'s character for that moment', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = null as any
  learnedOut = { ...LEARNED, notice: 'new PM toy: the toy app' }
  sessionRecord = '{"pm": "toy"}'
  sessionFile(on)
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    let ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /new PM toy/ })).toBeTruthy()
    expect(await ui.find({ type: 'Raster' })).toBeTruthy()
    await ui.unmount()
    learnedOut = LEARNED
    await $.turn.complete(TURN as any)
    ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /toy · learned 3 today/ })).toBeTruthy()
    expect(await ui.find({ type: 'Raster' })).toBeFalsy()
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
    agent: name, role: 'pm', status: 'working', pane: null, report: null, board: '', todos: [] }] })
  // e: its PM's background subagent works on it, with no pane of its own; f: nobody works on it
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
  expect(await ui.find({ type: 'Text', text: /├ a work PM●/ })).toBeTruthy()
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

test('the board reads a rule block plainly and counts what waits for the user', () => {
  expect(pendingWords({ pending: 'blocked', oke_rule: true })).toBe('blocked by an OKe rule')

  expect(pendingWords({ pending: 'blocked' })).toBe('PM is blocked')
  expect(pendingWords({ pending: 'plan' })).toBe('your plan approval')
  expect(pendingWords({ pending: 'note' })).toBe('user note')
  expect(todoLine([{ pending: 'report_done', phase: 'working' }, { pending: 'question', phase: 'working' },
    { pending: 'blocked', phase: 'working' }, { pending: 'question', phase: 'done' }]))
    .toBe('2 questions for you')
})

test('the orchestrator is refused OKe\'s state file, nothing else, git included', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: 'C:/work/toy', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  for (const bad of [{ tool: 'Write', file_path: 'C:/oke/state.json' }, { tool: 'Edit', file_path: 'C:\\oke\\state.json' },
    { tool: 'Write', file_path: '/c/oke/state.json.lock' }]) {
    expect([bad, (await call(bad)).deny]).toEqual([bad, expect.stringMatching(/^OKe's state file is OKe's/)])
  }
  for (const ok of [{ tool: 'Write', file_path: 'C:/oke/jobs/j/pm/assignment.md' }, { tool: 'Edit', file_path: 'C:/repo/calc.py' },
    { tool: 'Write', file_path: 'C:/oke/config.json' }, { tool: 'Agent', prompt: 'x' }, { tool: 'Read', file_path: 'C:/oke/state.json' },
    { tool: 'Bash', command: 'rm -rf C:/oke/jobs/x' }, { tool: 'Bash', command: 'python oke.py job answer fix-a' },
    { tool: 'Bash', command: 'git commit -m x' }, { tool: 'Bash', command: 'git -C C:/repo reset --hard' },
    { tool: 'Bash', command: 'git push --force' }]) {
    expect([ok, (await call(ok)).deny]).toEqual([ok, undefined])  // the model judges its git
  }
  tickRole = 'pm'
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
    const r: any = await $.tool.call({ tool: 'Write', file_path: 'C:/oke/state.json', content: 'x' } as any)
    expect(r.deny).toMatch(/^OKe's state file is OKe's/)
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
  // a job PM: its folder is its job's (oke.py's FIRST_PROMPT)
  expect(promptRole('You are OKe PM fix-a, the PM of job fix-a only (role calc). Your oke:pm skill and your role\'s '
    + 'standing assignment are in your system prompt already: do not load the skill. Your job\'s assignment is '
    + 'C:/Users/A B/.oke/jobs/fix-a/pm/assignment.md. End your turn: the orchestrator sends you each step of the job '
    + 'with SendMessage.')).toEqual({ role: 'pm', folder: 'C:/Users/A B/.oke/jobs/fix-a/pm' })
  expect(promptRole('Use the oke:pm skill. Your assignment file is C:/oke/jobs/fix-a/pm/assignment.md.'))
    .toEqual({ role: 'pm', folder: 'C:/oke/jobs/fix-a/pm' })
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


async function okeSession($: any, on: any, as: string, setup?: () => void) {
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
  return { clock, runs, prompts, told }
}

test('a job PM gets no prompt of OKe\'s: its subagents are its own to watch', async ($, on) => {
  const s = await okeSession($, on, 'pm')
  try {
    await $.prompt.submit({ text: 'go' } as any)
    tickNudges = [{ key: 'fix-a:1000:1', text: 'job fix-a: its worker and reviewer did nothing for 10 min' }]
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(60_000)
    expect(s.prompts.filter(p => p.startsWith('✦ OKe'))).toEqual([])
  } finally {
    tickNudges = []
  }
})

const QUIET = { pm: 'calc', key: 'calc:1000:1', text: 'did nothing for 10 min (jobs: add-mod)' }

test('a nudge about a PM goes to the orchestrator after its turn, with the queue', async ($, on) => {
  const s = await okeSession($, on, 'orchestrator')
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    tickNudges = [QUIET]
    await s.clock.advance(10_000)
    expect(s.prompts.some(p => p.includes('PM calc'))).toBe(false)  // its turn still runs
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toBe('✦ OKe ▸ PM calc: did nothing for 10 min (jobs: add-mod)')
    expect(s.told()).toContain("OKe's watch found:\nPM calc: did nothing for 10 min (jobs: add-mod)")
    expect(s.runs.some(r => r.argv[2] === 'pending' && r.argv.includes('--full'))).toBe(true)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(30_000)
    expect(s.prompts.filter(p => p.includes('PM calc')).length).toBe(1)  // told once
  } finally {
    tickNudges = []
    tickRole = 'pm'
  }
})

test('a quiet nudge that no longer holds at the turn end is not told', async ($, on) => {
  const s = await okeSession($, on, 'orchestrator')
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    tickNudges = [QUIET]
    await s.clock.advance(10_000)
    tickNudges = []  // the PM did something meanwhile
    await s.clock.advance(10_000)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.filter(p => p.startsWith('✦ OKe ▸ PM calc'))).toEqual([])
  } finally {
    tickNudges = []
    tickRole = 'pm'
  }
})

test('nudges are told once each; a malformed one is skipped', () => {
  const told = new Set<string>()
  const a = { key: 'fix-a:1000:1', text: 'a' }
  expect(newNudges([a], told).map(x => x.key)).toEqual(['fix-a:1000:1'])
  expect(newNudges([a], told)).toEqual([])
  expect(newNudges([{ ...a, key: 'fix-a:1000:2' }, { key: 1 } as any], told).map(x => x.key)).toEqual(['fix-a:1000:2'])
  expect(nudgeLine({ pm: 'calc', key: 'k', text: 'did nothing' })).toBe('PM calc: did nothing')
  expect(nudgeLine({ key: 'k', text: 'job x' })).toBe('job x')
})

test('a job PM writes its heartbeat on a tool call, its subagents\' too, at most once in 30 s', async ($, on) => {
  const writes: string[] = []
  on('fs.write', (_: any, e: any) => {
    writes.push(String(e.path).replace(/\\/g, '/').replace(/^[A-Za-z]:/, ''))  // C:/oke on Windows, /oke elsewhere
    return { value: undefined }
  })
  on('tool.call', () => ({ result: {} }))
  const s = await okeSession($, on, 'pm')
  await s.clock.advance(10_000)  // its first tick names its folder
  const beats = () => writes.filter(p => p.endsWith('/active'))
  await $.tool.call({ tool: 'Read', file_path: 'C:/x.txt', agentId: 'w1' } as any)  // its worker subagent's call
  expect(beats()).toEqual(['/oke/jobs/j/w1/active'])
  await $.tool.call({ tool: 'Read', file_path: 'C:/y.txt' } as any)
  expect(beats().length).toBe(1)
})

test('a job PM closing after its job was archived makes no job folder again', async ($, on) => {
  const writes: string[] = []
  on('fs.write', (_: any, e: any) => {
    writes.push(String(e.path))
    return { value: undefined }
  })
  on('tool.call', () => ({ result: {} }))
  on('agent.spawn', () => ({ model: 'm', agentId: 'g1' }))
  folderGone = true
  try {
    const s = await okeSession($, on, 'pm')
    await s.clock.advance(10_000)
    await $.tool.call({ tool: 'Read', file_path: 'C:/x.txt' } as any)
    await $.agent.spawn({ prompt: 'look around', subagentType: 'general-purpose' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    expect(writes.filter(p => /jobs[\\/]j[\\/]w1/.test(p))).toEqual([])
  } finally {
    folderGone = false
  }
})

test('an item still pending when the orchestrator ends its turn gets it a prompt, once', async ($, on) => {
  // seen live: the orchestrator asked in chat and ended its turn, no popup
  const s = await okeSession($, on, 'orchestrator')
  await $.prompt.submit({ text: 'add mod' } as any)
  pendingItems = [{ job: 'add-mod', kind: 'report_done', key: 'k1', text: 'still in phase intake' }]
  await $.turn.complete({ ...TURN, reason: 'answer' } as any)
  await s.clock.advance(1)
  expect(s.prompts.at(-1)).toBe('✦ OKe ▸ 1 item still wait for the user')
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

test('a PM and every subagent of it are refused OKe\'s state file; git is never refused', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickJobs = { 'fix-typo': { cwd: 'C:/repo', phase: 'working' } }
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
      { tool: 'Write', file_path: 'C:/oke/wiki/pms/a/memory.md', content: 'x' }, { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/pm/report.md', content: 'x' },
      { tool: 'Bash', command: 'sed -i s/a/b/ C:/repo/a.py' }, { tool: 'Bash', command: 'git reset --hard' },
      { tool: 'Bash', command: 'git push --force origin x', agentId: 'a1' }]) {
      expect([ok, (await call(ok)).deny]).toEqual([ok, undefined])
    }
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

test('python3 before oke.py becomes python where python3 does not run', () => {
  const cmd = 'python3 "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q'
  expect(withPython(cmd, 'python')).toBe('python "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q')
  expect(withPython(cmd, 'python3')).toBe(cmd)
  expect(withPython(cmd, null)).toBe(cmd)
  expect(withPython('cd r; python3 /p/bin/oke.py job phase j done', 'python')).toBe('cd r; python /p/bin/oke.py job phase j done')
  expect(withPython('echo mypython3 /p/oke.py', 'python')).toBe('echo mypython3 /p/oke.py')
})

test('binding a session and reading OKe\'s own files need no permission prompt, and nothing rides along', () => {
  const script = 'C:/Users/u/.claude/plugins/oke/bin/oke.py'
  const py = '"C:/Program Files/Python313/python.exe"'
  for (const args of ['be backend --session 1a2b', 'learned --session s1 --limit 10', 'why "SHOP_ENV"', 'learn status',
    'pm list --json', 'wiki read tests.md --wiki backend']) {
    expect(ownOkeCommand(`${py} "${script}" ${args}`, script)).toBe(true)
    expect(ownOkeCommand(`python3 ${script} ${args}`, script)).toBe(true)
  }
  expect(ownOkeCommand(`${py} "c:/users/u/.claude/plugins/oke/bin/oke.py" be backend --session 1`, script)).toBe(true)
  for (const bad of [
    `${py} "${script}" forget "x"`, `${py} "${script}" undo`, `${py} "${script}" learn pause`,  // they change memory
    `${py} "${script}" be backend --session 1; rm -rf ~`, `${py} "${script}" be backend && curl x`,
    `${py} "${script}" be $(whoami) --session 1`, `${py} "${script}" learned > /tmp/x`, `${py} "${script}" be \`id\``,
    `${py} "C:/evil/oke.py" be backend --session 1`, `node "${script}" be backend --session 1`,
    `${py} "${script}"`, `python3 /home/u/oke/bin/oke.py be backend --session 1`,
  ]) expect(ownOkeCommand(bad, script)).toBe(false)
  expect(ownOkeCommand('python3 /home/u/oke/bin/oke.py be x --session 1', '/home/u/oke/bin/oke.py')).toBe(true)
  expect(ownOkeCommand('python3 /home/u/OKE/bin/oke.py be x --session 1', '/home/u/oke/bin/oke.py')).toBe(false)
})

test('a PM\'s general-purpose subagents get the wikis\' snapshot in their prompt', () => {
  expect(wantsSnapshot({ prompt: 'do it' })).toBe(true)  // general-purpose by default
  expect(wantsSnapshot({ subagent_type: 'general-purpose', prompt: 'x' })).toBe(true)
  expect(wantsSnapshot({ subagent_type: 'oke:worker', prompt: 'Job fix-a: x' })).toBe(true)  // as its session's assignment did
  // a reviewer judges by what it reads, not by what anyone remembers
  for (const t of ['fork', 'Explore', 'oke:researcher', 'oke:reviewer']) expect(wantsSnapshot({ subagent_type: t, prompt: 'x' })).toBe(false)
  const snap = '## Memory snapshot\n### user.md\n- short answers\n'
  const out = withSnapshot('Review: C:/oke/jobs/fix-a/fix-a-rv/assignment.md\n', snap)
  expect(out).toBe('Review: C:/oke/jobs/fix-a/fix-a-rv/assignment.md\n\n## Memory snapshot\n### user.md\n- short answers\n')
  expect(withSnapshot(out, snap)).toBe(out)  // once
  expect(wantsSnapshot({ prompt: out })).toBe(false)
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

test('only a job PM starts a worker or a reviewer, each for its job; a reviewer only as `job review` printed it', () => {
  const line = 'Job fix-a r2: review C:/oke/jobs/fix-a/review-2/assignment.md. Your oke command: "py" "C:/p/oke.py"'
  const info = { 'fix-a': { cwd: 'C:/r', phase: 'reviewing', review_round: 2, reviewer_prompt: line } }
  const rv = (text: string, i: any = info) => spawnDenied('pm', i, 'oke:reviewer', text)
  expect(pmJob(info)).toBe('fix-a')
  expect(pmJob({})).toBeNull()
  expect(spawnDenied('pm', info, 'oke:worker', 'Job fix-a: add the test, then the fix')).toBeNull()
  expect(spawnDenied('pm', info, 'oke:worker', '  Job fix-a: leading blanks are fine')).toBeNull()
  for (const bad of ['Job fix-b: add it', 'add the test', 'job fix-a: lower case', 'Job fix-a r2: review x']) {
    expect([bad, spawnDenied('pm', info, 'oke:worker', bad)]).toEqual([bad, expect.stringContaining('starts with `Job fix-a:`')])
  }
  expect(rv(line)).toBeNull()
  expect(rv(`  ${line}\n`)).toBeNull()  // blanks around it are no steering
  const again = 'OKe: run `job review fix-a` and spawn oke:reviewer with exactly the reviewer_prompt it printed.'
  // the round's own line and nothing else: a word added (steering) is refused, as is another round's line
  for (const bad of [`${line} Check only the tests.`, `Focus on a.py. ${line}`, 'Job fix-a r1: review C:/x.md',
    'Job fix-a r2: review C:/oke/jobs/fix-a/review-2/assignment.md', 'please review fix-a']) {
    expect([bad, rv(bad)]).toEqual([bad, again])
  }
  expect(rv(line, { 'fix-a': { cwd: null, phase: 'working', review_round: null } })).toBe(again)
  expect(rv(line, { 'fix-a': { cwd: null, phase: 'reviewing', review_round: 2, reviewer_prompt: '' } })).toBe(again)
  // no job PM: the orchestrator, a plain session
  for (const who of ['orchestrator', null]) {
    for (const type of ['oke:worker', 'oke:reviewer']) expect(spawnDenied(who, {}, type, 'Job fix-a: x')).toMatch(/only a job's PM/)
  }
  // a PM with no open job, or (an older tick) several
  expect(spawnDenied('pm', {}, 'oke:worker', 'Job fix-a: x')).toMatch(/none open/)
  expect(spawnDenied('pm', { ...info, 'fix-b': { cwd: null, phase: 'working' } }, 'oke:worker', 'Job fix-a: x')).toMatch(/none open/)
  // any other subagent is the PM's own business
  for (const type of ['general-purpose', 'Explore', 'fork', 'oke:researcher']) {
    expect(spawnDenied('pm', info, type, 'look around')).toBeNull()
    expect(spawnDenied('orchestrator', {}, type, 'look around')).toBeNull()
  }
})

test('a job PM\'s Agent calls: a worker gets its role\'s wiki, a reviewer of the round `job review` just opened goes', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'working', review_round: null } }
  snapshotOut = { text: '## Memory snapshot\n### toy\n- run pytest -q' }
  const runs: Run[] = []
  engine(on, runs, [])
  const started: any[] = []
  on('tool.call', (_: any, e: any) => {
    started.push(e)
    return { result: { status: 'async_launched' } }
  })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect((await call({ tool: 'Agent', subagent_type: 'oke:worker', prompt: 'Job calc-sub: add sub' })).deny).toBeUndefined()
    // the role's wiki (the board row that holds its job: toy), not the job PM's own name
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'wiki snapshot --wiki toy')).toBe(true)
    expect(started.at(-1).prompt).toMatch(/^Job calc-sub: add sub\n\n## Memory snapshot/)
    expect((await call({ tool: 'Agent', subagent_type: 'oke:worker', prompt: 'Job calc-add: add' })).deny).toMatch(/Job calc-sub:/)
    // `job review` opened round 1 a moment ago: the 10 s tick has not seen it, the guard asks oke.py again
    const line = 'Job calc-sub r1: review C:/oke/jobs/calc-sub/review-1/assignment.md. Your oke command: py oke.py'
    tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'reviewing', review_round: 1, reviewer_prompt: line } }
    const n = started.length
    expect((await call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: line })).deny).toBeUndefined()
    expect(started.length).toBe(n + 1)
    expect(started.at(-1).prompt).not.toMatch(/Memory snapshot/)  // a reviewer gets no wiki
    expect((await call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Job calc-sub r1: check the tests only' })).deny)
      .toMatch(/job review calc-sub/)
    expect(started.length).toBe(n + 1)
  } finally {
    tickJobs = {}
    snapshotOut = null
  }
})

test('the orchestrator is refused a worker or reviewer subagent', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  on('tool.call', () => ({ result: {} }))
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    for (const subagent_type of ['oke:worker', 'oke:reviewer']) {
      expect(((await $.tool.call({ tool: 'Agent', subagent_type, prompt: 'Job fix-a: x' } as any)) as any).deny).toMatch(/only a job's PM/)
    }
    expect(((await $.tool.call({ tool: 'Agent', subagent_type: 'Explore', prompt: 'x' } as any)) as any).deny).toBeUndefined()
  } finally {
    tickRole = 'pm'
  }
})

test('subagents.json: a row per subagent, ended when it ends, running again when resumed, gone a day after', () => {
  let rows = subagentRows(null, 'a1', 'oke:worker', 1000)
  expect(rows).toEqual([{ id: 'a1', type: 'oke:worker', started: 1000, ended: null }])
  rows = subagentRows(rows, 'a2', 'oke:reviewer', 1010)
  rows = subagentRows(rows, 'a1', undefined, 1100)
  expect(rows.map(r => [r.id, r.ended])).toEqual([['a1', 1100], ['a2', null]])
  expect(subagentRows(rows, 'a1', undefined, 1200)[0]!.ended).toBe(1100)  // its first end stays
  expect(subagentRows(rows, 'a1', 'oke:worker', 1300)[0]).toEqual({ id: 'a1', type: 'oke:worker', started: 1000, ended: null })
  expect(subagentRows(rows, 'zz', undefined, 1100)).toEqual(rows)  // an end of none it knows
  expect(subagentRows(rows, 'a3', 'Explore', 1100 + 86_400).map(r => r.id)).toEqual(['a2', 'a3'])
  expect(subagentRows([{ bad: 1 }, 'x'], 'a1', 'fork', 5)).toEqual([{ id: 'a1', type: 'fork', started: 5, ended: null }])
})

test('a job PM writes each subagent it starts into its subagents.json, and its end; the orchestrator none', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'working', review_round: null } }
  engine(on, [], [])
  let id = 'k1'
  on('agent.spawn', () => ({ model: 'm', agentId: id }))
  const files: Record<string, string> = {}
  const key = (p: string) => String(p).replace(/\\/g, '/').replace(/^[A-Za-z]:/, '')
  on('fs.read', (_: any, e: any) => (key(e.path) in files ? { value: files[key(e.path)]! } : { deny: 'missing' }))
  on('fs.write', (_: any, e: any) => {
    files[key(e.path)] = e.text
    return { value: undefined }
  })
  const rows = () => JSON.parse(files['/oke/jobs/j/w1/subagents.json'] ?? '[]')
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.agent.spawn({ prompt: 'Job calc-sub: add sub', subagentType: 'oke:worker' } as any)
    id = 'k2'
    await $.agent.spawn({ prompt: 'Job calc-sub: add docs', subagentType: 'oke:worker' } as any)
    expect(rows().map((r: any) => [r.id, r.type, typeof r.started, r.ended])).toEqual([
      ['k1', 'oke:worker', 'number', null], ['k2', 'oke:worker', 'number', null]])
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'k1' } as any)
    expect(rows().map((r: any) => [r.id, typeof r.ended])).toEqual([['k1', 'number'], ['k2', 'object']])
    // a follow-up (SendMessage) resumes it: running again
    id = 'k1'
    await $.agent.spawn({ prompt: 'also handle zero', resume: { agentId: 'k1' } } as any)
    expect(rows()[0].ended).toBeNull()
  } finally {
    tickJobs = {}
  }
})

test('the board names a job\'s PM and counts its subagents', () => {
  const pm = { agent: 'fix-a', role: 'pm', status: 'idle' } as any
  expect(nodeName(pm, 'fix-a')).toBe('PM')
  expect(nodeName({ agent: 'fix-a-w1' } as any, 'fix-a')).toBe('w1')
  expect(jobPm({ job: 'fix-a', agents: [pm] } as any)).toBe(pm)
  expect(jobPm({ job: 'fix-a', agents: [] } as any)).toBeNull()
  expect(subagentsLine({ subagents: 1 } as any)).toBe('1 subagent')
  expect(subagentsLine({ subagents: 3 } as any)).toBe('3 subagents')
  expect(subagentsLine({} as any)).toBe('')
})

test('the orchestrator\'s prompt from a nudge carries the queue', async ($, on) => {
  try {
    const s = await okeSession($, on, 'orchestrator')
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    pendingItems = [{ job: 'add-mod', kind: 'question', key: 'k1' }]
    pendingTells = ['SendMessage add-mod: Job add-mod: continue (moved to a job PM)']
    tickNudges = [QUIET]
    await s.clock.advance(20_000)  // the end check's nudge goes in first, then the watch's
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toBe('✦ OKe ▸ PM calc: did nothing for 10 min (jobs: add-mod)')
    const p = s.told()
    expect(p).toContain('PM calc: did nothing')
    expect(p).toContain('"job": "add-mod"')
    // with its place: only the orchestrator takes the lines an OKe update queued (`tells`), shown here
    expect(s.runs.some(r => r.argv.slice(2).join(' ').startsWith('pending --full --pane '))).toBe(true)
    expect(p).toContain('SendMessage add-mod: Job add-mod: continue')
  } finally {
    tickNudges = []
    pendingItems = []
    pendingTells = []
    tickRole = 'pm'
  }
})

test('the mod reads a command\'s last JSON line, or its whole output when that is indented JSON', () => {
  expect(lastJson('note\n{"a": 1}\n')).toEqual({ a: 1 })
  expect(lastJson('{\n  "items": [\n    1\n  ]\n}\n')).toEqual({ items: [1] })
  expect(() => lastJson('no json')).toThrow()
})

test('after an Esc the orchestrator\'s alerts go in once the quiet time passed, a draft or none', async ($, on) => {
  // its alerts waited until the user typed again: inTurn stayed unknown after the Esc
  const s = await okeSession($, on, 'orchestrator')
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    tickNudges = [QUIET]
    await s.clock.advance(30_000)  // listed while the turn runs
    await $.turn.complete({ ...TURN, reason: 'aborted', isAborted: true } as any)
    draft = 'actually, let me'  // the prompt box is not read
    await s.clock.advance(1)
    expect(s.prompts.some(p => p.includes('PM calc'))).toBe(false)  // not right away
    await s.clock.advance(15_000)
    expect(s.prompts.at(-1)).toBe('✦ OKe ▸ PM calc: did nothing for 10 min (jobs: add-mod)')
  } finally {
    draft = ''
    tickNudges = []
    tickRole = 'pm'
  }
})

test('every subagent of a job PM has its turns in its job\'s usage.csv, so `oke cost <job>` counts it, archived too', async ($, on) => {
  // seen live: subagent turns went to the PM's usage.csv with no job, and `oke cost <job>` was always empty
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'fix-typo': { cwd: 'C:/repo/wt', phase: 'working' } }
  engine(on, [], [])
  let next = 'k1'
  on('agent.spawn', () => ({ model: 'm', agentId: next }))
  const files: Record<string, string> = {}
  const key = (p: string) => String(p).replace(/\\/g, '/').replace(/^[A-Za-z]:/, '')  // C:/oke on Windows, /oke elsewhere
  on('fs.read', (_: any, e: any) => (key(e.path) in files ? { value: files[key(e.path)]! } : { deny: 'missing' }))
  on('fs.write', (_: any, e: any) => {
    files[key(e.path)] = e.text
    return { value: undefined }
  })
  const usage = { model: 'claude-sonnet-5-5', input_tokens: 10, output_tokens: 20,
    cache_read_input_tokens: 300, cache_creation_input_tokens: 40 }
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.agent.spawn({ prompt: 'Job fix-typo: what does the API say', subagentType: 'oke:researcher' } as any)
    next = 'p1'
    await $.agent.spawn({ prompt: 'Job fix-typo: look around', fork: true } as any)
    next = 'g1'
    await $.agent.spawn({ prompt: 'read the API docs', subagentType: 'general-purpose' } as any)  // no job named: still its
    await $.turn.complete({ ...TURN, reason: 'answer', usage, agentId: 'k1' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', usage, agentId: 'p1' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', usage, agentId: 'g1' } as any)
    await $.turn.complete({ ...TURN, reason: 'answer', usage } as any)  // the PM's own turn
    // by the path's end: the home is C:/oke, which only Windows reads as a drive path
    const at = (end: string) => files[Object.keys(files).find(p => p.endsWith(end)) ?? '']
    const job = at('/oke/jobs/fix-typo/usage.csv')!.trim().split('\n')
    expect(job[0]).toBe('time,model,input,output,cache_read,cache_write')
    expect(job.length).toBe(4)
    expect(at('/oke/jobs/j/w1/usage.csv')!.trim().split('\n').length).toBe(2)
  } finally {
    tickJobs = {}
  }
})

test('an approval popup goes out as the orchestrator wrote it: no preview', async ($, on) => {
  let asked: any = null
  tickBoard = [{ ...(BOARD as any)[0], jobs: [{ ...(BOARD as any)[0].jobs[0], job: 'add-mod', pending: 'plan' }] }]
  const s = await okeSession($, on, 'orchestrator', () => {
    on('tool.call', (_: any, e: any) => {
      if (e.tool === 'AskUserQuestion') asked = e
      return { result: { stdout: '' } }
    })
  })
  try {
    await $.prompt.submit({ text: 'add mod' } as any)
    await s.clock.advance(10_000)
    await $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: 'C:/r: approve the plan of job add-mod?',
      header: 'Plan', options: [{ label: 'Approve' }, { label: 'Later' }], multiSelect: false }] } as any)
    expect(asked.questions[0].options[0].preview).toBeUndefined()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('a popup the user dismissed is not "no popup asked": no nudge for what it was about', async ($, on) => {
  // seen live: Esc on a popup, then the mod's nudge started one more orchestrator turn
  const s = await okeSession($, on, 'orchestrator', () => on('tool.call', (_: any, e: any) => e.tool === 'AskUserQuestion'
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

// the e2e's real reviewer answer (div-valueerror)
const REVIEW_ANSWER = 'type: done\nseq: 1\n---\nverdict: pass\n## Check command\n`python -m pytest -q`: passed (exit 0).\n'
  + '## Acceptance criteria\n- 1: VERIFIED, div raises.\n## Summary\nas planned\n## Findings\nnone\n## wiki\nnone\n'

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

test('a job card: one line that matters now, your words when open, a go button to its job PM, a neon strip on a dark ground', async ($, on) => {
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
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'attach calc-sub')).toBe(true)  // its job PM, named after it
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


test('the person sees the first line of what the watch found', () => {
  expect(okeLine('PM shop: did nothing for 10 min (jobs: fix-a)\nmore')).toBe('✦ OKe ▸ PM shop: did nothing for 10 min (jobs: fix-a)')
})

test('only the round\'s reviewer gives `job verdict`, only a worker `job worked`, and OKe says which one', () => {
  const verdict = 'python3 "C:/p/oke.py" job verdict fix-a pass --round 1 --text -'
  const worked = '$OKE job worked fix-a --text -'
  expect(reportGuard(verdict, 'oke:reviewer', 'r1')).toEqual({ command: 'python3 "C:/p/oke.py" job verdict --by r1 fix-a pass --round 1 --text -' })
  expect(reportGuard(worked, 'oke:worker', 'w1')).toEqual({ command: '$OKE job worked --by w1 fix-a --text -' })
  expect(reportGuard('& $env:OKE job worked fix-a --text -', 'oke:worker', 'w1')).toEqual({ command: '& $env:OKE job worked --by w1 fix-a --text -' })
  for (const who of [null, 'oke:worker', 'general-purpose', 'fork']) {
    expect(reportGuard(verdict, who, 'x')).toEqual({ deny: expect.stringMatching(/only the round's oke:reviewer subagent runs `job verdict`/) })
  }
  for (const who of [null, 'oke:reviewer', 'Explore']) {
    expect(reportGuard(worked, who, 'x')).toEqual({ deny: expect.stringMatching(/only an oke:worker subagent runs `job worked`/) })
  }
  // hidden words are still the words, for anyone but the one whose report it is
  for (const hidden of ['$OKE "job" ver"dict" fix-a pass', '$OKE job\\ verdict fix-a pass', 'oke.cmd job ver^dict fix-a pass',
    'git log --grep "job verdict"', "python -c \"import subprocess; subprocess.run(['oke.py','job','verdict'])\""]) {
    expect([hidden, reportGuard(hidden, null, undefined)]).toEqual([hidden, { deny: expect.stringContaining('job verdict') }])
  }
  // its own report: plainly, by the oke command, with no --by of its own
  expect(reportGuard('$OKE job verdict fix-a pass --by w9', 'oke:reviewer', 'r1')).toEqual({ deny: expect.stringContaining('no `--by` of your own') })
  expect(reportGuard('$OKE "job" verdict fix-a pass', 'oke:reviewer', 'r1')).toEqual({ deny: expect.stringContaining('plainly') })
  expect(reportGuard('mytool job verdict fix-a pass', 'oke:reviewer', 'r1')).toEqual({ deny: expect.stringContaining('plainly') })
  expect(reportGuard('$OKE job verdict fix-a pass', 'oke:reviewer', undefined)).toEqual({ deny: expect.stringContaining('only the round') })
  expect(reportGuard('$OKE job review fix-a', null, undefined)).toBeNull()
  expect(normCommand('"Job"  Ver\\dict')).toBe('job verdict')
  expect(sendDenied('r1', 'oke:reviewer')).toMatch(/a reviewer is never continued/)
  expect(sendDenied('w1', 'oke:worker')).toBeNull()
  expect(sendDenied('main', null)).toBeNull()
})

test('the oke CLI is oke.py, the OKE variable or the plugin\'s bin folder, never the letters "oke"', () => {
  for (const c of ['python "C:/p/bin/oke.py" status', '$OKE status', '${OKE} status', '& $env:OKE status', '%OKE% status',
    '"C:\\p\\bin\\other" x']) {
    expect([c, runsOke(c, 'C:/p/bin')]).toEqual([c, true])
  }
  for (const c of ['Invoke-WebRequest x', 'echo token', 'ls broken/', '$OKEY x']) expect([c, runsOke(c, 'C:/p/bin')]).toEqual([c, false])
})

test('a job PM runs no inline code or script that gives a verdict or a work report', () => {
  expect(inlineDenied('python -c "print(1)"')).toBeNull()
  expect(inlineDenied('python3 -c "import os; os.system(\'x ver\'+\'dict\')"')).toBeNull()  // hidden on purpose: oke.py's --by check stands
  expect(inlineDenied("python -c \"a='verdict'\"")).toMatch(/inline code/)
  expect(inlineDenied('node -e "run(`worked`)"')).toMatch(/inline code/)
  expect(inlineDenied('pwsh -Command "& $x verdict"')).toMatch(/inline code/)
  expect(inlineDenied('echo verdict')).toBeNull()  // no code: normCommand's own check reads it
  // a report written with a heredoc, then `python3 -c 1` to find python: the report is no code (seen live)
  expect(inlineDenied("cat > report.md <<'EOF'\n## Summary\nround 1: `verdict: pass`.\nEOF\nOKE=x; python3 -c 1 2>/dev/null || OKE=y; eval $OKE job tell j")).toBeNull()
  expect(inlineDenied('python -c "\nimport os\nos.system(\'oke job verdict\')\n"')).toMatch(/inline code/)
  expect(inlineDenied('python3 -c 1; python -c "run(\'verdict\')"')).toMatch(/inline code/)
  expect(inlineDenied('python -c "import s; k=\\"verdict\\"; s.run(k)"')).toMatch(/inline code/)  // escaped quotes
  expect(inlineDenied('C=\'k="verdict"\'; python -c "$C"')).toMatch(/inline code/)  // code in a variable
  expect(scriptPaths('bash ./go.sh && python "C:/p/bin/oke.py" x && .\\run.ps1 -X', 'C:/p/bin')).toEqual(['./go.sh', '.\\run.ps1'])
  expect(scriptPaths('cmd /c fix.bat; python tools/a.py', undefined)).toEqual(['fix.bat', 'tools/a.py'])
  expect(scriptMentions('subprocess.run(["oke", "job", "ver" "dict"])')).toBe(false)
  expect(scriptMentions('args = ["job", "verdict"]')).toBe(true)
  expect(scriptMentions('print("it worked")')).toBe(true)
})

test('a review round\'s files are not a job PM\'s to write', () => {
  expect(reviewFilesDenied('Write', { file_path: 'C:\\oke\\jobs\\fix-a\\fix-a-rv\\assignment-1.md' }, 'C:/oke')).toMatch(/review round's files/)
  expect(reviewFilesDenied('Edit', { file_path: 'c:/OKE/jobs/fix-a/fix-a-rv/report.md' }, 'C:/oke')).toMatch(/review round's files/)
  expect(reviewFilesDenied('Write', { file_path: 'C:/oke/jobs/fix-a/plan.md' }, 'C:/oke')).toBeNull()
  expect(reviewFilesDenied('Write', { file_path: 'C:/oke/jobs/fix-a/fix-a-w/x.md' }, 'C:/oke')).toBeNull()
  expect(reviewFilesDenied('Read', { file_path: 'C:/oke/jobs/fix-a/fix-a-rv/report.md' }, 'C:/oke')).toBeNull()
})

test('a job PM cannot give its own verdict or continue its reviewer; its subagents report for themselves', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'reviewing', review_round: 1, reviewer_prompt: 'Job calc-sub r1: review x' } }
  engine(on, [], [])
  let id = 'w1'
  on('agent.spawn', () => ({ model: 'm', agentId: id }))
  const files: Record<string, string> = {}
  on('fs.read', (_: any, e: any) => (e.path in files ? { value: files[e.path]! } : { deny: 'missing' }))
  on('fs.write', (_: any, e: any) => {
    files[e.path] = e.text
    return { value: undefined }
  })
  const ran: any[] = []
  on('tool.call', (_: any, e: any) => {
    ran.push(e)
    return { result: { stdout: '' } }
  })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.agent.spawn({ prompt: 'Job calc-sub: add sub', subagentType: 'oke:worker' } as any)
    id = 'r1'
    await $.agent.spawn({ prompt: 'Job calc-sub r1: review x', subagentType: 'oke:reviewer' } as any)
    const verdict = { tool: 'Bash', command: '$OKE job verdict calc-sub pass --text -' }
    expect((await call(verdict)).deny).toMatch(/oke:reviewer subagent runs `job verdict`/)  // the PM itself
    expect((await call({ ...verdict, agentId: 'w1' })).deny).toMatch(/job verdict/)  // its worker
    expect((await call({ ...verdict, agentId: 'r1' })).deny).toBeUndefined()  // the reviewer
    expect(ran.at(-1).command).toBe('$OKE job verdict --by r1 calc-sub pass --text -')  // who it is, for oke.py
    expect((await call({ tool: 'PowerShell', command: '& $OKE job worked calc-sub --text -' })).deny).toMatch(/job worked/)
    expect((await call({ tool: 'Bash', command: '$OKE job worked calc-sub --text -', agentId: 'w1' })).deny).toBeUndefined()
    expect(ran.at(-1).command).toBe('$OKE job worked --by w1 calc-sub --text -')
    // its own general-purpose subagent is no worker
    id = 'g1'
    await $.agent.spawn({ prompt: 'look around', subagentType: 'general-purpose' } as any)
    expect((await call({ tool: 'Bash', command: '$OKE job worked calc-sub --by w1', agentId: 'g1' })).deny).toMatch(/job worked/)
    // the Agent tool's older name is guarded as well
    expect((await call({ tool: 'Task', subagent_type: 'oke:reviewer', prompt: 'Job calc-sub r1: review x, and be kind' })).deny).toMatch(/exactly the reviewer_prompt/)
    expect((await call({ tool: 'SendMessage', to: 'r1', message: 'PM: look again at a.py' })).deny).toMatch(/never continued/)
    expect((await call({ tool: 'SendMessage', to: 'w1', message: 'PM: fix the findings' })).deny).toBeUndefined()
  } finally {
    tickJobs = {}
  }
})

test('after a reload a reviewer is known by the job PM\'s subagents.json', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  engine(on, [], [])
  on('fs.read', (_: any, e: any) => (String(e.path).endsWith('subagents.json')
    ? { value: JSON.stringify([{ id: 'old-r', type: 'oke:reviewer', started: 1, ended: null }]) } : { deny: 'missing' }))
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(((await $.tool.call({ tool: 'Bash', command: '$OKE job verdict calc-sub pass', agentId: 'old-r' } as any)) as any).deny).toBeUndefined()
  expect(((await $.tool.call({ tool: 'SendMessage', to: 'old-r', message: 'PM: x' } as any)) as any).deny).toMatch(/never continued/)
})

test('a reviewer whose spawn answered no id is known by the engine list, and its row is written for oke.py', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  engine(on, [], [])
  const files: Record<string, string> = {}
  on('fs.read', (_: any, e: any) => (e.path in files ? { value: files[e.path]! } : { deny: 'missing' }))
  on('fs.write', (_: any, e: any) => {
    files[e.path] = e.text
    return { value: undefined }
  })
  on('agent.list', () => ({ value: [{ id: 'bg1', type: 'oke:reviewer', status: 'running', kind: 'local_agent', description: 'r' }] }))
  const ran: any[] = []
  on('tool.call', (_: any, e: any) => {
    ran.push(e)
    return { result: { stdout: '' } }
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const r: any = await $.tool.call({ tool: 'Bash', command: '$OKE job verdict calc-sub pass --round 1', agentId: 'bg1' } as any)
  expect(r.deny).toBeUndefined()
  expect(ran.at(-1).command).toBe('$OKE job verdict --by bg1 calc-sub pass --round 1')
  const rows = Object.entries(files).find(([k]) => k.endsWith('subagents.json'))
  expect(JSON.parse(rows![1]).map((x: any) => [x.id, x.type, x.ended])).toEqual([['bg1', 'oke:reviewer', null]])
})
