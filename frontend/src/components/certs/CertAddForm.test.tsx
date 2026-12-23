import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { CertAddForm } from './CertAddForm'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const created = { name: 'media', names: [], base_domain: 'media.example.com', wildcard: true, challenge: 'dns01_cloudflare',
  issuer: null, kind: 'named', staging: true, serial: null, not_after: null, days_left: null, version: 0,
  status: 'pending', last_error: null }

test('adds a DNS-01 wildcard certificate and sends its token in the body, never the URL', async () => {
  const f = stubFetch({
    'POST /api/certs': res(created, 201),
    'PUT /api/certs/cloudflare-token?name=media': res(null, 204),
  })
  const onAdded = vi.fn()
  render(<CertAddForm onAdded={onAdded} onClose={() => {}} />)
  expect(screen.queryByRole('checkbox', { name: 'Wildcard certificate' })).toBeNull()
  expect(screen.queryByLabelText('Cloudflare API token for this certificate')).toBeNull()
  await userEvent.type(screen.getByLabelText('Name'), 'media')
  await userEvent.type(screen.getByLabelText('Base domain'), 'Media.Example.com')
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Challenge' }), 'dns01_cloudflare')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Wildcard certificate' }))
  const token = screen.getByLabelText('Cloudflare API token for this certificate') as HTMLInputElement
  expect(token).toHaveAttribute('type', 'password')
  expect(token.value).toBe('')
  await userEvent.type(token, 'fake-token-123')
  await userEvent.click(screen.getByRole('button', { name: 'Add certificate' }))
  await waitFor(() => expect(onAdded).toHaveBeenCalledTimes(1))
  const add = sent(f, 'POST /api/certs')
  expect(add?.headers['X-CSRF-Token']).toBe('tok')
  expect(JSON.parse(add?.body as string)).toEqual({
    name: 'media', base_domain: 'media.example.com', wildcard: true, challenge: 'dns01_cloudflare',
  })
  const put = sent(f, 'PUT /api/certs/cloudflare-token?name=media')
  expect(JSON.parse(put?.body as string)).toEqual({ token: 'fake-token-123' })
  for (const [url] of f.mock.calls) expect(String(url)).not.toContain('fake-token-123')
  expect(token.value).toBe('')
})

test('an overlap refusal is shown verbatim and nothing is reloaded', async () => {
  const msg = 'media.example.com overlaps certificate default (*.example.com)'
  const f = stubFetch({ 'POST /api/certs': res({ code: 'validation_error', message: msg }, 422) })
  const onAdded = vi.fn()
  render(<CertAddForm onAdded={onAdded} onClose={() => {}} />)
  await userEvent.type(screen.getByLabelText('Name'), 'media')
  await userEvent.type(screen.getByLabelText('Base domain'), 'media.example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Add certificate' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(msg)
  expect(onAdded).not.toHaveBeenCalled()
  expect(JSON.parse(sent(f, 'POST /api/certs')?.body as string)).toEqual({
    name: 'media', base_domain: 'media.example.com', wildcard: false, challenge: 'http01',
  })
  expect(sent(f, 'PUT /api/certs/cloudflare-token?name=media')).toBeUndefined()
})
