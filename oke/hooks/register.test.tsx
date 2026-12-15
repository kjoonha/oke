import { expect, mock, test } from 'claude-code/testing'
import { THEME_NAMES, crewRows, jobTag, stepCells, stepLabels, reportGuard, normCommand, runsOke, reviewFilesDenied, stateDenied, sendDenied, pmJob, spawnDenied, newNudges, nudgeLine, okeLine, feedbackLine, inkOf, pmInks, statusBits, statusRow, withOkeRow, jobActive, canonPaths, framesOf, lastJson, paletteOf, pendingWords, promptRole, envRole, wantsSnapshot, withPython, withSnapshot, withSubagentSettings, ownOkeCommand, heredocDenied, textDenied } from './register'

type Run = { argv: readonly string[], init?: { env?: Record<string, string>, stdin?: string } }

// a job's step as oke.py's board_tree sends it: its plain step, all its steps and the index of the one it is on
const stepOf = (step: string) =>
  ({ step, steps: ['plan', 'work', 'review', 'handover', 'done'], at: ({ reviewing: 2, working: 1, done: 4 } as Record<string, number>)[step] ?? 0 })

const BOARD = [{
  name: 'toy', key: 'toy', pm: null,
  jobs: [{ job: 'calc-sub', phase: 'reviewing', pending: 'question', size: 'small',
    words: 'add a subtract button to the calculator', summary: 'a subtract button', ...stepOf('reviewing'),
    subagents: 2, agents: [{
    agent: 'calc-sub', role: 'pm', status: 'working', pane: 'w7:p9', report: null,
    board: '## Now\nwriting sub', cost: 0.4, todos: [
      { content: 'write sub', status: 'completed' }, { content: 'test sub', status: 'in_progress' },
      { content: 'docs', status: 'pending' }] }] },
  { job: 'calc-add', phase: 'done', pending: null, ...stepOf('done'), agents: [{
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
let subRows: Record<string, any[]> = {}  // oke job subagent: each job's rows, as OKe keeps them
let backgroundCalls: any[] = []  // oke job background: what each call said (its stdin, or `none`)
let subagentGate: Promise<void> | null = null  // while set, an oke job subagent hangs until it resolves
let noPython3 = false  // python3 does not run here (the Windows Store stub): python does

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
  if (args[0] === 'pending') return { items: pendingItems }
  if (args[0] === 'job' && args[1] === 'subagent') {
    const [job, id] = [args[2]!, args[3]!]
    const rows = subRows[job] ?? (subRows[job] = [])
    const row = rows.find(r => r.id === id)
    const flag = (name: string) => (args.includes(name) ? args[args.indexOf(name) + 1] : undefined)
    if (args.includes('--ended')) {
      if (row && row.ended === null) row.ended = 1
    } else if (row) {
      row.ended = null
      if (flag('--key')) row.key = flag('--key')
    } else {
      rows.push({ id, type: flag('--type'), started: 1, ended: null, ...(flag('--key') ? { key: flag('--key') } : {}) })
    }
    return {}
  }
  if (args[0] === 'job' && args[1] === 'subagents') {
    return { job: args[2], subagents: (subRows[args[2]!] ?? []).map(({ key, ...r }) => r) }
  }
  if (args[0] === 'boundary') return { role: tickRole, answered: answeredNow, next: nextWork, min_percent: 30 }
  return {}
}

// OKe's record of this session (sessions/sid-1.json): what the mod reads to know a plain session is bound
function sessionFile(on: any) {
  on('fs.read', () => (sessionRecord === null ? { deny: 'missing' } : { value: sessionRecord }))
}

/** Files as $.fs keeps them, each with a version: `fs.stat` tells it, and a write with `ifVersion` lands only
 * while the file stands at it (0: only while absent). `key` spells a path as the test reads it. */
function versionedFs(on: any, files: Record<string, string>, key = (p: string) => p) {
  const versions: Record<string, number> = {}
  on('fs.stat', (_: any, e: any) => key(e.path) in files
    ? { value: { kind: 'file', size: files[key(e.path)]!.length, mtimeMs: 0, isLink: false, version: versions[key(e.path)] } }
    : { deny: 'missing' })
  on('fs.read', (_: any, e: any) => (key(e.path) in files ? { value: files[key(e.path)]! } : { deny: 'missing' }))
  on('fs.write', (_: any, e: any) => {
    const k = key(e.path)
    const now = k in files ? versions[k]! : 0
    if (e.ifVersion !== undefined && e.ifVersion !== now) return { value: { isSet: false, version: now } }
    files[k] = e.text
    versions[k] = now + 1
    return { value: e.ifVersion !== undefined ? { isSet: true, version: now + 1 } : undefined }
  })
}

function engine(on: any, runs: Run[], prompts: string[]) {
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv, init: e.init })
    if (noPython3 && e.argv[0] === 'python3') return { value: { exitCode: 9009, stdout: '', stderr: 'Python was not found' } }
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
    if (e.argv[2] === 'job' && e.argv[3] === 'subagent' && subagentGate) {
      const gate = subagentGate
      return gate.then(() => ({ value: { exitCode: 0, stdout: JSON.stringify(answer(e.argv.slice(2))), stderr: '' } }))
    }
    if (e.argv[2] === 'job' && e.argv[3] === 'background') {
      backgroundCalls.push(e.argv.includes('--none') ? 'none' : JSON.parse((e.init as any)?.stdin ?? 'null'))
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

test('Show Status lists a job\'s PM: its state, what it does and how that goes, and its go button', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    for (const surface of ['terminal', 'desktop'] as const) {
      const ui = await $.ui.mount({ ...PANE, surface })
      const all = async () => (await ui.findAll({ type: 'Text' })).map((t: any) => t.text as string)
      expect((await all()).some(t => /^PM\s+● working$/.test(t))).toBe(false)  // its PM shows once the job is open
      expect(await ui.find({ key: 'go-job:calc-sub' })).toBeFalsy()
      await ui.press({ key: 'open-job:calc-sub' })
      const texts = await all()
      expect(texts.some(t => /^PM\s+● working$/.test(t))).toBe(true)
      expect(texts.some(t => /^\s+› test sub$/.test(t))).toBe(true)  // its task in progress
      expect(texts.some(t => /^\s+writing sub$/.test(t))).toBe(true)  // board.md's Now
      expect(texts.some(t => /## Now|docs|write sub/.test(t))).toBe(false)  // no board.md, no whole todo list
      expect(await ui.find({ key: 'go-job:calc-sub' })).toBeTruthy()
      await ui.press({ key: 'open-job:calc-sub' })
      await ui.unmount()
    }
  } finally {
    tickRole = 'pm'
  }
})

test('an open job card says auto or ask, and its button switches it with `job auto`', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const runs: Run[] = []
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ key: 'auto-job:calc-sub' })).toBeFalsy()  // under Show Status
    await ui.press({ key: 'open-job:calc-sub' })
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
  const w = (status: string) => [{ agent: 'j', role: 'pm', status }] as any
  expect(jobActive({ job: 'j', phase: 'working', agents: w('working') } as any)).toBe(true)
  expect(jobActive({ job: 'j', phase: 'working', agents: [], subagents: 1 } as any)).toBe(true)  // its worker subagent
  expect(jobActive({ job: 'j', phase: 'working', agents: [], subagents: 0 } as any)).toBe(false)
  expect(jobActive({ job: 'j', phase: 'planning', agents: [] } as any)).toBe(false)
  expect(jobActive({ job: 'j', phase: 'working', agents: w('idle') } as any)).toBe(false)
  expect(jobActive({ job: 'j', phase: 'working', pending: 'question', agents: w('working') } as any)).toBe(false)
  expect(jobActive({ job: 'j', phase: 'done', agents: w('working') } as any)).toBe(false)
})

test('a role folds to one line and stays folded', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ ...BOARD[0], jobs: [{ ...BOARD[0]!.jobs[0]!, pending: null }, BOARD[0]!.jobs[1]!,
    { job: 'calc-round', phase: 'planning', pending: 'question', ...stepOf('planning'), agents: [] }] }]
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    let ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ key: 'open-job:calc-sub' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: '2 jobs · 1 working' })).toBeTruthy()  // the done one is not counted
    await ui.press({ key: 'fold-toy' })
    expect(await ui.find({ key: 'open-job:calc-sub' })).toBeFalsy()
    expect(await ui.find({ type: 'Text', text: '▸ toy' })).toBeTruthy()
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

