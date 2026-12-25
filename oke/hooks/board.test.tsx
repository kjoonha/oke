import { expect, mock, test } from 'claude-code/testing'

import { bandLine, cellsOf, framesOf, MASCOTS } from './band'
import { themeOf } from './theme'

type Run = { argv: readonly string[], init?: { stdin?: string } }

const row = (name: string, state: string, more: Record<string, any> = {}) =>
  ({ name, state, group: GROUP_OF[state] ?? 'needs_you', waiting_for: null, message: '', line: '', held: null,
     answer: false, ship: false, orchestrator_said: null, said_at: null, waiting_since: null, runtime: 'herdr', memo: null, diff: false, overlaps: [], usage: null, ...more })
const GROUP_OF: Record<string, string> = { busy: 'working', unknown: 'working', stopped: 'done', idle: 'needs_you', queued: 'queued',
                                           waiting: 'needs_you' }
const head = (more: Record<string, any> = {}) =>
  ({ diff_tool: 'board', orchestrator: 'alive', watching: true, defaults: { answer: false, ship: false }, theme: 'dark', mascot: 'cat',
     ...more })

let boardSlow: Promise<void> | null = null  // `oke board` answers what it read, once this is done
let diffNow: Record<string, any> = {}  // what `oke diff` answers: to --json, to --patch, to --open (its exit code)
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
let terminalNow: string | null = null  // the background `oke terminal --json` answers
let claudeTheme = 'dark'  // Claude Code's own theme, its /config row
let opens: any[] = []  // every ui.open
let sidNow = 'sid-1'  // what $.session.id() answers: a /clear changes it
let bandNow: any = OUTSIDE  // what `oke band --json` answers: no OKe session unless a test says

/** `oke board --json` answers `boardNow`, `oke band --json` `bandNow`, `oke where --json` the work.json path; every
 * other oke.py call `{}`. */
function engine(on: any, runs: Run[], renames: string[] = []) {
  bandNow = OUTSIDE
  terminalNow = null
  claudeTheme = 'dark'
  opens = []
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv, init: e.init ?? (e as any) })
    const args = e.argv.slice(2)
    if (args[0] === 'memo' && memoFails) return { value: { exitCode: 1, stdout: '', stderr: 'oke: too long' } }
    if (args[0] === 'diff') {
      const what = args.includes('--open') ? 'open' : args.includes('--patch') ? 'patch' : args.includes('--note') ? 'note' : 'summary'
      const got = typeof diffNow[what] === 'function' ? diffNow[what](args) : diffNow[what]
      return { value: typeof got === 'string' ? { exitCode: 1, stdout: '', stderr: got }
        : { exitCode: 0, stdout: JSON.stringify(got ?? {}), stderr: '' } }
    }
    if (args[0] === 'board' && boardSlow) {
      const read = JSON.stringify(boardNow)
      return boardSlow.then(() => ({ value: { exitCode: 0, stdout: read, stderr: '' } }))
    }
    const out = args[0] === 'board' ? boardNow : args[0] === 'band' ? bandNow : args[0] === 'attach' ? 'claude attach beta' : args[0] === 'terminal' ? { background: terminalNow }
      : args[0] === 'where' ? { home: 'C:\\oke', work: 'C:\\oke\\work.json', ...NAMES } : {}
    return { value: { exitCode: 0, stdout: typeof out === 'string' ? out : JSON.stringify(out), stderr: '' } }
  })
  on('ui.open', (_: any, e: any) => { opens.push(e); return { value: { isPlaced: true } } })
  on('config.list', () => ({ value: [{ key: 'theme', label: 'Theme', kind: 'choice', value: claudeTheme, isLocked: false,
    provider: { plugin: 'engine', tier: 'core' } }] }))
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
    // a closed session is hidden until asked for
    expect((await textsOf(ui)).some(t => /^DONE$|^delta$/.test(t))).toBe(false)
    expect((await ui.find({ key: 'closed' }))?.text).toMatch(/show 1 closed/)
    await ui.press({ key: 'closed' })
    expect((await ui.find({ key: 'closed' }))?.text).toMatch(/hide closed/)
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
    await ui.press({ key: 'closed' })
    expect((await textsOf(ui)).some(t => /^delta$/.test(t))).toBe(false)
    await ui.unmount()
  }
})

