import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../test/helpers'
import { ReauthDialog } from './ReauthDialog'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

// jsdom does not implement <dialog> modality, so query hidden content too.
const field = () => screen.getByLabelText('Password', { selector: 'input' }) as HTMLInputElement

test('posts the password with CSRF, clears the field and reports success', async () => {
  const f = stubFetch({ 'POST /api/auth/reauth': res({ reauth_valid_until: 'x' }) })
  const onDone = vi.fn()
  render(<ReauthDialog onDone={onDone} />)
  await userEvent.type(field(), 'fake-pass-1')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm', hidden: true }))
  await waitFor(() => expect(onDone).toHaveBeenCalledWith(true))
  const init = sent(f, 'POST /api/auth/reauth')
  expect(JSON.parse(init?.body as string)).toEqual({ password: 'fake-pass-1' })
  expect(init?.headers['X-CSRF-Token']).toBe('tok')
  expect(field().value).toBe('')
})

test('a wrong password shows the error and leaves the field empty', async () => {
  stubFetch({ 'POST /api/auth/reauth': res({ code: 'unauthorized', message: 'invalid credentials' }, 401) })
  const onDone = vi.fn()
  render(<ReauthDialog onDone={onDone} />)
  await userEvent.type(field(), 'wrong-pass')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm', hidden: true }))
  expect(await screen.findByRole('alert', { hidden: true })).toHaveTextContent('invalid credentials')
  expect(field().value).toBe('')
  expect(onDone).not.toHaveBeenCalled()
})

test('Cancel clears the field and reports false', async () => {
  const onDone = vi.fn()
  render(<ReauthDialog onDone={onDone} />)
  await userEvent.type(field(), 'typed')
  await userEvent.click(screen.getByRole('button', { name: 'Cancel', hidden: true }))
  expect(onDone).toHaveBeenCalledWith(false)
  expect(field().value).toBe('')
})

const session = (totp_enabled: boolean) =>
  res({ username: 'admin', reauth_valid_until: null, totp_enabled })

test('once the session says totp_enabled, a code field appears and is sent with the password', async () => {
  const f = stubFetch({
    'GET /api/auth/session': session(true),
    'POST /api/auth/reauth': res({ reauth_valid_until: 'x' }),
  })
  const onDone = vi.fn()
  render(<ReauthDialog onDone={onDone} />)
  const code = await screen.findByLabelText('Code', { selector: 'input' })
  expect(code).toHaveAttribute('autocomplete', 'one-time-code')
  expect(code).toHaveAttribute('inputmode', 'numeric')
  await userEvent.type(field(), 'fake-pass-1')
  await userEvent.type(code, '123456')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm', hidden: true }))
  await waitFor(() => expect(onDone).toHaveBeenCalledWith(true))
  expect(JSON.parse(sent(f, 'POST /api/auth/reauth')!.body as string)).toEqual({ password: 'fake-pass-1', code: '123456' })
  expect((code as HTMLInputElement).value).toBe('')
})

test('with the factor off the body stays password-only', async () => {
  const f = stubFetch({
    'GET /api/auth/session': session(false),
    'POST /api/auth/reauth': res({ reauth_valid_until: 'x' }),
  })
  const onDone = vi.fn()
  render(<ReauthDialog onDone={onDone} />)
  await waitFor(() => expect(screen.queryByLabelText('Code', { selector: 'input' })).not.toBeInTheDocument())
  await userEvent.type(field(), 'fake-pass-1')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm', hidden: true }))
  await waitFor(() => expect(onDone).toHaveBeenCalledWith(true))
  expect(JSON.parse(sent(f, 'POST /api/auth/reauth')!.body as string)).toEqual({ password: 'fake-pass-1' })
})
