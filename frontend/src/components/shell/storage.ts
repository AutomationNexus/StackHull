/* Shell persistence (WP-52): the theme and the rail state in localStorage, and the rail default from
   matchMedia. Every browser access sits in its own try/catch, so a blocked or throwing store (private
   mode, an embedded webview, a policy) still renders the defaults — nothing here can break a render. */

export type Theme = 'dark' | 'light'

const THEME_KEY = 'cs.theme'
const RAIL_KEY = 'cs.nav'

/** The stored theme; dark is the default and the fallback when storage is unavailable. */
export function readTheme(): Theme {
  try {
    return localStorage.getItem(THEME_KEY) === 'light' ? 'light' : 'dark'
  } catch {
    // blocked storage: the default theme, never an exception
    return 'dark'
  }
}

export function writeTheme(theme: Theme): void {
  try {
    localStorage.setItem(THEME_KEY, theme)
  } catch {
    // blocked storage: the switch still applies for this page
  }
}

/** The stored rail preference: `true` rail, `false` expanded, `null` when the operator never chose. */
export function readRail(): boolean | null {
  try {
    const stored = localStorage.getItem(RAIL_KEY)
    return stored === 'rail' ? true : stored === 'full' ? false : null
  } catch {
    // blocked storage: no preference, so the viewport decides
    return null
  }
}

export function writeRail(rail: boolean): void {
  try {
    localStorage.setItem(RAIL_KEY, rail ? 'rail' : 'full')
  } catch {
    // blocked storage: the rail still toggles for this page
  }
}

/** Below 1024 px the sidebar starts as the rail (the same breakpoint as `.app` in components.css). */
export function prefersRail(): boolean {
  try {
    return window.matchMedia('(max-width: 1024px)').matches
  } catch {
    // no matchMedia: the expanded sidebar
    return false
  }
}
