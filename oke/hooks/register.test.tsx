import { expect, mock, test } from 'claude-code/testing'
import { READ_ONLY_SUBAGENT, THEME_NAMES, answered, bashWrites, canonPaths, namedPm, filesDenied, framesOf, gitDenied, jobActionDenied, waitRunning, waitTarget, orchestratorDenied, paletteOf, powershellGitDenied, pendingWords, promptRole, reviewerDenied, misplacedReport, noChangePlan, ownAssignment, reportDenied, reportSeqDenied, reviewReport, reviewFolder, reviewJob, rmDenied, todoLine, userOnlyDenied, wantsSnapshot, withReviewerModel, withBriefs, withPython, withSnapshot, workCallDenied, workJob, workReport, writeDenied } from './register'

type Run = { argv: readonly string[] }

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
let tickAliases: [string, string][] = []  // oke tick: folders a symbolic link leads elsewhere
let tickAreas: string[] | null = null  // oke tick home_areas, else the folder and tmp/
let waitOut = 'report done add-mod\n'  // what an oke wait prints

function answer(args: readonly string[]) {
  if (args[0] === 'tick') {
    if (failTick) return undefined
    return { role: tickRole, agent: unrecorded ? null : tickRole === 'pm' ? 'pm-toy' : 'calc-sub-w1', folder: tickFolder, home: 'C:/oke', wiki: 'C:/oke/wiki', claude_dir: 'C:/Users/u/.claude', job: 'calc-sub', seq: 2, events: [], events_offset: 0, home_areas: tickAreas ?? [tickFolder, 'C:/oke/tmp'], aliases: tickAliases, memories: ['C:/Users/u/.claude/projects/x/memory', 'C:/Users/u/.claude/projects/C--repo/memory'], board: tickRole === 'worker' ? null : tickBoard, job_info: tickJobs, subagents: tickSubagents, reviewer_model: 'opus' }
  }
  if (args[0] === 'take-mail') {
    if (args.includes('--give-back')) return { text: null, given_back: 1 }
    const text = mailText
    mailText = null
    return text ? { text, names: ['1.txt'] } : { text: null }
  }
  if (args[0] === 'unwatched') return { pms: unwatchedPms }
  if (args[0] === 'pending') return { items: pendingItems }
  if (args[0] === 'boundary') return { role: tickRole, answered: answeredNow, next: nextWork, min_percent: 30 }
  if (args[0] === 'api-retry' && args.includes('--clear')) return { action: 'cleared' }
  if (args.includes('authentication_failed')) return { action: 'give_up', limit: 20 }
  return { action: 'retry', delay: 30, limit: 20 }
}

