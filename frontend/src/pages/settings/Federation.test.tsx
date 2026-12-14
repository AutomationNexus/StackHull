import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { NAV } from '../../nav'
import { Federation } from './Federation'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

type Values = { role: string, sites: unknown[], scrape_interval_s: number }

const group = (values: Values, readOnly: string[] = []) =>
  res({ values, read_only: readOnly, read_only_reasons: Object.fromEntries(readOnly.map((k) => [k, 'locked'])) })
const token = (present: boolean) => res({ present, rotated_hint: present ? '2026-12-13T11:00:00Z' : null })
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)

const off = (): Values => ({ role: 'off', sites: [], scrape_interval_s: 60 })
const hub = (sites: unknown[] = []): Values => ({ role: 'hub', sites, scrape_interval_s: 60 })
const spoke = (): Values => ({ role: 'spoke', sites: [], scrape_interval_s: 60 })

test('the nav has a Settings → Federation entry', () => {
  expect(NAV).toContainEqual({ path: '/settings/federation', label: 'Federation', section: 'Settings' })
})

test('a role change saves only that key, and a non-hub has no sites editor', async () => {
  const f = stubFetch({
    'GET /api/settings/federation': group(off()),
    'GET /api/federation/token': token(false),
    'PUT /api/settings/federation': group(spoke()),
  })
  renderAt(<Federation />, '/settings/federation')
  expect(await screen.findByLabelText('Role')).toHaveValue('off')
  expect(screen.queryByRole('button', { name: 'Add site' })).not.toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Role'), 'spoke')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'spoke' })
})

test('switching a hub away from hub clears its sites in the same patch', async () => {
  const f = stubFetch({
    'GET /api/settings/federation': group(hub([{ id: 'node-b', name: 'Node B', target: 'https://node-b.example.com', enabled: true }])),
    'GET /api/federation/token': token(false),
    'PUT /api/settings/federation': group(off()),
  })
  renderAt(<Federation />, '/settings/federation')
  await userEvent.selectOptions(await screen.findByLabelText('Role'), 'off')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'off', sites: [] })
})

