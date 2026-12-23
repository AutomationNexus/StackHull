import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { held, res, sent, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { ExternalRoutes } from './ExternalRoutes'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  Reflect.deleteProperty(URL, 'createObjectURL')
  Reflect.deleteProperty(URL, 'revokeObjectURL')
  configureClient({ onUnauthorized: () => {}, requestReauth: async () => false })
})

const row = (o: object) => ({ host: 'nas', fqdn: 'nas.example.com', backend_url: 'https://192.168.1.20:8443', tls_verify: false,
  auth: 'sso', enabled: true, source: 'operator', pending: false, conflict: null, ...o })
const open = () => renderAt(<ExternalRoutes />, '/settings/external-routes')
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)!.body as string)
const LIST = 'GET /api/edge/external-routes'
const POST = 'POST /api/edge/external-routes'

async function fillAndSave(backend: string) {
  await userEvent.click(await screen.findByRole('button', { name: 'Add route' }))
  await userEvent.type(screen.getByLabelText('Host label'), 'nas')
  await userEvent.type(screen.getByLabelText('Backend URL'), backend)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
}

test('the table shows host, login badge, source, conflict and the pending host', async () => {
  stubFetch({ [LIST]: res([
    row({}),
    row({ host: 'old', fqdn: null, pending: true, auth: 'none', source: 'migrate', backend_url: 'http://192.168.1.21', conflict: 'app plex' }),
  ]) })
  open()
  expect(await screen.findByText('nas.example.com')).toBeInTheDocument()
  expect(screen.getByText('SSO')).toBeInTheDocument()
  expect(screen.getByText('no StackHull login')).toBeInTheDocument()
  expect(screen.getByText('pending: set a domain')).toBeInTheDocument()
  expect(screen.getByText('conflict: app plex')).toBeInTheDocument()
  expect(screen.getByText('imported from v1')).toBeInTheDocument()
})

test('adding defaults to SSO and the TLS checkbox shows only for https', async () => {
  const f = stubFetch({ [LIST]: res([]), [POST]: res(row({}), 201) })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Add route' }))
  await userEvent.type(screen.getByLabelText('Backend URL'), 'http://192.168.1.20:8080')
  expect(screen.queryByLabelText('Verify the backend certificate')).not.toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Host label'), 'nas')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(body(f, POST)).toEqual({ host: 'nas', backend_url: 'http://192.168.1.20:8080', tls_verify: true, auth: 'sso' })
})

test('a 409 shows on the host field', async () => {
  stubFetch({ [LIST]: res([]), [POST]: res({ code: 'conflict', message: 'host nas is taken', detail: { field: 'host' } }, 409) })
  open()
  await fillAndSave('http://192.168.1.20')
  expect(await screen.findByText('host nas is taken')).toBeInTheDocument()
})

test('a 422 names the backend field', async () => {
  stubFetch({ [LIST]: res([]), [POST]: res({ code: 'validation_error', message: 'invalid',
    detail: { errors: [{ loc: ['body', 'backend_url'], msg: 'loopback is refused', type: 'value_error' }] } }, 422) })
  open()
  await fillAndSave('http://127.0.0.1')
  expect(await screen.findByText('loopback is refused')).toBeInTheDocument()
})

test('the enabled switch sends a partial update and delete asks first', async () => {
  const f = stubFetch({ [LIST]: res([row({})]), 'PUT /api/edge/external-routes/nas': res(row({ enabled: false })),
    'DELETE /api/edge/external-routes/nas': res(null, 204) })
  open()
  await userEvent.click(await screen.findByLabelText('Enabled nas'))
  expect(body(f, 'PUT /api/edge/external-routes/nas')).toEqual({ enabled: false })
  await userEvent.click(screen.getByRole('button', { name: 'Delete nas' }))
  expect(sent(f, 'DELETE /api/edge/external-routes/nas')).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Confirm delete' }))
  expect(sent(f, 'DELETE /api/edge/external-routes/nas')).toBeDefined()
})

test('Save is busy while the request is out, so a double click saves once', async () => {
  const post = held(res(row({}), 201))
  const f = stubFetch({ [LIST]: res([]), [POST]: post.route })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Add route' }))
  await userEvent.type(screen.getByLabelText('Host label'), 'nas')
  await userEvent.type(screen.getByLabelText('Backend URL'), 'http://192.168.1.20:8080')
  await userEvent.dblClick(screen.getByRole('button', { name: 'Save' }))
  expect(sentCount(f, POST)).toBe(1)
  expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-busy', 'true')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  await post.answer()
  expect(await screen.findByRole('button', { name: 'Add route' })).toBeInTheDocument()
})

