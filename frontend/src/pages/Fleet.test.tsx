import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { FLEET_POLL_MS } from '../lib/observe'
import { res, sentCount, stubFetch } from '../test/helpers'
import { renderAt } from '../test/render'
import { Fleet } from './Fleet'

afterEach(() => vi.unstubAllGlobals())

type Over = {
  id?: string; name?: string; kind?: string; expected?: boolean; autoExpect?: boolean | null; live?: number; last?: string | null; error?: string | null
  status?: string; healthy?: boolean; facts?: unknown
}
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString()
// The server settles status, health and facts; a row says what it says and the page shows it as it is.
const FACTS = { version: '1.10.1', apps_total: 12, apps_unhealthy: 0, updates_available: 3 }
const row = ({ id = 'node-b', name = 'Node B', kind = 'site', expected = true, autoExpect = null, live = 1, last = ago(30),
  error = null, status = 'ok', healthy = true, facts = FACTS }: Over = {}) => ({
  agent: { id, name, kind, site: id, ingest_url: null, expected, auto_expect: autoExpect, scrape: [], probes: [] },
  live_count: live, first_push_at: last, last_push_at: last, last_error: error, status, healthy, facts,
})
const settings = res({
  values: { agents: [], agent_silent_s: 180, ingest_hosts: [], retention_metrics_days: null, retention_logs_days: null },
  read_only: [], read_only_reasons: {}, own_route: {},
})

const push = (receiver_ready: boolean) =>
  res({ role: 'hub', hub_url: null, push_logs: true, token_present: false, receiver_ready })
const AGENTS = 'GET /api/observe/agents'

const open = (rows: unknown[], receiverReady = true) => {
  const f = stubFetch({ [AGENTS]: res(rows), 'GET /api/settings/observe': settings, 'GET /api/observe/push': push(receiverReady) })
  renderAt(<Fleet />, '/fleet')
  return f
}

test('a site that pushed recently reads pushing with its last push', async () => {
  open([row()])
  expect(await screen.findByText('Node B')).toBeInTheDocument()
  expect(screen.getByText('pushing')).toBeInTheDocument()
  expect(screen.getByText('node-b · agent node-b')).toBeInTheDocument()
})

test('each server status reads as its own chip, and only ok reads pushing', async () => {
  open([
    row({ id: 'never', name: 'Never', last: null, status: 'waiting', healthy: false, facts: null }),
    row({ id: 'bare', name: 'Bare', last: null, live: 0, status: 'no-token', healthy: false, facts: null }),
    row({ id: 'quiet', name: 'Quiet', last: ago(3600), status: 'stale', healthy: false, facts: null }),
    row({ id: 'off', name: 'Off', expected: false, status: 'disabled', healthy: false, facts: null }),
    row({ id: 'new', name: 'New', expected: false, autoExpect: true, last: null, status: 'pending', healthy: false, facts: null }),
  ])
  await screen.findByText('Never')
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
  const cells = (name: string) => within(screen.getByText(name).closest('tr')!)
  expect(cells('Never').getByText('never pushed')).toBeInTheDocument()
  expect(cells('Bare').getByText('no live token')).toBeInTheDocument()
  expect(cells('Quiet').getByText('silent')).toBeInTheDocument()
  expect(cells('Off').getByText('disabled')).toBeInTheDocument()
  expect(cells('Off').getByText('Disabled: listed, never alerted on.')).toBeInTheDocument()
  expect(cells('New').getByText('waiting for first push')).toBeInTheDocument()
  expect(cells('New').getByText('Alerting on it turns on at its first push.')).toBeInTheDocument()
  // not pushing: no health to report, a dash that a screen reader hears as why
  for (const name of ['Never', 'Bare', 'Quiet', 'Off', 'New']) {
    expect(cells(name).getByText('no health to report while it is not pushing')).toBeInTheDocument()
    expect(cells(name).queryByText('not healthy')).not.toBeInTheDocument()
  }
})

