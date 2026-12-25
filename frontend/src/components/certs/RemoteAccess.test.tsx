/* Remote access card: the live status, the form that edits `edge.remote_access`, and the one partial PUT it saves with. */
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { held, res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { RemoteAccess } from './RemoteAccess'

const HINT = 'hull routes add hull http://192.168.1.20:9444 --auth sso   # serves hull.example.com on an edge site whose domain is example.com'
/** Testing Library matches text and names with runs of spaces collapsed; the clipboard gets the line as it is. */
const SHOWN = HINT.replace(/\s+/g, ' ')
const status = (over: Record<string, unknown> = {}) => ({
  enabled: false, bind: null, port: 9444, allow: [], allow_public: false, hosts: ['hull.example.com'], bound: false,
  error: null, suggested_bind: '192.168.1.20', route_hints: [HINT], ...over,
})
const on = (over: Record<string, unknown> = {}) =>
  status({ enabled: true, bind: '192.168.1.20', allow: ['192.168.1.1'], bound: true, ...over })
const settings = (readOnly: Record<string, string> = {}) =>
  res({ values: {}, read_only: Object.keys(readOnly), read_only_reasons: readOnly, own_route: {} })
const GET = 'GET /api/edge/remote-access'
const PUT = 'PUT /api/settings/edge'
const stored = (ra: Record<string, unknown>) => res({ values: { remote_access: ra } })
const body = (f: ReturnType<typeof stubFetch>) => JSON.parse(String(sent(f, PUT)?.body))
const typeIn = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const rows = () => within(screen.getByRole('list', { name: 'Allowed edge addresses' })).queryAllByRole('listitem')
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save' }))
const addEdge = (value: string) => {
  typeIn('New edge address', value)
  fireEvent.click(screen.getByRole('button', { name: 'Add edge address' }))
}

function open(routes: Record<string, ReturnType<typeof res> | ((init: RequestInit) => ReturnType<typeof res>)> = {}) {
  const f = stubFetch({ [GET]: res(status()), 'GET /api/settings/edge': settings(), ...routes })
  renderAt(<RemoteAccess />, '/settings/remote-access')
  return f
}

afterEach(() => {
  vi.unstubAllGlobals()
  configureClient({ onUnauthorized: () => {}, requestReauth: async () => false })
})

/** The field, its section and the save bar may each say it: one of the alerts has the message. */
const alertSays = (message: string | RegExp) => waitFor(() => {
  const said = screen.getAllByRole('alert').map((a) => a.textContent)
  expect(said).toContainEqual(typeof message === 'string' ? expect.stringContaining(message) : expect.stringMatching(message))
})

test('a listening site shows where, which names it serves, and the command to run on the edge site', async () => {
  open({ [GET]: res(on()) })
  expect(await screen.findByText('Listening on 192.168.1.20:9444')).toBeInTheDocument()
  expect(screen.getByLabelText('Enable remote access')).toBeChecked()
  expect(screen.getByLabelText('Listen address')).toHaveValue('192.168.1.20')
  expect(screen.getByLabelText('Port')).toHaveValue('9444')
  expect(rows().map((r) => r.textContent)).toEqual(['192.168.1.1Remove'])
  expect(screen.getByText('hull.example.com')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Panel hosts' })).toBeInTheDocument()
  expect(screen.getByText(SHOWN)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
})

test('enabled but not bound says so and gives the reason', async () => {
  open({ [GET]: res(on({ bound: false, error: "cannot bind 192.168.1.20: address not available" })) })
  expect(await screen.findByText('Not listening')).toBeInTheDocument()
  expect(screen.getByText('cannot bind 192.168.1.20: address not available')).toBeInTheDocument()
  expect(screen.queryByText(/^Listening on/)).not.toBeInTheDocument()
})

test('off: the address is filled in from the suggestion, nothing is claimed about the edge, and nothing is to save', async () => {
  const f = open()
  expect(await screen.findByText('Off')).toBeInTheDocument()
  expect(screen.getByLabelText('Enable remote access')).not.toBeChecked()
  expect(screen.getByLabelText('Listen address')).toHaveValue('192.168.1.20')
  expect(screen.getByLabelText('Port')).toHaveValue('9444')
  expect(screen.getByText('No edge address is set.')).toBeInTheDocument()
  expect(screen.getByLabelText('Allow public addresses')).not.toBeChecked()
  expect(screen.queryByText(SHOWN)).not.toBeInTheDocument()
  expect(screen.getByText(/Turn remote access on and save to get the command/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  expect(sentCount(f, PUT)).toBe(0)
})

test('the plain HTTP hop is warned about beside the public address checkbox', async () => {
  open()
  const box = await screen.findByLabelText('Allow public addresses')
  expect(box).toHaveAccessibleDescription(/plain HTTP/)
})

test('no suggestion leaves the address empty and says to enter one', async () => {
  open({ [GET]: res(status({ suggested_bind: null })) })
  expect(await screen.findByLabelText('Listen address')).toHaveValue('')
})

test('no panel host name yet is said, and a placeholder hint is flagged', async () => {
  open({ [GET]: res(on({ hosts: [], route_hints: ['hull routes add <name> http://192.168.1.20:9444 --auth sso'] })) })
  expect(await screen.findByText(/No panel host name is set yet/)).toBeInTheDocument()
  expect(screen.getByText('Replace the parts in angle brackets before you run it.')).toBeInTheDocument()
})

test('enabling sends one partial body with the whole remote_access object, then reads the status again', async () => {
  const f = open({ [PUT]: stored({ enabled: true, bind: '192.168.1.20', port: 9444, allow: ['192.168.1.1'], allow_public: false }) })
  await screen.findByText('Off')
  fireEvent.click(screen.getByLabelText('Enable remote access'))
  addEdge(' 192.168.1.1 ')
  expect(rows()).toHaveLength(1)
  expect(sentCount(f, PUT)).toBe(0)
  save()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(body(f)).toEqual({ remote_access: { enabled: true, bind: '192.168.1.20', port: 9444, allow: ['192.168.1.1'], allow_public: false } })
  expect(sent(f, PUT)?.method).toBe('PUT')
  await waitFor(() => expect(sentCount(f, GET)).toBe(2))
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
})

test('the status after a save is the one the API reports, not what was typed', async () => {
  let reads = 0
  open({
    [GET]: (() => (reads++ === 0 ? res(status()) : res(on()))) as never,
    [PUT]: stored({ enabled: true, bind: '192.168.1.20', port: 9444, allow: ['192.168.1.1'], allow_public: false }),
  })
  await screen.findByText('Off')
  fireEvent.click(screen.getByLabelText('Enable remote access'))
  addEdge('192.168.1.1')
  save()
  expect(await screen.findByText('Listening on 192.168.1.20:9444')).toBeInTheDocument()
  expect(await screen.findByText(SHOWN)).toBeInTheDocument()
})

test('turning it off keeps the address, port and edge addresses in the body', async () => {
  const f = open({
    [GET]: res(on({ port: 9555 })),
    [PUT]: stored({ enabled: false, bind: '192.168.1.20', port: 9555, allow: ['192.168.1.1'], allow_public: false }),
  })
  await screen.findByText('Listening on 192.168.1.20:9555')
  fireEvent.click(screen.getByLabelText('Enable remote access'))
  save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ remote_access: { enabled: false, bind: '192.168.1.20', port: 9555, allow: ['192.168.1.1'], allow_public: false } })
})

test('while it is off, the form can be prepared and an empty address is sent as null', async () => {
  const f = open({ [GET]: res(status({ suggested_bind: null })), [PUT]: stored({ enabled: false, bind: null, port: 9500, allow: [], allow_public: false }) })
  await screen.findByText('Off')
  typeIn('Port', '9500')
  save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ remote_access: { enabled: false, bind: null, port: 9500, allow: [], allow_public: false } })
})

test('Remove drops an edge address, and an address typed but not added is saved with the list', async () => {
  const f = open({
    [GET]: res(on({ allow: ['192.168.1.1', '192.168.1.2'] })),
    [PUT]: stored({ enabled: true, bind: '192.168.1.20', port: 9444, allow: ['192.168.1.2', '192.168.1.3'], allow_public: false }),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  fireEvent.click(screen.getByRole('button', { name: 'Remove 192.168.1.1' }))
  typeIn('New edge address', '192.168.1.3')
  fireEvent.blur(screen.getByLabelText('New edge address')) // the click on Save leaves the field
  save()
  await screen.findByText('Saved.')
  expect(body(f).remote_access.allow).toEqual(['192.168.1.2', '192.168.1.3'])
})

test('Enter in the address box adds it like the Add button', async () => {
  open()
  await screen.findByText('Off')
  typeIn('New edge address', '10.0.0.5')
  fireEvent.keyDown(screen.getByLabelText('New edge address'), { key: 'Enter' })
  expect(rows().map((r) => r.textContent)).toEqual(['10.0.0.5Remove'])
  expect(screen.getByLabelText('New edge address')).toHaveValue('')
})

test.each([
  ['not an address', 'edge.example.com', /Enter an IPv4 address such as 192\.168\.1\.20/],
  ['an octet above 255', '192.168.1.256', /Enter an IPv4 address/],
  ['an IPv6 address', '2001:db8::1', /Enter an IPv4 address/],
  ['loopback', '127.0.0.1', /Use a unicast address/],
  ['multicast', '224.0.0.1', /Use a unicast address/],
  ['an address already listed', '192.168.1.1', /192\.168\.1\.1 is already in the list/],
  ['nothing', '', /Enter an IPv4 address/],
])('an edge address that is %s is refused without changing the list or sending anything', async (_name, value, message) => {
  const f = open({ [GET]: res(on()) })
  await screen.findByText('Listening on 192.168.1.20:9444')
  addEdge(value)
  expect(screen.getByRole('alert')).toHaveTextContent(message)
  expect(screen.getByLabelText('New edge address')).toBeInvalid()
  expect(rows()).toHaveLength(1)
  expect(sentCount(f, PUT)).toBe(0)
  typeIn('New edge address', '192.168.1.9') // typing again clears the message
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('a seventeenth edge address is refused', async () => {
  const full = Array.from({ length: 16 }, (_, i) => `192.168.1.${i + 1}`)
  open({ [GET]: res(on({ allow: full })) })
  await screen.findByText('192.168.1.16')
  addEdge('192.168.2.1')
  expect(screen.getByRole('alert')).toHaveTextContent('At most 16 entries.')
  expect(rows()).toHaveLength(16)
})

test.each([
  ['an empty listen address when enabled', { bind: '' }, 'Listen address', /Enter the LAN address StackHull should listen on/],
  ['a listen address that is not an address', { bind: 'lan.local' }, 'Listen address', /Enter an IPv4 address/],
  ['a public listen address', { bind: '203.0.113.9' }, 'Listen address', /203\.0\.113\.9 is not a private address\. .*Allow public addresses/],
  ['a link-local listen address', { bind: '169.254.1.5' }, 'Listen address', /not a link-local one/],
  ['a port below 1024', { port: '80' }, 'Port', /Enter a port from 1024 to 65535/],
  ['a port above 65535', { port: '70000' }, 'Port', /Enter a port from 1024 to 65535/],
  ['a port that is not a number', { port: '94x4' }, 'Port', /Enter a port from 1024 to 65535/],
  ['an empty port', { port: '' }, 'Port', /Enter a port/],
  ['the listen address as an edge', { bind: '192.168.1.1' }, 'New edge address', /own address cannot be an edge/],
])('%s is shown beside its field and nothing is sent', async (_name, change, field, message) => {
  const f = open({ [GET]: res(on()) })
  await screen.findByText('Listening on 192.168.1.20:9444')
  if ('bind' in change) typeIn('Listen address', change.bind as string)
  if ('port' in change) typeIn('Port', change.port as string)
  save()
  await alertSays(message)
  const target = field === 'New edge address' ? screen.getByRole('list', { name: 'Allowed edge addresses' }) : screen.getByLabelText(field)
  expect(target).toBeInTheDocument()
  expect(sentCount(f, PUT)).toBe(0)
  expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
})

test('turning it on with no edge address is refused, and a public edge address needs the checkbox', async () => {
  const f = open({ [PUT]: stored({ enabled: true, bind: '192.168.1.20', port: 9444, allow: ['203.0.113.7'], allow_public: true }) })
  await screen.findByText('Off')
  fireEvent.click(screen.getByLabelText('Enable remote access'))
  save()
  await alertSays('Add at least one edge address.')
  expect(sentCount(f, PUT)).toBe(0)

  addEdge('203.0.113.7')
  save()
  await alertSays(/203\.0\.113\.7 is not private\. .*Allow public addresses/)
  expect(sentCount(f, PUT)).toBe(0)

  fireEvent.click(screen.getByLabelText('Allow public addresses'))
  save()
  await screen.findByText('Saved.')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(body(f).remote_access).toEqual({ enabled: true, bind: '192.168.1.20', port: 9444, allow: ['203.0.113.7'], allow_public: true })
})

test("the API's field messages are shown beside the field they name, and the typed form is kept", async () => {
  open({
    [GET]: res(on()),
    [PUT]: res({
      code: 'validation_error', message: 'invalid edge settings',
      detail: { errors: [{ loc: ['remote_access'], msg: 'Value error, remote_access.allow: an address is listed twice', type: 'value_error' }] },
    }, 422),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  addEdge('192.168.1.2')
  save()
  await alertSays('an address is listed twice')
  const field = document.getElementById('edge-addresses-error')
  expect(field).toHaveTextContent('an address is listed twice')
  expect(field).not.toHaveTextContent('remote_access.allow:')
  expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
  expect(rows()).toHaveLength(2)
  expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
})

test('a port the API rejects shows under Port', async () => {
  open({
    [GET]: res(on()),
    [PUT]: res({ code: 'validation_error', message: 'invalid edge settings', detail: { errors: [
      { loc: ['remote_access', 'port'], msg: 'Input should be less than or equal to 65535', type: 'less_than_equal' },
    ] } }, 422),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  typeIn('Port', '9445')
  save()
  await alertSays('Input should be less than or equal to 65535')
  expect(screen.getByLabelText('Port')).toBeInvalid()
})

test("a clash the API finds with this host's own ports and networks shows under the field it names", async () => {
  open({
    [GET]: res(on()),
    [PUT]: res({ code: 'validation_error', message: "edge.remote_access: port 8080 is the manager's own port", detail: { fields: ['remote_access'] } }, 422),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  typeIn('Port', '8080')
  save()
  await alertSays("port 8080 is the manager's own port")
  expect(screen.getByLabelText('Port')).toBeInvalid()
  expect(screen.getByLabelText('Listen address')).not.toBeInvalid()
})

test('a bind clash shows under Listen address', async () => {
  open({
    [GET]: res(on()),
    [PUT]: res({ code: 'validation_error', message: 'edge.remote_access: 172.17.0.1 is a Docker bridge address (docker0), not a LAN address', detail: { fields: ['remote_access'] } }, 422),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  typeIn('Listen address', '172.17.0.1')
  save()
  await alertSays('is a Docker bridge address')
  expect(screen.getByLabelText('Listen address')).toBeInvalid()
})

test('a refusal without field detail is an alert with the API message', async () => {
  open({
    [GET]: res(on()),
    [PUT]: res({ code: 'internal', message: 'could not write the settings' }, 500),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  fireEvent.click(screen.getByLabelText('Enable remote access'))
  save()
  await alertSays('could not write the settings')
  expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
})

test('a stale sign-in asks for the password, then sends the same body again', async () => {
  const requestReauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: () => {}, requestReauth })
  let reauthed = false
  requestReauth.mockImplementation(async () => { reauthed = true; return true })
  const f = open({
    [GET]: res(on()),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null, totp_enabled: false }),
    [PUT]: () => (reauthed
      ? stored({ enabled: false, bind: '192.168.1.20', port: 9444, allow: ['192.168.1.1'], allow_public: false })
      : res({ code: 'reauth_required', message: 'Confirm your password' }, 403)),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  fireEvent.click(screen.getByLabelText('Enable remote access'))
  save()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(requestReauth).toHaveBeenCalledTimes(1)
  expect(sentCount(f, PUT)).toBe(2)
  expect(JSON.parse(String(f.mock.calls.filter((c) => c[0] === '/api/settings/edge' && c[1]?.method === 'PUT')[1]?.[1]?.body)))
    .toEqual({ remote_access: { enabled: false, bind: '192.168.1.20', port: 9444, allow: ['192.168.1.1'], allow_public: false } })
})

test('cancelling the password prompt is shown, keeps the form and sends nothing more', async () => {
  const requestReauth = vi.fn(async () => false)
  configureClient({ onUnauthorized: () => {}, requestReauth })
  const f = open({
    [GET]: res(on()),
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null, totp_enabled: false }),
    [PUT]: res({ code: 'reauth_required', message: 'Confirm your password' }, 403),
  })
  await screen.findByText('Listening on 192.168.1.20:9444')
  fireEvent.click(screen.getByLabelText('Enable remote access'))
  save()
  await alertSays('Re-authentication was cancelled')
  expect(sentCount(f, PUT)).toBe(1)
  expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
  expect(screen.getByLabelText('Enable remote access')).not.toBeChecked()
  expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
})

test('a read-only setting is disabled everywhere and says why', async () => {
  const f = open({ [GET]: res(on()), 'GET /api/settings/edge': settings({ remote_access: 'Set by the operator in the environment.' }) })
  await screen.findByText('Listening on 192.168.1.20:9444')
  expect(await screen.findByRole('note')).toHaveTextContent('Set by the operator in the environment.')
  for (const name of ['Enable remote access', 'Listen address', 'Port', 'New edge address', 'Allow public addresses']) {
    expect(screen.getByLabelText(name)).toBeDisabled()
  }
  expect(screen.getByRole('button', { name: 'Add edge address' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Remove 192.168.1.1' })).toBeDisabled()
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  expect(sentCount(f, PUT)).toBe(0)
})

test('another field being read-only does not lock the card', async () => {
  open({ [GET]: res(on()), 'GET /api/settings/edge': settings({ domain: 'Locked.' }) })
  await screen.findByText('Listening on 192.168.1.20:9444')
  expect(screen.getByLabelText('Listen address')).toBeEnabled()
  expect(screen.queryByRole('note')).not.toBeInTheDocument()
})

test('Copy puts the whole route command on the clipboard and says so', async () => {
  const writeText = vi.fn(async () => undefined)
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  open({ [GET]: res(on()) })
  fireEvent.click(await screen.findByRole('button', { name: `Copy command: ${SHOWN}` }))
  expect(await screen.findByText('Copied.')).toBeInTheDocument()
  expect(writeText).toHaveBeenCalledWith(HINT)
})

test('a clipboard that refuses says to copy by hand', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => { throw new Error('denied') }) } })
  open({ [GET]: res(on()) })
  fireEvent.click(await screen.findByRole('button', { name: `Copy command: ${SHOWN}` }))
  expect(await screen.findByText('Could not copy; select the text and copy it by hand.')).toBeInTheDocument()
})

test('Check again reads the status once more', async () => {
  const f = open()
  await screen.findByText('Off')
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
  await vi.waitFor(() => expect(sentCount(f, GET)).toBe(2))
})

test('a failed status read is an alert and shows no form', async () => {
  open({ [GET]: res({ code: 'internal', message: 'the status is unreadable' }, 500) })
  await alertSays('the status is unreadable')
  expect(screen.queryByLabelText('Listen address')).not.toBeInTheDocument()
})

test('until the edge settings are there nothing can be edited; when they fail, the page says so and stays locked', async () => {
  const edge = held(res({ code: 'internal', message: 'the settings are unreadable' }, 500))
  const f = open({ 'GET /api/settings/edge': edge.route as never })
  expect(await screen.findByText('Off')).toBeInTheDocument()
  expect(screen.queryByLabelText('Listen address')).toBeNull()
  await edge.answer()
  expect(screen.getByRole('alert')).toHaveTextContent('the settings are unreadable')
  for (const name of ['Enable remote access', 'Listen address', 'Port', 'New edge address', 'Allow public addresses']) {
    expect(screen.getByLabelText(name), name).toBeDisabled()
  }
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
  await waitFor(() => expect(sentCount(f, 'GET /api/settings/edge')).toBe(2))
  await edge.answer(settings())
  await waitFor(() => expect(screen.getByLabelText('Listen address')).toBeEnabled())
  expect(screen.queryByRole('alert')).toBeNull()
})

test('Add on the empty field does not hold the save back; Discard clears a typed address and its error', async () => {
  const f = open({ [GET]: res(on()), [PUT]: stored({ enabled: true, bind: '192.168.1.20', port: 9500, allow: ['192.168.1.1'], allow_public: false }) })
  await screen.findByText('Listening on 192.168.1.20:9444')
  typeIn('Port', '9600')
  addEdge('nope')
  save()
  await alertSays(/Enter an IPv4 address/)
  expect(sentCount(f, PUT)).toBe(0)
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
  expect(screen.getByLabelText('New edge address')).toHaveValue('')
  expect(screen.queryByRole('alert')).toBeNull()
  typeIn('Port', '9500')
  addEdge('')
  save()
  await screen.findByText('Saved.')
  expect(body(f).remote_access.port).toBe(9500)
})
