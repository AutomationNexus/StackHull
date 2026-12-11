import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { ApiError } from '../api/client'
import type { Auth } from '../auth/context'
import { res, sent, stubFetch } from '../test/helpers'
import { auth, renderAt } from '../test/render'
import { Login } from './Login'

afterEach(() => vi.unstubAllGlobals())

async function fill() {
  await userEvent.type(screen.getByLabelText('Username'), 'admin')
  await userEvent.type(screen.getByLabelText('Password'), 'fake-pass-1')
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
}

const anon = (login: ReturnType<typeof vi.fn<Auth['login']>>) => ({ ...auth({ status: 'anon' }), login })

test('a non-null redirect is followed with location.assign', async () => {
  const assign = vi.fn()
  vi.stubGlobal('location', { ...window.location, assign })
  const login = vi.fn<Auth['login']>().mockResolvedValue({ redirect: 'https://app.example.com/x' })
  renderAt(<Login />, '/login?next=/store', '/login', anon(login))
  await fill()
  await waitFor(() => expect(assign).toHaveBeenCalledWith('https://app.example.com/x'))
})

test('otherwise it goes to next, and passes rd through untouched', async () => {
  const login = vi.fn<Auth['login']>().mockResolvedValue({ redirect: null })
  renderAt(<Login />, '/login?next=/store&rd=https%3A%2F%2Fapp.example.com%2F%3Fa%3D1', '/login', anon(login))
  await fill()
  await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/store'))
  expect(login).toHaveBeenCalledWith({
    username: 'admin', password: 'fake-pass-1', rd: 'https://app.example.com/?a=1',
  })
})

test('an unsafe next goes to /', async () => {
  const login = vi.fn<Auth['login']>().mockResolvedValue({ redirect: null })
  renderAt(<Login />, '/login?next=//evil.example', '/login', anon(login))
  await fill()
  await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/))
})

test('429 shows the wait and disables submit; the password field is empty', async () => {
  const login = vi.fn<Auth['login']>().mockRejectedValue(new ApiError(429, 'rate_limited', 'too many', null, 300))
  renderAt(<Login />, '/login', '/login', anon(login))
  await fill()
  expect(await screen.findByRole('alert')).toHaveTextContent('Too many attempts, try again in 5 minutes')
  expect(screen.getByRole('button', { name: 'Sign in' })).toBeDisabled()
  expect(screen.getByLabelText('Password')).toHaveValue('')
})

test('a wrong password shows the server message', async () => {
  const login = vi.fn<Auth['login']>().mockRejectedValue(new ApiError(401, 'unauthorized', 'invalid credentials'))
  renderAt(<Login />, '/login', '/login', anon(login))
  await fill()
  expect(await screen.findByRole('alert')).toHaveTextContent('invalid credentials')
})

test('setup_required sends the visitor to the wizard', () => {
  renderAt(<Login />, '/login', '/login', { status: 'setup' })
  expect(screen.getByTestId('where')).toHaveTextContent('/setup')
})

const pending = (refresh = vi.fn()) => {
  const login = vi.fn<Auth['login']>().mockResolvedValue({ redirect: null, next: 'totp' })
  return { login, refresh }
}

async function reachCodeStep(login: ReturnType<typeof vi.fn<Auth['login']>>, refresh = vi.fn()) {
  renderAt(<Login />, '/login', '/login', { ...auth({ status: 'anon' }), login, refresh })
  await fill()
  await screen.findByLabelText('Code')
  return refresh
}

test('{next: "totp"} keeps the page on a code step and follows no redirect', async () => {
  const { login, refresh } = pending()
  await reachCodeStep(login, refresh)
  expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
  expect(screen.getByLabelText('Code')).toHaveAttribute('autocomplete', 'one-time-code')
  expect(screen.getByLabelText('Code')).toHaveAttribute('inputmode', 'numeric')
  expect(screen.queryByTestId('where')).not.toBeInTheDocument()
  expect(refresh).not.toHaveBeenCalled()
})

test('the code step posts one code, refreshes the session and follows next', async () => {
  const f = stubFetch({ 'POST /api/auth/login/totp': res({ redirect: null, next: null }) })
  const { login, refresh } = pending()
  await reachCodeStep(login, refresh)
  await userEvent.type(screen.getByLabelText('Code'), '123456')
  await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
  await waitFor(() => expect(refresh).toHaveBeenCalled())
  const body = JSON.parse(sent(f, 'POST /api/auth/login/totp')!.body as string)
  expect(body).toEqual({ code: '123456', rd: null })
  await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/))
})

test('the recovery switch swaps the field and sends recovery_code alone', async () => {
  const f = stubFetch({ 'POST /api/auth/login/totp': res({ redirect: null, next: null }) })
  const { login } = pending()
  await reachCodeStep(login)
  await userEvent.click(screen.getByRole('checkbox', { name: 'Use a recovery code' }))
  expect(screen.queryByLabelText('Code')).not.toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Recovery code'), 'abcde-fghij')
  await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
  await waitFor(() => expect(sent(f, 'POST /api/auth/login/totp')).toBeDefined())
  expect(JSON.parse(sent(f, 'POST /api/auth/login/totp')!.body as string)).toEqual({ recovery_code: 'abcde-fghij', rd: null })
})

test('a wrong code shows the server message and stays on the step', async () => {
  stubFetch({ 'POST /api/auth/login/totp': res({ code: 'unauthorized', message: 'invalid credentials' }, 401) })
  const { login } = pending()
  await reachCodeStep(login)
  await userEvent.type(screen.getByLabelText('Code'), '000000')
  await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('invalid credentials')
  expect(screen.getByLabelText('Code')).toBeInTheDocument()
})

test('back to password leaves the code step and discards the code', async () => {
  const { login } = pending()
  await reachCodeStep(login)
  await userEvent.type(screen.getByLabelText('Code'), '123456')
  await userEvent.click(screen.getByRole('button', { name: 'Back to password' }))
  expect(screen.getByLabelText('Password')).toHaveValue('')
  await screen.findByLabelText('Username')
  expect(screen.queryByLabelText('Code')).not.toBeInTheDocument()
})

test('a transport failure says the server cannot be reached, not "Sign-in failed"', async () => {
  const login = vi.fn<Auth['login']>().mockRejectedValue(new TypeError('Failed to fetch'))
  renderAt(<Login />, '/login', '/login', anon(login))
  await fill()
  expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the server')
  expect(screen.queryByText('Sign-in failed')).not.toBeInTheDocument()
})

test('a code step that cannot reach the server says so too', async () => {
  stubFetch({ 'POST /api/auth/login/totp': () => { throw new TypeError('Failed to fetch') } })
  const { login } = pending()
  await reachCodeStep(login)
  await userEvent.type(screen.getByLabelText('Code'), '123456')
  await userEvent.click(screen.getByRole('button', { name: 'Verify' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the server')
})
