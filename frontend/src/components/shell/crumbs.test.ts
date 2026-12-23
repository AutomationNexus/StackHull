import { expect, test } from 'vitest'
import { MAIN_NAV } from '../../nav'
import { crumbsFor } from './crumbs'

test('a page of the main menu has no breadcrumb: the lit entry and the tabs already say where it is', () => {
  for (const area of MAIN_NAV) for (const p of area.pages) expect(crumbsFor(p.path), p.path).toEqual([])
})

test('a settings page leads back to the hub', () => {
  expect(crumbsFor('/settings/dns')).toEqual([{ label: 'Settings', to: '/settings' }, { label: 'DNS' }])
  expect(crumbsFor('/settings/domain')).toEqual([{ label: 'Settings', to: '/settings' }, { label: 'Domain' }])
  expect(crumbsFor('/settings/remote-access')).toEqual([{ label: 'Settings', to: '/settings' }, { label: 'Remote access' }])
  expect(crumbsFor('/system/v1-import')).toEqual([{ label: 'Settings', to: '/settings' }, { label: 'v1 import' }])
  expect(crumbsFor('/fleet')).toEqual([{ label: 'Settings', to: '/settings' }, { label: 'Fleet' }])
})

test('a trailing slash is the same page', () => {
  expect(crumbsFor('/system/stats/')).toEqual([])
  expect(crumbsFor('/settings/dns/')).toEqual(crumbsFor('/settings/dns'))
})

test('an app detail page names the app and leads back to the list', () => {
  expect(crumbsFor('/apps/qbittorrent')).toEqual([{ label: 'Apps', to: '/apps' }, { label: 'Qbittorrent' }])
})

test('a job page leads back to the list of jobs', () => {
  expect(crumbsFor('/jobs/12')).toEqual([{ label: 'Activity', to: '/jobs' }, { label: '12' }])
})

test('a deeper path keeps its parent page and humanises the rest', () => {
  expect(crumbsFor('/store/custom/foo-bar')).toEqual([{ label: 'Store', to: '/store' }, { label: 'Custom' }, { label: 'Foo bar' }])
})

test('an unknown path still yields crumbs', () => {
  expect(crumbsFor('/nowhere')).toEqual([{ label: 'Dashboard', to: '/' }, { label: 'Nowhere' }])
})
