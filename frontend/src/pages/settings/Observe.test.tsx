import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Observe } from './Observe'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { vi.unstubAllGlobals(); configureClient({ onUnauthorized: () => {}, requestReauth: async () => false }) })

type T = Record<string, unknown>
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString()

const agent = (over: T = {}): T => ({
  id: 'pve-a', name: 'Proxmox A', kind: 'node', site: 'home', ingest_url: null, expected: true, scrape: [], probes: [], ...over,
})
const row = (a: T, over: T = {}): T => ({
  agent: a, live_count: 1, first_push_at: ago(600), last_push_at: ago(20), last_error: null, ...over,
})
const settings = (over: T = {}, readOnly: string[] = []) => res({
  values: { agents: [], agent_silent_s: 180, ingest_hosts: [], retention_metrics_days: null, retention_logs_days: null, ...over },
  read_only: readOnly, read_only_reasons: Object.fromEntries(readOnly.map((k) => [k, 'locked by the operator'])),
})
const federation = (role = 'hub', over: T = {}) => res({
  values: { role, hub_url: null, push_logs: true, ...over }, read_only: [], read_only_reasons: {},
})
const pushOf = (role = 'hub', over: T = {}) => res({ role, hub_url: null, push_logs: true, token_present: false, ...over })
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)
/** The body of the latest request with this key, for a form that saves more than once. */
const lastBody = (f: ReturnType<typeof stubFetch>, key: string) => {
  const [method, path] = key.split(' ')
  const calls = f.mock.calls.filter((c) => c[0] === path && (c[1]?.method ?? 'GET') === method)
  return JSON.parse(calls.at(-1)?.[1]?.body as string)
}

const open = (rows: T[], extra: Record<string, ReturnType<typeof res>> = {}, role = 'hub', fed: T = {}) => {
  const f = stubFetch({
    'GET /api/settings/observe': settings(),
    'GET /api/settings/federation': federation(role, fed),
    'GET /api/observe/push': pushOf(role, fed.hub_url ? { hub_url: fed.hub_url } : {}),
    'GET /api/observe/agents': res(rows),
    ...extra,
  })
  renderAt(<Observe />, '/settings/observe')
  return f
}
const AGENTS = 'GET /api/observe/agents'

test('a hub with no agents says so and offers the add form', async () => {
  open([])
  expect(await screen.findByText('No agents yet')).toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 2, name: 'Add an agent' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add agent' })).toBeInTheDocument()
})

test('each agent shows its kind, site, live tokens and last push, and silence is never healthy', async () => {
  open([
    row(agent()),
    row(agent({ id: 'never', name: 'Never', kind: 'site' }), { last_push_at: null, first_push_at: null }),
    row(agent({ id: 'quiet', name: 'Quiet' }), { last_push_at: ago(7200), live_count: 2 }),
    row(agent({ id: 'bare', name: 'Bare' }), { last_push_at: null, live_count: 0 }),
    row(agent({ id: 'off', name: 'Off', expected: false }), { last_push_at: null }),
  ])
  const list = await screen.findByRole('list', { name: 'Observe agents' })
  const items = within(list).getAllByRole('listitem')
  expect(items).toHaveLength(5)
  expect(within(items[0]).getByText('Proxmox A')).toBeInTheDocument()
  expect(within(items[0]).getByText('Node')).toBeInTheDocument()
  expect(within(items[0]).getByText('pushing')).toBeInTheDocument()
  expect(within(items[0]).getByText('1 live token')).toBeInTheDocument()
  expect(within(items[0]).getByText('id pve-a · site home')).toBeInTheDocument()
  expect(within(items[0]).getByText('just now')).toBeInTheDocument()
  expect(within(items[1]).getByText('Site')).toBeInTheDocument()
  expect(within(items[1]).getByText('never pushed')).toBeInTheDocument()
  expect(within(items[1]).getByText('Never pushed')).toBeInTheDocument()
  expect(within(items[2]).getByText('silent')).toBeInTheDocument()
  expect(within(items[2]).getByText('2 live tokens')).toBeInTheDocument()
  expect(within(items[3]).getByText('no token yet')).toBeInTheDocument()
  expect(within(items[3]).getByText('0 live tokens')).toBeInTheDocument()
  expect(within(items[4]).getByText('not expected')).toBeInTheDocument()
  expect(screen.getAllByText('pushing')).toHaveLength(1)
})

