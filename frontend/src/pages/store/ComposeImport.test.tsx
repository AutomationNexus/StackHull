import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { ComposeImport } from './ComposeImport'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const draftOf = (over: object = {}) => ({
  slug: 'app', image: 'example.com/app', tag: '1.2', runs_as: 'image', web_port: 8080, health_path: null,
  privileged: false, network_mode: null, cap_add: [], env: [{ name: 'MODE', secret: false, value: 'fast' }],
  mounts: [{ kind: 'host', source: '/srv/app', target: '/data', read_only: true }],
  ports: [{ container: 8080, proto: 'tcp', host: null }], exposure: 'internal', own_login: false, auth: 'sso',
  login_check: null, auto_update: false, ...over,
})
const imported = (over: Record<string, unknown> = {}) => ({
  services: [{ service: 'app', draft: draftOf(), warnings: ['/config: a named volume cannot be carried'] }],
  warnings: [], ...over,
})
const compose = 'services:\n  app:\n    image: example.com/app:1.2'
const type = (text = compose) => userEvent.type(screen.getByLabelText('docker-compose.yml'), text)

test('one service imports with its warnings, and Use hands the form a draft with no secret values', async () => {
  const f = stubFetch({ 'POST /api/custom-apps/import': res(imported()) })
  const onDraft = vi.fn()
  render(<ComposeImport onDraft={onDraft} />)
  expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled() // nothing typed yet
  await type()
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))
  expect(JSON.parse(sent(f, 'POST /api/custom-apps/import')!.body as string)).toEqual({ compose })
  expect(await screen.findByText('/config: a named volume cannot be carried')).toBeInTheDocument()
  expect(screen.queryByLabelText('Service to import')).toBeNull() // one service, nothing to choose
  await userEvent.click(screen.getByRole('button', { name: 'Use app' }))
  expect(onDraft).toHaveBeenCalledTimes(1)
  const draft = onDraft.mock.calls[0][0]
  expect(draft).toMatchObject({ slug: 'app', image: 'example.com/app', web_port: '8080', mounts: [{ kind: 'host', source: '/srv/app' }] })
  expect(draft.env[0]).toMatchObject({ name: 'MODE', value: 'fast', set: false }) // never re-write a secret-blind value
  expect(screen.getByLabelText('docker-compose.yml')).toHaveValue('') // the panel resets after applying
  expect(screen.queryByRole('button', { name: 'Use app' })).toBeNull()
})

test('a multi-service file offers a picker and applies the chosen service', async () => {
  const services = [
    { service: 'web', draft: draftOf({ slug: 'web' }), warnings: [] },
    { service: 'worker', draft: draftOf({ slug: 'worker', web_port: null, ports: [] }), warnings: ['worker: the digest was dropped'] },
  ]
  stubFetch({ 'POST /api/custom-apps/import': res(imported({ services, warnings: ['the file defines 2 services'] })) })
  const onDraft = vi.fn()
  render(<ComposeImport onDraft={onDraft} />)
  await type()
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))
  expect(await screen.findByText('the file defines 2 services')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Use web' })).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Service to import'), 'worker')
  expect(screen.getByText('worker: the digest was dropped')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Use worker' }))
  expect(onDraft.mock.calls[0][0]).toMatchObject({ slug: 'worker', web_port: '' })
})

test('a file the API cannot read shows its message and hands nothing to the form', async () => {
  stubFetch({ 'POST /api/custom-apps/import': res({ code: 'validation_error', message: 'this does not look like a compose file' }, 422) })
  const onDraft = vi.fn()
  render(<ComposeImport onDraft={onDraft} />)
  await type('not: compose')
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('this does not look like a compose file')
  expect(onDraft).not.toHaveBeenCalled()
})

test('Clear drops the import so another file can be read', async () => {
  stubFetch({ 'POST /api/custom-apps/import': res(imported()) })
  render(<ComposeImport onDraft={vi.fn()} />)
  await type('services:')
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))
  await screen.findByText('/config: a named volume cannot be carried')
  await userEvent.click(screen.getByRole('button', { name: 'Clear' }))
  expect(screen.getByLabelText('docker-compose.yml')).toHaveValue('')
  expect(screen.queryByText('/config: a named volume cannot be carried')).toBeNull()
})
