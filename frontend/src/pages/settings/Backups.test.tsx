import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { NAV } from '../../nav'
import { held, res, sent, sentCount, stubEventSource, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Backups } from './Backups'

beforeEach(() => { document.cookie = 'hull_csrf=tok'; stubEventSource() })
afterEach(() => {
  vi.unstubAllGlobals()
  configureClient({ onUnauthorized: () => {}, requestReauth: async () => false })
})

const SET = '20261018T030000Z'
const settings = (encrypt = false) => res({
  values: { schedule: '03:00', retention: { daily: 7, weekly: 4, monthly: 6 }, include_manager_db: true, encrypt },
  read_only: [], read_only_reasons: {}, own_route: { encrypt: 'Change it with the encryption switch; it needs re-auth.' },
})
const state = (over: Record<string, unknown> = {}) =>
  res({ encrypt: true, key_id: 'k1', recovery_key_saved: true, ...over })
const set = (over: Record<string, unknown> = {}) => ({
  id: SET, status: 'ok', apps: ['sonarr', 'radarr'], path: '/srv/backups/a', size: 100,
  started_at: '2026-10-18T03:00:00Z', finished_at: '2026-10-18T03:01:00Z', pinned: false, retention_class: 'daily',
  encrypted: true, key_id: 'k1', ...over,
})
const preview = (over = {}) => ({
  set_id: SET, app: 'sonarr', installed: true, archive: 'sonarr.tar', sha256_ok: true, size: 50, free: 9000, excluded: ['logs'],
  images_now: { main: 'sha256:aaa' }, images_backup: { main: 'sha256:bbb' }, restarts: ['sonarr'], rotated_secrets: ['API_KEY'],
  warnings: ['ports differ'], encrypted: true, key_id: 'k1', ...over,
})
const base = (encrypt = false, rest = {}) => ({
  'GET /api/settings/backups': settings(encrypt),
  'GET /api/backups/encryption': res({ encrypt, key_id: encrypt ? 'k1' : null, recovery_key_saved: encrypt }),
  'GET /api/backups': res([set()]),
  ...rest,
})
const open = () => renderAt(<Backups />, '/settings/backups')
const body = (f: ReturnType<typeof stubFetch>, key: string) => JSON.parse(sent(f, key)!.body as string)
const conflict = (encrypted: string) => res({ code: 'conflict', message: 'locked', detail: { encrypted } }, 409)
const row = async () => (await screen.findByText(SET)).closest('tr')!
const POST_PREVIEW = `POST /api/backups/${SET}/restore/preview`
const POST_APPLY = `POST /api/backups/${SET}/restore/apply`
const POST_KEY = 'POST /api/backups/encryption/recovery-key'
const POST_ACK = 'POST /api/backups/encryption/recovery-key/ack'
const hid = { hidden: true } as const

test('the nav has Backups and Registries entries', () => {
  expect(NAV).toContainEqual({ path: '/settings/backups', label: 'Backups', section: 'Settings' })
  expect(NAV).toContainEqual({ path: '/settings/registries', label: 'Registries', section: 'Settings' })
})

test('sets are listed, encryption stays out of the policy form, and the policy saves', async () => {
  const f = stubFetch(base(false, { 'PUT /api/settings/backups': res({}) }))
  open()
  expect(await row()).toHaveTextContent('sonarr, radarr')
  // the switch has its own route: the policy form neither shows nor sends it
  expect(screen.getByRole('form', { name: 'Backup policy' })).not.toHaveTextContent(/encrypt/i)
  expect(screen.getByRole('button', { name: 'Turn encryption on' })).toBeEnabled()
  const daily = screen.getByLabelText('Keep daily')
  await userEvent.clear(daily)
  await userEvent.type(daily, '9')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(body(f, 'PUT /api/settings/backups')).toEqual({ schedule: '03:00', include_manager_db: true, retention: { daily: 9, weekly: 4, monthly: 6 } })
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
})

test('sizes and times are readable, and the backup of StackHull itself can be left out', async () => {
  const f = stubFetch(base(false, {
    'GET /api/backups': res([set({ size: 5 * 1024 * 1024, finished_at: null })]),
    'PUT /api/settings/backups': res({}),
  }))
  open()
  const cells = within(await row())
  expect(cells.getByText('5.0 MiB')).toBeInTheDocument()
  expect(cells.getByText('never')).toBeInTheDocument()
  expect(cells.getByText((_, el) => el?.tagName === 'TIME' && el.getAttribute('datetime') === '2026-10-18T03:00:00Z')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('checkbox', { name: "Include StackHull's own database" }))
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(body(f, 'PUT /api/settings/backups')).toMatchObject({ include_manager_db: false, schedule: '03:00' })
})