test('same files, tokens, and a session that waits for another', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [
    row('alpha', 'busy', { overlaps: [{ name: 'beta', files: ['a.py', 'b.py', 'c.py'] }],
                           usage: { out: 45300, in: 1200000, cached: 23000000 } }),
    row('beta', 'queued', { line: 'starts once alpha is merged' }),
    row('gamma', 'queued', { group: 'needs_you', line: 'zeta ended before its work was merged' }),
  ] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  let texts = await textsOf(ui)
  for (const t of ['WAITING FOR ANOTHER', 'starts once alpha is merged', 'same files as beta: a.py, b.py +1']) {
    expect(texts).toContain(t)
  }
  expect(texts.some(t => /1 needs you · 1 working · 1 waiting for another/.test(t))).toBe(true)
  expect(texts.some(t => /tokens written/.test(t))).toBe(false)  // only in an opened row
  expect(await ui.find({ key: 'go-gamma' })).toBeFalsy()  // there is no session to go to
  await ui.press({ key: 'open-alpha' })
  texts = await textsOf(ui)
  expect(texts).toContain('45k tokens written, 1.2M read (+23M from the cache)')
  expect(texts).toContain('same files as beta: a.py, b.py +1')
  await ui.press({ key: 'open-beta' })
  expect(await ui.find({ key: 'go-beta' })).toBeFalsy()
  expect(await ui.find({ key: 'answer-beta' })).toBeTruthy()  // its switches can be set before it starts
  await ui.unmount()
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

test('a session that needs you says how long it has waited, in a wide pane and a narrow one', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [] }
  const clock = await opened($, on, runs)
  boardNow = { header: head(), rows: [
    row('beta', 'idle', { line: 'Merge?', waiting_since: clock.now() / 1000 - 12 * 60 }),
    row('alpha', 'busy'),
  ] }
  await clock.advance(10_000)
  for (const bodyColumns of [100, 50]) {
    const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns }, surface: 'terminal' })
    expect((await textsOf(ui)).filter(t => /^\d+[smhd]$/.test(t))).toEqual(['12m'])
    expect(await ui.find({ key: 'go-beta' })).toBeTruthy()
    await ui.press({ key: 'open-beta' })
    expect((await textsOf(ui)).filter(t => /^\d+[smhd]$/.test(t))).toEqual(['12m'])
    await ui.press({ key: 'open-beta' })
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
  expect(await ui.find({ type: 'Input' })).toBeFalsy()
  await ui.press({ key: 'open-alpha' })
  const field = await ui.find({ type: 'Input' })
  expect(field?.props?.value).toBe('one\ntwo')
  expect(field?.props?.rows).toBe(3)
  expect(field?.props?.label).toBe('memo')  // Claude Code puts the colon
  const draft = 'check the tests\n\n  zweite Zeile für später ' + 'x'.repeat(300)
  await ui.input({ key: (await ui.find({ type: 'Input' }))!.key!, text: draft, kind: 'change' })
  await clock.advance(10_000)  // the board looks and draws again: what is typed stays
  expect((await ui.find({ type: 'Input' }))?.props?.value).toBe(draft)
  await ui.press({ key: 'open-beta' })  // another row and back: still there
  expect((await ui.find({ type: 'Input' }))?.props?.value).toBe('')
  await ui.press({ key: 'open-alpha' })
  expect((await ui.find({ type: 'Input' }))?.props?.value).toBe(draft)
  memoFails = true
  try {
    await ui.input({ key: (await ui.find({ type: 'Input' }))!.key!, text: draft })
  } finally {
    memoFails = false
  }
  expect((await ui.find({ type: 'Input' }))?.props?.value).toBe(draft)  // not saved, not lost
  // Enter empties the field, and the same value drawn again does not fill it: it must be a new field
  const after = (await ui.find({ type: 'Input' }))?.key
  expect(after).not.toBe(field?.key)
  boardNow = { header: head(), rows: [row('alpha', 'idle', { memo: 'saved' }), row('beta', 'idle')] }
  await ui.input({ key: (await ui.find({ type: 'Input' }))!.key!, text: draft })
  const run = runs.filter(r => r.argv[2] === 'memo').at(-1)!
  expect(run.argv.slice(2)).toEqual(['memo', 'alpha', '--file', '-'])
  expect(run.init?.stdin).toBe(draft)  // never through the command line
  expect((await ui.find({ type: 'Input' }))?.props?.value).toBe('saved')  // the board's again
  expect((await ui.find({ type: 'Input' }))?.key).not.toBe(after)
  await ui.unmount()
})

const FILES = [
  { path: 'src/a.ts', old: null, status: 'M', added: 2, removed: 1, committed: true },
  { path: 'b.txt', old: null, status: 'A', added: 1, removed: 0, committed: false },
  { path: 'x.bin', old: null, status: 'A', added: null, removed: null, committed: true },
]
const hunk = (line: string) => `@@ -0,0 +1,1 @@\n+${line}\n`

