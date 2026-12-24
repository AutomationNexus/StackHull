import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubEventSource, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { appLine } from './appLines'
import { Store } from './Store'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const app = (id: string, group: string, has_icon = false) => ({ id, name: id, group, installed: false, state: 'absent', has_icon, capabilities: [], install_note: null })
const list = res({ apps: [app('heimdall', 'manage', true), app('traefik', 'builtin'), app('radarr', 'media')] })

test('groups apps and hides builtin', async () => {
  stubFetch({ 'GET /api/apps?installed=false': list, 'GET /api/custom-apps': res([]) })
  renderAt(<Store />, '/store')
  const dash = await screen.findByRole('region', { name: 'manage' })
  expect(within(dash).getByRole('button', { name: 'Install heimdall' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'media' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'builtin' })).toBeNull()
  expect(screen.queryByText('traefik')).toBeNull()
})

test('Install previews, confirms, applies and shows the job', async () => {
  const f = stubFetch({
    'GET /api/apps?installed=false': list,
    'GET /api/custom-apps': res([]),
    'POST /api/apps/heimdall/install/preview': res({
      app: 'heimdall', installed: false, missing_requires: ['db'], order: ['db', 'heimdall'],
      requires: [{ app: 'db', installed: false }], will_connect_to: [], one_shot: [],
      storage: { config_path: '/cfg/heimdall', data_root: '/data', hardlink: null },
      exposure: { mode: 'lan', allowed: ['lan'], url: null }, auth: { mode: 'sso', allowed: ['sso'], bypass_paths: [] },
    }),
    'POST /api/apps/heimdall/install': res({ job_id: 9 }, 202),
  })
  renderAt(<Store />, '/store')
  await userEvent.click(await screen.findByRole('button', { name: 'Install heimdall' }))
  const summary = await screen.findByRole('dialog', { name: 'Install summary' })
  expect(summary).toHaveTextContent('Install db, heimdall.')
  expect(within(summary).getByText('db: will be installed')).toBeInTheDocument()
  expect(sent(f, 'POST /api/apps/heimdall/install')).toBeUndefined() // not before the confirm
  await userEvent.click(screen.getByRole('button', { name: 'Confirm install' }))
  expect(await screen.findByRole('region', { name: 'Job 9' })).toBeInTheDocument()
  const init = sent(f, 'POST /api/apps/heimdall/install')
  expect(JSON.parse(init?.body as string)).toEqual({ with_requires: true })
  expect(init?.headers['X-CSRF-Token']).toBe('tok')
})

