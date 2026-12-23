import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { renderInDataRouter } from '../../test/dataRouter'
import { renderAt } from '../../test/render'
import { CustomAppForm } from './CustomAppForm'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const PATH = 'store/custom/:id'
const prev = { id: 'custom-demo', compose: 'services:\n  main:\n    image: example.com/demo:1', env_vars: { TOKEN: 'secret' }, guardrails: [], warnings: ['uses a host path inside the data root'] }
const out = (over: object = {}) => ({
  id: 'custom-demo', slug: 'demo', image: 'example.com/demo', tag: '1', runs_as: 'image', web_port: null, health_path: null,
  privileged: false, network_mode: null, cap_add: [], env: [], mounts: [], ports: [], exposure: 'internal', auth: 'sso',
  own_login: false, login_check: null, auto_update: false, installed: false, acknowledged: [], guardrails: [], warnings: [],
  created_at: 'x', updated_at: 'x', ...over,
})
const err422 = (...locs: string[][]) => res({ code: 'validation_error', message: 'invalid', detail: { errors: locs.map((loc) => ({ loc, msg: `bad ${loc.join('.')}` })) } }, 422)
const guard = (ids: string[]) => res({
  code: 'guardrail_confirmation_required', message: 'confirm',
  detail: { guardrails: ids.map((id) => ({ id, detail: `${id} detail`, risk: `${id} risk` })) },
}, 409)
const type = (name: string, v: string) => userEvent.type(screen.getByLabelText(name), v)

async function fill() {
  await type('Slug', 'demo')
  await type('Image', 'example.com/demo')
}

test('the preview pane shows the API compose, variables and warnings', async () => {
  stubFetch({ 'POST /api/custom-apps/preview': res(prev) })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await fill()
  const pane = await screen.findByRole('region', { name: 'Preview' })
  expect(await within(pane).findByText(/image: example.com\/demo:1/)).toBeInTheDocument()
  expect(pane).toHaveTextContent('Variables: TOKEN')
  expect(within(pane).getByText('uses a host path inside the data root')).toBeInTheDocument()
})

test('field errors from the API render at the field, a preview 422 too', async () => {
  const f = stubFetch({
    'POST /api/custom-apps/preview': err422(['body', 'tag']),
    'POST /api/custom-apps': err422(['body', 'image'], ['body', 'env', '0', 'value']),
  })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await userEvent.click(screen.getByRole('button', { name: 'Add variable' }))
  await fill()
  expect(await screen.findByText('bad body.tag')).toBeInTheDocument() // from the preview, typing not blocked
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('bad body.image')).toBeInTheDocument()
  expect(screen.getByText('bad body.env.0.value')).toBeInTheDocument()
  expect(sent(f, 'POST /api/custom-apps')).toBeDefined()
})

test('auth app stays disabled until own login is ticked, which shows the login check with its errors', async () => {
  stubFetch({
    'POST /api/custom-apps/preview': err422(['body', 'login_check', 'path']),
    'POST /api/custom-apps': err422(['body', 'login_check', 'expect']),
  })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  expect(screen.getByRole('option', { name: 'Its own login only' })).toBeDisabled()
  expect(screen.queryByLabelText('Login check path')).toBeNull()
  await userEvent.click(screen.getByLabelText('This app has its own login'))
  expect(screen.getByRole('option', { name: 'Its own login only' })).toBeEnabled()
  await fill()
  expect(await screen.findByText('bad body.login_check.path')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('bad body.login_check.expect')).toBeInTheDocument()
})

