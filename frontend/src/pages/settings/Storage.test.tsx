import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { AuthProvider } from '../../auth/AuthContext'
import { NAV } from '../../nav'
import { held, res, sent, sentCount, stubEventSource, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { check } from '../../test/stepProps'
import { Storage } from './Storage'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const paths = (read_only: string[] = [], reasons: Record<string, string> = {}) => res({
  values: { config_root: '/srv/hull/config', data_root: '/srv/hull/data', backup_target: null, virtual_root: null, virtual_library: false, virtual_ready_tag: false, virtual_ready_collection: '', virtual_ready_daily: 5 }, read_only, read_only_reasons: reasons, own_route: {},
})
const media = (over = {}) => res({
  values: { puid: 911, pgid: 911, umask: '002', categories: ['tv-sonarr', 'radarr'], libraries: ['movies'], ...over },
  read_only: [], read_only_reasons: {}, own_route: {},
})
const routes = (extra = {}) => ({ 'GET /api/settings/paths': paths(), 'GET /api/settings/media': media(), ...extra })
const doctor = (...checks: unknown[]) => res({ version: 1, checks, summary: { ok: 0, info: 0, warn: 0, fail: 0 } })
const open = () => renderAt(<Storage />, '/settings/storage')

test('the nav has a Storage entry', () => {
  expect(NAV).toContainEqual({ path: '/settings/storage', label: 'Storage', section: 'Settings' })
})

test('read-only fields are text with the API reason, not inputs', async () => {
  stubFetch(routes({ 'GET /api/settings/paths': paths(['config_root', 'data_root', 'backup_target'], {
    config_root: 'Apps are installed, so this can not change.', data_root: 'Apps are installed, so this can not change.',
    backup_target: 'Not now.',
  }) }))
  open()
  const config = await screen.findByRole('group', { name: 'Config root' })
  expect(config).toHaveTextContent('/srv/hull/config')
  expect(config).toHaveAccessibleDescription('Apps are installed, so this can not change.')
  expect(screen.getByRole('group', { name: 'Backup target' })).toHaveTextContent('not set')
  expect(screen.queryByRole('textbox', { name: 'Config root' })).not.toBeInTheDocument()
  expect(screen.getAllByText(/Apps are installed, so this can not change/)).toHaveLength(2)
  expect(screen.getByLabelText('PUID')).toBeEnabled()
})

test('Save sends only the changed fields to their own group', async () => {
  const f = stubFetch(routes({ 'PUT /api/settings/paths': res({}), 'PUT /api/settings/media': res({}) }))
  open()
  await userEvent.clear(await screen.findByLabelText('Data root'))
  await userEvent.type(screen.getByLabelText('Data root'), '/mnt/data')
  await userEvent.clear(screen.getByLabelText('PUID'))
  await userEvent.type(screen.getByLabelText('PUID'), '1000')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/paths')?.body as string)).toEqual({ data_root: '/mnt/data' })
  expect(JSON.parse(sent(f, 'PUT /api/settings/media')?.body as string)).toEqual({ puid: 1000 })
})

test('the virtual media folder can be set, and an emptied one is saved as unset', async () => {
  const f = stubFetch(routes({
    'GET /api/settings/paths': res({
      values: { config_root: '/srv/hull/config', data_root: '/srv/hull/data', backup_target: null, virtual_root: '/mnt/virtual', virtual_library: false, virtual_ready_tag: false, virtual_ready_collection: '', virtual_ready_daily: 5 },
      read_only: [], read_only_reasons: {}, own_route: {},
    }),
    'PUT /api/settings/paths': res({}),
  }))
  open()
  const field = await screen.findByLabelText('Virtual media folder')
  expect(field).toHaveValue('/mnt/virtual')
  await userEvent.clear(field)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/paths')?.body as string)).toEqual({ virtual_root: null })
})

test('local files first is off, needs the virtual media folder, and is saved as a switch', async () => {
  const f = stubFetch(routes({ 'PUT /api/settings/paths': res({}) }))
  open()
  const toggle = await screen.findByLabelText('Local files first')
  expect(toggle).not.toBeChecked()
  await userEvent.click(toggle)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect((await screen.findAllByText('Set the virtual media folder first, or turn this off.')).length).toBeGreaterThan(0)
  expect(sentCount(f, 'PUT /api/settings/paths')).toBe(0)
  await userEvent.type(screen.getByLabelText('Virtual media folder'), '/mnt/virtual')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/paths')?.body as string)).toEqual({ virtual_root: '/mnt/virtual', virtual_library: true })
})

test('the tag for streamed titles is off, needs the virtual media folder, and is saved on its own', async () => {
  const f = stubFetch(routes({ 'PUT /api/settings/paths': res({}) }))
  open()
  const toggle = await screen.findByLabelText('Tag titles that can be streamed')
  expect(toggle).not.toBeChecked()
  await userEvent.click(toggle)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect((await screen.findAllByText('Set the virtual media folder first, or turn this off.')).length).toBeGreaterThan(0)
  expect(sentCount(f, 'PUT /api/settings/paths')).toBe(0)
  await userEvent.type(screen.getByLabelText('Virtual media folder'), '/mnt/virtual')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/paths')?.body as string)).toEqual({ virtual_root: '/mnt/virtual', virtual_ready_tag: true })
})

test('the collection to prepare is empty, and it is saved with a whole number of titles a day', async () => {
  const f = stubFetch(routes({ 'PUT /api/settings/paths': res({}) }))
  open()
  const name = await screen.findByLabelText('Prepare titles from a collection')
  const daily = screen.getByLabelText('Titles to prepare a day')
  expect(name).toHaveValue('')
  expect(daily).toHaveValue('5')
  await userEvent.type(name, ' Old films ')
  await userEvent.clear(daily)
  await userEvent.type(daily, '21')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect((await screen.findAllByText('Enter a number from 1 to 20.')).length).toBeGreaterThan(0)
  expect(sentCount(f, 'PUT /api/settings/paths')).toBe(0)
  await userEvent.clear(daily)
  await userEvent.type(daily, '3')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/paths')?.body as string)).toEqual({ virtual_ready_collection: 'Old films', virtual_ready_daily: 3 })
})

test('two collections are saved one per line without empty lines, and a third one is refused', async () => {
  const f = stubFetch(routes({ 'PUT /api/settings/paths': res({}) }))
  open()
  const name = await screen.findByLabelText('Prepare titles from a collection')
  await userEvent.type(name, ' Old films; and more {enter}{enter}Old shows{enter}Third')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect((await screen.findAllByText('Enter at most two names, one on each line.')).length).toBeGreaterThan(0)
  expect(name).toHaveAccessibleDescription(/Enter at most two names/)
  expect(sentCount(f, 'PUT /api/settings/paths')).toBe(0)
  await userEvent.type(name, '{backspace>5/}')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/paths')?.body as string)).toEqual({ virtual_ready_collection: 'Old films; and more\nOld shows' })
})

test('the hardlink badge is OK when both checks pass and shows the remedy when one fails', async () => {
  const f = stubFetch(routes({ 'POST /api/settings/storage/check': doctor(check('storage.same_device'), check('storage.hardlink')) }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Run storage check' }))
  expect(await screen.findByText('Hardlinks: OK')).toHaveAttribute('data-hardlinks', 'ok')
  expect(sent(f, 'POST /api/settings/storage/check')?.headers['X-CSRF-Token']).toBe('tok')
  vi.unstubAllGlobals()
  stubFetch(routes({ 'POST /api/settings/storage/check': doctor(
    check('storage.same_device', 'fail', { hint: 'put both on one filesystem' }), check('storage.hardlink', 'warn', { hint: 'run hull setup' })) }))
  await userEvent.click(screen.getByRole('button', { name: 'Run storage check' }))
  const badge = await screen.findByText('put both on one filesystem', { selector: 'p' })
  expect(badge).toHaveAttribute('data-hardlinks', 'fail')
  expect(screen.queryByText('Hardlinks: OK')).toBeNull()
})

test('the ownership preview shows the counts and samples; Fix and Re-create run jobs', async () => {
  const f = stubFetch(routes({
    'POST /api/settings/storage/ownership/preview': res({
      roots: [{ root: '/srv/hull/data', entries: 40, wrong: 7, wrong_bytes: 1, samples: ['/srv/hull/data/a'] }],
      entries: 40, wrong: 7, skipped_mounts: 2, truncated: true,
    }),
    'POST /api/settings/storage/ownership': res({ job_id: 5 }, 202),
    'POST /api/settings/storage/layout': res({ job_id: 6 }, 202),
  }))
  open()
  await userEvent.click(await screen.findByLabelText('Include other mounts'))
  await userEvent.click(screen.getByRole('button', { name: 'Preview ownership' }))
  const box = await screen.findByLabelText('Ownership preview')
  expect(box).toHaveTextContent('7 of 40 entries have the wrong owner; 2 other mounts skipped; the scan stopped at its limit')
  expect(box).toHaveTextContent('/srv/hull/data: 7 of 40 (e.g. /srv/hull/data/a)')
  expect(JSON.parse(sent(f, 'POST /api/settings/storage/ownership/preview')?.body as string)).toEqual({ cross_mounts: true })
  await userEvent.click(screen.getByRole('button', { name: 'Fix ownership' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Confirm fix ownership' }))
  await screen.findByRole('region', { name: 'Job 5' })
  expect(screen.getByRole('button', { name: 'Fix ownership' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Re-create layout' })).toBeDisabled()
})

// These two jobs rewrite owners and modes across the whole data tree, so a click only asks; nothing is sent until Confirm.
test('Fix ownership names the folders and the ids, and sends nothing until it is confirmed', async () => {
  const f = stubFetch(routes({ 'POST /api/settings/storage/ownership': res({ job_id: 5 }, 202) }))
  open()
  await userEvent.click(await screen.findByLabelText('Include other mounts'))
  await userEvent.click(screen.getByRole('button', { name: 'Fix ownership' }))
  const ask = await screen.findByRole('dialog', { name: 'Fix ownership?' })
  expect(ask).toHaveTextContent('/srv/hull/data')
  expect(ask).toHaveTextContent('/srv/hull/config')
  expect(ask).toHaveTextContent('911:911')
  expect(ask).toHaveTextContent('Other mounts are included')
  expect(sentCount(f, 'POST /api/settings/storage/ownership')).toBe(0)
  await userEvent.click(within(ask).getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(sentCount(f, 'POST /api/settings/storage/ownership')).toBe(0)
  await userEvent.click(screen.getByRole('button', { name: 'Fix ownership' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Confirm fix ownership' }))
  await screen.findByRole('region', { name: 'Job 5' })
  expect(JSON.parse(sent(f, 'POST /api/settings/storage/ownership')?.body as string)).toEqual({ cross_mounts: true })
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('Re-create layout asks first, then queues the job on Confirm', async () => {
  const f = stubFetch(routes({ 'POST /api/settings/storage/layout': res({ job_id: 6 }, 202) }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Re-create layout' }))
  const ask = await screen.findByRole('dialog', { name: 'Re-create the folder layout?' })
  expect(ask).toHaveTextContent('/srv/hull/data')
  expect(ask).toHaveTextContent('911:911')
  expect(sentCount(f, 'POST /api/settings/storage/layout')).toBe(0)
  await userEvent.click(within(ask).getByRole('button', { name: 'Confirm re-create layout' }))
  await screen.findByRole('region', { name: 'Job 6' })
  expect(sentCount(f, 'POST /api/settings/storage/layout')).toBe(1)
})

test('both jobs go through the password prompt and run once it is answered', async () => {
  let layout = 0
  const f = stubFetch(routes({
    'GET /api/auth/setup': res({ setup_required: false }),
    'GET /api/auth/session': res({ username: 'admin' }),
    'POST /api/auth/reauth': res({}),
    'POST /api/settings/storage/layout': () => (++layout === 1 ? res({ code: 'reauth_required', message: 'confirm your password' }, 403) : res({ job_id: 6 }, 202)),
  }))
  render(<MemoryRouter><AuthProvider><Storage /></AuthProvider></MemoryRouter>)
  await userEvent.click(await screen.findByRole('button', { name: 'Re-create layout' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Confirm re-create layout' }))
  await userEvent.type(await screen.findByLabelText('Password'), 'TEST-pw')
  await userEvent.click(screen.getByRole('button', { name: 'Confirm' }))
  await screen.findByRole('region', { name: 'Job 6' })
  expect(layout).toBe(2)
  expect(sentCount(f, 'POST /api/auth/reauth')).toBe(1)
})

test('the confirm text only promises a password prompt when one is actually coming', async () => {
  const f = stubFetch(routes({
    'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: new Date(Date.now() + 60_000).toISOString() }),
  }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Re-create layout' }))
  const first = await screen.findByRole('dialog', { name: 'Re-create the folder layout?' })
  // the session probe may still have been in flight for that first click: reopen the confirmation once it answered
  await waitFor(() => expect(sentCount(f, 'GET /api/auth/session')).toBe(1))
  await act(async () => undefined)
  await userEvent.click(within(first).getByRole('button', { name: 'Cancel' }))
  await userEvent.click(screen.getByRole('button', { name: 'Re-create layout' }))
  const ask = await screen.findByRole('dialog', { name: 'Re-create the folder layout?' })
  expect(ask).toHaveTextContent('no password is asked')
  expect(ask).not.toHaveTextContent('You confirm your password first')
})

test('the confirm text asks for the password when the sign-in has lapsed', async () => {
  const f = stubFetch(routes({ 'GET /api/auth/session': res({ username: 'admin', reauth_valid_until: null }) }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Fix ownership' }))
  const ask = await screen.findByRole('dialog', { name: 'Fix ownership?' })
  await waitFor(() => expect(sentCount(f, 'GET /api/auth/session')).toBe(1))
  await waitFor(() => expect(ask).toHaveTextContent('You confirm your password first.'))
  expect(ask).not.toHaveTextContent('no password is asked')
})

test('removing a category shows what was left in place; a new one shows what was created', async () => {
  const f = stubFetch(routes({
    'PUT /api/settings/media': res({
      values: {}, read_only: [], read_only_reasons: {}, own_route: {}, created: ['torrents/music'], left_in_place: ['torrents/radarr'],
    }),
  }))
  open()
  const cats = within(await screen.findByRole('list', { name: 'Categories' }))
  await userEvent.click(cats.getByRole('button', { name: 'Remove radarr' }))
  await userEvent.type(screen.getByLabelText('New category'), 'music')
  await userEvent.click(screen.getByRole('button', { name: 'Add category' }))
  expect(screen.getByText(/Folders you take off the list stay on disk/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Created: torrents/music.')).toBeInTheDocument()
  expect(screen.getByText('Left in place (nothing is deleted): torrents/radarr.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/media')?.body as string)).toEqual({ categories: ['tv-sonarr', 'music'] })
})

test('both lists go out together, and the answer says when there was nothing to create', async () => {
  const f = stubFetch(routes({ 'PUT /api/settings/media': res({ created: [], left_in_place: [] }) }))
  open()
  await userEvent.click(await screen.findByRole('button', { name: 'Remove radarr' }))
  await userEvent.type(screen.getByLabelText('New library'), 'shows{Enter}')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Nothing to create.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/media')?.body as string)).toEqual({ categories: ['tv-sonarr'], libraries: ['movies', 'shows'] })
})

test('a refused folder name shows under the lists, and nothing claims success', async () => {
  stubFetch(routes({
    'PUT /api/settings/media': res({
      code: 'validation_error', message: 'invalid media settings',
      detail: { errors: [{ loc: ['media'], msg: 'not a folder name', type: 'value_error' }] },
    }, 422),
  }))
  open()
  await userEvent.type(await screen.findByLabelText('New category'), 'a/b{Enter}')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('not a folder name')).toBeInTheDocument()
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
  // editing the list again takes the message away
  await userEvent.click(screen.getByRole('button', { name: 'Remove a/b' }))
  expect(screen.queryByText('not a folder name')).not.toBeInTheDocument()
})

test('a field error on a list shows at that list', async () => {
  stubFetch(routes({
    'PUT /api/settings/media': res({
      code: 'validation_error', message: 'bad', detail: { errors: [{ loc: ['body', 'categories'], msg: 'tv is reserved', type: 'value_error' }] },
    }, 422),
  }))
  open()
  await userEvent.type(await screen.findByLabelText('New category'), 'tv{Enter}')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('tv is reserved')).toBeInTheDocument()
  expect(screen.getByRole('group', { name: 'Categories' })).toHaveAccessibleDescription(/tv is reserved/)
})

// Three sections, one bar: what was saved stays saved, and the bar names the part that was not.
test('when the second save fails, the bar says what was saved and what was not', async () => {
  const f = stubFetch(routes({
    'PUT /api/settings/paths': res({}),
    'PUT /api/settings/media': res({ code: 'internal', message: 'disk full' }, 500),
  }))
  open()
  await userEvent.type(await screen.findByLabelText('Backup target'), '/mnt/backup')
  await userEvent.clear(screen.getByLabelText('Umask'))
  await userEvent.type(screen.getByLabelText('Umask'), '022')
  await userEvent.click(screen.getByRole('button', { name: 'Remove radarr' }))
  expect(screen.getByText('3 unsaved changes')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText(/Saved Folders\. Could not save Owner and permissions: .*disk full.* Not tried: Categories and libraries\./)).toBeInTheDocument()
  expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
  expect(sentCount(f, 'PUT /api/settings/media')).toBe(1)
  expect(JSON.parse(sent(f, 'PUT /api/settings/paths')?.body as string)).toEqual({ backup_target: '/mnt/backup' })
})

test('values the API can not take are stopped before the request', async () => {
  const f = stubFetch(routes())
  open()
  await userEvent.clear(await screen.findByLabelText('Umask'))
  await userEvent.type(screen.getByLabelText('Umask'), '9')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Enter three digits from 0 to 7, for example 002.')).toBeInTheDocument()
  expect(sentCount(f, 'PUT /api/settings/media')).toBe(0)
})

test('a list the API has locked is text', async () => {
  stubFetch(routes({ 'GET /api/settings/media': res({
    values: { puid: 911, pgid: 911, umask: '002', categories: ['tv'], libraries: [] },
    read_only: ['categories', 'libraries'], read_only_reasons: { categories: 'Not now.', libraries: 'Not now.' }, own_route: {},
  }) }))
  open()
  expect(await screen.findByRole('group', { name: 'Categories' })).toHaveTextContent('tv')
  expect(screen.getByRole('group', { name: 'Libraries' })).toHaveTextContent('none')
  expect(screen.queryByLabelText('New category')).not.toBeInTheDocument()
})

// The 422 names the field it is about; the message belongs at that field, not only in the save bar.
test('a 422 on the folders form shows its message at the field it names and marks only that field invalid', async () => {
  stubFetch(routes({
    'PUT /api/settings/media': res({
      code: 'validation_error', message: 'invalid media settings',
      detail: { errors: [{ loc: ['body', 'puid'], msg: 'must be a number from 1 to 2147483647', type: 'value_error' }] },
    }, 422),
  }))
  open()
  const puid = await screen.findByLabelText('PUID')
  await userEvent.clear(puid)
  await userEvent.type(puid, '0')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('must be a number from 1 to 2147483647')).toBeInTheDocument()
  expect(puid).toHaveAttribute('aria-invalid', 'true')
  expect(puid).toHaveAccessibleDescription(/must be a number from 1 to 2147483647/)
  expect(screen.getByLabelText('PGID')).not.toHaveAttribute('aria-invalid')
  expect(screen.getByText('invalid media settings')).toBeInTheDocument()
})

// A double click used to send the same save twice: the button now reports busy and refuses the second click.
test('Save is busy while the request is out, so a double click saves once', async () => {
  const put = held()
  const f = stubFetch(routes({ 'PUT /api/settings/media': put.route }))
  open()
  await userEvent.clear(await screen.findByLabelText('PUID'))
  await userEvent.type(screen.getByLabelText('PUID'), '1000')
  await userEvent.dblClick(screen.getByRole('button', { name: 'Save' }))
  expect(sentCount(f, 'PUT /api/settings/media')).toBe(1)
  expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-busy', 'true')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  await put.answer()
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
})

test.each([
  ['answers later', media({ puid: 1000 })],
  ['fails', res({ code: 'internal', message: 'no answer' }, 500)],
])('a saved value does not revert on screen while the other reload is out, nor when it %s', async (_name, reply) => {
  const late = held(reply)
  let mediaReads = 0
  const f = stubFetch(routes({
    'GET /api/settings/media': (init: RequestInit) => (mediaReads++ ? (late.route as (i: RequestInit) => ReturnType<typeof res>)(init) : media()),
    // a new object each time, as from the server
    'GET /api/settings/paths': () => paths(),
    'PUT /api/settings/media': res({}),
  }))
  open()
  const puid = await screen.findByLabelText('PUID')
  await userEvent.clear(puid)
  await userEvent.type(puid, '1000')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  await waitFor(() => expect(sentCount(f, 'GET /api/settings/paths')).toBe(2))
  await waitFor(() => expect(sentCount(f, 'GET /api/settings/media')).toBe(2))
  expect(screen.getByLabelText('PUID')).toHaveValue('1000')
  await late.answer()
  expect(screen.getByLabelText('PUID')).toHaveValue('1000')
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
})

test('a name that was typed but not added counts as a change once the field is left, and is saved', async () => {
  const f = stubFetch(routes({ 'PUT /api/settings/media': res({ created: ['torrents/music'], left_in_place: [] }) }))
  open()
  await userEvent.type(await screen.findByLabelText('New category'), 'music')
  await userEvent.tab()
  expect(screen.getByText('1 unsaved change')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Created: torrents/music.')).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'PUT /api/settings/media')?.body as string)).toEqual({ categories: ['tv-sonarr', 'radarr', 'music'] })
})