test('a refused install shows the server message', async () => {
  stubFetch({
    'GET /api/apps?installed=false': list,
    'GET /api/custom-apps': res([]),
    'POST /api/apps/radarr/install/preview': res({ code: 'not_found', message: 'unknown app' }, 404),
  })
  renderAt(<Store />, '/store')
  await userEvent.click(await screen.findByRole('button', { name: 'Install radarr' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('unknown app')
})

test('cards show the app icon only when the app has one', async () => {
  stubFetch({ 'GET /api/apps?installed=false': list, 'GET /api/custom-apps': res([]) })
  renderAt(<Store />, '/store')
  const dash = await screen.findByRole('region', { name: 'manage' })
  expect(dash.querySelector('img')).toHaveAttribute('src', '/api/apps/heimdall/icon')
  const media = screen.getByRole('region', { name: 'media' })
  expect(media.querySelector('img')).toBeNull()
  expect(within(media).getByText('R')).toBeInTheDocument()
})

const custom = (id: string, installed: boolean) => ({ id, slug: id.slice(7), installed })

test('the custom group lists the saved definitions; the Custom app entry is in the page head', async () => {
  stubFetch({
    'GET /api/apps?installed=false': res({ apps: [app('custom-demo', 'custom'), app('radarr', 'media')] }),
    'GET /api/custom-apps': res([custom('custom-demo', false), custom('custom-live', true)]),
  })
  renderAt(<Store />, '/store')
  const group = await screen.findByRole('region', { name: 'Custom apps' })
  expect(screen.getByRole('link', { name: 'Custom app' })).toHaveAttribute('href', '/store/custom/new')
  expect(await within(group).findByRole('link', { name: 'Edit custom-demo' })).toHaveAttribute('href', '/store/custom/custom-demo')
  expect(within(group).getByRole('button', { name: 'Install custom-demo' })).toBeInTheDocument()
  expect(within(group).queryByRole('button', { name: 'Install custom-live' })).toBeNull() // installed
  expect(screen.getAllByText('custom-demo')).toHaveLength(1) // listed once, from the custom API
})

test('deleting an installed custom app shows the API reason; a delete that works reloads the list', async () => {
  let gone = false
  stubFetch({
    'GET /api/apps?installed=false': list,
    'GET /api/custom-apps': () => res(gone ? [] : [custom('custom-live', true)]),
    'DELETE /api/custom-apps/custom-live': () => (gone
      ? res({}, 204)
      : res({ code: 'conflict', message: 'custom-live is installed; remove it first' }, 409)),
  })
  renderAt(<Store />, '/store')
  await userEvent.click(await screen.findByRole('button', { name: 'Delete custom-live' }))
  const dlg = await screen.findByRole('dialog', { name: 'Delete custom app' })
  await userEvent.click(within(dlg).getByRole('button', { name: 'Confirm delete' }))
  expect(await within(dlg).findByRole('alert')).toHaveTextContent('custom-live is installed; remove it first')
  gone = true
  await userEvent.click(within(dlg).getByRole('button', { name: 'Confirm delete' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog', { name: 'Delete custom app' })).toBeNull())
  await vi.waitFor(() => expect(screen.queryByText('custom-live')).toBeNull())
})

test('the search hides non-matching cards and keeps the section headings of matching ones', async () => {
  stubFetch({
    'GET /api/apps?installed=false': res({ apps: [app('heimdall', 'manage'), app('homarr', 'manage'), app('radarr', 'media')] }),
    'GET /api/custom-apps': res([custom('custom-demo', false)]),
  })
  renderAt(<Store />, '/store')
  await screen.findByRole('button', { name: 'Install radarr' })
  await userEvent.type(screen.getByRole('searchbox', { name: 'Search apps' }), 'HEIM')
  const dash = screen.getByRole('region', { name: 'manage' })
  expect(within(dash).getByRole('heading', { name: 'manage' })).toBeInTheDocument()
  expect(within(dash).getByRole('button', { name: 'Install heimdall' })).toBeInTheDocument()
  expect(within(dash).queryByRole('button', { name: 'Install homarr' })).toBeNull()
  expect(screen.queryByRole('region', { name: 'media' })).toBeNull()
  // the "Custom app" entry stays, the custom group's non-matching cards go
  const group = screen.getByRole('region', { name: 'Custom apps' })
  expect(screen.getByRole('link', { name: 'Custom app' })).toBeInTheDocument()
  expect(within(group).queryByRole('button', { name: 'Install custom-demo' })).toBeNull()
  await userEvent.clear(screen.getByRole('searchbox', { name: 'Search apps' }))
  expect(screen.getByRole('button', { name: 'Install homarr' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'media' })).toBeInTheDocument()
})

test('a card says in one line what the app is; an app with no line has only its name', async () => {
  stubFetch({ 'GET /api/apps?installed=false': res({ apps: [app('radarr', 'media'), app('unheard-of', 'media')] }), 'GET /api/custom-apps': res([]) })
  renderAt(<Store />, '/store')
  const cards = within(await screen.findByRole('region', { name: 'media' })).getAllByRole('listitem')
  expect(cards[0].querySelector('.store-card-line')).toHaveTextContent(appLine('radarr') as string)
  expect(cards[1].querySelector('.store-card-line')).toBeNull()
})

test('a search that matches nothing says so', async () => {
  stubFetch({ 'GET /api/apps?installed=false': list, 'GET /api/custom-apps': res([custom('custom-demo', false)]) })
  renderAt(<Store />, '/store')
  await screen.findByRole('button', { name: 'Install radarr' })
  await userEvent.type(screen.getByRole('searchbox', { name: 'Search apps' }), 'zzz')
  expect(screen.getByRole('heading', { name: 'No app matches' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^Install / })).toBeNull()
})

const filterList = res({
  apps: [app('heimdall', 'manage'), app('homarr', 'manage'), app('radarr', 'media'), app('sonarr', 'media'), app('traefik', 'builtin')],
})

test('the group filter narrows the panels and the result count follows both filters', async () => {
  stubFetch({ 'GET /api/apps?installed=false': filterList, 'GET /api/custom-apps': res([]) })
  renderAt(<Store />, '/store')
  await screen.findByRole('button', { name: 'Install radarr' })
  expect(screen.getByText('4 apps')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull() // only while a filter is active
  await userEvent.click(within(screen.getByRole('group', { name: 'Filter by stack' })).getByRole('button', { name: 'media' }))
  expect(screen.getByText('2 of 4 apps')).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'media' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'manage' })).toBeNull()
  await userEvent.type(screen.getByRole('searchbox', { name: 'Search apps' }), 'radarr')
  expect(screen.getByText('1 of 4 apps')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Install radarr' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Install sonarr' })).toBeNull()
})

test('Clear filters restores every group and the unfiltered count', async () => {
  stubFetch({ 'GET /api/apps?installed=false': filterList, 'GET /api/custom-apps': res([]) })
  renderAt(<Store />, '/store')
  await screen.findByRole('button', { name: 'Install radarr' })
  const search = screen.getByRole('searchbox', { name: 'Search apps' }) as HTMLInputElement
  const picker = within(screen.getByRole('group', { name: 'Filter by stack' }))
  await userEvent.type(search, 'radarr')
  await userEvent.click(picker.getByRole('button', { name: 'media' }))
  expect(picker.getByRole('button', { pressed: true })).toHaveTextContent('media')
  expect(screen.getByText('1 of 4 apps')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
  expect(screen.getByText('4 apps')).toBeInTheDocument()
  expect(picker.getByRole('button', { pressed: true })).toHaveTextContent('All stacks')
  expect(search.value).toBe('')
  expect(screen.getByRole('region', { name: 'manage' })).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'media' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
})

test('Install on a card is a secondary button; the accent belongs to the confirm dialog', async () => {
  stubFetch({
    'GET /api/apps?installed=false': list,
    'GET /api/custom-apps': res([custom('custom-demo', false)]),
  })
  renderAt(<Store />, '/store')
  expect(await screen.findByRole('button', { name: 'Install heimdall' })).not.toHaveClass('btn-primary')
  expect(screen.getByRole('button', { name: 'Install custom-demo' })).not.toHaveClass('btn-primary')
  expect(document.querySelector('.store .btn-primary')).toBeNull()
})

test('an installed custom app carries the installed badge; the lists load before they render', async () => {
  stubFetch({
    'GET /api/apps?installed=false': list,
    'GET /api/custom-apps': res([custom('custom-live', true), custom('custom-demo', false)]),
  })
  renderAt(<Store />, '/store')
  expect(screen.getByRole('region', { name: 'Custom apps' })).toHaveAttribute('aria-busy', 'true')
  const live = (await screen.findByRole('button', { name: 'Delete custom-live' })).closest('li') as HTMLElement
  expect(within(live).getByText('installed')).toBeInTheDocument()
  const demo = screen.getByRole('button', { name: 'Delete custom-demo' }).closest('li') as HTMLElement
  expect(within(demo).queryByText('installed')).toBeNull()
})

const deskGroup = (installed: string[]) => ({
  group: 'remote-desktop', title: 'remote-desktop server', exclusive: true, name: 'desk', fqdn: null,
  members: ['betterdesk', 'rustdesk'], installed, installed_member: installed.length === 1 ? installed[0] : null,
  parked: [], active_switch: null, aliases: [],
})

const rustdesk = (can: string[]) => ({
  ...app('rustdesk', 'remote'),
  switch: { group: 'remote-desktop', title: 't', exclusive: true, members: [], installed_member: null, parked_by: null, can_switch_from: can },
})

async function offered(groupOver: Record<string, unknown>, can: string[]) {
  stubFetch({
    'GET /api/apps?installed=false': res({ apps: [rustdesk(can)] }),
    'GET /api/custom-apps': res([]),
    'GET /api/switch-groups': res({ groups: [{ ...deskGroup(['betterdesk']), ...groupOver }] }),
  })
  renderAt(<Store />, '/store')
  const card = await screen.findByRole('region', { name: 'remote' })
  await within(card).findByText('remote-desktop server group')
  return card
}

test('a parked member gets no Switch, only a pointer to its page', async () => {
  const card = await offered({ parked: ['rustdesk'] }, ['betterdesk'])
  expect(within(card).queryByRole('button', { name: 'Switch to rustdesk' })).toBeNull()
  expect(within(card).getByRole('button', { name: 'Install rustdesk' })).toBeDisabled()
  expect(within(card).getByText(/rustdesk is parked after a switch/)).toBeInTheDocument()
  expect(within(card).getByRole('link', { name: 'Open rustdesk' })).toHaveAttribute('href', '/apps/rustdesk')
})

test('no Switch while a switch of the group is running', async () => {
  const card = await offered({ active_switch: 3 }, ['betterdesk'])
  expect(within(card).queryByRole('button', { name: 'Switch to rustdesk' })).toBeNull()
  expect(within(card).getByText(/A switch of the remote-desktop server is running/)).toBeInTheDocument()
})

test('no Switch from an app the member cannot be switched from', async () => {
  const card = await offered({}, [])
  expect(within(card).queryByRole('button', { name: 'Switch to rustdesk' })).toBeNull()
  expect(within(card).getByRole('button', { name: 'Install rustdesk' })).toBeDisabled()
})

test('a member of a switch group is badged; while another is installed Install is off with the reason and a Switch', async () => {
  const f = stubFetch({
    'GET /api/apps?installed=false': res({ apps: [rustdesk(['betterdesk'])] }),
    'GET /api/custom-apps': res([]),
    'GET /api/switch-groups': res({ groups: [deskGroup(['betterdesk'])] }),
    'GET /api/apps/rustdesk/switch/preview?from=betterdesk&keep_days=7': res({
      from_app: 'betterdesk', to_app: 'rustdesk', group: 'remote-desktop', title: 't', carries: ['the server key'], drops: [],
      files: [], ports: { released: [], new: [], shared: [] }, forwards: {}, dns: {}, relinks: [], keep_days: 7,
      preview_hash: 'h', rollback_note: 'Data created on rustdesk during the window is lost.', warnings: [],
    }),
  })
  renderAt(<Store />, '/store')
  const card = await screen.findByRole('region', { name: 'remote' })
  expect(await within(card).findByText('remote-desktop server group')).toBeInTheDocument()
  expect(within(card).getByRole('button', { name: 'Install rustdesk' })).toBeDisabled()
  expect(within(card).getByRole('button', { name: 'Install rustdesk' })).not.toHaveClass('btn-primary')
  expect(within(card).getByRole('note')).toHaveTextContent(
    'Only one remote-desktop server at a time: betterdesk is installed. Switch instead.')
  expect(sent(f, 'POST /api/apps/rustdesk/install/preview')).toBeUndefined()
  await userEvent.click(within(card).getByRole('button', { name: 'Switch to rustdesk' }))
  const dialog = await screen.findByRole('dialog', { name: 'Switch summary' })
  expect(await within(dialog).findByText('the server key')).toBeInTheDocument()
})

test('a member with no other member installed keeps its Install button', async () => {
  stubFetch({
    'GET /api/apps?installed=false': res({ apps: [app('rustdesk', 'remote')] }),
    'GET /api/custom-apps': res([]),
    'GET /api/switch-groups': res({ groups: [deskGroup([])] }),
  })
  renderAt(<Store />, '/store')
  expect(await screen.findByRole('button', { name: 'Install rustdesk' })).toBeEnabled()
})

test('a grandfathered dual install shows the warning', async () => {
  stubFetch({
    'GET /api/apps?installed=false': res({ apps: [app('radarr', 'media')] }),
    'GET /api/custom-apps': res([]),
    'GET /api/switch-groups': res({ groups: [deskGroup(['betterdesk', 'rustdesk'])] }),
  })
  renderAt(<Store />, '/store')
  expect(await screen.findByRole('note')).toHaveTextContent(/betterdesk and rustdesk are both installed.*Remove one/)
})

test('cards badge the host features an app needs, the domain it still needs and what it costs', async () => {
  const gpu = { ...app('immich', 'media'), capabilities: ['gpu'], install_note: 'Needs 4 GiB of RAM.' }
  const domain = { ...app('paperless', 'manage'), needs_domain: true }
  stubFetch({ 'GET /api/apps?installed=false': res({ apps: [gpu, domain] }), 'GET /api/custom-apps': res([]) })
  renderAt(<Store />, '/store')
  const media = await screen.findByRole('region', { name: 'media' })
  expect(within(media).getByText('GPU')).toBeInTheDocument()
  expect(within(media).getByText('Needs 4 GiB of RAM.')).toBeInTheDocument()
  const manage = screen.getByRole('region', { name: 'manage' })
  expect(within(manage).getByText('needs a domain')).toBeInTheDocument()
  expect(within(manage).queryByText(/of RAM/)).toBeNull()
})
