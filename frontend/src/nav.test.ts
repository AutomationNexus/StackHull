import { expect, test } from 'vitest'
import { MAIN_NAV, NAV, NAV_ICONS, SETTINGS_GROUPS } from './nav'
import { SETTINGS_INDEX, findSettings } from './settings-index'

test('the main menu is ten entries, daily work first and Settings last', () => {
  expect(MAIN_NAV.map((a) => [a.label, a.path])).toEqual([
    ['Dashboard', '/'], ['Needs attention', '/attention'], ['Apps', '/apps'], ['Store', '/store'], ['Updates', '/settings/updates'],
    ['Backups', '/settings/backups'], ['Activity', '/jobs'], ['Health', '/system/doctor'], ['Network', '/network/map'], ['Settings', '/settings'],
  ])
  for (const a of MAIN_NAV) expect(a.pages[0].path, a.label).toBe(a.path)
})

// Every page once, in the order of the menu; the command palette lists them like this.
test('the nav is 34 pages in table order, each in one area', () => {
  expect(NAV).toEqual([
    { path: '/', label: 'Dashboard', section: 'Dashboard' },
    { path: '/attention', label: 'Needs attention', section: 'Needs attention' },
    { path: '/apps', label: 'Installed', section: 'Apps' },
    { path: '/links', label: 'App links', section: 'Apps' },
    { path: '/store', label: 'Store', section: 'Store' },
    { path: '/settings/updates', label: 'Updates', section: 'Updates' },
    { path: '/settings/backups', label: 'Backups', section: 'Backups' },
    { path: '/jobs', label: 'Jobs', section: 'Activity' },
    { path: '/logs', label: 'Logs', section: 'Activity' },
    { path: '/audit', label: 'Audit log', section: 'Activity' },
    { path: '/system/doctor', label: 'Doctor', section: 'Health' },
    { path: '/system/stats', label: 'Stats', section: 'Health' },
    { path: '/system/cleanup', label: 'Cleanup', section: 'Health' },
    { path: '/system/library-report', label: 'Library report', section: 'Health' },
    { path: '/network/map', label: 'Network map', section: 'Network' },
    { path: '/settings', label: 'Settings', section: 'Settings' },
    { path: '/settings/general', label: 'General', section: 'Settings' },
    { path: '/settings/site', label: 'Site', section: 'Settings' },
    { path: '/settings/storage', label: 'Storage', section: 'Settings' },
    { path: '/system/self-update', label: 'StackHull updates', section: 'Settings' },
    { path: '/system/v1-import', label: 'v1 import', section: 'Settings' },
    { path: '/settings/network', label: 'Networks & ports', section: 'Settings' },
    { path: '/settings/domain', label: 'Domain', section: 'Settings' },
    { path: '/settings/certificates', label: 'Certificates', section: 'Settings' },
    { path: '/settings/remote-access', label: 'Remote access', section: 'Settings' },
    { path: '/settings/dns', label: 'DNS', section: 'Settings' },
    { path: '/settings/external-routes', label: 'External routes', section: 'Settings' },
    { path: '/settings/vpn', label: 'Shared VPN', section: 'Settings' },
    { path: '/settings/registries', label: 'Registries', section: 'Settings' },
    { path: '/settings/app-packs', label: 'App packs', section: 'Settings' },
    { path: '/settings/auth', label: 'Sign-in & security', section: 'Settings' },
    { path: '/settings/notifications', label: 'Notifications', section: 'Settings' },
    { path: '/settings/observe', label: 'Observe', section: 'Settings' },
    { path: '/fleet', label: 'Fleet', section: 'Settings' },
  ])
  expect(new Set(NAV.map((n) => n.path)).size).toBe(NAV.length)
})

test('every page has its own distinct icon', () => {
  expect(new Set(Object.values(NAV_ICONS)).size).toBe(NAV.length)
  expect(Object.keys(NAV_ICONS)).toHaveLength(NAV.length)
})

test('every settings tile says what is behind it, and a borrowed page is one of the menu', () => {
  for (const g of SETTINGS_GROUPS) {
    for (const p of [...g.pages, ...(g.also ?? [])]) expect(p.summary.length, p.path).toBeGreaterThan(10)
    for (const p of g.also ?? []) expect(NAV.map((n) => n.path), p.path).toContain(p.path)
  }
})

test('every indexed setting is on a page of the nav, once', () => {
  const pages = NAV.map((n) => n.path)
  expect(SETTINGS_INDEX.length).toBeGreaterThan(20)
  for (const e of SETTINGS_INDEX) expect(pages, `${e.label} -> ${e.to}`).toContain(e.to.split('#')[0])
  const keys = SETTINGS_INDEX.map((e) => `${e.to} ${e.label}`)
  expect(keys.filter((k, i) => keys.indexOf(k) !== i)).toEqual([])
})

test('the search wants every word, in the name, the extra words or the path; a name that starts with it comes first', () => {
  const index = [
    { label: 'App token', to: '/settings/observe', words: 'secret' },
    { label: 'Token life', to: '/settings/auth' },
    { label: 'Port', to: '/settings/network#port' },
  ]
  expect(findSettings('TOKEN', index).map((e) => e.label)).toEqual(['Token life', 'App token'])
  expect(findSettings('secret token', index).map((e) => e.label)).toEqual(['App token'])
  expect(findSettings('token port', index)).toEqual([])
  expect(findSettings('  ', index)).toEqual([])
})
