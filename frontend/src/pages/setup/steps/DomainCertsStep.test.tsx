import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubEventSource, stubFetch } from '../../../test/helpers'
import { renderAt } from '../../../test/render'
import { check, emitOn, stepProps } from '../../../test/stepProps'
import { DomainCertsStep, DomainCertsSummary } from './DomainCertsStep'
import { Wizard } from '../Wizard'
import { STEPS } from '../steps'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const edge = (over = {}) => res({
  values: { domain: null, domain_skipped: false, http_port: 8080, https_port: 443, panel_host: 'hull', ...over },
  read_only: [],
})
const certsCfg = (over = {}) => res({
  values: { challenge: null, email: null, staging: true, wildcard: false, consumers: [], ...over },
  read_only: [],
})
const status = (set = false) => res({ certs: [], last_check: null, next_check: null, cloudflare_set: set })
const base = (extra = {}) => ({
  'GET /api/settings/edge': edge(),
  'GET /api/settings/certs': certsCfg(),
  'GET /api/certs/status': status(),
  'GET /api/dns/verify': res({ dnssec: 'secure', tlsa: 'unknown', tlsa_records: 0, current_pin_live: null, next_pin_live: null }),
  'PUT /api/settings/edge': res({}),
  'PUT /api/settings/certs': res({}),
  ...extra,
})

test('the registry has the step after network and before updates/apps, complete once a domain choice exists', () => {
  const ids = STEPS.map((s) => s.id)
  expect(ids.indexOf('domain-certs')).toBe(ids.indexOf('network') + 1)
  expect(ids.indexOf('role')).toBe(ids.indexOf('domain-certs') + 1)
  expect(ids.indexOf('updates')).toBe(ids.indexOf('role') + 1)
  expect(ids.indexOf('apps')).toBe(ids.indexOf('updates') + 1)
  const s = STEPS[ids.indexOf('domain-certs')]
  const done = { admin: true, storage: true, network: true, install_live: false }
  expect(s.isComplete({ ...done, domain: false })).toBe(false)
  expect(s.isComplete({ ...done, domain: true })).toBe(true)
})

test('a reload with the network created but no domain choice resumes at the step', async () => {
  stubFetch(base({ 'GET /api/system/setup': res({ admin: true, storage: true, network: true, domain: false }) }))
  renderAt(<Wizard />, '/setup', '/setup')
  expect(await screen.findByRole('radio', { name: 'No domain for now (LAN only)' })).toBeInTheDocument()
  expect(screen.getByText('Domain & certs', { selector: '[aria-current="step"]' })).toBeInTheDocument()
})

test('No domain for now sets domain_skipped and continues', async () => {
  const f = stubFetch(base())
  const p = stepProps()
  renderAt(<DomainCertsStep {...p} />, '/setup')
  await userEvent.click(screen.getByRole('radio', { name: 'No domain for now (LAN only)' }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  const init = sent(f, 'PUT /api/settings/edge')
  expect(JSON.parse(init?.body as string)).toEqual({ domain_skipped: true })
  expect(init?.headers['X-CSRF-Token']).toBe('tok')
  render(<DomainCertsSummary shared={p.shared} />)
  expect(screen.getByText('No domain.')).toBeInTheDocument()
})

test('staging is on, wildcard waits for DNS-01, and HTTP-01 shows the configured port', async () => {
  stubFetch(base())
  renderAt(<DomainCertsStep {...stepProps()} />, '/setup')
  expect(await screen.findByRole('checkbox', { name: 'Staging' })).toBeChecked()
  expect(screen.getByText(/Use staging until the setup works; production has rate limits/)).toBeInTheDocument()
  expect(screen.getByText(/port 80 must reach this host's port 8080/)).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Wildcard (legacy shared certificate)' })).toBeDisabled()
  expect(screen.queryByLabelText('Cloudflare API token')).toBeNull()
  await userEvent.click(screen.getByRole('radio', { name: 'Cloudflare DNS-01' }))
  expect(screen.getByRole('checkbox', { name: 'Wildcard (legacy shared certificate)' })).toBeEnabled()
  expect(screen.queryByText(/port 80 must reach/)).toBeNull()
})

test('the token is a write-only password field, cleared after save, and never stored in the browser', async () => {
  const setItem = vi.spyOn(Storage.prototype, 'setItem')
  const f = stubFetch(base({
    'PUT /api/certs/cloudflare-token': res(undefined, 204),
    'POST /api/certs/issue': res({ job_id: 7 }, 202),
  }))
  renderAt(<DomainCertsStep {...stepProps()} />, '/setup')
  await userEvent.click(await screen.findByRole('radio', { name: 'Cloudflare DNS-01' }))
  const tok = screen.getByLabelText('Cloudflare API token')
  expect(tok).toHaveAttribute('type', 'password')
  await userEvent.type(screen.getByLabelText('Domain'), 'example.com')
  await userEvent.type(tok, 'fake-token-123')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('region', { name: 'Job 7' })
  expect(tok).toHaveValue('')
  const put = sent(f, 'PUT /api/certs/cloudflare-token')
  expect(JSON.parse(put?.body as string)).toEqual({ token: 'fake-token-123' })
  expect(put?.headers['X-CSRF-Token']).toBe('tok')
  expect(JSON.parse(sent(f, 'PUT /api/settings/edge')?.body as string)).toEqual({ domain: 'example.com', panel_host: 'hull' })
  expect(sent(f, 'PUT /api/settings/certs')?.headers['X-CSRF-Token']).toBe('tok')
  expect(sent(f, 'POST /api/certs/issue')?.headers['X-CSRF-Token']).toBe('tok')
  expect(setItem).not.toHaveBeenCalled()
  expect(document.body.innerHTML).not.toContain('fake-token-123')
})

test('a stored token shows as stored', async () => {
  stubFetch(base({ 'GET /api/certs/status': status(true), 'GET /api/settings/certs': certsCfg({ challenge: 'dns01_cloudflare' }) }))
  renderAt(<DomainCertsStep {...stepProps()} />, '/setup')
  expect(await screen.findByLabelText(/Cloudflare API token/)).toHaveAttribute('placeholder', 'stored')
})

test('Check DNS saves, then lists the preflight results', async () => {
  const f = stubFetch(base({
    'POST /api/certs/preflight': res([check('certs.http_port', 'fail', { hint: 'forward port 80' }), check('dns.a')]),
  }))
  renderAt(<DomainCertsStep {...stepProps()} />, '/setup')
  await userEvent.type(await screen.findByLabelText('Domain'), 'example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Check DNS' }))
  const list = await screen.findByRole('list', { name: 'DNS checks' })
  expect(list).toHaveTextContent('certs.http_port: fail, certs.http_port summary (forward port 80)')
  expect(list).toHaveTextContent('dns.a: ok')
  expect(list).toHaveTextContent('dnssec: ok, DNSSEC validates on a public resolver (live)')
  expect(sent(f, 'PUT /api/settings/edge')).toBeDefined()
  expect(sent(f, 'POST /api/certs/preflight')?.headers['X-CSRF-Token']).toBe('tok')
})

