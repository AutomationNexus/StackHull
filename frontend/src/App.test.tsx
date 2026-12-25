import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link, MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { App } from './App'
import { AuthProvider } from './auth/AuthContext'
import { SystemInfoProvider } from './hooks/useSystemInfo'
import { attentionDoc, manyItems } from './test/attention'
import { mapDoc } from './test/networkMap'
import { res, sent, sentCount, stubEventSource, stubFetch } from './test/helpers'

// The Storage page's chunk is held back until a test opens the gate, so the test that looks for the fallback sees it
// whatever the order the tests run in, however fast the machine is, and whether or not another test loaded the page.
const storageGate = vi.hoisted(() => {
  let open!: () => void
  const opened = new Promise<void>((resolve) => { open = resolve })
  return { opened, open }
})
vi.mock('./pages/settings/Storage', async (importOriginal) => {
  await storageGate.opened
  return importOriginal<typeof import('./pages/settings/Storage')>()
})

afterEach(() => vi.unstubAllGlobals())

const mount = (route: string) =>
  render(
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider>
        <SystemInfoProvider>
          <App />
        </SystemInfoProvider>
      </AuthProvider>
    </MemoryRouter>,
  )

const dashboard = {
  'GET /api/apps?installed=true': res({ apps: [] }),
  'GET /api/jobs?status=running': res({ jobs: [] }),
}

test('a signed-in visitor gets the shell with the nav, and can log out', async () => {
  document.cookie = 'hull_csrf=tok'
  const f = stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'POST /api/auth/logout': res(undefined, 204),
    ...dashboard,
  })
  mount('/')
  const nav = await screen.findByRole('navigation', { name: 'StackHull main' })
  expect(nav).toHaveTextContent('Dashboard')
  expect(nav).toHaveTextContent('Store')
  await userEvent.click(screen.getByRole('button', { name: 'Account: admin' }))
  await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  expect(sent(f, 'POST /api/auth/logout')?.headers['X-CSRF-Token']).toBe('tok')
})

// The server ends the session, so only its answer can say that it is gone.
test.each([
  ['the server fails', () => res({ code: 'internal', message: 'boom' }, 500)],
  ['the server can not be reached', () => { throw new TypeError('Failed to fetch') }],
])('a log-out that fails keeps the visitor signed in and says so when %s', async (_name, reply) => {
  document.cookie = 'hull_csrf=tok'
  let answer: () => ReturnType<typeof res> = reply
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'POST /api/auth/logout': () => answer(),
    ...dashboard,
  })
  mount('/')
  await userEvent.click(await screen.findByRole('button', { name: 'Account: admin' }))
  await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
  expect(await screen.findByText(/^Logging out failed: you may still be signed in\. Try again\./)).toHaveAttribute('role', 'alert')
  expect(screen.getByRole('navigation', { name: 'StackHull main' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Sign in' })).toBeNull()

  answer = () => res(undefined, 204)
  await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
})

test.each([['lost', ''], ['of an older login', 'old']])('a log-out with a CSRF cookie that is %s renews it and logs out', async (_name, held) => {
  document.cookie = 'hull_csrf=right'
  const f = stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': () => {
      if (sentCount(f, 'POST /api/auth/logout') > 0 || !held) document.cookie = 'hull_csrf=right'
      return res({ username: 'admin', reauth_valid_until: null })
    },
    'POST /api/auth/logout': (init) => (init.headers as Record<string, string>)['X-CSRF-Token'] === 'right'
      ? res(undefined, 204) : res({ code: 'csrf_failed', message: 'CSRF check failed' }, 403),
    ...dashboard,
  })
  mount('/')
  await userEvent.click(await screen.findByRole('button', { name: 'Account: admin' }))
  document.cookie = held ? `hull_csrf=${held}` : 'hull_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  expect(sentCount(f, 'POST /api/auth/logout')).toBe(held ? 2 : 1)
})

test('a log-out without a session left (401) leads to login like any other', async () => {
  document.cookie = 'hull_csrf=tok'
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'POST /api/auth/logout': res({ code: 'unauthorized', message: 'no' }, 401),
    ...dashboard,
  })
  mount('/')
  await userEvent.click(await screen.findByRole('button', { name: 'Account: admin' }))
  await userEvent.click(screen.getByRole('button', { name: 'Log out' }))
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
})

