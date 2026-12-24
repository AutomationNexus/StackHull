/* One tile: where its one link goes, the badge, and the menu's ways to close. The verbs have their tests in AppsPanel. */
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { Tile } from './appLink'
import { AppTile } from './AppTile'

afterEach(() => vi.unstubAllGlobals())

const app = (over: Partial<Tile> = {}) => ({
  id: 'alpha', name: 'Alpha', state: 'running', unhealthy: false, has_icon: false, update_available: false, update_manual_only: false,
  url: 'https://alpha.example.com', ...over,
}) as Tile
const act = { onStart: vi.fn(), onQueued: vi.fn(), onError: vi.fn() }
const show = (over: Partial<Tile> = {}, use?: { cpu: number | null; memory: number }) => render(
  <MemoryRouter><ul><AppTile app={app(over)} use={use} {...act} /></ul><button type="button">Elsewhere</button></MemoryRouter>)
const more = () => screen.getByRole('button', { name: 'More for Alpha' })

test('an app that is up opens at its own address, in a new tab without a way back', () => {
  show({}, { cpu: 4, memory: 300 })
  const link = screen.getByRole('link', { name: 'Open Alpha' })
  expect(link).toHaveAttribute('href', 'https://alpha.example.com/')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noreferrer')
  expect(screen.getByText('Running, 300 B')).toBeInTheDocument()
})

test('an app without an address, or one that is down, opens its page here', () => {
  const first = show({ url: null })
  expect(screen.getByRole('link', { name: 'Alpha' })).toHaveAttribute('href', '/apps/alpha')
  first.unmount()
  show({ state: 'stopped' }, { cpu: 0, memory: 300 })
  expect(screen.getByRole('link', { name: 'Alpha' })).toHaveAttribute('href', '/apps/alpha')
  expect(screen.getByText('Stopped')).toBeInTheDocument() // no stale memory figure
  fireEvent.click(more())
  expect(screen.getByRole('link', { name: 'Open Alpha' })).toHaveAttribute('href', 'https://alpha.example.com/') // still at hand
})

test('an update is a badge, and one only a manual apply takes says so', () => {
  const first = show({ update_available: true })
  expect(screen.getByText('Update')).toBeInTheDocument()
  first.unmount()
  show({ update_available: true, update_manual_only: true })
  expect(screen.getByText('Update, manual only')).toBeInTheDocument()
})

test('the menu names the app, shows its figures and says whether it is open', () => {
  show({}, { cpu: 4, memory: 300 })
  expect(more()).toHaveAttribute('aria-expanded', 'false')
  fireEvent.click(more())
  expect(more()).toHaveAttribute('aria-expanded', 'true')
  const menu = within(screen.getByRole('group', { name: 'Actions for Alpha' }))
  expect(menu.getByText('CPU 4.0% · Memory 300 B')).toBeInTheDocument()
  expect(menu.getByRole('link', { name: 'Details of Alpha' })).toHaveAttribute('href', '/apps/alpha')
  expect(menu.getAllByRole('button').map((b) => b.textContent)).toEqual(['Restart', 'Stop'])
})

test('Escape closes the menu and gives the focus back; a click elsewhere and tabbing out close it too', async () => {
  show()
  const user = userEvent.setup()
  const isOpen = () => screen.queryByRole('group', { name: 'Actions for Alpha' }) !== null
  await user.click(more())
  await user.tab()
  await user.keyboard('{Escape}')
  expect(isOpen()).toBe(false)
  expect(more()).toHaveFocus()

  await user.click(more())
  expect(isOpen()).toBe(true)
  await user.click(screen.getByRole('button', { name: 'Elsewhere' }))
  expect(isOpen()).toBe(false)

  await user.click(more())
  for (let i = 0; i < 4; i++) await user.tab() // details, restart, stop, out
  expect(screen.getByRole('button', { name: 'Elsewhere' })).toHaveFocus()
  expect(isOpen()).toBe(false)
})

test('Start hands the app over and closes the menu', () => {
  show({ state: 'absent' })
  expect(screen.getByText('Missing')).toBeInTheDocument()
  fireEvent.click(more())
  fireEvent.click(screen.getByRole('button', { name: 'Start Alpha' }))
  expect(act.onStart).toHaveBeenCalledWith(expect.objectContaining({ id: 'alpha' }))
  expect(screen.queryByRole('group', { name: 'Actions for Alpha' })).toBeNull()
  expect(more()).toHaveFocus()
})
