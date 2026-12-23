import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { MainMenu } from '../../components/shell/MainMenu'
import { MAIN_NAV } from '../../nav'
import { res, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { InstalledApps } from './InstalledApps'

afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

const app = (id: string, name: string, state: string, extra: Record<string, unknown> = {}) => ({
  id, name, group: 'media', installed: true, state, has_icon: false, source: 'bundled', update_available: false, ...extra,
})
const LIST = { apps: [app('plex', 'Plex', 'running', { url: 'https://plex.example.com' }), app('radarr', 'Radarr', 'stopped')] }

test('Apps comes straight after the two overview pages and starts with the installed apps', () => {
  expect(MAIN_NAV.slice(0, 3).map((n) => [n.path, n.label])).toEqual([['/', 'Dashboard'], ['/attention', 'Needs attention'], ['/apps', 'Apps']])
  expect(MAIN_NAV[2].pages[0]).toMatchObject({ path: '/apps', label: 'Installed' })
})

test('the page lists installed apps with status, open link and detail link', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(LIST) })
  renderAt(<InstalledApps />, '/apps')
  expect(await screen.findByRole('link', { name: 'Plex details' })).toHaveAttribute('href', '/apps/plex')
  expect(screen.getByRole('link', { name: 'Open Plex' })).toHaveAttribute('href', 'https://plex.example.com/')
  expect(screen.getByText('running')).toBeInTheDocument()
  expect(screen.getByText('stopped')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Add app' })).toHaveAttribute('href', '/store')
})

test('the filter narrows the list and says when nothing matches', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(LIST) })
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Plex details' })
  await userEvent.type(screen.getByRole('searchbox', { name: 'Filter installed apps' }), 'rad')
  expect(screen.queryByRole('link', { name: 'Plex details' })).toBeNull()
  expect(screen.getByRole('link', { name: 'Radarr details' })).toBeInTheDocument()
  await userEvent.type(screen.getByRole('searchbox', { name: 'Filter installed apps' }), 'zzz')
  expect(screen.getByText(/No installed app matches/)).toBeInTheDocument()
})

test('an empty host points at the store', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res({ apps: [] }) })
  renderAt(<InstalledApps />, '/apps')
  expect(await screen.findByText(/Nothing installed yet/)).toBeInTheDocument()
})

test('the Apps nav link is current on the list and on an app detail route, Dashboard is not', () => {
  stubFetch({}) // the menu reads the shell's attention answer, which `renderAt` provides
  const at = (p: string) => renderAt(<MainMenu fleet={false} />, p)
  const first = at('/apps/plex')
  expect(screen.getByRole('link', { name: 'Apps' })).toHaveAttribute('aria-current', 'true')
  expect(screen.getByRole('link', { name: 'Dashboard' })).not.toHaveAttribute('aria-current')
  first.unmount()
  at('/apps')
  expect(screen.getByRole('link', { name: 'Apps' })).toHaveAttribute('aria-current', 'page')
})

test('a pending update that only a manual apply takes reads manual only', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res({ apps: [
    app('plex', 'Plex', 'running', { update_available: true, update_manual_only: true }),
    app('radarr', 'Radarr', 'running', { update_available: true, update_manual_only: false }),
    app('sonarr', 'Sonarr', 'running', { update_available: false, update_manual_only: true }),
  ] }) })
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Plex details' })
  expect(screen.getAllByText('manual only')).toHaveLength(1)
})

// Grandfathered host ports are a text badge with an accessible name that names the app; the badge is
// never the only carrier (the row's detail link stays), and an app without them has no badge.
test('an app with grandfathered host ports shows a text badge with its accessible name', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res({ apps: [
    app('qbit', 'qBittorrent', 'running', { publish_legacy: true }),
    app('radarr', 'Radarr', 'stopped', { publish_legacy: false }),
  ] }) })
  renderAt(<InstalledApps />, '/apps')
  expect(await screen.findByRole('link', { name: 'qBittorrent details' })).toHaveAttribute('href', '/apps/qbit')
  const badge = screen.getByText('Legacy ports')
  expect(badge.closest('.badge')).toHaveAttribute('data-tone', 'warn')
  expect(badge).toHaveAccessibleName('Legacy ports open: qBittorrent')
  expect(screen.getAllByText('Legacy ports')).toHaveLength(1)
})

test('an app without grandfathered host ports has no badge', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(LIST) })
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Plex details' })
  expect(screen.queryByText('Legacy ports')).toBeNull()
})

