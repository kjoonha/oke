import { expect, mock, test } from 'claude-code/testing'
import { nextLevel, MACROS } from './board'

type Run = { argv: readonly string[] }

const row = (name: string, state: string, more: Record<string, any> = {}) =>
  ({ name, state, line: '', level: 1, handoff: false, warning: null, runtime: 'herdr', guesses: 0, last_answer: null, ...more })

let boardNow: any = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } }, rows: [] }
let workJson: string | null = null  // what fs.read finds at work.json

/** `oke board --json` answers `boardNow`; every other oke.py call `{}`. */
function engine(on: any, runs: Run[]) {
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv })
    const args = e.argv.slice(2)
    const out = args[0] === 'board' ? boardNow : args[0] === 'attach' ? 'focused alpha' : {}
    return { value: { exitCode: 0, stdout: typeof out === 'string' ? out : JSON.stringify(out), stderr: '' } }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('command.run', () => ({ text: '' }))
  on('session.id', () => ({ value: 'sid-1' }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('fs.exists', () => ({ value: false }))
  on('fs.read', (_: any, e: any) => (workJson !== null && String(e.path).endsWith('work.json')
    ? { value: workJson } : { deny: 'missing' }))
}

const PANE = {
  plugin: 'oke', component: 'Pane', requestId: 'oke-board',
  props: { title: 'OKe board', isFocused: false, bodyColumns: 70, placement: 'dock',
           scroll: { offset: 0, bodyRows: 30 }, view: {} },
} as const

const okeArgs = (runs: Run[]) => runs.map(r => r.argv.slice(2).join(' '))

async function opened($: any, on: any, runs: Run[]) {
  const clock = mock.clock(on)
  mock.env(on, { OKE_HOME: 'C:/oke' })
  engine(on, runs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const out: any = await $.command.run({ command: 'oke:board' } as any)
  expect(out.text).toBe('OKe board opened.')
  return clock
}

test('the next level after 3 is 1; the macros say what the brief says', () => {
  expect([nextLevel(1), nextLevel(2), nextLevel(3)]).toEqual([2, 3, 1])
  expect(MACROS).toEqual([['commit', 'Commit this.'], ['merge', 'Merge this.'], ['review', 'Get a code review of this.']])
})

test('the board draws one row per session: name, state, line, switches, warning and guesses', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: { orchestrator: 'none', defaults: { level: 2, handoff: true } }, rows: [
    row('alpha', 'waiting', { line: 'Which color?', level: 2, handoff: true, guesses: 3, last_answer: 'guess: Blue' }),
    row('beta', 'done', { line: 'All tests pass.', warning: 'uncommitted changes after the macro:\n M a' }),
  ] }
  await opened($, on, runs)
  expect(okeArgs(runs)).toContain('board --json')
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    const texts = (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))
    const has = (re: RegExp) => texts.some(t => re.test(t))
    expect(has(/no orchestrator/)).toBe(true)
    expect(has(/alpha/)).toBe(true)
    expect(has(/waiting/)).toBe(true)
    expect(has(/Which color\?/)).toBe(true)
    expect(has(/3 guesses/)).toBe(true)
    expect(has(/answered: guess: Blue/)).toBe(true)
    expect(has(/uncommitted changes after the macro/)).toBe(true)
    expect((await ui.find({ key: 'level-alpha' }))?.text).toMatch(/L2/)
    expect((await ui.find({ key: 'handoff-alpha' }))?.text).toMatch(/handoff on/)
    expect((await ui.find({ key: 'handoff-beta' }))?.text).toMatch(/handoff off/)
    expect((await ui.find({ key: 'default-level' }))?.text).toMatch(/L2/)
    expect((await ui.find({ key: 'default-handoff' }))?.text).toMatch(/on/)
    for (const k of ['commit-alpha', 'merge-alpha', 'review-alpha', 'go-alpha']) expect(await ui.find({ key: k })).toBeTruthy()
    await ui.unmount()
  }
})

