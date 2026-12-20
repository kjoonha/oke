import { expect, mock, test } from 'claude-code/testing'

import { bandLine, cellsOf, framesOf, MASCOTS, mascotColor } from './band'
import { themeOf } from './theme'

type Run = { argv: readonly string[], init?: { stdin?: string } }

const row = (name: string, state: string, more: Record<string, any> = {}) =>
  ({ name, state, group: GROUP_OF[state] ?? 'needs_you', waiting_for: null, message: '', line: '', held: null,
     answer: false, ship: false, orchestrator_said: null, said_at: null, runtime: 'herdr', memo: null, diff: false, ...more })
const GROUP_OF: Record<string, string> = { busy: 'working', unknown: 'working', stopped: 'done', idle: 'needs_you',
                                           waiting: 'needs_you' }
const head = (more: Record<string, any> = {}) =>
  ({ orchestrator: 'alive', watching: true, defaults: { answer: false, ship: false }, theme: 'default', mascot: 'cat',
     ...more })

let memoFails = false  // `oke memo` exits 1
let boardNow: any = { header: head(), rows: [] }
let workJson: string | null = null  // what fs.read finds at work.json
// the names `oke where --json` gives: the mod keeps no copy of its own
const NAMES = { orchestrator_name: 'orch-from-cli', former_name: 'former-from-cli' }
let renameHangs = false  // a rename waits for the session to go idle: here it never does
const info = (more: Record<string, any> = {}) =>
  ({ role: 'work', name: 'login-fix', adopted: true, state: 'watching', answer: true, ship: false, watched: 0,
     size: 'medium', mascot: 'cat', ...more })
const OUTSIDE = info({ role: null, name: null, adopted: false, state: null })
let sidNow = 'sid-1'  // what $.session.id() answers: a /clear changes it
let bandNow: any = OUTSIDE  // what `oke band --json` answers: no OKe session unless a test says

/** `oke board --json` answers `boardNow`, `oke band --json` `bandNow`, `oke where --json` the work.json path; every
 * other oke.py call `{}`. */
function engine(on: any, runs: Run[], renames: string[] = []) {
  bandNow = OUTSIDE
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv, init: e.init ?? (e as any) })
    const args = e.argv.slice(2)
    if (args[0] === 'memo' && memoFails) return { value: { exitCode: 1, stdout: '', stderr: 'oke: too long' } }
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

const textsOf = async (ui: any) => (await ui.findAll({ type: 'Text' })).map((t: any) => String(t.text))

test('the board groups sessions by whose turn it is: needs you, for the orchestrator, working, done', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [
    row('alpha', 'busy', { answer: true }),
    row('beta', 'idle', { message: 'Bumped 14 packages.\n\nMerge, PR or leave it?', line: 'Merge, PR or leave it?' }),
    row('gamma', 'waiting', { group: 'orchestrator', waiting_for: 'permission prompt', held: 'Bash: npm install x',
                              answer: true }),
    row('delta', 'stopped'),
  ] }
  await opened($, on, runs)
  expect(okeArgs(runs)).toContain('board --json')
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    const texts = await textsOf(ui)
    const at = (re: RegExp) => texts.findIndex(t => re.test(t))
    // the sections in order, each above its sessions
    const order = [/^NEEDS YOU$/, /^beta$/, /^FOR THE ORCHESTRATOR$/, /^gamma$/, /^WORKING$/, /^alpha$/, /^DONE$/,
                   /^delta$/].map(at)
    expect(order.every(i => i >= 0)).toBe(true)
    expect([...order].sort((x, y) => x - y)).toEqual(order)
    expect(at(/1 needs you · 1 for the orchestrator · 1 working/)).toBeGreaterThanOrEqual(0)
    expect(at(/^ ?watching ?$/)).toBeGreaterThanOrEqual(0)
    expect(at(/^\? Bash: npm install x$/)).toBeGreaterThanOrEqual(0)  // a held popup says what it asks
    expect(at(/orchestrator is answering/)).toBeGreaterThanOrEqual(0)
    expect(at(/^Merge, PR or leave it\?$/)).toBeGreaterThanOrEqual(0)  // closed: the last line only
    expect(at(/Bumped 14 packages/)).toBe(-1)
    expect(at(/^ ?yours ?$/)).toBeGreaterThanOrEqual(0)  // both switches off
    expect(at(/^ ?answer ?$/)).toBeGreaterThanOrEqual(0)
    // one button a row (go for a session that needs you), the switches only when a row is open
    expect((await ui.find({ key: 'go-beta' }))?.text).toMatch(/go/)
    expect(await ui.find({ key: 'open-alpha' })).toBeTruthy()
    for (const k of ['answer-alpha', 'ship-alpha', 'default-answer', 'fold-alpha']) expect(await ui.find({ key: k })).toBeFalsy()
    await ui.unmount()
  }
})