test('a done job waiting for its handover stands on handover, and Show Status lists its PM, worker and reviewer', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const now = Date.now() / 1000
  tickBoard = [{ ...BOARD[0], pm: null,
    jobs: [{ job: 'calc-neg', phase: 'working', pending: null, ...stepOf('working'), subagents: 1,
      crew: [{ role: 'worker', running: true, started: now - 9 * 60, ended: null, task: 'add negatives',
        now: 'writing tests for negatives' }],
      agents: [{ agent: 'calc-neg', role: 'pm', status: 'working', pane: 'w7:p2', report: null, board: '', todos: [] }] },
    { job: 'calc-pow', phase: 'done', pending: 'handover', handover: 'waiting', ...stepOf('done'), at: 3, agents: [] }] }] as any
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ type: 'Text', text: '● choose the handover' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: ' · 1 waiting on you' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /^worker/ })).toBeFalsy()  // its crew shows once opened
    await ui.press({ key: 'open-job:calc-neg' })
    const texts = (await ui.findAll({ type: 'Text' })).map(t => t.text)
    // the worker: its state, what it was given and what it does now; the reviewer to come waits
    expect(texts.some(t => /^worker\s+● working · 9m$/.test(t))).toBe(true)
    expect(texts.some(t => /^\s+› add negatives$/.test(t))).toBe(true)
    expect(texts.some(t => /^\s+writing tests for negatives$/.test(t))).toBe(true)
    expect(texts.some(t => /^reviewer\s+○ waiting for worker$/.test(t))).toBe(true)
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
  tickBoard = [{ ...BOARD[0], pm: { agent: 'pm-toy', role: 'pm', status: 'idle', pane: 'w7:p2', report: null, board: '' },
    jobs: [...BOARD[0]!.jobs, { job: 'calc-round', phase: 'planning', pending: null, later: 'plan',
    ...stepOf('planning'), agents: [] }] }] as any
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    const all = async () => (await ui.findAll({ type: 'Text' })).map((t: any) => t.text as string)
    let texts = await all()
    const at = (re: RegExp) => texts.findIndex((t: string) => re.test(t))
    // one line on top: the jobs and what waits on the person; what they put off is not counted there
    expect(texts[0]).toBe('OKe   2 jobs · 1 waiting on you')
    expect(texts.some(t => /later/.test(t))).toBe(false)
    expect(await ui.find({ type: 'Text', text: 'toy' })).toBeTruthy()
    // what waits on the person first: its row's tag says what; a job put off says nothing, its bar shows it
    expect(at(/^calc-sub$/)).toBeLessThan(at(/^calc-round$/))
    expect(await ui.find({ type: 'Text', text: '● answer the PM' })).toBeTruthy()
    // the user's words, summary, size and cost are not on the board
    await ui.press({ key: 'open-job:calc-sub' })
    texts = await all()
    expect(texts.some(t => /Hide Status/.test(t))).toBe(true)
    expect(texts.some(t => /You said|a subtract button|\$0\.40/.test(t))).toBe(false)
    // a done job: one quiet row at the bottom, after every open one
    expect(at(/^✓ calc-add  done$/)).toBeGreaterThan(at(/^calc-round$/))
    expect(await ui.find({ key: 'clear-job:calc-add' })).toBeFalsy()  // its X once OKe archived it
    await ui.unmount()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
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
    expect(await ui.find({ type: 'Text', text: 'toy' })).toBeTruthy()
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

test('a done job stays as one row until the user clears it with its X', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: null, jobs: [
    { job: 'calc-old', phase: 'done', pending: null, archived: true, ...stepOf('done'), summary: 'an old fix',
      agents: [] }] }]
  const runs: Run[] = []
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await ui.find({ type: 'Text', text: '✓ calc-old  done' })).toBeTruthy()
    await ui.press({ key: 'clear-job:calc-old' })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'job dismiss calc-old')).toBe(true)
    expect(await ui.find({ type: 'Text', text: /calc-old/ })).toBeFalsy()
    await ui.unmount()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('an open card folds its job\'s notes, lists them once as oke.py read them, and its PM\'s numbered Now lines', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const pm = { ...BOARD[0]!.jobs[0]!.agents[0]!, board: '## Now\n1. writing sub\n2) its tests\n\n## Decision needed\n- floats or ints?\n' }
  tickBoard = [{ ...BOARD[0], jobs: [{ ...BOARD[0]!.jobs[0]!, pending: null, agents: [pm],
    notes: [['decide', 'floats or ints?', 'pm'], ['check', 'sub of negatives', 'reviewer'], ['decided', 'ints', 'orchestrator']] }] }]
  engine(on, [], [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    await ui.press({ key: 'open-job:calc-sub' })
    expect(await ui.find({ type: 'Text', text: /floats or ints/ })).toBeFalsy()  // folded under one line
    expect(await ui.find({ type: 'Text', text: '▸ notes 3' })).toBeTruthy()
    await ui.press({ key: 'open-notes:calc-sub' })
    const texts = (await ui.findAll({ type: 'Text' })).map(t => t.text)
    expect(texts.filter(t => /decide.*floats or ints\?/.test(t))).toEqual([' ? decide  floats or ints?'])
    expect(texts.some(t => /^ ! check  sub of negatives$/.test(t))).toBe(true)
    expect(texts.some(t => /^ ✓ decided  ints$/.test(t))).toBe(true)
    expect(texts.some(t => /^\s+writing sub$/.test(t))).toBe(true)  // its PM's Now: the first line, unnumbered
    await ui.unmount()
  } finally {
    tickBoard = BOARD
    tickRole = 'pm'
  }
})

