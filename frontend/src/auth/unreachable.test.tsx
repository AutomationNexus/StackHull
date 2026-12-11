import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import { App } from '../App'
import { SystemInfoProvider } from '../hooks/useSystemInfo'
import { res, stubFetch } from '../test/helpers'
import { AuthProvider } from './AuthContext'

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

const down = () => {
  throw new TypeError('Failed to fetch')
}

test('a network failure on load shows the server as unreachable, with Retry, not the login form', async () => {
  stubFetch({ 'GET /api/auth/setup': down })
  mount('/store')
  expect(await screen.findByRole('heading', { name: 'Cannot reach the server' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled()
  expect(screen.queryByRole('heading', { name: 'Sign in' })).not.toBeInTheDocument()
})

test('a gateway error is the server being unreachable, not a signed-out session', async () => {
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ code: 'internal', message: 'bad gateway' }, 502),
  })
  mount('/')
  expect(await screen.findByRole('heading', { name: 'Cannot reach the server' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Sign in' })).not.toBeInTheDocument()
})

test('Retry asks again and opens the shell once the server answers', async () => {
  let up = false
  stubFetch({
    'GET /api/auth/setup': () => (up ? res({ setup_required: false }) : down()),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }),
    'GET /api/apps?installed=true': res({ apps: [] }),
    'GET /api/jobs?status=running': res({ jobs: [] }),
  })
  mount('/')
  await userEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  // still down: the state stays, and says so
  expect(await screen.findByText('Still no answer from the server.')).toBeInTheDocument()
  up = true
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByRole('navigation', { name: 'Main' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Cannot reach the server' })).not.toBeInTheDocument()
})

test('a genuine 401 on the session probe is still a signed-out visitor', async () => {
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ code: 'unauthorized', message: 'no' }, 401),
  })
  mount('/store')
  expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Cannot reach the server' })).not.toBeInTheDocument()
})

test('the login route says unreachable too while the server does not answer', async () => {
  stubFetch({ 'GET /api/auth/setup': down })
  mount('/login')
  expect(await screen.findByRole('heading', { name: 'Cannot reach the server' })).toBeInTheDocument()
  expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
})
