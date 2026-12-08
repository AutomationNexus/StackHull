import { expect, test } from 'vitest'
import { crumbsFor } from './crumbs'

test('a nav page reads section then page, and the section crumb links to its first page', () => {
  expect(crumbsFor('/store')).toEqual([{ label: 'Apps', to: '/apps' }, { label: 'Store' }])
  expect(crumbsFor('/settings/domain')).toEqual([{ label: 'Networking', to: '/settings/network' }, { label: 'Domain & certs' }])
})

test('the renamed pages read under their new sections', () => {
  expect(crumbsFor('/links')).toEqual([{ label: 'Apps', to: '/apps' }, { label: 'App links' }])
  expect(crumbsFor('/audit')).toEqual([{ label: 'Operations', to: '/jobs' }, { label: 'Audit log' }])
  expect(crumbsFor('/settings/dns')).toEqual([{ label: 'Networking', to: '/settings/network' }, { label: 'DNS' }])
  expect(crumbsFor('/system/v1-import')).toEqual([{ label: 'System', to: '/system/self-update' }, { label: 'v1 import' }])
})

test('the dashboard is Overview and its section crumb is the dashboard itself', () => {
  expect(crumbsFor('/')).toEqual([{ label: 'Overview', to: '/' }, { label: 'Dashboard' }])
})

test('the section crumbs land on Operations and Networking first pages', () => {
  expect(crumbsFor('/jobs')[0]).toEqual({ label: 'Operations', to: '/jobs' })
  expect(crumbsFor('/settings/network')[0]).toEqual({ label: 'Networking', to: '/settings/network' })
})

test('a trailing slash is the same page', () => {
  expect(crumbsFor('/system/stats/')).toEqual(crumbsFor('/system/stats'))
})

test('an app detail page names the app', () => {
  expect(crumbsFor('/apps/qbittorrent')).toEqual([
    { label: 'Apps', to: '/apps' }, { label: 'App detail' }, { label: 'Qbittorrent' },
  ])
})

test('a deeper path keeps its parent page and humanises the rest', () => {
  expect(crumbsFor('/store/custom/foo-bar')).toEqual([
    { label: 'Apps', to: '/apps' }, { label: 'Store' }, { label: 'Custom' }, { label: 'Foo bar' },
  ])
})

test('a job page reads Operations / Jobs / <id>, and the list is a nav page', () => {
  expect(crumbsFor('/jobs')).toEqual([{ label: 'Operations', to: '/jobs' }, { label: 'Jobs' }])
  expect(crumbsFor('/jobs/12')).toEqual([{ label: 'Operations', to: '/jobs' }, { label: 'Jobs' }, { label: '12' }])
})

test('an unknown path still yields crumbs', () => {
  expect(crumbsFor('/nowhere')).toEqual([{ label: 'Overview', to: '/' }, { label: 'Nowhere' }])
})

test('the network map sits in Networking, after Networks & ports', () => {
  expect(crumbsFor('/network/map')).toEqual([{ label: 'Networking', to: '/settings/network' }, { label: 'Network map' }])
})

test('the logs page reads Operations / Logs, straight after Jobs', () => {
  expect(crumbsFor('/logs')).toEqual([{ label: 'Operations', to: '/jobs' }, { label: 'Logs' }])
})
