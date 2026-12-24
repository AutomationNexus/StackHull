import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { NAV } from '../../nav'
import { res, sent, stubEventSource, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { check } from '../../test/stepProps'
import { Network } from './Network'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const FIXED = 'The Docker network already exists, so this can not change.'
const net = (over = {}) => res({
  values: {
    name: 'stackhull', adopted: false, v4_subnet: '10.30.0.0/24', v6_mode: 'nat66', v6_subnet: '2001:db8:30::/64',
    extra_networks: [], trusted_proxy_cidrs: ['10.30.0.0/24', '2001:db8:30::/64'], ...over,
  },
  read_only: ['name', 'v4_subnet', 'v6_mode', 'v6_subnet', 'trusted_proxy_cidrs'],
  own_route: {},
  read_only_reasons: { name: FIXED, v4_subnet: FIXED, v6_mode: FIXED, v6_subnet: FIXED, trusted_proxy_cidrs: 'Worked out from the subnets.' },
})
const extra = (over = {}) => ({
  name: 'lan', driver: 'macvlan', parent: 'eth0', ipvlan_mode: 'l2', v4_subnet: '192.168.50.0/24', attached_apps: [], warnings: [], ...over,
})
const routes = (rest = {}) => ({
  'GET /api/settings/network': net(),
  'GET /api/network/addresses': res({ addresses: [{ app_id: 'sonarr', container: 'main', network: 'stackhull', family: 'v4', address: '10.30.0.5' }] }),
  'GET /api/network/ports': res({ ports: [{ app_id: 'sonarr', container: 'main', container_port: 8989, proto: 'tcp', family: 'both', host_ip: '0.0.0.0', host_port: 8989 }] }),
  'GET /api/network/extra': res({ extras: [extra()] }),
  ...rest,
})
const open = () => renderAt(<Network />, '/settings/network')

test('the nav has a Networks & ports entry under Networking', () => {
  expect(NAV).toContainEqual({ path: '/settings/network', label: 'Networks & ports', section: 'Settings' })
})

test('fixed fields are disabled with the API reason; the derived ranges and allocations show', async () => {
  stubFetch(routes())
  open()
  expect(await screen.findByLabelText('IPv4 subnet')).toBeDisabled()
  expect(screen.getByLabelText('IPv6 mode')).toBeDisabled()
  expect(screen.getAllByText(FIXED).length).toBe(4)
  expect(screen.getByRole('group', { name: 'Trusted proxy ranges' })).toHaveTextContent('10.30.0.0/24, 2001:db8:30::/64 (locked)')
  const cells = async (text: string) => within((await screen.findByText(text)).closest('tr')!).getAllByRole('cell').map((c) => c.textContent)
  expect(await cells('10.30.0.5')).toEqual(['sonarr / main', '10.30.0.5', 'stackhull', 'IPv4'])
  expect(await cells('0.0.0.0:8989/tcp')).toEqual(['sonarr / main', '0.0.0.0:8989/tcp', '8989', 'IPv4 and IPv6'])
})

test('an extra network change is previewed first; Apply sends apply and shows the job', async () => {
  const f = stubFetch(routes({
    'POST /api/network/extra': (init: RequestInit) => (JSON.parse(init.body as string).apply
      ? res({ name: 'dmz', findings: [], lines: ['+ bridge network dmz'], job_id: 8 }, 202)
      : res({ name: 'dmz', findings: [{ status: 'warn', code: 'w', message: 'overlaps nothing', hint: null, path: '' }], lines: ['+ bridge network dmz'] })),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'New network' }))
  await userEvent.type(screen.getByLabelText('Extra network name'), 'dmz')
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  const preview = await screen.findByLabelText('Change preview')
  expect(preview).toHaveTextContent('+ bridge network dmz')
  expect(preview).toHaveTextContent('warn: overlaps nothing')
  expect(JSON.parse(sent(f, 'POST /api/network/extra')?.body as string).apply).toBe(false)
  await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
  await screen.findByRole('region', { name: 'Job 8' })
  // one change at a time: the list and its add button wait for the job
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByRole('button', { name: 'New network' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Edit lan' })).toBeDisabled()
})

test('deleting previews the removal, then applies it; a refusal shows the API message', async () => {
  const f = stubFetch(routes({
    'DELETE /api/network/extra/lan?detach=false&apply=false': res({ name: 'lan', findings: [], lines: ['- network lan'] }),
    'DELETE /api/network/extra/lan?detach=false&apply=true': res({ code: 'conflict', message: 'apps are attached: sonarr' }, 409),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Delete lan' }))
  expect(await screen.findByLabelText('Change preview')).toHaveTextContent('- network lan')
  await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
  expect(await screen.findByText('apps are attached: sonarr')).toBeInTheDocument()
  expect(f.mock.calls.some((c) => c[0] === '/api/network/extra/lan?detach=false&apply=true')).toBe(true)
})

test('the network checks run shows only the net.* results', async () => {
  stubFetch(routes({
    'POST /api/system/doctor': res({ version: 1, summary: { ok: 2, info: 0, warn: 0, fail: 0 }, checks: [check('net.default_network'), check('docker.daemon')] }),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Run network checks' }))
  expect(await screen.findByText(/net.default_network: ok/)).toBeInTheDocument()
  expect(screen.queryByText(/docker.daemon/)).toBeNull()
})

// The publish addresses the allocator binds LAN/Domain ports to. Empty is the wildcard.
test('the publish addresses show their stored values and save only what changed', async () => {
  const f = stubFetch(routes({
    'GET /api/settings/network': net({ publish_ip_v4: '10.30.0.2', publish_ip_v6: '2001:db8:30::2' }),
    'PUT /api/settings/network': net({ publish_ip_v4: null, publish_ip_v6: '2001:db8:30::2' }),
  }))
  open()
  const v4 = await screen.findByLabelText('IPv4 publish address')
  expect(v4).toHaveValue('10.30.0.2')
  expect(screen.getByLabelText('IPv6 publish address')).toHaveValue('2001:db8:30::2')
  await userEvent.clear(v4)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved.')
  expect(JSON.parse(sent(f, 'PUT /api/settings/network')?.body as string)).toEqual({ publish_ip_v4: null })
})

test('the v6 publish address says it needs an IPv6 mode other than off', async () => {
  stubFetch(routes())
  open()
  expect(await screen.findByText(/needs an IPv6 mode other than off/)).toBeInTheDocument()
})

// A saved address rewrites no stored bind and never touches a forwarded port or the edge (docs/networking.md).
test('each publish address says it applies at the next redeploy and spares forwarded ports and the edge', async () => {
  stubFetch(routes())
  open()
  for (const label of ['IPv4 publish address', 'IPv6 publish address']) {
    const help = (await screen.findByLabelText(label)).getAttribute('aria-describedby')
    const text = document.getElementById(help ?? '')?.textContent ?? ''
    expect(text, label).toMatch(/Each app moves to it at its next redeploy/)
    expect(text, label).toMatch(/Ports that need a router forward, and the edge on 80 and 443, stay on every address/)
  }
})

// The 422 names each field it is about (a list item counts for its list); the message belongs at that field.
test('a 422 shows each message at the field it names, including the exclusion list, and marks only those invalid', async () => {
  stubFetch(routes({
    'PUT /api/settings/network': res({
      code: 'validation_error', message: 'invalid network settings',
      detail: { errors: [
        { loc: ['body', 'publish_ip_v4'], msg: 'not an address on this host', type: 'value_error' },
        { loc: ['body', 'ipam_exclude', '0'], msg: 'not a CIDR range', type: 'value_error' },
      ] },
    }, 422),
  }))
  open()
  const v4 = await screen.findByLabelText('IPv4 publish address')
  const box = screen.getByLabelText('Keep StackHull off these ranges')
  await userEvent.type(v4, '10.99.0.9')
  await userEvent.type(box, 'nonsense')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('not an address on this host')).toBeInTheDocument()
  expect(screen.getByText('not a CIDR range')).toBeInTheDocument()
  for (const [field, msg] of [[v4, /not an address on this host/], [box, /not a CIDR range/]] as const) {
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveAccessibleDescription(msg)
  }
  expect(screen.getByLabelText('IPv6 publish address')).not.toHaveAttribute('aria-invalid')
  expect(screen.getByText('invalid network settings')).toBeInTheDocument()
})

test('the exclusion list is one CIDR per line; saving sends it as a list, and an unrelated edit does not', async () => {
  const f = stubFetch(routes({
    'GET /api/settings/network': net({ ipam_exclude: ['192.168.77.0/24'] }),
    'PUT /api/settings/network': net({ ipam_exclude: ['192.168.77.0/24', '172.20.0.0/16'] }),
  }))
  open()
  const box = await screen.findByLabelText('Keep StackHull off these ranges')
  expect(box).toHaveValue('192.168.77.0/24')
  await userEvent.type(box, '{Enter}172.20.0.0/16')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved.')
  expect(JSON.parse(sent(f, 'PUT /api/settings/network')?.body as string)).toEqual({ ipam_exclude: ['192.168.77.0/24', '172.20.0.0/16'] })
})

test('the advanced settings are stored like the others: only what changed, and empty means the built-in value', async () => {
  const f = stubFetch(routes({
    'GET /api/settings/network': net({ ula_pool: 'fd12:3456:789a::/48', probe_target: 'example.com:443' }),
    'PUT /api/settings/network': net({ ula_pool: 'fd00:1:2::/48', probe_target: null }),
  }))
  open()
  const pool = await screen.findByLabelText('Private IPv6 pool')
  await userEvent.clear(pool)
  await userEvent.type(pool, 'fd00:1:2::/48')
  await userEvent.click(screen.getByRole('button', { name: 'Reset IPv6 test target to default' }))
  expect(screen.getByRole('group', { name: 'Unsaved changes' })).toHaveTextContent('2 unsaved changes')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved.')
  expect(JSON.parse(sent(f, 'PUT /api/settings/network')?.body as string)).toEqual({ ula_pool: 'fd00:1:2::/48', probe_target: null })
})

test('the gateways are text with the reason once the network exists, and fields before that', async () => {
  const values = { v4_gateway: '10.30.0.1', v6_gateway: null }
  const stored = await net(values).json() as object
  stubFetch(routes({ 'GET /api/settings/network': res({ ...stored, read_only_reasons: { v4_gateway: FIXED, v6_gateway: FIXED } }) }))
  const { unmount } = open()
  expect(await screen.findByRole('group', { name: 'IPv4 gateway' })).toHaveTextContent('10.30.0.1')
  expect(screen.getByRole('group', { name: 'IPv6 gateway' })).toHaveTextContent('First address of the subnet')
  expect(screen.queryByRole('textbox', { name: 'IPv4 gateway' })).toBeNull()
  unmount()
  const f = stubFetch(routes({
    'GET /api/settings/network': res({ ...stored, read_only: [], read_only_reasons: {} }),
    'PUT /api/settings/network': res({ code: 'validation_error', message: 'Not saved', detail: { errors: [{ loc: ['body', 'v4_gateway'], msg: 'not the first address of the subnet', type: 'value_error' }] } }, 422),
  }))
  open()
  const field = await screen.findByRole('textbox', { name: /IPv4 gateway/ })
  await userEvent.clear(field)
  await userEvent.type(field, '10.30.0.9')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(JSON.parse(sent(f, 'PUT /api/settings/network')!.body as string)).toEqual({ v4_gateway: '10.30.0.9' }))
  expect(await screen.findByText('not the first address of the subnet')).toBeInTheDocument()
})

test('a wrong IPv6 test target is stopped at its field; one stored before the check does not hold back another edit', async () => {
  const f = stubFetch(routes({ 'GET /api/settings/network': net({ probe_target: '192.0.2.1:443' }), 'PUT /api/settings/network': net() }))
  open()
  const field = await screen.findByLabelText('IPv6 test target')
  await userEvent.clear(field)
  await userEvent.type(field, '192.0.2.7:443')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText(/Enter a host name, not an IPv4 address/)).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/network')).toBeUndefined()
  await userEvent.clear(field)
  await userEvent.type(field, 'example.com:443')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(JSON.parse(sent(f, 'PUT /api/settings/network')!.body as string)).toEqual({ probe_target: 'example.com:443' }))
})