const IMPORT = 'POST /api/edge/external-routes/import'
const EXPORT = 'GET /api/edge/external-routes/export'
const previewRow = (o: object) => ({ host: 'nas', backend_url: 'http://192.168.1.20:8080', tls_verify: true,
  auth: 'sso', enabled: true, status: 'create', reason: null, owner: null, no_login: false, ...o })
const openImport = async () => {
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Import' }))
}

test('dropping a routes file loads its content for preview', async () => {
  const f = stubFetch({ [LIST]: res([]), [IMPORT]: res({ rows: [previewRow({})] }) })
  await openImport()
  const text = 'version: 1\nroutes:\n  - host: nas\n'
  const file = new File([text], 'routes.yml', { type: 'application/yaml' })
  const input = screen.getByLabelText(/Drop a routes file here/)
  const zone = input.closest('.import-drop') as HTMLElement
  fireEvent.dragOver(zone, { dataTransfer: { files: [file] } })
  fireEvent.drop(zone, { dataTransfer: { files: [file] } })
  await waitFor(() => expect(screen.getByLabelText('Or paste routes YAML')).toHaveValue(text))
  expect(screen.getByText('Loaded routes.yml')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByRole('region', { name: 'Import preview' })
  expect(body(f, IMPORT)).toEqual({ content: text, on_existing: 'skip', apply: false })
})

test('pasting YAML previews it and the update toggle sends on_existing', async () => {
  const f = stubFetch({ [LIST]: res([]), [IMPORT]: res({ rows: [previewRow({ status: 'update' })] }) })
  await openImport()
  const area = screen.getByLabelText('Or paste routes YAML')
  await userEvent.click(area)
  await userEvent.paste('version: 1\nroutes: []\n')
  expect(area).toHaveValue('version: 1\nroutes: []\n')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Update existing routes' }))
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByRole('region', { name: 'Import preview' })
  expect(body(f, IMPORT)).toEqual({ content: 'version: 1\nroutes: []\n', on_existing: 'update', apply: false })
})

test('a file over 256 KiB is refused on the client', async () => {
  const f = stubFetch({ [LIST]: res([]) })
  await openImport()
  const big = new File([new Uint8Array(256 * 1024 + 1)], 'big.yml')
  const zone = screen.getByLabelText(/Drop a routes file here/).closest('.import-drop') as HTMLElement
  fireEvent.drop(zone, { dataTransfer: { files: [big] } })
  expect(await screen.findByText('The file is larger than 256 KiB.')).toBeInTheDocument()
  expect(screen.getByLabelText('Or paste routes YAML')).toHaveValue('')
  expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled()
  expect(sentCount(f, IMPORT)).toBe(0)
})

test('the preview table renders every status, reason, owner and the no-login badge', async () => {
  stubFetch({ [LIST]: res([]), [IMPORT]: res({ rows: [
    previewRow({ host: 'nas', status: 'create' }),
    previewRow({ host: 'web', status: 'update', no_login: true }),
    previewRow({ host: 'old', status: 'unchanged' }),
    previewRow({ host: 'bad', status: 'skip', reason: 'backend is loopback' }),
    previewRow({ host: 'clash', status: 'conflict', owner: 'app plex' }),
  ] }) })
  await openImport()
  fireEvent.change(screen.getByLabelText('Or paste routes YAML'), { target: { value: 'version: 1' } })
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  const region = await screen.findByRole('region', { name: 'Import preview' })
  expect(region).toBeInTheDocument()
  expect(screen.getByText('create')).toHaveAttribute('data-tone', 'ok')
  expect(screen.getByText('update')).toHaveAttribute('data-tone', 'info')
  expect(screen.getByText('unchanged')).not.toHaveAttribute('data-tone')
  expect(screen.getByText('skip')).toHaveAttribute('data-tone', 'warn')
  expect(screen.getByText('conflict')).toHaveAttribute('data-tone', 'fail')
  expect(screen.getByText('backend is loopback')).toBeInTheDocument()
  expect(screen.getByText('owner: app plex')).toBeInTheDocument()
  expect(screen.getByText('no StackHull login')).toBeInTheDocument()
  expect(screen.getByLabelText('Import nas')).toBeChecked()
  expect(screen.getByLabelText('Import web')).toBeChecked()
  expect(screen.queryByLabelText('Import old')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Import bad')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Import clash')).not.toBeInTheDocument()
})

