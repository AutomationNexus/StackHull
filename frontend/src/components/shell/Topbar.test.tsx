import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { AuthContext } from '../../auth/context'
import { SystemInfoProvider } from '../../hooks/useSystemInfo'
import { res, stubFetch } from '../../test/helpers'
import { auth } from '../../test/render'
import { Topbar } from './Topbar'
import type { ThemeControl } from './useTheme'

const toggle = vi.fn()
const theme: ThemeControl = { theme: 'dark', setTheme: vi.fn(), toggle }

afterEach(() => {
  vi.unstubAllGlobals()
  toggle.mockClear()
})

const info = (running: number, interrupted: number) => res({
  apps_installed: 3, jobs_interrupted: interrupted, jobs_running: running,
  listeners: {}, network: {}, state_dir: '/var/lib/hull', version: '1.0.0',
})

const item = (id: number) => ({
  id, action: `action-${id}`, actor: 'admin', detail: {}, target: id % 2 ? 'sonarr' : null,
  ts: new Date(Date.UTC(2026, 0, 1, 12, 0, id)).toISOString(),
})

function mount(onLogout = vi.fn(), path = '/store', onOpenPalette = vi.fn()) {
  return render(
    <AuthContext.Provider value={auth()}>
      <SystemInfoProvider>
        <MemoryRouter initialEntries={[path]}>
          <Topbar username="admin" onLogout={onLogout} theme={theme} onOpenPalette={onOpenPalette} />
        </MemoryRouter>
      </SystemInfoProvider>
    </AuthContext.Provider>,
  )
}

test('the jobs indicator shows the live counts and links to the Jobs page', async () => {
  stubFetch({ 'GET /api/system/info': info(2, 0) })
  mount()
  const jobs = await screen.findByRole('link', { name: 'Jobs: 2 running' })
  expect(jobs).toHaveTextContent('2 running')
  expect(jobs).toHaveAttribute('href', '/jobs')
})

test('an interrupted job is a warning beside the running count', async () => {
  stubFetch({ 'GET /api/system/info': info(0, 1) })
  mount()
  const jobs = await screen.findByRole('link', { name: 'Jobs: 0 running, 1 interrupted' })
  expect(jobs).toHaveTextContent('1 interrupted')
})

test('a failing system-info request never takes the topbar down', async () => {
  const f = stubFetch({ 'GET /api/system/info': res({ code: 'internal', message: 'boom' }, 500) })
  mount()
  await waitFor(() => expect(f).toHaveBeenCalledTimes(1))
  await act(async () => {}) // let the rejected poll settle into state
  expect(screen.getByRole('button', { name: 'Log out' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Jobs: 0 running' })).toBeInTheDocument()
})

test('the events popover shows the newest five and closes on Escape', async () => {
  stubFetch({
    'GET /api/system/info': info(0, 0),
    'GET /api/activity?limit=5': res({ items: [6, 5, 4, 3, 2, 1].map(item) }),
  })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Recent events' }))
  const popover = await screen.findByRole('group', { name: 'Recent events' })
  const rows = within(popover).getAllByRole('listitem')
  expect(rows).toHaveLength(5)
  expect(rows[0]).toHaveTextContent('action-6')
  expect(rows[4]).toHaveTextContent('action-2')
  expect(popover).not.toHaveTextContent('action-1') // the sixth row stays out
  expect(within(popover).getByRole('link', { name: 'Audit log' })).toHaveAttribute('href', '/audit') // the audit log, not jobs

  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('group', { name: 'Recent events' })).not.toBeInTheDocument()
})

test('the user menu names the signed-in operator and logs out', async () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  const onLogout = vi.fn()
  mount(onLogout)
  expect(screen.getByRole('group', { name: 'User' })).toHaveTextContent('admin')
  await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
  expect(onLogout).toHaveBeenCalledTimes(1)
})

test('the theme switch asks the shell to toggle', async () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  mount()
  await userEvent.click(screen.getByRole('button', { name: 'Switch theme' }))
  expect(toggle).toHaveBeenCalledTimes(1)
})

test('the search affordance asks the shell to open the palette', async () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  const onOpenPalette = vi.fn()
  mount(vi.fn(), '/store', onOpenPalette)
  await userEvent.click(screen.getByRole('button', { name: /search or jump to/i }))
  expect(onOpenPalette).toHaveBeenCalledTimes(1)
})

test('the breadcrumb follows the route', () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  mount(vi.fn(), '/system/stats')
  const crumbs = screen.getByRole('list')
  expect(crumbs.textContent).toBe('OperationsStats')
  expect(within(crumbs).getByRole('link', { name: 'Operations' })).toHaveAttribute('href', '/jobs')
})