test('the card\'s tag says how long the step runs', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  tickBoard = [{ name: 'toy', key: 'toy', pm: null, jobs: [
    { job: 'calc-sub', phase: 'planning', pending: null, ...stepOf('planning'),
      since: Date.now() / 1000 - 12 * 60, agents: [] }] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /^plan · 1[23]m$/ })).toBeTruthy()
  await ui.unmount()
  tickBoard = BOARD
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
  const b = { who: 'OKe', orchestrator: true, ctx: 40, waits: 1, cost: 1.5 }
  expect(statusBits(b, 'emoji').map(x => x.text)).toEqual(['🎼 OKe', '🙋 1', '💬 40%', '💲1.50'])
  expect(statusBits(b, 'nerd').map(x => x.text)).toEqual(['\uf001 OKe', '\uf0f3 1', '\uf075 40%', '\uf155 1.50'])
  expect(statusBits(b, 'plain').map(x => x.text)).toEqual(['♪ OKe', '? 1', 'ctx 40%', '$1.50'])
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

test('a plain session searches its PM\'s wikis with its first prompt once, gets its PM\'s news beside a prompt, and a later prompt with no news runs no python', async ($, on) => {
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
    await $.prompt.submit({ text: 'go' } as any)  // the first prompt: one search of the PM's wikis
    expect(hooks().map(h => h.argv.slice(2))).toEqual([['hook', 'first-prompt']])
    expect(JSON.parse(String(hooks()[0]!.init?.stdin))).toEqual({ session_id: 'sid-1', prompt: 'go' })
    expect(contexts.at(-1) ?? []).toEqual([])
    await $.prompt.submit({ text: 'again' } as any)  // seen is the log's size: nothing new, no python
    expect(hooks().length).toBe(1)
    seen = '80\n'
    promptHookOut = { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: 'OKe: your PM toy learned this in another session:\n- use pnpm' } }
    await $.prompt.submit({ text: 'go on' } as any)
    expect(hooks().length).toBe(2)
    expect(hooks()[1]!.argv.slice(2)).toEqual(['hook', 'prompt'])
    expect(JSON.parse(String(hooks()[1]!.init?.stdin))).toEqual({ session_id: 'sid-1' })
    expect(contexts.at(-1)).toEqual(['OKe: your PM toy learned this in another session:\n- use pnpm'])
    record = '{"pm": null}'  // unbound: never asked
    await $.prompt.submit({ text: 'and more' } as any)
    expect(hooks().length).toBe(2)
  } finally {
    learnedOut = { pm: null, today: 0, lines: [] }
    promptHookOut = {}
    tickRole = 'pm'
  }
})

test('a session that binds itself in its first turn searches its PM\'s wikis with the first prompt after', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1', OKE_HOME: 'C:/oke' })
  tickRole = null as any
  let record = '{"pm": null}'
  on('fs.read', (_: any, e: any) => (String(e.path).endsWith('sid-1.json') ? { value: record } : { deny: 'missing' }))
  on('fs.stat', () => ({ deny: 'missing' }))
  const runs: Run[] = []
  contexts = []
  engine(on, runs, [])
  const asked = () => runs.filter(r => r.argv[2] === 'hook' && r.argv[3] === 'first-prompt')
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.prompt.submit({ text: 'fix the login bug' } as any)  // unbound: the turn runs `oke be backend`
    expect(asked().length).toBe(0)
    record = '{"pm": "backend"}'
    await $.prompt.submit({ text: 'and the session timeout' } as any)
    expect(asked().length).toBe(1)
    expect(JSON.parse(String(asked()[0]!.init?.stdin))).toEqual({ session_id: 'sid-1', prompt: 'and the session timeout' })
    await $.prompt.submit({ text: 'thanks' } as any)
    expect(asked().length).toBe(1)  // once
  } finally {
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
  const job = (name: string) => ({ job: name, phase: 'working', pending: null, ...stepOf('working'), agents: [{
    agent: name, role: 'pm', status: 'working', pane: null, report: null, board: '', todos: [] }] })
  // e: its PM's background subagent works on it, with no pane of its own; f: nobody works on it; g: it waits on the user
  // (as the status line counts: no one works on it now)
  const quiet = (name: string, subagents: number) => ({ ...job(name), agents: [], subagents })
  tickBoard = [{ name: 'toy', key: 'toy',
    jobs: [{ ...job('g'), pending: 'question' }, ...['a', 'b', 'c', 'd'].map(job), quiet('e', 1), quiet('f', 0)] }]
  engine(on, [], [])

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount(BAND)
  expect(await ui.find({ type: 'Text', text: '▸ 7 jobs · 5 working' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /├ a work/ })).toBeFalsy()
  expect(await ui.find({ type: 'Text', text: /^toy$/ })).toBeTruthy()  // the repo row stays
  await ui.press({ key: 'jobs' })
  expect(await ui.find({ type: 'Text', text: /├ a working PM●/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /├ d working/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /└ f working/ })).toBeTruthy()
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

test('subagents ending their turns at once each keep their usage line', async ($, on) => {
  // a plain read, then write, let the second writer overwrite the first one's line
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  const files: Record<string, string> = {}
  versionedFs(on, files)
  const usage = { model: 'm', input_tokens: 1, output_tokens: 2, cache_read_input_tokens: 3, cache_creation_input_tokens: 4 }
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await Promise.all(['a1', 'a2', 'a3'].map(agentId => $.turn.complete({ ...TURN, reason: 'answer', usage, agentId } as any)))
  const csv = files[Object.keys(files).find(p => p.endsWith('usage.csv'))!]!
  expect(csv.trim().split('\n').length).toBe(4)
})

test('each turn, a subagent turn too, adds a line to the agent usage.csv', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  const files: Record<string, string> = {}
  versionedFs(on, files)
  const usage = { model: 'claude-sonnet-5-5', input_tokens: 10, output_tokens: 20,
    cache_read_input_tokens: 300, cache_creation_input_tokens: 40 }

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete({ ...TURN, reason: 'answer', usage } as any)
  await $.turn.complete({ ...TURN, reason: 'answer', usage, agentId: 'a1' } as any)
  const csv = files[Object.keys(files).find(p => p.endsWith('usage.csv'))!]
  const lines = csv!.trim().split('\n')
  expect(lines[0]).toBe('time,model,input,output,cache_read,cache_write')
  expect(lines.length).toBe(3)
  expect(lines[2]).toMatch(/,claude-sonnet-5-5,10,20,300,40$/)
})

