import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { clearMintCutOff, markMintCutOff, mintsCutOff } from '../../components/observe/mintGuard'
import { FLEET_POLL_MS } from '../../lib/observe'
import { SETTINGS_INDEX } from '../../settings-index'
import { held, res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderInDataRouter } from '../../test/dataRouter'
import { renderAt } from '../../test/render'
import { Observe } from './Observe'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { for (const id of mintsCutOff()) clearMintCutOff(id); vi.unstubAllGlobals(); configureClient({ onUnauthorized: () => {}, requestReauth: async () => false }) })

type T = Record<string, unknown>
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString()

const agent = (over: T = {}): T => ({
  id: 'pve-a', name: 'Proxmox A', kind: 'node', site: 'home', ingest_url: null, expected: true, scrape: [], probes: [], ...over,
})
const row = (a: T, over: T = {}): T => ({
  agent: a, live_count: 1, first_push_at: ago(600), last_push_at: ago(20), last_error: null,
  status: 'ok', healthy: true, facts: null, ...over,
})
// The agent list has its own routes, so the server reports it as own-route, not as read-only.
const OWN_AGENTS = 'Use Observe → Agents (or `hull observe agent`); removing an agent revokes its tokens.'
const settings = (over: T = {}, readOnly: string[] = []) => res({
  values: { agents: [], agent_silent_s: 180, ingest_hosts: [], retention_metrics_days: null, retention_logs_days: null, ...over },
  read_only: readOnly, read_only_reasons: Object.fromEntries(readOnly.map((k) => [k, 'locked by the operator'])),
  own_route: { agents: OWN_AGENTS },
})
const federation = (role = 'hub', over: T = {}) => res({
  values: { role, hub_url: null, push_logs: true, ...over }, read_only: [], read_only_reasons: {}, own_route: {},
})
const pushOf = (role = 'hub', over: T = {}) =>
  res({ role, hub_url: null, push_logs: true, token_present: false, receiver_ready: true, ...over })
const NOT_READY = 'Agents can be registered now; push tokens become available when the push receiver ships.'
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)
/** The body of the latest request with this key, for a form that saves more than once. */
const lastBody = (f: ReturnType<typeof stubFetch>, key: string) => {
  const [method, path] = key.split(' ')
  const calls = f.mock.calls.filter((c) => c[0] === path && (c[1]?.method ?? 'GET') === method)
  return JSON.parse(calls.at(-1)?.[1]?.body as string)
}

const stub = (rows: T[], extra: Record<string, ReturnType<typeof res>> = {}, role = 'hub', fed: T = {}) =>
  stubFetch({
    'GET /api/settings/observe': settings(),
    'GET /api/settings/federation': federation(role, fed),
    'GET /api/observe/push': pushOf(role, fed.hub_url ? { hub_url: fed.hub_url } : {}),
    'GET /api/observe/agents': res(rows),
    'GET /api/observe/legacy': res({ names: [] }),
    ...extra,
  })
const open = (...a: Parameters<typeof stub>) => {
  const f = stub(...a)
  renderAt(<Observe />, '/settings/observe')
  return f
}
const AGENTS = 'GET /api/observe/agents'
/** Opens the add dialog from the Agents panel; the page button and the dialog's own have the same name. */
const addDialog = async () => {
  await userEvent.click(await screen.findByRole('button', { name: 'Add agent' }))
  return screen.findByRole('dialog', { name: 'Add an agent' })
}
const save = () => userEvent.click(screen.getByRole('button', { name: 'Save' }))

test('a hub with no agents says so and offers the add dialog', async () => {
  open([])
  expect(await screen.findByText('No agents yet')).toBeInTheDocument()
  const dialog = await addDialog()
  expect(within(dialog).getByRole('heading', { level: 2, name: 'Add an agent' })).toBeInTheDocument()
  expect(within(dialog).getByRole('button', { name: 'Add agent' })).toBeInTheDocument()
})

