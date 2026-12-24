/* What the shell remembers per browser: the light or dark choice, the colour palette and calm motion. Every browser
   access sits in its own try/catch, so a blocked or throwing store (private mode, an embedded webview, a policy)
   still renders the defaults and nothing here can break a render.

   `public/theme.js` reads the same keys before the first paint; `themeScript.test.ts` keeps the two in step. */

import { STORAGE } from '../../lib/naming'
import { DEFAULT_PALETTE, isPalette, type PaletteId } from '../../lib/palettes'

export type Theme = 'dark' | 'light'
/** `device` follows the operating system. */
export type ThemeMode = Theme | 'device'

function read(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null // blocked storage: the default
  }
}

function write(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch {
    // blocked storage: the choice still applies for this page
  }
}

/** The stored choice; dark when there is none, or when it cannot be read. */
export function readMode(): ThemeMode {
  const stored = read(STORAGE.theme)
  return stored === 'light' || stored === 'device' ? stored : 'dark'
}

export const writeMode = (mode: ThemeMode): void => write(STORAGE.theme, mode)

export function readPalette(): PaletteId {
  const stored = read(STORAGE.palette)
  return isPalette(stored) ? stored : DEFAULT_PALETTE
}

export const writePalette = (id: PaletteId): void => write(STORAGE.palette, id)

/** Calm motion: true when the operator switched the decorative movement off. */
export const readCalm = (): boolean => read(STORAGE.motion) === 'calm'

export const writeCalm = (calm: boolean): void => write(STORAGE.motion, calm ? 'calm' : 'full')

const LIGHT_QUERY = '(prefers-color-scheme: light)'

/** What the operating system asks for; dark when it does not say. */
export function deviceTheme(): Theme {
  try {
    return window.matchMedia(LIGHT_QUERY).matches ? 'light' : 'dark'
  } catch {
    return 'dark' // no matchMedia
  }
}

function watch(query: string, onChange: () => void): () => void {
  try {
    const list = window.matchMedia(query)
    list.addEventListener('change', onChange)
    return () => list.removeEventListener('change', onChange)
  } catch {
    // no matchMedia (or no change events): the value is never re-read
    return () => {}
  }
}

/** Call `onChange` when the operating system switches between light and dark; returns the unsubscribe. */
export const watchDeviceTheme = (onChange: () => void): (() => void) => watch(LIGHT_QUERY, onChange)

/** The narrow viewport, the same breakpoint as shell.css: the menu is behind a button there. */
const NARROW_QUERY = '(max-width: 960px)'

/** Call `onChange` whenever the viewport crosses the narrow breakpoint; returns the unsubscribe. */
export const watchNarrow = (onChange: () => void): (() => void) => watch(NARROW_QUERY, onChange)
