import { expect, mock, test } from 'claude-code/testing'

type Run = { argv: readonly string[] }

const row = (name: string, state: string, more: Record<string, any> = {}) =>
  ({ name, state, waiting_for: null, message: '', line: '', held: null, before: false, after: false,
     orchestrator_said: null, runtime: 'herdr', ...more })
const head = (more: Record<string, any> = {}) =>
  ({ orchestrator: 'alive', watching: true, defaults: { before: false, after: false }, ...more })

let boardNow: any = { header: head(), rows: [] }
let workJson: string | null = null  // what fs.read finds at work.json
// the names `oke where --json` gives: the mod keeps no copy of its own
const NAMES = { orchestrator_name: 'orch-from-cli', former_name: 'former-from-cli' }
let renameHangs = false  // a rename waits for the session to go idle: here it never does

/** `oke board --json` answers `boardNow`, `oke where --json` the work.json path; every other oke.py call `{}`. */
function engine(on: any, runs: Run[], renames: string[] = []) {
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv })
    const args = e.argv.slice(2)
    const out = args[0] === 'board' ? boardNow : args[0] === 'attach' ? 'claude attach beta'
      : args[0] === 'where' ? { home: 'C:\\oke', work: 'C:\\oke\\work.json', ...NAMES } : {}
    return { value: { exitCode: 0, stdout: typeof out === 'string' ? out : JSON.stringify(out), stderr: '' } }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('command.run', (_: any, e: any) => {
    if (e.command === 'rename') renames.push(e.args)
    return renameHangs ? new Promise(() => {}) : { text: '' }
  })
  on('session.id', () => ({ value: 'sid-1' }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('fs.exists', () => ({ value: false }))
  on('fs.read', (_: any, e: any) => (workJson !== null && /oke[\\/]work\.json$/.test(String(e.path))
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
  engine(on, runs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const out: any = await $.command.run({ command: 'oke:board' } as any)
  expect(out.text).toBe('OKe board opened.')
  return clock
}

function notes(on: any): string[] {
  const got: string[] = []
  on('ui.notify', (_: any, e: any) => {
    got.push(JSON.stringify(e))
    return { value: { isSent: true as const, channel: 'terminal_bell' as const } }
  })
  return got
}

test('the board draws one row per session: state as reported, last message, held, orchestrator, switches, go', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head({ orchestrator: 'none', watching: false, defaults: { before: true, after: false } }), rows: [
    row('alpha', 'waiting', { waiting_for: 'permission prompt', held: 'Bash wants permission', before: true,
                              orchestrator_said: 'Approved.' }),
    row('beta', 'idle', { message: 'Design written.\n\nDo you approve this design?', line: 'Do you approve this design?',
                          after: true }),
  ] }
  await opened($, on, runs)
  expect(okeArgs(runs)).toContain('board --json')
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    const texts = (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))
    const has = (re: RegExp) => texts.some(t => re.test(t))
    expect(has(/no orchestrator/)).toBe(true)
    expect(has(/waiting \(permission prompt\)/)).toBe(true)
    expect(has(/held: Bash wants permission/)).toBe(true)
    expect(has(/orchestrator: Approved\./)).toBe(true)
    expect(has(/idle/)).toBe(true)
    expect(has(/Design written\.\n\nDo you approve this design\?/)).toBe(true)  // the whole message, as it is
    expect((await ui.find({ key: 'before-alpha' }))?.text).toMatch(/before on/)
    expect((await ui.find({ key: 'after-alpha' }))?.text).toMatch(/after off/)
    expect((await ui.find({ key: 'after-beta' }))?.text).toMatch(/after on/)
    expect((await ui.find({ key: 'default-before' }))?.text).toMatch(/before on/)
    expect((await ui.find({ key: 'default-after' }))?.text).toMatch(/after off/)
    expect((await ui.find({ key: 'go-alpha' }))?.text).toMatch(/go to session/)
    for (const k of ['commit-alpha', 'level-alpha', 'handoff-alpha']) expect(await ui.find({ key: k })).toBeFalsy()
    await ui.unmount()
  }
})

test('the switch buttons flip with `oke switch`; go runs `oke attach` and shows its hint', async ($, on) => {
  const runs: Run[] = []
  const toasts: string[] = []
  on('ui.toast', (_: any, e: any) => {
    toasts.push(JSON.stringify(e))
    return { value: undefined }
  })
  boardNow = { header: head({ defaults: { before: false, after: true } }),
               rows: [row('alpha', 'busy', { before: true }), row('beta', 'idle', { runtime: 'bg' })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'before-alpha' })
  await ui.press({ key: 'after-beta' })
  await ui.press({ key: 'default-before' })
  await ui.press({ key: 'default-after' })
  await ui.press({ key: 'go-beta' })
  const args = okeArgs(runs)
  expect(args).toContain('switch alpha before off')
  expect(args).toContain('switch beta after on')
  expect(args).toContain('switch --default before on')
  expect(args).toContain('switch --default after off')
  expect(args).toContain('attach beta')
  expect(toasts.some(t => t.includes('claude attach beta'))).toBe(true)
  await ui.unmount()
})