test('an empty group is not drawn; an empty board says what to do', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [row('alpha', 'busy')] }
  await opened($, on, runs)
  let ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  let texts = await textsOf(ui)
  expect(texts.some(t => /^NEEDS YOU$|^DONE$|^FOR THE ORCHESTRATOR$/.test(t))).toBe(false)
  await ui.unmount()
  boardNow = { header: head(), rows: [] }
  await $.command.run({ command: 'oke:board' } as any)
  ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  texts = await textsOf(ui)
  expect(texts.some(t => /No work sessions yet/.test(t))).toBe(true)
  expect(texts.some(t => /\/oke:adopt/.test(t))).toBe(true)
  await ui.unmount()
})

test('opening a row shows its whole message, the orchestrator\'s last word and its buttons; one row at a time', async ($, on) => {
  const runs: Run[] = []
  const long = Array.from({ length: 30 }, (_, i) => `line ${i + 1} ${'x'.repeat(100)}`).join('\n')
  const rows = (saidAt: number | null) => [
    row('alpha', 'busy', { message: long, line: 'line 30', answer: true, orchestrator_said: 'Approved.',
                           said_at: saidAt }),
    row('beta', 'busy', { message: 'beta says', line: 'beta says' }),
  ]
  boardNow = { header: head(), rows: rows(null) }
  const clock = await opened($, on, runs)
  boardNow = { header: head(), rows: rows(clock.now() / 1000 - 4 * 60) }  // said four minutes ago
  await clock.advance(10_000)  // the next look
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await textsOf(ui)).some(t => t.includes('line 1 x'))).toBe(false)
  await ui.press({ key: 'open-alpha' })
  let texts = await textsOf(ui)
  expect(texts.some(t => t.includes('line 1 x') && t.includes('line 30 x'))).toBe(true)
  expect(texts.some(t => /orchestrator: Approved\. · 4m ago/.test(t))).toBe(true)
  expect((await ui.find({ key: 'answer-alpha' }))?.text).toMatch(/auto-answer on/)
  expect((await ui.find({ key: 'ship-alpha' }))?.text).toMatch(/auto-ship off/)
  expect((await ui.find({ key: 'go-alpha' }))?.text).toMatch(/go to session/)
  await ui.press({ key: 'open-beta' })
  texts = await textsOf(ui)
  expect(texts.some(t => t.includes('line 1 x'))).toBe(false)  // alpha closed as beta opened
  expect(await ui.find({ key: 'answer-alpha' })).toBeFalsy()
  expect(await ui.find({ key: 'answer-beta' })).toBeTruthy()
  await ui.press({ key: 'open-beta' })
  expect(await ui.find({ key: 'answer-beta' })).toBeFalsy()
  await ui.unmount()
})

