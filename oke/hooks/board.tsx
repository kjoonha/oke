// OKe board mod: the /oke:board pane (`oke board --json`, every 10 s while the pane is open).
// Sessions are grouped by whose turn it is (needs you, for the orchestrator, working,
// done); each is one line (its switches, its last line or held popup, a button) and one more for the
// orchestrator's last word to it; a row that needs you also says how long it has waited; opened, a row shows its whole message and its buttons. `theme` in config.json
// colors it (hooks/theme.ts). It raises no notification: the terminal, Claude Code and herdr
// have their own. The mod also gives the
// orchestrator's session the name the CLI says (`oke where --json`) while work.json registers it, and gives the
// name up once another session took over. Above the prompt of the orchestrator and of every work session it draws
// the band (`oke band --json`): a small sprite and one line saying whether the orchestrator watches; an adopted
// session takes the name OKe gave it. All decisions live in bin/.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { BandInfo, BoardHeader, BoardRow, DiffView, Seen } from '../types'
import { bandLine, BG, type BandSize, cellsOf, framesOf } from './band'
import { hexOf, type Shade, type Theme, themeOf } from './theme'

const PANE = 'oke-board'
const TICK_MS = 10_000

const EMPTY: { header: BoardHeader, rows: BoardRow[] } = {
  header: { orchestrator: 'none', watching: false, defaults: { answer: false, ship: false }, theme: 'auto',
            mascot: 'cat', diff_tool: 'board' }, rows: [] }
const work = atom({ plugin: 'oke', key: 'work' } as const, EMPTY, { shape: 'work-6' })
// whether this session took the orchestrator's name
const named = atom({ plugin: 'oke', key: 'named' } as const, false, { shape: 'named-1' })
// the row shown open, and whether the switches of new sessions show
const opened = atom({ plugin: 'oke', key: 'opened' } as const, null as string | null, { shape: 'opened-1' })
const showDefaults = atom({ plugin: 'oke', key: 'showDefaults' } as const, false, { shape: 'show-defaults-1' })
// whether the closed sessions show
const showClosed = atom({ plugin: 'oke', key: 'showClosed' } as const, false, { shape: 'show-closed-1' })
// the diff shown in the board's place
const diffView = atom({ plugin: 'oke', key: 'diff' } as const, null as DiffView | null, { shape: 'diff-1' })
// how often a memo was sent: Enter empties the field, and Claude Code fills it again only when it is drawn with
// another value than before, so each time it is drawn as a new field
const memoSaves = atom({ plugin: 'oke', key: 'memoSaves' } as const, 0, { shape: 'memo-saves-1' })
// this session's band at the last ask
const band = atom({ plugin: 'oke', key: 'band' } as const, null as BandInfo | null, { shape: 'band-1' })
// the background this session's terminal has (null while nothing tells), and the one Claude Code's own theme is made
// for: it draws the memo field's text and a diff's lines in that theme's colors, whatever is behind them
const seen = atom({ plugin: 'oke', key: 'seen' } as const, { terminal: null, claude: 'dark', told: false } as Seen, { shape: 'seen-3' })
// what the pane was opened with
const paneBg = atom({ plugin: 'oke', key: 'paneBg' } as const, null as string | null, { shape: 'pane-bg-1' })
// the name this session took as an adopted work session
const workName = atom({ plugin: 'oke', key: 'workName' } as const, null as string | null, { shape: 'work-name-1' })

// what is typed in a row's memo field and not saved yet: the board is drawn again every look, and must not take it back
const drafts = new Map<string, string>()
let shown = false  // the pane is open
let looking: Promise<void> | null = null
let python: string | null = null
let sessionId: string | null = null
// what `oke where --json` says, asked once: where work.json is, the name work sessions know the orchestrator by,
// and the one a former orchestrator takes
let where: { work: string, orchestrator_name: string, former_name: string } | null = null
let issued: string | null = null  // the last rename asked for: it lands once the session is idle
// the band: an ask under way; whether the last answer was no OKe session (then asked only every OUTSIDE_EVERY
// ticks, so the many sessions OKe has nothing to do with run python seldom); the ticks skipped since; whether an
// /oke:adopt turn runs here (asked every tick meanwhile, and once as it ends: the band and the name come at once)
let asking = false
let outside = false
let skipped = 0
let adopting = false
let asked = false  // the terminal was asked for its background
let ticks = 0
let missed = 0  // asks since its last answer
const TERMINAL_EVERY = 6  // ticks between two asks: the terminal's colors seldom change
const TERMINAL_AGAIN = 5  // but after an ask without an answer the next tick asks, this many times: Claude Code may have read it
const OUTSIDE_EVERY = 6
// the band as last drawn, for the blits: its site (null while nothing is drawn), size, mascot and background
let bandId: string | null = null
let drawn: { mascot: string, size: BandSize, background: number } | null = null
let busy = false
let frame = 0
let colorless = false  // the terminal shows no color (command.run's presentation says): the board draws plain