test('the orchestrator board leaves out its own todo list: its chat shows it', async ($, on) => {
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
  expect(await ui.find({ type: 'Text', text: /OKe todo/ })).toBeFalsy()
  expect(await ui.find({ type: 'Text', text: /relay plan/ })).toBeFalsy()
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

test('the board reads a rule block plainly', () => {
  expect(pendingWords({ pending: 'blocked', oke_rule: true })).toBe('blocked by an OKe rule')
  expect(pendingWords({ pending: 'blocked' })).toBe('PM is blocked')
  expect(pendingWords({ pending: 'plan' })).toBe('your plan approval')
  expect(pendingWords({ pending: 'note' })).toBe('user note')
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

test('a team session is refused an unquoted heredoc with code in its text, not a quoted one', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p1' })
  tickRole = 'orchestrator'
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: 'C:/work/toy', surface: 'terminal', isInteractive: true })
  const call = (e: any) => $.tool.call(e as any) as Promise<any>
  try {
    const bad = { tool: 'Bash', command: '$OKE job note fix-a --stdin <<EOF\nThey said: use `uv`.\nEOF' }
    expect((await call(bad)).deny).toContain("<<'EOF'")
    expect((await call({ ...bad, command: bad.command.replace('<<EOF', "<<'EOF'") })).deny).toBeUndefined()
    expect((await call({ tool: 'PowerShell', command: bad.command })).deny).toBeUndefined()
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
  // a job PM's settings name it from its start (team.agent_env)
  expect(envRole('pm', 'C:\\Users\\A B\\.oke\\jobs\\j\\pm')).toEqual({ role: 'pm', folder: 'C:/Users/A B/.oke/jobs/j/pm' })
  expect(envRole(undefined, '/h/jobs/j/pm')).toBeNull()
  expect(envRole('pm', undefined)).toBeNull()
  expect(envRole('orchestrator', '/h')).toBeNull()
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
  const plan = (b: any) => [{ ...b[0], jobs: [b[0].jobs[0], { ...b[0].jobs[1], phase: 'working', ...stepOf('working'), pending: 'failed' }] }]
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
    for (const role of ['orchestrator', 'pm']) {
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
    expect(seen.size).toBe(2)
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

test('python3 before oke.py becomes python where python3 does not run', () => {
  const cmd = 'python3 "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q'
  expect(withPython(cmd, 'python')).toBe('python "C:/p/oke/bin/oke.py" status --claim && python3 -m pytest -q')
  expect(withPython(cmd, 'python3')).toBe(cmd)
  expect(withPython(cmd, null)).toBe(cmd)
  expect(withPython('cd r; python3 /p/bin/oke.py job phase j done', 'python')).toBe('cd r; python /p/bin/oke.py job phase j done')
  expect(withPython('echo mypython3 /p/oke.py', 'python')).toBe('echo mypython3 /p/oke.py')
  expect(withPython('O="python3 C:/p/oke/bin/oke.py"; $O pm add shop', 'python')).toBe('O="python C:/p/oke/bin/oke.py"; $O pm add shop')
  expect(withPython("OKE='python3 \"${R}/bin/oke.py\"'", 'python')).toBe("OKE='python \"${R}/bin/oke.py\"'")
})

test('every shell tool runs oke.py with the python that runs here', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  noPython3 = true
  engine(on, [], [])
  const ran: any[] = []
  on('tool.call', (_: any, e: any) => {
    ran.push(e)
    return { result: { stdout: '' } }
  })
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    for (const tool of ['Bash', 'PowerShell', 'Monitor']) {
      await $.tool.call({ tool, command: 'python3 C:/p/oke/bin/oke.py pm list' } as any)
      expect([tool, ran.at(-1).command]).toEqual([tool, 'python C:/p/oke/bin/oke.py pm list'])
    }
  } finally {
    noPython3 = false
  }
})

test('binding a session and reading OKe\'s own files need no permission prompt, and nothing rides along', () => {
  const script = 'C:/Users/u/.claude/plugins/oke/bin/oke.py'
  const py = '"C:/Program Files/Python313/python.exe"'
  for (const args of ['be backend --session 1a2b', 'learned --session s1 --limit 10', 'why "SHOP_ENV"', 'learn status',
    'recall "deploy order" --pm backend', 'rules', 'rules --pm backend', 'rules list --pm backend',
    'pm list --json', 'wiki read tests.md --wiki backend']) {
    expect(ownOkeCommand(`${py} "${script}" ${args}`, script)).toBe(true)
    expect(ownOkeCommand(`python3 ${script} ${args}`, script)).toBe(true)
  }
  expect(ownOkeCommand(`${py} "c:/users/u/.claude/plugins/oke/bin/oke.py" be backend --session 1`, script)).toBe(true)
  for (const bad of [
    `${py} "${script}" forget "x"`, `${py} "${script}" undo`, `${py} "${script}" learn pause`,  // they change memory
    `${py} "${script}" rules add "x"`, `${py} "${script}" rules remove x --pm backend`, `${py} "${script}" rules --pm shared add "x"`, `${py} "${script}" rules --pm backend remove x`,
    `${py} "${script}" be backend --session 1; rm -rf ~`, `${py} "${script}" be backend && curl x`,
    `${py} "${script}" be $(whoami) --session 1`, `${py} "${script}" learned > /tmp/x`, `${py} "${script}" be \`id\``,
    `${py} "C:/evil/oke.py" be backend --session 1`, `node "${script}" be backend --session 1`,
    `${py} "${script}"`, `python3 /home/u/oke/bin/oke.py be backend --session 1`,
  ]) expect(ownOkeCommand(bad, script)).toBe(false)
  // the launcher /oke:hire and /oke:memory use: `sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" ...`
  const launcher = 'C:/Users/u/.claude/plugins/oke/bin/oke'
  for (const ok of [`sh "${launcher}" be backend --session 1a2b`, `sh ${launcher} pm list --json`, `bash "${launcher}" rules`])
    expect([ok, ownOkeCommand(ok, script)]).toEqual([ok, true])
  for (const bad of [`sh "${launcher}" forget "x"`, `sh "C:/evil/bin/oke" be backend --session 1`,
    `sh "${launcher}" be backend --session 1; rm -rf ~`, `node "${launcher}" be backend --session 1`, `python3 "${launcher}" rules`])
    expect([bad, ownOkeCommand(bad, script)]).toEqual([bad, false])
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
  expect(spawnDenied('pm', { ...info, 'fix-b': { phase: 'working' } }, 'oke:worker', 'Job fix-a: x')).toMatch(/none open/)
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

test('a job PM reports each subagent it starts to OKe, and its end', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'working', review_round: null } }
  engine(on, [], [])
  let id = 'k1'
  on('agent.spawn', () => ({ model: 'm', agentId: id }))
  on('agent.report', (_: any, e: any) => ({ text: e.text }))
  subRows = {}
  const rows = () => subRows['calc-sub'] ?? []
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.agent.spawn({ prompt: 'Job calc-sub: add sub', subagentType: 'oke:worker' } as any)
    id = 'k2'
    await $.agent.spawn({ prompt: 'Job calc-sub: add docs', subagentType: 'oke:worker' } as any)
    expect(rows().map((r: any) => [r.id, r.type, typeof r.started, r.ended])).toEqual([
      ['k1', 'oke:worker', 'number', null], ['k2', 'oke:worker', 'number', null]])
    await $.turn.complete({ ...TURN, reason: 'answer', agentId: 'k1' } as any)  // a turn's end is not the run's
    expect(rows().map((r: any) => [r.id, typeof r.ended])).toEqual([['k1', 'object'], ['k2', 'object']])
    await ($ as any).agent.report({ agentId: 'k1', status: 'completed', text: 'done' })
    expect(rows().map((r: any) => [r.id, typeof r.ended])).toEqual([['k1', 'number'], ['k2', 'object']])
    // a follow-up (SendMessage) resumes it: running again
    id = 'k1'
    await $.agent.spawn({ prompt: 'also handle zero', resume: { agentId: 'k1' } } as any)
    expect(rows()[0].ended).toBeNull()
  } finally {
    tickJobs = {}
  }
})

test('a job PM tells OKe the background work its turn ended with, and none when a turn starts', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'working', review_round: null } }
  engine(on, [], [])
  // what the engine does after the mod's hooks: nothing to answer
  on('classic.Stop', () => ({}))
  on('classic.UserPromptSubmit', () => ({}))
  on('tool.call', () => ({ result: { stdout: '' } }))
  backgroundCalls = []
  const settle = async () => {
    for (let i = 0; i < 20; i++) await Promise.resolve()
    await new Promise(r => setTimeout(r, 0))
  }
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await ($ as any).classic.Stop({ hook_event_name: 'Stop', background_tasks: [{ type: 'shell', description: 'pytest' }] })
    await settle()
    expect(backgroundCalls).toEqual([{ tasks: [{ type: 'shell', description: 'pytest' }], crons: 0 }])
    await ($ as any).classic.UserPromptSubmit({ hook_event_name: 'UserPromptSubmit', prompt: 'x' })
    await ($ as any).classic.UserPromptSubmit({ hook_event_name: 'UserPromptSubmit', prompt: 'y' })
    await settle()
    expect(backgroundCalls.slice(1)).toEqual(['none', 'none'])  // each turn says so: OKe skips what changes nothing
    // a command that only names them is no run of OKe
    expect(((await $.tool.call({ tool: 'Bash', command: 'grep -n "job subagent" oke/bin/team.py' } as any)) as any).deny).toBeUndefined()
  } finally {
    tickJobs = {}
  }
})