test('a preview row with no host shows where it is in the file', async () => {
  stubFetch({ [LIST]: res([]), [IMPORT]: res({ rows: [
    previewRow({ host: '', ref: 'tcp router ssh', backend_url: null, status: 'skip',
      reason: 'TCP router (only HTTP routers are imported)' }),
  ] }) })
  await openImport()
  fireEvent.change(screen.getByLabelText('Or paste routes YAML'), { target: { value: 'tcp: {}' } })
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByText('tcp router ssh')).toBeInTheDocument()
  expect(screen.getByText('TCP router (only HTTP routers are imported)')).toBeInTheDocument()
})

test('checking rows controls which hosts apply sends, then the result and reload show', async () => {
  const f = stubFetch({
    [LIST]: res([]),
    [IMPORT]: (init) => {
      const b = JSON.parse(String(init.body)) as { apply: boolean }
      if (!b.apply) return res({ rows: [previewRow({ host: 'nas' }), previewRow({ host: 'web', status: 'update' })] })
      return res({
        rows: [previewRow({ host: 'nas' }), previewRow({ host: 'web', status: 'skip', reason: 'not imported: conflict' })],
        applied: ['nas'], failed: ['web'], counts: { applied: 1, failed: 1 },
      })
    },
  })
  await openImport()
  fireEvent.change(screen.getByLabelText('Or paste routes YAML'), { target: { value: 'version: 1' } })
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByRole('region', { name: 'Import preview' })
  expect(screen.getByRole('button', { name: 'Import 2 routes' })).toBeEnabled()
  await userEvent.click(screen.getByLabelText('Import web'))
  expect(screen.getByLabelText('Import nas')).toBeChecked()
  expect(screen.getByLabelText('Import web')).not.toBeChecked()
  expect(screen.getByRole('button', { name: 'Import 1 route' })).toBeEnabled()
  await userEvent.click(screen.getByRole('button', { name: 'Import 1 route' }))
  expect(await screen.findByText('Imported 1 route: nas.')).toBeInTheDocument()
  expect(screen.getByText('Failed 1 route:')).toBeInTheDocument()
  expect(screen.getByText('web: not imported: conflict')).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Import preview' })).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Import nas')).not.toBeInTheDocument()
  const posts = f.mock.calls
    .filter((c) => c[0] === '/api/edge/external-routes/import')
    .map((c) => JSON.parse(String(c[1]!.body)))
  expect(posts).toEqual([
    { content: 'version: 1', on_existing: 'skip', apply: false },
    { content: 'version: 1', on_existing: 'skip', apply: true, hosts: ['nas'] },
  ])
  await waitFor(() => expect(sentCount(f, LIST)).toBe(2))
})

test('a late preview for older content is discarded once the content changes', async () => {
  const pending = held(res({ rows: [previewRow({ host: 'stale' })] }))
  const f = stubFetch({ [LIST]: res([]), [IMPORT]: pending.route })
  await openImport()
  const area = screen.getByLabelText('Or paste routes YAML')
  fireEvent.change(area, { target: { value: 'version: 1\nroutes:\n  - host: stale\n' } })
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  fireEvent.change(area, { target: { value: 'version: 1\nroutes:\n  - host: fresh\n' } })
  await pending.answer()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Preview' })).not.toHaveAttribute('aria-busy'))
  expect(screen.queryByRole('region', { name: 'Import preview' })).not.toBeInTheDocument()
  expect(screen.queryByText('stale')).not.toBeInTheDocument()
  expect(sentCount(f, IMPORT)).toBe(1)
})

test('a late apply result is ignored when the content changed while it was in flight', async () => {
  const applyHeld = held(res({
    rows: [previewRow({})], applied: ['nas'], failed: [], counts: { applied: 1, failed: 0 },
  }))
  stubFetch({
    [LIST]: res([]),
    [IMPORT]: (init) => {
      const b = JSON.parse(String(init.body)) as { apply: boolean }
      return b.apply ? (applyHeld.route as unknown as ReturnType<typeof res>) : res({ rows: [previewRow({})] })
    },
  })
  await openImport()
  const area = screen.getByLabelText('Or paste routes YAML')
  fireEvent.change(area, { target: { value: 'version: 1\nroutes:\n  - host: nas\n' } })
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByRole('region', { name: 'Import preview' })
  await userEvent.click(screen.getByRole('button', { name: 'Import 1 route' }))
  fireEvent.change(area, { target: { value: 'version: 1\nroutes:\n  - host: other\n' } })
  await applyHeld.answer()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Import 0 routes' })).not.toHaveAttribute('aria-busy'))
  expect(screen.queryByText('Imported 1 route: nas.')).not.toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Import preview' })).not.toBeInTheDocument()
})