test('an L button moves the session to the next level with `oke level`, handoff and go call theirs', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } },
               rows: [row('alpha', 'working', { level: 3 }), row('beta', 'working', { level: 1 })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'level-alpha' })
  await ui.press({ key: 'level-beta' })
  await ui.press({ key: 'handoff-alpha' })
  await ui.press({ key: 'default-level' })
  await ui.press({ key: 'default-handoff' })
  await ui.press({ key: 'go-beta' })
  const args = okeArgs(runs)
  expect(args).toContain('level alpha 1')
  expect(args).toContain('level beta 2')
  expect(args).toContain('handoff alpha on')
  expect(args).toContain('level --default 2')
  expect(args).toContain('handoff --default on')
  expect(args).toContain('attach beta')
  await ui.unmount()
})

test('a macro button sends its words with `oke send --macro`', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } }, rows: [row('alpha', 'done')] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'commit-alpha' })
  await ui.press({ key: 'merge-alpha' })
  await ui.press({ key: 'review-alpha' })
  const sends = runs.filter(r => r.argv[2] === 'send').map(r => r.argv.slice(2))
  expect(sends).toEqual([
    ['send', 'alpha', '--macro', '--from', 'user', '--', 'Commit this.'],
    ['send', 'alpha', '--macro', '--from', 'user', '--', 'Merge this.'],
    ['send', 'alpha', '--macro', '--from', 'user', '--', 'Get a code review of this.'],
  ])
  await ui.unmount()
})

test('a session turning waiting or stopped notifies once', async ($, on) => {
  const runs: Run[] = []
  const notes: string[] = []
  on('ui.notify', (_: any, e: any) => {
    notes.push(JSON.stringify(e))
    return { value: { isSent: true as const, channel: 'terminal_bell' as const } }
  })
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } },
               rows: [row('alpha', 'working'), row('beta', 'waiting')] }
  const clock = await opened($, on, runs)
  expect(notes.length).toBe(0)  // what already waited when the board first looked: no notification
  boardNow = { ...boardNow, rows: [row('alpha', 'waiting', { line: 'Which color?' }), row('beta', 'waiting')] }
  await clock.advance(10_000)
  await clock.advance(10_000)  // still waiting: no second one
  expect(notes.filter(n => n.includes('alpha')).length).toBe(1)
  expect(notes[0]).toContain('Which color?')
  expect(notes[0]).toContain('"title":"OKe"')
  boardNow = { ...boardNow, rows: [row('alpha', 'stopped'), row('beta', 'waiting')] }
  await clock.advance(10_000)
  expect(notes.filter(n => n.includes('alpha')).length).toBe(2)
  expect(notes.filter(n => n.includes('beta')).length).toBe(0)
})

test('when OKe cannot tell what runs, the board says unknown and a waiting session does not notify again', async ($, on) => {
  const runs: Run[] = []
  const notes: string[] = []
  on('ui.notify', (_: any, e: any) => {
    notes.push(JSON.stringify(e))
    return { value: { isSent: true as const, channel: 'terminal_bell' as const } }
  })
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } }, rows: [row('alpha', 'working')] }
  const clock = await opened($, on, runs)
  boardNow = { ...boardNow, rows: [row('alpha', 'waiting', { line: 'Which?' })] }
  await clock.advance(10_000)
  expect(notes.length).toBe(1)
  boardNow = { header: { orchestrator: 'unknown', defaults: { level: 1, handoff: false } },
               rows: [row('alpha', 'unknown', { warning: 'uncommitted changes after the macro:\n M a' })] }
  await clock.advance(10_000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const texts = (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))
  expect(texts.some(t => /orchestrator \?/.test(t))).toBe(true)
  expect(texts.some(t => /unknown/.test(t))).toBe(true)
  expect(texts.some(t => /uncommitted changes/.test(t))).toBe(true)
  await ui.unmount()
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } },
               rows: [row('alpha', 'waiting', { line: 'Which?' })] }
  await clock.advance(10_000)
  expect(notes.length).toBe(1)  // still the same wait: an unknown look in between is no change
})

