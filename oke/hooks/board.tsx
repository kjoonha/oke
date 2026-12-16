// OKe board mod: the /oke:board pane, one row per work session (`oke board --json`, every 10 s
// while the pane is open, or always in the orchestrator's session). Each row has its level and
// handoff switches, the macro buttons, go and the orchestrator's last answer. A session turning waiting, blocked or
// stopped, or a new guess the orchestrator made for it, raises one notification. All decisions live in
// bin/board.py.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { BoardHeader, BoardRow } from '../types'

const PANE = 'oke-board'
const TICK_MS = 10_000
const NOTIFY_STATES = ['waiting', 'blocked', 'stopped']  // the person is needed, or it ended

/** The macro buttons: their label and the words `oke send --macro --from user` puts in the session (typed into a
 * herdr session as the user's own input). */
export const MACROS: [string, string][] = [
  ['commit', 'Commit this.'], ['merge', 'Merge this.'], ['review', 'Get a code review of this.']]

/** The level an L button moves a session to: 1, 2, 3, then 1 again. */
export function nextLevel(level: number): number {
  return level >= 3 ? 1 : level + 1
}

const EMPTY: { header: BoardHeader, rows: BoardRow[] } = {
  header: { orchestrator: 'none', defaults: { level: 1, handoff: false } }, rows: [] }
const work = atom({ plugin: 'oke', key: 'work' } as const, EMPTY, { shape: 'work-2' })
// each session's state at the last look, so a change into waiting, blocked or stopped notifies once
const seen = atom({ plugin: 'oke', key: 'seen' } as const, {} as Record<string, string>, { shape: 'seen-1' })
// each session's guess count at the last look, so a new guess notifies once
const guessed = atom({ plugin: 'oke', key: 'guessed' } as const, {} as Record<string, number>, { shape: 'guessed-1' })

let shown = false  // the pane is open
let looking: Promise<void> | null = null
let looked = false  // a look went through: a name new after it is a session that joined
let python: string | null = null
let sessionId: string | null = null

const INK = { ink: '#15141b', white: '#f4f1ff', dim: '#8c88a3', accent: '#ff7edb', yellow: '#fede5d', red: '#fe4450', green: '#72f1b8' }
const STATE_INK: Record<string, string> = { working: INK.green, waiting: INK.yellow, blocked: INK.yellow, stopped: INK.red,
  idle: INK.dim, done: INK.dim }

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