test('a bad time is refused before it is sent', async () => {
  const f = stubFetch(base())
  open()
  await userEvent.clear(await screen.findByLabelText('Daily time'))
  await userEvent.type(screen.getByLabelText('Daily time'), '25:00')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Enter a time such as 03:30, or leave it empty.')).toBeInTheDocument()
  expect(sent(f, 'PUT /api/settings/backups')).toBeUndefined()
})

test('Choose apps backs up only the ticked ones', async () => {
  const f = stubFetch(base(false, {
    'GET /api/apps': res({ apps: [{ id: 'sonarr', installed: true }, { id: 'radarr', installed: true }, { id: 'lidarr', installed: false }] }),
    'POST /api/backups/run': res({ job_id: 5 }, 202),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Choose apps…' }))
  const d = within(await screen.findByRole('dialog', { name: 'Back up chosen apps' }))
  await userEvent.click(await d.findByRole('checkbox', { name: 'sonarr' }))
  await userEvent.click(d.getByRole('button', { name: 'Back up' }))
  expect(body(f, 'POST /api/backups/run')).toEqual({ apps: ['sonarr'], pinned: false })
  expect(await screen.findByLabelText('Job 5')).toBeInTheDocument()
})

test('Verify asks for the recovery key only when the set needs one', async () => {
  let n = 0
  const f = stubFetch(base(true, {
    [`POST /api/backups/${SET}/verify`]: () => (++n === 1 ? conflict('key_required') : res({ job_id: 6 }, 202)),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: `Verify ${SET}` }))
  const d = within(await screen.findByRole('dialog', { name: `Verify ${SET}` }))
  await userEvent.type(d.getByLabelText('Recovery key'), 'RIGHT-KEY')
  await userEvent.click(d.getByRole('button', { name: 'Verify' }))
  expect(await screen.findByLabelText('Job 6')).toBeInTheDocument()
  expect(JSON.parse(f.mock.calls.filter((c) => c[1]?.method === 'POST').at(-1)![1]!.body as string)).toEqual({ recovery_key: 'RIGHT-KEY' })
  expect(document.body).not.toHaveTextContent('RIGHT-KEY')
})

test('a plain set carries the unencrypted badge; an encrypted one does not', async () => {
  stubFetch(base(true, {
    'GET /api/backups': res([set(), set({ id: '20261017T030000Z', encrypted: false, key_id: null })]),
  }))
  open()
  const plain = (await screen.findByText('20261017T030000Z')).closest('tr')!
  expect(within(plain).getByText('unencrypted')).toBeInTheDocument()
  expect(within(await row()).queryByText('unencrypted')).toBeNull()
})

test('the encryption panel reads the live state: on, the key id, and whether the key was saved', async () => {
  stubFetch(base(true, {
    'GET /api/backups/encryption': state({ recovery_key_saved: false }),
  }))
  open()
  expect(await screen.findByText('k1')).toBeInTheDocument()
  expect(screen.getByText('not saved yet')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Show recovery key' })).toBeEnabled()
})

test('Run now queues a job and stays disabled while it runs', async () => {
  stubFetch(base(false, { 'POST /api/backups/run': res({ job_id: 3 }, 202) }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Run now' }))
  expect(await screen.findByLabelText('Job 3')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Run now' })).toBeDisabled()
})

test('Verify queues the restore drill and shows its job', async () => {
  const f = stubFetch(base(true, { [`POST /api/backups/${SET}/verify`]: res({ job_id: 6 }, 202) }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: `Verify ${SET}` }))
  expect(sent(f, `POST /api/backups/${SET}/verify`)?.method).toBe('POST')
  expect(await screen.findByLabelText('Job 6')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: `Verify ${SET}` })).toBeDisabled()
})

test('Export mints a one-time link, then clicks a download anchor for the set tar', async () => {
  const f = stubFetch(base(true, { [`POST /api/backups/${SET}/export/ticket`]: res({ ticket: 't-1', expires_in: 60 }) }))
  const clicked: HTMLAnchorElement[] = []
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push(this)
  })
  try {
    open()
    await userEvent.click(await screen.findByRole('button', { name: `Export ${SET}` }))
    expect(sent(f, `POST /api/backups/${SET}/export/ticket`)?.method).toBe('POST')
    await waitFor(() => expect(clicked).toHaveLength(1))
    expect(clicked[0].getAttribute('href')).toBe(`/api/backups/${SET}/export?ticket=t-1`)
    expect(clicked[0].download).toBe(`${SET}.tar`)
  } finally {
    click.mockRestore()
  }
})

test('Show recovery key re-auths first; the key arrives only from the POST and only then', async () => {
  const reauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: () => {}, requestReauth: reauth })
  let n = 0
  const f = stubFetch(base(true, {
    [POST_KEY]: () => (++n === 1 ? res({ code: 'reauth_required', message: 'a recent sign-in is needed' }, 403)
      : res({ key_id: 'k1', recovery_key: 'AAAA-BBBB-CCCC-DDDD' })),
  }))
  open()
  await screen.findByRole('button', { name: 'Show recovery key' })
  expect(sent(f, POST_KEY)).toBeUndefined() // never fetched on mount
  await userEvent.click(screen.getByRole('button', { name: 'Show recovery key' }))
  expect(reauth).toHaveBeenCalledTimes(1)
  expect(await screen.findByText('AAAA-BBBB-CCCC-DDDD')).toBeInTheDocument()
  expect(f.mock.calls.filter((c) => c[0] === '/api/backups/encryption/recovery-key' && c[1]?.method === 'POST')).toHaveLength(2)
})

