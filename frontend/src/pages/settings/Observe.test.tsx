import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { held, res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Observe } from './Observe'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { vi.unstubAllGlobals(); configureClient({ onUnauthorized: () => {}, requestReauth: async () => false }) })

type T = Record<string, unknown>

const node = (over: T = {}): T => ({
  id: 'nas', kind: 'node', address: 'nas.example.com:9100', name: 'Storage box', enabled: true, alerts: true,
  host: null, role: null, site: null, interval_s: null, scheme: 'http', tls_verify: true, metrics_path: '/metrics',
  auth: 'none', auth_user: null, pve_user: null, pve_key_name: null, verify_ssl: true, ...over,
})
const pve = (over: T = {}): T => node({
  id: 'pve1', kind: 'pve', address: '10.0.0.2:8006', name: null, pve_user: 'monitor@pve', pve_key_name: 'stackhull', ...over,
})

const group = (targets: T[], readOnly: string[] = [], interval = 60) =>
  res({
    values: { targets, scrape_interval_s: interval }, read_only: readOnly,
    read_only_reasons: Object.fromEntries(readOnly.map((k) => [k, 'locked by the operator'])),
  })
const rowOf = (t: T, present: boolean) => ({
  id: t.id, kind: t.kind, address: t.address, name: t.name, enabled: t.enabled,
  needs_secret: t.kind === 'pve' || t.auth !== 'none', secret_present: present,
  credential_over_http: t.kind === 'node' && t.scheme === 'http' && t.auth !== 'none',
})
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)?.body as string)

const SETTINGS = 'GET /api/settings/observe'
const ROWS = 'GET /api/observe/targets'
const PUT = 'PUT /api/settings/observe'

test('an empty list says so and offers the add form', async () => {
  stubFetch({ [SETTINGS]: group([]), [ROWS]: res([]) })
  renderAt(<Observe />, '/settings/observe')
  expect(await screen.findByText('No targets yet')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Add target' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 2, name: 'Add a target' })).toBeInTheDocument()
})

test('each target lists its kind, address, labels, state and whether its credential is stored', async () => {
  const nas = node({ host: 'nas-01', role: 'storage', interval_s: 30, alerts: false })
  const basic = node({ id: 'edge', name: null, address: 'edge.example.com:9100', auth: 'basic', auth_user: 'prometheus', enabled: false })
  const proxmox = pve()
  stubFetch({
    [SETTINGS]: group([nas, basic, proxmox]),
    [ROWS]: res([rowOf(nas, false), rowOf(basic, true), rowOf(proxmox, false)]),
  })
  renderAt(<Observe />, '/settings/observe')
  const list = await screen.findByRole('list', { name: 'Observe targets' })
  const items = within(list).getAllByRole('listitem')
  expect(items).toHaveLength(3)

  expect(within(items[0]).getByText('Storage box')).toBeInTheDocument()
  expect(within(items[0]).getByText('Node exporter')).toBeInTheDocument()
  expect(within(items[0]).getByText('nas.example.com:9100')).toBeInTheDocument()
  expect(within(items[0]).getByText('id nas · host nas-01 · role storage · every 30 s · alerts off')).toBeInTheDocument()
  expect(await within(items[0]).findByText('no credential needed')).toBeInTheDocument()

  expect(within(items[1]).getByText('edge')).toBeInTheDocument()
  expect(within(items[1]).getByText('disabled')).toBeInTheDocument()
  expect(within(items[1]).getByText('credential stored')).toBeInTheDocument()

  expect(within(items[2]).getByText('pve1')).toBeInTheDocument()
  expect(within(items[2]).getByText('Proxmox VE')).toBeInTheDocument()
  expect(within(items[2]).getByText('credential missing')).toBeInTheDocument()
  expect(within(items[2]).getByText('No extra labels')).toBeInTheDocument()
})

test('a credential sent over plain HTTP is flagged with a warning; https and no-auth targets are not', async () => {
  const clear = node({ id: 'lab', name: 'Lab', auth: 'bearer' })
  const tls = node({ id: 'edge', name: 'Edge', auth: 'bearer', scheme: 'https' })
  const plain = node()
  stubFetch({ [SETTINGS]: group([clear, tls, plain]), [ROWS]: res([rowOf(clear, true), rowOf(tls, true), rowOf(plain, false)]) })
  renderAt(<Observe />, '/settings/observe')
  const items = within(await screen.findByRole('list', { name: 'Observe targets' })).getAllByRole('listitem')
  await within(items[0]).findByText('credential stored')
  expect(within(items[0]).getByText(/sent over plain HTTP/)).toBeInTheDocument()
  expect(within(items[1]).queryByText(/plain HTTP/)).toBeNull()
  expect(within(items[2]).queryByText(/plain HTTP/)).toBeNull()
})

test('saving a credential after the re-auth window lapsed asks for the password once and retries', async () => {
  const basic = node({ id: 'lab', name: 'Lab', auth: 'basic', auth_user: 'scraper', scheme: 'https' })
  const reauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: () => {}, requestReauth: reauth })
  let puts = 0
  const f = stubFetch({
    [SETTINGS]: group([basic]),
    [ROWS]: res([rowOf(basic, false)]),
    'GET /api/auth/session': res({ reauth_valid_until: null }),
    'PUT /api/observe/targets/lab/secret': () => (++puts === 1
      ? res({ code: 'reauth_required', message: 'password confirmation required' }, 403)
      : res({ target: 'lab', present: true })),
  })
  renderAt(<Observe />, '/settings/observe')
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Credential for Lab'), 'value-for-tests')
  await user.click(screen.getByRole('button', { name: 'Save credential for Lab' }))
  expect(await screen.findByText('Credential saved.')).toBeInTheDocument()
  expect(reauth).toHaveBeenCalledTimes(1)
  expect(sentCount(f, 'PUT /api/observe/targets/lab/secret')).toBe(2)
})

