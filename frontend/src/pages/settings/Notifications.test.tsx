import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { NAV } from '../../nav'
import { res, sent, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Notifications } from './Notifications'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const EVENTS = [
  { name: 'update_failed', severity: 'error', default_on: true },
  { name: 'update_available', severity: 'info', default_on: false },
]
const channel = (over = {}) => ({
  id: 'phone', kind: 'ntfy', config: { server: 'https://ntfy.example.com' }, events: ['update_failed'], enabled: true,
  secrets: { topic: { set: true }, token: { set: false } }, last_result: null, ...over,
})
const routes = (channels: unknown[] = [channel()]) => ({
  'GET /api/notifications/channels': res(channels),
  'GET /api/notifications/events': res(EVENTS),
})
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)

test('the nav has a Notifications entry', () => {
  expect(NAV).toContainEqual({ path: '/settings/notifications', label: 'Notifications', section: 'Settings' })
})

test('the list shows kind, enabled state and the last result', async () => {
  stubFetch(routes([channel({ last_result: { ts: 't', ok: false, error_class: 'http_4xx', status: 403 } })]))
  renderAt(<Notifications />, '/settings/notifications')
  const list = await screen.findByRole('list', { name: 'Channels' })
  expect(list).toHaveTextContent('phone ntfy failed: http_4xx (403)')
  expect(screen.getByRole('checkbox', { name: 'Enabled phone' })).toBeChecked()
})

test('add: catalogue defaults are ticked, secrets go in the body once and the input is cleared', async () => {
  const f = stubFetch({ ...routes([]), 'POST /api/notifications/channels': res(channel(), 201) })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Add channel' }))
  expect(screen.getByRole('checkbox', { name: 'update_failed' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'update_available' })).not.toBeChecked()
  await userEvent.type(screen.getByLabelText('Channel ID'), 'phone')
  await userEvent.type(screen.getByLabelText('Server URL'), 'https://ntfy.example.com')
  const topic = screen.getByLabelText('Topic')
  expect(topic).toHaveAttribute('type', 'password')
  await userEvent.type(topic, 'fake-topic-123456')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(sent(f, 'POST /api/notifications/channels')?.headers['X-CSRF-Token']).toBe('tok')
  expect(body(f, 'POST /api/notifications/channels')).toEqual({
    id: 'phone', kind: 'ntfy', config: { server: 'https://ntfy.example.com' }, events: ['update_failed'],
    enabled: true, secrets: { topic: 'fake-topic-123456' },
  })
  expect(document.body.textContent).not.toContain('fake-topic-123456')
})

test('edit: a stored secret shows as stored and an empty input keeps it', async () => {
  const f = stubFetch({ ...routes(), 'PUT /api/notifications/channels/phone': res(channel()) })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Edit phone' }))
  const form = screen.getByRole('form', { name: 'Edit phone' })
  expect(within(form).getByLabelText(/Topic/)).toHaveValue('')
  expect(within(form).getByLabelText(/Topic/)).toHaveAttribute('placeholder', 'stored - type to replace')
  expect(screen.getByLabelText('Channel ID')).toBeDisabled()
  await userEvent.click(within(form).getByRole('checkbox', { name: 'update_available' }))
  await userEvent.click(within(form).getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(sent(f, 'PUT /api/notifications/channels/phone')?.headers['X-CSRF-Token']).toBe('tok')
  expect(body(f, 'PUT /api/notifications/channels/phone')).toMatchObject({
    events: ['update_failed', 'update_available'], secrets: {},
  })
})

test('a save error is shown and the form stays open', async () => {
  stubFetch({ ...routes([]), 'POST /api/notifications/channels': res({ code: 'validation_error', message: 'chat_id must be a number' }, 422) })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Add channel' }))
  await userEvent.type(screen.getByLabelText('Channel ID'), 'x')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('chat_id must be a number')
  expect(screen.getByRole('form', { name: 'Add channel' })).toBeInTheDocument()
})

test('Test shows the sender result: the error class and status, never text', async () => {
  const f = stubFetch({
    ...routes(),
    'POST /api/notifications/channels/phone/test': res({ ok: false, error_class: 'http_4xx', status: 403 }),
  })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Test phone' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Test failed: http_4xx (403)')
  expect(screen.getByRole('status')).toHaveAttribute('data-tone', 'fail')
  expect(sent(f, 'POST /api/notifications/channels/phone/test')?.headers['X-CSRF-Token']).toBe('tok')
})