test('a finished issue job moves on and the summary names the certificate', async () => {
  stubFetch(base({ 'POST /api/certs/issue': res({ job_id: 7 }, 202) }))
  const es = stubEventSource()
  const p = stepProps()
  renderAt(<DomainCertsStep {...p} />, '/setup')
  await userEvent.type(await screen.findByLabelText('Domain'), 'example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('region', { name: 'Job 7' })
  await emitOn(es, 0, { type: 'status', status: 'succeeded' })
  await waitFor(() => expect(p.onDone).toHaveBeenCalled())
  render(<DomainCertsSummary shared={p.shared} />)
  expect(screen.getByText(/Domain: example.com; panel https:\/\/hull.example.com; HTTP-01, staging; certificate issued/)).toBeInTheDocument()
})

test('a failed issue job offers Retry and Continue without a certificate', async () => {
  let next = 7
  const f = stubFetch(base({ 'POST /api/certs/issue': () => res({ job_id: next++ }, 202) }))
  const es = stubEventSource()
  const p = stepProps()
  renderAt(<DomainCertsStep {...p} />, '/setup')
  await userEvent.type(await screen.findByLabelText('Domain'), 'example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('region', { name: 'Job 7' })
  await emitOn(es, 0, { type: 'status', status: 'failed' })
  expect(await screen.findByText(/Browsers will warn until one is issued/)).toBeInTheDocument()
  expect(p.onDone).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await waitFor(() => expect(f.mock.calls.filter((c) => c[0] === '/api/certs/issue')).toHaveLength(2))
  await emitOn(es, 1, { type: 'status', status: 'failed' })
  await userEvent.click(await screen.findByRole('button', { name: 'Continue without a certificate' }))
  expect(p.onDone).toHaveBeenCalled()
  render(<DomainCertsSummary shared={p.shared} />)
  expect(screen.getByText(/certificate not issued/)).toBeInTheDocument()
})

test('the DNS provider token is trimmed before it is sent', async () => {
  const f = stubFetch(base({
    'PUT /api/certs/cloudflare-token': res(undefined, 204),
    'POST /api/certs/issue': res({ job_id: 7 }, 202),
  }))
  renderAt(<DomainCertsStep {...stepProps()} />, '/setup')
  await userEvent.click(await screen.findByRole('radio', { name: 'Cloudflare DNS-01' }))
  await userEvent.type(screen.getByLabelText('Domain'), 'example.com')
  await userEvent.type(screen.getByLabelText('Cloudflare API token'), '  test-value-1  ')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  await screen.findByRole('region', { name: 'Job 7' })
  expect(JSON.parse(sent(f, 'PUT /api/certs/cloudflare-token')?.body as string)).toEqual({ token: 'test-value-1' })
})

test('next to Check DNS, the records to create list the panel host explicitly, unproxied', async () => {
  stubFetch(base())
  renderAt(<DomainCertsStep {...stepProps()} />, '/setup')
  expect(screen.queryByLabelText('DNS records to create')).toBeNull()
  await userEvent.type(await screen.findByLabelText('Domain'), 'example.com')
  const box = screen.getByLabelText('DNS records to create')
  const items = [...box.querySelectorAll('li')].map((li) => li.textContent?.replace(/\s+/g, ' '))
  expect(items).toEqual([
    'hull.example.com A your public IPv4', 'hull.example.com AAAA your global IPv6',
  ])
  expect(box).toHaveTextContent('DNS only')
  expect(box).toHaveTextContent('no zone-wide wildcard')
  expect(box).toHaveTextContent('*.<adguard host>.example.com') // AdGuard nested names
  expect(box).toHaveTextContent('unreachable from an IPv4-only client')
})