test('a parked switch shows its banner on the list with a link to the new app', async () => {
  stubFetch({
    'GET /api/apps?installed=true': res(LIST),
    'GET /api/switches': res({ switches: [{
      id: 4, group: 'remote-desktop', from_app: 'betterdesk', to_app: 'rustdesk', state: 'parked', window_end: '2026-12-01T02:00:00Z',
      window_expired: false, restored: null, rollback_error: null, rollback_warnings: [], retained_path: null,
    }, { id: 3, group: 'remote-desktop', from_app: 'a', to_app: 'b', state: 'finalized', window_end: null, window_expired: false,
      restored: null, rollback_error: null, rollback_warnings: [], retained_path: null }] }),
  })
  renderAt(<InstalledApps />, '/apps')
  expect(await screen.findByText(/betterdesk is parked until 2026-12-01/)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Open rustdesk' })).toHaveAttribute('href', '/apps/rustdesk')
  expect(screen.getAllByRole('status')).toHaveLength(1) // the finalized one is not shown
})

test('an app with a pending update offer shows an "Update available" badge; the others do not', async () => {
  stubFetch({
    'GET /api/apps?installed=true': res({
      apps: [app('plex', 'Plex', 'running', { update_available: true }), app('radarr', 'Radarr', 'running')],
    }),
  })
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Plex details' })
  const plex = screen.getByRole('link', { name: 'Plex details' }).closest('li') as HTMLElement
  const radarr = screen.getByRole('link', { name: 'Radarr details' }).closest('li') as HTMLElement
  expect(within(plex).getByText('Update available')).toBeInTheDocument()
  expect(within(radarr).queryByText('Update available')).toBeNull()
})

const names = () => screen.getAllByRole('link', { name: / details$/ }).map((l) => l.textContent)
const MANY = { apps: [
  app('zed', 'Zed', 'running'), app('plex', 'Plex', 'stopped', { update_available: true }), app('radarr', 'Radarr', 'running'),
] }

test('the list is one list by default; By stack is remembered by this browser', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(MANY) })
  const first = renderAt(<InstalledApps />, '/apps')
  expect(await screen.findByRole('region', { name: 'All apps' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'By stack' }))
  expect(screen.getByRole('region', { name: 'media' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'All apps' })).toBeNull()
  first.unmount()
  renderAt(<InstalledApps />, '/apps')
  expect(await screen.findByRole('region', { name: 'media' })).toBeInTheDocument()
})

test('a favourite moves to the top and stays there after a reload', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(MANY) })
  const first = renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Zed details' })
  expect(names()).toEqual(['Plex', 'Radarr', 'Zed'])
  await userEvent.click(screen.getByRole('button', { name: 'Favourite Zed' }))
  expect(screen.getByRole('button', { name: 'Favourite Zed' })).toHaveAttribute('aria-pressed', 'true')
  expect(names()).toEqual(['Zed', 'Plex', 'Radarr'])
  first.unmount()
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Zed details' })
  expect(names()).toEqual(['Zed', 'Plex', 'Radarr'])
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Sort apps' }), 'Name')
  expect(names()).toEqual(['Plex', 'Radarr', 'Zed'])
  await userEvent.click(screen.getByRole('button', { name: 'Favourite Zed' }))
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Sort apps' }), 'Favourites first')
  expect(names()).toEqual(['Plex', 'Radarr', 'Zed'])
})

test('the state filter counts and narrows, and Clear filters brings everything back', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(MANY) })
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Zed details' })
  await userEvent.click(screen.getByRole('button', { name: 'Not running 1' }))
  expect(names()).toEqual(['Plex'])
  expect(screen.getByText('1 of 3 apps')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Running 2' }))
  expect(names()).toEqual(['Radarr', 'Zed'])
  await userEvent.click(screen.getByRole('button', { name: 'Updates 1' }))
  expect(names()).toEqual(['Plex'])
  await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
  expect(names()).toHaveLength(3)
})

test('an app that updates by itself carries an Auto-update badge; a failed read leaves it out', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(MANY), 'GET /api/updates': res([
    { app: 'radarr', container: 'radarr', auto_update_effective: true }, { app: 'zed', container: 'zed', auto_update_effective: false },
  ]) })
  const first = renderAt(<InstalledApps />, '/apps')
  const badge = await screen.findByText('Auto-update')
  expect(badge.closest('li')).toHaveTextContent('Radarr')
  first.unmount()
  stubFetch({ 'GET /api/apps?installed=true': res(MANY) })
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Zed details' })
  expect(screen.queryByText('Auto-update')).toBeNull()
})

test('Select all shown picks what the filter shows, and the bar says when a filter hides part of the selection', async () => {
  stubFetch({ 'GET /api/apps?installed=true': res(MANY) })
  renderAt(<InstalledApps />, '/apps')
  await screen.findByRole('link', { name: 'Zed details' })
  expect(screen.queryByRole('region', { name: 'Selected apps' })).toBeNull()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Select all shown' }))
  const bar = screen.getByRole('region', { name: 'Selected apps' })
  expect(bar).toHaveTextContent('3 selected')
  await userEvent.type(screen.getByRole('searchbox', { name: 'Filter installed apps' }), 'plex')
  expect(bar).toHaveTextContent('3 selected (2 hidden by the filter)')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Select Plex' }))
  expect(bar).toHaveTextContent('2 selected (2 hidden by the filter)')
  await userEvent.click(within(bar).getByRole('button', { name: 'Clear' }))
  expect(screen.queryByRole('region', { name: 'Selected apps' })).toBeNull()
})