test('adding an agent validates, posts the agent and reloads the list', async () => {
  const f = open([], { 'POST /api/observe/agents': res(row(agent()), 201) })
  await screen.findByText('No agents yet')
  await userEvent.click(screen.getByRole('button', { name: 'Add agent' }))
  expect(await screen.findAllByText('Use 1-32 lowercase letters, digits or interior hyphens.')).toHaveLength(2) // id and site
  expect(screen.getByText('An agent needs a name.')).toBeInTheDocument()
  expect(sent(f, 'POST /api/observe/agents')).toBeUndefined()

  await userEvent.type(screen.getByLabelText('Agent id'), 'PVE-A')
  await userEvent.type(screen.getByLabelText('Name'), 'Proxmox A')
  await userEvent.selectOptions(screen.getByLabelText('Kind'), 'site')
  await userEvent.type(screen.getByLabelText('Ingest URL'), 'https://hub.example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Add agent' }))
  await waitFor(() => expect(sent(f, 'POST /api/observe/agents')).toBeDefined())
  expect(body(f, 'POST /api/observe/agents')).toEqual({
    id: 'pve-a', name: 'Proxmox A', kind: 'site', site: 'pve-a', expected: true, ingest_url: 'https://hub.example.com',
  })
  expect(await screen.findByText('Added Proxmox A.')).toBeInTheDocument()
  expect(sentCount(f, AGENTS)).toBeGreaterThan(1)
})

test('a taken id is refused before anything is sent', async () => {
  const f = open([row(agent())])
  await screen.findByRole('list', { name: 'Observe agents' })
  await userEvent.type(screen.getByLabelText('Agent id'), 'pve-a')
  await userEvent.type(screen.getByLabelText('Name'), 'Again')
  await userEvent.click(screen.getByRole('button', { name: 'Add agent' }))
  expect(await screen.findByText('An agent with this id already exists.')).toBeInTheDocument()
  expect(sent(f, 'POST /api/observe/agents')).toBeUndefined()
})

