// OKe's themes, pure: the colors of the board pane and of the band, by `theme` in ~/.oke/config.json: light, dark, or
// auto, whichever the terminal's background is. The structure of the board is one; a theme only colors it. A terminal
// that shows no color gets `plain` whatever the setting says: bold, dim and inverse.

/** What is behind the text. */
export type Shade = 'light' | 'dark'
export type ThemeName = Shade | 'plain'

export type Theme = {
  name: ThemeName
  /** The pane's background; also behind the board's mascot. */
  bg: string
  /** A session's name, the text that matters. */
  ink?: string
  dim?: string
  /** The titles of the groups. */
  section?: string
  busy?: string
  wait?: string
  stop?: string
  accent?: string
  /** A switch that is on: its cell's text and background; off: the same. */
  chipInk?: string
  chipOn?: string
  chipOffInk?: string
  chipOff?: string
  /** No colors: chips inverse, the rest bold or dim. */
  inverse: boolean
  /** Whether the board's header shows the band's mascot. */
  mascot: boolean
  /** The band's line and what is behind it. */
  bandInk?: string
  bandBg?: string
}

const DARK: Theme = {
  name: 'dark', bg: '#161519', ink: '#f4f1ff', dim: '#8c88a3', section: '#8c88a3', busy: '#72f1b8',
  wait: '#fede5d', stop: '#fe4450', accent: '#ff7edb', chipInk: '#161519', chipOn: '#c9b8ff',
  chipOffInk: '#c9c3e0', chipOff: '#3a3354', inverse: false, mascot: true, bandInk: '#f4f1ff', bandBg: '#1e1433',
}

const LIGHT: Theme = {
  name: 'light', bg: '#ffffff', ink: '#1f1f1f', dim: '#6e6e6e', section: '#6e6e6e', busy: '#197a33',
  wait: '#7d4b00', stop: '#c81919', accent: '#7a45d0', chipInk: '#ffffff', chipOn: '#7a45d0',
  chipOffInk: '#555555', chipOff: '#e6e6e6', inverse: false, mascot: true, bandInk: '#1f1f1f', bandBg: '#ece6fb',
}

const PLAIN: Theme = { name: 'plain', bg: '', inverse: true, mascot: false }

/** The theme to draw with: `setting` from the config, `seen` the background the terminal has (null: nothing tells);
 * plain wherever the terminal shows no color. */
export function themeOf(setting: string | undefined, seen: Shade | null, colorless = false): Theme {
  if (colorless) return PLAIN
  return (setting === 'light' || setting === 'dark' ? setting : seen) === 'light' ? LIGHT : DARK
}

/** A `#rrggbb` as the number Raster cells take; the band's own background when there is none. */
export function hexOf(color: string, fallback: number): number {
  return /^#[0-9a-f]{6}$/i.test(color) ? parseInt(color.slice(1), 16) : fallback
}
