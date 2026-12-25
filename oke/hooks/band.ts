// OKe's band, pure: the mascots, their two frames per size, the Raster cells they encode to and the line beside them.
// A frame is near square in pixels (a small one is a pixel wider, so two eyes have a pixel between them); each
// terminal cell is an upper half block holding two pixels, so a frame of height h takes h / 2 rows: 2, 3 or 4.
import type { BandInfo } from '../types'

export type BandSize = 'small' | 'medium' | 'large'
export type Mascot = 'cat' | 'slime' | 'ghost' | 'bunny' | 'heart' | 'star' | 'moon' | 'coffee' | 'campfire' | 'rocket' | 'tulip' | 'sprout' | 'crown' | 'house' | 'umbrella' | 'icecream' | 'bell' | 'raincloud' | 'note' | 'robot' | 'gift' | 'tree' | 'mushroom'

/** The mascot `band_mascot` falls back to. */
export const DEFAULT_MASCOT: Mascot = 'cat'

// pixels: '.' the band's background, c the role's color, k dark, w white, m pink, o orange, y yellow, g green, t tan,
// b brown, s cream, v cyan. Each size is drawn on its own, never scaled, and must read by its outline at 5 x 4 pixels.
// Frame two is the motion: a blink, a flicker, a twinkle.
type Frames = [string[], string[]]
export const MASCOTS: Record<Mascot, Record<BandSize, Frames>> = {
  cat: {  // ears; blinks
    small: [['c...c', 'ccccc', 'ckckc', 'ccmcc'], ['c...c', 'ccccc', 'ccccc', 'ccmcc']],
    medium: [['c....c', 'cc..cc', 'cccccc', 'ckcckc', 'cccccc', 'ccmmcc'],
             ['c....c', 'cc..cc', 'cccccc', 'cccccc', 'cccccc', 'ccmmcc']],
    large: [['c......c', 'cc....cc', 'cmc..cmc', 'cccccccc', 'cckcckcc', 'cckcckcc', 'cccmmccc', '.cccccc.'],
            ['c......c', 'cc....cc', 'cmc..cmc', 'cccccccc', 'cccccccc', 'ckkcckkc', 'cccmmccc', '.cccccc.']],
  },
  slime: {  // a drop; squashes
    small: [['.ccc.', 'ckckc', 'ccccc', 'ccccc'], ['.....', 'ccccc', 'ckckc', 'ccccc']],
    medium: [['..cc..', '.cwcc.', 'cccccc', 'ckcckc', 'cmccmc', 'cccccc'],
             ['......', '.cccc.', 'cwcccc', 'ckcckc', 'cmccmc', 'cccccc']],
    large: [['...cc...', '..cccc..', '.cwcccc.', 'cwcccccc', 'cckcckcc', 'cmkcckmc', 'cccccccc', '.cccccc.'],
            ['........', '...cc...', '.cwcccc.', 'cwcccccc', 'cckcckcc', 'cmkcckmc', 'cccccccc', 'cccccccc']],
  },
  ghost: {  // a wavy hem; it waves
    small: [['.ccc.', 'ckckc', 'ccccc', 'c.c.c'], ['.ccc.', 'ckckc', 'ccccc', '.c.c.']],
    medium: [['.cccc.', 'cccccc', 'ckcckc', 'cmccmc', 'cccccc', 'c.cc.c'],
             ['.cccc.', 'cccccc', 'ckcckc', 'cmccmc', 'cccccc', '.cc.cc']],
    large: [['..cccc..', '.cccccc.', 'cwcccccc', 'cckcckcc', 'cckcckcc', 'cmccccmc', 'cccccccc', 'c.cc.cc.'],
            ['..cccc..', '.cccccc.', 'cwcccccc', 'cckcckcc', 'cckcckcc', 'cmccccmc', 'cccccccc', '.cc.cc.c']],
  },
  bunny: {  // long ears; one flops
    small: [['.c.c.', 'ccccc', 'ckckc', 'ccmcc'], ['.c...', 'cccc.', 'ckckc', 'ccmcc']],
    medium: [['.c..c.', '.m..m.', 'cccccc', 'ckcckc', 'ccmmcc', 'cccccc'],
             ['.c....', '.m..cc', 'cccccc', 'ckcckc', 'ccmmcc', 'cccccc']],
    large: [['.cc..cc.', '.cm..mc.', '.cm..mc.', 'cccccccc', 'cckcckcc', 'cmccccmc', 'cccmmccc', '.cccccc.'],
            ['.cc.....', '.cm..ccc', '.cm..mcc', 'cccccccc', 'cckcckcc', 'cmccccmc', 'cccmmccc', '.cccccc.']],
  },
  heart: {  // glints, beats
    small: [['cc.cc', 'ccccc', '.ccc.', '..c..'], ['cc.cc', 'cwccc', '.ccc.', '..c..']],
    medium: [['.cc.cc.', 'cwccccc', 'ccccccc', '.ccccc.', '..ccc..', '...c...'],
             ['.......', '.cc.cc.', '.cwccc.', '..ccc..', '...c...', '.......']],
    large: [['.ccc.ccc.', 'cwwcccccc', 'cwccccccc', 'ccccccccc', '.ccccccc.', '..ccccc..', '...ccc...', '....c....'],
            ['.........', '..cc.cc..', '.cwccccc.', '.ccccccc.', '..ccccc..', '...ccc...', '....c....', '.........']],
  },
  star: {  // twinkles
    small: [['..c..', 'ccccc', '.ccc.', '.c.c.'], ['..w..', 'cwwwc', '.cwc.', '.c.c.']],
    medium: [['...c...', 'ccccccc', '.ccccc.', '..ccc..', '.cc.cc.', '.c...c.'],
             ['...w...', 'cwwwwwc', '.cwwwc.', '..ccc..', '.cc.cc.', '.c...c.']],
    large: [['....c....', '...ccc...', 'ccccccccc', '.cckckcc.', '..ccccc..', '..ccccc..', '.ccc.ccc.', '.c.....c.'],
            ['....w....', '...www...', 'cwwwwwwwc', '.cckckcc.', '..ccccc..', '..ccccc..', '.ccc.ccc.', '.c.....c.']],
  },
  moon: {  // a crescent; its star moves
    small: [['.cc.y', 'cc...', 'cc...', '.ccc.'], ['.cc..', 'cc..y', 'cc...', '.ccc.']],
    medium: [['.ccc..', 'ccc..y', 'cc....', 'cc....', 'ccc..c', '.cccc.'],
             ['.ccc.y', 'ccc...', 'cc....', 'cc..y.', 'ccc..c', '.cccc.']],
    large: [['..ccc...', '.ccc...y', 'ccc.....', 'ccc..y..', 'ccc.....', 'cccc...c', '.cccccc.', '..cccc..'],
            ['..ccc..y', '.ccc....', 'ccc..y..', 'ccc.....', 'ccc.....', 'cccc...c', '.cccccc.', '..cccc..']],
  },
  coffee: {  // a cup; steam
    small: [['w.w..', 'cbbc.', 'ccccc', 'cccc.'], ['.w.w.', 'cbbc.', 'ccccc', 'cccc.']],
    medium: [['.w.w...', '..w.w..', 'ccccccc', 'ccccc.c', 'ccccccc', '.ccc...'],
             ['..w.w..', '.w.w...', 'ccccccc', 'ccccc.c', 'ccccccc', '.ccc...']],
    large: [['..w..w..', '.w..w...', 'cbbbbc..', 'cccccccc', 'cccccc.c', 'cccccccc', 'cccccc..', '.cccc...'],
            ['.w..w...', '..w..w..', 'cbbbbc..', 'cccccccc', 'cccccc.c', 'cccccccc', 'cccccc..', '.cccc...']],
  },
  campfire: {  // flames on logs; flickers
    small: [['..o..', '.oyo.', 'oyyyo', 'ccccc'], ['.o...', '.oyo.', 'oyyyo', 'ccccc']],
    medium: [['..o...', '..oo..', '.oyyo.', 'oyyyyo', '.oyyo.', 'cccccc'],
             ['...o..', '..oo..', '.oyyo.', 'oyywyo', '.oyyo.', 'cccccc']],
    large: [['...o....', '...oo...', '..oooo..', '.ooyyoo.', '.oyyyyo.', '.oywwyo.', 'cccccccc', '.cc..cc.'],
            ['....o...', '..ooo...', '..oooo..', '.ooyyoo.', '.oywyyo.', '.oyywyo.', 'cccccccc', '.cc..cc.']],
  },
  rocket: {  // its flame burns
    small: [['..c..', '.wvw.', '.www.', 'c.o.c'], ['..c..', '.wvw.', '.www.', 'c.y.c']],
    medium: [['...c...', '..ccc..', '..wvw..', '..www..', '.cwwwc.', '.c.o.c.'],
             ['...c...', '..ccc..', '..wvw..', '..www..', '.cwwwc.', '.c.y.c.']],
    large: [['....c....', '...ccc...', '...wvw...', '...www...', '..cwwwc..', '.ccwwwcc.', '.c..o..c.', '....y....'],
            ['....c....', '...ccc...', '...wvw...', '...www...', '..cwwwc..', '.ccwwwcc.', '.c..y..c.', '....o....']],
  },
  tulip: {  // leaves spread
    small: [['.c.c.', '.ccc.', 'g.g.g', '.ggg.'], ['.c.c.', '.ccc.', '..g..', 'ggggg']],
    medium: [['.c.c.c.', '.ccccc.', '..ccc..', '...g...', '.g.g.g.', '..ggg..'],
             ['.c.c.c.', '.ccccc.', '..ccc..', '...g...', 'g..g..g', '.ggggg.']],
    large: [['..c.c.c..', '..ccccc..', '..cwccc..', '...ccc...', '....g....', '.g..g..g.', '.gg.g.gg.', '..ggggg..'],
            ['..c.c.c..', '..ccccc..', '..cwccc..', '...ccc...', '....g....', '....g....', 'gg..g..gg', '.ggggggg.']],
  },
  sprout: {  // leaves in a pot; they sway
    small: [['gg.gg', '.ggg.', '..g..', '.ccc.'], ['.g.g.', 'ggggg', '..g..', '.ccc.']],
    medium: [['.g...g.', 'ggg.ggg', '.ggggg.', '...g...', '.ccccc.', '..ccc..'],
             ['.......', 'gg...gg', 'ggggggg', '...g...', '.ccccc.', '..ccc..']],
    large: [['.gg...gg.', 'gggg.gggg', '.ggg.ggg.', '...ggg...', '....g....', '.ccccccc.', '..cwccc..', '..ccccc..'],
            ['.........', 'ggg...ggg', 'ggggggggg', '..ggggg..', '....g....', '.ccccccc.', '..cwccc..', '..ccccc..']],
  },
  crown: {  // its gems shine
    small: [['y.y.y', 'yyyyy', 'ycycy', 'yyyyy'], ['y.y.y', 'yyyyy', 'ywywy', 'yyyyy']],
    medium: [['y..y..y', 'yy.y.yy', 'yyyyyyy', 'ycycycy', 'yyyyyyy', 'ooooooo'],
             ['y..y..y', 'yy.y.yy', 'yyyyyyy', 'ywywywy', 'yyyyyyy', 'ooooooo']],
    large: [['c...c...c', 'y...y...y', 'yy.yyy.yy', 'yyyyyyyyy', 'yyyyyyyyy', 'ycyycyycy', 'yyyyyyyyy', 'ooooooooo'],
            ['w...w...w', 'y...y...y', 'yy.yyy.yy', 'yyyyyyyyy', 'yyyyyyyyy', 'ywyywyywy', 'yyyyyyyyy', 'ooooooooo']],
  },
  house: {  // a lit window
    small: [['..c..', '.ccc.', 'ccccc', '.sbs.'], ['..c..', '.ccc.', 'ccccc', '.sys.']],
    medium: [['...c...', '..ccc..', '.ccccc.', 'ccccccc', '.sysbs.', '.sssbs.'],
             ['...c...', '..ccc..', '.ccccc.', 'ccccccc', '.sksbs.', '.sssbs.']],
    large: [['....c.t..', '...ccct..', '..ccccc..', '.ccccccc.', 'ccccccccc', '.sssssss.', '.syysbbs.', '.syysbbs.'],
            ['....c.t..', '...ccct..', '..ccccc..', '.ccccccc.', 'ccccccccc', '.sssssss.', '.skksbbs.', '.skksbbs.']],
  },
  umbrella: {  // rain around it
    small: [['.ccc.', 'ccccc', '..t..', '.tt..'], ['.ccc.', 'ccccc', 'v.t.v', '.tt..']],
    medium: [['..cwc..', '.ccwcc.', 'cccwccc', '...t...', '...t...', '..tt...'],
             ['..cwc..', '.ccwcc.', 'cccwccc', 'v..t..v', '...t...', 'v.tt..v']],
    large: [['...cwc...', '.cccwccc.', 'cccwwwccc', 'c.c.t.c.c', '....t....', '....t....', '..t.t....', '..ttt....'],
            ['...cwc...', '.cccwccc.', 'cccwwwccc', 'c.c.t.c.c', 'v...t...v', '....t..v.', 'v.t.t....', '..ttt...v']],
  },
  icecream: {  // a cone; it drips
    small: [['.ccc.', 'ccccc', '.ttt.', '..t..'], ['.ccc.', 'ccccc', '.tct.', '..t..']],
    medium: [['..cmc..', '.cwccc.', '.ccccc.', '.ttttt.', '..ttt..', '...t...'],
             ['..cmc..', '.cwccc.', '.ccccc.', '.tcttt.', '..ttt..', '...t...']],
    large: [['....m....', '..ccccc..', '.cwwcccc.', '.ccccccc.', '.ttbttbt.', '..tbtbt..', '...tbt...', '....t....'],
            ['....m....', '..ccccc..', '.cwwcccc.', '.ccccccc.', '.tcbttct.', '..cbtbt..', '...tbt...', '....t....']],
  },
  bell: {  // its clapper swings
    small: [['..c..', '.ccc.', 'ccccc', '.y...'], ['..c..', '.ccc.', 'ccccc', '...y.']],
    medium: [['...c...', '..ccc..', '.cwccc.', '.ccccc.', 'ccccccc', '..yy...'],
             ['...c...', '..ccc..', '.cwccc.', '.ccccc.', 'ccccccc', '...yy..']],
    large: [['....c....', '...ccc...', '..ccccc..', '..cwccc..', '..cwccc..', '.ccccccc.', 'ccccccccc', '...yy....'],
            ['....c....', '...ccc...', '..ccccc..', '..cwccc..', '..cwccc..', '.ccccccc.', 'ccccccccc', '....yy...']],
  },
  raincloud: {  // rain falls
    small: [['.ccc.', 'ccccc', 'v.v.v', '.v.v.'], ['.ccc.', 'ccccc', '.v.v.', 'v.v.v']],
    medium: [['..ccc..', '.cwccc.', 'ccccccc', 'ccccccc', '.v..v..', '..v..v.'],
             ['..ccc..', '.cwccc.', 'ccccccc', 'ccccccc', '..v..v.', 'v..v...']],
    large: [['...ccc...', '..cwcccc.', '.cccccccc', 'ccccccccc', 'ccccccccc', '.v..v..v.', 'v..v..v..', '..v..v..v'],
            ['...ccc...', '..cwcccc.', '.cccccccc', 'ccccccccc', 'ccccccccc', 'v..v..v..', '..v..v..v', '.v..v..v.']],
  },
  note: {  // two beamed notes; one lifts
    small: [['.cccc', '.c..c', 'cc.cc', 'cc.cc'], ['.cccc', 'cc..c', 'cc.cc', '...cc']],
    medium: [['..ccccc', '..ccccc', '..c...c', '..c...c', 'ccc.ccc', 'ccc.ccc'],
             ['..ccccc', '..ccccc', '..c...c', 'ccc...c', 'ccc.ccc', '....ccc']],
    large: [['..ccccccc', '..ccccccc', '..c.....c', '..c.....c', '..c.....c', 'ccc...ccc', 'ccc...ccc', '.c.....c.'],
            ['..ccccccc', '..ccccccc', '..c.....c', '..c.....c', 'ccc.....c', 'ccc...ccc', '.c....ccc', '.......c.']],
  },
  robot: {  // its antenna blinks
    small: [['..y..', 'ccccc', 'ckckc', 'ccccc'], ['..m..', 'ccccc', 'ckckc', 'ccccc']],
    medium: [['...y...', '.ccccc.', 'cckckcc', '.ccccc.', '.ckkkc.', '.ccccc.'],
             ['...m...', '.ccccc.', 'cckckcc', '.ccccc.', '.cwwwc.', '.ccccc.']],
    large: [['....y....', '....w....', '.ccccccc.', '.cvvcvvc.', 'ccvvcvvcc', '.ccccccc.', '.ckwkwkc.', '.ccccccc.'],
            ['....m....', '....w....', '.ccccccc.', '.cvvcvvc.', 'ccvvcvvcc', '.ccccccc.', '.cwkwkwc.', '.ccccccc.']],
  },
  gift: {  // a box; its bow opens
    small: [['.m.m.', 'ccmcc', 'mmmmm', 'ccmcc'], ['m...m', 'ccmcc', 'mmmmm', 'ccmcc']],
    medium: [['.mm.mm.', '..mmm..', 'cccmccc', 'mmmmmmm', 'cccmccc', 'cccmccc'],
             ['mm...mm', '..mmm..', 'cccmccc', 'mmmmmmm', 'cccmccc', 'cccmccc']],
    large: [['..mm.mm..', '..m.m.m..', '...mmm...', 'ccccmcccc', 'ccccmcccc', 'mmmmmmmmm', 'ccccmcccc', 'ccccmcccc'],
            ['.mm...mm.', '.m..m..m.', '...mmm...', 'ccccmcccc', 'ccccmcccc', 'mmmmmmmmm', 'ccccmcccc', 'ccccmcccc']],
  },
  tree: {  // lights that swap
    small: [['..c..', '.ggg.', 'ggcgg', '..t..'], ['..w..', '.gcg.', 'ggggg', '..t..']],
    medium: [['...c...', '..ggg..', '.gcggg.', '.ggggg.', 'ggggcgg', '...t...'],
             ['...w...', '..ggg..', '.gggcg.', '.ggggg.', 'gcggggg', '...t...']],
    large: [['....c....', '...ggg...', '..gcggg..', '...ggg...', '..ggggg..', '.ggggcgg.', 'gcggggggg', '....t....'],
            ['....w....', '...ggg...', '..gggcg..', '...ggg...', '..ggggg..', '.gcggggg.', 'ggggggcgg', '....t....']],
  },
  mushroom: {  // a spotted cap
    small: [['.cwc.', 'cwccc', '.sss.', '.sss.'], ['.....', '.cwc.', 'cwccc', '.sss.']],
    medium: [['..ccc..', '.cwcwc.', 'ccccccc', '.sksks.', '.ssmss.', '..sss..'],
             ['..ccc..', '.cwcwc.', 'ccccccc', '.sssss.', '.ssmss.', '..sss..']],
    large: [['..cccc..', '.ccwwcc.', 'cwccccwc', 'cccccccc', '.ssssss.', '.skssks.', '.ssmmss.', '..ssss..'],
            ['..cccc..', '.ccwwcc.', 'cwccccwc', 'cccccccc', '.ssssss.', '.ssssss.', '.ssmmss.', '..ssss..']],
  },
}