test('diff takes the board\'s place: files closed, read as they open, back to the board', async ($, on) => {
  const runs: Run[] = []
  diffNow = { summary: { base: 'b1', head: 'h1', to: 't1', files: FILES },
              patch: (args: string[]) => FILES.filter(f => !args.some(a => a.startsWith('--file=')) || args.includes(`--file=${f.path}`))
                .map(f => ({ path: f.path, patch: f.added === null ? '' : hunk(f.path), cut: f.path === 'b.txt' })) }
  boardNow = { header: head(), rows: [row('alpha', 'idle', { diff: true, memo: 'one\ntwo\nthree' }), row('beta', 'idle')] }
  const clock = await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ key: 'diff-beta' })).toBeFalsy()  // adopted: it has none
  await ui.press({ key: 'diff-alpha' })
  let texts = await textsOf(ui)
  expect(texts.some(t => /alpha: 3 files \+3 -1/.test(t))).toBe(true)
  expect(texts.some(t => t.includes('one\ntwo\nthree'))).toBe(true)  // the whole memo over it
  expect(texts.some(t => /not committed/.test(t))).toBe(true)
  expect(texts).not.toContain('NEEDS YOU')
  expect(await ui.findAll({ type: 'Code' })).toHaveLength(0)
  expect(okeArgs(runs).some(a => a.includes('--patch'))).toBe(false)
  await ui.press({ key: 'file-src/a.ts' })
  expect(okeArgs(runs)).toContain('diff alpha --patch --json --from b1 --to t1 --file=src/a.ts')
  const code = await ui.findAll({ type: 'Code' })
  expect(code).toHaveLength(1)
  expect(code[0]!.props).toMatchObject({ source: hunk('src/a.ts'), format: 'diff', path: 'src/a.ts' })
  await clock.advance(10_000)  // the board's look leaves the diff open
  expect(await ui.findAll({ type: 'Code' })).toHaveLength(1)
  await ui.press({ key: 'file-src/a.ts' })
  expect(await ui.findAll({ type: 'Code' })).toHaveLength(0)
  await ui.press({ key: 'diff-all' })
  expect(await ui.findAll({ type: 'Code' })).toHaveLength(2)
  texts = await textsOf(ui)
  expect(texts.some(t => /nothing to show as lines/.test(t))).toBe(true)  // the binary
  expect(texts.some(t => /more lines left out/.test(t))).toBe(true)  // b.txt was cut
  await ui.press({ key: 'diff-all' })
  expect(await ui.findAll({ type: 'Code' })).toHaveLength(0)
  await ui.press({ key: 'diff-back' })
  expect(await textsOf(ui)).toContain('NEEDS YOU')
  await ui.unmount()
})

test('a diff of very many files draws some and says how many more; /oke:board leads back to the board', async ($, on) => {
  const runs: Run[] = []
  const many = Array.from({ length: 5000 }, (_, i) => ({ ...FILES[0]!, path: `gen/${i}.ts` }))
  diffNow = { summary: { base: 'b1', head: 'h1', to: 't1', files: many,
                         notices: ['left out, git could not read: nul', 'as OKe last saw it'] } }
  boardNow = { header: head(), rows: [row('alpha', 'idle', { diff: true })] }
  await opened($, on, runs)
  let ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'diff-alpha' })
  const texts = await textsOf(ui)
  expect(texts.some(t => /alpha: 5000 files/.test(t))).toBe(true)
  expect(texts.some(t => /and 4700 more: oke diff alpha/.test(t))).toBe(true)
  expect(texts.some(t => /left out, git could not read: nul/.test(t))).toBe(true)
  expect(texts.some(t => /as OKe last saw it/.test(t))).toBe(true)
  expect(await ui.find({ key: 'diff-back' })).toBeTruthy()
  await ui.unmount()
  await $.command.run({ command: 'oke:board' } as any)
  ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await textsOf(ui)).toContain('NEEDS YOU')
  await ui.unmount()
})

test('a memo saved while the board is looking shows as saved', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [row('alpha', 'idle', { memo: 'old' })] }
  const clock = await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'open-alpha' })
  let done = () => {}
  boardSlow = new Promise(r => { done = r })
  await clock.advance(10_000)  // a look is under way, and has read the old memo
  const saving = ui.input({ key: (await ui.find({ type: 'Input' }))!.key!, text: 'new' })
  boardNow = { header: head(), rows: [row('alpha', 'idle', { memo: 'new' })] }
  boardSlow = null
  done()
  await saving
  await clock.advance(1)
  expect((await ui.find({ type: 'Input' }))?.props?.value).toBe('new')
  await ui.unmount()
})

test('what is open never passes what one drawing takes', async ($, on) => {
  const runs: Run[] = []
  diffNow = { summary: { base: 'b1', head: 'h1', to: 't1', files: FILES },
              patch: (args: string[]) => FILES.filter(f => args.includes(`--file=${f.path}`))
                .map(f => ({ path: f.path, patch: hunk('x'.repeat(60_000)), cut: false })) }
  boardNow = { header: head(), rows: [row('alpha', 'idle', { diff: true })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'diff-alpha' })
  await ui.press({ key: 'file-src/a.ts' })
  await ui.press({ key: 'file-b.txt' })
  expect(await ui.findAll({ type: 'Code' })).toHaveLength(1)
  expect((await textsOf(ui)).some(t => /too much to draw at once/.test(t))).toBe(true)
  await ui.press({ key: 'file-src/a.ts' })
  expect(await ui.findAll({ type: 'Code' })).toHaveLength(1)  // the other one has room now
  await ui.unmount()
})

