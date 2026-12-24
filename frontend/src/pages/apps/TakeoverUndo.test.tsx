import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { TakeoverUndo } from './TakeoverUndo'

const PATH = '/api/apps/whoami/takeover'
const app = (installed = true) => ({ id: 'whoami', name: 'Whoami', installed }) as Schemas['AppDetail']
const state = (o: Partial<Schemas['TakeoverState']> = {}) => ({
  app: 'whoami', host: 'who.example.com', taken_at: '2026-12-01T10:00:00Z', undo_until: '2026-12-31T10:00:00Z', available: true, refused_reason: null, public: false, ...o,
})
const show = (o: { installed?: boolean; busy?: boolean } = {}) => {
  const onJob = vi.fn()
  render(<TakeoverUndo app={app(o.installed)} busy={o.busy ?? false} onJob={onJob} />)
  return onJob
}

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

test('an app that took no route over shows nothing, nor does one the server does not know', async () => {
  const f = stubFetch({ [`GET ${PATH}`]: res(state({ host: null, available: false })) })
  show()
  await waitFor(() => expect(f).toHaveBeenCalled())
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.queryByRole('heading')).toBeNull()
})

test('undo says that the app goes and its data stays, and starts only after that is confirmed', async () => {
  const f = stubFetch({ [`GET ${PATH}`]: res(state()), [`POST ${PATH}/undo`]: res({ job_id: 7 }, 202) })
  const onJob = show()
  expect(await screen.findByText('You can undo this until 2026-12-31 10:00 UTC.')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Undo takeover' }))
  const dialog = screen.getByRole('dialog', { name: 'Undo the route takeover?' })
  expect(dialog).toHaveTextContent('This removes Whoami. Its config and data are kept.')
  expect(dialog).toHaveTextContent('The old route for who.example.com is put back')
  expect(dialog).not.toHaveTextContent('no StackHull login')
  expect(sent(f, `POST ${PATH}/undo`)).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Remove Whoami and restore the route' }))
  await waitFor(() => expect(onJob).toHaveBeenCalledWith(7))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('an undo that is not possible is off and says why', async () => {
  stubFetch({ [`GET ${PATH}`]: res(state({ available: false, refused_reason: 'the time to undo is over' })) })
  show()
  const button = await screen.findByRole('button', { name: 'Undo takeover' })
  expect(button).toBeDisabled()
  expect(button).toHaveAccessibleDescription('Not possible now: the time to undo is over')
})

test('for an app that is not installed only the route comes back, with no deadline', async () => {
  stubFetch({ [`GET ${PATH}`]: res(state({ undo_until: null })) })
  show({ installed: false })
  expect(await screen.findByText(/There is no deadline/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Undo takeover' }))
  expect(screen.getByRole('dialog')).not.toHaveTextContent('This removes')
  expect(screen.getByRole('button', { name: 'Restore the route' })).toBeVisible()
})

test('it says when the old route comes back without the StackHull login', async () => {
  stubFetch({ [`GET ${PATH}`]: res(state({ public: true })) })
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Undo takeover' }))
  expect(screen.getByRole('dialog')).toHaveTextContent('The old route has no StackHull login.')
})

test('a refused undo stays in the dialog', async () => {
  stubFetch({ [`GET ${PATH}`]: res(state()), [`POST ${PATH}/undo`]: res({ code: 'conflict', message: 'another job is running' }, 409) })
  const onJob = show()
  await userEvent.click(await screen.findByRole('button', { name: 'Undo takeover' }))
  await userEvent.click(screen.getByRole('button', { name: /^Remove Whoami/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('another job is running')
  expect(screen.getByRole('dialog')).toBeVisible()
  expect(onJob).not.toHaveBeenCalled()
})

test('a running job turns the button off', async () => {
  stubFetch({ [`GET ${PATH}`]: res(state()) })
  show({ busy: true })
  expect(await screen.findByRole('button', { name: 'Undo takeover' })).toBeDisabled()
})

test('a state that cannot be read is said, not hidden', async () => {
  stubFetch({ [`GET ${PATH}`]: res({ code: 'internal', message: 'it broke' }, 500) })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('it broke')
})