test('editing keeps the id, patches the form fields and clears an emptied ingest URL', async () => {
  const f = open([row(agent({ ingest_url: 'https://hub.example.com' }))], {
    'PATCH /api/observe/agents/pve-a': res(row(agent())),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Edit Proxmox A' }))
  expect(await screen.findByRole('heading', { level: 2, name: 'Edit Proxmox A' })).toBeInTheDocument()
  expect(screen.getByLabelText('Agent id')).toBeDisabled()
  await userEvent.clear(screen.getByLabelText('Ingest URL'))
  await userEvent.clear(screen.getByLabelText('Name'))
  await userEvent.type(screen.getByLabelText('Name'), 'Node A')
  await userEvent.click(screen.getByLabelText('Expected to push'))
  await userEvent.click(screen.getByRole('button', { name: 'Save agent' }))
  await waitFor(() => expect(sent(f, 'PATCH /api/observe/agents/pve-a')).toBeDefined())
  expect(body(f, 'PATCH /api/observe/agents/pve-a')).toEqual({
    name: 'Node A', kind: 'node', site: 'home', expected: false, ingest_url: null,
  })
  expect(await screen.findByText('Saved Node A.')).toBeInTheDocument()
})

test('removing an agent asks first, then deletes it', async () => {
  const f = open([row(agent(), { live_count: 2 })], { 'DELETE /api/observe/agents/pve-a': res({ id: 'pve-a', removed: true, revoked_count: 2 }) })
  await userEvent.click(await screen.findByRole('button', { name: 'Remove Proxmox A' }))
  const confirm = screen.getByRole('alertdialog', { name: 'Remove Proxmox A?' })
  expect(confirm).toHaveTextContent('2 live tokens are revoked at once')
  expect(sent(f, 'DELETE /api/observe/agents/pve-a')).toBeUndefined()
  await userEvent.click(within(confirm).getByRole('button', { name: 'Confirm remove' }))
  await waitFor(() => expect(sent(f, 'DELETE /api/observe/agents/pve-a')).toBeDefined())
  expect(await screen.findByText('Removed Proxmox A.')).toBeInTheDocument()
})

test('the token list shows ids and dates only, and revoking asks for a second click', async () => {
  const f = open([row(agent())], {
    'GET /api/observe/agents/pve-a/tokens': res([
      { id: 1, created_at: '2026-12-01T10:00:00Z', revoked_at: '2026-12-02T10:00:00Z', live: false },
      { id: 2, created_at: '2026-12-03T10:00:00Z', revoked_at: null, live: true },
    ]),
    'DELETE /api/observe/agents/pve-a/tokens/2': res({ id: 2, revoked: true }),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Tokens of Proxmox A' }))
  const list = await screen.findByRole('list', { name: 'Tokens of Proxmox A' })
  const [old, live] = within(list).getAllByRole('listitem')
  expect(within(old).getByText('revoked')).toBeInTheDocument()
  expect(within(old).queryByRole('button')).not.toBeInTheDocument()
  expect(within(live).getByText('live')).toBeInTheDocument()
  expect(live).toHaveTextContent('created 2026-12-03 10:00 UTC')
  await userEvent.click(within(live).getByRole('button', { name: 'Revoke token 2 of Proxmox A' }))
  expect(sent(f, 'DELETE /api/observe/agents/pve-a/tokens/2')).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Confirm revoke token 2' }))
  await waitFor(() => expect(sent(f, 'DELETE /api/observe/agents/pve-a/tokens/2')).toBeDefined())
})

const MINT = 'POST /api/observe/agents/pve-a/tokens'
const SECRET = 'hull_push_TEST_value_0123456789'

test('minting shows the token once with a copy button and forgets it when the dialog closes', async () => {
  const writeText = vi.fn(async () => undefined)
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  const f = open([row(agent())], {
    [MINT]: res({ id: 3, agent_id: 'pve-a', created_at: '2026-12-17T10:00:00Z', value: SECRET }, 201, { 'Cache-Control': 'no-store' }),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Mint token for Proxmox A' }))
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getByRole('heading', { name: 'Mint a push token for Proxmox A' })).toBeInTheDocument()
  expect(within(dialog).queryByLabelText('New push token')).not.toBeInTheDocument()
  await userEvent.click(within(dialog).getByRole('button', { name: 'Mint token' }))

  const field = await within(dialog).findByLabelText('New push token')
  expect(field).toHaveValue(SECRET)
  expect(dialog).toHaveTextContent('This token is shown once')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Copy' }))
  expect(writeText).toHaveBeenCalledWith(SECRET)
  expect(await within(dialog).findByText('Copied.')).toBeInTheDocument()
  expect(sentCount(f, AGENTS)).toBeGreaterThan(1) // the page reloads its token counts, without the value

  await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(SECRET)
  expect(screen.queryByDisplayValue(SECRET)).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token for Proxmox A' })) // a reopened dialog starts empty
  expect(within(await screen.findByRole('dialog')).queryByLabelText('New push token')).not.toBeInTheDocument()
})

test('a sign-in that is not recent goes through the shared password confirmation, then the mint is retried', async () => {
  let calls = 0
  const requestReauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: () => {}, requestReauth })
  open([row(agent())], {
    [MINT]: (() => (++calls === 1
      ? res({ code: 'reauth_required', message: 'confirm your password' }, 403)
      : res({ id: 4, agent_id: 'pve-a', created_at: '2026-12-17T10:00:00Z', value: SECRET }, 201))) as never,
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Mint token for Proxmox A' }))
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Mint token' }))
  expect(await screen.findByLabelText('New push token')).toHaveValue(SECRET)
  expect(requestReauth).toHaveBeenCalledTimes(1)
  expect(calls).toBe(2)
})

test('a cancelled password confirmation shows no token', async () => {
  configureClient({ onUnauthorized: () => {}, requestReauth: async () => false })
  open([row(agent())], { [MINT]: res({ code: 'reauth_required', message: 'confirm your password' }, 403) })
  await userEvent.click(await screen.findByRole('button', { name: 'Mint token for Proxmox A' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Mint token' }))
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Re-authentication was cancelled')
  expect(within(dialog).queryByLabelText('New push token')).not.toBeInTheDocument()
})

test('a refused mint (too many live tokens) shows the API text', async () => {
  open([row(agent())], { [MINT]: res({ code: 'conflict', message: 'this agent already holds 3 live tokens; revoke one first' }, 409) })
  await userEvent.click(await screen.findByRole('button', { name: 'Mint token for Proxmox A' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Mint token' }))
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('already holds 3 live tokens')
})

test('a host that is not a hub cannot add agents, and says how', async () => {
  open([], {}, 'off')
  expect(await screen.findByText(/Only a hub registers agents or mints push tokens/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Add agent' })).not.toBeInTheDocument()
  expect(screen.queryByText('No agents yet')).not.toBeInTheDocument()
})

test('leftover agents on a host that is no longer a hub can still be listed and removed', async () => {
  open([row(agent())], {}, 'off')
  expect(await screen.findByRole('list', { name: 'Observe agents' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Remove Proxmox A' })).toBeEnabled()
})

test('a spoke names its hub, saves the role, and sees whether its push token is stored', async () => {
  const f = open([], { 'PUT /api/settings/federation': res({ values: {}, read_only: [] }) }, 'spoke', { hub_url: 'https://hub.example.com' })
  await screen.findByRole('heading', { level: 2, name: 'Role' })
  expect(await screen.findByLabelText('Hub URL')).toHaveValue('https://hub.example.com')
  expect(await screen.findByText('no push token')).toBeInTheDocument()
  expect(screen.getByText(/observe-push-token/)).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Hub URL'))
  await userEvent.click(screen.getByRole('button', { name: 'Save role' }))
  expect(await screen.findByText('A spoke needs a base URL.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
  await userEvent.type(screen.getByLabelText('Hub URL'), 'https://hub2.example.com')
  await userEvent.click(screen.getByLabelText('Push logs as well as metrics'))
  await userEvent.click(screen.getByRole('button', { name: 'Save role' }))
  await waitFor(() => expect(body(f, 'PUT /api/settings/federation')).toEqual({
    role: 'spoke', hub_url: 'https://hub2.example.com', push_logs: false,
  }))
})

test('a spoke with its token stored says so', async () => {
  stubFetch({
    'GET /api/settings/observe': settings(), 'GET /api/settings/federation': federation('spoke', { hub_url: 'https://hub.example.com' }),
    'GET /api/observe/push': pushOf('spoke', { hub_url: 'https://hub.example.com', token_present: true }), [AGENTS]: res([]),
  })
  renderAt(<Observe />, '/settings/observe')
  expect(await screen.findByText('push token stored')).toBeInTheDocument()
  expect(screen.queryByText('no push token')).not.toBeInTheDocument()
})

test('changing the role to hub sends only the role', async () => {
  const f = open([], { 'PUT /api/settings/federation': res({}) }, 'off')
  await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Role' }), 'hub')
  await userEvent.click(screen.getByRole('button', { name: 'Save role' }))
  await waitFor(() => expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'hub' }))
})

test('retention empty keeps the role default, a value is saved, a bad one is refused', async () => {
  const f = open([], { 'PUT /api/settings/observe': res({}) })
  await screen.findByRole('heading', { level: 2, name: 'Retention' })
  const metrics = screen.getByLabelText('Keep metrics (days)')
  expect(metrics).toHaveAttribute('placeholder', '90')
  expect(screen.getByLabelText('Keep logs (days)')).toHaveAttribute('placeholder', '30')
  await userEvent.click(screen.getByRole('button', { name: 'Save retention' }))
  await waitFor(() => expect(body(f, 'PUT /api/settings/observe')).toEqual({ retention_metrics_days: null, retention_logs_days: null }))

  await userEvent.type(metrics, '0')
  await userEvent.click(screen.getByRole('button', { name: 'Save retention' }))
  expect(await screen.findByText('A whole number of days, 1 to 3650.')).toBeInTheDocument()
  await userEvent.clear(metrics)
  await userEvent.type(metrics, '45')
  await userEvent.type(screen.getByLabelText('Keep logs (days)'), '7')
  await userEvent.click(screen.getByRole('button', { name: 'Save retention' }))
  await waitFor(() => expect(lastBody(f, 'PUT /api/settings/observe')).toEqual({ retention_metrics_days: 45, retention_logs_days: 7 }))
})

test('a host that is not a hub shows its own retention defaults', async () => {
  open([], {}, 'off')
  expect(await screen.findByLabelText('Keep metrics (days)')).toHaveAttribute('placeholder', '15')
  expect(screen.getByLabelText('Keep logs (days)')).toHaveAttribute('placeholder', '14')
})

test('Sync now queues a sync and links its job', async () => {
  open([], { 'POST /api/observe/sync': res({ queued: true, job_id: 9 }, 202) })
  await userEvent.click(await screen.findByRole('button', { name: 'Sync now' }))
  expect(await screen.findByRole('link', { name: 'job 9' })).toHaveAttribute('href', '/jobs/9')
})

test('a read-only agent list disables its edit controls and shows the reason', async () => {
  stubFetch({
    'GET /api/settings/observe': settings({}, ['agents']), 'GET /api/settings/federation': federation(),
    'GET /api/observe/push': pushOf(), [AGENTS]: res([row(agent())]),
  })
  renderAt(<Observe />, '/settings/observe')
  expect(await screen.findByText('locked by the operator')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Edit Proxmox A' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Remove Proxmox A' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Mint token for Proxmox A' })).toBeEnabled()
})