/** OKe's home: $OKE_HOME, else ~/.oke. */
async function okeHome($: any): Promise<string> {
  const home = (await $.env.get('OKE_HOME')) || `${(await $.env.get('USERPROFILE')) || (await $.env.get('HOME'))}/.oke`
  // a Git Bash style /c/x path as c:/x, as core.native_path reads it
  return String(home).replace(/\\/g, '/').replace(/^\/([a-zA-Z])\//, '$1:/')
}

/** Whether this session is OKe's orchestrator (work.json names its session): it looks with the pane closed too. */
async function isOrchestrator($: any): Promise<boolean> {
  if (!sessionId) return false
  try {
    const data = JSON.parse(String(await $.fs.read(`${await okeHome($)}/work.json`.replace(/\\/g, '/'))))
    return data?.orchestrator?.session === sessionId
  } catch {
    return false  // no OKe here, or no orchestrator
  }
}

async function notify($: any, name: string, text: string): Promise<void> {
  try {
    await $.ui.notify(`${name}: ${text}`, { title: 'OKe', key: `oke-${name}` })
  } catch {
    // no channel, or the person turned notifications off
  }
}

/** One look: `oke board --json` into the atom, and a notification for each session that just turned waiting, blocked or
 * stopped, or that has a new guess. */
async function look($: any): Promise<void> {
  if (looking) return looking
  looking = (async () => {
    const r = await okeRun($, ['board', '--json'])
    let b: any = null
    try {
      b = JSON.parse(r.stdout.trim().split('\n').pop() || 'null')
    } catch {
      // not JSON
    }
    if (!r.ok || !b || !Array.isArray(b.rows)) return
    await update($, work, () => b)
    const before = await read($, seen)
    const guessesBefore = await read($, guessed)
    const first = !looked && Object.keys(before).length === 0
    looked = true
    const now: Record<string, string> = {}
    const guessesNow: Record<string, number> = {}
    for (const row of b.rows as BoardRow[]) {
      guessesNow[row.name] = row.guesses ?? 0
      const was = before[row.name]
      // OKe could not tell what runs: no change, so the state before it still counts
      const unknown = row.state === 'unknown'
      if (!unknown || was !== undefined) now[row.name] = unknown ? was : row.state
      // the very first look only learns what is there; after it, a session new to the board counts as a change too
      const changed = !unknown && (was !== undefined ? was !== row.state : !first)
      if (changed && NOTIFY_STATES.includes(row.state)) {
        await notify($, row.name, `${row.state}${row.line ? ` — ${row.line}` : ''}`)
      }
      // a session the board already knew, or the very first look: only a later rise counts
      const had = guessesBefore[row.name] ?? (first || was !== undefined ? guessesNow[row.name] : 0)
      if (guessesNow[row.name] > had) {
        await notify($, row.name, `the orchestrator guessed${row.last_answer ? ` — ${row.last_answer.replace(/^guess: /, '')}` : ''}`)
      }
    }
    await update($, seen, () => now)
    await update($, guessed, () => guessesNow)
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

export const register: Register = on => {
  // as a session starts: learn its id and look every 10 s (while the pane is open, or always in the orchestrator's session)
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    sessionId = await $.session.id()
    $.clock.every(TICK_MS, async () => {
      if (shown || await isOrchestrator($)) await look($)
    })
    return r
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
    const d = header.defaults
    const top = (
      <Box flexDirection="row">
        <Text color={header.orchestrator === 'alive' ? INK.green : header.orchestrator === 'unknown' ? INK.yellow : INK.red}>
          {header.orchestrator === 'alive' ? 'orchestrator'
            : header.orchestrator === 'unknown' ? 'orchestrator ? (cannot tell what runs)' : 'no orchestrator'}
        </Text>
        <Text color={INK.dim}>{'  new: '}</Text>
        <Button key="default-level" label={`L${d.level}`}
          onPress={() => void act($, ['level', '--default', String(nextLevel(d.level))])} />
        <Button key="default-handoff" label={`handoff ${d.handoff ? 'on' : 'off'}`}
          onPress={() => void act($, ['handoff', '--default', d.handoff ? 'off' : 'on'])} />
      </Box>
    )
    if (!rows.length) {
      return <Box flexDirection="column" paddingX={1}>{top}<Text color={INK.dim}>No work sessions.</Text></Box>
    }
    const cards = rows.map(row => (
      <Box key={`row-${row.name}`} flexDirection="column" marginTop={1}>
        <Box flexDirection="row">
          <Text color={INK.white} bold>{row.name}</Text>
          <Text color={STATE_INK[row.state] ?? INK.dim}>{`  ${row.state}`}</Text>
          {row.guesses ? <Text color={INK.accent}>{`  ${row.guesses} ${row.guesses === 1 ? 'guess' : 'guesses'}`}</Text> : ''}
        </Box>
        {row.line ? <Text color={INK.dim} wrap="truncate-end">{row.line}</Text> : ''}
        {row.warning ? <Text color={INK.yellow} wrap="truncate-end">{`! ${row.warning.split('\n')[0]}`}</Text> : ''}
        {row.last_answer ? <Text color={INK.dim} wrap="truncate-end">{`answered: ${row.last_answer}`}</Text> : ''}
        <Box flexDirection="row">
          <Button key={`level-${row.name}`} label={`L${row.level}`}
            onPress={() => void act($, ['level', row.name, String(nextLevel(row.level))])} />
          <Button key={`handoff-${row.name}`} label={`handoff ${row.handoff ? 'on' : 'off'}`}
            onPress={() => void act($, ['handoff', row.name, row.handoff ? 'off' : 'on'])} />
          {MACROS.map(([label, words]) => (
            <Button key={`${label}-${row.name}`} label={label}
              onPress={() => void act($, ['send', row.name, '--macro', '--from', 'user', '--', words])} />
          ))}
          <Button key={`go-${row.name}`} label="go" onPress={async () => {
            const hint = await act($, ['attach', row.name])
            if (hint) $.ui.toast(`OKe: ${hint}`, { timeoutMs: 8000 })
          }} />
        </Box>
      </Box>
    ))
    return <Box flexDirection="column" paddingX={1}>{top}{cards}</Box>
  })
}

