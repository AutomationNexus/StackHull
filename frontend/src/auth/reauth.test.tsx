import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { post } from '../api/client'
import { res, stubFetch } from '../test/helpers'
import { AuthProvider } from './AuthContext'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

/** Two sensitive calls started together, the way two panels' actions can be when the reauth window has lapsed. */
function Pair({ onSettled }: { onSettled: (r: PromiseSettledResult<unknown>[]) => void }) {
  return (
    <button onClick={() => void Promise.allSettled([post('/api/x'), post('/api/y')]).then(onSettled)}>Go</button>
  )
}

function mount(onSettled: (r: PromiseSettledResult<unknown>[]) => void) {
  let reauthed = false
  stubFetch({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null, totp_enabled: false }),
    'POST /api/auth/reauth': () => {
      reauthed = true
      return res({ reauth_valid_until: 'x' })
    },
    'POST /api/x': () => (reauthed ? res({ done: 'x' }) : res({ code: 'reauth_required', message: 'again' }, 403)),
    'POST /api/y': () => (reauthed ? res({ done: 'y' }) : res({ code: 'reauth_required', message: 'again' }, 403)),
  })
  render(
    <MemoryRouter>
      <AuthProvider>
        <Pair onSettled={onSettled} />
      </AuthProvider>
    </MemoryRouter>,
  )
}

// jsdom does not implement <dialog> modality, so the dialog's controls are queried as hidden too.
const dialogButton = (name: string) => screen.findByRole('button', { name, hidden: true })

test('one dialog answer settles every call waiting on a re-authentication', async () => {
  const onSettled = vi.fn()
  mount(onSettled)
  await userEvent.click(screen.getByRole('button', { name: 'Go' }))
  await userEvent.type(await screen.findByLabelText('Password', { selector: 'input' }), 'fake-pass-1')
  await userEvent.click(await dialogButton('Confirm'))
  await waitFor(() => expect(onSettled).toHaveBeenCalled())
  const [results] = onSettled.mock.calls[0] as [PromiseSettledResult<unknown>[]]
  expect(results.map((r) => r.status)).toEqual(['fulfilled', 'fulfilled'])
  expect(results.map((r) => (r as PromiseFulfilledResult<unknown>).value)).toEqual([{ done: 'x' }, { done: 'y' }])
})

test('cancelling the dialog cancels every call waiting on it, none is left pending', async () => {
  const onSettled = vi.fn()
  mount(onSettled)
  await userEvent.click(screen.getByRole('button', { name: 'Go' }))
  await userEvent.click(await dialogButton('Cancel'))
  await waitFor(() => expect(onSettled).toHaveBeenCalled())
  const [results] = onSettled.mock.calls[0] as [PromiseSettledResult<unknown>[]]
  expect(results.map((r) => r.status)).toEqual(['rejected', 'rejected'])
  expect(results.map((r) => (r as PromiseRejectedResult).reason)).toEqual([
    expect.objectContaining({ code: 'reauth_cancelled' }),
    expect.objectContaining({ code: 'reauth_cancelled' }),
  ])
})

test('a gated call made after the dialog closed opens it again', async () => {
  const onSettled = vi.fn()
  mount(onSettled)
  await userEvent.click(screen.getByRole('button', { name: 'Go' }))
  await userEvent.click(await dialogButton('Cancel'))
  await waitFor(() => expect(onSettled).toHaveBeenCalledTimes(1))
  expect(screen.queryByRole('button', { name: 'Confirm', hidden: true })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Go' }))
  expect(await dialogButton('Confirm')).toBeInTheDocument()
})
