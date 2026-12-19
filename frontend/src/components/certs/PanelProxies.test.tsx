/* The panel proxy and panel host lists: add and remove entries, check them in the browser, save one partial PUT. */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import { PanelHosts, PanelProxies } from './PanelProxies'

const edge = (over: Record<string, unknown> = {}) => ({
  domain: 'example.com', panel_host: 'hull', http_port: 80, panel_proxies: ['192.168.1.20'], panel_hosts: [], ...over,
})
const get = (over: Record<string, unknown> = {}, readOnly: Record<string, string> = {}) =>
  res({ values: edge(over), read_only: Object.keys(readOnly), read_only_reasons: readOnly, own_route: {} })
const body = (f: ReturnType<typeof stubFetch>) => JSON.parse(String(sent(f, 'PUT /api/settings/edge')?.body))
const typeIn = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const rows = (name: string) => within(screen.getByRole('list', { name })).queryAllByRole('listitem')

afterEach(() => vi.unstubAllGlobals())

test('lists the saved proxies, says whose address to add, and starts with nothing to save', async () => {
  stubFetch({ 'GET /api/settings/edge': get() })
  render(<PanelProxies />)
  expect(await screen.findByText('192.168.1.20')).toBeInTheDocument()
  expect(screen.getByText(/Addresses of the proxies that forward this panel from another machine's edge\./)).toBeInTheDocument()
  expect(screen.getByText(/'bridge request refused … from <address>' log line\. Only add addresses you control\./)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Remove 192.168.1.20' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Save panel proxies' })).toBeDisabled()
})

test('an empty list says so', async () => {
  stubFetch({ 'GET /api/settings/edge': get({ panel_proxies: undefined }) })
  render(<PanelProxies />)
  expect(await screen.findByText('No panel proxy is set.')).toBeInTheDocument()
})

test('a failed load is an alert', async () => {
  stubFetch({ 'GET /api/settings/edge': res({ code: 'internal', message: 'the settings are unreadable' }, 500) })
  render(<PanelProxies />)
  expect(await screen.findByRole('alert')).toHaveTextContent('the settings are unreadable')
})

test('a valid address joins the list with the Add button or Enter, and nothing is sent until Save', async () => {
  const f = stubFetch({ 'GET /api/settings/edge': get() })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')

  typeIn('New panel proxy', ' 10.0.0.5 ')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel proxy' }))
  expect(rows('Panel proxies').map((r) => r.textContent)).toEqual(['192.168.1.20Remove', '10.0.0.5Remove'])
  expect(screen.getByLabelText('New panel proxy')).toHaveValue('')

  typeIn('New panel proxy', '172.16.4.9')
  fireEvent.keyDown(screen.getByLabelText('New panel proxy'), { key: 'Enter' })
  expect(rows('Panel proxies')).toHaveLength(3)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Save panel proxies' })).toBeEnabled()
  expect(sentCount(f, 'PUT /api/settings/edge')).toBe(0)
})

