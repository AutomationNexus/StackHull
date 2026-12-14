import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../../test/helpers'
import { renderAt } from '../../../test/render'
import { stepProps } from '../../../test/stepProps'
import { newShared } from '../steps'
import { RoleStep, RoleSummary } from './RoleStep'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)

test('Standalone is the default and advances with no API write', async () => {
  const f = stubFetch({})
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  expect(screen.getByRole('radio', { name: /Standalone \(default, recommended\)/ })).toBeChecked()
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(f.mock.calls.some(([, init]) => ['PUT', 'POST'].includes((init as RequestInit | undefined)?.method ?? ''))).toBe(false)
  expect(p.shared.federation).toEqual({ role: 'off' })
  render(<RoleSummary shared={p.shared} />)
  expect(screen.getByText('Federation: Standalone.')).toBeInTheDocument()
})

test('hub with no first site saves only the role', async () => {
  const f = stubFetch({ 'PUT /api/settings/federation': res({}) })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'hub' })
  expect(sent(f, 'PUT /api/federation/sites/node-b/token')).toBeUndefined()
  expect(p.shared.federation).toEqual({ role: 'hub' })
  render(<RoleSummary shared={p.shared} />)
  expect(screen.getByText('Federation: Hub.')).toBeInTheDocument()
})

test('hub with a first site saves it in the same PUT and stores the token', async () => {
  const f = stubFetch({
    'PUT /api/settings/federation': res({}),
    'PUT /api/federation/sites/node-b/token': res({ site: 'node-b', present: true }),
  })
  const p = stepProps()
  const token = 'hull_TEST_first_site_token'
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  await userEvent.type(screen.getByLabelText('Name'), 'Node B')
  await userEvent.type(screen.getByLabelText('Target'), 'https://node-b.example.com')
  fireEvent.change(screen.getByLabelText('Token'), { target: { value: `${token} \n` } })
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(body(f, 'PUT /api/settings/federation')).toEqual({
    role: 'hub',
    sites: [{ id: 'node-b', name: 'Node B', target: 'https://node-b.example.com', enabled: true }],
  })
  expect(body(f, 'PUT /api/federation/sites/node-b/token')).toEqual({ token })
  expect(sent(f, 'PUT /api/federation/sites/node-b/token')?.headers['X-CSRF-Token']).toBe('tok')
  expect(document.body.textContent).not.toContain(token)
})

test('spoke saves role and site, then mints a token once and continues', async () => {
  const writeText = vi.fn(async () => undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  const f = stubFetch({
    'PUT /api/settings/federation': res({}),
    'PUT /api/settings/site': res({}),
    'POST /api/federation/token': res({ token: 'hull_TEST_spoke_token' }),
  })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  await userEvent.type(screen.getByLabelText('Display name'), 'Node B')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(screen.getByRole('heading', { name: 'Site token' })).toBeInTheDocument())
  expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'spoke', sites: [] })
  expect(body(f, 'PUT /api/settings/site')).toEqual({ id: 'node-b', name: 'Node B' })
  expect(p.shared.federation).toEqual({ role: 'spoke', siteId: 'node-b' })
  render(<RoleSummary shared={p.shared} />)
  expect(screen.getByText('Federation: Spoke (node-b).')).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  const field = await screen.findByLabelText('New federation token')
  expect(field).toHaveValue('hull_TEST_spoke_token')
  expect(field).toHaveAttribute('readonly')
  expect(sent(f, 'POST /api/federation/token')?.headers['X-CSRF-Token']).toBe('tok')
  expect(screen.getByText(/shown once/)).toBeInTheDocument()
  expect(document.body.textContent).not.toContain('hull_TEST_spoke_token')

  await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
  await waitFor(() => expect(writeText).toHaveBeenCalledWith('hull_TEST_spoke_token'))
  expect(await screen.findByText('Copied.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
})

