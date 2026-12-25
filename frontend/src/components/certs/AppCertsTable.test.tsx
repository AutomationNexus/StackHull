import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { AppCertsTable } from './AppCertsTable'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const rows = [
  { app: 'jellyfin', url: 'https://jellyfin.example.com', cert: 'default' },
  { app: 'plex', url: 'https://plex.example.com', cert: 'default' },
]

test('offers default and every named certificate, and assigns with the CSRF token', async () => {
  const f = stubFetch({ 'PUT /api/certs/assignments/jellyfin': res(null, 204) })
  const onChanged = vi.fn()
  render(<AppCertsTable rows={rows} certs={['media']} onChanged={onChanged} />)
  const select = screen.getByRole('combobox', { name: 'Certificate for jellyfin' })
  expect([...(select as HTMLSelectElement).options].map((o) => o.value)).toEqual(['default', 'media'])
  await userEvent.selectOptions(select, 'media')
  expect(sent(f, 'PUT /api/certs/assignments/jellyfin')).toBeUndefined() // choosing alone changes nothing
  await userEvent.click(screen.getByRole('button', { name: 'Apply: Certificate for jellyfin' }))
  await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
  const init = sent(f, 'PUT /api/certs/assignments/jellyfin')
  expect(init?.headers['X-CSRF-Token']).toBe('tok')
  expect(JSON.parse(init?.body as string)).toEqual({ name: 'media' })
})

test('a refused assignment shows the server message verbatim and keeps the served certificate', async () => {
  const msg = 'plex is a certificate consumer and must stay on default'
  stubFetch({ 'PUT /api/certs/assignments/plex': res({ code: 'validation_error', message: msg }, 422) })
  const onChanged = vi.fn()
  render(<AppCertsTable rows={rows} certs={['default', 'media']} onChanged={onChanged} />)
  const select = screen.getByRole('combobox', { name: 'Certificate for plex' })
  await userEvent.selectOptions(select, 'media')
  await userEvent.click(screen.getByRole('button', { name: 'Apply: Certificate for plex' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(msg)
  expect(select).toHaveValue('default')
  expect(onChanged).not.toHaveBeenCalled()
})

test('an empty table says no app is on a domain', () => {
  render(<AppCertsTable rows={[]} certs={[]} onChanged={vi.fn()} />)
  expect(screen.getByRole('table', { name: 'App certificates' })).toHaveTextContent('No installed app is exposed on a domain')
})
