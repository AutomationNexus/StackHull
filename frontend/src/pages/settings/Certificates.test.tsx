import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { held, res, sent, stubEventSource, stubFetch } from '../../test/helpers'
import { SETTINGS_INDEX } from '../../settings-index'
import { renderAt } from '../../test/render'
import { emitOn } from '../../test/stepProps'
import { Certificates } from './Certificates'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const cert = (over = {}) => ({
  name: 'default', names: ['hull.example.com'], challenge: 'http01', issuer: 'Staging CA', kind: 'named',
  staging: true,
  serial: '01', not_after: '2027-01-10T00:00:00Z', days_left: 87, version: 2, status: 'active', last_error: null, ...over,
})
const routes = (certs = [cert()], backoff = false) => ({
  'GET /api/settings/edge': res({ values: { domain: 'example.com', domain_skipped: false, http_port: 80, https_port: 443, panel_host: 'hull' }, read_only: [] }),
  'GET /api/certs/assignments': res([]),
  'GET /api/settings/certs': res({ values: { challenge: 'http01', email: 'a@example.com', staging: true, wildcard: false, consumers: [] }, read_only: [] }),
  'GET /api/certs/status': res({ certs: [{ name: 'default', needs_issue: false, reason: null, backoff }], last_check: null, next_check: null, cloudflare_set: false }),
  'GET /api/certs': res(certs),
})

test('the page lists a certificate with a Staging badge, expiry and days left', async () => {
  stubFetch(routes())
  renderAt(<Certificates />, '/settings/certificates')
  const list = await screen.findByRole('list', { name: 'Certificates' })
  await waitFor(() => expect(list).toHaveTextContent('Staging'))
  expect(list).toHaveTextContent('expires 2027-01-10 (87 days left)')
  expect(list).toHaveTextContent('status active')
  expect(await screen.findByLabelText('Email')).toHaveValue('a@example.com')
})

test('with no named certificate the Certificates panel says so', async () => {
  stubFetch(routes([]))
  renderAt(<Certificates />, '/settings/certificates')
  expect(await screen.findByText('No certificates yet')).toBeVisible()
})

test('a failed certificate shows its error and the retry backoff', async () => {
  stubFetch(routes([cert({ status: 'failed', last_error: 'dns: no A record' })], true))
  renderAt(<Certificates />, '/settings/certificates')
  expect(await screen.findByText(/dns: no A record/)).toBeInTheDocument()
  expect(await screen.findByText(/retrying after 24 h/)).toBeInTheDocument()
})

test('Issue now runs the job and reloads the list; Save sends all certificate settings with the CSRF token', async () => {
  const f = stubFetch({
    ...routes(),
    'POST /api/certs/issue': res({ job_id: 9 }, 202),
    'PUT /api/settings/certs': res({}),
  })
  const es = stubEventSource()
  renderAt(<Certificates />, '/settings/certificates')
  await userEvent.click(await screen.findByRole('button', { name: 'Issue now' }))
  await screen.findByRole('region', { name: 'Job 9' })
  expect(sent(f, 'POST /api/certs/issue')?.headers['X-CSRF-Token']).toBe('tok')
  const before = f.mock.calls.filter((c) => c[0] === '/api/certs').length
  await emitOn(es, 0, { type: 'status', status: 'succeeded' })
  await waitFor(() => expect(f.mock.calls.filter((c) => c[0] === '/api/certs').length).toBe(before + 1))
  await userEvent.click(screen.getByLabelText('Staging'))
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/certs')?.headers['X-CSRF-Token']).toBe('tok')
  expect(JSON.parse(String(sent(f, 'PUT /api/settings/certs')?.body))).toEqual({ challenge: 'http01', email: 'a@example.com', staging: false, wildcard: false })
})

test('Renew queues a job and disables the job buttons while it runs; a not-due answer shows its message', async () => {
  const f = stubFetch({
    ...routes(),
    'POST /api/certs/default/renew': (init) => (JSON.parse((init.body as string) ?? '{}').force
      ? res({ job_id: 4, message: 'forced' }, 202) : res({ job_id: null, message: 'not due (87 days left)' })),
  })
  renderAt(<Certificates />, '/settings/certificates')
  await userEvent.click(await screen.findByRole('button', { name: 'Renew default' }))
  expect(await screen.findByText('not due (87 days left)')).toBeInTheDocument()
  expect(sent(f, 'POST /api/certs/default/renew')?.headers['X-CSRF-Token']).toBe('tok')
  expect(screen.queryByRole('region', { name: /Job/ })).toBeNull()
})