test('without a session the visitor lands on login with next', async () => {
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ code: 'unauthorized', message: 'no' }, 401),
  })
  mount('/store')
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
})

// the attention poller lives in the signed-in shell, so the pages outside it send nothing for it.
test('the login page never asks for the attention list', async () => {
  const f = stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ code: 'unauthorized', message: 'no' }, 401),
  })
  mount('/login')
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  expect(f.mock.calls.some((c) => c[0] === '/api/system/attention')).toBe(false)
})

test('/attention is a routed page inside the shell and shares the count in the menu', async () => {
  document.cookie = 'hull_csrf=tok'
  const f = stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'GET /api/system/attention': res(attentionDoc(manyItems(2, 'critical'))),
  })
  mount('/attention')
  expect(await screen.findByRole('heading', { level: 1, name: 'Needs attention' }, { timeout: 10_000 })).toBeInTheDocument()
  expect(await screen.findByRole('link', { name: 'Needs attention, 2 need attention' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByText('critical item 2')).toBeInTheDocument()
  // the page, the badge and the (absent) panel are one reader: one request
  expect(f.mock.calls.filter((c) => c[0] === '/api/system/attention')).toHaveLength(1)
})

// Both pages have the same route, so what one app's page holds must not be carried over to the next one's.
test('the job of one app does not stay on the page of the next app', async () => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
  const app = (id: string, name: string) => res({
    id, name, group: 'manage', requires: [], installed: true, has_icon: false, manifest_version: 1, last_job: null,
    deployment: { rev: 1, status: 'active', images: {}, created_at: null }, containers: [],
  })
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'GET /api/apps/first': app('first', 'First'), 'GET /api/apps/second': app('second', 'Second'),
    'POST /api/apps/first/start': res({ job_id: 4 }, 202),
  })
  render(
    <MemoryRouter initialEntries={['/apps/first']}>
      <AuthProvider><SystemInfoProvider><App /><Link to="/apps/second">To the second app</Link></SystemInfoProvider></AuthProvider>
    </MemoryRouter>,
  )
  await userEvent.click(await screen.findByRole('tab', { name: 'Actions' }, { timeout: 10_000 }))
  await userEvent.click(screen.getByRole('button', { name: 'Start' }))
  expect(await screen.findByRole('region', { name: 'Job 4' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('link', { name: 'To the second app' }))
  expect(await screen.findByRole('heading', { level: 1, name: 'Second' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Job 4' })).toBeNull()
  await userEvent.click(screen.getByRole('tab', { name: 'Actions' }))
  expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled()
})

// the network map is a routed page under Networking, inside the shell.
test('/network/map renders the Network map page inside the shell', async () => {
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'GET /api/network/map': res(mapDoc()),
  })
  mount('/network/map')
  // The route is a lazy chunk; on a loaded full run its first paint can pass `findBy*`'s 1s default, so wait longer
  // without a timeout-shaped selector (the selector contract keys roles by their props, and a timeout is not one).
  await waitFor(
    () => expect(screen.getByRole('heading', { level: 1, name: 'Network map' })).toBeInTheDocument(),
    { timeout: 10_000 },
  )
  await waitFor(
    () => expect(screen.getByRole('region', { name: 'Network segmentation' })).toBeInTheDocument(),
    { timeout: 10_000 },
  )
  expect(screen.getByRole('navigation', { name: 'StackHull main' })).toHaveTextContent('Network')
  expect(screen.getByRole('link', { name: 'Network' })).toHaveAttribute('aria-current', 'page')
})

test('before setup every route goes to the wizard path', async () => {
  stubFetch({ 'GET /api/auth/setup': res({ setup_required: true }) })
  mount('/')
  expect(await screen.findByRole('heading', { name: 'Set up StackHull' }, { timeout: 10_000 })).toBeInTheDocument()
})

// Every routed page is a lazy chunk behind a Suspense fallback that sits below the shell.
test('a routed page loads behind the fallback, inside the shell, then shows its heading', async () => {
  document.cookie = 'hull_csrf=tok'
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    ...dashboard,
    'GET /api/settings/paths': res({
      values: { config_root: '/srv/hull/config', data_root: '/srv/hull/data', backup_target: null }, read_only: [], read_only_reasons: {}, own_route: {},
    }),
    'GET /api/settings/media': res({
      values: { puid: 911, pgid: 911, umask: '002', categories: [], libraries: [] }, read_only: [], read_only_reasons: {}, own_route: {},
    }),
  })
  mount('/settings/storage')
  expect(await screen.findByText('Loading page')).toBeInTheDocument()
  // the shell is already up while the page chunk loads
  expect(await screen.findByRole('navigation', { name: 'StackHull main' })).toBeInTheDocument()
  expect(screen.getByText('Loading page')).toBeInTheDocument()
  storageGate.open()
  expect(await screen.findByRole('heading', { name: 'Storage' }, { timeout: 10_000 })).toBeInTheDocument()
  expect(screen.queryByText('Loading page')).not.toBeInTheDocument()
})

