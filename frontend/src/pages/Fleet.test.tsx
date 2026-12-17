import { screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../test/helpers'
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
  read_only: [], read_only_reasons: {},
})

const open = (rows: unknown[]) => {
  stubFetch({ 'GET /api/observe/agents': res(rows), 'GET /api/settings/observe': settings })
  renderAt(<Fleet />, '/fleet')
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
  expect(cells('Bare').getByText('no token yet')).toBeInTheDocument()
  expect(cells('Quiet').getByText('silent')).toBeInTheDocument()
  expect(cells('Rejected').getByText('push rejected')).toBeInTheDocument()
  expect(screen.getByText('token revoked')).toBeInTheDocument()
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
