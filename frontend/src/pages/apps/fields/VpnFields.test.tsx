import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import { MemoryRouter } from 'react-router'
import { res, stubFetch } from '../../../test/helpers'
import { PLEX_VPN_NOTE, tunnelOut, vpnFrom, vpnNotes, vpnOut, type Row } from './model'
import { VpnFields } from './VpnFields'

afterEach(() => vi.unstubAllGlobals())

const out = () => JSON.parse(screen.getByLabelText('put').textContent ?? '{}') as Record<string, unknown>
const stored = { enabled: true, type: 'wireguard', provider: 'mullvad', openvpn_user: { set: false }, wireguard_private_key: { set: true }, lan_subnets: ['192.168.1.0/24'] }
const customStored = {
  enabled: true, type: 'wireguard', provider: 'custom', endpoint_host: 'vpn.example.com',
  endpoint_ip: '192.0.2.10', endpoint_port: 51820, server_public_key: 'k-fake-public',
}
function Host({ errors = {}, s = stored }: { errors?: Record<string, string[]>; s?: Row }) {
  const [v, setV] = useState(vpnFrom(s))
  return (
    <>
      <VpnFields tunnel value={v} stored={s} errors={errors} onChange={setV} />
      <output aria-label="put">{JSON.stringify(tunnelOut(v))}</output>
    </>
  )
}

test('credentials show set/unset, are never prefilled and an empty one is omitted from the PUT', async () => {
  render(<Host errors={{ 'vpn.provider': ['unknown provider'] }} />)
  const key = screen.getByLabelText(/WireGuard private key/) as HTMLInputElement
  expect(key).toHaveAttribute('type', 'password')
  expect(key.value).toBe('')
  expect(screen.getByText('set')).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('unknown provider')
  expect(screen.getByText(/web UI through the shared VPN/)).toBeInTheDocument()
  expect(out()).not.toHaveProperty('wireguard_private_key')
  await userEvent.type(key, 'k-fake')
  expect(out().wireguard_private_key).toBe('k-fake')
  expect(out().lan_subnets).toEqual(['192.168.1.0/24'])
})

test('switching to openvpn shows its credentials instead', async () => {
  render(<Host />)
  await userEvent.selectOptions(screen.getByLabelText('Type'), 'openvpn')
  expect(screen.getByLabelText(/OpenVPN user/)).toBeInTheDocument()
  expect(screen.queryByLabelText(/WireGuard private key/)).toBeNull()
})

test('a custom provider offers the endpoint host beside the endpoint IP, prefilled and submitted', () => {
  render(<Host s={customStored} />)
  const host = screen.getByLabelText(/Endpoint host/) as HTMLInputElement
  expect(host.value).toBe('vpn.example.com')
  expect(screen.getByText(/resolved on save and before each redeploy/)).toBeInTheDocument()
  expect((screen.getByLabelText('Endpoint IP') as HTMLInputElement).value).toBe('192.0.2.10')
  expect(out().endpoint_host).toBe('vpn.example.com')
  expect(out().endpoint_ip).toBe('192.0.2.10')
})

test('typing the endpoint host updates the draft and the PUT, and clearing it sends null', async () => {
  render(<Host s={customStored} />)
  const host = screen.getByLabelText(/Endpoint host/) as HTMLInputElement
  await userEvent.clear(host)
  expect(host.value).toBe('')
  expect(out().endpoint_host).toBeNull()
  await userEvent.type(host, 'vpn2.example.net')
  expect(host.value).toBe('vpn2.example.net')
  expect(out().endpoint_host).toBe('vpn2.example.net')
})

test('the endpoint IP is read-only while a host is set', () => {
  render(<Host s={customStored} />)
  expect(screen.getByLabelText('Endpoint IP')).toHaveAttribute('readonly')
  expect(out().endpoint_ip).toBe('192.0.2.10')
})

test('without a host the endpoint IP stays editable and is submitted', async () => {
  render(<Host s={{ ...customStored, endpoint_host: null }} />)
  const ip = screen.getByLabelText('Endpoint IP') as HTMLInputElement
  expect(ip).not.toHaveAttribute('readonly')
  await userEvent.clear(ip)
  await userEvent.type(ip, '198.51.100.7')
  expect(out().endpoint_ip).toBe('198.51.100.7')
})

test('the endpoint host is not offered for a named provider', () => {
  render(<Host />)
  expect(screen.queryByLabelText(/Endpoint host/)).toBeNull()
  expect(screen.queryByLabelText('Endpoint IP')).toBeNull()
  expect(screen.queryByLabelText(/Endpoint address family/)).toBeNull()
  expect(out().endpoint_family).toBeNull()
})

test('the address family is offered with a host, defaults to auto and sends a choice', async () => {
  render(<Host s={customStored} />)
  const family = screen.getByLabelText(/Endpoint address family/) as HTMLSelectElement
  expect(family.value).toBe('auto')
  expect(out().endpoint_family).toBeNull()
  await userEvent.selectOptions(family, 'ipv6')
  expect(out().endpoint_family).toBe('ipv6')
  await userEvent.clear(screen.getByLabelText(/Endpoint host/))
  expect(screen.queryByLabelText(/Endpoint address family/)).toBeNull()
  expect(out().endpoint_family).toBeNull()
})

