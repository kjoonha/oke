import { expect, mock, test } from 'claude-code/testing'

import { bandLine, cellsOf, framesOf, MASCOTS } from './band'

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
const info = (more: Record<string, any> = {}) =>
  ({ role: 'work', name: 'login-fix', adopted: true, state: 'watching', before: true, after: false, watched: 0,
     size: 'medium', mascot: 'cat', ...more })
const OUTSIDE = info({ role: null, name: null, adopted: false, state: null })
let sidNow = 'sid-1'  // what $.session.id() answers: a /clear changes it
let bandNow: any = OUTSIDE  // what `oke band --json` answers: no OKe session unless a test says

/** `oke board --json` answers `boardNow`, `oke band --json` `bandNow`, `oke where --json` the work.json path; every
 * other oke.py call `{}`. */
function engine(on: any, runs: Run[], renames: string[] = []) {
  bandNow = OUTSIDE
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv })
    const args = e.argv.slice(2)
    const out = args[0] === 'board' ? boardNow : args[0] === 'band' ? bandNow : args[0] === 'attach' ? 'claude attach beta'
      : args[0] === 'where' ? { home: 'C:\\oke', work: 'C:\\oke\\work.json', ...NAMES } : {}
    return { value: { exitCode: 0, stdout: typeof out === 'string' ? out : JSON.stringify(out), stderr: '' } }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('command.run', (_: any, e: any) => {
    if (e.command === 'rename') renames.push(e.args)
    return renameHangs ? new Promise(() => {}) : { text: '' }
  })
  on('session.id', () => ({ value: sidNow }))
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

const BAND = {
  plugin: 'oke', component: 'AbovePrompt',
  props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 20, bodyColumns: 80,
           scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as const
const bandRuns = (runs: Run[]) => runs.filter(r => r.argv[2] === 'band').length

/** A session started with `now` as its band, and one tick gone. */
async function banded($: any, on: any, runs: Run[], now: any, renames: string[] = []) {
  const clock = mock.clock(on)
  engine(on, runs, renames)
  bandNow = now
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(10_000)
  return clock
}

const texts = async (ui: any) => (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))

test("the band draws the work session's line and raster", async ($, on) => {
  const runs: Run[] = []
  await banded($, on, runs, info())
  expect(okeArgs(runs)).toContain('band --session sid-1 --json')
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  const raster = await ui.find({ type: 'Raster' })
  expect(raster?.key).toBe('oke-band')
  expect(raster?.props.columns).toBe(6)
  expect(raster?.props.rows).toBe(3)
  expect(await texts(ui)).toContain('login-fix ♫ orchestrator watching · before on · after off')
  await ui.unmount()
})

const LINES: [Record<string, any>, string][] = [
  [{ before: false, after: true }, 'login-fix ♫ orchestrator watching · before off · after on'],
  [{ state: 'resting' }, 'login-fix ☾ yours (switches off)'],
  [{ state: 'unwatched' }, 'login-fix ✗ no orchestrator watching'],
  [{ role: 'orchestrator', name: 'oke-orchestrator', watched: 3 }, 'oke-orchestrator ♫ watching · 3 sessions switched on'],
  [{ role: 'orchestrator', name: 'oke-orchestrator', watched: 1 }, 'oke-orchestrator ♫ watching · 1 session switched on'],
  [{ role: 'orchestrator', name: 'oke-orchestrator', state: 'resting' }, 'oke-orchestrator ☾ no session switched on'],
  [{ role: 'orchestrator', name: 'oke-orchestrator', state: 'unwatched' }, 'oke-orchestrator ✗ not watching'],
]
for (const [more, line] of LINES) {
  test(`the band line: ${line}`, () => {
    expect(bandLine(info(more) as any)).toBe(line)
  })
}

test('the raster takes the mascot\'s size: small, large, and another mascot', async ($, on) => {
  const runs: Run[] = []
  const clock = await banded($, on, runs, info({ size: 'small' }))
  let ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Raster' }))?.props).toMatchObject({ columns: 5, rows: 2 })
  await ui.unmount()
  bandNow = info({ size: 'medium', mascot: 'heart' })
  await clock.advance(10_000)
  ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Raster' }))?.props).toMatchObject({ columns: 7, rows: 3 })
  await ui.unmount()
  bandNow = info({ size: 'large', role: 'orchestrator', state: 'resting' })
  await clock.advance(10_000)
  ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Raster' }))?.props).toMatchObject({ columns: 8, rows: 4 })
  await ui.unmount()
})

