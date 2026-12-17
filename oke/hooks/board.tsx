// OKe board mod: the /oke:board pane, one row per work session (`oke board --json`, every 10 s while the pane is
// open, or always in the orchestrator's session). Each row shows the state as the runtime reports it, the last
// message as it is (it folds to its last line), a held popup, the orchestrator's last message to it, its two
// switches and a go button. A session turning waiting or stopped raises one notification. The mod also gives the
// orchestrator's session the name the CLI says (`oke where --json`) while work.json registers it, and gives the
// name up once another session took over. Above the prompt of the orchestrator and of every work session it draws
// the band (`oke band --json`): a small sprite and one line saying whether the orchestrator watches; an adopted
// session takes the name OKe gave it. All decisions live in bin/.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { BandInfo, BoardHeader, BoardRow } from '../types'
import { BAND_BG, bandLine, cellsOf, framesOf, SPRITES } from './band'

const PANE = 'oke-board'
const TICK_MS = 10_000
const NOTIFY_STATES = ['waiting', 'stopped']  // the person may be needed, or it ended

const EMPTY: { header: BoardHeader, rows: BoardRow[] } = {
  header: { orchestrator: 'none', watching: false, defaults: { before: false, after: false } }, rows: [] }
const work = atom({ plugin: 'oke', key: 'work' } as const, EMPTY, { shape: 'work-3' })
// each session's state at the last look, so a change into waiting or stopped notifies once
const seen = atom({ plugin: 'oke', key: 'seen' } as const, {} as Record<string, string>, { shape: 'seen-1' })
// whether this session took the orchestrator's name
const named = atom({ plugin: 'oke', key: 'named' } as const, false, { shape: 'named-1' })
// the rows whose message shows only its last line
const folded = atom({ plugin: 'oke', key: 'folded' } as const, {} as Record<string, boolean>, { shape: 'folded-1' })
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
// the band as last drawn, for the blits: its site (null while nothing is drawn), size, body, mood and frame
let bandId: string | null = null
let drawn: { size: keyof typeof SPRITES, body: 'c' | 'e' } | null = null
let busy = false
let frame = 0

const INK = { ink: '#15141b', white: '#f4f1ff', dim: '#8c88a3', accent: '#ff7edb', yellow: '#fede5d', red: '#fe4450', green: '#72f1b8' }
const STATE_INK: Record<string, string> = { busy: INK.green, waiting: INK.yellow, stopped: INK.red, idle: INK.dim }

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
      const frames = framesOf(drawn.size, busy ? 'busy' : 'idle')
      const at = Math.floor(busy ? frame : frame / 2) % frames.length
      void $.ui.blit({ requestId: bandId, key: 'oke-band', cells: cellsOf(frames[at]!, drawn.body) })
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
    const line = <Text color={INK.white} wrap="truncate-end">{bandLine(info)}</Text>
    busy = e.props.isWorking
    // no Raster here: the line alone, and the terminal's band, if one is drawn too, keeps its blits
    if (e.surface !== 'terminal' || !Raster) return line
    const sprite = SPRITES[info.size]
    drawn = { size: info.size, body: info.role === 'orchestrator' ? 'c' : 'e' }
    bandId = e.requestId
    const frames = framesOf(info.size, busy ? 'busy' : 'idle')
    return (
      <Box flexDirection="row" backgroundColor={BAND_BG}>
        <Raster key="oke-band" columns={sprite[0]!.length} rows={sprite.length / 2}
          cells={cellsOf(frames[0]!, drawn.body)} />
        <Box marginLeft={1}>{line}</Box>
      </Box>
    )
  })

  // /oke:board is the plugin's command (commands/board.md): with the mod loaded it opens the pane
  on('command.run', { command: 'oke:board' }, async $ => {
    shown = true
    await look($)
    await $.ui.open({ id: PANE, title: 'OKe board', backgroundColor: INK.ink })
    return { text: 'OKe board opened.' }
  })

  on('ui.close', async ($, e: any, next) => {
    if (e.id === PANE) shown = false
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e) as any
    shown = true  // drawn, so open: also after a reload cleared the flag
    const { header, rows } = await read($, work)
    const fold = await read($, folded)
    const d = header.defaults
    const orch = header.orchestrator === 'alive'
      ? (header.watching ? 'orchestrator watching' : 'orchestrator (not watching)')
      : header.orchestrator === 'unknown' ? 'orchestrator ? (cannot tell what runs)' : 'no orchestrator'
    const top = (
      <Box flexDirection="row">
        <Text color={header.orchestrator === 'alive' && header.watching ? INK.green
          : header.orchestrator === 'none' ? INK.red : INK.yellow}>{orch}</Text>
        <Text color={INK.dim}>{'  new: '}</Text>
        <Button key="default-before" label={`before ${onOff(d.before)}`}
          onPress={() => void act($, ['switch', '--default', 'before', onOff(!d.before)])} />
        <Button key="default-after" label={`after ${onOff(d.after)}`}
          onPress={() => void act($, ['switch', '--default', 'after', onOff(!d.after)])} />
      </Box>
    )
    if (!rows.length) {
      return <Box flexDirection="column" paddingX={1}>{top}<Text color={INK.dim}>No work sessions.</Text></Box>
    }
    const cards = rows.map(row => (
      <Box key={`row-${row.name}`} flexDirection="column" marginTop={1}>
        <Box flexDirection="row">
          <Text color={INK.white} bold>{row.name}</Text>
          <Text color={STATE_INK[row.state] ?? INK.dim}>
            {`  ${row.state}${row.waiting_for ? ` (${row.waiting_for})` : ''}`}
          </Text>
        </Box>
        {row.message ? (
          <Box flexDirection="row">
            <Box flexGrow={1}>
              <Text color={INK.dim} wrap="wrap">{fold[row.name] ? row.line : row.message}</Text>
            </Box>
            <Button key={`fold-${row.name}`} label={fold[row.name] ? 'unfold' : 'fold'}
              onPress={() => void update($, folded, f => ({ ...f, [row.name]: !f[row.name] }))} />
          </Box>
        ) : ''}
        {row.held ? <Text color={INK.yellow} wrap="truncate-end">{`held: ${row.held}`}</Text> : ''}
        {row.orchestrator_said
          ? <Text color={INK.accent} wrap="truncate-end">{`orchestrator: ${row.orchestrator_said}`}</Text> : ''}
        <Box flexDirection="row">
          <Button key={`before-${row.name}`} label={`before ${onOff(row.before)}`}
            onPress={() => void act($, ['switch', row.name, 'before', onOff(!row.before)])} />
          <Button key={`after-${row.name}`} label={`after ${onOff(row.after)}`}
            onPress={() => void act($, ['switch', row.name, 'after', onOff(!row.after)])} />
          <Button key={`go-${row.name}`} label="go to session" onPress={async () => {
            // herdr focuses its tab; a background session answers how to attach to it
            const hint = await act($, ['attach', row.name])
            if (hint) $.ui.toast(`OKe: ${hint}`, { timeoutMs: 8000 })
          }} />
        </Box>
      </Box>
    ))
    return <Box flexDirection="column" paddingX={1}>{top}{cards}</Box>
  })
}