test('Test reports success', async () => {
  stubFetch({ ...routes(), 'POST /api/notifications/channels/phone/test': res({ ok: true, error_class: null, status: 200 }) })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Test phone' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Test sent')
  expect(screen.getByRole('status')).not.toHaveAttribute('data-tone')
})

test('the enabled toggle sends the channel with enabled flipped and no secrets', async () => {
  const f = stubFetch({ ...routes(), 'PUT /api/notifications/channels/phone': res(channel({ enabled: false })) })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('checkbox', { name: 'Enabled phone' }))
  await screen.findByRole('list', { name: 'Channels' })
  expect(body(f, 'PUT /api/notifications/channels/phone')).toMatchObject({ enabled: false, secrets: {}, kind: 'ntfy' })
  expect(sent(f, 'PUT /api/notifications/channels/phone')?.headers['X-CSRF-Token']).toBe('tok')
})

test('delete asks first; Keep cancels and Confirm deletes with the CSRF token', async () => {
  const f = stubFetch({ ...routes(), 'DELETE /api/notifications/channels/phone': res(undefined, 204) })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Delete phone' }))
  await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
  expect(sent(f, 'DELETE /api/notifications/channels/phone')).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Delete phone' }))
  expect(screen.getByRole('dialog', { name: 'Delete phone?' })).toHaveTextContent('Delete phone and its stored secrets?')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm delete' }))
  await vi.waitFor(() => expect(sent(f, 'DELETE /api/notifications/channels/phone')?.headers['X-CSRF-Token']).toBe('tok'))
})

test('no secret input is prefilled; a stored secret shows only as set', async () => {
  stubFetch(routes())
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Edit phone' }))
  const form = screen.getByRole('form', { name: 'Edit phone' })
  const secrets = form.querySelectorAll<HTMLInputElement>('input[type="password"]')
  expect(secrets).toHaveLength(2)
  for (const s of secrets) {
    expect(s).toHaveValue('')
    expect(s).not.toHaveAttribute('value')
  }
  expect(within(form).getByLabelText(/Topic/)).toHaveAccessibleDescription('Set. Leave empty to keep it.')
  expect(within(form).getByLabelText(/Access token/)).toHaveAccessibleDescription('Not set.')
})

test('a row lists the events the channel gets', async () => {
  stubFetch(routes([channel({ events: ['update_failed', 'update_available'] })]))
  renderAt(<Notifications />, '/settings/notifications')
  expect(await screen.findByRole('list', { name: 'Channels' })).toHaveTextContent('Events: update_failed, update_available')
})

test('the note explains the site prefix and points at Settings → Site', async () => {
  stubFetch(routes([]))
  renderAt(<Notifications />, '/settings/notifications')
  await screen.findByRole('heading', { name: 'Notifications' })
  expect(screen.getByText('[HomeServer] Certificate failed: default')).toBeInTheDocument()
  expect(screen.getByText('[node-b]')).toBeInTheDocument()
  expect(document.body.textContent).toMatch(/When this site has a name or id set, notification titles are prefixed/)
  expect(document.body.textContent).toMatch(/never\s+synced between sites/)
  expect(screen.getByRole('link', { name: 'Settings → Site' })).toHaveAttribute('href', '/settings/site')
})

test('a refused delete keeps the question open and says why', async () => {
  stubFetch({ ...routes(), 'DELETE /api/notifications/channels/phone': res({ code: 'conflict', message: 'a send is running' }, 409) })
  renderAt(<Notifications />, '/settings/notifications')
  await userEvent.click(await screen.findByRole('button', { name: 'Delete phone' }))
  await userEvent.click(screen.getByRole('button', { name: 'Confirm delete' }))
  expect(await screen.findByText(/a send is running/)).toBeInTheDocument()
  expect(screen.getByRole('dialog', { name: 'Delete phone?' })).toBeInTheDocument()
})