test('no band outside OKe and a slow poll', async ($, on) => {
  const runs: Run[] = []
  const clock = await banded($, on, runs, OUTSIDE)
  await clock.advance(40_000)  // five ticks in all
  expect(bandRuns(runs)).toBe(1)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Raster' })).toBeFalsy()
  expect(await texts(ui)).toEqual([])
  await ui.unmount()
  await clock.advance(10_000)  // the sixth asks again
  expect(bandRuns(runs)).toBe(2)
})

test('band off draws nothing', async ($, on) => {
  const runs: Run[] = []
  await banded($, on, runs, info({ size: 'off' }))
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await ui.find({ type: 'Raster' })).toBeFalsy()
  expect(await texts(ui)).toEqual([])
  await ui.unmount()
})

test('a survey has the band to itself', async ($, on) => {
  const runs: Run[] = []
  await banded($, on, runs, info())
  const ui = await $.ui.mount({ ...BAND, props: { ...BAND.props, hasSurvey: true }, surface: 'terminal' })
  expect(await ui.find({ type: 'Raster' })).toBeFalsy()
  expect(await texts(ui)).toEqual([])
  await ui.unmount()
})

test('desktop draws the line alone', async ($, on) => {
  const runs: Run[] = []
  await banded($, on, runs, info({ state: 'resting' }))
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Raster' })).toBeFalsy()
  expect(await texts(ui)).toContain('login-fix ☾ yours (switches off)')
  await ui.unmount()
})

test('an adopted session takes its name once', async ($, on) => {
  const runs: Run[] = []
  const renames: string[] = []
  const clock = await banded($, on, runs, info(), renames)
  await clock.advance(10_000)
  expect(renames).toEqual(['login-fix'])
})

test('a work session OKe started keeps the name it has', async ($, on) => {
  const runs: Run[] = []
  const renames: string[] = []
  const clock = await banded($, on, runs, info({ adopted: false }), renames)
  await clock.advance(10_000)
  expect(renames).toEqual([])
})

test('the band animates', async ($, on) => {
  const runs: Run[] = []
  const blits: any[] = []
  on('ui.blit', (_: any, e: any) => {
    blits.push(e)
    return { value: {} }
  })
  const clock = await banded($, on, runs, info())
  const ui = await $.ui.mount({ ...BAND, props: { ...BAND.props, isWorking: true }, surface: 'terminal' })
  await clock.advance(400)
  expect(blits.length).toBeGreaterThan(0)
  expect(blits[0].key).toBe('oke-band')
  expect(typeof blits[0].cells).toBe('string')
  await ui.unmount()
})

/** Every `ui.blit` the mod sends. */
function blitted(on: any): any[] {
  const blits: any[] = []
  on('ui.blit', (_: any, e: any) => {
    blits.push(e)
    return { value: {} }
  })
  return blits
}

test('an idle band bobs at half speed', async ($, on) => {
  const runs: Run[] = []
  const blits = blitted(on)
  const clock = await banded($, on, runs, info())
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await clock.advance(400)
  expect(blits.length).toBe(0)
  await clock.advance(400)
  expect(blits.length).toBe(1)
  await clock.advance(1600)
  expect(blits.length).toBe(3)
  await ui.unmount()
})

test('no blit once the band passes: off, then no OKe session', async ($, on) => {
  const runs: Run[] = []
  const blits = blitted(on)
  const clock = await banded($, on, runs, info())
  const ui = await $.ui.mount({ ...BAND, props: { ...BAND.props, isWorking: true }, surface: 'terminal' })
  await clock.advance(400)
  expect(blits.length).toBe(1)
  for (const now of [info({ size: 'off' }), OUTSIDE]) {
    bandNow = now
    await clock.advance(10_000)
    expect(await ui.find({ type: 'Raster' })).toBeFalsy()
    const was = blits.length
    await clock.advance(2000)
    expect(blits.length).toBe(was)
    if (now === OUTSIDE) break  // asked again only a minute later
    bandNow = info()
    await clock.advance(10_000)  // back: it bobs again
    expect(await ui.find({ type: 'Raster' })).toBeTruthy()
    const back = blits.length
    await clock.advance(400)
    expect(blits.length).toBe(back + 1)
  }
  await ui.unmount()
})