test('host networking disables ports and domain exposure; domain needs a web port', async () => {
  stubFetch({})
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  expect(screen.getByRole('option', { name: 'domain' })).toBeDisabled()
  await type('Web port', '8080')
  expect(screen.getByRole('option', { name: 'domain' })).toBeEnabled()
  await userEvent.click(screen.getByLabelText('Host networking'))
  expect(screen.getByRole('option', { name: 'domain' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Add port' })).toBeDisabled()
  expect(screen.getByText(/not backed up/)).toBeInTheDocument()
})

test('host networking allows only internal exposure (the API refuses lan too)', async () => {
  stubFetch({})
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await type('Web port', '8080')
  await userEvent.selectOptions(screen.getByLabelText('Exposure'), 'domain')
  await userEvent.click(screen.getByLabelText('Host networking'))
  expect(screen.getByLabelText('Exposure')).toHaveValue('internal')
  expect(screen.getByRole('option', { name: 'lan' })).toBeDisabled()
})

test('a 422 with no field of its own on the form still shows, with the API message', async () => {
  stubFetch({
    'POST /api/custom-apps/preview': res(prev),
    'POST /api/custom-apps': err422(['body'], ['body', 'env'], ['body', 'network_mode']),
  })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  const alert = await screen.findByText(/^invalid/)
  expect(alert).toHaveTextContent('bad body')
  expect(alert).toHaveTextContent('env: bad body.env')
  expect(alert).toHaveTextContent('network_mode: bad body.network_mode')
})

test('a 409 opens the dialog with a box per guardrail; Save resends exactly the ticked ids', async () => {
  let n = 0
  const f = stubFetch({
    'POST /api/custom-apps/preview': res(prev),
    'POST /api/custom-apps': () => (++n === 1 ? guard(['privileged', 'cap_add']) : res(out(), 201)),
    'GET /api/custom-apps/custom-demo': res(out()),
  })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  const dlg = await screen.findByRole('dialog', { name: 'Confirm guardrails' })
  expect(within(dlg).getAllByRole('checkbox')).toHaveLength(2)
  expect(within(dlg).getByText('privileged risk')).toBeInTheDocument()
  expect(within(dlg).queryByText(/accept all/i)).toBeNull()
  const confirm = within(dlg).getByRole('button', { name: 'Confirm and save' })
  expect(confirm).toBeDisabled()
  await userEvent.click(within(dlg).getByLabelText('privileged'))
  expect(confirm).toBeDisabled()
  await userEvent.click(within(dlg).getByLabelText('cap_add'))
  await userEvent.click(confirm)
  await screen.findByText('Saved.')
  const posts = f.mock.calls.filter((c) => c[0] === '/api/custom-apps' && c[1]?.method === 'POST')
  expect(JSON.parse(posts[0][1]?.body as string).acknowledge).toEqual([])
  expect(JSON.parse(posts[1][1]?.body as string).acknowledge).toEqual(['privileged', 'cap_add'])
})

test('Cancel in the dialog stores and sends nothing more', async () => {
  const f = stubFetch({ 'POST /api/custom-apps/preview': res(prev), 'POST /api/custom-apps': guard(['host_network']) })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await fill()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await userEvent.click(within(await screen.findByRole('dialog', { name: 'Confirm guardrails' })).getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog', { name: 'Confirm guardrails' })).toBeNull()
  expect(f.mock.calls.filter((c) => c[0] === '/api/custom-apps' && c[1]?.method === 'POST')).toHaveLength(1)
})

test('a secret shows "set" after save, never its value; untouched it is resent without a value', async () => {
  const stored = out({ env: [{ name: 'TOKEN', secret: true, set: true, value: null }, { name: 'MODE', secret: false, set: false, value: 'fast' }] })
  const f = stubFetch({
    'GET /api/custom-apps/custom-demo': res(stored),
    'POST /api/custom-apps/preview': res(prev),
    'PUT /api/custom-apps/custom-demo': res(stored),
  })
  renderAt(<CustomAppForm />, '/store/custom/custom-demo', PATH)
  expect(await screen.findByText('set')).toBeInTheDocument()
  expect(screen.getByLabelText('Variable 1 value')).toHaveValue('')
  expect(screen.getByLabelText('Variable 2 value')).toHaveValue('fast')
  await userEvent.type(screen.getByLabelText('Variable 2 value'), '!')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved.')
  const body = JSON.parse(sent(f, 'PUT /api/custom-apps/custom-demo')?.body as string)
  expect(body.env[0]).toEqual({ name: 'TOKEN', secret: true })
  expect(body.env[1]).toEqual({ name: 'MODE', secret: false, value: 'fast!' })
  // a new value replaces it, and is gone from the DOM once saved
  await userEvent.type(screen.getByLabelText('Variable 1 value'), 'test-value-1')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(screen.getByLabelText('Variable 1 value')).toHaveValue(''))
  expect(document.body.innerHTML).not.toContain('test-value-1')
  expect(screen.getByText('set')).toBeInTheDocument()
})

test('a stored definition shows a loading state, then its form', async () => {
  stubFetch({ 'GET /api/custom-apps/custom-demo': res(out({ installed: true })), 'POST /api/custom-apps/preview': res(prev) })
  renderAt(<CustomAppForm />, '/store/custom/custom-demo', PATH)
  expect(screen.getByRole('heading', { name: 'Edit custom-demo' })).toBeInTheDocument()
  expect(screen.queryByLabelText('Slug')).toBeNull()
  expect(await screen.findByLabelText('Slug')).toHaveValue('demo')
  expect(screen.getByText(/changes apply when the app is next redeployed/)).toBeInTheDocument()
})

test('a definition that cannot be loaded shows the API message', async () => {
  stubFetch({ 'GET /api/custom-apps/custom-gone': res({ code: 'not_found', message: 'no custom app custom-gone' }, 404) })
  renderAt(<CustomAppForm />, '/store/custom/custom-gone', PATH)
  expect(await screen.findByRole('alert')).toHaveTextContent('no custom app custom-gone')
  expect(screen.getByRole('link', { name: 'Back to the store' })).toHaveAttribute('href', '/store')
})

// --- docker-compose import (Phase 5) ---

const compose = 'services:\n  app:\n    image: example.com/app:1.2'
const draftOf = (over: object = {}) => ({
  slug: 'app', image: 'example.com/app', tag: '1.2', runs_as: 'image', web_port: 8080, health_path: null,
  privileged: false, network_mode: null, cap_add: [], env: [{ name: 'MODE', secret: false, value: 'fast' }],
  mounts: [{ kind: 'host', source: '/srv/app', target: '/data', read_only: true }],
  ports: [{ container: 8080, proto: 'tcp', host: null }], exposure: 'internal', own_login: false, auth: 'sso',
  login_check: null, auto_update: false, ...over,
})
const imported = (over: object = {}) => ({
  services: [{ service: 'app', draft: draftOf(), warnings: ['/config: a named volume cannot be carried'] }],
  warnings: [], ...over,
})

test('a compose import fills the form from its one service, and the warnings are shown', async () => {
  const f = stubFetch({ 'POST /api/custom-apps/import': res(imported()), 'POST /api/custom-apps/preview': res(prev) })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await userEvent.type(screen.getByLabelText('docker-compose.yml'), compose)
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))
  expect(await screen.findByText('/config: a named volume cannot be carried')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'POST /api/custom-apps/import')?.body as string).compose).toBe(compose)
  expect(screen.queryByLabelText('Service to import')).toBeNull() // one service, nothing to choose
  await userEvent.click(screen.getByRole('button', { name: 'Use app' }))
  expect(screen.getByLabelText('Slug')).toHaveValue('app')
  expect(screen.getByLabelText('Image')).toHaveValue('example.com/app')
  expect(screen.getByLabelText('Tag')).toHaveValue('1.2')
  expect(screen.getByLabelText('Web port')).toHaveValue('8080')
  expect(screen.getByLabelText('Variable 1 name')).toHaveValue('MODE')
  expect(screen.getByLabelText('Variable 1 value')).toHaveValue('fast')
  expect(screen.getByLabelText('Mount 1 source')).toHaveValue('/srv/app')
  expect(screen.getByLabelText('Mount 1 target')).toHaveValue('/data')
  expect(screen.getByLabelText('Read only')).toBeChecked()
  expect(screen.getByLabelText('Port 1 container')).toHaveValue('8080')
})