export const BG = 0x1e1433  // behind a sprite: empty pixels take it
const PALETTE: Record<string, number> = {
  '.': BG, k: 0x241838, w: 0xffffff, m: 0xff7aa8, o: 0xffa13d, y: 0xffe066, g: 0x6fd08c,
  t: 0xd39a5c, b: 0x7a4a2b, s: 0xf6e7c8, v: 0x2de2e6,
}

/** Each mascot's own color, for its `c` pixels: the role is in the line beside it, not the sprite. */
const BODY: Record<Mascot, number> = {
  cat: 0xf4a259, slime: 0x7fd36b, ghost: 0xeef0ff, bunny: 0xf3ece6, heart: 0xff4d6d, star: 0xffd84a, moon: 0xfff0a0,
  coffee: 0xe8e8f0, campfire: 0x8a5a33, rocket: 0xff5252, tulip: 0xff5a6e, sprout: 0xc9673e, crown: 0xff4d6d,
  house: 0xd2553f, umbrella: 0xff6b6b, icecream: 0xffa6c9, bell: 0xffc531, raincloud: 0xc9d3e0, note: 0xf0f0ff,
  robot: 0xa9b4c2, gift: 0x4fc3f7, tree: 0xff4d4d, mushroom: 0xe8473f,
}

/** A mascot's two frames at a size; an unknown mascot is the default one. Idle plays them at half speed. */
export function framesOf(mascot: string, size: BandSize): Frames {
  return (MASCOTS[mascot as Mascot] ?? MASCOTS[DEFAULT_MASCOT])[size]
}
// the colors too pale for a light background, there
const ON_LIGHT: Record<string, number> = { ...PALETTE, w: 0xb9bdd6, s: 0xe3c48a, y: 0xf2b705, g: 0x3fae62, m: 0xf0578c, v: 0x0fb5ba }
const BODY_ON_LIGHT: Partial<Record<Mascot, number>> = {
  slime: 0x5dba48, ghost: 0xa7abe0, bunny: 0xd3b29c, star: 0xf0b400, moon: 0xe0ad1f, coffee: 0x9aa0bd, icecream: 0xf77fb0,
  bell: 0xeaa800, raincloud: 0x94a7c0, note: 0x6c6fc4,
}