test('the switch buttons flip with `oke switch`; go runs `oke attach` and shows its hint', async ($, on) => {
  const runs: Run[] = []
  const toasts: string[] = []
  on('ui.toast', (_: any, e: any) => {
    toasts.push(JSON.stringify(e))
    return { value: undefined }
  })
  boardNow = { header: head({ defaults: { answer: false, ship: true } }),
               rows: [row('alpha', 'busy', { answer: true }), row('beta', 'idle', { runtime: 'bg' })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ key: 'defaults' }))?.text).toMatch(/new: off\/on/)
  await ui.press({ key: 'defaults' })
  expect((await ui.find({ key: 'default-answer' }))?.text).toMatch(/auto-answer: off/)
  expect((await ui.find({ key: 'default-ship' }))?.text).toMatch(/auto-ship: on/)
  await ui.press({ key: 'default-answer' })
  await ui.press({ key: 'default-ship' })
  await ui.press({ key: 'open-alpha' })
  await ui.press({ key: 'answer-alpha' })
  await ui.press({ key: 'open-beta' })
  await ui.press({ key: 'ship-beta' })
  await ui.press({ key: 'go-beta' })
  const args = okeArgs(runs)
  expect(args).toContain('switch alpha answer off')
  expect(args).toContain('switch beta ship on')
  expect(args).toContain('switch --default answer on')
  expect(args).toContain('switch --default ship off')
  expect(args).toContain('attach beta')
  expect(toasts.some(t => t.includes('claude attach beta'))).toBe(true)
  await ui.unmount()
})

test('the memo: written in the opened row, several lines, saved whole on Enter', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [row('alpha', 'idle', { memo: 'one\ntwo' }), row('beta', 'idle')] }
  const clock = await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const closed = (await ui.findAll({ type: 'Text' })).find((t: any) => String(t.text).includes('one\ntwo'))
  expect(closed?.props?.maxLines).toBe(2)  // a closed row shows two lines at most
  expect(await ui.find({ key: 'memo-alpha' })).toBeFalsy()
  await ui.press({ key: 'open-alpha' })
  const field = await ui.find({ key: 'memo-alpha' })
  expect(field?.props?.value).toBe('one\ntwo')
  expect(field?.props?.rows).toBe(3)
  const draft = 'check the tests\n\n  둘째 줄 ' + 'x'.repeat(300)
  await ui.input({ key: 'memo-alpha', text: draft, kind: 'change' })
  await clock.advance(10_000)  // the board looks and draws again: what is typed stays
  expect((await ui.find({ key: 'memo-alpha' }))?.props?.value).toBe(draft)
  await ui.press({ key: 'open-beta' })  // another row and back: still there
  expect((await ui.find({ key: 'memo-beta' }))?.props?.value).toBe('')
  await ui.press({ key: 'open-alpha' })
  expect((await ui.find({ key: 'memo-alpha' }))?.props?.value).toBe(draft)
  memoFails = true
  try {
    await ui.input({ key: 'memo-alpha', text: draft })
  } finally {
    memoFails = false
  }
  expect((await ui.find({ key: 'memo-alpha' }))?.props?.value).toBe(draft)  // not saved, not lost
  boardNow = { header: head(), rows: [row('alpha', 'idle', { memo: 'saved' }), row('beta', 'idle')] }
  await ui.input({ key: 'memo-alpha', text: draft })
  const run = runs.filter(r => r.argv[2] === 'memo').at(-1)!
  expect(run.argv.slice(2)).toEqual(['memo', 'alpha', '--file', '-'])
  expect(run.init?.stdin).toBe(draft)  // never through the command line
  expect((await ui.find({ key: 'memo-alpha' }))?.props?.value).toBe('saved')  // the board's again
  await ui.unmount()
})

test('the theme colors the board; plain, or a terminal with no color, uses none', async ($, on) => {
  const runs: Run[] = []
  const colorsOf = async (ui: any) => (await ui.findAll({ type: 'Text' })).flatMap((t: any) =>
    [t.props?.color, t.props?.backgroundColor].filter(Boolean))
  boardNow = { header: head({ theme: 'claude' }), rows: [row('alpha', 'busy', { answer: true })] }
  await opened($, on, runs)
  let ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await colorsOf(ui)).toContain('#d97757')
  expect(await ui.find({ type: 'Raster' })).toBeTruthy()  // the mascot heads the board
  await ui.unmount()
  boardNow = { header: head({ theme: 'mascot', mascot: 'slime' }), rows: [row('alpha', 'busy', { answer: true })] }
  await $.command.run({ command: 'oke:board' } as any)
  ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await colorsOf(ui)).toContain(mascotColor('slime'))
  await ui.unmount()
  boardNow = { header: head({ theme: 'plain' }), rows: [row('alpha', 'busy', { answer: true })] }
  await $.command.run({ command: 'oke:board' } as any)
  ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await colorsOf(ui)).toEqual([])
  expect(await ui.find({ type: 'Raster' })).toBeFalsy()
  await ui.unmount()
  boardNow = { header: head({ theme: 'claude' }), rows: [row('alpha', 'busy', { answer: true })] }
  await $.command.run({ command: 'oke:board', presentation: { isColorless: true } } as any)
  ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await colorsOf(ui)).toEqual([])
  await ui.unmount()
})

