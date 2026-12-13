import { expect, test } from 'vitest'
import { mapApp } from '../../test/networkMap'
import {
  flagText, groupByHome, JOB_ACTIVE_REASON, kindLabel, minutesLeft, phaseTone, portSummary, retryState, statusCounts,
  statusTone, statusWord, viaLabel, type MapSegmentation,
} from './model'

const seg = (phase: string, statuses: string[] = [], job_active = false): MapSegmentation => ({
  phase, job_active, apps: statuses.map((status, i) => ({ app_id: `a${i}`, status, attempts: 1 })),
})

// Test 1: the whole retry table.
test('retryState: job_active shows a disabled button with the reason', () => {
  expect(retryState(seg('partial', ['failed'], true))).toEqual({ show: true, enabled: false, reason: JOB_ACTIVE_REASON })
  expect(JOB_ACTIVE_REASON).toBe('A network migration is already queued or running.')
})

test('retryState: partial and done-with-a-failure enable it; done with every app moved hides it', () => {
  expect(retryState(seg('partial', ['segmented', 'failed']))).toMatchObject({ show: true, enabled: true })
  expect(retryState(seg('done', ['segmented', 'failed']))).toMatchObject({ show: true, enabled: true })
  expect(retryState(seg('done', ['segmented', 'rolled_back']))).toMatchObject({ show: true, enabled: true })
  expect(retryState(seg('done', ['segmented', 'segmented']))).toEqual({ show: false, enabled: false, reason: 'Every app is on its stack network.' })
})

test('retryState: pending, running, reverting, reverted and an unknown phase are text only, and never throw', () => {
  for (const phase of ['pending', 'running', 'reverting', 'reverted', 'zzz']) {
    const r = retryState(seg(phase, ['failed']))
    expect(r.show).toBe(false)
    expect(r.enabled).toBe(false)
    expect(r.reason).not.toBe('')
  }
  expect(retryState(seg('pending')).reason).toContain('hull net segment')
  expect(retryState(seg('reverted')).reason).toContain('docs/networking.md')
  expect(retryState(seg('zzz')).reason).toContain('zzz')
})

test('phase and status tones and words', () => {
  expect(['done', 'partial', 'running', 'pending', 'reverting', 'reverted', 'zzz'].map(phaseTone))
    .toEqual(['ok', 'warn', 'info', 'info', 'warn', 'warn', 'info'])
  expect(['segmented', 'failed', 'rolled_back', 'pending', 'weird'].map(statusTone)).toEqual(['ok', 'fail', 'warn', 'info', 'info'])
  expect(statusWord('rolled_back')).toBe('rolled back')
  expect(statusWord('')).toBe('unknown')
})

test('statusCounts reads as a sentence, known statuses first, unknown ones kept', () => {
  const apps = ['pending', 'segmented', 'failed', 'rolled_back', 'segmented', 'weird', 'pending'].map((status) => ({ status }))
  expect(statusCounts(apps)).toBe('2 segmented, 1 failed, 1 rolled back, 2 pending, 1 weird')
  expect(statusCounts([])).toBe('No apps recorded yet')
})

test('kindLabel, viaLabel, minutesLeft and flagText never print undefined or null', () => {
  expect(['core', 'stack', 'custom', 'link', 'extra', 'zzz'].map(kindLabel)).toEqual(['core', 'stack', 'custom', 'link', 'extra', 'zzz'])
  expect(kindLabel('')).toBe('unknown')
  const m = { via: 'x', provider: null, expires_at: null }
  expect(viaLabel({ ...m, via: 'link_net' })).toBe('link network')
  expect(viaLabel({ ...m, via: 'extra_hosts' })).toBe('extra_hosts')
  expect(viaLabel({ ...m, via: 'edge' })).toBe('edge')
  expect(viaLabel({ ...m, via: 'tunnel' })).toBe('VPN tunnel')
  expect(viaLabel({ ...m, via: 'provider', provider: 'jellyfin' })).toBe('link to jellyfin')
  expect(viaLabel({ ...m, via: 'grant', expires_at: '2026-01-01T13:00:00Z' }, (iso) => `T(${iso})`)).toBe('grant until T(2026-01-01T13:00:00Z)')
  expect(viaLabel({ ...m, via: 'future' })).toBe('future')
  expect(minutesLeft(125)).toBe('2 min left')
  expect(minutesLeft(30)).toBe('under 1 min left')
  expect(minutesLeft(0)).toBe('expired')
  expect(flagText(true)).toBe('on')
  expect(flagText(false)).toBe('off')
  expect(flagText(null)).toBe('not reported')
  expect(flagText('maybe')).toBe('maybe')
})

test('portSummary names the count and the families; no ports says so', () => {
  expect(portSummary([])).toBe('no published ports')
  expect(portSummary([{ family: 'v4' }])).toBe('1 port, IPv4')
  expect(portSummary([{ family: 'v4' }, { family: 'v6' }, { family: 'v4' }])).toBe('3 ports, IPv4 and IPv6')
  expect(portSummary([{ family: 'ipv9' }])).toBe('1 port, ipv9')
})

test('groupByHome follows the server order, drops empty networks and collects unknown homes under Other', () => {
  const nets = [{ name: 'b' }, { name: 'a' }, { name: 'empty' }]
  const apps = [mapApp({ id: 'one', home: 'a' }), mapApp({ id: 'two', home: 'b' }), mapApp({ id: 'three', home: 'gone' }),
    mapApp({ id: 'four', home: null as unknown as string })]
  expect(groupByHome(nets, apps).map((g) => [g.network, g.apps.map((a) => a.id)]))
    .toEqual([['b', ['two']], ['a', ['one']], ['Other', ['three', 'four']]])
})
