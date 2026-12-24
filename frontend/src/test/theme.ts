import { vi } from 'vitest'
import type { ThemeControl } from '../components/shell/useTheme'

/** A look control whose setters only record: for components that take one from the shell. */
export function themeControl(over: Partial<ThemeControl> = {}): ThemeControl {
  return {
    theme: 'dark', mode: 'dark', palette: 'skyway', calm: false,
    setMode: vi.fn(), toggle: vi.fn(), setPalette: vi.fn(), setCalm: vi.fn(), ...over,
  }
}