test('the acknowledgement is what records the key: the state flips only after the ack route takes', async () => {
  let acked = false
  const f = stubFetch(base(true, {
    'GET /api/backups/encryption': () => state({ recovery_key_saved: acked }),
    [POST_KEY]: res({ key_id: 'k1', recovery_key: 'AAAA-BBBB-CCCC-DDDD' }),
    [POST_ACK]: () => { acked = true; return res({ key_id: 'k1', recovery_key_saved: true }) },
  }))
  open()
  expect(await screen.findByText('not saved yet')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Show recovery key' }))
  await screen.findByText('AAAA-BBBB-CCCC-DDDD')
  const close = screen.getByRole('button', { name: 'Close', ...hid })
  expect(close).toBeDisabled()
  expect(sent(f, POST_ACK)).toBeUndefined() // ticking alone records nothing
  await userEvent.click(screen.getByRole('checkbox', { name: /saved the recovery key/, ...hid }))
  await userEvent.click(close)
  expect(sent(f, POST_ACK)?.method).toBe('POST')
  expect(await screen.findByText('saved')).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByText('AAAA-BBBB-CCCC-DDDD')).not.toBeInTheDocument())
  expect(document.body).not.toHaveTextContent('AAAA-BBBB-CCCC-DDDD')
})

