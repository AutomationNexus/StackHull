/* The look: light or dark, the palette and calm motion, kept on the root element (`data-theme`, `data-pal` and the
   class `calm`) and remembered per browser. The shell, the login page, the setup wizard and the "cannot reach"
   page apply it, so signing out does not flash another look. `data-theme` is always `dark` or `light`: "Match device"
   is resolved here, never in the CSS. */
import { useCallback, useEffect, useState } from 'react'
import type { PaletteId } from '../../lib/palettes'
import {
  deviceTheme, readCalm, readMode, readPalette, watchDeviceTheme, writeCalm, writeMode, writePalette, type Theme, type ThemeMode,
} from './storage'

export interface ThemeControl {
  /** What is on the screen now. */
  theme: Theme
  /** What the operator chose: a fixed theme, or `device`. */
  mode: ThemeMode
  setMode: (mode: ThemeMode) => void
  /** Go to the other theme and stay there, whatever the device says. */
  toggle: () => void
  palette: PaletteId
  setPalette: (id: PaletteId) => void
  calm: boolean
  setCalm: (calm: boolean) => void
}

export function useTheme(): ThemeControl {
  const [mode, setModeState] = useState<ThemeMode>(readMode)
  const [device, setDevice] = useState<Theme>(deviceTheme)
  const [palette, setPaletteState] = useState<PaletteId>(readPalette)
  const [calm, setCalmState] = useState(readCalm)
  const theme = mode === 'device' ? device : mode

  useEffect(() => watchDeviceTheme(() => setDevice(deviceTheme())), [])

  useEffect(() => {
    const root = document.documentElement
    root.dataset.theme = theme
    root.dataset.pal = palette
    root.classList.toggle('calm', calm)
  }, [theme, palette, calm])

  const setMode = useCallback((next: ThemeMode) => { writeMode(next); setModeState(next) }, [])
  const setPalette = useCallback((next: PaletteId) => { writePalette(next); setPaletteState(next) }, [])
  const setCalm = useCallback((next: boolean) => { writeCalm(next); setCalmState(next) }, [])
  const toggle = useCallback(() => setMode(theme === 'light' ? 'dark' : 'light'), [theme, setMode])

  return { theme, mode, setMode, toggle, palette, setPalette, calm, setCalm }
}