test('spoke without a display name sends only the id and can continue without a token', async () => {
  const f = stubFetch({
    'PUT /api/settings/federation': res({}),
    'PUT /api/settings/site': res({}),
  })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('heading', { name: 'Site token' })
  expect(body(f, 'PUT /api/settings/site')).toEqual({ id: 'node-b' })
  await userEvent.click(screen.getByRole('button', { name: 'Continue without a token' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
})

test('hub validates the first site before any request', async () => {
  const f = stubFetch({
    'PUT /api/settings/federation': res({}),
  })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'Node B')
  await userEvent.type(screen.getByLabelText('Name'), 'Node B')
  await userEvent.type(screen.getByLabelText('Target'), 'https://node-b.example.com/panel')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByText('Use 1-32 lowercase letters, digits or interior hyphens.')).toBeInTheDocument()
  expect(screen.getByText('Use the host only, with no path, query or fragment.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
  expect(p.onDone).not.toHaveBeenCalled()
})

test('spoke validates its site id before any request', async () => {
  const f = stubFetch({
    'PUT /api/settings/federation': res({}),
    'PUT /api/settings/site': res({}),
  })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'bad_slug')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByText('Use 1-32 lowercase letters, digits or interior hyphens.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
  expect(sent(f, 'PUT /api/settings/site')).toBeUndefined()
})

test('hub validates an invalid token and a control character in the name before any request', async () => {
  const f = stubFetch({ 'PUT /api/settings/federation': res({}) })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Node\u0001B' } })
  await userEvent.type(screen.getByLabelText('Target'), 'https://node-b.example.com')
  await userEvent.type(screen.getByLabelText('Token'), 'hull token')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByText('Must not contain control characters.')).toBeInTheDocument()
  expect(screen.getByText('Use printable ASCII characters without spaces.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
  expect(sent(f, 'PUT /api/federation/sites/node-b/token')).toBeUndefined()
  expect(p.onDone).not.toHaveBeenCalled()
})

test('going back from a saved hub and choosing spoke clears the hub site list in the same PUT', async () => {
  const f = stubFetch({
    'PUT /api/settings/federation': res({}),
    'PUT /api/settings/site': res({}),
  })
  const shared = newShared()
  const first = stepProps({ shared })
  const view = renderAt(<RoleStep {...first} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  await userEvent.type(screen.getByLabelText('Name'), 'Node B')
  await userEvent.type(screen.getByLabelText('Target'), 'https://node-b.example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(first.onDone).toHaveBeenCalled())
  expect(shared.federation).toEqual({ role: 'hub' })
  view.unmount()

  const second = stepProps({ shared })
  renderAt(<RoleStep {...second} />, '/setup')
  expect(screen.getByRole('radio', { name: 'Hub' })).toBeChecked()
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-c')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('heading', { name: 'Site token' })
  const puts = f.mock.calls
    .filter(([path, init]) => path === '/api/settings/federation' && (init as RequestInit)?.method === 'PUT')
    .map(([, init]) => JSON.parse((init as RequestInit).body as string))
  expect(puts).toEqual([
    { role: 'hub', sites: [{ id: 'node-b', name: 'Node B', target: 'https://node-b.example.com', enabled: true }] },
    { role: 'spoke', sites: [] },
  ])
  expect(body(f, 'PUT /api/settings/site')).toEqual({ id: 'node-c' })
})

test('going back from a saved hub and choosing standalone clears the server role and sites', async () => {
  const f = stubFetch({ 'PUT /api/settings/federation': res({}) })
  const p = stepProps({ shared: { ...newShared(), federation: { role: 'hub' } } })
  renderAt(<RoleStep {...p} />, '/setup')
  expect(screen.getByRole('radio', { name: 'Hub' })).toBeChecked()
  await userEvent.click(screen.getByRole('radio', { name: /Standalone/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'off', sites: [] })
  expect(p.shared.federation).toEqual({ role: 'off' })
})

test('a token store failure after the site was saved reports the partial save', async () => {
  const f = stubFetch({
    'PUT /api/settings/federation': res({}),
    'PUT /api/federation/sites/node-b/token': res({ code: 'validation_error', message: 'token refused' }, 422),
  })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  await userEvent.type(screen.getByLabelText('Name'), 'Node B')
  await userEvent.type(screen.getByLabelText('Target'), 'https://node-b.example.com')
  await userEvent.type(screen.getByLabelText('Token'), 'hull_TEST_token')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The site was saved, but its token was not stored: token refused',
  )
  expect(body(f, 'PUT /api/settings/federation')).toEqual({
    role: 'hub',
    sites: [{ id: 'node-b', name: 'Node B', target: 'https://node-b.example.com', enabled: true }],
  })
  expect(p.shared.federation).toEqual({ role: 'hub' })
  expect(p.onDone).not.toHaveBeenCalled()
})

test('a server error shows an alert and keeps the step open', async () => {
  stubFetch({
    'PUT /api/settings/federation': res({ code: 'internal', message: 'the role is locked' }, 500),
  })
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('the role is locked')
  expect(p.onDone).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled()
})

test('Back calls onBack', async () => {
  stubFetch({})
  const p = stepProps()
  renderAt(<RoleStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('button', { name: 'Back' }))
  expect(p.onBack).toHaveBeenCalled()
  expect(p.onDone).not.toHaveBeenCalled()
})
