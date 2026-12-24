import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { PALETTES } from '../../lib/palettes'
import { ColoursDialog } from './ColoursDialog'
import type { ThemeControl } from './useTheme'

function mount(over: Partial<ThemeControl> = {}) {
  const look: ThemeControl = {
    theme: 'light', mode: 'device', palette: 'skyway', calm: false,
    setMode: vi.fn(), toggle: vi.fn(), setPalette: vi.fn(), setCalm: vi.fn(), ...over,
  }
  const onClose = vi.fn()
  render(<ColoursDialog look={look} onClose={onClose} />)
  return { look, onClose }
}

test('offers every palette, each with a swatch in its own colours, and marks the one in use', () => {
  mount()
  const palettes = within(screen.getByRole('group', { name: 'Palette' })).getAllByRole('button')
  expect(palettes).toHaveLength(9)
  palettes.forEach((b, i) => {
    expect(b).toHaveTextContent(PALETTES[i].name)
    expect(b).toHaveAttribute('aria-pressed', String(PALETTES[i].id === 'skyway'))
    const swatch = b.querySelector('i') as HTMLElement
    expect([swatch.dataset.theme, swatch.dataset.pal]).toEqual(['light', PALETTES[i].id])
  })
})

test('picks a palette, a mode and calm motion through the shell', async () => {
  const { look } = mount()
  await userEvent.click(screen.getByRole('button', { name: /^Nebula/ }))
  expect(look.setPalette).toHaveBeenCalledWith('nebula')
  expect(screen.getByRole('button', { name: 'Match device' })).toHaveAttribute('aria-pressed', 'true')
  await userEvent.click(screen.getByRole('button', { name: 'Dark' }))
  expect(look.setMode).toHaveBeenCalledWith('dark')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Calm motion' }))
  expect(look.setCalm).toHaveBeenCalledWith(true)
})

test('Done and Escape close it', async () => {
  const { onClose } = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Done' }))
  await userEvent.keyboard('{Escape}')
  expect(onClose).toHaveBeenCalledTimes(2)
})