function engine(on: any, runs: Run[], prompts: string[]) {
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv })
    if (e.argv[2] === 'wait') return { value: { exitCode: 0, stdout: waitOut, stderr: '' } }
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed', usage } as any)
  await $.turn.complete({ ...TURN, reason: 'completed', usage, agentId: 'a1' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(0)  // no report yet
  answeredNow = ['calc-sub:1']
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(1)
  expect(compacts[0].instructions).toMatch(/task boundary/)
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
  await clock.advance(10)
  expect(compacts.length).toBe(0)
  contextPercent = 40
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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

test('a PM\'s work subagent cannot run git commands that lose or publish work', async ($, on) => {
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
    expect(out.deny).toMatch(/^OKe blocks `git /)
  }
  for (const ok of ['git -C r diff main...HEAD', 'git -C r commit -m "push the button"', 'git rebase main',
    'git -C r reset HEAD file.py', 'git checkout -- calc.py', 'git commit -m "why we avoid git push"',
    'grep -rn "git reset --hard" .', "git commit -F - <<'EOF'\nnever git push here\nEOF",
    'git commit -m "docs: then git push the tag"', 'grep -n "do git reset --hard" notes.md',
    'echo then git push the tag', 'git log --grep time git push', 'git push', 'git push origin main',
    'git push -u origin oke/j', 'git -C r push --follow-tags origin HEAD:refs/heads/x']) {
    const out: any = await $.tool.call({ tool: 'Bash', command: ok, agentId: 'w9' } as any)
    expect(out.deny).toBeUndefined()
  }
  expect(ran.length).toBe(16)
  tickJobs = {}
  tickSubagents = {}
})

test('a PM\'s subagents may not stash or throw away the whole tree', () => {
  for (const bad of ['git stash', 'git stash push -m x', 'git -C r stash pop', 'git checkout -- .', 'git checkout .',
    'git restore .', 'git restore --staged .', 'git restore -- ./', 'cd r && git checkout -- . && ls',
    'git reset --hard', 'git clean -fdx', 'git branch -D oke/j', 'git push --force']) {
    expect(gitDenied(bad, 'pm', true)).toMatch(/^OKe blocks `git /)  // a PM's subagent
  }
  for (const ok of ['git checkout -- calc.py', 'git restore src/a.py', 'git checkout .gitignore',
    'git status', 'git commit -m "git stash it later"']) {
    expect(gitDenied(ok, 'pm', true)).toBeNull()
  }
  // a work subagent works on the branch it finds
  expect(gitDenied('git checkout -b oke/j', 'pm', true)).toMatch(/works on the branch it finds/)
  // the PM itself cleans up its own worktrees
  expect(gitDenied('git checkout -- .', 'pm')).toBeNull()
  expect(gitDenied('git stash', 'pm')).toBeNull()
  // the PM commits nothing itself but may rebase a worktree
  expect(gitDenied('git add calc.py && git commit -m x', 'pm')).toMatch(/^OKe blocks `git commit`/)
  expect(gitDenied('git rebase main', 'pm')).toBeNull()
})

test('no way round the whole-tree rule: a revision, a pathspec of everything, a forced switch', () => {
  for (const bad of ['git checkout HEAD -- .', 'git checkout HEAD .', 'git checkout main~2 -- .', 'git restore -s HEAD .',
    'git restore --source=HEAD .', 'git restore --source HEAD -- .', 'git rm -r .', 'git rm -rf -- .',
    "git checkout -- '*'", 'git checkout -- "*"', 'git checkout -- :/', 'git restore :/', 'git switch -f main',
    'git switch --discard-changes main', 'git switch --force main']) {
    expect(gitDenied(bad, 'pm', true)).toMatch(/^OKe blocks `git /)
  }
  for (const ok of ['git checkout HEAD -- calc.py', 'git restore -s HEAD src/a.py', 'git rm -r old/', 'git rm calc.py']) {
    expect(gitDenied(ok, 'pm', true)).toBeNull()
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

test('a plain git push is allowed; a force or delete push is not, for any role', () => {
  for (const role of ['orchestrator', 'pm']) {
    expect(gitDenied('git push origin oke/fix-a', role)).toBeNull()
    expect(gitDenied('git push --force origin oke/fix-a', role)).toMatch(/^OKe blocks `git push`/)
  }
  expect(gitDenied('git push origin oke/fix-a', 'pm', true)).toBeNull()
  expect(gitDenied('git push -f origin oke/fix-a', 'orchestrator')).toContain('Tell the user')
  expect(gitDenied('git push origin --delete oke/fix-a', 'pm')).toContain('report a question')
})

test('a quoted refspec or flag is what git gets: a quoted force or delete push is denied', () => {
  for (const bad of ['git push origin "+main"', "git push origin '+main'", 'git push "--force" origin main',
    "git push origin '--delete' x", 'git push origin ":old"', 'git push origin "+main:main"',
    'git -C "C:/a b/r" push origin "+main"', 'git push "-f" origin x', 'echo "a; b" && git push origin "+x"']) {
    for (const role of ['orchestrator', 'pm']) {
      expect(gitDenied(bad, role)).toMatch(/^OKe blocks `git push`/)
    }
    expect(gitDenied(bad, 'pm', true)).toMatch(/^OKe blocks `git push`/)
  }
  for (const ok of ['git push origin "main"', "git push origin 'oke/fix-a'", 'git push "origin" "HEAD:refs/heads/x"',
    'git commit -m "x; git push --force"', "git commit -m 'then git push -f origin +main'",
    'git commit -m "(git push -f)"', 'git commit -m "a | git push origin :old"']) {
    expect(gitDenied(ok, 'pm', true)).toBeNull()
  }
})

test('a review subagent writes only its own folder and runs only read-only git', async ($, on) => {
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
      { tool: 'Bash', command: 'python -c "open(1)"' }, { tool: 'Bash', command: 'git diff --output=x' },
      { tool: 'Bash', command: 'git diff && rm -rf .' }, { tool: 'Bash', command: 'git apply p.diff' },
      { tool: 'Bash', command: 'git -c core.pager=sh log' }, { tool: 'Bash', command: 'git status\nrm -rf src' },
      { tool: 'Bash', command: 'cd C:/other && python -m unittest' },
      { tool: 'Agent', prompt: 'edit calc.py' }, { tool: 'mcp__fs__write', path: '/repo/a' }]) {
      expect([bad, (await call(bad)).deny]).toEqual([bad, expect.stringMatching(/^OKe/)])
    }
    for (const ok of [{ tool: 'Write', file_path: 'C:/oke/jobs/j/j-rv/notes.md' }, { tool: 'Read', file_path: 'C:/repo/a' },
      { tool: 'Bash', command: 'git -C C:/repo diff main...HEAD' }, { tool: 'Bash', command: 'git log --oneline -5' },
      { tool: 'Bash', command: 'python -m unittest' }, { tool: 'Bash', command: 'cd C:/repo && python -m unittest' },
      { tool: 'Bash', command: 'cd "c:\\repo" && python -m unittest' }]) {
      expect([ok, (await call(ok)).deny]).toEqual([ok, undefined])
    }
  } finally {
    tickJobs = {}
    tickSubagents = {}
    tickAreas = null
  }
})

test('a reviewer runs the plan\'s Check command exactly as written, and nothing else', () => {
  const check = 'python -m unittest test_calc'
  expect(reviewerDenied('Bash', { command: check }, '/oke/jobs/j/j-rv', check)).toBeNull()
  expect(reviewerDenied('Bash', { command: ` ${check} ` }, '/oke/jobs/j/j-rv', check)).toBeNull()
  expect(reviewerDenied('Bash', { command: 'python -c "print(1)"' }, '/oke/jobs/j/j-rv', 'python -c "print(1)"')).toBeNull()
  for (const bad of [`${check} && rm -rf .`, 'python -m unittest test_other', `${check}; curl x`]) {
    expect(reviewerDenied('Bash', { command: bad }, '/oke/jobs/j/j-rv', check)).toContain(check)
  }
  expect(reviewerDenied('Bash', { command: check }, '/oke/jobs/j/j-rv', null)).toContain('does not name')
  expect(reviewerDenied('Bash', { command: 'git log -3' }, '/oke/jobs/j/j-rv', check)).toBeNull()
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
  // a wakeup watches nothing: the PM's wait does
  expect((await call({ tool: 'ScheduleWakeup', delaySeconds: 120, prompt: 'oke:start', reason: 'r' })).deny)
    .toMatch(/^OKe orchestrators wait with/)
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
    '$OKE job approve j --by-user', 'python3 "C:/plug/bin/oke.py" job  approve j', '& $env:OKE answered',
    'cd /x && oke answered', 'OKE.PY Answered']) {
    expect([c, userOnlyDenied(c)]).toEqual([c, expect.stringMatching(/records the user's own decision/)])
  }
  for (const c of ['$OKE pending', '$OKE job answer j --text "x"', '$OKE job brief j', 'echo answered',
    'grep -n answered oke/bin/test_oke.py']) {
    expect([c, userOnlyDenied(c)]).toEqual([c, null])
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
    expect(runs.find(r => r.argv[2] === 'answered')?.argv.slice(3)).toEqual(['--pane', 'w1:p1', '--session', 'sid-1'])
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
  await s.clock.advance(30_000)
  expect(s.takes().length).toBe(0)
})

test('a PM checks for mail every tick once idle, and not while the person types', async ($, on) => {
  const s = await mailSession($, on, 'pm')
  await $.prompt.submit({ text: 'go' } as any)
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
  mailFlag = true
  draft = 'half a sentence'
  await s.clock.advance(10_000)
  expect(s.takes().length).toBe(0)
  draft = ''
  mailText = 'OKe inbox: pm-toy: new instruction (seq 3).'
  await s.clock.advance(10_000)
  expect(s.prompts).toContain('OKe inbox: pm-toy: new instruction (seq 3).')
  mailFlag = false
})

test('the orchestrator has no inbox to take', async ($, on) => {
  const s = await mailSession($, on, 'orchestrator')
  mailFlag = true
  await $.prompt.submit({ text: 'hi' } as any)
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
    await $.turn.complete({ ...TURN, reason: 'completed' } as any)
    await s.clock.advance(1)
    expect(s.prompts.at(-1)).toContain(`$OKE wait calc --jobs returned: ${deliver}`)
  } finally {
    waitOut = 'report done add-mod\n'
    unwatchedPms = []
    tickRole = 'pm'
  }
})

test('an item still pending when the orchestrator ends its turn gets it a prompt, once', async ($, on) => {
  // seen live: the orchestrator showed a plan in chat with "approve?" and ended its turn, no popup
  const s = await mailSession($, on, 'orchestrator')
  await $.prompt.submit({ text: 'add mod' } as any)
  pendingItems = [{ job: 'add-mod', kind: 'report_done', key: 'k1', deferred: false, text: 'still in phase intake' },
    { job: 'old', kind: 'question', key: 'k2', deferred: true }]
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
  await s.clock.advance(1)
  const p = s.prompts.at(-1)!
  expect(p).toContain('job add-mod, read the PM report: still in phase intake')
  expect(p).toContain('AskUserQuestion')
  expect(p).not.toContain('job old')  // deferred: the user said later
  const n = s.prompts.length
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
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
  await $.turn.complete({ ...TURN, reason: 'completed' } as any)
  await s.clock.advance(1)
  expect(s.prompts).toContain('OKe inbox: pm-toy: Stop and wait')
  mailFlag = false
})

test('a write lands in its home areas, its memory, and, for a work subagent, its job\'s folder', () => {
  const dirs = { home: 'C:/oke', wiki: 'C:/oke/wiki', areas: ['C:/oke/jobs/j/j-w', 'C:/oke/tmp'],
    memories: ['C:/u/.claude/projects/x/memory', 'C:/u/.claude/projects/C--repo/memory'] }
  for (const f of ['C:\\oke\\jobs\\j\\j-w\\report.md', 'C:/oke/tmp/page.md', 'C:/u/.claude/projects/x/memory/a.md',
    'C:/u/.claude/projects/C--repo/memory/a.md', 'C:/repo/wt/src/a.py', '/c/repo/wt/a.py', 'src/a.py']) {
    expect([f, writeDenied(f, dirs, 'pm', true, 'C:/repo/wt')]).toEqual([f, null])
  }
  // OKe's own files, other agents' files, the wikis, outside the job's folder, and paths that could fool a prefix
  for (const f of ['C:/oke/state.json', 'C:/oke/config.json', 'C:/oke/pms/other/board.md', 'C:/oke/automations/a.json',
    'C:/oke/jobs/j/plan.md', 'C:/oke/jobs/j/j-w/settings.json', 'C:/oke/jobs/j/j-w/lean-settings.json',
    'C:/oke/wiki/pm/a.md', '/c/oke/state.json', 'C:/oke/../repo/a.py', 'C:/oke/WIKI~1/pm/a.md', 'C:/repo/wt/a.py.',
    'C:/repo/a.py', 'C:/repo/wt2/a.py', 'C:/other/a.py', '../a.py', 'src/../../a.py']) {
    expect([f, writeDenied(f, dirs, 'pm', true, 'C:/repo/wt')?.startsWith('OKe: ')]).toEqual([f, true])
  }
  expect(writeDenied('C:/repo/a.py', dirs, 'pm', true, 'C:/repo/wt')).toMatch(/outside the job's folder C:\/repo\/wt/)
  expect(writeDenied('C:/repo/a.py', dirs, 'pm', true, null)).toMatch(/outside the job's folder/)
  expect(writeDenied('C:/oke/wiki/pm/a.md', dirs, 'pm', true, 'C:/repo')).toMatch(/\$OKE wiki/)
  // the PM itself never changes a repository
  expect(writeDenied('C:/repo/a.py', dirs, 'pm')).toMatch(/A PM never changes a repository itself/)
  expect(writeDenied('C:/oke/tmp/page.md', dirs, 'pm')).toBeNull()
  // case counts only off Windows
  const posix = { home: '/h/.oke', wiki: '/h/.oke/wiki', areas: ['/h/.oke/tmp'], memories: [] }
  expect(writeDenied('/h/.oke/tmp/a.md', posix, 'pm')).toBeNull()
  expect(writeDenied('/h/.oke/TMP/a.md', posix, 'pm')).toMatch(/OKe's own file/)
  expect(writeDenied('/h/r/A.py', posix, 'pm', true, '/h/r')).toBeNull()
  expect(writeDenied('/H/r/a.py', posix, 'pm', true, '/h/r')).toMatch(/outside the job's folder/)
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
    // the work subagent: its job's folder, its -w folder and tmp/; commit when told
    for (const ok of [{ tool: 'Edit', file_path: 'C:/repo/a.py', old_string: 'a', new_string: 'b' },
      { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/fix-typo-w/notes.md', content: 'x' },
      { tool: 'Bash', command: 'git -C C:/repo commit -m x' }, { tool: 'Bash', command: 'sed -i s/a/b/ C:/repo/b.py' }]) {
      expect([ok, (await call({ ...ok, agentId: 'a1' })).deny]).toEqual([ok, undefined])
    }
    for (const bad of [{ tool: 'Edit', file_path: 'C:/other/a.py', old_string: 'a', new_string: 'b' },
      { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/plan.md', content: 'x' },
      { tool: 'Write', file_path: 'C:/oke/jobs/fix-typo/fix-typo-rv/report.md', content: 'x' },
      { tool: 'Write', file_path: 'C:/oke/state.json', content: 'x' },
      { tool: 'Bash', command: 'git switch main' }, { tool: 'Bash', command: 'git stash' }]) {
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
      for (const git of ['git -C C:/repo commit -m x', 'git rebase main', 'git merge x', 'git stash']) {
        expect((await call({ tool: 'Bash', command: git, agentId: id })).deny).toMatch(/^OKe blocks `git /)
      }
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
    await $.turn.complete({ ...TURN, reason: 'completed', agentId: 'k1', answer: 'type: done\n---\n## Summary\nfixed\n' } as any)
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
  expect((await call('Review job fix-a. cwd: C:/r base: main')).deny).toMatch(/^OKe: an oke:reviewer subagent works from/)
  const path = 'C:/oke/jobs/fix-a/fix-a-rv/assignment.md'
  expect((await call(`Review: ${path}`)).deny).toContain(`${path} does not exist`)
  existing = [path]
  expect((await call(`Review: \`${path}\``)).deny).toBeUndefined()
  // a work subagent works for one job that works (seen live: one failed after another while the job planned)
  const work = (prompt: string) => $.tool.call({ tool: 'Agent', subagent_type: 'oke:worker', prompt } as any) as Promise<any>
  expect((await work('fix it')).deny).toMatch(/Start its prompt with `Job <job>:`/)
  expect((await work('Job fix-a: fix it')).deny).toMatch(/fix-a is no open job of yours/)
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'planning', check: null } }
  expect((await work('Job fix-a: fix it')).deny).toMatch(/phase planning/)
  tickJobs = { 'fix-a': { cwd: 'C:/r', phase: 'working', check: null } }
  expect((await work('Job fix-a: fix it')).deny).toBeUndefined()
  tickJobs = {}
  expect((await $.tool.call({ tool: 'Agent', prompt: 'fix it' } as any) as any).deny).toBeUndefined()  // read only
  expect((await $.tool.call({ tool: 'Agent', subagent_type: 'Explore', prompt: 'look around' } as any) as any).deny).toBeUndefined()
  existing = []
  tickRole = 'pm'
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
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    for (const model of ['haiku', 'sonnet', undefined]) {
      const r: any = await $.tool.call({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: `Review: ${path}`, model } as any)
      expect(r.deny).toBeUndefined()
      expect(seen.at(-1)?.model).toBe('opus')
    }
  } finally {
    existing = []
    tickRole = 'pm'
  }
})

