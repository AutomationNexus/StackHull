import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { res, sentCount, stubFetch } from '../test/helpers'
import { renderAt } from '../test/render'
import { Fleet } from './Fleet'

afterEach(() => vi.unstubAllGlobals())

type Row = {
  site: string
  name: string
  target: string
  status: string
  version: string | null
  reported_site_id: string | null
  apps_total: number | null
  apps_unhealthy: number | null
  updates_available: number | null
  checked_at: string
  error: string | null
  stale: boolean
}

const row = (over: Partial<Row> = {}): Row => ({
  site: 'node-b',
  name: 'Node B',
  target: 'https://node-b.example.com',
  status: 'ok',
  version: '1.4.2',
  reported_site_id: 'node-b',
  apps_total: 12,
  apps_unhealthy: 1,
  updates_available: 2,
  checked_at: '2026-12-13T12:00:00Z',
  error: null,
  stale: false,
  ...over,
})

const open = (rows: Row[]) => {
  const f = stubFetch({ 'GET /api/federation/fleet': res(rows) })
  renderAt(<Fleet />, '/fleet')
  return f
}

test('an ok row reads reachable and shows its counters plus when it was checked', async () => {
  open([row()])
  expect(await screen.findByText('Node B')).toBeInTheDocument()
  expect(screen.getByText('https://node-b.example.com')).toBeInTheDocument()
  expect(screen.getByText('reachable')).toBeInTheDocument()
  expect(screen.getByText('1.4.2')).toBeInTheDocument()
  expect(screen.getByText('12')).toBeInTheDocument()
  expect(screen.getByText('1')).toBeInTheDocument()
  expect(screen.getByText('2')).toBeInTheDocument()
  const checked = screen.getByTitle('2026-12-13 12:00 UTC')
  expect(checked.tagName).toBe('TIME')
  expect(checked).toHaveAttribute('dateTime', '2026-12-13T12:00:00Z')
})

test('a stale row keeps its last good counters and marks them stale', async () => {
  open([row({ status: 'stale', apps_total: 7, apps_unhealthy: 0, updates_available: 3, stale: true, error: 'HTTP 502' })])
  expect(await screen.findByText(/^stale — checked/)).toBeInTheDocument()
  expect(screen.getByText('HTTP 502')).toBeInTheDocument()
  const apps = screen.getByText('7')
  expect(apps).toHaveClass('fleet-stale')
  expect(apps).toHaveAttribute('title', 'From the last good reading, not the failed recheck')
  expect(screen.getByText('3')).toHaveClass('fleet-stale')
  // zero unhealthy is still a counter, not a hidden row
  expect(screen.getByText('0')).toBeInTheDocument()
})

test('a never-seen site is a danger chip, never a healthy zero', async () => {
  open([row({ status: 'never', version: null, apps_total: null, apps_unhealthy: null, updates_available: null, error: 'unreachable: timed out' })])
  expect(await screen.findByText('never seen')).toBeInTheDocument()
  expect(screen.getByText('unreachable: timed out')).toBeInTheDocument()
  expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(4)
})

test('a failed read is a danger chip with the server-side reason', async () => {
  open([row({ status: 'error', error: 'HTTP 401' })])
  expect(await screen.findByText('error')).toBeInTheDocument()
  expect(screen.getByText('HTTP 401')).toBeInTheDocument()
})

test('a site without a token says so instead of showing counters', async () => {
  open([row({ status: 'no-token', apps_total: null, apps_unhealthy: null, updates_available: null })])
  expect(await screen.findByText('no token')).toBeInTheDocument()
  expect(screen.getByText(/No token stored for this site on the hub/)).toBeInTheDocument()
})

test('a disabled site is a neutral chip', async () => {
  open([row({ status: 'disabled', apps_total: null, apps_unhealthy: null, updates_available: null })])
  expect(await screen.findByText('disabled')).toBeInTheDocument()
})

test('an ok row whose target reports another site id gets a warning marker', async () => {
  open([row({ reported_site_id: 'node-x' })])
  expect(await screen.findByText('reports node-x')).toBeInTheDocument()
})

test('a non-hub 409 renders the role guidance, not an error toast', async () => {
  stubFetch({ 'GET /api/federation/fleet': res({ code: 'conflict', message: 'only a hub reads the fleet' }, 409) })
  renderAt(<Fleet />, '/fleet')
  expect(await screen.findByText('This site is not a federation hub')).toBeInTheDocument()
  expect(screen.getByText(/Set the role to hub in Settings → Federation/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Open Federation settings' })).toHaveAttribute('href', '/settings/federation')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('no sites yet points at the settings page', async () => {
  open([])
  expect(await screen.findByText('No sites yet')).toBeInTheDocument()
  expect(screen.getByText(/Add the sites this hub should read in Settings → Federation/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Add a site in Federation settings' })).toHaveAttribute('href', '/settings/federation')
})

test('Refresh asks the API again', async () => {
  const f = open([row()])
  await screen.findByText('reachable')
  expect(sentCount(f, 'GET /api/federation/fleet')).toBe(1)
  await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  await waitFor(() => expect(sentCount(f, 'GET /api/federation/fleet')).toBe(2))
})
