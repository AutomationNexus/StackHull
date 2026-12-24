import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { AuthContext, type Auth } from '../../auth/context'
import { AttentionProvider } from '../../hooks/useAttention'
import { SystemInfoProvider } from '../../hooks/useSystemInfo'
import { res, stubFetch } from '../../test/helpers'
import { auth } from '../../test/render'
import { themeControl } from '../../test/theme'
import { Topbar } from './Topbar'

afterEach(() => vi.unstubAllGlobals())

const info = (running: number, interrupted: number) => res({
  apps_installed: 3, jobs_interrupted: interrupted, jobs_running: running,
  listeners: {}, network: {}, state_dir: '/var/lib/hull', version: '1.0.0',
})

const item = (id: number) => ({
  id, action: `action-${id}`, actor: 'admin', detail: {}, target: id % 2 ? 'sonarr' : null,
  ts: new Date(Date.UTC(2026, 0, 1, 12, 0, id)).toISOString(),
})

function mount(over: Partial<Auth> = {}) {
  const value = auth(over)
  const look = themeControl()
  const onOpenMenu = vi.fn()
  const onOpenPalette = vi.fn()
  render(
    <AuthContext.Provider value={value}>
      <SystemInfoProvider>
        <AttentionProvider>
          <MemoryRouter initialEntries={['/store']}>
            <Topbar look={look} fleet={false} menuOpen={false} onOpenMenu={onOpenMenu} onOpenPalette={onOpenPalette} />
          </MemoryRouter>
        </AttentionProvider>
      </SystemInfoProvider>
    </AuthContext.Provider>,
  )
  return { value, look, onOpenMenu, onOpenPalette }
}
const openAccount = () => userEvent.click(screen.getByRole('button', { name: 'Account: admin' }))

test('the jobs link shows the live counts and leads to the Jobs page', async () => {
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

test('a failing system-info request never takes the top bar down', async () => {
  const f = stubFetch({ 'GET /api/system/info': res({ code: 'internal', message: 'boom' }, 500) })
  mount()
  await waitFor(() => expect(f.mock.calls.filter((c) => c[0] === '/api/system/info')).toHaveLength(1))
  await act(async () => {}) // let the rejected poll settle into state
  expect(screen.getByRole('button', { name: 'Account: admin' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Jobs: 0 running' })).toBeInTheDocument()
})

test('recent events asks when it is opened, shows the newest five and closes on Escape', async () => {
  const f = stubFetch({
    'GET /api/system/info': info(0, 0),
    'GET /api/activity?limit=5': res({ items: [6, 5, 4, 3, 2, 1].map(item) }),
  })
  mount()
  expect(f.mock.calls.some((c) => String(c[0]).startsWith('/api/activity'))).toBe(false)
  await userEvent.click(screen.getByRole('button', { name: 'Recent events' }))
  const popover = await screen.findByRole('group', { name: 'Recent events' })
  await waitFor(() => expect(within(popover).getAllByRole('listitem')).toHaveLength(5))
  expect(popover).not.toHaveTextContent('action-1') // the sixth row stays out
  expect(within(popover).getByRole('link', { name: 'Audit log' })).toHaveAttribute('href', '/audit') // the audit log, not jobs

  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('group', { name: 'Recent events' })).not.toBeInTheDocument()
})

test('the account menu names the operator and the host, leads to the password and logs out', async () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  const { value } = mount({ hostName: 'box' })
  await openAccount()
  const menu = screen.getByRole('group', { name: 'Account' })
  expect(menu).toHaveTextContent('admin')
  expect(menu).toHaveTextContent('Signed in on box')
  expect(within(menu).getByRole('link', { name: 'Password and sign-in' })).toHaveAttribute('href', '/settings/auth')
  await userEvent.click(within(menu).getByRole('button', { name: 'Log out' }))
  expect(value.logout).toHaveBeenCalledTimes(1)
})

test('Colours opens from the account menu, which closes', async () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  mount()
  await openAccount()
  await userEvent.click(screen.getByRole('button', { name: 'Colours' }))
  expect(screen.getByRole('dialog', { name: 'Colours' })).toBeInTheDocument()
  expect(screen.queryByRole('group', { name: 'Account' })).toBeNull()
})

test('the theme switch, the search and the menu button ask the shell', async () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  const { look, onOpenMenu, onOpenPalette } = mount()
  await userEvent.click(screen.getByRole('button', { name: 'Switch theme' }))
  expect(look.toggle).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Search or jump to' }))
  expect(onOpenPalette).toHaveBeenCalledTimes(1)
  await userEvent.click(screen.getByRole('button', { name: 'Menu' }))
  expect(onOpenMenu).toHaveBeenCalledTimes(1)
})

test('the brand is in the bar: the mark is drawn, the name is text', () => {
  stubFetch({ 'GET /api/system/info': info(0, 0) })
  mount()
  const brand = document.querySelector('.deck > .brand') as HTMLElement
  expect(brand.querySelector('svg.brand-mark')).not.toBeNull()
  expect(brand.querySelector('.label')).toHaveTextContent('StackHull')
})