test('a multi-service file offers a picker; the chosen service is what lands in the form', async () => {
  const services = [
    { service: 'web', draft: draftOf({ slug: 'web' }), warnings: [] },
    { service: 'worker', draft: draftOf({ slug: 'worker', web_port: null, ports: [] }), warnings: ['worker: the digest was dropped'] },
  ]
  stubFetch({ 'POST /api/custom-apps/import': res(imported({ services, warnings: ['the file defines 2 services'] })), 'POST /api/custom-apps/preview': res(prev) })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await userEvent.type(screen.getByLabelText('docker-compose.yml'), compose)
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))
  expect(await screen.findByText('the file defines 2 services')).toBeInTheDocument()
  await userEvent.selectOptions(screen.getByLabelText('Service to import'), 'worker')
  expect(screen.getByText('worker: the digest was dropped')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Use worker' }))
  expect(screen.getByLabelText('Slug')).toHaveValue('worker')
  expect(screen.getByLabelText('Web port')).toHaveValue('')
})

test('a file the API cannot read shows its message and fills nothing', async () => {
  stubFetch({ 'POST /api/custom-apps/import': res({ code: 'validation_error', message: 'this does not look like a compose file', detail: {} }, 422) })
  renderAt(<CustomAppForm />, '/store/custom/new', PATH)
  await userEvent.type(screen.getByLabelText('docker-compose.yml'), 'not: compose')
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('this does not look like a compose file')
  expect(screen.getByLabelText('Slug')).toHaveValue('')
})

test('leaving with typed values asks first; a saved app goes to its own page without asking', async () => {
  stubFetch({ 'POST /api/custom-apps/preview': res(prev), 'POST /api/custom-apps': res(out(), 201) })
  const { router } = renderInDataRouter(<CustomAppForm />, '/store/custom/new')
  await type('Slug', 'demo')
  await type('Image', 'example.com/app')
  await userEvent.click(screen.getByRole('link', { name: 'Back to the store' }))
  const ask = await screen.findByRole('dialog', { name: 'Leave without saving?' })
  await userEvent.click(within(ask).getByRole('button', { name: 'Stay here' }))
  expect(screen.getByLabelText('Slug')).toHaveValue('demo')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await vi.waitFor(() => expect(router.state.location.pathname).toBe('/store/custom/custom-demo'))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('the import panel is only offered on a new app', async () => {
  stubFetch({ 'GET /api/custom-apps/custom-demo': res(out()), 'POST /api/custom-apps/preview': res(prev) })
  renderAt(<CustomAppForm />, '/store/custom/custom-demo', PATH)
  await screen.findByLabelText('Slug')
  expect(screen.queryByLabelText('docker-compose.yml')).toBeNull()
})