/** `frame` as Raster cells (RasterProps: base64 of [codePoint, fg, bg] u32 words): ▀ with the top pixel as its
 * foreground, the bottom as its background; `c` takes the mascot's own color (an unknown mascot: the default's). */
export function cellsOf(frame: string[], mascot: string, background: number = BG): string {
  const light = (background >> 16) + ((background >> 8) & 255) + (background & 255) > 3 * 128
  const palette = light ? ON_LIGHT : PALETTE
  const body = (light ? BODY_ON_LIGHT[mascot as Mascot] : undefined) ?? BODY[mascot as Mascot] ?? BODY[DEFAULT_MASCOT]
  const width = frame[0]?.length ?? 0
  const rows = Math.floor(frame.length / 2)
  const color = (ch: string | undefined) => (ch === '.' || ch === undefined ? background : ch === 'c' ? body : palette[ch]) ?? background
  const words = new Uint32Array(width * rows * 3)
  for (let row = 0; row < rows; row++) {
    for (let col = 0; col < width; col++) {
      words.set([0x2580, color(frame[row * 2]?.[col]), color(frame[row * 2 + 1]?.[col])], (row * width + col) * 3)
    }
  }
  return (new Uint8Array(words.buffer) as any).toBase64()
}

/** The line beside the sprite: whether the orchestrator watches this session, or how many it watches. */
export function bandLine(info: BandInfo): string {
  if (info.role === 'orchestrator') {
    if (info.state === 'watching') return `oke-orchestrator ♫ watching ${info.watched} session${info.watched === 1 ? '' : 's'}`
    if (info.state === 'resting') return 'oke-orchestrator ☾ watching no session'
    return 'oke-orchestrator ✗ not watching'
  }
  const name = info.name ?? ''
  // answer: the orchestrator answers the session; ship: it handles the handoff (merge, PR or leave)
  if (info.state === 'watching') {
    if (info.answer && info.ship) return `${name} ♫ orchestrator answers and ships`
    if (info.answer) return `${name} ♫ orchestrator answers · you ship`
    return `${name} ♫ you answer · orchestrator ships`
  }
  if (info.state === 'resting') return `${name} ☾ yours: you answer and ship`
  return `${name} ✗ no orchestrator watching`
}