test('a session turning waiting or stopped notifies once; idle does not', async ($, on) => {
  const runs: Run[] = []
  const got = notes(on)
  boardNow = { header: head(), rows: [row('alpha', 'busy'), row('beta', 'waiting')] }
  const clock = await opened($, on, runs)
  expect(got.length).toBe(0)  // what already waited when the board first looked: no notification
  boardNow = { ...boardNow, rows: [row('alpha', 'idle', { line: 'Shall I go on?' }), row('beta', 'waiting')] }
  await clock.advance(10_000)
  expect(got.length).toBe(0)
  boardNow = { ...boardNow, rows: [row('alpha', 'waiting', { waiting_for: 'input needed' }), row('beta', 'waiting')] }
  await clock.advance(10_000)
  await clock.advance(10_000)  // still waiting: no second one
  expect(got.filter(n => n.includes('alpha')).length).toBe(1)
  expect(got[0]).toContain('input needed')
  expect(got[0]).toContain('"title":"OKe"')
  boardNow = { ...boardNow, rows: [row('alpha', 'stopped'), row('beta', 'waiting')] }
  await clock.advance(10_000)
  expect(got.filter(n => n.includes('alpha')).length).toBe(2)
  expect(got.filter(n => n.includes('beta')).length).toBe(0)
})

test('when OKe cannot tell what runs, the board says so and a waiting session does not notify again', async ($, on) => {
  const runs: Run[] = []
  const got = notes(on)
  boardNow = { header: head(), rows: [row('alpha', 'busy')] }
  const clock = await opened($, on, runs)
  boardNow = { ...boardNow, rows: [row('alpha', 'waiting')] }
  await clock.advance(10_000)
  expect(got.length).toBe(1)
  boardNow = { header: head({ orchestrator: 'unknown' }), rows: [row('alpha', 'unknown')] }
  await clock.advance(10_000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const texts = (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))
  expect(texts.some(t => /orchestrator \?/.test(t))).toBe(true)
  expect(texts.some(t => /unknown/.test(t))).toBe(true)
  await ui.unmount()
  boardNow = { header: head(), rows: [row('alpha', 'waiting')] }
  await clock.advance(10_000)
  expect(got.length).toBe(1)  // still the same wait: an unknown look in between is no change
})

test('a session that joins after the first look already waiting notifies; the first look never does', async ($, on) => {
  const runs: Run[] = []
  const got = notes(on)
  boardNow = { header: head(), rows: [row('alpha', 'stopped')] }
  const clock = await opened($, on, runs)
  expect(got.length).toBe(0)
  boardNow = { ...boardNow, rows: [row('alpha', 'stopped'), row('gamma', 'waiting')] }
  await clock.advance(10_000)
  await clock.advance(10_000)
  expect(got.filter(n => n.includes('gamma')).length).toBe(1)
  expect(got.filter(n => n.includes('alpha')).length).toBe(0)
})

test('the open board looks every 10 s', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [] }
  const clock = await opened($, on, runs)
  const looks = () => runs.filter(r => r.argv[2] === 'board').length
  const first = looks()
  await clock.advance(30_000)
  expect(looks()).toBe(first + 3)
})

test('the orchestrator looks with the board closed, takes the name and gives it up when replaced', async ($, on) => {
  const runs: Run[] = []
  const renames: string[] = []
  const clock = mock.clock(on)
  engine(on, runs, renames)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const looks = () => runs.filter(r => r.argv[2] === 'board').length
  await clock.advance(30_000)
  expect(looks()).toBe(0)
  expect(renames).toEqual([])
  expect(runs.filter(r => r.argv[2] === 'where').length).toBe(1)  // the path is asked once
  workJson = JSON.stringify({ orchestrator: { session: 'sid-1' } })
  try {
    await clock.advance(20_000)
    expect(looks()).toBe(2)
    expect(renames).toEqual(['orch-from-cli'])  // once, not at every look
    workJson = JSON.stringify({ orchestrator: { session: 'sid-2' } })
    await clock.advance(20_000)
    expect(looks()).toBe(2)
    expect(renames).toEqual(['orch-from-cli', 'former-from-cli'])
  } finally {
    workJson = null
  }
})

test('a long message folds to its last line and unfolds again', async ($, on) => {
  const runs: Run[] = []
  const long = Array.from({ length: 30 }, (_, i) => `line ${i + 1} ${'x'.repeat(100)}`).join('\n')
  boardNow = { header: head(), rows: [row('alpha', 'idle', { message: long, line: 'line 30' })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const texts = async () => (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))
  expect((await texts()).some(t => t.includes('line 1 x') && t.includes('line 30 x'))).toBe(true)
  await ui.press({ key: 'fold-alpha' })
  expect((await texts()).some(t => t.includes('line 1 x'))).toBe(false)
  expect((await texts()).some(t => t.includes('line 30'))).toBe(true)
  await ui.press({ key: 'fold-alpha' })
  expect((await texts()).some(t => t.includes('line 1 x'))).toBe(true)
  await ui.unmount()
})

test('work.json that cannot be read is no change: the name stays', async ($, on) => {
  const runs: Run[] = []
  const renames: string[] = []
  const clock = mock.clock(on)
  engine(on, runs, renames)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  workJson = JSON.stringify({ orchestrator: { session: 'sid-1' } })
  try {
    await clock.advance(10_000)
    expect(renames).toEqual(['orch-from-cli'])
    workJson = '{"orchestrator": {"sess'  // caught mid-write
    await clock.advance(30_000)
    expect(renames).toEqual(['orch-from-cli'])
  } finally {
    workJson = null
  }
})

test('a rename waiting for the session to go idle is not issued again', async ($, on) => {
  const runs: Run[] = []
  const renames: string[] = []
  const clock = mock.clock(on)
  engine(on, runs, renames)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  workJson = JSON.stringify({ orchestrator: { session: 'sid-1' } })
  renameHangs = true
  try {
    await clock.advance(60_000)
    expect(renames).toEqual(['orch-from-cli'])
    expect(runs.filter(r => r.argv[2] === 'board').length).toBeGreaterThan(3)  // the looks go on meanwhile
  } finally {
    workJson = null
    renameHangs = false
  }
})