test('a failed ack keeps the dialog open with the key, so the save is not lost', async () => {
  stubFetch(base(true, {
    [POST_KEY]: res({ key_id: 'k1', recovery_key: 'AAAA-BBBB-CCCC-DDDD' }),
    [POST_ACK]: res({ code: 'internal', message: 'ack failed' }, 500),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Show recovery key' }))
  await screen.findByText('AAAA-BBBB-CCCC-DDDD')
  await userEvent.click(screen.getByRole('checkbox', { name: /saved the recovery key/, ...hid }))
  await userEvent.click(screen.getByRole('button', { name: 'Close', ...hid }))
  expect(await screen.findByText('ack failed')).toBeInTheDocument()
  expect(document.body).toHaveTextContent('AAAA-BBBB-CCCC-DDDD')
})

test('turning encryption on shows the recovery key once; it cannot close until acknowledged and is gone after', async () => {
  let n = 0
  const f = stubFetch(base(false, {
    'GET /api/backups/encryption': () => state({ encrypt: ++n > 1, key_id: 'k1', recovery_key_saved: n > 1 }),
    'PUT /api/backups/encryption': res({ encrypt: true, key_id: 'k1', recovery_key: 'RK-SECRET-123' }),
    [POST_ACK]: res({ key_id: 'k1', recovery_key_saved: true }),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Turn encryption on' }))
  expect(body(f, 'PUT /api/backups/encryption')).toEqual({ encrypt: true })
  expect(await screen.findByText('RK-SECRET-123')).toBeInTheDocument()
  const close = screen.getByRole('button', { name: 'Close', ...hid })
  expect(close).toBeDisabled()
  await userEvent.click(screen.getByRole('checkbox', { name: /saved the recovery key/, ...hid }))
  await userEvent.click(close)
  await waitFor(() => expect(screen.queryByText('RK-SECRET-123')).not.toBeInTheDocument())
  expect(document.body).not.toHaveTextContent('RK-SECRET-123')
})

test('the recovery key stays on screen when the state reload after the switch fails', async () => {
  let gets = 0
  stubFetch(base(false, {
    'GET /api/backups/encryption': () => (++gets === 1 ? state({ encrypt: false, key_id: null, recovery_key_saved: false })
      : res({ code: 'internal', message: 'reload failed' }, 500)),
    'PUT /api/backups/encryption': res({ encrypt: true, key_id: 'k1', recovery_key: 'RK-SECRET-123' }),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Turn encryption on' }))
  await screen.findByText('RK-SECRET-123')
  expect(await screen.findByText('reload failed')).toBeInTheDocument()
  expect(screen.getByText('RK-SECRET-123')).toBeInTheDocument()
})

test('a dialog the browser closes before the key is acknowledged opens again', async () => {
  stubFetch(base(false, {
    'PUT /api/backups/encryption': res({ encrypt: true, key_id: 'k1', recovery_key: 'RK-SECRET-123' }),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Turn encryption on' }))
  await screen.findByText('RK-SECRET-123')
  const d = document.querySelector('dialog')!
  d.removeAttribute('open') // a second Escape: the browser closes it without a preventable cancel
  d.dispatchEvent(new Event('close'))
  expect(d).toHaveAttribute('open')
})

test('turning encryption off asks first and shows no key', async () => {
  const f = stubFetch(base(true, {
    'GET /api/backups/encryption': state({ encrypt: true }),
    'PUT /api/backups/encryption': res({ encrypt: false, key_id: 'k1', recovery_key: null }),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Turn encryption off' }))
  expect(sent(f, 'PUT /api/backups/encryption')).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Confirm turn off' }))
  expect(body(f, 'PUT /api/backups/encryption')).toEqual({ encrypt: false })
  expect(screen.queryByText('Backup recovery key')).not.toBeInTheDocument()
})

test('an encryption conflict is shown as the error', async () => {
  stubFetch(base(false, { 'PUT /api/backups/encryption': res({ code: 'conflict', message: 'key could not be created' }, 409) }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Turn encryption on' }))
  expect(await screen.findByText('key could not be created')).toBeInTheDocument()
})

test('restore: key_required, wrong_key, then success; the key is never left in the page', async () => {
  let n = 0
  const f = stubFetch(base(true, {
    [POST_PREVIEW]: () => (++n === 1 ? conflict('key_required') : n === 2 ? conflict('wrong_key') : res(preview())),
    [POST_APPLY]: res({ job_id: 8 }, 202),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: `Restore ${SET}` }))
  const d = within(await screen.findByRole('dialog', hid))
  expect(d.getByRole('button', { name: 'Apply restore', ...hid })).toBeDisabled()
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  expect(await d.findByText(/enter its recovery key/, undefined, undefined)).toBeInTheDocument()
  await userEvent.type(d.getByLabelText('Recovery key'), 'WRONG-KEY')
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  expect(await d.findByText(/does not match/)).toBeInTheDocument()
  expect(d.getByLabelText('Recovery key')).toHaveValue('')
  await userEvent.type(d.getByLabelText('Recovery key'), 'RIGHT-KEY')
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  expect(await d.findByText(/checksum ok/)).toBeInTheDocument()
  expect(d.getByText(/Rotated secrets: API_KEY/)).toBeInTheDocument()
  expect(d.getByText(/Restarts: sonarr/)).toBeInTheDocument()
  expect(d.getByText('ports differ')).toBeInTheDocument()
  expect(d.getByText(/main: now sha256:aaa, backup sha256:bbb/)).toBeInTheDocument()
  const posts = f.mock.calls.filter((c) => c[1]?.method === 'POST')
  expect(JSON.parse(posts.at(-1)![1]!.body as string)).toEqual({ app: 'sonarr', recovery_key: 'RIGHT-KEY' })
  await userEvent.click(d.getByRole('button', { name: 'Apply restore', ...hid }))
  expect(body(f, POST_APPLY)).toEqual({ app: 'sonarr', recovery_key: 'RIGHT-KEY' })
  expect(await screen.findByLabelText('Job 8')).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent('RIGHT-KEY')
  expect(document.body).not.toHaveTextContent('WRONG-KEY')
})

test('the preview says which key made the set, and repeats the API note when it differs', async () => {
  let n = 0
  const warning = "this set was encrypted with a different backup key; restoring it needs that key's recovery text"
  stubFetch(base(true, {
    [POST_PREVIEW]: () => (++n === 1 ? conflict('key_required') : res(preview({ key_id: 'other', warnings: [warning] }))),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: `Restore ${SET}` }))
  const d = within(await screen.findByRole('dialog', hid))
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  await userEvent.type(await d.findByLabelText('Recovery key'), 'RIGHT-KEY')
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  expect(await d.findByText(/Encrypted with backup key other/)).toBeInTheDocument()
  expect(d.getByText(/different backup key/)).toBeInTheDocument()
})

test('the preview of a plain set says no recovery key is needed', async () => {
  let n = 0
  stubFetch(base(false, {
    'GET /api/backups': res([set({ encrypted: false, key_id: null })]),
    [POST_PREVIEW]: () => (++n === 1 ? res(preview({ encrypted: false, key_id: null, warnings: [] })) : res(preview())),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: `Restore ${SET}` }))
  const d = within(await screen.findByRole('dialog', hid))
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  expect(await d.findByText(/Stored unencrypted; no recovery key is needed/)).toBeInTheDocument()
})

test('a failed Apply keeps the recovery key for the retry', async () => {
  let p = 0
  let a = 0
  const f = stubFetch(base(true, {
    [POST_PREVIEW]: () => (++p === 1 ? conflict('key_required') : res(preview())),
    [POST_APPLY]: () => (++a === 1 ? res({ code: 'internal', message: 'boom' }, 500) : res({ job_id: 9 }, 202)),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: `Restore ${SET}` }))
  const d = within(await screen.findByRole('dialog', hid))
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  await userEvent.type(await d.getByLabelText('Recovery key'), 'RIGHT-KEY')
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  await d.findByText(/checksum ok/)
  await userEvent.click(d.getByRole('button', { name: 'Apply restore', ...hid }))
  expect(await d.findByText('boom')).toBeInTheDocument()
  await userEvent.click(d.getByRole('button', { name: 'Apply restore', ...hid }))
  expect(await screen.findByLabelText('Job 9')).toBeInTheDocument()
  const applies = f.mock.calls.filter((c) => c[0] === `/api/backups/${SET}/restore/apply`)
  expect(applies.map((c) => JSON.parse(c[1]!.body as string).recovery_key)).toEqual(['RIGHT-KEY', 'RIGHT-KEY'])
})

test('a malformed recovery key shows its message, and a failed checksum blocks Apply', async () => {
  let n = 0
  const malformed = res({ code: 'validation_error', message: 'invalid', detail: { errors: [{ loc: ['recovery_key'], msg: 'not a recovery key', type: 'value_error' }] } }, 422)
  stubFetch(base(true, {
    [POST_PREVIEW]: () => (++n === 1 ? conflict('key_required') : n === 2 ? malformed : res(preview({ sha256_ok: false }))),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: `Restore ${SET}` }))
  const d = within(await screen.findByRole('dialog', hid))
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  await userEvent.type(await d.getByLabelText('Recovery key'), 'bad')
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  expect(await d.findByText('not a recovery key')).toBeInTheDocument()
  await userEvent.type(d.getByLabelText('Recovery key'), 'good')
  await userEvent.click(d.getByRole('button', { name: 'Preview', ...hid }))
  expect(await d.findByText(/checksum FAILED/)).toBeInTheDocument()
  expect(d.getByRole('button', { name: 'Apply restore', ...hid })).toBeDisabled()
})

test('Save on the policy form is busy while the request is out, so a double click saves once', async () => {
  const put = held()
  const f = stubFetch(base(false, { 'PUT /api/settings/backups': put.route }))
  open()
  await row()
  await userEvent.clear(screen.getByLabelText('Keep daily'))
  await userEvent.type(screen.getByLabelText('Keep daily'), '9')
  await userEvent.dblClick(screen.getByRole('button', { name: 'Save' }))
  expect(sentCount(f, 'PUT /api/settings/backups')).toBe(1)
  expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-busy', 'true')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  await put.answer()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
})