test('withReviewerModel sets the configured model, or drops the PM\'s when Agent cannot take it', () => {
  const call = { tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Review: x', model: 'haiku' }
  expect(withReviewerModel(call, 'sonnet')).toEqual({ ...call, model: 'sonnet' })
  expect(withReviewerModel(call, 'claude-opus-4-1')).toEqual({ tool: 'Agent', subagent_type: 'oke:reviewer', prompt: 'Review: x' })
  expect(withReviewerModel(call, null)).not.toHaveProperty('model')
})

test('a PM\'s learning fork may run `$OKE wiki` and write its page file in OKe\'s tmp, nothing else', () => {
  const dirs = { home: 'C:/oke', wiki: 'C:/oke/wiki', areas: ['C:/oke/pms/a', 'C:/oke/tmp'], memories: [] }
  const fork = { agentId: 'f1' }  // a subagent loop, not a small job's work subagent: writer false
  for (const command of [
    '"$OKE" wiki memory add --wiki a --target memory --job fix-a --text "run git commit only after the review > 1"',
    'python3 "C:/p/bin/oke.py" wiki patch build.md --wiki a --job fix-a --old "make test" --new "make check"',
    '$OKE wiki write build.md --job fix-a --from C:/oke/tmp/build.md --base new --note "the build commands"',
    'cat > C:/oke/tmp/build.md <<\'EOF\'\nwhen: before a build\n- git push --force is refused\nEOF',
    '$OKE wiki status --wiki a && $OKE wiki read build.md --wiki a']) {
    expect([command, gitDenied(command, 'pm', true, true)]).toEqual([command, null])
    expect([command, jobActionDenied(command, 'pm')]).toEqual([command, null])
    expect([command, filesDenied('Bash', { command, ...fork }, dirs, 'pm', false)]).toEqual([command, null])
  }
  expect(filesDenied('Write', { file_path: 'C:/oke/tmp/build.md', ...fork }, dirs, 'pm', false)).toBeNull()
  // the wiki itself changes only through `$OKE wiki`; a repository not at all
  expect(filesDenied('Write', { file_path: 'C:/oke/wiki/pms/a/memory.md', ...fork }, dirs, 'pm', false))
    .toMatch(/\$OKE wiki/)
  expect(filesDenied('Bash', { command: 'echo x > C:/repo/a.py', ...fork }, dirs, 'pm', false))
    .toContain(READ_ONLY_SUBAGENT)
  expect(gitDenied('git commit -m x', 'pm', true, true)).toContain(READ_ONLY_SUBAGENT)
})

test('a PM and its read-only subagents run no inline code that writes outside their areas', () => {
  // seen live: a subagent refused an Edit rewrote shop.py with `python -c "...open('shop.py','w')..."`
  const dirs = { home: 'C:/oke', wiki: 'C:/oke/wiki', areas: ['C:/oke/pms/a', 'C:/oke/tmp'], memories: [] }
  const fork = { agentId: 'f1' }
  for (const command of [
    `python -c "c=open('shop.py').read(); open('shop.py','w').write(c.replace('a','b'))"`,
    `cd C:/repo && python3 - <<'EOF'\nfrom pathlib import Path\nPath("C:/repo/shop.py").write_text("x")\nEOF`,
    `node -e "require('fs').writeFileSync('C:/repo/a.js', 'x')"`,
    `python -c "import os; os.remove(name)"`]) {
    expect([command, filesDenied('Bash', { command, ...fork }, dirs, 'pm', false)]).toEqual([command, expect.stringMatching(/^OKe: /)])
    expect([command, filesDenied('Bash', { command }, dirs, 'pm', false)]).toEqual([command, expect.stringMatching(/^OKe: /)])
  }
  for (const command of [
    `python -c "import json; json.dump({}, open('C:/oke/tmp/x.json', 'w'))"`,
    `python -c "print(open('C:/repo/shop.py').read())"`,
    'python3 "C:/p/bin/oke.py" status']) {
    expect([command, filesDenied('Bash', { command, ...fork }, dirs, 'pm', false)]).toEqual([command, null])
  }
  // a small job's work subagent writes the repository
  expect(filesDenied('Bash', { command: `python -c "open('shop.py','w').write('x')"`, ...fork }, dirs, 'pm', true)).toBeNull()
})

test('a PM\'s read-only subagents run only read-only git', () => {
  for (const ok of ['git diff main', 'git -C C:/r log --oneline -5', 'git --no-pager show HEAD:a.py',
    'cd r && git status --short && git diff --stat', 'git blame -L 1,9 a.py', 'git grep -n "def x"',
    'git ls-files | head', 'git rev-parse --show-toplevel', 'git branch', 'git branch -a -v',
    'git branch --show-current', 'git branch --contains abc123', 'git tag -l',
    'git worktree list', 'git remote -v', 'git config --get user.name', 'git log --format="%h %s" -3',
    'git merge-base main HEAD', 'grep -n "git checkout" notes.md']) {
    expect([ok, gitDenied(ok, 'pm', true, true)]).toEqual([ok, null])
  }
  for (const bad of ['git checkout other.py', 'git checkout -b x', 'git switch main', 'git restore a.py',
    'git apply fix.patch', 'git mv a.py b.py', 'git rm a.py', 'git add a.py', 'git reset HEAD~1',
    'git branch new-one', 'git branch -m a b', 'git tag v1', 'git fetch',
    'git pull', 'git clean -n', 'git worktree add ../x', 'git config user.name me', 'git notes add -m x',
    'git diff --output=x.patch', 'git status && git checkout -- a.py', 'git -C r restore --staged a.py']) {
    expect([bad, gitDenied(bad, 'pm', true, true)]).toEqual([bad, expect.stringContaining('OKe blocks `git ')])
    expect(gitDenied(bad, 'pm', true, true)).toContain(READ_ONLY_SUBAGENT)
  }
  // the PM itself, and a small job's work subagent (no noCommit), keep their own rules
  expect(gitDenied('git checkout other.py', 'pm')).toBeNull()
  expect(gitDenied('git add a.py', 'pm', true)).toBeNull()
})

test('a read-only subagent\'s git: a quoted or plain name never makes a branch or tag', () => {
  const ro = (c: string) => gitDenied(c, 'pm', true, true)
  for (const ok of ['git branch -av', 'git branch -vv', 'git branch --list "feat*"', 'git branch --list feat*',
    'git branch -l \'oke/*\'', 'git branch -a --list "oke/*"', 'git branch --sort=-committerdate',
    'git branch --sort committerdate --format "%(refname:short)"', 'git tag -l "v1*"', 'git tag -n',
    'git tag -n5 "v*"', 'git tag --list v1.*', 'git tag --contains HEAD', 'git branch --contains', 'git branch -a 2>/dev/null',
    'b=$(git branch --show-current)', 'git diff-tree --no-commit-id -r HEAD', 'git diff-index --cached HEAD',
    'git show-branch main HEAD', 'git cherry -v main', 'git symbolic-ref HEAD', 'git symbolic-ref --short -q HEAD',
    'git config user.name', 'git config --global user.email', 'git config get user.name', 'git config list',
    'git config --list --show-origin', 'git config --get-regexp "^remote"', 'git stash list', 'git stash show -p stash@{0}',
    'git -c color.ui=never log -3', 'git -c core.quotepath=false status', 'git --no-pager -C r diff',
    'if git diff --quiet; then echo same; fi', 'timeout 30 git log -5', 'nice -n 5 git status', '! git diff --quiet',
    '{ git status; git log -1; }', 'git ls-remote origin', 'git log --oneline | xargs echo',
    'git ls-files | xargs git blame -s', 'cd /src/git && git status', 'grep -rn "git" docs']) {
    expect([ok, ro(ok)]).toEqual([ok, null])
  }
  for (const bad of ['git branch "x"', 'git branch -v "x"', 'git branch --sort -D "y"', "git tag 'v1'", 'git tag v1',
    'git branch -a x', 'git branch -av newone', 'git branch --color x', 'git tag -n -d v1',
    'git symbolic-ref HEAD refs/heads/x', 'git symbolic-ref -d HEAD', 'git symbolic-ref -m why HEAD refs/heads/x',
    'git config user.name me', 'git config set user.name me', 'git config --unset user.name', 'git config -e',
    'git config --get x --add y z', 'git stash', 'git stash pop', 'git stash push -m x', 'git stash drop',
    'git -c core.pager=sh log', 'git -c "color.ui=always" log', 'git -c alias.x=!sh x', 'git --exec-path=/t log',
    'git --config-env=core.pager=X log', 'GIT_EXTERNAL_DIFF=./x git diff', 'export GIT_PAGER=sh; git log',
    'env GIT_DIR=/x git status', 'git ls-remote --upload-pack=evil origin', 'git ls-remote -u evil origin',
    'git log --receive-pack=x', 'if git branch new; then :; fi', 'while git tag v2; do :; done', 'until git branch x; do :; done',
    '! git branch x', '{ git branch x; }', 'timeout 10 git branch x', 'timeout -s KILL 10 git branch x',
    'nice git branch x', 'nice -n 5 git branch x', 'sudo git branch x', 'sudo -u root git branch x',
    'sh -c "git branch x"', 'bash -c \'git tag v1\'', 'echo "git branch x" | sh', 'eval "git branch x"',
    'python -c "import os; os.system(\'git branch x\')"', 'ls | xargs git branch', 'find . -exec git add {} +',
    'echo x | git branch x', 'which git', '(git status)(git branch x)', 'git log $(git branch x)']) {
    expect([bad, ro(bad)]).toEqual([bad, expect.stringContaining('OKe blocks `git ')])
  }
  // the new start words count for the lists every role has
  for (const bad of ['if true; then git push --force; fi', 'timeout 60 git reset --hard', '! git clean -fd',
    '{ git push -f; }', 'sudo -u me git push --delete origin x', 'while :; do git stash drop; done']) {
    expect([bad, gitDenied(bad, 'pm', true)]).toEqual([bad, expect.stringMatching(/^OKe blocks `git /)])
  }
  // a work subagent and the PM itself are not read-only
  expect(gitDenied('git branch x', 'pm', true)).toBeNull()
  expect(gitDenied('git config user.name me', 'pm')).toBeNull()
})

test('git in PowerShell keeps the same rules; a read-only subagent runs git only in Bash', async ($, on) => {
  for (const bad of ['git push --force origin main', 'Set-Location r; git reset --hard', '& git push -f']) {
    for (const role of ['orchestrator', 'pm']) {
      expect([bad, powershellGitDenied(bad, role)]).toEqual([bad, expect.stringMatching(/^OKe blocks `git /)])
    }
  }
  expect(powershellGitDenied('git commit -m x', 'orchestrator', false, true)).toMatch(/orchestrator never commits/)
  expect(powershellGitDenied('git status', 'pm', true, true)).toContain('Run read-only git with Bash')
  expect(powershellGitDenied('& "C:/Program Files/Git/cmd/git.exe" branch x', 'pm', true, true)).toContain('PowerShell')
  expect(powershellGitDenied('Get-ChildItem src', 'pm', true, true)).toBeNull()
  expect(powershellGitDenied('git status', 'pm', true)).toBeNull()  // a work subagent
  // the hook reads PowerShell calls as it reads Bash
  mock.clock(on)
  mock.env(on, { HERDR_PANE_ID: 'w1:p5' })
  engine(on, [], [])
  on('tool.call', () => ({ result: { stdout: '' } }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const out: any = await $.tool.call({ tool: 'PowerShell', command: 'git push --force origin main' } as any)
  expect(out.deny).toMatch(/^OKe blocks `git push`/)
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
  expect(reportDenied(`${job}/fix-a-rv/report.md`, false, null)).toMatch(/a reviewer you started/)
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

test('a PM saves a review only from a reviewer it started', () => {
  // the reviewer subagent answers with its report and the PM saves it: only for a reviewer it started
  const file = 'C:/oke/jobs/fix-a/fix-a-rv/report.md'
  expect(reportDenied(file, false, null, new Set())).toMatch(/a reviewer you started/)
  const started = new Set([reviewFolder('/c/oke/jobs/fix-a/fix-a-rv/assignment.md')])
  expect(reportDenied(file, false, null, started)).toBeNull()
  expect(reportDenied('C:\oke\jobs\fix-a\fix-a-rv\report.md', false, null, started)).toBeNull()
  expect(reportDenied('C:/oke/jobs/fix-a/fix-a-rv2/report.md', false, null, started)).toMatch(/a reviewer you started/)
  expect(reportDenied('C:/oke/jobs/fix-a/fix-a-w/report.md', false, null, started)).toMatch(/work subagent's answer/)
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

test('a PM\'s report goes in the job\'s folder, not its own', () => {
  // seen live: a PM wrote its done report in pms/<pm>/, where no wait reads it
  expect(misplacedReport('C:/oke/pms/conv/report.md', 'C:/oke/pms/conv', 'C:/oke')).toMatch(/jobs\/<job>\/pm\/report\.md/)
  expect(misplacedReport(String.raw`c:\oke\pms\conv\report.md`, 'C:/oke/pms/conv', 'C:/oke')).toMatch(/read by nobody/)
  expect(misplacedReport('C:/oke/jobs/fix-a/pm/report.md', 'C:/oke/pms/conv', 'C:/oke')).toBeNull()
  expect(misplacedReport('C:/oke/pms/conv/board.md', 'C:/oke/pms/conv', 'C:/oke')).toBeNull()
  expect(misplacedReport('C:/oke/jobs/fix-a/report.md', 'C:/oke/pms/conv', 'C:/oke')).toMatch(/read by nobody/)
})

test('a reviewer\'s answer is its review report, saved as it finishes', () => {
  // seen live: PMs left the reviewer's answer unsaved, and done was refused
  const body = 'type: done\nseq: 2\n---\nverdict: pass\n## Summary\nok\n'
  expect(reviewReport(body)).toBe(body)
  expect(reviewReport('Here is the review:\n```\n' + body + '```\n')).toBe(body)
  expect(reviewReport('type: done\nseq: 2\n---\n## Summary\nno verdict\n')).toBeNull()
  expect(reviewReport('The change looks good.')).toBeNull()
})

test('a PM\'s job report carries its assignment\'s seq', () => {
  // seen live: a PM wrote seq 2 under a seq 4 assignment, and no wait took it
  const given = 'agent: calc\nrole: pm\nseq: 4\n---\n## Instruction\nkind: execute\n'
  expect(reportSeqDenied('type: done\nseq: 2\n---\n', given)).toMatch(/seq: 4/)
  expect(reportSeqDenied('type: done\nseq: 4\n---\n', given)).toBeNull()
  expect(reportSeqDenied('no header', given)).toBeNull()
})

test('a PM never writes its own assignment', () => {
  // seen live: a PM changed its plan assignment to `kind: execute`
  expect(ownAssignment('C:/h/jobs/div/pm/assignment.md')).toMatch(/orchestrator/)
  expect(ownAssignment('C:\\h\\pms\\calc\\assignment.md')).toMatch(/orchestrator/)
  expect(ownAssignment('C:/h/jobs/div/div-w1/assignment.md')).toBeNull()
})

test('a plan that changes nothing is an answer', () => {
  // seen live: a PM answered a question as a plan, and the user was asked to approve it
  expect(noChangePlan('## Approach\nsize: small\n\n## Changes\nnone (answer only)\n')).toBe(true)
  expect(noChangePlan('path: /x\nchange: none — the user asks\n---\n')).toBe(true)
  expect(noChangePlan('## Steps\n1. edit calc.py\n## Questions for the user\nnone\n')).toBe(false)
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