const MAX_WIDTH = 100  // the board's content, in columns
// narrower than this, a session takes two lines: its name and buttons, then its switches and line. One line needs
// 32 columns before its text (mark, name, switches) and up to 22 after (diff, go, open): a pane docked beside the
// transcript gets at most 45% of the terminal, so under ~140 columns it is narrower than that
const NARROW = 64
const DRAW_MAX = 100_000  // characters of `Code` one drawing takes (Claude Code's limit; bin/diff.py's PATCH_LIMIT)
const FILES_MAX = 300  // files listed of a diff: Claude Code refuses a drawing of more than 20000 parts
const TOAST_MS = 8000
const GROUPS = [['needs_you', 'NEEDS YOU'], ['orchestrator', 'FOR THE ORCHESTRATOR'], ['working', 'WORKING'],
                ['queued', 'WAITING FOR ANOTHER'], ['done', 'DONE']] as const
const COUNTED: Record<string, string> = { needs_you: 'needs you', orchestrator: 'for the orchestrator', working: 'working',
                                          queued: 'waiting for another' }

/** How long ago `at` (seconds since the epoch) was, from `now` (milliseconds): 12s, 4m, 3h, 2d. */
function ago(at: number, now: number): string {
  const s = Math.max(0, Math.round(now / 1000 - at))
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86_400 ? `${Math.floor(s / 3600)}h`
    : `${Math.floor(s / 86_400)}d`
}

/** Which other sessions changed the same files: "same files as b: a.py, c.py +3; c: d.py". */
function sameFiles(overlaps: BoardRow['overlaps']): string {
  return 'same files as ' + overlaps.map(o =>
    `${o.name}: ${o.files.slice(0, 2).join(', ')}${o.files.length > 2 ? ` +${o.files.length - 2}` : ''}`).join('; ')
}

/** A count of tokens: 950, 4.5k, 45k, 1.2M. */
function tokens(n: number): string {
  for (const [unit, size] of [['M', 1e6], ['k', 1e3]] as const) {
    if (n >= size) return n < 10 * size ? `${(n / size).toFixed(1)}${unit}` : `${Math.floor(n / size)}${unit}`
  }
  return `${n}`
}

/** The Python that runs here, found once: python3, else python; null when neither does. */
async function findPython($: any): Promise<string | null> {
  if (python) return python
  for (const py of ['python3', 'python']) {
    try {
      const r = await $.process.run([py, '-c', '1'], { timeoutMs: 30_000 })
      if (r.exitCode === 0) return (python = py)
    } catch {
      // not on PATH: try the next name
    }
  }
  return null
}

