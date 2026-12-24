import { fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { NAV } from '../../nav'
import { Domain } from './Domain'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const values = (over = {}) => ({
  domain: 'example.com', domain_skipped: false, http_port: 80, https_port: 443, panel_host: 'hull', panel_hosts: [], panel_proxies: ['192.168.1.20'],
  tcp_entrypoints: { smtp: 25, imaps: 993 }, ...over,
})
const edge = (over = {}, why: Record<string, string> = {}) => res({ values: values(over), read_only: Object.keys(why), read_only_reasons: why, own_route: {} })
const open = (routes = {}) => {
  const status = { state: 'running', reason: null, domain: 'example.com', routed_apps: [], external_routes: 0, ports_blocked: false, http_port: 80, https_port: 443 }
  const f = stubFetch({ 'GET /api/settings/edge': edge(), 'PUT /api/settings/edge': res({}), 'GET /api/edge/status': res(status), ...routes })
  renderAt(<Domain />, '/settings/domain')
  return f
}
const PUT = 'PUT /api/settings/edge'
const body = (f: ReturnType<typeof stubFetch>) => JSON.parse(String(sent(f, PUT)?.body))
const save = () => userEvent.click(screen.getByRole('button', { name: 'Save' }))

test('the Traefik dashboard toggle is off by default, says it restarts Traefik and links External routes', async () => {
  const f = open()
  const box = await screen.findByRole('checkbox', { name: 'Traefik dashboard' })
  expect(box).not.toBeChecked()
  expect(box).toBeEnabled()
  expect(box).toHaveAccessibleDescription(/https:\/\/traefik\.example\.com.*restarts Traefik once/)
  expect(screen.getByRole('link', { name: 'External routes' })).toHaveAttribute('href', '/settings/external-routes')
  await userEvent.click(box)
  expect(sentCount(f, PUT)).toBe(0)
  expect(screen.getByRole('group', { name: 'Unsaved changes' })).toHaveTextContent('Restarts Traefik once.')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved.')
  expect(box).toBeChecked()
  expect(JSON.parse(sent(f, 'PUT /api/settings/edge')?.body as string)).toEqual({ traefik_dashboard: true })
})

test('without a domain the Traefik dashboard toggle is disabled and says it needs one', async () => {
  open({ 'GET /api/settings/edge': edge({ domain: null, domain_skipped: true }) })
  const box = await screen.findByRole('checkbox', { name: 'Traefik dashboard' })
  expect(box).toBeDisabled()
  expect(box).toHaveAccessibleDescription(/Needs a domain/)
})

test('the raw TCP routes toggle is off by default and says what it does to the app', async () => {
  const f = open()
  const box = await screen.findByRole('checkbox', { name: 'Raw TCP routes' })
  expect(box).not.toBeChecked()
  expect(box).toBeEnabled()
  expect(box).toHaveAccessibleDescription(/no StackHull sign-in.*own login.*restarts Traefik once/i)
  await userEvent.click(box)
  expect(sentCount(f, PUT)).toBe(0)
  expect(screen.getByRole('group', { name: 'Unsaved changes' })).toHaveTextContent('Restarts Traefik once.')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved.')
  expect(box).toBeChecked()
  expect(JSON.parse(sent(f, 'PUT /api/settings/edge')?.body as string)).toEqual({ raw_tcp: true })
})

test('without a domain the raw TCP routes toggle is disabled and says it needs one', async () => {
  open({ 'GET /api/settings/edge': edge({ domain: null, domain_skipped: true }) })
  const box = await screen.findByRole('checkbox', { name: 'Raw TCP routes' })
  expect(box).toBeDisabled()
  expect(box).toHaveAccessibleDescription(/Needs a domain/)
})

test('the page shows the DNS records to create for the saved domain', async () => {
  open()
  const box = await screen.findByLabelText('DNS records to create')
  expect(box).toHaveTextContent('hull.example.com A your public IPv4')
  expect(box).toHaveTextContent('hull.example.com AAAA your global IPv6')
  expect(box).toHaveTextContent('no zone-wide wildcard')
  expect(box).toHaveTextContent('DNS only')
})

test('the domain, the certificates and remote access each have an entry in the settings menu', () => {
  for (const [path, label] of [['/settings/domain', 'Domain'], ['/settings/certificates', 'Certificates'], ['/settings/remote-access', 'Remote access']]) {
    expect(NAV).toContainEqual({ path, label, section: 'Settings' })
  }
})

test('several edits go out in one call, normalised, so Traefik restarts once; the server\'s reading is shown', async () => {
  const f = open({ [PUT]: edge({ domain: 'new.example.com', panel_host: 'panel', traefik_dashboard: true }) })
  const box = await screen.findByRole('textbox', { name: 'Domain' })
  await userEvent.clear(box)
  await userEvent.type(box, ' New.Example.com ')
  await userEvent.clear(screen.getByLabelText('Panel host'))
  await userEvent.type(screen.getByLabelText('Panel host'), 'panel')
  expect(screen.getByLabelText('Panel host')).toHaveAccessibleDescription('Panel address: https://panel.new.example.com')
  await userEvent.click(screen.getByLabelText('Traefik dashboard'))
  await save()
  await screen.findByText('Saved.')
  expect(sentCount(f, PUT)).toBe(1)
  expect(body(f)).toEqual({ domain: 'new.example.com', panel_host: 'panel', traefik_dashboard: true })
  expect(box).toHaveValue('new.example.com')
})

test('a domain that was set can\'t be saved empty, and a refused domain shows the message at its field', async () => {
  const f = open({ [PUT]: res({ code: 'validation_error', message: 'invalid edge settings', detail: { errors: [{ loc: ['body', 'domain'], msg: 'not a host name', type: 'value_error' }] } }, 422) })
  const box = await screen.findByRole('textbox', { name: 'Domain' })
  await userEvent.clear(box)
  await save()
  expect(box).toHaveAccessibleDescription(/Enter a domain such as example\.com/)
  expect(sentCount(f, PUT)).toBe(0)
  await userEvent.type(box, 'bad_host')
  await save()
  expect(await screen.findByText('not a host name')).toBeInTheDocument()
  expect(box).toBeInvalid()
  expect(screen.getByText('invalid edge settings')).toBeInTheDocument()
})

test('without a domain the panel lists can still be saved', async () => {
  const f = open({ 'GET /api/settings/edge': edge({ domain: null, domain_skipped: true }) })
  await userEvent.click(await screen.findByRole('button', { name: 'Remove 192.168.1.20' }))
  await save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ panel_proxies: [] })
  expect(screen.getByRole('button', { name: 'Check DNS' })).toBeDisabled()
})