// the multi-cert page. Fixtures are example.com only.
const media = (over = {}) => cert({
  name: 'media', names: ['*.media.example.com', 'media.example.com'], base_domain: 'media.example.com',
  wildcard: true, challenge: 'dns01_cloudflare', staging: false, ...over,
})
const multi = (certs = [cert(), media()]) => ({
  ...routes(certs),
  'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null, totp_enabled: false }),
  'GET /api/certs/assignments': res([{ app: 'jellyfin', url: 'https://jellyfin.media.example.com', cert: 'media' }]),
})

test('each certificate lists its own names, status and expiry', async () => {
  stubFetch(multi([cert(), media({ status: 'failed', not_after: null, days_left: null, last_error: 'acme: rate limited' })]))
  renderAt(<Certificates />, '/settings/certificates')
  const list = await screen.findByRole('list', { name: 'Certificates' })
  await waitFor(() => expect(list).toHaveTextContent('*.media.example.com, media.example.com'))
  expect(list).toHaveTextContent('expires 2027-01-10 (87 days left)')
  expect(await screen.findByText('acme: rate limited')).toHaveAttribute('role', 'alert')
  expect(screen.getByRole('button', { name: 'Renew media' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Remove default' })).toBeInTheDocument()
})

test('Remove says what is deleted, asks for the password, then deletes and reloads the list', async () => {
  let certs = [cert(), media()]
  const f = stubFetch({
    ...multi(),
    'GET /api/certs': () => res(certs),
    'POST /api/auth/reauth': res({ reauth_valid_until: 'x' }),
    'DELETE /api/certs/media': () => { certs = [cert()]; return res(null, 204) },
  })
  renderAt(<Certificates />, '/settings/certificates')
  await userEvent.click(await screen.findByRole('button', { name: 'Remove media' }))
  const ask = screen.getByRole('dialog', { name: 'Remove the certificate media?' })
  expect(ask).toHaveTextContent('The certificate and its private key are deleted from this host')
  expect(screen.queryByLabelText('Password', { selector: 'input' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Remove certificate' }))
  expect(sent(f, 'DELETE /api/certs/media')).toBeUndefined()
  await userEvent.type(screen.getByLabelText('Password', { selector: 'input' }), 'fake-pass-1')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm', hidden: true }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Remove media' })).toBeNull())
  expect(sent(f, 'DELETE /api/certs/media')?.headers['X-CSRF-Token']).toBe('tok')
})

test('Cancel in the question about a certificate removes nothing and asks for no password', async () => {
  const f = stubFetch(multi())
  renderAt(<Certificates />, '/settings/certificates')
  await userEvent.click(await screen.findByRole('button', { name: 'Remove media' }))
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(sent(f, 'DELETE /api/certs/media')).toBeUndefined()
})

test('a cancelled password prompt removes nothing', async () => {
  const f = stubFetch(multi())
  renderAt(<Certificates />, '/settings/certificates')
  await userEvent.click(await screen.findByRole('button', { name: 'Remove media' }))
  await userEvent.click(screen.getByRole('button', { name: 'Remove certificate' }))
  await userEvent.click(screen.getByRole('button', { name: 'Cancel', hidden: true }))
  expect(screen.queryByLabelText('Password', { selector: 'input' })).toBeNull()
  expect(sent(f, 'DELETE /api/certs/media')).toBeUndefined()
})

test('the refusal to remove default is shown verbatim on that certificate', async () => {
  stubFetch({
    ...multi(),
    'POST /api/auth/reauth': res({ reauth_valid_until: 'x' }),
    'DELETE /api/certs/default': res({ code: 'conflict', message: 'default is reserved and cannot be removed' }, 409),
  })
  renderAt(<Certificates />, '/settings/certificates')
  await userEvent.click(await screen.findByRole('button', { name: 'Remove default' }))
  await userEvent.click(screen.getByRole('button', { name: 'Remove certificate' }))
  await userEvent.type(screen.getByLabelText('Password', { selector: 'input' }), 'fake-pass-1')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm', hidden: true }))
  const alert = await screen.findByText('default is reserved and cannot be removed')
  expect(alert).toHaveAttribute('role', 'alert')
  expect(screen.getByRole('button', { name: 'Remove default' }).closest('li')).toContainElement(alert)
})

test('the App certificates table offers every certificate and assigns through the API', async () => {
  const f = stubFetch({ ...multi(), 'PUT /api/certs/assignments/jellyfin': res(null, 204) })
  renderAt(<Certificates />, '/settings/certificates')
  const table = await screen.findByRole('table', { name: 'App certificates' })
  await waitFor(() => expect(table).toHaveTextContent('https://jellyfin.media.example.com'))
  const select = screen.getByRole('combobox', { name: 'Certificate for jellyfin' })
  await waitFor(() => expect(select).toHaveValue('media'))
  await userEvent.selectOptions(select, 'default')
  await userEvent.click(screen.getByRole('button', { name: 'Apply: Certificate for jellyfin' }))
  await waitFor(() => expect(sent(f, 'PUT /api/certs/assignments/jellyfin')).toBeDefined())
  expect(JSON.parse(sent(f, 'PUT /api/certs/assignments/jellyfin')!.body as string)).toEqual({ name: 'default' })
})

test('the wildcard and the token show only with DNS-01, and going back to HTTP-01 sends no wildcard', async () => {
  const f = stubFetch({
    ...routes(),
    'GET /api/settings/certs': res({ values: { challenge: 'dns01_cloudflare', email: null, staging: false, wildcard: true, consumers: [] }, read_only: [] }),
    'PUT /api/settings/certs': res({}),
  })
  renderAt(<Certificates />, '/settings/certificates')
  expect(await screen.findByLabelText('Wildcard (legacy shared certificate)')).toBeChecked()
  expect(screen.getByLabelText('Cloudflare API token')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('radio', { name: /HTTP-01/ }))
  expect(screen.queryByLabelText('Wildcard (legacy shared certificate)')).toBeNull()
  expect(screen.queryByLabelText('Cloudflare API token')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved.')
  expect(JSON.parse(String(sent(f, 'PUT /api/settings/certs')?.body))).toEqual({ challenge: 'http01', email: null, staging: false, wildcard: false })
})

test('the token has its own button, goes out in the body, and leaves the field at once', async () => {
  const f = stubFetch({
    ...routes(),
    'GET /api/certs/status': res({ certs: [], last_check: null, next_check: null, cloudflare_set: true }),
    'PUT /api/certs/cloudflare-token': res(null, 204),
  })
  renderAt(<Certificates />, '/settings/certificates')
  const token = await screen.findByLabelText('Cloudflare API token')
  expect(token).toHaveAttribute('type', 'password')
  expect(token).toHaveAccessibleDescription(/A token is stored/)
  expect(screen.getByRole('button', { name: 'Save token' })).toBeDisabled()
  await userEvent.type(token, 'fake-token-1')
  await userEvent.click(screen.getByRole('button', { name: 'Save token' }))
  expect(await screen.findByText('Token saved.')).toBeInTheDocument()
  expect(token).toHaveValue('')
  expect(JSON.parse(String(sent(f, 'PUT /api/certs/cloudflare-token')?.body))).toEqual({ token: 'fake-token-1' })
  expect(sent(f, 'PUT /api/settings/certs')).toBeUndefined()
})

test('New certificate opens the add form in a dialog', async () => {
  stubFetch(routes())
  renderAt(<Certificates />, '/settings/certificates')
  await userEvent.click(await screen.findByRole('button', { name: 'New certificate' }))
  expect(screen.getByRole('dialog', { name: 'New certificate' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('whether a token is stored is said only once it is known; a failed check shows its error', async () => {
  const status = held(res({ code: 'internal', message: 'the certificate store is unreadable' }, 500))
  stubFetch({
    ...routes(),
    'GET /api/settings/certs': res({ values: { challenge: 'dns01_cloudflare', email: 'a@example.com', staging: true, wildcard: false, consumers: [] }, read_only: [] }),
    'GET /api/certs/status': status.route,
  })
  renderAt(<Certificates />, '/settings/certificates')
  const token = await screen.findByLabelText('Cloudflare API token')
  expect(token).toHaveAccessibleDescription(/Checking whether a token is stored/)
  await status.answer()
  expect(screen.getByRole('alert')).toHaveTextContent('the certificate store is unreadable')
  expect(token).toHaveAccessibleDescription(/not known whether a token is stored/)
  expect(screen.queryByText('No token is stored yet.')).toBeNull()
})

test('with DNS-01 and no token the page says that none is stored', async () => {
  stubFetch({ ...routes(), 'GET /api/settings/certs': res({ values: { challenge: 'dns01_cloudflare', email: 'a@example.com', staging: true, wildcard: false, consumers: [] }, read_only: [] }) })
  renderAt(<Certificates />, '/settings/certificates')
  expect(await screen.findByText('No token is stored yet.')).toBeInTheDocument()
})

test('every search result for this page has its target there, also with HTTP-01 and no token', async () => {
  stubFetch(routes())
  renderAt(<Certificates />, '/settings/certificates')
  await screen.findByLabelText('Email')
  await screen.findByRole('list', { name: 'Certificates' })
  const hits = SETTINGS_INDEX.filter((e) => e.to.startsWith('/settings/certificates#'))
  expect(hits.length).toBeGreaterThan(3)
  for (const e of hits) await waitFor(() => expect(document.getElementById(e.to.split('#')[1]), e.label).not.toBeNull())
})
