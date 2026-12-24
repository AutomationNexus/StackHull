import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, test } from 'vitest'
import { mapApp, mapDoc, mapPort, membership } from '../../test/networkMap'
import { AppsByNetwork } from './AppsByNetwork'
import { GrantsPanel } from './GrantsPanel'
import { VpnPanel } from './VpnPanel'
import type { MapVpn } from './model'

const wrap = (ui: React.ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>)

// Test 6
test('apps are grouped by home network in the server order, one h3 each', () => {
  const doc = mapDoc()
  wrap(<AppsByNetwork networks={doc.networks} apps={[mapApp({ id: 'z', home: 'hull-media' }), mapApp({ id: 'o', home: 'stackhull' })]} />)
  expect(screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual(['stackhull', 'hull-media'])
})

test('other joins read "<network> via <label>", live in words, and the home row is not repeated', () => {
  const app = mapApp({
    memberships: [
      membership(),
      membership({ network: 'hull-observe', via: 'link_net' }),
      membership({ network: 'hull-tools', via: 'provider', provider: 'jellyfin', live: true }),
      membership({ network: 'hull-tools', via: 'grant', live: true, expires_at: '2026-01-01T13:00:00Z', seconds_left: 600 }),
      membership({ network: 'hull-x', via: 'future' }),
    ],
  })
  wrap(<AppsByNetwork networks={mapDoc().networks} apps={[app]} />)
  const also = screen.getByRole('list', { name: 'sonarr also on' })
  const rows = within(also).getAllByRole('listitem').map((li) => li.textContent)
  expect(rows).toEqual([
    'hull-observe via link network',
    'hull-tools via link to jellyfin live',
    'hull-tools via grant until 2026-01-01 13:00 UTC live',
    'hull-x via future',
  ])
  expect(within(also).getAllByText('live')[0]).toHaveAttribute('title', 'joined while running; re-applied after a recreate')
})

test('ports sit in a native details; a wildcard port carries glyph, words and a screen-reader warning; p2p is a word', () => {
  const app = mapApp({
    wildcard_published: true,
    ports: [mapPort(), mapPort({ host_ip: '0.0.0.0', host_port: 6881, container_port: 6881, wildcard: true, p2p: true, family: 'v6', proto: 'udp' })],
  })
  const { container } = wrap(<AppsByNetwork networks={mapDoc().networks} apps={[app]} />)
  const details = container.querySelector('details')
  expect(details).not.toBeNull()
  expect(within(details as HTMLElement).getByText('2 ports, IPv4 and IPv6')).toBeInTheDocument()
  expect(screen.getByText('192.0.2.10:8989/tcp -> 8989 (IPv4)')).toBeInTheDocument()
  const line = screen.getByText(/0\.0\.0\.0:6881\/udp -> 6881 \(IPv6\)/)
  expect(within(line).getByText('p2p')).toBeInTheDocument()
  expect(within(line).getByText('all interfaces')).toBeInTheDocument()
  expect(within(line).getByText('Warning')).toHaveClass('sr-only')
  expect(line.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
  expect(screen.getAllByText('all interfaces')).toHaveLength(2) // the app head and the port line
})

test('an app with no ports says so and the shared VPN flag is a word', () => {
  wrap(<AppsByNetwork networks={mapDoc().networks} apps={[mapApp({ ports: [], vpn: true })]} />)
  expect(screen.getByText('no published ports')).toBeInTheDocument()
  expect(screen.getByText('shared VPN')).toBeInTheDocument()
})

// Test 7
const grant = { id: 1, tool: 'portainer', app: 'sonarr', network: 'hull-media', expires_at: '2026-01-01T12:02:05Z', seconds_left: 125, reachable_apps: ['qbittorrent', 'sonarr'] }

test('grants: empty state, a countdown in minutes, reachable apps as links, and no write controls', () => {
  const { unmount } = wrap(<GrantsPanel grants={[]} />)
  expect(screen.getByText('No active grants.')).toBeInTheDocument()
  unmount()
  wrap(<GrantsPanel grants={[grant]} />)
  expect(screen.getByText(/\(2 min left\)/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'qbittorrent' })).toHaveAttribute('href', '/apps/qbittorrent')
  expect(screen.getByRole('link', { name: /Create or revoke grants/ })).toHaveAttribute('href', '/settings/network')
  expect(screen.queryByRole('button')).toBeNull()
})

const vpn = (over: Partial<MapVpn> = {}): MapVpn => ({ deployed: true, members: ['qbittorrent'], deployed_members: [], networks: ['hull-vpn'], port_forwarding: true, ...over })

test('the VPN panel is one line when nothing uses it', () => {
  wrap(<VpnPanel vpn={vpn({ deployed: false, members: [] })} />)
  expect(screen.getByText(/not deployed and no app uses it/)).toBeInTheDocument()
  expect(screen.queryByRole('term')).toBeNull()
})

test('the VPN panel shows members, who is deployed, networks and port forwarding; a missing value is not "null"', () => {
  const { container, rerender } = wrap(<VpnPanel vpn={vpn()} />)
  expect(screen.getByText('Deployed members').nextElementSibling).toHaveTextContent('none')
  expect(screen.getByText('Port forwarding').nextElementSibling).toHaveTextContent('on')
  expect(screen.getByRole('link', { name: 'qbittorrent' })).toBeInTheDocument()
  rerender(<MemoryRouter><VpnPanel vpn={vpn({ port_forwarding: null as unknown as boolean })} /></MemoryRouter>)
  expect(screen.getByText('Port forwarding').nextElementSibling).toHaveTextContent('not reported')
  expect(container.textContent).not.toMatch(/undefined|null/)
})

test('the filter finds an app by name, network or port, says how many, and can be cleared', () => {
  const apps = [mapApp({ id: 'sonarr' }), mapApp({ id: 'gitea', home: 'hull-tools', memberships: [membership({ network: 'hull-tools' })], ports: [mapPort({ host_port: 3000 })] })]
  wrap(<AppsByNetwork networks={mapDoc().networks} apps={apps} />)
  const box = screen.getByRole('searchbox', { name: 'Search app, network or port' })
  expect(screen.getByText('2 apps')).toBeInTheDocument()
  for (const word of ['GIT', 'hull-tools', '3000']) {
    fireEvent.change(box, { target: { value: word } })
    expect(screen.getByText('1 app')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'gitea' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'sonarr' })).toBeNull()
  }
  fireEvent.change(box, { target: { value: 'nothing' } })
  expect(screen.getByRole('heading', { name: 'No app matches' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
  expect(screen.getByRole('link', { name: 'sonarr' })).toBeInTheDocument()
})