test('a proxy and a host that were typed but not added are saved too; a wrong one holds the save back', async () => {
  const f = open()
  await userEvent.type(await screen.findByLabelText('New panel host'), 'Panel.Example.org.')
  await userEvent.type(screen.getByLabelText('New panel proxy'), 'nope')
  await userEvent.tab()
  await save()
  expect(screen.getByText(/Enter an IPv4 address/)).toBeInTheDocument()
  expect(sentCount(f, PUT)).toBe(0)
  await userEvent.clear(screen.getByLabelText('New panel proxy'))
  await userEvent.type(screen.getByLabelText('New panel proxy'), '10.0.0.5')
  await userEvent.tab()
  await save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ panel_hosts: ['panel.example.org'], panel_proxies: ['192.168.1.20', '10.0.0.5'] })
})

test('a new HTTPS port is checked first and says that the router must follow; a taken port is never sent', async () => {
  let taken = ['sonarr has 8443/tcp']
  const f = open({ 'POST /api/network/ports/check': () => res({ conflicts: taken, suggestion: null }), [PUT]: edge({ https_port: 8443 }) })
  const port = await screen.findByLabelText('HTTPS port')
  expect(port).toHaveAccessibleDescription(/address of the panel and of every app.*router must follow/)
  fireEvent.change(port, { target: { value: '80' } })
  expect(screen.getByRole('group', { name: 'Unsaved changes' })).toHaveTextContent(/change the forward on your router too\. Restarts Traefik once\./)
  await save()
  expect(port).toHaveAccessibleDescription(/Port 80 is the HTTP port/)
  fireEvent.change(port, { target: { value: '8443' } })
  await save()
  await screen.findAllByText(/Port 8443 is in use: sonarr has 8443\/tcp/)
  expect(port).toBeInvalid()
  expect(sentCount(f, PUT)).toBe(0)
  taken = []
  await save()
  await screen.findByText('Saved.')
  expect(JSON.parse(String(sent(f, 'POST /api/network/ports/check')?.body))).toEqual({ port: 8443, proto: 'tcp', family: 'both' })
  expect(body(f)).toEqual({ https_port: 8443 })
})

test('the entry points are sent as the whole map; a wrong one is refused at the list', async () => {
  const f = open({ [PUT]: edge({ tcp_entrypoints: { smtp: 25, git: 2222 } }) })
  const list = await screen.findByRole('list', { name: 'TCP entry points' })
  expect(within(list).getAllByRole('listitem')).toHaveLength(2)
  await userEvent.click(screen.getByRole('button', { name: 'Remove entry point imaps' }))
  await userEvent.click(screen.getByRole('button', { name: 'Add entry point' }))
  await userEvent.type(screen.getByLabelText('Name of entry point 2'), 'git')
  await userEvent.type(screen.getByLabelText('Port of entry point 2'), '25')
  await save()
  expect(await screen.findByText('Port 25 is in the list twice.')).toBeInTheDocument()
  expect(sentCount(f, PUT)).toBe(0)
  await userEvent.clear(screen.getByLabelText('Port of entry point 2'))
  await userEvent.type(screen.getByLabelText('Port of entry point 2'), '2222')
  await save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ tcp_entrypoints: { smtp: 25, git: 2222 } })
})

