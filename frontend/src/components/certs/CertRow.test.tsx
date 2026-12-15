import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { res, stubFetch } from '../../test/helpers'
import { CertRow } from './CertRow'

afterEach(() => vi.unstubAllGlobals())

const cert = (over = {}) => ({
  name: 'media', names: ['*.media.example.com', 'media.example.com'], base_domain: 'media.example.com', wildcard: true,
  challenge: 'dns01_cloudflare', issuer: null, kind: 'named' as const, staging: false, serial: null, not_after: null,
  days_left: null,
  version: 0, status: 'pending' as const, last_error: null, ...over,
})
const row = (over = {}, props = {}) => render(
  <ul aria-label="Certificates">
    <CertRow cert={cert(over)} busy={false} onRenew={vi.fn()} onRemove={vi.fn()} {...props} />
  </ul>,
)

test('a pending certificate shows why the daily check will not issue it', () => {
  row({ names: [] }, { check: { name: 'media', needs_issue: true, reason: 'no names: nothing is assigned', backoff: false } })
  expect(screen.getByRole('list', { name: 'Certificates' })).toHaveTextContent('not issued')
  expect(screen.getByText('No names yet')).toBeInTheDocument()
  expect(screen.getByText(/no names: nothing is assigned/)).toBeInTheDocument()
})

test('a per-cert error is shown on the row, an alert only while the certificate is failed', () => {
  const { unmount } = row({ status: 'failed', last_error: 'dns: no TXT record for _acme-challenge.media.example.com' })
  expect(screen.getByRole('alert')).toHaveTextContent('dns: no TXT record')
  unmount()
  row({ status: 'active', last_error: 'dns: an older failure' })
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByText('Last error: dns: an older failure')).toBeInTheDocument()
})

test('Remove and Renew hand the name up; Remove is offered even for default', async () => {
  const onRemove = vi.fn()
  const onRenew = vi.fn()
  row({ name: 'default', base_domain: null }, { onRemove, onRenew })
  await userEvent.click(screen.getByRole('button', { name: 'Remove default' }))
  await userEvent.click(screen.getByRole('button', { name: 'Renew default' }))
  expect(onRemove).toHaveBeenCalledWith('default')
  expect(onRenew).toHaveBeenCalledWith('default')
})

test('a per-host certificate hides Remove and shows no scope of its own', () => {
  const { unmount } = row({ name: 'media.example.com', kind: 'host', base_domain: null, wildcard: false, names: ['media.example.com'] })
  expect(screen.queryByRole('button', { name: /Remove/ })).toBeNull()
  expect(screen.getByRole('button', { name: 'Renew media.example.com' })).toBeInTheDocument()
  expect(screen.getByRole('list', { name: 'Certificates' })).not.toHaveTextContent(/for /)
  unmount()
  // even a host row that still carried a base domain is not shown with a scope
  row({ name: 'media.example.com', kind: 'host', base_domain: 'example.com', wildcard: false, names: ['media.example.com'] })
  expect(screen.getByRole('list', { name: 'Certificates' })).not.toHaveTextContent(/for example\.com/)
})

test('Verify lists what each endpoint serves', async () => {
  stubFetch({
    'GET /api/certs/media/verify': res([
      { endpoint: 'edge 443', served: 'aa', expected: 'aa', state: 'ok' },
      { endpoint: 'plex 32400', served: 'bb', expected: 'aa', state: 'mismatch' },
    ]),
  })
  row()
  await userEvent.click(screen.getByRole('button', { name: 'Verify media' }))
  const list = await screen.findByRole('list', { name: 'Verify media' })
  expect(list).toHaveTextContent('edge 443: ok')
  expect(list).toHaveTextContent('plex 32400: mismatch (serves bb, expected aa)')
})

test('a refused verify is shown verbatim', async () => {
  stubFetch({ 'GET /api/certs/media/verify': res({ code: 'not_found', message: 'certificate media does not exist' }, 404) })
  row()
  await userEvent.click(screen.getByRole('button', { name: 'Verify media' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('certificate media does not exist')
})
