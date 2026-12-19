// OKe board mod: the /oke:board pane (`oke board --json`, every 10 s while the pane is open, or always in the
// orchestrator's session). Sessions are grouped by whose turn it is (needs you, for the orchestrator, working,
// done); each is one line (its switches, its last line or held popup, a button) and one more for the
// orchestrator's last word to it; opened, a row shows its whole message and its buttons. `theme` in config.json
// colors it (hooks/theme.ts). A session turning waiting or stopped raises one notification. The mod also gives the
// orchestrator's session the name the CLI says (`oke where --json`) while work.json registers it, and gives the
// name up once another session took over. Above the prompt of the orchestrator and of every work session it draws
// the band (`oke band --json`): a small sprite and one line saying whether the orchestrator watches; an adopted
// session takes the name OKe gave it. All decisions live in bin/.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { BandInfo, BoardHeader, BoardRow } from '../types'
import { BAND_BG, bandLine, type BandSize, cellsOf, framesOf } from './band'
import { hexOf, type Theme, themeOf } from './theme'

const PANE = 'oke-board'
const TICK_MS = 10_000
const NOTIFY_STATES = ['waiting', 'stopped']  // the person may be needed, or it ended

const EMPTY: { header: BoardHeader, rows: BoardRow[] } = {
  header: { orchestrator: 'none', watching: false, defaults: { answer: false, ship: false }, theme: 'default',
            mascot: 'cat' }, rows: [] }
const work = atom({ plugin: 'oke', key: 'work' } as const, EMPTY, { shape: 'work-3' })
// each session's state at the last look, so a change into waiting or stopped notifies once
const seen = atom({ plugin: 'oke', key: 'seen' } as const, {} as Record<string, string>, { shape: 'seen-1' })
// whether this session took the orchestrator's name
const named = atom({ plugin: 'oke', key: 'named' } as const, false, { shape: 'named-1' })
// the row shown open, and whether the switches of new sessions show
const opened = atom({ plugin: 'oke', key: 'opened' } as const, null as string | null, { shape: 'opened-1' })
const showDefaults = atom({ plugin: 'oke', key: 'showDefaults' } as const, false, { shape: 'show-defaults-1' })
// this session's band at the last ask
const band = atom({ plugin: 'oke', key: 'band' } as const, null as BandInfo | null, { shape: 'band-1' })
// the name this session took as an adopted work session
const workName = atom({ plugin: 'oke', key: 'workName' } as const, null as string | null, { shape: 'work-name-1' })

let shown = false  // the pane is open
let looking: Promise<void> | null = null
let looked = false  // a look went through: a name new after it is a session that joined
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
const OUTSIDE_EVERY = 6
// the band as last drawn, for the blits: its site (null while nothing is drawn), size and mascot
let bandId: string | null = null
let drawn: { mascot: string, size: BandSize } | null = null
let busy = false
let frame = 0
let colorless = false  // the terminal shows no color (command.run's presentation says): the board draws plain

const MAX_WIDTH = 100  // the board's content, in columns
const GROUPS = [['needs_you', 'NEEDS YOU'], ['orchestrator', 'FOR THE ORCHESTRATOR'], ['working', 'WORKING'],
                ['done', 'DONE']] as const
const COUNTED: Record<string, string> = { needs_you: 'needs you', orchestrator: 'for the orchestrator', working: 'working' }