test('the sites editor adds a row and refuses a slug that is not a lowercase slug', async () => {
  const f = stubFetch({
    'GET /api/settings/federation': group(hub()),
    'GET /api/federation/token': token(false),
    'PUT /api/settings/federation': group(hub()),
  })
  renderAt(<Federation />, '/settings/federation')
  await userEvent.click(await screen.findByRole('button', { name: 'Add site' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'Node B')
  await userEvent.type(screen.getByLabelText('Name'), 'Node B')
  await userEvent.type(screen.getByLabelText('Target'), 'https://node-b.example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Use 1-32 lowercase letters, digits or interior hyphens.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()

  await userEvent.clear(screen.getByLabelText('Site id'))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(body(f, 'PUT /api/settings/federation')).toEqual({
    sites: [{ id: 'node-b', name: 'Node B', target: 'https://node-b.example.com', enabled: true }],
  })
})

test('a site target with a path is refused on the field, before the request', async () => {
  const f = stubFetch({
    'GET /api/settings/federation': group(hub()),
    'GET /api/federation/token': token(false),
  })
  renderAt(<Federation />, '/settings/federation')
  await userEvent.click(await screen.findByRole('button', { name: 'Add site' }))
  await userEvent.type(screen.getByLabelText('Site id'), 'node-b')
  await userEvent.type(screen.getByLabelText('Name'), 'Node B')
  await userEvent.type(screen.getByLabelText('Target'), 'https://node-b.example.com/panel')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Use the host only, with no path, query or fragment.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
})

test('Generate token shows the value once; a later visit reports only that it is present', async () => {
  const f = stubFetch({
    'GET /api/settings/federation': group(spoke()),
    'GET /api/federation/token': token(false),
    'POST /api/federation/token': res({ token: 'hull_TEST_token_value' }),
  })
  const first = renderAt(<Federation />, '/settings/federation')
  await userEvent.click(await screen.findByRole('button', { name: 'Generate token' }))
  expect(await screen.findByLabelText('New federation token')).toHaveValue('hull_TEST_token_value')
  expect(screen.getByText(/shown once/)).toBeInTheDocument()
  expect(sent(f, 'POST /api/federation/token')?.headers['X-CSRF-Token']).toBe('tok')
  first.unmount()
  vi.unstubAllGlobals()

  stubFetch({
    'GET /api/settings/federation': group(spoke()),
    'GET /api/federation/token': token(true),
  })
  renderAt(<Federation />, '/settings/federation')
  expect(await screen.findByText(/A token is present/)).toBeInTheDocument()
  expect(screen.queryByLabelText('New federation token')).not.toBeInTheDocument()
})

test('with federation off the token button is disabled and says so', async () => {
  stubFetch({
    'GET /api/settings/federation': group(off()),
    'GET /api/federation/token': token(false),
  })
  renderAt(<Federation />, '/settings/federation')
  expect(await screen.findByRole('button', { name: 'Generate token' })).toBeDisabled()
  expect(screen.getByText(/Set the role to spoke/)).toBeInTheDocument()
})

const SITE = { id: 'node-b', name: 'Node B', target: 'https://node-b.example.com', enabled: true }
const SITE_C = { id: 'node-c', name: 'Node C', target: 'https://node-c.example.com', enabled: true }
const fleetRow = (site: string, name: string, target: string, tokenPresent: boolean) =>
  ({ site, name, target, status: tokenPresent ? 'ok' : 'no-token', token_present: tokenPresent, checked_at: '2026-12-13T11:00:00Z' })

test('a hub seeds each saved site token state from the fleet, so an earlier token offers Remove', async () => {
  stubFetch({
    'GET /api/settings/federation': group(hub([SITE, SITE_C])),
    'GET /api/federation/token': token(false),
    'GET /api/federation/fleet': res([
      fleetRow('node-b', 'Node B', SITE.target, true),
      fleetRow('node-c', 'Node C', SITE_C.target, false),
    ]),
  })
  renderAt(<Federation />, '/settings/federation')
  expect(await screen.findByRole('button', { name: 'Remove token for Node B' })).toBeInTheDocument()
  expect(screen.getByText('token stored')).toBeInTheDocument()
  expect(screen.getByText('no token')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Remove token for Node C' })).not.toBeInTheDocument()
})

test('a 409 from the fleet read is silent: the token state stays unknown', async () => {
  stubFetch({
    'GET /api/settings/federation': group(hub([SITE])),
    'GET /api/federation/token': token(false),
    'GET /api/federation/fleet': res({ code: 'conflict', message: 'only a hub reads the fleet', detail: null }, 409),
  })
  renderAt(<Federation />, '/settings/federation')
  expect(await screen.findByLabelText('Token for Node B')).toBeInTheDocument()
  expect(screen.getByText('unknown')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Remove token for Node B' })).not.toBeInTheDocument()
})

test('a site token is PUT with the typed value, then the row says stored and never renders it', async () => {
  const f = stubFetch({
    'GET /api/settings/federation': group(hub([SITE])),
    'GET /api/federation/token': token(false),
    'PUT /api/federation/sites/node-b/token': res({ site: 'node-b', present: true }),
  })
  renderAt(<Federation />, '/settings/federation')
  const input = await screen.findByLabelText('Token for Node B')
  expect(input).toHaveAttribute('type', 'password')
  expect(input).toHaveAttribute('autocomplete', 'off')
  expect(screen.getByText('unknown')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Remove token for Node B' })).not.toBeInTheDocument()

  const value = 'hull_TEST_site_token'
  await userEvent.type(input, value)
  await userEvent.click(screen.getByRole('button', { name: 'Save token for Node B' }))

  expect(await screen.findByText('token stored')).toBeInTheDocument()
  expect(body(f, 'PUT /api/federation/sites/node-b/token')).toEqual({ token: value })
  expect(sent(f, 'PUT /api/federation/sites/node-b/token')?.headers['X-CSRF-Token']).toBe('tok')
  expect(input).toHaveValue('')
  expect(screen.queryByText(value)).not.toBeInTheDocument()
  expect(document.body.textContent).not.toContain(value)
})

test('Remove token calls DELETE and flips the row to no token', async () => {
  const f = stubFetch({
    'GET /api/settings/federation': group(hub([SITE])),
    'GET /api/federation/token': token(false),
    'PUT /api/federation/sites/node-b/token': res({ site: 'node-b', present: true }),
    'DELETE /api/federation/sites/node-b/token': res({ site: 'node-b', present: false, removed: true }),
  })
  renderAt(<Federation />, '/settings/federation')
  await userEvent.type(await screen.findByLabelText('Token for Node B'), 'hull_TEST_site_token')
  await userEvent.click(screen.getByRole('button', { name: 'Save token for Node B' }))
  expect(await screen.findByText('token stored')).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: 'Remove token for Node B' }))
  expect(await screen.findByText('no token')).toBeInTheDocument()
  expect(sent(f, 'DELETE /api/federation/sites/node-b/token')).toBeDefined()
  expect(screen.queryByRole('button', { name: 'Remove token for Node B' })).not.toBeInTheDocument()
})

test('a token write failure shows the server message verbatim under the row', async () => {
  const message = 'only a hub stores site tokens'
  stubFetch({
    'GET /api/settings/federation': group(hub([SITE])),
    'GET /api/federation/token': token(false),
    'PUT /api/federation/sites/node-b/token': res({ code: 'conflict', message, detail: null }, 409),
  })
  renderAt(<Federation />, '/settings/federation')
  const input = await screen.findByLabelText('Token for Node B')
  await userEvent.type(input, 'hull_TEST_site_token')
  await userEvent.click(screen.getByRole('button', { name: 'Save token for Node B' }))

  expect(await screen.findByText(message)).toBeInTheDocument()
  expect(input).toHaveValue('hull_TEST_site_token')
  expect(screen.queryByText('token stored')).not.toBeInTheDocument()
})