test('adding a node target sends the whole list with the new target, then reloads', async () => {
  let targets: T[] = []
  const f = stubFetch({
    [SETTINGS]: () => group(targets),
    [ROWS]: () => res(targets.map((t) => rowOf(t, false))),
    [PUT]: (init) => { targets = JSON.parse(init.body as string).targets; return group(targets) },
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.type(await screen.findByLabelText('Target id'), 'NAS')
  await userEvent.type(screen.getByLabelText('Address'), 'nas.example.com')
  await userEvent.type(screen.getByLabelText('Name'), 'Storage box')
  await userEvent.click(screen.getByRole('button', { name: 'Add target' }))

  expect(await screen.findByText('Added Storage box.')).toBeInTheDocument()
  expect(body(f, PUT)).toEqual({ targets: [node({ address: 'nas.example.com' })] })
  expect(sent(f, PUT)?.headers['X-CSRF-Token']).toBe('tok')
  expect(await screen.findByRole('list', { name: 'Observe targets' })).toBeInTheDocument()
  expect(sentCount(f, SETTINGS)).toBe(2)
  expect(sentCount(f, ROWS)).toBe(2)
  expect(screen.getByLabelText('Target id')).toHaveValue('') // the form starts over
})

test('the kind decides the fields: a Proxmox target has no node fields and sends none', async () => {
  const f = stubFetch({ [SETTINGS]: group([]), [ROWS]: res([]), [PUT]: group([]) })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.type(await screen.findByLabelText('Target id'), 'pve1')
  await userEvent.type(screen.getByLabelText('Address'), '10.0.0.2')
  // some node values are typed first; switching the kind must not carry them across
  await userEvent.selectOptions(screen.getByLabelText('Authentication'), 'basic')
  await userEvent.type(screen.getByLabelText('User name'), 'prometheus')
  await userEvent.selectOptions(screen.getByLabelText('Kind'), 'pve')

  expect(screen.queryByLabelText('Metrics path')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Authentication')).not.toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Proxmox user'), 'monitor@pve')
  await userEvent.type(screen.getByLabelText('Token id'), 'stackhull')
  await userEvent.click(screen.getByLabelText('Verify the TLS certificate'))
  await userEvent.click(screen.getByRole('button', { name: 'Add target' }))

  await waitFor(() => expect(sent(f, PUT)).toBeDefined())
  expect(body(f, PUT)).toEqual({ targets: [pve({ name: null, address: '10.0.0.2', verify_ssl: false })] })
})

test('basic auth asks for a user; https offers the certificate check and sends the path', async () => {
  const f = stubFetch({ [SETTINGS]: group([]), [ROWS]: res([]), [PUT]: group([]) })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.type(await screen.findByLabelText('Target id'), 'edge')
  await userEvent.type(screen.getByLabelText('Address'), 'edge.example.com')
  expect(screen.queryByLabelText('Verify the TLS certificate')).not.toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Scheme'), 'https')
  await userEvent.click(screen.getByLabelText('Verify the TLS certificate'))
  await userEvent.clear(screen.getByLabelText('Metrics path'))
  await userEvent.type(screen.getByLabelText('Metrics path'), '/node/edge/metrics')
  await userEvent.selectOptions(screen.getByLabelText('Authentication'), 'basic')

  await userEvent.click(screen.getByRole('button', { name: 'Add target' }))
  expect(await screen.findByText('Use 1-64 letters, digits or . _ @ -.')).toBeInTheDocument()
  expect(sent(f, PUT)).toBeUndefined()

  await userEvent.type(screen.getByLabelText('User name'), 'prometheus')
  await userEvent.click(screen.getByRole('button', { name: 'Add target' }))
  await waitFor(() => expect(sent(f, PUT)).toBeDefined())
  expect(body(f, PUT).targets).toEqual([node({
    id: 'edge', name: null, address: 'edge.example.com', scheme: 'https', tls_verify: false,
    metrics_path: '/node/edge/metrics', auth: 'basic', auth_user: 'prometheus',
  })])
})

test('a bad id, address or interval is named on its field before any request', async () => {
  const f = stubFetch({ [SETTINGS]: group([node()]), [ROWS]: res([rowOf(node(), false)]) })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.type(await screen.findByLabelText('Target id'), 'Bad Id')
  await userEvent.type(screen.getByLabelText('Address'), 'http://nas.example.com/metrics')
  await userEvent.type(screen.getByLabelText('Scrape interval for this target (seconds)'), '5')
  await userEvent.click(screen.getByRole('button', { name: 'Add target' }))

  expect(await screen.findByText('Use 1-32 lowercase letters, digits or interior hyphens.')).toBeInTheDocument()
  expect(screen.getByText('Use host or host:port only: no http://, path or spaces.')).toBeInTheDocument()
  expect(screen.getByText('Between 15 and 3600 seconds.')).toBeInTheDocument()
  expect(sent(f, PUT)).toBeUndefined()

  await userEvent.clear(screen.getByLabelText('Target id'))
  await userEvent.type(screen.getByLabelText('Target id'), 'nas')
  await userEvent.click(screen.getByRole('button', { name: 'Add target' }))
  expect(await screen.findByText('That id is already used by another target.')).toBeInTheDocument()
  expect(sent(f, PUT)).toBeUndefined()
})

test('the server’s message for a field is shown on that field', async () => {
  stubFetch({
    [SETTINGS]: group([]), [ROWS]: res([]),
    [PUT]: res({
      code: 'validation', message: 'Invalid request',
      detail: { errors: [{ loc: ['body', 'targets', 0, 'address'], msg: 'the host must be a DNS name or an IP address' }] },
    }, 422),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.type(await screen.findByLabelText('Target id'), 'nas')
  await userEvent.type(screen.getByLabelText('Address'), '999.1.1.1')
  await userEvent.click(screen.getByRole('button', { name: 'Add target' }))
  expect(await screen.findByText('the host must be a DNS name or an IP address')).toBeInTheDocument()
  expect(screen.getByLabelText('Address')).toHaveAttribute('aria-invalid', 'true')
})

test('editing keeps the id, replaces only that target and leaves the others as they are', async () => {
  const nas = node()
  const proxmox = pve()
  const f = stubFetch({
    [SETTINGS]: group([nas, proxmox]), [ROWS]: res([rowOf(nas, false), rowOf(proxmox, true)]),
    [PUT]: group([]),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Edit Storage box' }))

  expect(screen.getByRole('heading', { level: 2, name: 'Edit Storage box' })).toBeInTheDocument()
  expect(screen.getByLabelText('Target id')).toBeDisabled()
  expect(screen.getByLabelText('Target id')).toHaveValue('nas')
  expect(screen.getByLabelText('Address')).toHaveFocus()
  await userEvent.clear(screen.getByLabelText('Address'))
  await userEvent.type(screen.getByLabelText('Address'), '192.168.10.20:9101')
  await userEvent.type(screen.getByLabelText('Role label'), 'storage')
  await userEvent.click(screen.getByRole('button', { name: 'Save target' }))

  expect(await screen.findByText('Saved Storage box.')).toBeInTheDocument()
  expect(body(f, PUT)).toEqual({
    targets: [node({ address: '192.168.10.20:9101', role: 'storage' }), proxmox],
  })
})

test('Cancel leaves an edit without saving', async () => {
  const f = stubFetch({ [SETTINGS]: group([node()]), [ROWS]: res([rowOf(node(), false)]) })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Edit Storage box' }))
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.getByRole('heading', { level: 2, name: 'Add a target' })).toBeInTheDocument()
  expect(sent(f, PUT)).toBeUndefined()
})

test('Remove asks first, Keep changes nothing, and Confirm sends the list without the target', async () => {
  const nas = node()
  const proxmox = pve()
  const f = stubFetch({
    [SETTINGS]: group([nas, proxmox]), [ROWS]: res([rowOf(nas, false), rowOf(proxmox, true)]),
    [PUT]: group([proxmox]),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Remove Storage box' }))
  const dialog = screen.getByRole('alertdialog', { name: 'Remove Storage box?' })
  expect(dialog).toHaveTextContent('Remove Storage box and its stored credential?')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Keep' }))
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  expect(sent(f, PUT)).toBeUndefined()

  await userEvent.click(screen.getByRole('button', { name: 'Remove Storage box' }))
  await userEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Confirm remove' }))
  expect(await screen.findByText('Removed Storage box.')).toBeInTheDocument()
  expect(body(f, PUT)).toEqual({ targets: [proxmox] })
})

test('a refused removal keeps the confirm open with the server’s message', async () => {
  stubFetch({
    [SETTINGS]: group([node()]), [ROWS]: res([rowOf(node(), false)]),
    [PUT]: res({ code: 'conflict', message: 'the target list is locked', detail: null }, 409),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Remove Storage box' }))
  await userEvent.click(screen.getByRole('button', { name: 'Confirm remove' }))
  expect(await screen.findByText('the target list is locked')).toBeInTheDocument()
  expect(screen.getByRole('alertdialog')).toBeInTheDocument()
})

test('a target without a credential has no credential field', async () => {
  stubFetch({ [SETTINGS]: group([node()]), [ROWS]: res([rowOf(node(), false)]) })
  renderAt(<Observe />, '/settings/observe')
  await screen.findByText('Storage box')
  expect(screen.queryByLabelText(/^Credential for/)).not.toBeInTheDocument()
})

test('a credential is sent once, the field empties, and the value never appears on the page', async () => {
  const proxmox = pve()
  let stored = false
  const f = stubFetch({
    [SETTINGS]: group([proxmox]), [ROWS]: () => res([rowOf(proxmox, stored)]),
    'PUT /api/observe/targets/pve1/secret': () => { stored = true; return res({ target: 'pve1', present: true }) },
  })
  renderAt(<Observe />, '/settings/observe')
  const input = await screen.findByLabelText('Credential for pve1')
  expect(input).toHaveAttribute('type', 'password')
  expect(input).toHaveAttribute('autocomplete', 'off')
  expect(await screen.findByText('credential missing')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Save credential for pve1' })).toBeDisabled()
  expect(screen.queryByRole('button', { name: 'Remove credential for pve1' })).not.toBeInTheDocument()

  const value = 'TEST-token-value-1234'
  await userEvent.type(input, value)
  await userEvent.click(screen.getByRole('button', { name: 'Save credential for pve1' }))

  expect(await screen.findByText('Credential saved.')).toBeInTheDocument()
  expect(await screen.findByText('credential stored')).toBeInTheDocument()
  expect(body(f, 'PUT /api/observe/targets/pve1/secret')).toEqual({ value })
  expect(sent(f, 'PUT /api/observe/targets/pve1/secret')?.headers['X-CSRF-Token']).toBe('tok')
  expect(input).toHaveValue('')
  expect(screen.getByRole('button', { name: 'Remove credential for pve1' })).toBeInTheDocument()
  expect(document.body.textContent).not.toContain(value)
  expect(document.body.innerHTML).not.toContain(value)
  // the saved target list was not touched by a credential write
  expect(sent(f, PUT)).toBeUndefined()
})

test('a stored credential is never read back: the field starts empty and offers replace and remove', async () => {
  const basic = node({ auth: 'basic', auth_user: 'prometheus' })
  const f = stubFetch({
    [SETTINGS]: group([basic]), [ROWS]: res([rowOf(basic, true)]),
    'DELETE /api/observe/targets/nas/secret': res({ target: 'nas', present: false, removed: true }),
  })
  renderAt(<Observe />, '/settings/observe')
  const input = await screen.findByLabelText('Credential for Storage box')
  expect(input).toHaveValue('')
  expect(input).toHaveAttribute('placeholder', 'Enter a new value to replace it')
  expect(screen.getByText(/The password for prometheus\./)).toBeInTheDocument()
  expect(await screen.findByText('credential stored')).toBeInTheDocument()

  await userEvent.click(screen.getByRole('button', { name: 'Remove credential for Storage box' }))
  expect(await screen.findByText('Credential removed.')).toBeInTheDocument()
  expect(sent(f, 'DELETE /api/observe/targets/nas/secret')).toBeDefined()
})

test('a credential a header cannot hold is refused on the field, and the server’s refusal is shown verbatim', async () => {
  const proxmox = pve()
  const message = 'not a credential a header can hold'
  const f = stubFetch({
    [SETTINGS]: group([proxmox]), [ROWS]: res([rowOf(proxmox, false)]),
    'PUT /api/observe/targets/pve1/secret': res({ code: 'conflict', message, detail: null }, 409),
  })
  renderAt(<Observe />, '/settings/observe')
  const input = await screen.findByLabelText('Credential for pve1')
  await userEvent.type(input, 'two words')
  await userEvent.click(screen.getByRole('button', { name: 'Save credential for pve1' }))
  expect(await screen.findByText('Use visible ASCII characters without spaces.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/observe/targets/pve1/secret')).toBeUndefined()

  await userEvent.clear(input)
  await userEvent.type(input, 'TEST-token-value')
  await userEvent.click(screen.getByRole('button', { name: 'Save credential for pve1' }))
  expect(await screen.findByText(message)).toBeInTheDocument()
  expect(input).toHaveValue('TEST-token-value') // kept so the operator can fix it
})

test('Check shows a passing result with its detail', async () => {
  const f = stubFetch({
    [SETTINGS]: group([node()]), [ROWS]: res([rowOf(node(), false)]),
    'POST /api/observe/targets/nas/test': res({ ok: true, status: 200, detail: 'metrics were read' }),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Check Storage box' }))
  expect(await screen.findByText('Check passed')).toBeInTheDocument()
  expect(screen.getByText('metrics were read (HTTP 200)')).toBeInTheDocument()
  expect(sent(f, 'POST /api/observe/targets/nas/test')?.headers['X-CSRF-Token']).toBe('tok')
})

test('Check shows a failing result in words, and busy while the probe runs', async () => {
  const pending = held(res({ ok: false, status: 401, detail: 'the target refused the credential (HTTP 401)' }))
  stubFetch({
    [SETTINGS]: group([pve()]), [ROWS]: res([rowOf(pve(), true)]),
    'POST /api/observe/targets/pve1/test': pending.route,
  })
  renderAt(<Observe />, '/settings/observe')
  const button = await screen.findByRole('button', { name: 'Check pve1' })
  await userEvent.click(button)
  await waitFor(() => expect(button).toHaveAttribute('aria-busy', 'true'))
  await pending.answer()
  expect(await screen.findByText('Check failed')).toBeInTheDocument()
  expect(screen.getByText('the target refused the credential (HTTP 401)')).toBeInTheDocument()
  expect(button).not.toHaveAttribute('aria-busy')
})

test('Check with no answer from the server reports the failure and clears the old result', async () => {
  let ok = true
  stubFetch({
    [SETTINGS]: group([node()]), [ROWS]: res([rowOf(node(), false)]),
    'POST /api/observe/targets/nas/test': () => (ok
      ? res({ ok: true, status: 200, detail: 'metrics were read' })
      : res({ code: 'internal', message: 'probe unavailable' }, 500)),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Check Storage box' }))
  expect(await screen.findByText('Check passed')).toBeInTheDocument()
  ok = false
  await userEvent.click(screen.getByRole('button', { name: 'Check Storage box' }))
  expect(await screen.findByText('probe unavailable')).toBeInTheDocument()
  expect(screen.queryByText('Check passed')).not.toBeInTheDocument()
})

test('Sync now reports the queued job with a link to it', async () => {
  const f = stubFetch({
    [SETTINGS]: group([]), [ROWS]: res([]),
    'POST /api/observe/sync': res({ queued: true, job_id: 7 }),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Sync now' }))
  const status = await screen.findByText(/Sync queued/)
  expect(within(status).getByRole('link', { name: 'job 7' })).toHaveAttribute('href', '/jobs/7')
  expect(sent(f, 'POST /api/observe/sync')?.headers['X-CSRF-Token']).toBe('tok')
})

test('Sync now says when one is already queued, and shows a refusal as it is', async () => {
  let queued = false
  stubFetch({
    [SETTINGS]: group([]), [ROWS]: res([]),
    'POST /api/observe/sync': () => (queued
      ? res({ queued: false })
      : res({ code: 'conflict', message: 'prometheus is not installed', detail: null }, 409)),
  })
  renderAt(<Observe />, '/settings/observe')
  await userEvent.click(await screen.findByRole('button', { name: 'Sync now' }))
  expect(await screen.findByText('prometheus is not installed')).toBeInTheDocument()
  queued = true
  await userEvent.click(screen.getByRole('button', { name: 'Sync now' }))
  expect(await screen.findByText('A sync is already queued.')).toBeInTheDocument()
  expect(screen.queryByText('prometheus is not installed')).not.toBeInTheDocument()
})

test('the default interval saves alone and is refused outside 15-3600', async () => {
  const f = stubFetch({ [SETTINGS]: group([node()]), [ROWS]: res([rowOf(node(), false)]), [PUT]: group([node()], [], 120) })
  renderAt(<Observe />, '/settings/observe')
  const input = await screen.findByLabelText('Default scrape interval (seconds)')
  expect(input).toHaveValue(60)
  await userEvent.clear(input)
  await userEvent.type(input, '10')
  await userEvent.click(screen.getByRole('button', { name: 'Save interval' }))
  expect(await screen.findByText('Between 15 and 3600 seconds.')).toBeInTheDocument()
  expect(sent(f, PUT)).toBeUndefined()

  await userEvent.clear(input)
  await userEvent.type(input, '120')
  await userEvent.click(screen.getByRole('button', { name: 'Save interval' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(body(f, PUT)).toEqual({ scrape_interval_s: 120 })
})

test('a locked target list disables editing and says why', async () => {
  stubFetch({ [SETTINGS]: group([node()], ['targets']), [ROWS]: res([rowOf(node(), false)]) })
  renderAt(<Observe />, '/settings/observe')
  expect(await screen.findByText('locked by the operator')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Edit Storage box' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Remove Storage box' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Add target' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Check Storage box' })).toBeEnabled()
})

test('a failed settings read is shown, and a failed credential read leaves the list with an unknown state', async () => {
  stubFetch({
    [SETTINGS]: group([pve()]),
    [ROWS]: res({ code: 'internal', message: 'credential list unavailable' }, 500),
  })
  renderAt(<Observe />, '/settings/observe')
  expect(await screen.findByText('credential list unavailable')).toBeInTheDocument()
  expect(screen.getByText('credential unknown')).toBeInTheDocument()
  expect(screen.getByLabelText('Credential for pve1')).toBeInTheDocument()
})
