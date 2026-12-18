// OKe's themes, pure: the colors of the board pane and of the band's line, by `theme` in ~/.oke/config.json.
// The structure of the board is one; a theme only colors it. `plain` uses no color at all (bold, dim and inverse),
// and is what a terminal that shows no color gets whatever the setting says.
import { mascotColor } from './band'

export type ThemeName = 'default' | 'claude' | 'mascot' | 'plain' | 'light'
export const THEMES: readonly ThemeName[] = ['default', 'claude', 'mascot', 'plain', 'light']

export type Theme = {
  name: ThemeName
  /** The pane's background; also behind the board's mascot. */
  bg: string
  border?: string
  /** A session's name, the text that matters. */
  ink?: string
  dim?: string
  /** The titles of the groups. */
  section?: string
  busy?: string
  wait?: string
  stop?: string
  accent?: string
  ok?: string
  /** A switch that is on: its cell's text and background; off: the same. */
  chipInk?: string
  chipOn?: string
  chipOffInk?: string
  chipOff?: string
  /** No colors: chips inverse, the rest bold or dim. */
  inverse: boolean
  /** Whether the board's header shows the band's mascot. */
  mascot: boolean
  /** The band's line, on the band's own background. */
  bandInk?: string
}

const DEFAULT: Theme = {  // the board's colors before themes
  name: 'default', bg: '#15141b', border: '#8c88a3', ink: '#f4f1ff', dim: '#8c88a3', section: '#8c88a3', busy: '#72f1b8',
  wait: '#fede5d', stop: '#fe4450', accent: '#ff7edb', ok: '#72f1b8', chipInk: '#15141b', chipOn: '#c9b8ff',
  chipOffInk: '#c9c3e0', chipOff: '#3a3354', inverse: false, mascot: true, bandInk: '#f4f1ff',
}

const CLAUDE: Theme = {  // one orange accent, the rest close to the terminal's own
  name: 'claude', bg: '#1f1e1d', border: '#5a5a5a', ink: '#ffffff', dim: '#8a8a8a', section: '#d97757', busy: '#4eba65',
  wait: '#e5c07b', stop: '#e06c75', accent: '#d97757', ok: '#4eba65', chipInk: '#1a1a1a', chipOn: '#d97757',
  chipOffInk: '#bbbbbb', chipOff: '#3a3a3a', inverse: false, mascot: true, bandInk: '#ffffff',
}

const PLAIN: Theme = { name: 'plain', bg: '', inverse: true, mascot: false }

const LIGHT: Theme = {  // for a light terminal
  name: 'light', bg: '#ffffff', border: '#b0b0b0', ink: '#1f1f1f', dim: '#6e6e6e', section: '#8250df', busy: '#1a7f37',
  wait: '#9a6700', stop: '#cf222e', accent: '#8250df', ok: '#1a7f37', chipInk: '#ffffff', chipOn: '#8250df',
  chipOffInk: '#555555', chipOff: '#e6e6e6', inverse: false, mascot: true, bandInk: '#ffffff',
}

/** The theme to draw with: `name` from the config (unknown: default), the band's mascot for the `mascot` theme's
 * accent, and plain wherever the terminal shows no color. */
export function themeOf(name: string | undefined, mascot: string, colorless = false): Theme {
  if (colorless || name === 'plain') return PLAIN
  if (name === 'claude') return CLAUDE
  if (name === 'light') return LIGHT
  if (name === 'mascot') {
    const own = mascotColor(mascot)
    return { ...CLAUDE, name: 'mascot', bg: '#121212', accent: own, chipOn: own, ok: own, border: own, section: own }
  }
  return DEFAULT
}

/** A `#rrggbb` as the number Raster cells take; the band's own background when there is none. */
export function hexOf(color: string, fallback: number): number {
  return /^#[0-9a-f]{6}$/i.test(color) ? parseInt(color.slice(1), 16) : fallback
}