test('a diff that cannot be made says why, and an empty one says so', async ($, on) => {
  const runs: Run[] = []
  diffNow = { summary: 'oke: its worktree is gone' }
  boardNow = { header: head(), rows: [row('alpha', 'stopped', { diff: true })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'closed' })
  await ui.press({ key: 'diff-alpha' })
  expect((await textsOf(ui)).some(t => /its worktree is gone/.test(t))).toBe(true)
  await ui.press({ key: 'diff-back' })
  diffNow = { summary: { base: 'b', head: 'b', to: 'b', files: [] } }
  await ui.press({ key: 'diff-alpha' })
  expect((await textsOf(ui)).some(t => /nothing changed/.test(t))).toBe(true)
  await ui.unmount()
})

test('with a diff_tool the program opens instead; one that does not start gives way to the board\'s diff', async ($, on) => {
  const runs: Run[] = []
  const toasts: string[] = []
  on('ui.toast', (_: any, e: any) => {
    toasts.push(JSON.stringify(e))
    return { value: undefined }
  })
  diffNow = { summary: { base: 'b1', head: 'h1', to: 't1', files: FILES } }
  boardNow = { header: head({ diff_tool: 'gitk' }), rows: [row('alpha', 'idle', { diff: true })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'diff-alpha' })
  expect(okeArgs(runs)).toContain('diff alpha --open')
  expect(await textsOf(ui)).toContain('NEEDS YOU')  // the board stays
  diffNow.open = 'oke: gitk did not start'
  await ui.press({ key: 'diff-alpha' })
  expect(toasts.some(t => t.includes('gitk did not start'))).toBe(true)
  expect((await textsOf(ui)).some(t => /alpha: 3 files/.test(t))).toBe(true)
  await ui.unmount()
})

test('a work session OKe started notes its work as each turn ends', async ($, on) => {
  const runs: Run[] = []
  on('turn.complete', (_: any, e: any) => ({ text: e.answer }))
  const clock = await banded($, on, runs, info({ adopted: false }))
  const end = (more: Record<string, any> = {}) =>
    $.turn.complete({ answer: 'Done.', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer', ...more } as any)
  const noted = () => okeArgs(runs).filter(a => a === 'diff login-fix --note').length
  await end({ agentId: 'sub' })
  await clock.advance(1)
  expect(noted()).toBe(0)  // a subagent's turn is not the session's
  await end()
  await clock.advance(1)
  expect(noted()).toBe(1)
  for (const now of [info({ adopted: true }), info({ role: 'orchestrator', adopted: false })]) {
    bandNow = now
    await clock.advance(10_000)
    await end()
    await clock.advance(1)
  }
  expect(noted()).toBe(1)
})

const LIGHT_BG = themeOf('light', null).bg
const DARK_BG = themeOf('dark', null).bg
const colorsOf = async (ui: any) => (await ui.findAll({ type: 'Text' })).flatMap((t: any) =>
  [t.props?.color, t.props?.backgroundColor].filter(Boolean))

test('themes: light and dark are themselves, auto is what the terminal is, dark when nothing tells', () => {
  expect(LIGHT_BG).not.toBe(DARK_BG)
  for (const seen of ['light', 'dark', null] as const) {
    expect(themeOf('light', seen).name).toBe('light')
    expect(themeOf('dark', seen).name).toBe('dark')
    expect(themeOf('auto', seen).name).toBe(seen ?? 'dark')
    expect(themeOf('neon', seen).name).toBe(seen ?? 'dark')  // an older cli, or a newer one
    expect(themeOf('light', seen, true).name).toBe('plain')
  }
  expect(themeOf('auto', 'light', true).ink).toBeUndefined()
})

test('every text of a theme can be read on what is behind it', () => {
  const lum = (hex: string) => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)).reduce((n, c, i) => n + c * [0.2126, 0.7152, 0.0722][i]!, 0)
  const contrast = (a: string, b: string) => {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x) as [number, number]
    return (hi + 0.05) / (lo + 0.05)
  }
  for (const name of ['light', 'dark']) {
    const T = themeOf(name, null)
    const pairs = [...['ink', 'dim', 'section', 'busy', 'wait', 'stop', 'accent'].map(k => [k, (T as any)[k], T.bg]),
                   ['chip on', T.chipInk, T.chipOn], ['chip off', T.chipOffInk, T.chipOff], ['band', T.bandInk, T.bandBg],
                   ...['busy', 'wait', 'stop'].map(k => [`orchestrator ${k}`, T.chipInk, (T as any)[k]])]
    // a terminal of 256 colors (Apple's, tmux as it comes) draws the nearest of those, as Claude Code rounds them;
    // a gray has its own scale
    const near = (hex: string) => /^#(..)\1\1$/.test(hex) ? hex : '#' + [1, 3, 5].map(i => Math.round(parseInt(hex.slice(i, i + 2), 16) / 51))
      .map(n => (n ? n * 40 + 55 : 0).toString(16).padStart(2, '0')).join('')
    for (const [what, ink, bg] of pairs) {
      expect(`${name} ${what} ${contrast(ink, bg) >= 4.5}`).toBe(`${name} ${what} true`)
      expect(`${name} ${what} 256 ${contrast(near(ink), near(bg)) >= 3.8}`).toBe(`${name} ${what} 256 true`)
    }
    expect(near(T.bg)).toBe(name === 'dark' ? '#000000' : '#ffffff')  // not the navy next to it
  }
})