test('a job\'s bar shares one width among its steps, and its tag and crew read as the user would', () => {
  const job = (over: any) => ({ job: 'j', phase: 'working', pending: null, agents: [], ...stepOf('working'), ...over }) as any
  // five steps or three, the bar is as wide
  const five = stepCells(job({}), false, 50)
  const three = stepCells(job({ steps: ['plan', 'answer', 'done'], at: 1 }), false, 50)
  expect(five.map(c => c.bar).join('').length).toBe(50)
  expect(three.map(c => c.bar).join('').length).toBe(48)
  expect(five.map(c => c.name.trim())).toEqual(['plan', 'work', 'review', 'handover', 'done'])
  expect(five[1]!.bold).toBe(true)
  // each name centred over its bar (nine columns, then a gap): odd room leaves the extra column on the right
  expect(five.map(c => c.name)).toEqual(['  plan    ', '  work    ', ' review   ', 'handover  ', '  done    '])
  // every name when each fits its cell, else only the one it is on
  expect(stepLabels(five, 1).map(l => l.text).join('')).toBe(five.map(c => c.name).join(''))
  const tight = stepCells(job({}), false, 20)
  expect(stepLabels(tight, 1).map(l => l.text)).toEqual(['    ', 'work'])
  // each step a short bar with soft ends
  expect(five[0]!.bar).toBe('╺━━━━━━━╸ ')
  // put off: the step it stands on keeps its yellow name over a dull bar
  const off = stepCells(job({ phase: 'planning', at: 0, later: 'plan' }), false, 40)[0]!
  expect(off.barColor).not.toBe(off.color)
  expect(jobTag(job({ pending: 'question' }), true, false)).toEqual(['● answer the PM', expect.any(String)])
  expect(jobTag(job({ pending: 'plan' }), true, false)[0]).toBe('● approve the plan')
  expect(jobTag(job({ later: 'handover', phase: 'done' }), false, false)[0]).toBe('')
  expect(jobTag(job({}), false, true)[0]).toBe('✗ stuck')
  expect(jobTag(job({ phase: 'done' }), false, false)[0]).toBe('✓ done')
  expect(crewRows(job({ crew: [{ role: 'worker', running: false }, { role: 'worker', running: true },
    { role: 'reviewer', running: true }] })).map(r => `${r[0]} ${r[1]} ${r[2]}`))
    .toEqual(['worker ✓ done', 'worker 2 ● working', 'reviewer ● reviewing'])
  // no reviewer for a small job's bar: none waits
  expect(crewRows(job({ steps: ['plan', 'work', 'handover', 'done'], crew: [{ role: 'worker', running: true }] })).length).toBe(1)
})