test('themes: an unknown name is default, mascot takes the mascot\'s color, a colorless terminal is plain', () => {
  expect(themeOf('neon', 'cat').name).toBe('default')
  expect(themeOf('mascot', 'rocket').accent).toBe(mascotColor('rocket'))
  expect(themeOf('claude', 'cat', true).name).toBe('plain')
  expect(themeOf('plain', 'cat').accent).toBeUndefined()
})

test('OKe raises no notification, whatever a session turns: that is the terminal\'s, Claude Code\'s or herdr\'s', async ($, on) => {
  const runs: Run[] = []
  const got = notes(on)
  boardNow = { header: head(), rows: [row('alpha', 'busy')] }
  const clock = await opened($, on, runs)
  for (const state of ['waiting', 'idle', 'busy', 'stopped']) {
    boardNow = { ...boardNow, rows: [row('alpha', state), row('gamma', 'waiting')] }
    await clock.advance(10_000)
  }
  expect(got).toEqual([])
})

test('when OKe cannot tell what runs, the board says so and keeps its rows', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [row('alpha', 'busy')] }
  const clock = await opened($, on, runs)
  boardNow = { header: head({ orchestrator: 'unknown' }), rows: [row('alpha', 'unknown')] }
  await clock.advance(10_000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const texts = await textsOf(ui)
  expect(texts.some((t: string) => /cannot tell what runs/.test(t))).toBe(true)
  expect(texts.some((t: string) => /^alpha$/.test(t))).toBe(true)
  await ui.unmount()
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

test('the orchestrator takes the name and gives it up when replaced; with the board closed nothing looks', async ($, on) => {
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
    expect(looks()).toBe(0)
    expect(renames).toEqual(['orch-from-cli'])  // once, not at every look
    workJson = JSON.stringify({ orchestrator: { session: 'sid-2' } })
    await clock.advance(20_000)
    expect(looks()).toBe(0)
    expect(renames).toEqual(['orch-from-cli', 'former-from-cli'])
  } finally {
    workJson = null
  }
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
  await $.command.run({ command: 'oke:board' } as any)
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
  expect(await texts(ui)).toContain('login-fix ♫ orchestrator answers · you ship')
  await ui.unmount()
})

const LINES: [Record<string, any>, string][] = [
  [{ answer: false, ship: true }, 'login-fix ♫ you answer · orchestrator ships'],
  [{ state: 'resting' }, 'login-fix ☾ yours: you answer and ship'],
  [{ ship: true }, 'login-fix ♫ orchestrator answers and ships'],
  [{ state: 'unwatched' }, 'login-fix ✗ no orchestrator watching'],
  [{ role: 'orchestrator', name: 'oke-orchestrator', watched: 3 }, 'oke-orchestrator ♫ watching 3 sessions'],
  [{ role: 'orchestrator', name: 'oke-orchestrator', watched: 1 }, 'oke-orchestrator ♫ watching 1 session'],
  [{ role: 'orchestrator', name: 'oke-orchestrator', state: 'resting' }, 'oke-orchestrator ☾ watching no session (all are yours)'],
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
  expect(await texts(ui)).toContain('login-fix ☾ yours: you answer and ship')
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
  expect(await texts(ui)).toContain('login-fix ♫ orchestrator answers · you ship')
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