test('a disabled or token-less site is not pushing however recent its last push', async () => {
  open([
    row({ id: 'off', name: 'Off', expected: false, last: ago(5), status: 'disabled', healthy: false }),
    row({ id: 'bare', name: 'Bare', live: 0, last: ago(5), status: 'no-token', healthy: false }),
  ])
  await screen.findByText('Off')
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
  expect(screen.queryByText('healthy')).not.toBeInTheDocument()
})

test('a rejected push is shown beside the status the server gave, not instead of it', async () => {
  open([row({ last: ago(10), error: 'token revoked', status: 'no-token', healthy: false, live: 0 })])
  expect(await screen.findByText('Last rejection: token revoked')).toBeInTheDocument()
  expect(screen.getByText('no live token')).toBeInTheDocument()
})

test('the facts columns show the site version, apps, unhealthy apps and updates', async () => {
  open([row()])
  const tr = (await screen.findByText('Node B')).closest('tr')!
  expect(screen.getAllByRole('columnheader').map((h) => h.textContent))
    .toEqual(['Site', 'Status', 'Health', 'Last push', 'Version', 'Apps', 'Unhealthy', 'Updates', 'Live tokens'])
  expect(within(tr).getAllByRole('cell').slice(4, 8).map((c) => c.textContent)).toEqual(['1.10.1', '12', '0', '3'])
  expect(within(tr).getByText('healthy')).toBeInTheDocument()
})

test('a missing fact is a dash, zero is a number, and unhealthy apps are counted', async () => {
  open([
    row({ id: 'dark', name: 'Dark', facts: null, healthy: false }),
    row({ id: 'part', name: 'Part', healthy: false, facts: { version: null, apps_total: 0, apps_unhealthy: 2, updates_available: null } }),
  ])
  await screen.findByText('Dark')
  const cells = (name: string) => within(screen.getByText(name).closest('tr')!).getAllByRole('cell')
  const dash = '—not available'
  expect(cells('Dark').slice(4, 8).map((c) => c.textContent)).toEqual([dash, dash, dash, dash])
  expect(cells('Part').slice(4, 8).map((c) => c.textContent)).toEqual([dash, '0', '2', dash])
  expect(within(screen.getByText('Dark').closest('tr')!).getByText('health unknown')).toBeInTheDocument()
  expect(within(screen.getByText('Part').closest('tr')!).getByText('2 unhealthy')).toBeInTheDocument()
})

test('a site with no live token is pointed at minting only once the receiver is ready', async () => {
  open([row({ live: 0, last: null, status: 'no-token', healthy: false })], true)
  expect(await screen.findByText('Mint a push token for this site in Settings → Observe.')).toBeInTheDocument()
})

test('before the push receiver ships, nothing tells the user to mint or store a token', async () => {
  open([row({ live: 0, last: null, status: 'no-token', healthy: false })], false)
  expect(await screen.findByText('Push tokens are not available yet.')).toBeInTheDocument()
  expect(screen.queryByText(/Mint a push token/)).not.toBeInTheDocument()
})

test('an empty fleet before the receiver ships says tokens come later', async () => {
  open([], false)
  expect(await screen.findByText(/Push tokens become available when the push receiver ships/)).toBeInTheDocument()
  expect(screen.queryByText(/then mint its push token/)).not.toBeInTheDocument()
})

test('the list is read again every 30 s, and a failed read turns every status to unknown, not the last one', async () => {
  const spy = vi.spyOn(window, 'setInterval')
  let calls = 0
  const f = stubFetch({
    [AGENTS]: (() => (++calls === 1 ? res([row()]) : res({ code: 'internal', message: 'boom' }, 500))) as never,
    'GET /api/settings/observe': settings, 'GET /api/observe/push': push(true),
  })
  renderAt(<Fleet />, '/fleet')
  expect(await screen.findByText('pushing')).toBeInTheDocument()
  await waitFor(() => expect(spy.mock.calls.some((c) => c[1] === FLEET_POLL_MS)).toBe(true))
  // the shell's attention poller runs on the same period: firing every timer of that period reads the fleet too
  act(() => { for (const c of spy.mock.calls.filter((x) => x[1] === FLEET_POLL_MS)) (c[0] as () => void)() })
  await waitFor(() => expect(sentCount(f, AGENTS)).toBe(2))
  expect(await screen.findByRole('alert')).toHaveTextContent(/boom.*every status is unknown/)
  expect(screen.getByText('status unknown')).toBeInTheDocument()
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
  expect(screen.queryByText('healthy')).not.toBeInTheDocument()
  expect(screen.getByText('health unknown')).toBeInTheDocument()
  expect(screen.queryByText('1.10.1')).not.toBeInTheDocument() // the old facts are not vouched for either
  expect(screen.getByText('Node B')).toBeInTheDocument() // the last list stays, its names and times with it
})