test('an unchanged band is not written again', async ($, on) => {
  const runs: Run[] = []
  const sets: any[] = []
  on('state.set', (_: any, e: any, next: any) => {
    if (e.key === 'band') sets.push(e.value)
    return next(e)
  })
  const clock = await banded($, on, runs, info())
  await clock.advance(30_000)
  expect(bandRuns(runs)).toBeGreaterThanOrEqual(4)
  expect(sets.length).toBe(1)
  bandNow = info({ state: 'resting' })
  await clock.advance(10_000)
  expect(sets.length).toBe(2)
})

test('/oke:adopt asks for the band every tick during its turn and once as it ends', async ($, on) => {
  const runs: Run[] = []
  const renames: string[] = []
  on('prompt.submit', (_: any, e: any) => ({ text: e.text }))
  on('turn.complete', (_: any, e: any) => ({ text: e.answer }))
  const clock = await banded($, on, runs, OUTSIDE, renames)
  expect(bandRuns(runs)).toBe(1)
  await $.prompt.submit({ text: '/oke:adopt login-fix', wait: false } as any)
  await clock.advance(10_000)
  expect(bandRuns(runs)).toBe(2)  // no slow poll while it adopts
  bandNow = info()
  await $.turn.complete({ answer: 'Adopted.', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' } as any)
  await clock.advance(1)  // the ask reads the session's id first
  expect(bandRuns(runs)).toBe(3)  // as the turn ends, not a minute later
  await clock.advance(1000)  // the ask that turn's end started settles: the name follows
  expect(renames).toEqual(['login-fix'])
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await texts(ui)).toContain('login-fix ♫ orchestrator watching · before on · after off')
  await ui.unmount()
})

test('/oke:orchestrate shows the band as its turn ends, not a minute later', async ($, on) => {
  const runs: Run[] = []
  on('prompt.submit', (_: any, e: any) => ({ text: e.text }))
  on('turn.complete', (_: any, e: any) => ({ text: e.answer }))
  const clock = await banded($, on, runs, OUTSIDE, [])
  await $.prompt.submit({ text: '/oke:orchestrate', wait: false } as any)
  await clock.advance(10_000)
  expect(bandRuns(runs)).toBe(2)
  await $.turn.complete({ answer: 'Watching.', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' } as any)
  await clock.advance(1)  // the ask reads the session's id first
  expect(bandRuns(runs)).toBe(3)
  await clock.advance(1000)  // the ask that turn's end started settles
})

test('after a /clear the band asks for the new session id', async ($, on) => {
  const runs: Run[] = []
  sidNow = 'sid-1'
  const clock = await banded($, on, runs, info())
  sidNow = 'sid-2'  // /clear: the process goes on under a new id, no session.start
  await clock.advance(10_000)
  expect(okeArgs(runs)).toContain('band --session sid-2 --json')
  sidNow = 'sid-1'
})

const ROWS = { small: 4, medium: 6, large: 8 } as const
for (const [mascot, sizes] of Object.entries(MASCOTS)) {
  test(`${mascot}: each size two frames of one shape, near square, only known pixels`, () => {
    for (const [size, frames] of Object.entries(sizes)) {
      const width = frames[0][0]!.length
      expect(frames.length).toBe(2)
      for (const frame of frames) {
        expect(frame.length).toBe(ROWS[size as keyof typeof ROWS])
        for (const line of frame) {
          expect(line.length).toBe(width)
          expect(/^[.ckwmoygtbsv]+$/.test(line)).toBe(true)
        }
      }
      expect(width <= frames[0].length + 1 && width >= frames[0].length).toBe(true)
    }
  })
}

test('an unknown mascot draws the cat', () => {
  expect(framesOf('dragon', 'medium')).toBe(MASCOTS.cat.medium)
})

test('a mascot keeps its own colors, and an unknown one takes the cat\'s', () => {
  const words = (b64: string) => new Uint32Array(Uint8Array.from(atob(b64), c => c.charCodeAt(0)).buffer)
  const heart = words(cellsOf(['cc', 'cc'], 'heart'))
  expect([heart[1], heart[2]]).toEqual([0xff4d6d, 0xff4d6d])
  expect(cellsOf(['cc', 'cc'], 'dragon')).toBe(cellsOf(['cc', 'cc'], 'cat'))
  expect(cellsOf(['cc', 'cc'], 'heart')).not.toBe(cellsOf(['cc', 'cc'], 'star'))
})