test('a stored family is prefilled', () => {
  render(<Host s={{ ...customStored, endpoint_family: 'ipv6' }} />)
  expect((screen.getByLabelText(/Endpoint address family/) as HTMLSelectElement).value).toBe('ipv6')
  expect(out().endpoint_family).toBe('ipv6')
})

test('without a host no family is offered', () => {
  render(<Host s={{ ...customStored, endpoint_host: null }} />)
  expect(screen.queryByLabelText(/Endpoint address family/)).toBeNull()
})

test('the tunnel form has no per-app toggle or mode, and its body has neither key', () => {
  render(<VpnFields tunnel value={vpnFrom(stored)} stored={stored} errors={{}} onChange={() => {}} />)
  expect(screen.queryByLabelText(/Route through the VPN container/)).toBeNull()
  expect(screen.queryByLabelText('Tunnel')).toBeNull()
  expect(screen.getByLabelText('Provider')).toHaveValue('mullvad')
  const body = tunnelOut(vpnFrom(stored))
  expect(body).not.toHaveProperty('enabled')
  expect(body).not.toHaveProperty('mode')
})

const tunnelState = (problems: unknown[]) => res({ options: {}, problems, members: [], deployed: [], running: true, pending_redeploy: false })
function AppHost({ s = { enabled: false } as Row, notes = [] as string[] }) {
  const [v, setV] = useState(vpnFrom(s))
  return (
    <MemoryRouter>
      <VpnFields value={v} stored={s} errors={{}} onChange={setV} notes={notes} />
      <output aria-label="put">{JSON.stringify(vpnOut(v))}</output>
    </MemoryRouter>
  )
}

test('a per-app VPN is a toggle only: no mode, tunnel or credential field, and the body is just enabled', async () => {
  stubFetch({ 'GET /api/vpn': tunnelState([]) })
  render(<AppHost s={{ ...stored, mode: 'own', legacy_own: { provider: 'mullvad' } }} />)
  await screen.findByTestId('vpn-shared-state')
  expect(screen.getByLabelText(/Route through the VPN container/)).toBeChecked()
  for (const l of ['Tunnel', 'Provider', 'Type', /WireGuard private key/]) expect(screen.queryByLabelText(l)).toBeNull()
  expect(out()).toEqual({ enabled: true, lan_subnets: ['192.168.1.0/24'] })
  const lan = screen.getByLabelText('LAN subnets')
  expect(lan).toHaveValue('192.168.1.0/24')
  await userEvent.clear(lan)
  expect(out()).toEqual({ enabled: true, lan_subnets: [] })
  await userEvent.type(lan, '10.0.0.0/8, 192.168.2.0/24')
  expect(out()).toEqual({ enabled: true, lan_subnets: ['10.0.0.0/8', '192.168.2.0/24'] })
  await userEvent.click(screen.getByLabelText(/Route through the VPN container/))
  expect(out()).toEqual({ enabled: false })
  expect(screen.queryByLabelText('LAN subnets')).toBeNull()
  expect(screen.getByTestId('vpn-legacy-own')).toBeInTheDocument()
})

test('a configured shared tunnel says the app routes through it and links to its settings', async () => {
  stubFetch({ 'GET /api/vpn': tunnelState([]) })
  render(<AppHost />)
  expect(await screen.findByTestId('vpn-shared-state')).toHaveTextContent('routes through the shared VPN')
  expect(screen.getByRole('link', { name: 'Shared VPN' })).toHaveAttribute('href', '/settings/vpn')
})

test('an unconfigured shared tunnel shows the warning badge, and the toggle still works', async () => {
  stubFetch({ 'GET /api/vpn': tunnelState([{ path: 'vpn.provider', message: 'required' }]) })
  render(<AppHost />)
  expect(await screen.findByText('shared VPN not configured — set it up first')).toBeInTheDocument()
  await userEvent.click(screen.getByLabelText(/Route through the VPN container/))
  expect(out()).toEqual({ enabled: true, lan_subnets: [] })
})

test('notes show under the toggle only while the VPN is on, and never on the tunnel form', async () => {
  stubFetch({ 'GET /api/vpn': tunnelState([]) })
  const { unmount } = render(<AppHost notes={['a note']} />)
  expect(screen.queryByText('a note')).toBeNull()
  await userEvent.click(screen.getByLabelText(/Route through the VPN container/))
  expect(screen.getByText('a note')).toBeInTheDocument()
  unmount()
  render(<VpnFields tunnel value={vpnFrom({ enabled: true })} stored={undefined} errors={{}} onChange={() => {}} notes={['a note']} />)
  expect(screen.queryByText('a note')).toBeNull()
})

test('vpnNotes: the Plex note keyed on plex, and the non-web main-container ports deduplicated', () => {
  const b = (container_port: number, proto = 'tcp', container = 'main') => ({ container, container_port, proto })
  expect(vpnNotes('sonarr')).toEqual([])
  expect(vpnNotes('plex')).toEqual([PLEX_VPN_NOTE])
  const lan = { mode: 'lan', allowed: ['lan'], url: 'http://hull.example.com:32400' }
  expect(vpnNotes('plex', [b(32400), b(32400)], lan)).toEqual([PLEX_VPN_NOTE])
  expect(vpnNotes('qbit', [b(6881), b(6881), b(6881, 'udp'), b(9000, 'tcp', 'sidecar')])).toEqual(
    ['Behind the VPN, 6881/tcp, 6881/udp take no incoming internet connections unless the VPN provider forwards a port.'])
})