test('the tab title names the page and the product, on login and in the shell', async () => {
  document.cookie = 'hull_csrf=tok'
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'GET /api/system/attention': res(attentionDoc([])),
  })
  document.title = '' // no leftover title can satisfy the assertion below
  const view = mount('/attention')
  expect(await screen.findByRole('heading', { name: 'Needs attention' })).toBeInTheDocument()
  await waitFor(() => expect(document.title).toBe('Needs attention - StackHull'), { timeout: 10_000 })
  view.unmount()

  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ code: 'unauthorized', message: 'no' }, 401),
  })
  document.title = ''
  mount('/')
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  await waitFor(() => expect(document.title).toBe('Sign in - StackHull'), { timeout: 10_000 })
})

test('the host name from the setup probe leads the tab title, before and after sign-in', async () => {
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false, host_name: 'node-a' }),
    'GET /api/auth/session': res({ code: 'unauthorized', message: 'no' }, 401),
  })
  document.title = ''
  mount('/')
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  await waitFor(() => expect(document.title).toBe('node-a - Sign in - StackHull'), { timeout: 10_000 })
})

// A signed-in visitor who mistypes an address keeps the shell: the nav is there to get back, and the page needs
// no lazy chunk, so there is no loading fallback either.
test.each(['/no-such-page', '/settings/no-such-tab'])('a signed-in visitor at %s gets "Page not found" inside the shell', async (path) => {
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    ...dashboard,
  })
  document.title = ''
  mount(path)
  expect(await screen.findByRole('heading', { level: 1, name: 'Page not found' })).toBeInTheDocument()
  expect(screen.getByRole('navigation', { name: 'StackHull main' })).toHaveTextContent('Dashboard')
  expect(screen.getByRole('main')).toContainElement(screen.getByRole('heading', { name: 'Page not found' }))
  expect(screen.getAllByRole('main')).toHaveLength(1)
  expect(screen.getByRole('link', { name: 'Go to the dashboard' })).toHaveAttribute('href', '/')
  expect(screen.queryByText('Loading page')).not.toBeInTheDocument()
  await waitFor(() => expect(document.title).toBe('Page not found - StackHull'), { timeout: 10_000 })
})

// ...and one who is not signed in meets the same gate as on any other address, instead of a page that
// answers without checking who is asking.
test('an unknown path sends a visitor without a session to sign in', async () => {
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ code: 'unauthorized', message: 'no' }, 401),
  })
  mount('/no-such-page')
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Page not found' })).not.toBeInTheDocument()
})

test('a 401 from any call returns to login', async () => {
  let session = 0
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': () =>
      session++ ? res({ code: 'unauthorized', message: 'expired' }, 401) : res({ username: 'admin', reauth_valid_until: null }),
    'GET /api/apps?installed=true': res({ code: 'unauthorized', message: 'expired' }, 401),
    'GET /api/jobs?status=running': res({ jobs: [] }),
  })
  mount('/')
  await waitFor(() => expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument(), { timeout: 5000 })
})