test('a disabled site keeps its neutral look when the list cannot be refreshed, and the others read unknown', async () => {
  let calls = 0
  stubFetch({
    [AGENTS]: (() => (++calls === 1
      ? res([row(), row({ id: 'off', name: 'Off', expected: false, status: 'disabled', healthy: false, facts: null })])
      : res({ code: 'internal', message: 'boom' }, 500))) as never,
    'GET /api/settings/observe': settings, 'GET /api/observe/push': push(true),
  })
  renderAt(<Fleet />, '/fleet')
  expect(await screen.findByText('pushing')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  expect(await screen.findByText('status unknown')).toBeInTheDocument()
  const off = within(screen.getByText('Off').closest('tr')!)
  expect(off.getByText('disabled')).toBeInTheDocument()
  expect(off.getByText('Disabled: listed, never alerted on.')).toBeInTheDocument()
  expect(off.queryByText('status unknown')).not.toBeInTheDocument()
  expect(within(screen.getByText('Node B').closest('tr')!).getByText('status unknown')).toBeInTheDocument()
})

test('Refresh reads again and a good answer clears the unknown state', async () => {
  let calls = 0
  stubFetch({
    [AGENTS]: (() => (++calls === 2 ? res({ code: 'internal', message: 'boom' }, 500) : res([row()]))) as never,
    'GET /api/settings/observe': settings, 'GET /api/observe/push': push(true),
  })
  renderAt(<Fleet />, '/fleet')
  expect(await screen.findByText('pushing')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  expect(await screen.findByText('status unknown')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  expect(await screen.findByText('pushing')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('only site agents are listed, and a node agent never appears', async () => {
  open([row(), row({ id: 'pve-a', name: 'Proxmox A', kind: 'node' })])
  await screen.findByText('Node B')
  expect(screen.queryByText('Proxmox A')).not.toBeInTheDocument()
})

test('the settings the page leans on are read again with the list every 30 s', async () => {
  const spy = vi.spyOn(window, 'setInterval')
  const f = open([row()])
  await screen.findByText('Node B')
  const count = (k: string) => sentCount(f, k)
  const [a0, s0, p0] = [count(AGENTS), count('GET /api/settings/observe'), count('GET /api/observe/push')]
  await waitFor(() => expect(spy.mock.calls.some((c) => c[1] === FLEET_POLL_MS)).toBe(true))
  act(() => { for (const c of spy.mock.calls.filter((x) => x[1] === FLEET_POLL_MS)) (c[0] as () => void)() })
  await waitFor(() => expect(count(AGENTS)).toBe(a0 + 1))
  await waitFor(() => expect(count('GET /api/settings/observe')).toBe(s0 + 1))
  await waitFor(() => expect(count('GET /api/observe/push')).toBe(p0 + 1))
})

test('no site agents points at Observe settings', async () => {
  open([row({ id: 'pve-a', kind: 'node' })])
  expect(await screen.findByText('No sites yet')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Add a site in Observe settings' })).toHaveAttribute('href', '/settings/observe')
})

test('a failed read says so instead of an empty fleet', async () => {
  stubFetch({ 'GET /api/observe/agents': res({ code: 'internal', message: 'boom' }, 500), 'GET /api/settings/observe': settings })
  renderAt(<Fleet />, '/fleet')
  expect(await screen.findByRole('alert')).toHaveTextContent('boom')
})