/** Run `oke.py <args>`, `stdin` on its standard input: its exit code, stdout and stderr. */
async function okeRun($: any, args: string[], stdin?: string, timeoutMs = 120_000): Promise<{ ok: boolean, stdout: string, err: string }> {
  const py = await findPython($)
  if (!py) return { ok: false, stdout: '', err: 'no python' }
  try {
    const r = await $.process.run([py, `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/'), ...args],
      { timeoutMs, ...(stdin === undefined ? {} : { stdin }) })
    return { ok: r.exitCode === 0, stdout: String(r.stdout ?? ''), err: String(r.stderr ?? '').trim().replace(/^oke: /, '') }
  } catch (e) {
    return { ok: false, stdout: '', err: String(e) }
  }
}

function lastJson(text: string): any {
  try {
    return JSON.parse(text.trim().split('\n').pop() || 'null')
  } catch {
    return null
  }
}

/** The session's id now: a /clear goes on under a new one and no session.start says so. */
async function followId($: any): Promise<void> {
  try {
    sessionId = (await $.session.id()) || sessionId
  } catch {
    // the session ends: the id known so far stays
  }
}

/** Whether this session is OKe's orchestrator (work.json names its session); null when that cannot be told now
 * (OKe not set up here, or work.json missing, being written or unreadable): no change. */
async function isOrchestrator($: any): Promise<boolean | null> {
  await followId($)
  if (!sessionId) return null
  if (!where) {
    const r = await okeRun($, ['where', '--json'])
    const w = r.ok ? lastJson(r.stdout) : null
    if (!w?.work || !w?.orchestrator_name || !w?.former_name) return null
    where = { work: String(w.work).replace(/\\/g, '/'), orchestrator_name: w.orchestrator_name,
              former_name: w.former_name }
  }
  try {
    const data = JSON.parse(String(await $.fs.read(where.work)))
    return data?.orchestrator?.session === sessionId
  } catch {
    return null
  }
}

/** Rename this session to `want`, then run `landed`. A rename lands once the session is idle: one asked for and not
 * landed yet is not asked again. */
async function rename($: any, want: string, landed: () => Promise<unknown>): Promise<void> {
  if (issued === want) return
  issued = want
  try {
    await $.command.run({ command: 'rename', args: want })
    await landed()
  } catch {
    // the session ends, or refused: the next tick asks again
  } finally {
    if (issued === want) issued = null
  }
}

/** Take the orchestrator's name while registered; give it up once another session is. */
async function nameSession($: any, orchestrator: boolean): Promise<void> {
  if (!where || orchestrator === await read($, named)) return
  await rename($, orchestrator ? where.orchestrator_name : where.former_name, () => update($, named, () => orchestrator))
}

/** An adopted work session takes the name OKe gave it, once for each adoption (the record's `started` tells them
 * apart: since the last, it may have been renamed, as the orchestrator or with /rename). */
async function nameWork($: any, info: BandInfo | null): Promise<void> {
  const want = info?.role === 'work' && info.adopted ? info.name : null
  const adoption = `${want} ${info?.started ?? ''}`
  if (!want || adoption === await read($, workName)) return
  await rename($, want, () => update($, workName, () => adoption))
}

/** Learn whether the terminal is light or dark: what it answers itself, else what it said before, else Claude Code's
 * theme (dark unless the person chose another, whatever the terminal is: so it comes last). */
async function askTerminal($: any, theme?: string): Promise<void> {
  asked = true
  let own: Shade | null = null
  try {
    const name = String((await $.config.list()).find((row: any) => row.key === 'theme')?.value ?? '')
    own = name.startsWith('light') ? 'light' : name.startsWith('dark') ? 'dark' : null  // auto: as the terminal
  } catch {
    // no /config here: nothing tells
  }
  // the theme is said by the band and by the board, whichever is there
  const setting = theme ?? (await read($, band))?.theme ?? (await read($, work)).header.theme
  if (own && (setting === 'light' || setting === 'dark')) {
    if (own !== (await read($, seen)).claude) await update($, seen, s => ({ ...s, claude: own! }))
    return
  }
  const r = await okeRun($, ['terminal', '--json'], undefined, 10_000)
  const said: Shade | null = r.ok ? lastJson(r.stdout)?.background ?? null : null
  missed = said ? 0 : missed + 1
  const was = await read($, seen)
  const told = was.told || said !== null
  const terminal = said ?? (told ? was.terminal : own)
  const claude = own ?? terminal ?? 'dark'
  if (terminal !== was.terminal || claude !== was.claude || told !== was.told) await update($, seen, () => ({ terminal, claude, told }))
}

/** Open the pane, or give the open one its theme's background: only an open sets it. */
async function openPane($: any, again = false): Promise<void> {
  const { bg } = themeOf((await read($, work)).header.theme, (await read($, seen)).terminal, colorless)
  if (again && (!shown || bg === await read($, paneBg))) return
  await update($, paneBg, () => bg)
  if (again && !shown) return  // closed meanwhile
  await $.ui.open({ id: PANE, title: 'OKe board', ...(bg ? { backgroundColor: bg } : {}) })
}

/** Ask `oke band --json` for this session's band into the atom; while the last answer was no OKe session, only at
 * every OUTSIDE_EVERY-th call. */
async function askBand($: any): Promise<void> {
  if (asking) return
  if (outside && ++skipped < OUTSIDE_EVERY) return
  skipped = 0
  asking = true
  try {
    await followId($)
    if (!sessionId) return
    const r = await okeRun($, ['band', '--session', sessionId, '--json'])
    const b = r.ok ? lastJson(r.stdout) : null
    const info: BandInfo | null = b && typeof b === 'object' && 'role' in b ? b : null
    outside = !info?.role && !adopting  // a failure counts as outside too: python missing stays missing
    if (info?.role && info.size !== 'off' && !asked) await askTerminal($, info.theme)  // before the band first shows
    // unchanged, the band is not drawn again (a draw starts its sprite over)
    if (JSON.stringify(info) !== JSON.stringify(await read($, band))) await update($, band, () => info)
    void nameWork($, info)  // never wait here: a rename lands once the session is idle
  } finally {
    asking = false
  }
}

/** One look: `oke board --json` into the atom. */
async function look($: any): Promise<void> {
  if (looking) return looking
  looking = (async () => {
    const r = await okeRun($, ['board', '--json'])
    const b = lastJson(r.stdout)
    if (r.ok && b && Array.isArray(b.rows)) await update($, work, () => b)
  })()
  try {
    await looking
  } finally {
    looking = null
  }
}

/** A look that starts now, so that it sees what was just written: one under way may have read before that. */
async function lookAfter($: any): Promise<void> {
  await looking?.catch(() => {})
  await look($)
}

/** Run an oke command from a button, then look again; a failure goes to a toast. */
async function act($: any, args: string[]): Promise<string> {
  // a resume waits until the session took its prompt, minutes on a slow start; cut off, it could not undo itself
  const r = await okeRun($, args, undefined, args[0] === 'resume' ? 480_000 : undefined)
  if (!r.ok) $.ui.toast(`OKe: ${r.err || `oke ${args[0]} failed`}`, { timeoutMs: TOAST_MS })
  await lookAfter($)
  return r.stdout.trim()
}

/** Save the memo on session `name` as typed; one that could not be saved stays in its field. */
async function saveMemo($: any, name: string, text: string): Promise<void> {
  drafts.set(name, text)
  const r = await okeRun($, ['memo', name, '--file', '-'], text)
  if (!r.ok) $.ui.toast(`OKe: ${r.err || 'the memo was not saved'}`, { timeoutMs: TOAST_MS })
  else if (drafts.get(name) === text) drafts.delete(name)  // typed on meanwhile: that stays
  await lookAfter($)
  await update($, memoSaves, n => n + 1)
}

/** Show what session `name` changed: in the program config.json names, else (or when that does not start) here. */
async function openDiff($: any, name: string): Promise<void> {
  if ((await read($, work)).header.diff_tool !== 'board') {
    const r = await okeRun($, ['diff', name, '--open'])
    if (r.ok) return
    $.ui.toast(`OKe: ${r.err || 'the diff tool did not start'}`, { timeoutMs: TOAST_MS })
  }
  await update($, diffView, () => ({ name, summary: null, error: null, open: {} }))
  const r = await okeRun($, ['diff', name, '--json'])
  const summary = r.ok ? lastJson(r.stdout) : null
  const error = Array.isArray(summary?.files) ? null : r.err || 'the diff could not be read'
  await update($, diffView, v => (v?.name === name ? { ...v, summary: error ? null : summary, error } : v))
}

/** Open files of the diff shown: `path`, or all of them. */
async function openFiles($: any, view: DiffView, path?: string): Promise<void> {
  const s = view.summary!
  const r = await okeRun($, ['diff', view.name, '--patch', '--json', '--from', s.base, '--to', s.to,
                             ...(path === undefined ? [] : [`--file=${path}`])])
  const got = r.ok ? lastJson(r.stdout) : null
  if (!Array.isArray(got)) {
    $.ui.toast(`OKe: ${r.err || 'the diff could not be read'}`, { timeoutMs: TOAST_MS })
    return
  }
  const open = Object.fromEntries(got.map((p: any) => [p.path, p]))
  await update($, diffView, v => (v?.name === view.name && v.summary?.to === s.to ? { ...v, open: { ...v.open, ...open } } : v))
}

const onOff = (on: boolean) => (on ? 'on' : 'off')

export const register: Register = on => {
  // as a session starts: learn its id; every 10 s ask for the band, keep the orchestrator's name right and look
  // (while the pane is open)
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    sessionId = await $.session.id()
    void askBand($)  // the band shows from the start, not 10 s in
    $.clock.every(TICK_MS, async () => {
      void askBand($)  // never wait here either: the naming and the looks go on as before
      const orchestrator = await isOrchestrator($)
      if (orchestrator !== null) void nameSession($, orchestrator)  // never wait here: the looks go on meanwhile
      ticks += 1
      if ((shown || bandId) && (missed ? missed <= TERMINAL_AGAIN || (await read($, seen)).told && ticks % TERMINAL_EVERY === 0 : ticks % TERMINAL_EVERY === 0)) await askTerminal($)
      if (shown) {
        await look($)
        await openPane($, true)
      }
    })
    // the sprite bobs every 400 ms while a turn runs, at half speed while not
    $.clock.every(400, () => {
      if (!bandId || !drawn) return
      frame += 1
      if (!busy && frame % 2) return
      const frames = framesOf(drawn.mascot, drawn.size)
      const at = Math.floor(busy ? frame : frame / 2) % frames.length
      void $.ui.blit({ requestId: bandId, key: 'oke-band', cells: cellsOf(frames[at]!, drawn.mascot, drawn.background) })
        .catch(() => {})  // the band is gone meanwhile: the next draw sets it again
    })
    return r
  })

  // /oke:adopt (and /oke:orchestrate) registers this session during its turn: ask for the band every tick
  // meanwhile, and as it ends
  on('prompt.submit', async ($, e, next) => {
    if (['oke:adopt', 'oke:orchestrate'].includes(e.command?.name) || /^\/oke:(adopt|orchestrate)\b/.test(e.text)) {
      adopting = true
      outside = false
      skipped = 0
    }
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    const r = await next(e)
    const mine = e.agentId ? null : await read($, band)
    // where its work stands, for a diff after its merge; never wait here: the turn is over
    if (mine?.role === 'work' && mine.name && !mine.adopted) void okeRun($, ['diff', mine.name, '--note'])
    if (adopting && !e.agentId) {
      adopting = false
      void askBand($)
    }
    return r
  })

  // the band: a sprite and one line in the orchestrator's session and every work session; nothing elsewhere
  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const info = e.props.hasSurvey ? null : await read($, band)
    if (!info || !info.role || info.size === 'off') {
      bandId = drawn = null
      return next(e)
    }
    const { Box, Text, Raster } = $.ui.resolve(e) as any
    const T = themeOf(info.theme, (await read($, seen)).terminal, colorless)
    const line = <Text color={T.bandInk} wrap="truncate-end">{bandLine(info)}</Text>
    busy = e.props.isWorking
    // no Raster here: the line alone, and the terminal's band, if one is drawn too, keeps its blits
    if (e.surface !== 'terminal' || !Raster) return line
    const background = hexOf(T.bandBg ?? '', BG)
    drawn = { mascot: info.mascot, size: info.size, background }
    bandId = e.requestId
    const frames = framesOf(info.mascot, info.size)
    const sprite = frames[0]
    return (
      <Box flexDirection="row" {...(T.bandBg ? { backgroundColor: T.bandBg } : {})}>
        <Raster key="oke-band" columns={sprite[0]!.length} rows={sprite.length / 2}
          cells={cellsOf(frames[0]!, info.mascot, background)} />
        <Box marginLeft={1}>{line}</Box>
      </Box>
    )
  })

  // /oke:board is the plugin's command (commands/board.md): with the mod loaded it opens the pane
  on('command.run', { command: 'oke:board' }, async ($, e: any) => {
    await update($, diffView, () => null)
    colorless = e?.presentation?.isColorless === true
    await look($)  // the theme first: the terminal is asked only for auto
    await askTerminal($)
    shown = true
    await openPane($)
    return { text: 'OKe board opened.' }
  })

  on('ui.close', async ($, e: any, next) => {
    if (e.id === PANE) shown = false
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button, Input, Code, Raster } = $.ui.resolve(e) as any
    shown = true  // drawn, so open: also after a reload cleared the flag
    const { header, rows } = await read($, work)
    const open = await read($, opened)
    const saves = await read($, memoSaves)
    const { terminal, claude } = await read($, seen)
    const T: Theme = themeOf(header.theme, terminal, colorless)
    // behind what Claude Code draws in its own theme, when that is not the board's
    const behind = !T.inverse && claude !== T.name ? { backgroundColor: themeOf(claude, null).bg } : {}
    const now = await $.clock.now()
    // no wider than MAX_WIDTH: on a wide pane the buttons stay beside the text, not at the far edge
    const cols = Number((e.props as any)?.bodyColumns) || MAX_WIDTH + 2
    const width = Math.min(cols - 2, MAX_WIDTH)
    const narrow = width < NARROW
    // a cell of color: a switch that is on, the orchestrator's state; plain: inverse
    const chip = (key: string, label: string, lit: boolean, bg?: string) => T.inverse
      ? <Text key={key} inverse={lit} bold={lit} dimColor={!lit}>{lit ? ` ${label} ` : `(${label})`}</Text>
      : <Text key={key} color={lit || bg ? T.chipInk : T.chipOffInk} backgroundColor={bg ?? (lit ? T.chipOn : T.chipOff)}
          bold={lit}>{` ${label} `}</Text>
    const ink = (color: string | undefined, text: string, more: Record<string, any> = {}) =>
      <Text color={T.inverse ? undefined : color} {...more}>{text}</Text>

    // a terminal draws a button's label in its own text color, which on a light terminal cannot be read on the theme's
    // dark background (seen live): so the label is a Text in the theme's ink there. Other surfaces have native buttons
    const inked = !T.inverse && e.surface === 'terminal'
    const bare = inked ? { plain: true as const } : {}
    const face = (label: string) => inked ? <Text color={T.ink}>{`[ ${label} ]`}</Text> : label

    const view = await read($, diffView)
    if (view) {
      const files = view.summary?.files ?? []
      const sum = (k: 'added' | 'removed') => files.reduce((n, f) => n + (f[k] ?? 0), 0)
      const memo = rows.find(r => r.name === view.name)?.memo
      const allOpen = files.length > 0 && files.every(f => view.open[f.path])
      let room = DRAW_MAX
      const drawFile = (f: (typeof files)[number]) => {
        const p = view.open[f.path]
        const fits = !p || p.patch.length <= room
        if (p && fits) room -= p.patch.length
        return (
          <Box key={`diff-${f.path}`} flexDirection="column">
            <Box flexDirection="row">
              <Box width={2} flexShrink={0}>{ink(f.status === 'A' ? T.busy : f.status === 'D' ? T.stop : T.wait, f.status)}</Box>
              <Box flexGrow={1}>
                {ink(T.ink, `${f.old ? `${f.old} -> ` : ''}${f.path}${f.committed ? '' : '  (not committed)'}`, { wrap: 'truncate-middle' })}
              </Box>
              <Box marginLeft={1} flexShrink={0}>{ink(T.dim, f.added === null ? 'binary' : `+${f.added} -${f.removed}`, { dimColor: T.inverse })}</Box>
              <Box marginLeft={1} flexShrink={0}>
                <Button key={`file-${f.path}`} {...bare} onPress={() => void (p
                  ? update($, diffView, v => v && { ...v, open: Object.fromEntries(Object.entries(v.open).filter(([k]) => k !== f.path)) })
                  : openFiles($, view, f.path))}>{face(p ? 'v' : '>')}</Button>
              </Box>
            </Box>
            {p && !fits ? ink(T.wait, '  too much to draw at once: close a file above') : ''}
            {p && fits && p.patch ? <Box key={`code-${f.path}`} {...behind}><Code source={p.patch} format="diff" path={f.path} /></Box> : ''}
            {p && !p.patch && !p.cut ? ink(T.dim, '  nothing to show as lines', { dimColor: T.inverse }) : ''}
            {p && fits && p.cut ? ink(T.wait, '  more lines left out: too long to draw here') : ''}
          </Box>
        )
      }
      return (
        <Box flexDirection="column" paddingX={1} width={width + 2}>
          <Box flexDirection="row">
            <Box flexGrow={1}>
              {ink(T.ink, view.summary ? `${view.name}: ${files.length} file${files.length === 1 ? '' : 's'} +${sum('added')} -${sum('removed')}`
                : view.name, { bold: true, wrap: 'truncate-end' })}
            </Box>
            {files.length ? (
              <Box marginLeft={1} flexShrink={0}>
                <Button key="diff-all" {...bare} onPress={() => void (allOpen
                  ? update($, diffView, v => v && { ...v, open: {} }) : openFiles($, view))}>{face(allOpen ? 'close all' : 'open all')}</Button>
              </Box>
            ) : ''}
            <Box marginLeft={1} flexShrink={0}><Button key="diff-back" {...bare} onPress={() => void update($, diffView, () => null)}>{face('back')}</Button></Box>
          </Box>
          {view.summary ? ink(T.dim, `everything since ${view.summary.base.slice(0, 8)}, as one commit`, { dimColor: T.inverse }) : ''}
          {memo ? ink(T.wait, `memo: ${memo}`, { wrap: 'wrap' }) : ''}
          <Box flexDirection="column" marginTop={1}>
            {view.error ? ink(T.wait, view.error, { wrap: 'wrap' }) : ''}
            {!view.error && !view.summary ? ink(T.dim, 'reading...', { dimColor: T.inverse }) : ''}
            {view.summary && !files.length ? ink(T.dim, 'nothing changed', { dimColor: T.inverse }) : ''}
            {files.slice(0, FILES_MAX).map(drawFile)}
            {files.length > FILES_MAX ? ink(T.wait, `and ${files.length - FILES_MAX} more: oke diff ${view.name}`) : ''}
            {(view.summary?.notices ?? []).map((n, i) => <Box key={`notice-${i}`}>{ink(T.wait, n, { wrap: 'wrap' })}</Box>)}
          </Box>
        </Box>
      )
    }

    // the header: the mascot, the orchestrator, how many sessions are where, the switches of new sessions
    const d = header.defaults
    const watching = header.orchestrator === 'alive' && header.watching
    const orch = header.orchestrator === 'alive' ? (header.watching ? 'watching' : 'not watching')
      : header.orchestrator === 'unknown' ? 'cannot tell what runs' : 'no orchestrator'
    const counts = GROUPS.filter(([g]) => COUNTED[g]).map(([g]) => [g, rows.filter(r => r.group === g).length] as const)
      .filter(([, n]) => n).map(([g, n]) => `${n} ${COUNTED[g]}`).join(' · ')
    const showing = await read($, showDefaults)
    const sprite = framesOf(header.mascot, 'small')[0]!
    const mascot = T.mascot && e.surface === 'terminal' && Raster
      ? <Box marginRight={1} flexShrink={0}><Raster key="oke-board-mascot" columns={sprite[0]!.length} rows={sprite.length / 2}
          cells={cellsOf(sprite, header.mascot, hexOf(T.bg, BG))} /></Box> : ''
    const top = (
      <Box flexDirection="row">
        {mascot}
        <Box flexDirection="row" flexGrow={1} flexWrap="wrap">
          {chip('orch', orch, watching, watching ? T.busy : header.orchestrator === 'none' ? T.stop : T.wait)}
          <Box flexGrow={1} width={0}>{ink(T.dim, counts ? `  ${counts}` : '', { dimColor: T.inverse, wrap: 'truncate-end' })}</Box>
          <Button key="defaults" {...bare}
            onPress={() => void update($, showDefaults, v => !v)}>{face(`new: ${onOff(d.answer)}/${onOff(d.ship)}`)}</Button>
        </Box>
      </Box>
    )
    const defaults = showing ? (
      <Box flexDirection="row" marginTop={1} flexWrap="wrap">
        {ink(T.dim, 'new sessions start with:  ', { dimColor: T.inverse })}
        <Button key="default-answer" {...bare}
          onPress={() => void act($, ['switch', '--default', 'answer', onOff(!d.answer)])}>{face(`auto-answer: ${onOff(d.answer)}`)}</Button>
        <Text> </Text>
        <Button key="default-ship" {...bare}
          onPress={() => void act($, ['switch', '--default', 'ship', onOff(!d.ship)])}>{face(`auto-ship: ${onOff(d.ship)}`)}</Button>
      </Box>
    ) : ''
    if (!rows.length) {
      return (
        <Box flexDirection="column" paddingX={1} width={width + 2}>
          {top}{defaults}
          <Box marginTop={1} flexDirection="column">
            {ink(T.dim, 'No work sessions yet.', { dimColor: T.inverse })}
            <Text wrap="wrap">
              {ink(T.dim, 'Tell the orchestrator a job, or type ', { dimColor: T.inverse })}
              {ink(T.accent, '/oke:adopt <name>', { bold: T.inverse })}
              {ink(T.dim, ' in a session.', { dimColor: T.inverse })}
            </Text>
          </Box>
        </Box>
      )
    }

    const go = (row: BoardRow, label: string) => row.cut_off ? (
      <Button key={`resume-${row.name}`} {...bare} onPress={async () => {
        $.ui.toast(`OKe: opening ${row.name} again`, { timeoutMs: TOAST_MS })
        await act($, ['resume', row.name])
      }}>{face('resume')}</Button>
    ) : (
      <Button key={`go-${row.name}`} {...bare} onPress={async () => {
        // herdr or herdr-app focuses its tab; a background session answers how to attach to it
        const hint = await act($, ['attach', row.name])
        if (hint) $.ui.toast(`OKe: ${hint}`, { timeoutMs: TOAST_MS })
      }}>{face(label)}</Button>
    )
    const DOT: Record<string, [string, string | undefined]> = { needs_you: ['!', T.wait], orchestrator: ['~', T.accent],
                                                               working: ['*', T.busy], queued: ['.', T.dim], done: ['-', T.dim] }
    const session = (row: BoardRow) => {
      const isOpen = open === row.name
      const [mark, markInk] = DOT[row.group] ?? DOT.needs_you!
      const switches = row.answer || row.ship
        ? [row.answer ? chip(`a-${row.name}`, 'answer', true) : '', row.answer && row.ship ? <Text key="sp"> </Text> : '',
           row.ship ? chip(`s-${row.name}`, 'ship', true) : '']
        : [chip(`y-${row.name}`, 'yours', false)]
      const said = row.orchestrator_said
        ? `orchestrator: ${row.orchestrator_said}${row.said_at !== null ? ` · ${ago(row.said_at, now)} ago` : ''}` : ''
      const below = row.held && row.group === 'orchestrator' ? 'orchestrator is answering' : said
      const done = row.group === 'done'
      // the terminal shrinks every part of a row that is too full, not the text alone: a Button one column short
      // drops its `]` to the next line. So all but the text say flexShrink={0}
      const dot = <Box width={2} flexShrink={0}>{T.inverse ? <Text bold>{mark}</Text> : <Text color={markInk}>{done ? '○' : '●'}</Text>}</Box>
      const name = ink(done ? T.dim : T.ink, row.name, { bold: !done, wrap: 'truncate-end' })
      const line = row.held
        ? ink(T.wait, `? ${row.held}`, { wrap: 'truncate-end', bold: T.inverse })
        : ink(row.group === 'needs_you' ? T.ink : T.dim, row.line || row.state, { wrap: 'truncate-end' })
      const waited = row.waiting_since !== null
        ? <Box marginLeft={1} flexShrink={0}>{ink(T.dim, ago(row.waiting_since, now), { dimColor: T.inverse })}</Box> : ''
      const buttons = [
        row.diff && !(row.cut_off && !isOpen) ? (  // resume takes its room
          <Box key="diff" marginLeft={1} flexShrink={0}><Button key={`diff-${row.name}`} {...bare} onPress={() => void openDiff($, row.name)}>{face('diff')}</Button></Box>
        ) : '',
        row.group === 'needs_you' && row.state !== 'queued' && !isOpen ? <Box key="go" marginLeft={1} flexShrink={0}>{go(row, 'go')}</Box> : '',
        <Box key="open" marginLeft={1} flexShrink={0}>
          <Button key={`open-${row.name}`} {...bare}
            onPress={() => void update($, opened, o => (o === row.name ? null : row.name))}>{face(isOpen ? 'v' : '>')}</Button>
        </Box>,
      ]
      const indent = narrow ? 2 : 32  // under the line's text
      return (
        <Box key={`row-${row.name}`} flexDirection="column">
          {narrow ? (
            <Box flexDirection="column">
              <Box flexDirection="row">
                {dot}
                <Box flexGrow={1}>{name}</Box>
                {buttons}
              </Box>
              <Box flexDirection="row" paddingLeft={2}>
                <Box flexDirection="row" marginRight={1} flexShrink={0}>{switches}</Box>
                <Box flexGrow={1}>{line}</Box>
                {waited}
              </Box>
            </Box>
          ) : (
            <Box flexDirection="row">
              {dot}
              <Box width={14} flexShrink={0}>{name}</Box>
              <Box width={16} flexShrink={0} flexDirection="row">{switches}</Box>
              <Box flexGrow={1}>{line}</Box>
              {waited}
              {buttons}
            </Box>
          )}
          {below && !isOpen ? (
            <Box paddingLeft={indent}>{ink(T.dim, `-> ${below}`, { wrap: 'truncate-end', dimColor: T.inverse })}</Box>
          ) : ''}
          {row.overlaps?.length && !done ? (
            <Box paddingLeft={isOpen ? 2 : indent}>
              {ink(T.wait, sameFiles(row.overlaps), { wrap: isOpen ? 'wrap' : 'truncate-end' })}
            </Box>
          ) : ''}
          {row.memo && !isOpen ? (
            <Box paddingLeft={indent}>{ink(T.wait, `memo: ${row.memo}`, { wrap: 'wrap', maxLines: 2 })}</Box>
          ) : ''}
          {isOpen ? (
            <Box flexDirection="column" paddingLeft={2} marginBottom={1}>
              {row.state === 'waiting' && row.waiting_for
                ? ink(T.wait, `waiting (${row.waiting_for})`, { bold: T.inverse }) : ''}
              {row.message ? ink(T.ink, row.message, { wrap: 'wrap' }) : ''}
              {row.asks?.length ? ink(T.wait, `${row.cut_off ? 'was at' : 'asks'}: ${row.asks.join(' / ')}`, { wrap: 'wrap' }) : ''}
              {row.held ? ink(T.wait, `held: ${row.held}`, { wrap: 'truncate-end' }) : ''}
              {said ? ink(T.accent, said, { wrap: 'truncate-end' }) : ''}
              {row.usage ? ink(T.dim, `${tokens(row.usage.out)} tokens written, ${tokens(row.usage.in)} read (+${
                tokens(row.usage.cached)} from the cache)`, { dimColor: T.inverse, wrap: 'truncate-end' }) : ''}
              <Box key="memo-behind" marginTop={1} {...behind}>
                <Input key={`memo-${row.name}-${saves}`} label="memo" placeholder="a note to yourself" rows={3} submitLabel="save"
                  value={drafts.get(row.name) ?? row.memo ?? ''}
                  onInput={(text: string) => void drafts.set(row.name, text)}
                  onSubmit={(text: string) => void saveMemo($, row.name, text)} />
              </Box>
              <Box flexDirection="row" marginTop={1} flexWrap="wrap">
                <Button key={`answer-${row.name}`} {...bare}
                  onPress={() => void act($, ['switch', row.name, 'answer', onOff(!row.answer)])}>{face(`auto-answer ${onOff(row.answer)}`)}</Button>
                <Text> </Text>
                <Button key={`ship-${row.name}`} {...bare}
                  onPress={() => void act($, ['switch', row.name, 'ship', onOff(!row.ship)])}>{face(`auto-ship ${onOff(row.ship)}`)}</Button>
                <Text> </Text>
                {row.state === 'queued' ? '' : go(row, 'go to session')}
              </Box>
            </Box>
          ) : ''}
        </Box>
      )
    }
    const closed = rows.filter(r => r.group === 'done').length
    const closedToo = await read($, showClosed)
    const sections = GROUPS.map(([g, title]) => {
      if (g === 'done' && !closedToo) return ''
      const mine = rows.filter(r => (r.group ?? 'needs_you') === g).sort((x, y) => x.name.localeCompare(y.name))
      if (!mine.length) return ''
      return (
        <Box key={`group-${g}`} flexDirection="column" marginTop={1}>
          {ink(T.section, title, { bold: true })}
          {mine.map(session)}
        </Box>
      )
    })
    return <Box flexDirection="column" paddingX={1} width={width + 2}>{top}{defaults}{sections}{closed ? (
      <Box marginTop={1}>
        <Button key="closed" {...bare} onPress={() => void update($, showClosed, v => !v)}>{face(closedToo ? 'hide closed' : `show ${closed} closed`)}</Button>
      </Box>
    ) : ''}</Box>
  })
}