/** How long ago `at` (seconds since the epoch) was, from `now` (milliseconds): 12s, 4m, 3h, 2d. */
function ago(at: number, now: number): string {
  const s = Math.max(0, Math.round(now / 1000 - at))
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86_400 ? `${Math.floor(s / 3600)}h`
    : `${Math.floor(s / 86_400)}d`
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

/** Run `oke.py <args>`: its exit code, stdout and stderr. */
async function okeRun($: any, args: string[]): Promise<{ ok: boolean, stdout: string, err: string }> {
  const py = await findPython($)
  if (!py) return { ok: false, stdout: '', err: 'no python' }
  try {
    const r = await $.process.run([py, `${$.plugin.root}/bin/oke.py`.replace(/\\/g, '/'), ...args], { timeoutMs: 120_000 })
    return { ok: r.exitCode === 0, stdout: String(r.stdout ?? ''), err: String(r.stderr ?? '').trim() }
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

/** Take the orchestrator's name while registered; give it up once another session is. A rename lands once the
 * session is idle: one asked for and not landed yet is not asked again. */
async function nameSession($: any, orchestrator: boolean): Promise<void> {
  if (!where || orchestrator === await read($, named)) return
  const want = orchestrator ? where.orchestrator_name : where.former_name
  if (issued === want) return
  issued = want
  try {
    await $.command.run({ command: 'rename', args: want })
    await update($, named, () => orchestrator)
  } catch {
    // the session ends, or refused: the next tick asks again
  } finally {
    if (issued === want) issued = null
  }
}

/** An adopted work session takes the name OKe gave it, once: as `nameSession`, one rename pending at a time. */
async function nameWork($: any, info: BandInfo | null): Promise<void> {
  const want = info?.role === 'work' && info.adopted ? info.name : null
  if (!want || want === await read($, workName) || issued === want) return
  issued = want
  try {
    await $.command.run({ command: 'rename', args: want })
    await update($, workName, () => want)
  } catch {
    // the session ends, or refused: the next tick asks again
  } finally {
    if (issued === want) issued = null
  }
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
    // unchanged, the band is not drawn again (a draw starts its sprite over)
    if (JSON.stringify(info) !== JSON.stringify(await read($, band))) await update($, band, () => info)
    void nameWork($, info)  // never wait here: a rename lands once the session is idle
  } finally {
    asking = false
  }
}

async function notify($: any, name: string, text: string): Promise<void> {
  try {
    await $.ui.notify(`${name}: ${text}`, { title: 'OKe', key: `oke-${name}` })
  } catch {
    // no channel, or the person turned notifications off
  }
}

/** One look: `oke board --json` into the atom, and a notification for each session that just turned waiting or
 * stopped. */
async function look($: any): Promise<void> {
  if (looking) return looking
  looking = (async () => {
    const r = await okeRun($, ['board', '--json'])
    const b = lastJson(r.stdout)
    if (!r.ok || !b || !Array.isArray(b.rows)) return
    await update($, work, () => b)
    const before = await read($, seen)
    const first = !looked && Object.keys(before).length === 0
    looked = true
    const now: Record<string, string> = {}
    for (const row of b.rows as BoardRow[]) {
      const was = before[row.name]
      // OKe could not tell what runs: no change, so the state before it still counts
      const unknown = row.state === 'unknown'
      const kept = unknown ? was : row.state
      if (kept !== undefined) now[row.name] = kept
      // the very first look only learns what is there; after it, a session new to the board counts as a change too
      const changed = !unknown && (was !== undefined ? was !== row.state : !first)
      if (changed && NOTIFY_STATES.includes(row.state)) {
        const what = row.waiting_for ? ` (${row.waiting_for})` : ''
        await notify($, row.name, `${row.state}${what}${row.line ? ` — ${row.line}` : ''}`)
      }
    }
    await update($, seen, () => now)
  })()
  try {
    await looking
  } finally {
    looking = null
  }
}

/** Run an oke command from a button, then look again; a failure goes to a toast. */
async function act($: any, args: string[]): Promise<string> {
  const r = await okeRun($, args)
  if (!r.ok) $.ui.toast(`OKe: ${r.err || `oke ${args[0]} failed`}`, { timeoutMs: 8000 })
  await look($)
  return r.stdout.trim()
}

const onOff = (on: boolean) => (on ? 'on' : 'off')

export const register: Register = on => {
  // as a session starts: learn its id; every 10 s ask for the band, keep the orchestrator's name right and look
  // (while the pane is open, or always in the orchestrator's session)
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    sessionId = await $.session.id()
    void askBand($)  // the band shows from the start, not 10 s in
    $.clock.every(TICK_MS, async () => {
      void askBand($)  // never wait here either: the naming and the looks go on as before
      const orchestrator = await isOrchestrator($)
      if (orchestrator !== null) void nameSession($, orchestrator)  // never wait here: the looks go on meanwhile
      if (shown || orchestrator || (orchestrator === null && await read($, named))) await look($)
    })
    // the sprite bobs every 400 ms while a turn runs, at half speed while not
    $.clock.every(400, () => {
      if (!bandId || !drawn) return
      frame += 1
      if (!busy && frame % 2) return
      const frames = framesOf(drawn.mascot, drawn.size)
      const at = Math.floor(busy ? frame : frame / 2) % frames.length
      void $.ui.blit({ requestId: bandId, key: 'oke-band', cells: cellsOf(frames[at]!, drawn.mascot) })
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
    const ink = themeOf(info.theme, info.mascot, colorless).bandInk
    const line = <Text color={ink} wrap="truncate-end">{bandLine(info)}</Text>
    busy = e.props.isWorking
    // no Raster here: the line alone, and the terminal's band, if one is drawn too, keeps its blits
    if (e.surface !== 'terminal' || !Raster) return line
    drawn = { mascot: info.mascot, size: info.size }
    bandId = e.requestId
    const frames = framesOf(info.mascot, info.size)
    const sprite = frames[0]
    return (
      <Box flexDirection="row" backgroundColor={BAND_BG}>
        <Raster key="oke-band" columns={sprite[0]!.length} rows={sprite.length / 2}
          cells={cellsOf(frames[0]!, info.mascot)} />
        <Box marginLeft={1}>{line}</Box>
      </Box>
    )
  })

  // /oke:board is the plugin's command (commands/board.md): with the mod loaded it opens the pane
  on('command.run', { command: 'oke:board' }, async ($, e: any) => {
    shown = true
    colorless = e?.presentation?.isColorless === true
    await look($)
    const theme = themeOf((await read($, work)).header.theme, (await read($, work)).header.mascot, colorless)
    await $.ui.open({ id: PANE, title: 'OKe board', ...(theme.bg ? { backgroundColor: theme.bg } : {}) })
    return { text: 'OKe board opened.' }
  })

  on('ui.close', async ($, e: any, next) => {
    if (e.id === PANE) shown = false
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button, Raster } = $.ui.resolve(e) as any
    shown = true  // drawn, so open: also after a reload cleared the flag
    const { header, rows } = await read($, work)
    const open = await read($, opened)
    const T: Theme = themeOf(header.theme, header.mascot, colorless)
    const now = await $.clock.now()
    // no wider than MAX_WIDTH: on a wide pane the buttons stay beside the text, not at the far edge
    const cols = Number((e.props as any)?.bodyColumns) || MAX_WIDTH + 2
    const width = Math.min(cols - 2, MAX_WIDTH)
    // a cell of color: a switch that is on, the orchestrator's state; plain: inverse
    const chip = (key: string, label: string, lit: boolean, bg?: string) => T.inverse
      ? <Text key={key} inverse={lit} bold={lit} dimColor={!lit}>{lit ? ` ${label} ` : `(${label})`}</Text>
      : <Text key={key} color={lit ? T.chipInk : T.chipOffInk} backgroundColor={bg ?? (lit ? T.chipOn : T.chipOff)}
          bold={lit}>{` ${label} `}</Text>
    const ink = (color: string | undefined, text: string, more: Record<string, any> = {}) =>
      <Text color={T.inverse ? undefined : color} {...more}>{text}</Text>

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
      ? <Box marginRight={1}><Raster key="oke-board-mascot" columns={sprite[0]!.length} rows={sprite.length / 2}
          cells={cellsOf(sprite, header.mascot, hexOf(T.bg, BAND_BG))} /></Box> : ''
    const top = (
      <Box flexDirection="row">
        {mascot}
        <Box flexDirection="row" flexGrow={1}>
          {chip('orch', orch, watching, watching ? T.busy : header.orchestrator === 'none' ? T.stop : T.wait)}
          <Box flexGrow={1}>{ink(T.dim, counts ? `  ${counts}` : '', { dimColor: T.inverse, wrap: 'truncate-end' })}</Box>
          <Button key="defaults" label={`new: ${onOff(d.answer)}/${onOff(d.ship)}`}
            onPress={() => void update($, showDefaults, v => !v)} />
        </Box>
      </Box>
    )
    const defaults = showing ? (
      <Box flexDirection="row" marginTop={1}>
        {ink(T.dim, 'new sessions start with:  ', { dimColor: T.inverse })}
        <Button key="default-answer" label={`auto-answer: ${onOff(d.answer)}`}
          onPress={() => void act($, ['switch', '--default', 'answer', onOff(!d.answer)])} />
        <Text> </Text>
        <Button key="default-ship" label={`auto-ship: ${onOff(d.ship)}`}
          onPress={() => void act($, ['switch', '--default', 'ship', onOff(!d.ship)])} />
      </Box>
    ) : ''
    if (!rows.length) {
      return (
        <Box flexDirection="column" paddingX={1} width={width + 2}>
          {top}{defaults}
          <Box marginTop={1} flexDirection="column">
            {ink(T.dim, 'No work sessions yet.', { dimColor: T.inverse })}
            <Box flexDirection="row">
              {ink(T.dim, 'Tell the orchestrator a job, or type ', { dimColor: T.inverse })}
              {ink(T.accent, '/oke:adopt <name>', { bold: T.inverse })}
              {ink(T.dim, ' in a session.', { dimColor: T.inverse })}
            </Box>
          </Box>
        </Box>
      )
    }

    const go = (row: BoardRow, label: string) => (
      <Button key={`go-${row.name}`} label={label} onPress={async () => {
        // herdr focuses its tab; a background session answers how to attach to it
        const hint = await act($, ['attach', row.name])
        if (hint) $.ui.toast(`OKe: ${hint}`, { timeoutMs: 8000 })
      }} />
    )
    const DOT: Record<string, [string, string | undefined]> = { needs_you: ['!', T.wait], orchestrator: ['~', T.accent],
                                                               working: ['*', T.busy], done: ['-', T.dim] }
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
      return (
        <Box key={`row-${row.name}`} flexDirection="column">
          <Box flexDirection="row">
            <Box width={2}>{T.inverse ? <Text bold>{mark}</Text> : <Text color={markInk}>{done ? '○' : '●'}</Text>}</Box>
            <Box width={14}>{ink(done ? T.dim : T.ink, row.name, { bold: !done, wrap: 'truncate-end' })}</Box>
            <Box width={16} flexDirection="row">{switches}</Box>
            <Box flexGrow={1}>
              {row.held
                ? ink(T.wait, `? ${row.held}`, { wrap: 'truncate-end', bold: T.inverse })
                : ink(row.group === 'needs_you' ? T.ink : T.dim, row.line || row.state, { wrap: 'truncate-end' })}
            </Box>
            {row.group === 'needs_you' && !isOpen ? <Box marginLeft={1}>{go(row, 'go')}</Box> : ''}
            <Box marginLeft={1}>
              <Button key={`open-${row.name}`} label={isOpen ? 'v' : '>'}
                onPress={() => void update($, opened, o => (o === row.name ? null : row.name))} />
            </Box>
          </Box>
          {below && !isOpen ? (
            <Box paddingLeft={32}>{ink(T.dim, `-> ${below}`, { wrap: 'truncate-end', dimColor: T.inverse })}</Box>
          ) : ''}
          {isOpen ? (
            <Box flexDirection="column" paddingLeft={2} marginBottom={1}>
              {row.state === 'waiting' && row.waiting_for
                ? ink(T.wait, `waiting (${row.waiting_for})`, { bold: T.inverse }) : ''}
              {row.message ? ink(T.ink, row.message, { wrap: 'wrap' }) : ''}
              {row.held ? ink(T.wait, `held: ${row.held}`, { wrap: 'truncate-end' }) : ''}
              {said ? ink(T.accent, said, { wrap: 'truncate-end' }) : ''}
              <Box flexDirection="row" marginTop={1}>
                <Button key={`answer-${row.name}`} label={`auto-answer ${onOff(row.answer)}`}
                  onPress={() => void act($, ['switch', row.name, 'answer', onOff(!row.answer)])} />
                <Text> </Text>
                <Button key={`ship-${row.name}`} label={`auto-ship ${onOff(row.ship)}`}
                  onPress={() => void act($, ['switch', row.name, 'ship', onOff(!row.ship)])} />
                <Text> </Text>
                {go(row, 'go to session')}
              </Box>
            </Box>
          ) : ''}
        </Box>
      )
    }
    const sections = GROUPS.map(([g, title]) => {
      const mine = rows.filter(r => (r.group ?? 'needs_you') === g).sort((x, y) => x.name.localeCompare(y.name))
      if (!mine.length) return ''
      return (
        <Box key={`group-${g}`} flexDirection="column" marginTop={1}>
          {ink(T.section, title, { bold: true })}
          {mine.map(session)}
        </Box>
      )
    })
    return <Box flexDirection="column" paddingX={1} width={width + 2}>{top}{defaults}{sections}</Box>
  })
}