test('each agent shows its kind, site, live tokens and last push, and silence is never healthy', async () => {
  open([
    row(agent()),
    row(agent({ id: 'never', name: 'Never', kind: 'site' }), { last_push_at: null, first_push_at: null, status: 'waiting', healthy: false }),
    row(agent({ id: 'quiet', name: 'Quiet' }), { last_push_at: ago(7200), live_count: 2, status: 'stale', healthy: false }),
    row(agent({ id: 'bare', name: 'Bare' }), { last_push_at: null, live_count: 0, status: 'no-token', healthy: false }),
    row(agent({ id: 'off', name: 'Off', expected: false }), { last_push_at: ago(5), status: 'disabled', healthy: false }),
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
  expect(within(items[3]).getByText('no live token')).toBeInTheDocument()
  expect(within(items[3]).getByText('0 live tokens')).toBeInTheDocument()
  expect(within(items[4]).getByText('disabled')).toBeInTheDocument() // a recent push does not make it pushing
  expect(within(items[4]).queryByText('pushing')).not.toBeInTheDocument()
  expect(within(items[0]).getByText('healthy')).toBeInTheDocument()
  for (const i of [1, 2, 3, 4]) {
    expect(within(items[i]).getByText('no health to report while it is not pushing')).toBeInTheDocument()
    expect(within(items[i]).queryByText('not healthy')).not.toBeInTheDocument()
  }
  expect(screen.getAllByText('pushing')).toHaveLength(1)
})

test('adding an agent validates, posts the agent and reloads the list', async () => {
  const f = open([], { 'POST /api/observe/agents': res(row(agent()), 201) })
  await screen.findByText('No agents yet')
  const dialog = await addDialog()
  await userEvent.click(within(dialog).getByRole('button', { name: 'Add agent' }))
  expect(await screen.findAllByText('Use 1-32 lowercase letters, digits or interior hyphens.')).toHaveLength(2) // id and site
  expect(screen.getByText('An agent needs a name.')).toBeInTheDocument()
  expect(sent(f, 'POST /api/observe/agents')).toBeUndefined()

  await userEvent.type(screen.getByLabelText('Agent id'), 'PVE-A')
  await userEvent.type(screen.getByLabelText('Name'), 'Proxmox A')
  await userEvent.selectOptions(screen.getByLabelText('Kind'), 'site')
  await userEvent.type(screen.getByLabelText('Ingest URL'), 'https://hub.example.com')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Add agent' }))
  await waitFor(() => expect(sent(f, 'POST /api/observe/agents')).toBeDefined())
  expect(body(f, 'POST /api/observe/agents')).toEqual({
    id: 'pve-a', name: 'Proxmox A', kind: 'site', site: 'pve-a', expected: true, ingest_url: 'https://hub.example.com',
  })
  expect(await screen.findByText('Added Proxmox A.')).toBeInTheDocument()
  expect(sentCount(f, AGENTS)).toBeGreaterThan(1)
})

test('a taken id is refused before anything is sent', async () => {
  const f = open([row(agent())])
  const dialog = await addDialog()
  await userEvent.type(screen.getByLabelText('Agent id'), 'pve-a')
  await userEvent.type(screen.getByLabelText('Name'), 'Again')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Add agent' }))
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
  const confirm = screen.getByRole('dialog', { name: 'Remove Proxmox A?' })
  expect(confirm).toHaveTextContent('2 live tokens are revoked at once')
  expect(sent(f, 'DELETE /api/observe/agents/pve-a')).toBeUndefined()
  await userEvent.click(within(confirm).getByRole('button', { name: 'Confirm remove' }))
  await waitFor(() => expect(sent(f, 'DELETE /api/observe/agents/pve-a')).toBeDefined())
  expect(await screen.findByText('Removed Proxmox A.')).toBeInTheDocument()
})

test('Mint another is held back, and says why, until the push receiver ships', async () => {
  markMintCutOff('pve-a')
  open([row(agent())], { 'GET /api/observe/push': pushOf('hub', { receiver_ready: false }) })
  const again = await screen.findByRole('button', { name: 'Mint another token for Proxmox A' })
  expect(again).toBeDisabled()
  expect(again).toHaveAccessibleDescription(/push tokens become available when the push receiver ships/i)
})

test('the page notice region is mounted before it speaks, and only its text changes', async () => {
  open([row(agent())], { 'DELETE /api/observe/agents/pve-a': res({ id: 'pve-a', removed: true, revoked_count: 1 }) })
  await screen.findByText('Proxmox A')
  const notice = screen.getAllByRole('status')[0]
  expect(notice).toBeEmptyDOMElement()
  await userEvent.click(screen.getByRole('button', { name: 'Remove Proxmox A' }))
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm remove' }))
  expect(await screen.findByText('Removed Proxmox A.')).toBe(notice)
})

test('removing an agent drops the record of its cut-off mint', async () => {
  markMintCutOff('pve-a')
  open([row(agent())], { 'DELETE /api/observe/agents/pve-a': res({ id: 'pve-a', removed: true, revoked_count: 1 }) })
  expect(await screen.findByText(/while it was being minted, or before you had copied it/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Remove Proxmox A' }))
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm remove' }))
  expect(await screen.findByText('Removed Proxmox A.')).toBeInTheDocument()
  expect(mintsCutOff()).toEqual([])
  expect(screen.queryByText(/while it was being minted, or before you had copied it/)).not.toBeInTheDocument()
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
  expect(await within(dialog).findByText(/already holds 3 live tokens/)).toBeInTheDocument()
})

test('before the push receiver ships: a calm notice, Mint token disabled, and no token guidance anywhere', async () => {
  const f = open([row(agent({ id: 'bare', name: 'Bare' }), { last_push_at: null, live_count: 0 })], {
    'GET /api/observe/push': pushOf('hub', { receiver_ready: false }),
  })
  expect(await screen.findByText(NOT_READY)).toBeInTheDocument()
  const mint = screen.getByRole('button', { name: 'Mint token for Bare' })
  expect(mint).toBeDisabled()
  expect(mint).toHaveAttribute('title', 'Push tokens become available when the push receiver ships.')
  expect(mint).toHaveAccessibleDescription(NOT_READY)
  expect(screen.queryByText(/A token is shown once/)).not.toBeInTheDocument()
  await userEvent.click(mint)
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(sentCount(f, MINT)).toBe(0)
  // adding, editing and removing an agent use their own routes and stay available
  expect(screen.getByRole('button', { name: 'Add agent' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Edit Bare' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Remove Bare' })).toBeEnabled()
  await addDialog()
  expect(screen.getByText(/A new agent has no token yet/)).toBeInTheDocument()
})

test('the notice does not show once the receiver is ready', async () => {
  open([row(agent())])
  await screen.findByRole('button', { name: 'Mint token for Proxmox A' })
  expect(screen.queryByText(NOT_READY)).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Mint token for Proxmox A' })).toBeEnabled()
  await addDialog()
  expect(screen.getByLabelText('Name')).toBeEnabled()
})

test('a spoke is not told to store a token before the receiver ships', async () => {
  open([], { 'GET /api/observe/push': pushOf('spoke', { hub_url: 'https://hub.example.com', receiver_ready: false }) },
    'spoke', { hub_url: 'https://hub.example.com' })
  expect(await screen.findByText('no push token')).toBeInTheDocument()
  expect(screen.getByText(/push tokens become available when the push receiver ships, so there is no token to store/)).toBeInTheDocument()
  expect(screen.queryByText(/hull federation push-token set/)).not.toBeInTheDocument()
})

test('Disable keeps an agent listed but not expected, and Enable expects it again', async () => {
  const f = open([row(agent()), row(agent({ id: 'off', name: 'Off', expected: false }), { status: 'disabled', healthy: false })], {
    'PATCH /api/observe/agents/pve-a': res({}), 'PATCH /api/observe/agents/off': res({}),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Disable Proxmox A' }))
  await waitFor(() => expect(body(f, 'PATCH /api/observe/agents/pve-a')).toEqual({ expected: false, auto_expect: false }))
  await userEvent.click(screen.getByRole('button', { name: 'Enable Off' }))
  await waitFor(() => expect(body(f, 'PATCH /api/observe/agents/off')).toEqual({ expected: true, auto_expect: false }))
})

test('an agent waiting for its first push is named apart, and Disable keeps it quiet after that push too', async () => {
  const f = open([row(agent({ expected: false, auto_expect: true }), { status: 'pending', healthy: false, last_push_at: null })], {
    'PATCH /api/observe/agents/pve-a': res({}),
  })
  expect(await screen.findByText('waiting for first push')).toBeInTheDocument()
  expect(screen.queryByText('disabled')).not.toBeInTheDocument()
  const disable = screen.getByRole('button', { name: 'Disable Proxmox A' })
  expect(disable).toHaveAttribute('title', 'Keep it listed but never alert on it, even after its first push')
  await userEvent.click(disable)
  await waitFor(() => expect(body(f, 'PATCH /api/observe/agents/pve-a')).toEqual({ expected: false, auto_expect: false }))
})

test('Config shows the install commands and each file with a copy button, and holds no token', async () => {
  const writeText = vi.fn(async () => undefined)
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  open([row(agent())], {
    'GET /api/observe/agents/pve-a/config': res({
      agent_id: 'pve-a', kind: 'node', ingest_url: 'https://hub.example.com',
      config: 'prometheus.remote_write "hub" {}',
      files: [
        { name: 'config.alloy', mode: '0644', content: 'authorization = sys.env("HULL_INGEST_TOKEN")' },
        { name: 'hull.env', mode: '0600', content: 'HULL_INGEST_TOKEN=' },
      ],
    }),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Config of Proxmox A' }))
  expect(await screen.findByText('hull observe agent token mint pve-a')).toBeInTheDocument()
  expect(screen.getByText('hull observe agent bundle pve-a --out ./pve-a-agent')).toBeInTheDocument()
  expect(screen.getByText('https://hub.example.com')).toBeInTheDocument()
  expect(screen.getByLabelText('config.alloy contents')).toHaveTextContent('sys.env("HULL_INGEST_TOKEN")')
  expect(screen.getByText('File mode 0644')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Copy config.alloy' }))
  expect(writeText).toHaveBeenCalledWith('authorization = sys.env("HULL_INGEST_TOKEN")')
  await userEvent.click(screen.getByRole('button', { name: 'Copy command: hull observe agent token mint pve-a' }))
  expect(writeText).toHaveBeenLastCalledWith('hull observe agent token mint pve-a')
  await userEvent.click(screen.getByRole('tab', { name: 'hull.env' }))
  expect(screen.getByLabelText('hull.env contents')).toHaveTextContent('HULL_INGEST_TOKEN=')
  expect(screen.getByText('File mode 0600')).toBeInTheDocument()
})

test('the open config is read again after the agent changes, so it never shows the old settings', async () => {
  const f = open([row(agent())], {
    'GET /api/observe/agents/pve-a/config': res({
      agent_id: 'pve-a', kind: 'node', ingest_url: 'https://hub.example.com', config: '',
      files: [{ name: 'config.alloy', mode: '0644', content: 'a' }],
    }),
    'PATCH /api/observe/agents/pve-a': res(agent({ expected: false })),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Config of Proxmox A' }))
  await screen.findByLabelText('config.alloy contents')
  expect(sentCount(f, 'GET /api/observe/agents/pve-a/config')).toBe(1)
  await userEvent.click(screen.getByRole('button', { name: 'Disable Proxmox A' }))
  await waitFor(() => expect(sentCount(f, 'GET /api/observe/agents/pve-a/config')).toBe(2))
  expect(await screen.findByLabelText('config.alloy contents')).toBeInTheDocument()
})

test('a config the hub cannot render says why, in the server\u2019s words', async () => {
  open([row(agent())], { 'GET /api/observe/agents/pve-a/config': res({ code: 'conflict', message: 'this hub has no URL an agent can push to' }, 409) })
  await userEvent.click(await screen.findByRole('button', { name: 'Config of Proxmox A' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('this hub has no URL an agent can push to')
})

test('a host that is not a hub offers no Config for a leftover agent', async () => {
  open([row(agent())], {}, 'off')
  expect(await screen.findByRole('button', { name: 'Remove Proxmox A' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Config of Proxmox A' })).not.toBeInTheDocument()
})

test('leaving the page mid-mint is remembered by agent id only, and the next visit offers to mint again', async () => {
  let release: (v: ReturnType<typeof res>) => void = () => {}
  const held = new Promise<ReturnType<typeof res>>((r) => { release = r })
  const answer = res({ id: 9, agent_id: 'pve-a', created_at: '2026-12-17T10:00:00Z', value: SECRET }, 201)
  const read = vi.spyOn(answer, 'json') // the client reads the body only once the request has been answered
  const f = open([row(agent())], { [MINT]: (() => held) as never })
  const first = await screen.findByRole('button', { name: 'Mint token for Proxmox A' })
  await userEvent.click(first)
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Mint token' }))
  await waitFor(() => expect(sentCount(f, MINT)).toBe(1))
  expect(mintsCutOff()).toEqual([])
  cleanup() // the route changes away: the dialog unmounts with the request in flight
  expect(mintsCutOff()).toEqual(['pve-a'])
  release(answer)
  await waitFor(() => expect(read).toHaveBeenCalled())
  await act(async () => { await read.mock.results[0].value; await new Promise((r) => setTimeout(r, 0)) })
  expect(mintsCutOff()).toEqual(['pve-a']) // the late answer changes nothing: the cut-off is still on record
  expect(document.body).not.toHaveTextContent(SECRET)

  open([row(agent())]) // coming back
  expect(await screen.findByText(/while it was being minted, or before you had copied it/)).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(SECRET)
  await userEvent.click(screen.getByRole('button', { name: 'Dismiss the notice for Proxmox A' }))
  expect(screen.queryByText(/while it was being minted, or before you had copied it/)).not.toBeInTheDocument()
  expect(mintsCutOff()).toEqual([])
})

test('the agent list is read again every 30 s, so a status does not go stale on screen', async () => {
  const spy = vi.spyOn(window, 'setInterval')
  let calls = 0
  const f = open([], {
    [AGENTS]: (() => (++calls === 1 ? res([row(agent())]) : res([row(agent(), { status: 'stale', healthy: false })]))) as never,
  })
  expect(await screen.findByText('pushing')).toBeInTheDocument()
  await waitFor(() => expect(spy.mock.calls.some((c) => c[1] === FLEET_POLL_MS)).toBe(true))
  act(() => { for (const c of spy.mock.calls.filter((x) => x[1] === FLEET_POLL_MS)) (c[0] as () => void)() })
  await waitFor(() => expect(sentCount(f, AGENTS)).toBe(2))
  expect(await screen.findByText('silent')).toBeInTheDocument()
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
})

test('closing the dialog yourself is not a cut-off, and a token still unseen asks before the tab closes', async () => {
  open([row(agent())], {
    [MINT]: res({ id: 3, agent_id: 'pve-a', created_at: '2026-12-17T10:00:00Z', value: SECRET }, 201, { 'Cache-Control': 'no-store' }),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Mint token for Proxmox A' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Mint token' }))
  await within(dialog).findByLabelText('New push token')
  const unload = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(unload)
  expect(unload.defaultPrevented).toBe(true) // the only copy is on screen
  await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
  expect(mintsCutOff()).toEqual([])
  const after = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(after)
  expect(after.defaultPrevented).toBe(false)
})

test('a hub URL that the browser would repair but the server refuses is stopped before anything is sent', async () => {
  const f = open([], { 'PUT /api/settings/federation': res({}) }, 'spoke', { hub_url: 'https://hub.example.com' })
  const url = await screen.findByLabelText('Hub URL')
  for (const bad of ['https:\\\\hub.example.com', 'https:/hub.example.com', 'https://hub .example.com', 'hub.example.com']) {
    await userEvent.clear(url)
    await userEvent.type(url, bad)
    await save()
    expect(await screen.findByText(/Remove the spaces and backslashes|Start with https:\/\//)).toBeInTheDocument()
  }
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
})

test('when the agent list cannot be refreshed, the last list stays but its status reads unknown', async () => {
  let calls = 0
  open([], {
    [AGENTS]: (() => (++calls === 1 ? res([row(agent())]) : res({ code: 'internal', message: 'boom' }, 500))) as never,
    'DELETE /api/observe/agents/pve-a': res({ id: 'pve-a', removed: true, revoked_count: 1 }),
  })
  expect(await screen.findByText('pushing')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Remove Proxmox A' })) // the list is read again after it
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm remove' }))
  expect(await screen.findByText('status unknown')).toBeInTheDocument()
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent(/boom.*last one received/)
})

test('a disabled agent keeps its neutral look when the list cannot be refreshed, and the others read unknown', async () => {
  let calls = 0
  const off = row(agent({ id: 'off', name: 'Off', expected: false }), { status: 'disabled', healthy: false, live_count: 1 })
  open([], {
    [AGENTS]: (() => (++calls === 1 ? res([row(agent()), off]) : res({ code: 'internal', message: 'boom' }, 500))) as never,
    'DELETE /api/observe/agents/off': res({ id: 'off', removed: true, revoked_count: 1 }),
  })
  expect(await screen.findByText('pushing')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Remove Off' })) // the list is read again after it, and fails
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm remove' }))
  expect(await screen.findByText('status unknown')).toBeInTheDocument()
  const items = within(screen.getByRole('list', { name: 'Observe agents' })).getAllByRole('listitem')
  expect(within(items[0]).getByText('status unknown')).toBeInTheDocument()
  expect(within(items[1]).getByText('disabled')).toBeInTheDocument()
  expect(within(items[1]).queryByText('status unknown')).not.toBeInTheDocument()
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
  expect(screen.getByText('hull federation push-token set')).toBeInTheDocument()
  await userEvent.clear(screen.getByLabelText('Hub URL'))
  await save()
  expect(await screen.findByText('A spoke needs a base URL.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
  await userEvent.type(screen.getByLabelText('Hub URL'), 'https://hub2.example.com')
  await userEvent.click(screen.getByLabelText('Push logs as well as metrics'))
  await save()
  await waitFor(() => expect(body(f, 'PUT /api/settings/federation')).toEqual({
    role: 'spoke', hub_url: 'https://hub2.example.com', push_logs: false,
  }))
})

test('a spoke with its token stored says so', async () => {
  stubFetch({
    'GET /api/settings/observe': settings(), 'GET /api/settings/federation': federation('spoke', { hub_url: 'https://hub.example.com' }),
    'GET /api/observe/push': pushOf('spoke', { hub_url: 'https://hub.example.com', token_present: true }), [AGENTS]: res([]),
    'GET /api/observe/legacy': res({ names: [] }),
  })
  renderAt(<Observe />, '/settings/observe')
  expect(await screen.findByText('push token stored')).toBeInTheDocument()
  expect(screen.queryByText('no push token')).not.toBeInTheDocument()
})

test('changing the role to hub sends only the role', async () => {
  const f = open([], { 'PUT /api/settings/federation': res({}) }, 'off')
  await userEvent.click(await screen.findByRole('radio', { name: 'Hub' }))
  await save()
  await waitFor(() => expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'hub' }))
})

test('retention empty keeps the role default, a value is saved, a bad one is refused', async () => {
  const f = open([], { 'PUT /api/settings/observe': res({}) })
  await screen.findByRole('heading', { level: 2, name: 'Retention' })
  const metrics = screen.getByLabelText('Keep metrics (days)')
  expect(metrics).toHaveAttribute('placeholder', '90')
  expect(screen.getByLabelText('Keep logs (days)')).toHaveAttribute('placeholder', '30')
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument() // nothing to save yet

  await userEvent.type(metrics, '0')
  await save()
  expect(await screen.findByText('A whole number of days, 1 to 3650.')).toBeInTheDocument()
  await userEvent.clear(metrics)
  await userEvent.type(metrics, '45')
  await userEvent.type(screen.getByLabelText('Keep logs (days)'), '7')
  await save()
  await waitFor(() => expect(lastBody(f, 'PUT /api/settings/observe')).toEqual({ retention_metrics_days: 45, retention_logs_days: 7 }))
})

test('emptying a stored retention sends null, and leaves the other one out', async () => {
  const f = open([], { 'GET /api/settings/observe': settings({ retention_metrics_days: 45, retention_logs_days: 7 }), 'PUT /api/settings/observe': res({}) })
  await userEvent.clear(await screen.findByLabelText('Keep metrics (days)'))
  await save()
  await waitFor(() => expect(body(f, 'PUT /api/settings/observe')).toEqual({ retention_metrics_days: null }))
})

test('a hub sets its ingest host names and its silent time; bad ones are refused', async () => {
  const f = open([], { 'GET /api/settings/observe': settings({ ingest_hosts: ['ingest.example.com'] }), 'PUT /api/settings/observe': res({}) })
  const hosts = await screen.findByLabelText('Ingest host names')
  expect(hosts).toHaveValue('ingest.example.com')
  const silent = screen.getByLabelText('Silent after')
  await userEvent.clear(silent)
  await userEvent.type(silent, '30')
  await userEvent.clear(hosts)
  await userEvent.type(hosts, 'https://a.example.com')
  expect(screen.getByText(/can no longer push/)).toBeInTheDocument()
  await save()
  expect(await screen.findByText('A whole number of seconds, 60 to 86400.')).toBeInTheDocument()
  expect(screen.getByText(/https:\/\/a\.example\.com is not a host name/)).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/observe')).toBeUndefined()
  await userEvent.clear(silent)
  await userEvent.type(silent, '300')
  await userEvent.clear(hosts)
  await userEvent.type(hosts, 'A.example.com, b.example.com')
  await save()
  await waitFor(() => expect(body(f, 'PUT /api/settings/observe')).toEqual({ agent_silent_s: 300, ingest_hosts: ['a.example.com', 'b.example.com'] }))
})

test('fields show only for the role that uses them', async () => {
  open([], {}, 'off')
  const spoke = await screen.findByRole('radio', { name: 'Spoke' })
  expect(screen.queryByLabelText('Hub URL')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Ingest host names')).not.toBeInTheDocument()
  await userEvent.click(spoke)
  expect(screen.getByLabelText('Hub URL')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  expect(screen.queryByLabelText('Hub URL')).not.toBeInTheDocument()
  expect(screen.getByLabelText('Silent after')).toBeInTheDocument()
})

test('a locked role and a locked retention are text with the reason, and are never sent', async () => {
  const f = open([], {
    'GET /api/settings/observe': settings({ retention_metrics_days: 45 }, ['retention_metrics_days']),
    'GET /api/settings/federation': res({
      values: { role: 'hub', hub_url: null, push_logs: true }, read_only: ['role'], read_only_reasons: { role: 'set in the environment' }, own_route: {},
    }),
    'PUT /api/settings/observe': res({}),
  })
  expect(await screen.findByText('set in the environment')).toBeInTheDocument()
  expect(screen.queryByRole('radio')).not.toBeInTheDocument()
  expect(screen.queryByRole('textbox', { name: 'Keep metrics (days)' })).not.toBeInTheDocument()
  expect(screen.getByText('locked by the operator')).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Keep logs (days)'), '7')
  await save()
  await waitFor(() => expect(body(f, 'PUT /api/settings/observe')).toEqual({ retention_logs_days: 7 }))
  expect(sent(f, 'PUT /api/settings/federation')).toBeUndefined()
})

test('when the role is saved and the retention is refused, the page says so and keeps the retention unsaved', async () => {
  const f = open([], {
    'PUT /api/settings/federation': res({}), 'PUT /api/settings/observe': res({ code: 'internal', message: 'disk full' }, 500),
  }, 'off')
  await userEvent.click(await screen.findByRole('radio', { name: 'Hub' }))
  await userEvent.type(screen.getByLabelText('Keep logs (days)'), '7')
  await save()
  expect((await screen.findAllByText(/disk full/)).length).toBeGreaterThan(0)
  expect(sentCount(f, 'PUT /api/settings/federation')).toBe(1)
  expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
  expect(screen.getByLabelText('Keep logs (days)')).toHaveValue('7')
  expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument()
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

test('the agent list is managed on this page: own-route is not read-only, so Add, Edit and Remove stay enabled', async () => {
  open([row(agent())])
  await screen.findByRole('list', { name: 'Observe agents' })
  expect(screen.queryByText(OWN_AGENTS)).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add agent' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Edit Proxmox A' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Remove Proxmox A' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Mint token for Proxmox A' })).toBeEnabled()
})

test('hub fields that were edited and then hidden by another role neither block the save nor go out', async () => {
  const f = open([], { 'PUT /api/settings/observe': res({}), 'PUT /api/settings/federation': res({}) })
  await userEvent.type(await screen.findByLabelText('Ingest host names'), 'https://a.example.com')
  await userEvent.clear(screen.getByLabelText('Silent after'))
  await userEvent.type(screen.getByLabelText('Keep logs (days)'), '7')
  await userEvent.click(screen.getByRole('radio', { name: 'Standalone' }))
  await save()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(body(f, 'PUT /api/settings/federation')).toEqual({ role: 'off' })
  expect(body(f, 'PUT /api/settings/observe')).toEqual({ retention_logs_days: 7 })
})

test('looking at another role and back keeps what was typed, and the save bar counts only what is on the page', async () => {
  const f = open([], { 'PUT /api/settings/observe': res({}) })
  const hosts = await screen.findByLabelText('Ingest host names')
  await userEvent.type(hosts, 'a.example.com')
  await userEvent.clear(screen.getByLabelText('Silent after'))
  await userEvent.type(screen.getByLabelText('Silent after'), '120')
  expect(screen.getByText('2 unsaved changes')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('radio', { name: 'Spoke' }))
  expect(screen.getByText('1 unsaved change')).toBeInTheDocument() // the role
  await userEvent.type(screen.getByLabelText('Hub URL'), 'https://hub.example.com')
  expect(screen.getByText('2 unsaved changes')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  expect(screen.getByLabelText('Ingest host names')).toHaveValue('a.example.com')
  expect(screen.getByLabelText('Silent after')).toHaveValue('120')
  expect(screen.getByText('2 unsaved changes')).toBeInTheDocument()
  await save()
  await waitFor(() => expect(body(f, 'PUT /api/settings/observe')).toEqual({ agent_silent_s: 120, ingest_hosts: ['a.example.com'] }))
})

test('saving under another role keeps a hidden edit as unsaved, and leaving the page asks about it', async () => {
  let role = 'hub'
  const f = stub([], {
    'GET /api/settings/federation': (() => federation(role)) as never,
    'PUT /api/settings/observe': res({}),
    'PUT /api/settings/federation': (() => { role = 'off'; return res({}) }) as never,
  })
  const { router } = renderInDataRouter(<Observe />, '/settings/observe')
  await userEvent.type(await screen.findByLabelText('Ingest host names'), 'a.example.com')
  await userEvent.click(screen.getByRole('radio', { name: 'Standalone' }))
  await userEvent.type(screen.getByLabelText('Keep logs (days)'), '7')
  await save()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  await waitFor(() => expect(sentCount(f, 'GET /api/settings/federation')).toBe(2))
  expect(body(f, 'PUT /api/settings/observe')).toEqual({ retention_logs_days: 7 })
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull() // nothing on the page is unsaved

  await act(() => router.navigate('/other'))
  const ask = await screen.findByRole('dialog', { name: 'Leave without saving?' })
  expect(ask).toHaveTextContent('You have 1 unsaved change on this page, 1 of them in fields that are hidden now.')
  await userEvent.click(within(ask).getByRole('button', { name: 'Stay here' }))

  await userEvent.click(screen.getByRole('radio', { name: 'Hub' }))
  expect(screen.getByLabelText('Ingest host names')).toHaveValue('a.example.com')
})

test.each([
  ['answers later', settings({ retention_logs_days: 7 })],
  ['fails', res({ code: 'internal', message: 'no answer' }, 500)],
])('a saved value does not revert on screen while the other reload is out, nor when it %s', async (_name, reply) => {
  const late = held(reply)
  let observe = 0, fed = 0
  const f = open([], {
    'GET /api/settings/observe': ((init: RequestInit) => (observe++ ? (late.route as (i: RequestInit) => unknown)(init) : settings())) as never,
    'GET /api/settings/federation': (() => federation(fed++ ? 'off' : 'hub')) as never,
    'PUT /api/settings/observe': res({}), 'PUT /api/settings/federation': res({}),
  })
  await userEvent.type(await screen.findByLabelText('Keep logs (days)'), '7')
  await userEvent.click(screen.getByRole('radio', { name: 'Standalone' }))
  await save()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  await waitFor(() => expect(sentCount(f, 'GET /api/settings/federation')).toBe(2))
  await waitFor(() => expect(sentCount(f, 'GET /api/settings/observe')).toBe(2))
  expect(screen.getByLabelText('Keep logs (days)')).toHaveValue('7')
  await late.answer()
  expect(screen.getByLabelText('Keep logs (days)')).toHaveValue('7')
  expect(screen.getByRole('radio', { name: 'Standalone' })).toBeChecked()
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
})

test.each(['off', 'spoke', 'hub'])('every search result for this page has its target there (role %s)', async (role) => {
  open([], {}, role)
  await screen.findByLabelText('Keep logs (days)')
  const hits = SETTINGS_INDEX.filter((e) => e.to.startsWith('/settings/observe#'))
  expect(hits.length).toBeGreaterThan(5)
  for (const e of hits) expect(document.getElementById(e.to.split('#')[1]), e.label).not.toBeNull()
})
