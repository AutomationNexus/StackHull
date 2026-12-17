import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { FLEET_POLL_MS } from '../lib/observe'
import { res, sentCount, stubFetch } from '../test/helpers'
import { renderAt } from '../test/render'
import { Fleet } from './Fleet'

afterEach(() => vi.unstubAllGlobals())

type Over = { id?: string; name?: string; kind?: string; expected?: boolean; live?: number; last?: string | null; error?: string | null }
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString()
const row = ({ id = 'node-b', name = 'Node B', kind = 'site', expected = true, live = 1, last = ago(30), error = null }: Over = {}) => ({
  agent: { id, name, kind, site: id, ingest_url: null, expected, scrape: [], probes: [] },
  live_count: live, first_push_at: last, last_push_at: last, last_error: error,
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

test('a site that never pushed, has no token, or went silent is never shown healthy', async () => {
  open([
    row({ id: 'never', name: 'Never', last: null }),
    row({ id: 'bare', name: 'Bare', last: null, live: 0 }),
    row({ id: 'quiet', name: 'Quiet', last: ago(3600) }),
    row({ id: 'bad', name: 'Rejected', last: ago(10), error: 'token revoked' }),
  ])
  await screen.findByText('Never')
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
  const cells = (name: string) => within(screen.getByText(name).closest('tr')!)
  expect(cells('Never').getByText('never pushed')).toBeInTheDocument()
  expect(cells('Bare').getByText('no live token')).toBeInTheDocument()
  expect(cells('Quiet').getByText('silent')).toBeInTheDocument()
  expect(cells('Rejected').getByText('push rejected')).toBeInTheDocument()
  expect(screen.getByText('token revoked')).toBeInTheDocument()
})

test('a site whose tokens are all revoked is not healthy however recent its last push', async () => {
  open([row({ live: 0, last: ago(5) })])
  expect(await screen.findByText('no live token')).toBeInTheDocument()
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
})

test('a push dated ahead of the server clock reads unknown, never pushing', async () => {
  open([row({ last: new Date(Date.now() + 3_600_000).toISOString() })])
  expect(await screen.findByText('status unknown')).toBeInTheDocument()
  expect(screen.queryByText('pushing')).not.toBeInTheDocument()
})

test('a site with no live token is pointed at minting only once the receiver is ready', async () => {
  open([row({ live: 0, last: null })], true)
  expect(await screen.findByText('Mint a push token for this site in Settings → Observe.')).toBeInTheDocument()
})

test('before the push receiver ships, nothing tells the user to mint or store a token', async () => {
  open([row({ live: 0, last: null })], false)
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
  expect(screen.getByText('Node B')).toBeInTheDocument() // the last list stays, its names and times with it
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

test('an agent that is not expected is neutral when quiet, not a failure', async () => {
  open([row({ expected: false, last: null })])
  expect(await screen.findByText('never pushed')).toBeInTheDocument()
  expect(screen.getByText('Not expected to push.')).toBeInTheDocument()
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