test('the board shows the state the runtime reports: an idle session ending with a question does not notify', async ($, on) => {
  const runs: Run[] = []
  const notes: string[] = []
  on('ui.notify', (_: any, e: any) => {
    notes.push(JSON.stringify(e))
    return { value: { isSent: true as const, channel: 'terminal_bell' as const } }
  })
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } }, rows: [row('alpha', 'working')] }
  const clock = await opened($, on, runs)
  boardNow = { ...boardNow, rows: [row('alpha', 'idle', { line: 'Shall I go on?' })] }
  await clock.advance(10_000)
  expect(notes.length).toBe(0)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const texts = (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))
  expect(texts.some(t => /idle/.test(t))).toBe(true)
  expect(texts.some(t => /Shall I go on\?/.test(t))).toBe(true)
  await ui.unmount()
  boardNow = { ...boardNow, rows: [row('alpha', 'blocked')] }  // at a dialog: the person is needed
  await clock.advance(10_000)
  expect(notes.length).toBe(1)
  expect(notes[0]).toContain('blocked')
})

test('a new guess notifies once, with the answer', async ($, on) => {
  const runs: Run[] = []
  const notes: string[] = []
  on('ui.notify', (_: any, e: any) => {
    notes.push(JSON.stringify(e))
    return { value: { isSent: true as const, channel: 'terminal_bell' as const } }
  })
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 3, handoff: false } },
               rows: [row('alpha', 'working', { guesses: 1, last_answer: 'guess: Blue' })] }
  const clock = await opened($, on, runs)
  expect(notes.length).toBe(0)  // a guess already there at the first look: no notification
  boardNow = { ...boardNow, rows: [row('alpha', 'working', { guesses: 2, last_answer: 'guess: Decimal ROUND_HALF_UP' })] }
  await clock.advance(10_000)
  await clock.advance(10_000)
  expect(notes.length).toBe(1)
  expect(notes[0]).toContain('guessed')
  expect(notes[0]).toContain('Decimal ROUND_HALF_UP')
})

test('a session that joins after the first look already waiting notifies; the first look never does', async ($, on) => {
  const runs: Run[] = []
  const notes: string[] = []
  on('ui.notify', (_: any, e: any) => {
    notes.push(JSON.stringify(e))
    return { value: { isSent: true as const, channel: 'terminal_bell' as const } }
  })
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } }, rows: [row('alpha', 'stopped')] }
  const clock = await opened($, on, runs)
  expect(notes.length).toBe(0)
  boardNow = { ...boardNow, rows: [row('alpha', 'stopped'), row('gamma', 'waiting', { line: 'Go on?' })] }
  await clock.advance(10_000)
  await clock.advance(10_000)
  expect(notes.filter(n => n.includes('gamma')).length).toBe(1)
  expect(notes.filter(n => n.includes('alpha')).length).toBe(0)
})

test('the open board looks every 10 s', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: { orchestrator: 'alive', defaults: { level: 1, handoff: false } }, rows: [] }
  const clock = await opened($, on, runs)
  const looks = () => runs.filter(r => r.argv[2] === 'board').length
  const first = looks()
  await clock.advance(30_000)
  expect(looks()).toBe(first + 3)
})

test('a session that never opened the board looks only when work.json names it the orchestrator', async ($, on) => {
  const runs: Run[] = []
  const clock = mock.clock(on)
  mock.env(on, { OKE_HOME: 'C:/oke' })
  engine(on, runs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const looks = () => runs.filter(r => r.argv[2] === 'board').length
  await clock.advance(30_000)
  expect(looks()).toBe(0)
  workJson = JSON.stringify({ orchestrator: { session: 'sid-1' } })
  try {
    await clock.advance(20_000)
    expect(looks()).toBe(2)
  } finally {
    workJson = null
  }
})