test('auto: the board is as light as the terminal; one that does not say, as Claude Code\'s theme', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head({ theme: 'auto' }), rows: [row('alpha', 'busy', { answer: true })] }
  await opened($, on, runs)
  for (const [terminal, claude, want] of [['light', 'dark', 'light'], ['dark', 'light', 'dark'], [null, 'light', 'dark']] as const) {
    terminalNow = terminal
    claudeTheme = claude
    await $.command.run({ command: 'oke:board' } as any)
    expect(opens.at(-1).backgroundColor).toBe(themeOf(want, null).bg)
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    expect(await colorsOf(ui)).toContain(themeOf(want, null).ink)
    await ui.unmount()
  }
})

test('auto: a terminal that never says: Claude Code\'s theme, light or dark in its name; its own auto says nothing', async ($, on) => {
  boardNow = { header: head({ theme: 'auto' }), rows: [] }
  await opened($, on, [])
  for (const [claude, want] of [['light', LIGHT_BG], ['dark-ansi', DARK_BG], ['light-daltonized', LIGHT_BG], ['auto', DARK_BG]]) {
    claudeTheme = claude!
    await $.command.run({ command: 'oke:board' } as any)
    expect(opens.at(-1).backgroundColor).toBe(want)
  }
})

test('every mascot shows on every background: no pixel of it melts into what is behind', () => {
  const lum = (n: number) => [16, 8, 0].map(b => ((n >> b) & 255) / 255)
    .map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)).reduce((l, c, i) => l + c * [0.2126, 0.7152, 0.0722][i]!, 0)
  const melted: string[] = []
  for (const name of ['light', 'dark']) for (const behind of [themeOf(name, null).bg, themeOf(name, null).bandBg!]) {
    const bg = parseInt(behind.slice(1), 16)
    for (const [mascot, sizes] of Object.entries(MASCOTS)) for (const [size, frames] of Object.entries(sizes)) {
      const cells = new Uint32Array((Uint8Array as any).fromBase64(cellsOf(frames[0]!, mascot, bg)).buffer)
      for (const color of new Set(cells.filter((_, i) => i % 3))) {
        const [hi, lo] = [lum(color), lum(bg)].sort((x, y) => y - x) as [number, number]
        if (color !== bg && color !== 0x241838 && (hi + 0.05) / (lo + 0.05) < 1.25) melted.push(`${mascot} ${size} ${color.toString(16)} on ${behind}`)
      }
    }
  }
  expect([...new Set(melted.map(m => m.replace(/ (small|medium|large)/, '')))]).toEqual([])
})

test('what Claude Code draws in its own theme, the memo field and a diff, gets the background it is made for', async ($, on) => {
  terminalNow = 'light'
  boardNow = { header: head({ theme: 'auto' }), rows: [row('alpha', 'idle', { diff: true })] }
  await opened($, on, [])
  diffNow = { summary: { base: 'a'.repeat(40), to: 'b'.repeat(40), files: [{ path: 'x.py', old: null, status: 'M', added: 1, removed: 0, committed: true }], notices: [] },
              patch: [{ path: 'x.py', patch: '@@ -0,0 +1 @@\n+x = 1\n', cut: false }] }
  for (const [terminal, claude, behind] of [['light', 'dark', DARK_BG], ['light', 'light', undefined], ['light', 'auto', undefined],
                                            ['dark', 'light-ansi', LIGHT_BG], ['dark', 'dark', undefined]] as const) {
    terminalNow = terminal
    claudeTheme = claude
    await $.command.run({ command: 'oke:board' } as any)
    const ui: any = await $.ui.mount({ ...PANE, surface: 'terminal' })
    if (!(await ui.find({ key: 'answer-alpha' }))) await ui.press({ key: 'open-alpha' })
    expect((await ui.find({ key: 'memo-behind' }))?.props?.backgroundColor).toBe(behind)
    await ui.press({ key: 'diff-alpha' })
    await ui.press({ key: 'file-x.py' })
    expect((await ui.find({ key: 'code-x.py' }))?.props?.backgroundColor).toBe(behind)
    await ui.unmount()
  }
  diffNow = {}
})