test('the orchestrator\'s prompt from a nudge carries the queue', async ($, on) => {
  try {
    const s = await okeSession($, on, 'orchestrator')
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    pendingItems = [{ job: 'add-mod', kind: 'question', key: 'k1' }]
    tickNudges = [QUIET]
    await s.clock.advance(20_000)  // the end check's nudge goes in first, then the watch's
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toBe('✦ OKe ▸ PM calc: did nothing for 10 min (jobs: add-mod)')
    const p = s.told()
    expect(p).toContain('PM calc: did nothing')
    expect(p).toContain('"job": "add-mod"')
    expect(s.runs.some(r => r.argv.slice(2).join(' ').startsWith('pending --full --pane '))).toBe(true)
  } finally {
    tickNudges = []
    pendingItems = []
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
  versionedFs(on, files, key)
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
  const team = statusBits({ who: 'OKe', orchestrator: true, ctx: 90, waits: 1, working: 2 })
  expect(team.map(b => b.text)).toEqual(['🎼 OKe', '🙋 1', '💬 90%', '🏃 2'])
  expect(team[2]!.color).not.toBe(statusBits({ who: 'x', ctx: 10 })[1]!.color)  // nearly full: another color
  expect(withOkeRow('their line', 'OKE', 3)).toBe('their line\nOKE')
  expect(withOkeRow('a\nb\nc\n', 'OKE', 3)).toBe('a\nb\nc  OKE')  // no row to spare: after the last
  expect(withOkeRow(null, 'OKE', 1)).toBe('OKE')
})

const STATUS_LINE = {
  plugin: 'oke', component: 'StatusLine', requestId: 'status', surface: 'terminal',
  props: { text: 'their line', isManaged: false, isWorking: false, maxRows: 3, columns: 80 },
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
      expect(plainText(drawn)).toBe(on_ ? 'their line\n👤 toy  💬 34%  🧠 50%  ✨ 3' : 'their line')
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

test('a job card: Show Status with no frame, a go button to its job PM, on the board\'s own dark ground', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w7:p1' })
  tickRole = 'orchestrator'
  const runs: Run[] = []
  engine(on, runs, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(lastOpen?.backgroundColor).toBe('#15141b')
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    const all = async () => (await ui.findAll({ type: 'Text' })).map((t: any) => t.text as string)
    expect((await all()).some(t => t === '▸ Show Status')).toBe(true)
    expect((await all()).some(t => /[╭╰│]/.test(t))).toBe(false)  // no frame around it
    await ui.press({ key: 'open-job:calc-sub' })
    expect((await all()).some(t => t === '▾ Hide Status')).toBe(true)
    await ui.press({ key: 'go-job:calc-sub' })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'attach calc-sub')).toBe(true)  // its job PM, named after it
    await ui.unmount()
  } finally {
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
})

