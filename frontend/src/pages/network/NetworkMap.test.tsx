import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../test/helpers'
import { MAP_URL, mapApp, mapDoc, partialDoc } from '../../test/networkMap'
import { renderAt } from '../../test/render'
import { NetworkMap } from './NetworkMap'

afterEach(() => vi.unstubAllGlobals())

const open = () => renderAt(<NetworkMap />, '/network/map')
const writes = (f: ReturnType<typeof stubFetch>) => f.mock.calls.filter((c) => (c[1]?.method ?? 'GET') !== 'GET')
const FAILURE = { code: 'internal', message: 'The map failed', detail: { error_id: 'abcdef123456' } }

test('a healthy host: one h1, panels as h2, the configured-intent line and the time', async () => {
  stubFetch({ [MAP_URL]: res(mapDoc()) })
  open()
  expect(await screen.findByRole('heading', { level: 1, name: 'Network map' })).toBeInTheDocument()
  expect(screen.getByText(/does not inspect Docker; live joins come from grants and links/)).toBeInTheDocument()
  expect(screen.getByText('As of 2026-01-01 12:00 UTC')).toBeInTheDocument()
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent))
    .toEqual(['Network segmentation', 'Networks', 'Apps', 'Timed access grants', 'Shared VPN'])
  expect(screen.getByText('Published on IPv4 192.0.2.10, IPv6 on every interface')).toBeInTheDocument()
  const table = screen.getByRole('table')
  expect(within(table).getByText('hull-media')).toBeInTheDocument()
  expect(within(table).getAllByText('IPv6 not recorded').length).toBeGreaterThan(0)
})

// Test 4
test('no mutation in any state: empty, healthy, partial, errors, failed', async () => {
  for (const doc of [mapDoc({ networks: [], apps: [] }), mapDoc(), partialDoc(), mapDoc({ errors: [{ source: 'vpn', message: 'unreadable' }] })]) {
    const f = stubFetch({ [MAP_URL]: res(doc) })
    const { unmount } = open()
    await screen.findByRole('heading', { level: 1, name: 'Network map' })
    await screen.findByRole('region', { name: 'Network segmentation' })
    expect(writes(f)).toHaveLength(0)
    unmount()
  }
  const f = stubFetch({ [MAP_URL]: res(FAILURE, 500) })
  open()
  await screen.findByText(/The map failed/)
  expect(writes(f)).toHaveLength(0)
})

test('an empty host points at the setup checklist', async () => {
  stubFetch({ [MAP_URL]: res(mapDoc({ networks: [], apps: [] })) })
  open()
  expect(await screen.findByText(/No networks are set up yet/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Setup checklist' })).toHaveAttribute('href', '/')
  expect(screen.getByText('No apps are installed.')).toBeInTheDocument()
})

// Test 5
test('values this build has never seen render as plain text and do not throw', async () => {
  const doc = mapDoc({
    phase: 'zzz',
    networks: [{ name: 'hull-x', kind: 'zzz', stack: null, v4_subnet: null, v6_subnet: null, home_apps: ['a'], visitors: [] }],
    apps: [
      mapApp({ id: 'a', home: 'hull-x', memberships: [{ network: 'hull-y', via: 'future', live: false, provider: null, grant_id: null, expires_at: null, seconds_left: null }], ports: [{ container: 'a', container_port: 1, proto: 'sctp', family: 'ipv9', host_ip: '192.0.2.1', host_port: 1, wildcard: false, p2p: false }] }),
      mapApp({ id: 'b', home: null as unknown as string, ports: [], memberships: [] }),
    ],
    segmentation: { phase: 'zzz', job_active: false, apps: [{ app_id: 'a', status: 'weird', attempts: 0 }] },
    vpn: { deployed: true, members: [], deployed_members: [], networks: [], port_forwarding: null as unknown as boolean },
    host: { publish_ip_v4: null, publish_ip_v6: null },
  })
  stubFetch({ [MAP_URL]: res(doc) })
  const { container } = open()
  await screen.findByRole('heading', { level: 1, name: 'Network map' })
  expect(screen.getAllByText('zzz').length).toBeGreaterThan(0)
  expect(screen.getByText('weird')).toBeInTheDocument()
  expect(screen.getByText('hull-y via future')).toBeInTheDocument()
  expect(screen.getByText('1 port, ipv9')).toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 3, name: 'Other' })).toBeInTheDocument()
  expect(screen.getByText(/Published on every interface/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  expect(container.textContent).not.toMatch(/undefined|\bnull\b/)
})

// Test 8
test('each server error is one warn alert and the other panels still render', async () => {
  stubFetch({ [MAP_URL]: res(mapDoc({ errors: [{ source: 'vpn', message: 'could not read' }, { source: 'grants', message: 'could not read' }] })) })
  open()
  const first = await screen.findByText('Some of this page could not be built: vpn: could not read')
  expect(first).toHaveAttribute('data-tone', 'warn')
  expect(screen.getByText('Some of this page could not be built: grants: could not read')).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'Networks' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'Apps' })).toBeInTheDocument()
})

test('a failed first load shows the message with its error id and Refresh tries again', async () => {
  let n = 0
  stubFetch({ [MAP_URL]: () => (++n === 1 ? res(FAILURE, 500) : res(mapDoc())) })
  open()
  const alert = await screen.findByText(/The map failed/)
  expect(alert).toHaveTextContent('Error id: abcdef123456')
  await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  expect(await screen.findByRole('region', { name: 'Network segmentation' })).toBeInTheDocument()
})

test('a reload that fails after a good load keeps the tables and shows the message with the error id', async () => {
  let n = 0
  stubFetch({ [MAP_URL]: () => (++n === 1 ? res(mapDoc()) : res(FAILURE, 500)) })
  open()
  await screen.findByRole('region', { name: 'Networks' })
  await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  const alert = await screen.findByText(/shows the last answer/)
  expect(alert).toHaveTextContent('Error id: abcdef123456')
  expect(screen.getByRole('region', { name: 'Networks' })).toBeInTheDocument()
  expect(within(screen.getByRole('table')).getByText('hull-media')).toBeInTheDocument()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh' })).toBeEnabled())
})