test('the orchestrator\'s state is written in the ink made for a colored cell', async ($, on) => {
  boardNow = { header: head({ theme: 'light', orchestrator: 'none' }), rows: [] }
  await opened($, on, [])
  const ui: any = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const T = themeOf('light', null)
  const cell = (await ui.findAll({ type: 'Text' })).find((t: any) => String(t.text).includes('no orchestrator'))
  expect([cell.props.color, cell.props.backgroundColor]).toEqual([T.chipInk, T.stop])
  await ui.unmount()
})

test('a terminal whose answer was missed is asked again at the next tick', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head({ theme: 'auto' }), rows: [] }
  const clock = await opened($, on, runs)
  await $.command.run({ command: 'oke:board' } as any)
  expect(opens.at(-1).backgroundColor).toBe(DARK_BG)
  terminalNow = 'light'
  await clock.advance(10_000)
  expect(opens.at(-1).backgroundColor).toBe(LIGHT_BG)
})

test('a terminal that never answers is asked at a few ticks, then no more', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head({ theme: 'auto' }), rows: [] }
  const clock = await opened($, on, runs)
  const asks = () => okeArgs(runs).filter(a => a === 'terminal --json').length
  await clock.advance(120_000)
  const early = asks()
  await clock.advance(300_000)
  expect(early).toBeGreaterThan(2)
  expect(asks() - early).toBe(0)
})

test('light or dark in config.json: the terminal is not asked, unless Claude Code\'s theme is its auto', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head({ theme: 'light' }), rows: [] }
  const clock = await opened($, on, runs)
  await clock.advance(120_000)
  expect(okeArgs(runs)).not.toContain('terminal --json')
  claudeTheme = 'auto'
  await clock.advance(60_000)
  expect(okeArgs(runs)).toContain('terminal --json')
})

test('a terminal with no color gets a board with none', async ($, on) => {
  boardNow = { header: head({ theme: 'light' }), rows: [row('alpha', 'busy', { answer: true })] }
  await opened($, on, [])
  await $.command.run({ command: 'oke:board', presentation: { isColorless: true } } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await colorsOf(ui)).toEqual([])
  expect(await ui.find({ type: 'Raster' })).toBeFalsy()
  expect(opens.at(-1).backgroundColor).toBeUndefined()
  await ui.unmount()
})

test('the terminal turns light while the board is open: within a minute the board and its background do', async ($, on) => {
  const runs: Run[] = []
  terminalNow = 'dark'
  boardNow = { header: head({ theme: 'auto' }), rows: [row('alpha', 'busy')] }
  const clock = await opened($, on, runs)
  terminalNow = 'dark'
  await $.command.run({ command: 'oke:board' } as any)
  const before = opens.length
  await clock.advance(60_000)
  expect(opens.length).toBe(before)  // nothing changed: not opened again
  terminalNow = 'light'
  await clock.advance(60_000)
  expect(opens.length).toBe(before + 1)
  expect(opens.at(-1).backgroundColor).toBe(LIGHT_BG)
  terminalNow = null  // no answer this time: what it said last holds, and the next tick asks again
  await clock.advance(60_000)
  expect(opens.length).toBe(before + 1)
  terminalNow = 'dark'
  await clock.advance(10_000)
  expect(opens.length).toBe(before + 2)
  terminalNow = 'light'
  await clock.advance(60_000)
  boardNow = { ...boardNow, header: head({ theme: 'dark' }) }  // config.json changed
  await clock.advance(10_000)
  expect(opens.at(-1).backgroundColor).toBe(DARK_BG)
})