test('an OKe subagent is told how to log a problem with OKe itself', () => {
  const line = feedbackLine('"py" "C:/oke/bin/oke.py"')
  expect(line.startsWith('## OKe feedback\nIf OKe itself')).toBe(true)
  expect(line).toContain("`\"py\" \"C:/oke/bin/oke.py\" feedback --from <your role> --job <job> '<what happened>'`")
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
  // with the subagent's key: `--by <id>:<key>`, which oke.py checks against the key's hash
  expect(reportGuard(worked, 'oke:worker', 'w1', undefined, 'k-1')).toEqual({ command: '$OKE job worked --by w1:k-1 fix-a --text -' })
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

test('the oke CLI is oke.py, the launcher, the OKE variable or the plugin\'s bin folder, never the letters "oke"', () => {
  for (const c of ['sh "C:/q/bin/oke" job verdict a pass', 'sh /q/bin/oke status',
    'cd "$CLAUDE_PLUGIN_ROOT/bin" && sh oke job subagent a b', './oke job worked a', 'oke status', 'sh "oke" job x']) {
    expect([c, runsOke(c)]).toEqual([c, true])
  }
  for (const c of ['sh /q/bin/okey x', 'cat /q/bin/oke-notes.txt', 'cat oke.txt', 'ls oke/', 'git log -- oke']) {
    expect([c, runsOke(c)]).toEqual([c, false])
  }
  // the launcher by its bare name forges no subagent row either
  expect(reportGuard('cd "$CLAUDE_PLUGIN_ROOT/bin" && sh oke job subagent calc-sub w1 --type oke:worker', null, undefined))
    .toEqual({ deny: expect.stringMatching(/never yours to run/) })
  for (const c of ['python "C:/p/bin/oke.py" status', '$OKE status', '${OKE} status', '& $env:OKE status', '%OKE% status',
    '"C:\\p\\bin\\other" x']) {
    expect([c, runsOke(c, 'C:/p/bin')]).toEqual([c, true])
  }
  for (const c of ['Invoke-WebRequest x', 'echo token', 'ls broken/', '$OKEY x']) expect([c, runsOke(c, 'C:/p/bin')]).toEqual([c, false])
})

test('a review round\'s files are not a job PM\'s to write', () => {
  expect(reviewFilesDenied('Write', { file_path: 'C:\\oke\\jobs\\fix-a\\pm\\board.md' }, 'C:/oke')).toBeNull()
  expect(reviewFilesDenied('Write', { file_path: 'C:\\oke\\jobs\\fix-a\\fix-a-rv\\assignment-1.md' }, 'C:/oke')).toMatch(/review round's files/)
  expect(reviewFilesDenied('Edit', { file_path: 'c:/OKE/jobs/fix-a/fix-a-rv/report.md' }, 'C:/oke')).toMatch(/review round's files/)
  expect(reviewFilesDenied('Write', { file_path: 'C:/oke/jobs/fix-a/plan.md' }, 'C:/oke')).toBeNull()
  expect(reviewFilesDenied('Write', { file_path: 'C:/oke/jobs/fix-a/fix-a-w/x.md' }, 'C:/oke')).toBeNull()
  expect(reviewFilesDenied('Read', { file_path: 'C:/oke/jobs/fix-a/fix-a-rv/report.md' }, 'C:/oke')).toBeNull()
})

test('OKe\'s state file and its lock are OKe\'s, to every file tool', () => {
  for (const tool of ['Edit', 'Write', 'MultiEdit', 'NotebookEdit']) {
    expect(stateDenied(tool, { file_path: 'C:\\oke\\state.json' }, 'C:/oke/')).toMatch(/state file/)
  }
  expect(stateDenied('Write', { file_path: 'c:/OKE/state.json.lock' }, 'C:/oke')).toMatch(/state file/)
  expect(stateDenied('NotebookEdit', { notebook_path: '/c/oke/state.json' }, 'C:/oke')).toMatch(/state file/)
  expect(stateDenied('Write', { file_path: '/home/u/.oke/state.json' }, '/home/u/.oke')).toMatch(/state file/)
  // case counts off Windows
  expect(stateDenied('Write', { file_path: '/home/u/.OKE/state.json' }, '/home/u/.oke')).toBeNull()
  expect(stateDenied('Write', { file_path: 'C:/oke/jobs/j/state.json' }, 'C:/oke')).toBeNull()
  expect(stateDenied('Read', { file_path: 'C:/oke/state.json' }, 'C:/oke')).toBeNull()
  expect(stateDenied('Write', { file_path: 'C:/oke/state.json' }, null)).toBeNull()
  expect(reviewFilesDenied('MultiEdit', { file_path: 'C:/oke/jobs/fix-a/fix-a-rv/report.md' }, 'C:/oke')).toMatch(/review round's files/)
})

test('a job PM cannot give its own verdict or continue its reviewer; its subagents report for themselves', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'reviewing', review_round: 1, reviewer_prompt: 'Job calc-sub r1: review x' } }
  engine(on, [], [])
  let id = 'w1'
  on('agent.spawn', () => ({ model: 'm', agentId: id }))
  subRows = {}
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
    // who it is, for oke.py: its id and its key, whose sha256 alone its row in OKe holds
    const signed = /^\$OKE job verdict --by r1:([0-9a-f-]{36}) calc-sub pass --text -$/.exec(ran.at(-1).command)
    expect(signed).not.toBeNull()
    const rows = subRows['calc-sub']!
    const row = rows.find((r: any) => r.id === 'r1')
    const hex = [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(signed![1]!)))]
      .map(b => b.toString(16).padStart(2, '0')).join('')
    expect(row.key).toBe(hex)
    expect(JSON.stringify(rows)).not.toContain(signed![1]!)  // the key itself never reaches OKe's record
    // the mod's reports to OKe are no session's to run
    expect((await call({ tool: 'Bash', command: '$OKE job subagent calc-sub x1 --type oke:reviewer --key 00' })).deny).toMatch(/mod's reports/)
    expect((await call({ tool: 'Bash', command: '$OKE job background calc-sub --none', agentId: 'w1' })).deny).toMatch(/mod's reports/)
    expect((await call({ tool: 'PowerShell', command: '& $OKE job worked calc-sub --text -' })).deny).toMatch(/job worked/)
    expect((await call({ tool: 'Bash', command: '$OKE job worked calc-sub --text -', agentId: 'w1' })).deny).toBeUndefined()
    expect(ran.at(-1).command).toMatch(/^\$OKE job worked --by w1:[0-9a-f-]{36} calc-sub --text -$/)
    // its own general-purpose subagent is no worker
    id = 'g1'
    await $.agent.spawn({ prompt: 'look around', subagentType: 'general-purpose' } as any)
    expect((await call({ tool: 'Bash', command: '$OKE job worked calc-sub --by w1', agentId: 'g1' })).deny).toMatch(/job worked/)
    // a reviewer started with anything but its prompt
    expect((await call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Job calc-sub r1: review x, and be kind' })).deny).toMatch(/exactly the reviewer_prompt/)
    expect((await call({ tool: 'SendMessage', to: 'r1', message: 'PM: look again at a.py' })).deny).toMatch(/never continued/)
    expect((await call({ tool: 'SendMessage', to: 'w1', message: 'PM: fix the findings' })).deny).toBeUndefined()
  } finally {
    tickJobs = {}
  }
})

test('after a reload a reviewer is known by its job\'s rows in OKe', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickFolder = '/oke/jobs/calc-sub/pm'
  engine(on, [], [])
  subRows = { 'calc-sub': [{ id: 'old-r', type: 'oke:reviewer', started: 1, ended: null }] }
  on('fs.read', () => ({ deny: 'missing' }))
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(((await $.tool.call({ tool: 'Bash', command: '$OKE job verdict calc-sub pass', agentId: 'old-r' } as any)) as any).deny).toBeUndefined()
  expect(((await $.tool.call({ tool: 'SendMessage', to: 'old-r', message: 'PM: x' } as any)) as any).deny).toMatch(/never continued/)
  tickFolder = '/oke/jobs/j/w1'
})

test('after a reload a resumed worker keeps its type: it gets a key, with OKe and the engine list silent', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'working', review_round: null } }
  engine(on, [], [])
  subRows = {}  // OKe knows no row of it (gone a day after it ended)
  on('agent.spawn', () => ({ model: 'm', agentId: 'w-old' }))
  // what the session stored before the reload, as its first read finds it (a write lands in the kit's own store)
  let stored = true
  on('state.get', (_: any, e: any, next: any) => {
    if (e.key !== 'subtypes' || !stored) return next(e)
    stored = false
    return { value: { value: { shape: 'subtypes-1', value: { 'w-old': 'oke:worker' } }, version: 1 } }
  })
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.agent.spawn({ prompt: 'also handle zero', resume: { agentId: 'w-old' } } as any)
    const row = subRows['calc-sub']!.find(r => r.id === 'w-old')
    expect([row.type, typeof row.key]).toEqual(['oke:worker', 'string'])
  } finally {
    tickJobs = {}
  }
})

test('a signed report waits for its subagent\'s row to reach OKe', async ($, on) => {
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  tickRole = 'pm'
  tickJobs = { 'calc-sub': { cwd: 'C:/r', phase: 'working', review_round: null } }
  engine(on, [], [])
  subRows = {}
  on('agent.spawn', () => ({ model: 'm', agentId: 'w1' }))
  const ran: any[] = []
  on('tool.call', (_: any, e: any) => {
    ran.push(e)
    return { result: { stdout: '' } }
  })
  let open = () => {}
  subagentGate = new Promise<void>(r => (open = r))
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    void $.agent.spawn({ prompt: 'Job calc-sub: add sub', subagentType: 'oke:worker' } as any)
    // the worker's first command comes after its spawn returned (a model call later), its row still on the way
    for (let i = 0; i < 5; i++) await new Promise(r => setTimeout(r, 0))
    const report = $.tool.call({ tool: 'Bash', command: '$OKE job worked calc-sub --text -', agentId: 'w1' } as any)
    for (let i = 0; i < 20; i++) await Promise.resolve()
    await new Promise(r => setTimeout(r, 0))
    expect(ran.length).toBe(0)  // held while its row is on the way
    open()
    const got: any = await report
    expect(got.deny).toBeUndefined()
    expect(subRows['calc-sub']!.map(r => r.id)).toEqual(['w1'])
    expect(ran.at(-1).command).toMatch(/^\$OKE job worked --by w1:/)
  } finally {
    subagentGate = null
    tickJobs = {}
  }
})