test('header actions that would open another panel are disabled while importing', async () => {
  stubFetch({ [LIST]: res([]) })
  await openImport()
  expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Add route' })).toBeDisabled()
})

test('a 422 from preview shows the server message in an alert', async () => {
  stubFetch({
    [LIST]: res([]),
    [IMPORT]: res({ code: 'validation_error', message: 'invalid routes file',
      detail: { errors: [{ loc: ['body', 'content'], msg: 'routes must be a list', type: 'value_error' }] } }, 422),
  })
  await openImport()
  fireEvent.change(screen.getByLabelText('Or paste routes YAML'), { target: { value: 'routes: nope' } })
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('routes must be a list')
})

test('Export downloads external-routes.yml through a blob URL and revokes it', async () => {
  const create = vi.fn<(blob: Blob) => string>(() => 'blob:test')
  const revoke = vi.fn()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: create })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revoke })
  let name: string | null = null
  let href: string | null = null
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
    const anchor = document.querySelector('a[download]')
    name = anchor?.getAttribute('download') ?? null
    href = anchor?.getAttribute('href') ?? null
  })
  const yaml = 'version: 1\nroutes: []\n'
  stubFetch({ [LIST]: res([]), [EXPORT]: res(yaml) })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Export' }))
  await waitFor(() => expect(create).toHaveBeenCalledOnce())
  const blob = create.mock.calls[0][0] as Blob
  expect(blob.type).toBe('application/yaml;charset=utf-8')
  const saved = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
  expect(saved).toBe(yaml)
  expect({ name, href }).toEqual({ name: 'external-routes.yml', href: 'blob:test' })
  await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:test'))
})

test('apply asks for re-auth through the client and retries once', async () => {
  const requestReauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: vi.fn(), requestReauth })
  let applies = 0
  const f = stubFetch({
    [LIST]: res([]),
    [IMPORT]: (init) => {
      const b = JSON.parse(String(init.body)) as { apply: boolean }
      if (!b.apply) return res({ rows: [previewRow({})] })
      applies += 1
      if (applies === 1) return res({ code: 'reauth_required', message: 'confirm your password' }, 403)
      return res({ rows: [previewRow({})], applied: ['nas'], failed: [], counts: { applied: 1, failed: 0 } })
    },
  })
  await openImport()
  fireEvent.change(screen.getByLabelText('Or paste routes YAML'), { target: { value: 'version: 1' } })
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
  await screen.findByRole('region', { name: 'Import preview' })
  await userEvent.click(screen.getByRole('button', { name: 'Import 1 route' }))
  expect(await screen.findByText('Imported 1 route: nas.')).toBeInTheDocument()
  expect(requestReauth).toHaveBeenCalledTimes(1)
  expect(applies).toBe(2)
  expect(sentCount(f, IMPORT)).toBe(3)
})

test('the route form is a dialog; without the StackHull login it warns, and Cancel sends nothing', async () => {
  const f = stubFetch({ [LIST]: res([row({})]) })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Edit nas' }))
  const dialog = screen.getByRole('dialog', { name: 'Edit nas' })
  expect(within(dialog).getByLabelText('Backend URL')).toHaveValue('https://192.168.1.20:8443')
  expect(within(dialog).queryByText(/Anyone on the internet can open/)).toBeNull()
  await userEvent.selectOptions(within(dialog).getByRole('combobox'), 'none')
  expect(within(dialog).getByText(/Anyone on the internet can open/)).toBeInTheDocument()
  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(sentCount(f, 'PUT /api/edge/external-routes/nas')).toBe(0)
})

test('a refused delete keeps the question open with the reason, and Keep closes it', async () => {
  stubFetch({ [LIST]: res([row({})]), 'DELETE /api/edge/external-routes/nas': res({ code: 'conflict', message: 'a change is running' }, 409) })
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Delete nas' }))
  await userEvent.click(screen.getByRole('button', { name: 'Confirm delete' }))
  expect(await within(screen.getByRole('dialog')).findByText(/a change is running/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByText('nas.example.com')).toBeInTheDocument()
})