test('an empty LAN domain is sent as null, and a locked setting is disabled with its reason', async () => {
  const f = open({ 'GET /api/settings/edge': edge({ lan_domain: 'home.example.com' }, { panel_host: 'Set in the environment.' }), [PUT]: edge({ lan_domain: null }) })
  expect(await screen.findByLabelText('Panel host')).toBeDisabled()
  expect(screen.getByLabelText('Panel host')).toHaveAccessibleDescription('Set in the environment.')
  await userEvent.click(screen.getByRole('button', { name: 'Reset LAN domain to default' }))
  await save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ lan_domain: null })
})

test('Check DNS works on the saved domain only: with edits it waits, else the checks show with their hints', async () => {
  open({
    'POST /api/certs/preflight': res([{ id: 'dns.a', status: 'fail', summary: 'no A record', hint: 'create one', data: {} }]),
    'GET /api/dns/verify': res({ code: 'internal', message: 'no resolver' }, 500),
  })
  const button = await screen.findByRole('button', { name: 'Check DNS' })
  await userEvent.type(screen.getByLabelText('Panel host'), 'x')
  expect(button).toBeDisabled()
  expect(screen.getByText(/Save your changes first/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Discard' }))
  await userEvent.click(button)
  expect(await screen.findByText('dns.a: fail, no A record (create one)')).toBeInTheDocument()
})

test('a failed load is an alert', async () => {
  open({ 'GET /api/settings/edge': res({ code: 'internal', message: 'the settings are unreadable' }, 500) })
  expect(await screen.findByRole('alert')).toHaveTextContent('the settings are unreadable')
  expect(screen.queryByLabelText('Domain')).toBeNull()
})

// The server refuses these switches only without a domain, so one that is on must still go off.
test.each([['Raw TCP routes', 'raw_tcp'], ['Traefik dashboard', 'traefik_dashboard']])('without a domain a switch that is on can still be turned off: %s', async (label, key) => {
  const f = open({ 'GET /api/settings/edge': edge({ domain: null, domain_skipped: true, [key]: true }) })
  const box = await screen.findByRole('checkbox', { name: label })
  expect(box).toBeChecked()
  expect(box).toBeEnabled()
  await userEvent.click(box)
  expect(box).toBeDisabled() // and not on again
  await save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ [key]: false })
})

test('Add on an empty list field does not hold the save back', async () => {
  const f = open()
  await userEvent.click(await screen.findByRole('button', { name: 'Add panel proxy' }))
  expect(screen.getByRole('alert')).toHaveTextContent(/Enter an IPv4 address/)
  await userEvent.type(screen.getByLabelText('Panel host'), 'x')
  await save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ panel_host: 'hullx' })
})

test('a wrong entry holds the save back also after another entry is removed; Discard clears it', async () => {
  const f = open()
  await userEvent.type(await screen.findByLabelText('New panel proxy'), 'nope')
  await userEvent.click(screen.getByRole('button', { name: 'Remove 192.168.1.20' }))
  await save()
  expect(sentCount(f, PUT)).toBe(0)
  expect(screen.getByText(/Enter an IPv4 address/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Discard' }))
  expect(screen.getByLabelText('New panel proxy')).toHaveValue('')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByRole('button', { name: 'Remove 192.168.1.20' })).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Panel host'), 'x')
  await save()
  await screen.findByText('Saved.')
  expect(body(f)).toEqual({ panel_host: 'hullx' })
})

test('the edge shows its state on this page, where other messages send people to repair it', async () => {
  open({ 'GET /api/edge/status': res({ state: 'stopped', reason: null, domain: 'example.com', routed_apps: [], external_routes: 0, ports_blocked: false, http_port: 80, https_port: 443 }) })
  const panel = await screen.findByRole('region', { name: 'Edge (Traefik)' })
  expect(await within(panel).findByText('Stopped')).toBeInTheDocument()
  expect(within(panel).getByRole('button', { name: 'Repair edge' })).toBeEnabled()
})

test('after Remove the focus stays in the entry point list, and goes to Add when none is left', async () => {
  open()
  const remove = (name: string) => screen.findByRole('button', { name: `Remove entry point ${name}` })
  await userEvent.click(await screen.findByRole('button', { name: 'Add entry point' }))
  await userEvent.type(screen.getByLabelText('Name of entry point 3'), 'git')
  await userEvent.click(await remove('smtp'))
  expect(await remove('imaps')).toHaveFocus()
  await userEvent.click(await remove('git'))
  expect(await remove('imaps')).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  expect(screen.getByRole('button', { name: 'Add entry point' })).toHaveFocus()
})