test('a reviewer the mod has no type for is known by the engine list', async ($, on) => {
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
})

test('an unquoted heredoc whose text holds a backtick or $( is refused; a quoted one passes', () => {
  const report = (open: string) => `$OKE job report fix-a --text - <<${open}\n## Done\nRun \`pytest -q\` first.\nEOF`
  expect(heredocDenied(report('EOF'))).toContain("<<'EOF'")
  expect(heredocDenied(report("'EOF'"))).toBeNull()
  expect(heredocDenied(report('"EOF"'))).toBeNull()
  expect(heredocDenied(report('\\EOF'))).toBeNull()
  // an unclosed $( : the shape that stops a session at Claude Code's question
  expect(heredocDenied('cat <<EOF | tee note.md\nUse ```total``` and $(echo x\nEOF')).not.toBeNull()
  expect(heredocDenied('printf "%s\\n" "$(cat <<EOF\nSee `sum(x)`.\nEOF\n)" > note.md')).not.toBeNull()
  // <<- strips the tabs before its delimiter; plain text, a $VAR and a here-string are left alone
  expect(heredocDenied('cat <<-EOF\n\tUse `x`.\n\tEOF')).not.toBeNull()
  expect(heredocDenied('cat <<EOF > a.txt\nhello $HOME\nEOF')).toBeNull()
  expect(heredocDenied('cat <<< "`x`"')).toBeNull()
  expect(heredocDenied('echo $((1<<2))')).toBeNull()
  // a shift is no heredoc, also when a later line holds $( or a backtick
  expect(heredocDenied('x=$((1<<2))\necho "$(date)"')).toBeNull()
  expect(heredocDenied('(( y = x << n ))\necho `date`')).toBeNull()
  expect(heredocDenied('echo $((1<<2)); cat <<EOF\n`x`\nEOF')).not.toBeNull()
  // the second of two heredocs on a line, and a quoted body whose text names another heredoc
  expect(heredocDenied("cat <<'A' <<B\n`a`\nA\n`b`\nB")).not.toBeNull()
  expect(heredocDenied("cat <<'A'\ncat <<B\n`b`\nB\nA")).toBeNull()
})

test('text for OKe that the shell would change is refused: unquoted heredoc, double quotes, PowerShell', () => {
  const oke = 'python3 "/home/u/oke/bin/oke.py"'
  const bash = (c: string) => textDenied('Bash', c)
  const ps = (c: string) => textDenied('PowerShell', c)
  // an unquoted heredoc: $50, $NAME and \ escapes are changed even with no backtick (seen live: "over 0")
  expect(bash(`${oke} job note fix-a --stdin <<EOF\n10% off orders over $50\nEOF`)).toContain("<<'EOF'")
  expect(bash(`${oke} job note fix-a --stdin <<EOF\npath C:\\\\Users\nEOF`)).not.toBeNull()
  expect(bash(`${oke} job note fix-a --stdin <<'EOF'\nover $50, \`x\`, $(y \\\\\nEOF`)).toBeNull()
  expect(bash(`${oke} job note fix-a --stdin <<EOF\nplain words\nEOF`)).toBeNull()
  // another command keeps its $NAME: only backticks and $( are refused there
  expect(bash('cat <<EOF > a.sh\nexport P=$HOME\nEOF')).toBeNull()
  expect(bash('cat <<EOF > a.md\nrun `x`\nEOF')).not.toBeNull()
  // double quotes: a code span, $( ) or $5 is refused; escaped ones, single quotes, paths and $HOME pass
  expect(bash(`${oke} feedback --from pm "Run \`pytest -q\` first"`)).toContain('single quotes')
  expect(bash(`${oke} job note fix-a --text "costs $5 now"`)).not.toBeNull()
  expect(bash(`${oke} job note fix-a --text "see $(date)"`)).not.toBeNull()
  expect(bash(`${oke} feedback --from pm 'Run \`pytest -q\` for $5'`)).toBeNull()
  expect(bash(`${oke} job note fix-a --text "Run \\\`x\\\` for \\$5"`)).toBeNull()
  expect(bash(`${oke} job path fix-a --path "$HOME/work/shop"`)).toBeNull()
  expect(bash('echo "Run `x`"')).toBeNull()  // not OKe's text
  // a double quote inside a quoted heredoc's text is no argument
  expect(bash(`${oke} job note fix-a --stdin <<'EOF'\nhe said "use \`x\`"\nEOF`)).toBeNull()
  // PowerShell: @"..."@ and double quotes expand; @'...'@ and single quotes do not; `" is an escaped quote
  expect(ps(`@"\nover $50, \`x\`\n"@ | & ${oke} job note fix-a --stdin`)).toContain("@'")
  expect(ps(`@'\nover $50, \`x\`\n'@ | & ${oke} job note fix-a --stdin`)).toBeNull()
  expect(ps(`& ${oke} feedback --from pm "Run \`pytest\` first"`)).not.toBeNull()
  expect(ps(`& ${oke} feedback --from pm "costs $5"`)).not.toBeNull()
  expect(ps(`& ${oke} feedback --from pm "he said \`"hi\`""`)).toBeNull()
  expect(ps(`& ${oke} feedback --from pm 'Run \`pytest\` for $5'`)).toBeNull()
  expect(ps(`& ${oke} job path fix-a --path "$env:USERPROFILE\\shop"`)).toBeNull()
  expect(ps('Write-Output "Run `x`"')).toBeNull()  // not OKe's text
})

test('a worker and a reviewer get the model and effort config names for them, over what the PM passed', () => {
  const cfg = { 'oke:worker': { model: 'sonnet', effort: 'medium' }, 'oke:reviewer': { model: 'opus' } }
  const w = withSubagentSettings({ tool: 'Agent', subagent_type: 'oke:worker', prompt: 'Job a: x', model: 'haiku' }, cfg)
  expect([w.model, w.effort, w.prompt]).toEqual(['sonnet', 'medium', 'Job a: x'])
  const r = withSubagentSettings({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'p', effort: 'low' }, cfg)
  expect([r.model, r.effort]).toEqual(['opus', 'low'])  // an effort config leaves out stays the PM's
  const other = { tool: 'Agent', subagent_type: 'Explore', prompt: 'p' }
  expect(withSubagentSettings(other, cfg)).toBe(other)  // any other subagent: as the PM called it
  const same = { tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'p', model: 'opus' }
  expect(withSubagentSettings(same, cfg)).toBe(same)
  expect(withSubagentSettings(same, {})).toBe(same)
})