test.each([
  ['not an address', 'router.example.com', /Enter an IPv4 address such as 192\.168\.1\.20/],
  ['an octet above 255', '192.168.1.256', /Enter an IPv4 address/],
  ['a leading zero', '192.168.01.20', /Enter an IPv4 address/],
  ['a short address', '10.0.5', /Enter an IPv4 address/],
  ['an IPv6 address', '2001:db8::1', /Enter an IPv4 address/],
  ['loopback', '127.0.0.1', /Use a unicast address/],
  ['the unspecified address', '0.0.0.0', /Use a unicast address/],
  ['multicast', '224.0.0.1', /Use a unicast address/],
  ['reserved', '255.255.255.255', /Use a unicast address/],
  ['an address already listed', '192.168.1.20', /192\.168\.1\.20 is already in the list/],
  ['nothing', '', /Enter an IPv4 address/],
])('refuses %s without changing the list or sending anything', async (_name, value, message) => {
  const f = stubFetch({ 'GET /api/settings/edge': get() })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  typeIn('New panel proxy', value)
  fireEvent.click(screen.getByRole('button', { name: 'Add panel proxy' }))
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(screen.getByLabelText('New panel proxy')).toBeInvalid()
  expect(rows('Panel proxies')).toHaveLength(1)
  expect(sentCount(f, 'PUT /api/settings/edge')).toBe(0)
  // typing again clears the message
  typeIn('New panel proxy', '10.1.1.1')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('a seventeenth entry is refused', async () => {
  const full = Array.from({ length: 16 }, (_, i) => `10.0.0.${i + 1}`)
  stubFetch({ 'GET /api/settings/edge': get({ panel_proxies: full }) })
  render(<PanelProxies />)
  await screen.findByText('10.0.0.16')
  typeIn('New panel proxy', '10.0.1.1')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel proxy' }))
  expect(screen.getByRole('alert')).toHaveTextContent('At most 16 entries.')
  expect(rows('Panel proxies')).toHaveLength(16)
})

test('Remove drops the entry from the list and Save sends the rest', async () => {
  const f = stubFetch({
    'GET /api/settings/edge': get({ panel_proxies: ['192.168.1.20', '10.0.0.5'] }),
    'PUT /api/settings/edge': res({ values: edge({ panel_proxies: ['10.0.0.5'] }) }),
  })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  fireEvent.click(screen.getByRole('button', { name: 'Remove 192.168.1.20' }))
  expect(screen.queryByText('192.168.1.20')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Save panel proxies' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
  expect(body(f)).toEqual({ panel_proxies: ['10.0.0.5'] })
  expect(screen.getByRole('button', { name: 'Save panel proxies' })).toBeDisabled()
})

test('removing the last entry saves an empty list', async () => {
  const f = stubFetch({
    'GET /api/settings/edge': get(),
    'PUT /api/settings/edge': res({ values: edge({ panel_proxies: [] }) }),
  })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  fireEvent.click(screen.getByRole('button', { name: 'Remove 192.168.1.20' }))
  expect(screen.getByText('No panel proxy is set.')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Save panel proxies' }))
  await screen.findByRole('status')
  expect(body(f)).toEqual({ panel_proxies: [] })
})

test('Save sends only the proxy list, as a partial body, and shows what the API stored', async () => {
  const f = stubFetch({
    'GET /api/settings/edge': get(),
    'PUT /api/settings/edge': res({ values: edge({ panel_proxies: ['192.168.1.20', '10.0.0.5'] }) }),
  })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  typeIn('New panel proxy', '10.0.0.5')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel proxy' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save panel proxies' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
  expect(body(f)).toEqual({ panel_proxies: ['192.168.1.20', '10.0.0.5'] })
  expect(sent(f, 'PUT /api/settings/edge')?.method).toBe('PUT')
  expect(rows('Panel proxies')).toHaveLength(2)
})

test('an address typed but not added is saved with the list, and a bad one blocks the save', async () => {
  const f = stubFetch({
    'GET /api/settings/edge': get(),
    'PUT /api/settings/edge': res({ values: edge({ panel_proxies: ['192.168.1.20', '10.0.0.7'] }) }),
  })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  typeIn('New panel proxy', 'nope')
  fireEvent.click(screen.getByRole('button', { name: 'Save panel proxies' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Enter an IPv4 address')
  expect(sentCount(f, 'PUT /api/settings/edge')).toBe(0)

  typeIn('New panel proxy', '10.0.0.7')
  fireEvent.click(screen.getByRole('button', { name: 'Save panel proxies' }))
  await screen.findByRole('status')
  expect(body(f)).toEqual({ panel_proxies: ['192.168.1.20', '10.0.0.7'] })
})

test("the API's validation messages are shown and the list keeps the typed entries", async () => {
  stubFetch({
    'GET /api/settings/edge': get(),
    'PUT /api/settings/edge': res({
      code: 'validation_error', message: 'invalid edge settings',
      detail: { errors: [{ loc: [], msg: 'Value error, panel_proxies: an entry is not a unicast, non-loopback address', type: 'value_error' }] },
    }, 422),
  })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  typeIn('New panel proxy', '10.0.0.5')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel proxy' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save panel proxies' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('panel_proxies: an entry is not a unicast, non-loopback address')
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
  expect(rows('Panel proxies')).toHaveLength(2)
  expect(screen.getByRole('button', { name: 'Save panel proxies' })).toBeEnabled()
})

test('a refusal without field detail shows the API message', async () => {
  stubFetch({
    'GET /api/settings/edge': get(),
    'PUT /api/settings/edge': res({ code: 'internal', message: 'could not write the settings' }, 500),
  })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  fireEvent.click(screen.getByRole('button', { name: 'Remove 192.168.1.20' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save panel proxies' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('could not write the settings')
})

test('a read-only list is disabled everywhere and says why', async () => {
  const f = stubFetch({
    'GET /api/settings/edge': get({}, { panel_proxies: 'Set by the operator in the environment.' }),
  })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  expect(screen.getByRole('note')).toHaveTextContent('Set by the operator in the environment.')
  expect(screen.getByLabelText('New panel proxy')).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Add panel proxy' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Remove 192.168.1.20' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Save panel proxies' })).toBeDisabled()
  expect(sentCount(f, 'PUT /api/settings/edge')).toBe(0)
})

test('another field being read-only does not lock this list', async () => {
  stubFetch({ 'GET /api/settings/edge': get({}, { domain: 'Locked.' }) })
  render(<PanelProxies />)
  await screen.findByText('192.168.1.20')
  expect(screen.getByLabelText('New panel proxy')).toBeEnabled()
  expect(screen.queryByRole('note')).not.toBeInTheDocument()
})

test('panel hosts: a host name is lower-cased, checked and saved as its own partial body', async () => {
  const f = stubFetch({
    'GET /api/settings/edge': get({ panel_hosts: ['panel.example.com'] }),
    'PUT /api/settings/edge': res({ values: edge({ panel_hosts: ['panel.example.com', 'hull.example.org'] }) }),
  })
  render(<PanelHosts />)
  await screen.findByText('panel.example.com')

  typeIn('New panel host', 'hull')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel host' }))
  expect(screen.getByRole('alert')).toHaveTextContent('Enter a fully qualified host name such as panel.example.com.')
  typeIn('New panel host', 'http://hull.example.org')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel host' }))
  expect(screen.getByRole('alert')).toHaveTextContent('fully qualified host name')
  typeIn('New panel host', 'Panel.Example.com.')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel host' }))
  expect(screen.getByRole('alert')).toHaveTextContent('panel.example.com is already in the list.')
  expect(rows('Panel hosts')).toHaveLength(1)

  typeIn('New panel host', 'Hull.Example.org.')
  fireEvent.click(screen.getByRole('button', { name: 'Add panel host' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save panel hosts' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Saved.')
  expect(body(f)).toEqual({ panel_hosts: ['panel.example.com', 'hull.example.org'] })
})

test('panel hosts that are read-only are disabled', async () => {
  stubFetch({ 'GET /api/settings/edge': get({ panel_hosts: ['panel.example.com'] }, { panel_hosts: 'Locked.' }) })
  render(<PanelHosts />)
  await screen.findByText('panel.example.com')
  expect(screen.getByLabelText('New panel host')).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Remove panel.example.com' })).toBeDisabled()
})
