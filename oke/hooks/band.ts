// OKe's band, pure: the mascot sprites, their two frames, the Raster cells they encode to and the line beside them.
// A sprite is square in pixels; each terminal cell is an upper half block holding two pixels, so a sprite of
// height h takes h / 2 rows: 2, 3 or 4, never more.
import type { BandInfo } from '../types'

export type BandSize = 'small' | 'medium' | 'large'

// a blob with headphones (p) and a neon visor (v, w), its mouth m; c is the body, painted per role
export const SPRITES: Record<BandSize, string[]> = {
  large: ['.pppppp.', 'p.cccc.p', 'pccccccp', 'pvwvvwvp', '.cccccc.', '.ccmmcc.', '.cccccc.', '.c....c.'],
  medium: ['.pppp.', 'p.cc.p', 'pwvvwp', '.cccc.', '.cmmc.', '.c..c.'],
  small: ['.pp.', 'pwwp', 'cmmc', 'c..c'],
}

const BG = 0x1e1433  // the band's background: empty pixels take it, and so does the Box behind the line
const PALETTE: Record<string, number> = {
  '.': BG, p: 0xff7ad9, c: 0xb9a6ff, e: 0x6aa0ff, v: 0x2de2e6, w: 0xffffff, m: 0xff5c8a,
}

/** The sprite and the sprite bobbed one pixel down. Idle has the same two: the mod plays them at half speed. */
export function framesOf(size: BandSize, _mood: 'busy' | 'idle'): string[][] {
  const sprite = SPRITES[size]
  const bobbed = ['.'.repeat(sprite[0]!.length), ...sprite.slice(0, -1)]
  return [sprite, bobbed]
}

/** `frame` as Raster cells (RasterProps: base64 of [codePoint, fg, bg] u32 words): ▀ with the top pixel as its
 * foreground, the bottom as its background; `c` takes the role's body color (`c` orchestrator, `e` work session). */
export function cellsOf(frame: string[], body: 'c' | 'e'): string {
  const width = frame[0]?.length ?? 0
  const rows = Math.floor(frame.length / 2)
  const color = (ch: string | undefined) => PALETTE[ch === 'c' ? body : ch ?? '.'] ?? BG
  const words = new Uint32Array(width * rows * 3)
  for (let row = 0; row < rows; row++) {
    for (let col = 0; col < width; col++) {
      words.set([0x2580, color(frame[row * 2]?.[col]), color(frame[row * 2 + 1]?.[col])], (row * width + col) * 3)
    }
  }
  return (new Uint8Array(words.buffer) as any).toBase64()
}

export const BAND_BG = `#${BG.toString(16).padStart(6, '0')}`

const onOff = (on: boolean) => (on ? 'on' : 'off')

/** The line beside the sprite: whether the orchestrator watches this session, or how many it watches. */
export function bandLine(info: BandInfo): string {
  if (info.role === 'orchestrator') {
    if (info.state === 'watching') return `oke-orchestrator ♫ watching · ${info.watched} session${info.watched === 1 ? '' : 's'} switched on`  // a closed one too
    if (info.state === 'resting') return 'oke-orchestrator ☾ no session switched on'
    return 'oke-orchestrator ✗ not watching'
  }
  const name = info.name ?? ''
  if (info.state === 'watching') return `${name} ♫ orchestrator watching · before ${onOff(info.before)} · after ${onOff(info.after)}`
  if (info.state === 'resting') return `${name} ☾ yours (switches off)`
  return `${name} ✗ no orchestrator watching`
}