test('the band takes the terminal\'s side too; a session OKe has nothing to do with never asks the terminal', async ($, on) => {
  const runs: Run[] = []
  const clock = mock.clock(on)
  engine(on, runs)
  terminalNow = 'light'
  await $.session.start({ cwd: '/work' } as any)
  await clock.advance(120_000)
  expect(okeArgs(runs)).not.toContain('terminal --json')
  bandNow = info({ theme: 'auto' })
  await clock.advance(60_000)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' } as any)
  const L = themeOf('light', null)
  expect((await ui.findAll({ type: 'Box' })).map((b: any) => b.props?.backgroundColor)).toContain(L.bandBg)
  expect(await colorsOf(ui)).toContain(L.bandInk)
  await ui.unmount()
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
  [{ role: 'orchestrator', name: 'oke-orchestrator', state: 'resting' }, 'oke-orchestrator ☾ watching no session'],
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

test('a session adopted again under its name takes it again after it was the orchestrator', async ($, on) => {
  const runs: Run[] = []
  const renames: string[] = []
  const clock = await banded($, on, runs, info({ started: '2026-12-23T10:00:00' }), renames)
  try {
    // released, then /oke:orchestrate, then another session takes over
    bandNow = info({ role: 'orchestrator', name: 'oke-orchestrator', adopted: false })
    workJson = JSON.stringify({ orchestrator: { session: 'sid-1' } })
    await clock.advance(20_000)
    workJson = JSON.stringify({ orchestrator: { session: 'sid-2' } })
    bandNow = OUTSIDE
    await clock.advance(20_000)
    expect(renames).toEqual(['login-fix', 'orch-from-cli', 'former-from-cli'])
    // adopted again, however it was asked for: the record is a new one
    bandNow = info({ started: '2026-12-23T11:00:00' })
    await clock.advance(70_000)
    expect(renames).toEqual(['login-fix', 'orch-from-cli', 'former-from-cli', 'login-fix'])
  } finally {
    workJson = null
  }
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

/** The fewest columns a drawn tree takes on the terminal, as nothing in it may shrink: a fixed `width`; a Button's
 * `[ label ]`; a Text that neither wraps nor truncates, whole; a row its children side by side (one at a time when it
 * wraps), a column its widest. */
function least(el: any): number {
  if (!el || typeof el !== 'object') return typeof el === 'string' ? [...el].length : 0
  const p = el.props ?? {}
  const kids: any[] = (el.children ?? []).filter((k: any) => k !== '' && k != null)
  const side = (a?: number, b?: number, ab?: number) => (a ?? ab ?? p.padding ?? 0) + (b ?? ab ?? p.padding ?? 0)
  const pad = side(p.paddingLeft, p.paddingRight, p.paddingX)
  const margin = (k: any) => {
    const q = k?.props ?? {}
    return (q.marginLeft ?? q.marginX ?? q.margin ?? 0) + (q.marginRight ?? q.marginX ?? q.margin ?? 0)
  }
  switch (el.type) {
    case 'Button': return [...String(p.label)].length + 4
    case 'Raster': return p.columns ?? 0
    case 'Text': return p.wrap && p.wrap !== 'nowrap' ? 0 : kids.reduce((n, k) => n + least(k), 0)
    case 'Box': {
      if (typeof p.width === 'number') return p.width
      const each = kids.map(k => least(k) + margin(k))
      const inner = p.flexDirection === 'column' || p.flexWrap === 'wrap'
        ? Math.max(0, ...each) : each.reduce((n, w) => n + w, 0)
      return inner + pad
    }
    default: return 0  // Code, Input: they take the width they are given
  }
}

/** Each Box in the tree whose children need more than the Box is given: `width`, or what its parent leaves. */
function overflows(el: any, room: number, path = 'root'): string[] {
  if (!el || typeof el !== 'object' || el.type !== 'Box') return []
  const p = el.props ?? {}
  const given = typeof p.width === 'number' ? Math.min(p.width, room) : room
  const pad = (p.paddingLeft ?? p.paddingX ?? p.padding ?? 0) + (p.paddingRight ?? p.paddingX ?? p.padding ?? 0)
  const kids: any[] = (el.children ?? []).filter((k: any) => k && typeof k === 'object')
  const inside = given - pad
  const out: string[] = []
  const needs = typeof p.width === 'number'
    ? least({ ...el, props: { ...p, width: undefined } }) : least(el)
  if (needs > given) out.push(`${path} (${p.key ?? kids.map(k => k.props?.key ?? k.props?.label ?? k.type).join(',')}): needs ${needs}, has ${given}`)
  for (const [i, k] of kids.entries()) {
    const q = k.props ?? {}
    const m = (q.marginLeft ?? q.marginX ?? q.margin ?? 0) + (q.marginRight ?? q.marginX ?? q.margin ?? 0)
    out.push(...overflows(k, inside - m, `${path}/${q.key ?? i}`))
  }
  return out
}

/** What a long text beside it would squeeze: the terminal shrinks every part of a row that is too full, not the text
 * alone, and a Button one column short drops its `]` to the next line. So beside a text that truncates each part says
 * `flexShrink={0}`; in a row that wraps the text itself takes no room of its own (`width={0}`). */
function squeezed(el: any, path = 'root'): string[] {
  if (!el || typeof el !== 'object') return []
  const p = el.props ?? {}
  const kids: any[] = (el.children ?? []).filter((k: any) => k && typeof k === 'object')
  const gives = (k: any): boolean => k.type === 'Text' ? String(k.props?.wrap ?? '').startsWith('truncate')
    : k.type === 'Box' && k.props?.flexShrink !== 0 && typeof k.props?.width !== 'number' && (k.children ?? []).some(gives)
  const out: string[] = []
  if (el.type === 'Box' && p.flexDirection === 'row' && kids.some(gives)) {
    for (const [i, k] of kids.entries()) {
      const bad = p.flexWrap === 'wrap' ? gives(k) : !gives(k) && k.props?.flexShrink !== 0
      if (bad) out.push(`${path}/${k.props?.key ?? i} (${k.type})`)
    }
  }
  return [...out, ...kids.flatMap((k, i) => squeezed(k, `${path}/${k.props?.key ?? i}`))]
}

test('a narrow pane: nothing on the board needs more columns than the pane has', async ($, on) => {
  const runs: Run[] = []
  diffNow = { summary: { base: 'b1', head: 'h1', to: 't1', files: FILES } }
  boardNow = { header: head({ orchestrator: 'unknown', defaults: { answer: true, ship: true } }), rows: [
    row('a-long-session-name', 'idle', { line: 'Merge, PR or leave it?', diff: true, answer: true, ship: true,
                                         orchestrator_said: 'Approved.', said_at: 0, memo: 'check the tests' }),
    row('beta', 'waiting', { group: 'orchestrator', held: 'Bash: npm install x', answer: true }),
  ] }
  await opened($, on, runs)
  for (const cols of [40, 60, 102]) {
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: cols } })
    const check = async (what: string) =>
      expect({ what, cols, over: overflows(await ui.drawn(), cols), squeezed: squeezed(await ui.drawn()) })
        .toEqual({ what, cols, over: [], squeezed: [] })
    await check('rows')
    await ui.press({ key: 'defaults' })
    await check('the new-session switches')
    await ui.press({ key: 'open-a-long-session-name' })
    await check('an open row')
    await ui.press({ key: 'diff-a-long-session-name' })
    await check('a diff')
    await ui.press({ key: 'diff-back' })
    await ui.press({ key: 'defaults' })
    await ui.unmount()
  }
  boardNow = { header: head(), rows: [] }
  await $.command.run({ command: 'oke:board' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 40 } })
  expect(overflows(await ui.drawn(), 40)).toEqual([])
  await ui.unmount()
})

test('a pane of 100 columns: every row of the wide board fits as it is', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [row('alpha', 'idle', { line: 'Merge?', diff: true, answer: true, ship: true })] }
  await opened($, on, runs)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 102 } })
  expect(overflows(await ui.drawn(), 102)).toEqual([])
  expect(await ui.findAll({ type: 'Box' })).toContainEqual(expect.objectContaining({ props: expect.objectContaining({ width: 14 }) }))
  await ui.unmount()
})

test('every button of the terminal board has the theme\'s ink: on a light terminal its own color is unreadable', async ($, on) => {
  const runs: Run[] = []
  for (const [theme, ink, isColorless] of [['dark', '#f4f1ff', false], ['light', '#1f1f1f', false], ['light', undefined, true]] as const) {
    boardNow = { header: head({ theme } as any), rows: [
      row('alpha', 'idle', { line: 'Merge?', diff: true }), row('delta', 'stopped')] }
    if (theme === 'dark') await opened($, on, runs)
    else await $.command.run({ command: 'oke:board', presentation: { isColorless } } as any)
    const ui: any = await $.ui.mount({ ...PANE, surface: 'terminal' })
    if (!(await ui.find({ key: 'answer-alpha' }))) await ui.press({ key: 'open-alpha' })
    for (const [key, label] of [['diff-alpha', 'diff'], ['open-alpha', 'v'], ['answer-alpha', 'auto-answer off'],
                                ['closed', 'show 1 closed'], ['defaults', 'new: off/off']]) {
      const b: any = await ui.find({ key })
      expect(b?.text).toContain(label)
      const drawn = (await ui.findAll({ type: 'Text' })).filter((t: any) => String(t.text) === `[ ${label} ]`)
      if (ink) expect(drawn.some((t: any) => t.props.color === ink)).toBe(true)
      else expect(drawn).toEqual([])
    }
    await ui.unmount()
  }
})

test('a session that ended in the middle has resume where a running one has go; an opened row says all it asks', async ($, on) => {
  const runs: Run[] = []
  boardNow = { header: head(), rows: [
    row('alpha', 'stopped', { group: 'needs_you', cut_off: true, line: 'ended in the middle of its work', asks: ['Bash: rm x'] }),
    row('beta', 'waiting', { waiting_for: 'permission prompt', line: '? Bash: git push', asks: ['Bash: git push', 'Bash: ls'] })] }
  await opened($, on, runs)
  const ui: any = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ key: 'go-alpha' })).toBeFalsy()
  expect((await ui.find({ key: 'go-beta' }))?.text).toMatch(/go/)
  await ui.press({ key: 'open-alpha' })
  expect(await textsOf(ui)).toContain('was at: Bash: rm x')
  await ui.press({ key: 'resume-alpha' })
  expect(okeArgs(runs)).toContain('resume alpha')
  await ui.press({ key: 'open-beta' })
  expect(await textsOf(ui)).toContain('asks: Bash: git push / Bash: ls')
  await ui.unmount()
})
