/* The page's figures as words: never a claim the answers in hand do not carry. */
import { expect, test } from 'vitest'
import type { Schemas } from '../../api/client'
import { backupProblem, fleetOf, fleetSentence, moment, newestBackup, plural, tileStatus, upcoming, uptime, verdict, type Fleet, type HeroState } from './fleet'

const apps = (...rows: [string, boolean?, boolean?][]) =>
  rows.map(([state, unhealthy = false, installed = true]) => ({ state, unhealthy, installed })) as Schemas['AppSummary'][]
const fleet = (over: Partial<Fleet> = {}): Fleet => ({ total: 3, running: 3, stopped: 0, unhealthy: 0, missing: 0, ...over })

test('the counts: an unhealthy running app and a partial one are both not healthy, an installed absent one is missing', () => {
  expect(fleetOf(apps(['running'], ['running', true], ['partial'], ['stopped'], ['absent'], ['absent', false, false])))
    .toEqual({ total: 6, running: 2, stopped: 1, unhealthy: 2, missing: 1 })
})

test.each([
  [fleet({ total: 0, running: 0 }), 'No app is installed yet.'],
  [fleet({ total: 1, running: 1 }), 'Your app is running.'],
  [fleet(), 'All 3 apps are running.'],
  [fleet({ unhealthy: 1 }), 'All 3 apps are running: 1 not healthy.'],
  [fleet({ running: 1, stopped: 1, missing: 1 }), '1 of 3 apps is running: 1 stopped, 1 missing.'],
  [fleet({ total: 1, running: 0, stopped: 1 }), '0 of 1 app is running: 1 stopped.'],
])('the sentence of %o', (f, text) => expect(fleetSentence(f)).toBe(text))

const title = (state: HeroState, f: Fleet | undefined = fleet(), urgent = 0, appsFailed = false) =>
  verdict({ state, urgent, fleet: f, appsFailed }).title

test('the verdict says "everything is running" only when both answers say so', () => {
  expect(title('quiet')).toBe('Everything is running')
  expect(title('urgent', fleet(), 1)).toBe('1 thing needs you')
  expect(title('urgent', fleet(), 3)).toBe('3 things need you')
  expect(title('error')).toBe('Could not check your server')
  expect(title('loading')).toBe('Checking your server')
  expect(verdict({ state: 'quiet', urgent: 0, fleet: undefined, appsFailed: false }).title).toBe('Checking your server')
  expect(verdict({ state: 'quiet', urgent: 0, fleet: undefined, appsFailed: true }).title).toBe('Could not read your apps')
  expect(title('quiet', fleet({ total: 0, running: 0 }))).toBe('Ready for your first app')
  expect(title('quiet', fleet({ unhealthy: 1 }))).toBe('Not everything is running')
  expect(title('quiet', fleet({ running: 2, missing: 1 }))).toBe('Not everything is running')
  expect(title('quiet', fleet({ running: 2, stopped: 1 }))).toBe('Nothing needs you') // stopped by the operator
})

test('after a failed refresh the last answer never reads as good, but what is urgent still comes first', () => {
  for (const f of [fleet(), fleet({ total: 0, running: 0 }), fleet({ missing: 1 })]) {
    expect(verdict({ state: 'quiet', urgent: 0, fleet: f, appsFailed: true }))
      .toEqual({ title: 'Could not refresh your apps', pill: 'Not checked', tone: 'warn' })
  }
  expect(title('urgent', fleet(), 1, true)).toBe('1 thing needs you')
})

test('a backup that is not ok has a word and a tone', () => {
  const of = (status: string) => backupProblem({ status } as Schemas['BackupOut'])
  expect(of('ok')).toBeNull()
  expect(of('failed')).toEqual({ text: 'Failed', tone: 'fail' })
  expect(of('partial')).toEqual({ text: 'Partial', tone: 'warn' })
  expect(of('incomplete')).toEqual({ text: 'Not finished', tone: 'warn' })
  expect(of('new-word')).toEqual({ text: 'new-word', tone: 'warn' })
})

test('a tile state is a word and a tone', () => {
  const s = (state: string, unhealthy = false) => tileStatus({ state, unhealthy } as Parameters<typeof tileStatus>[0])
  expect(s('running')).toEqual({ text: 'Running', tone: 'ok' })
  expect(s('running', true)).toEqual({ text: 'Not healthy', tone: 'warn' })
  expect(s('partial')).toEqual({ text: 'Partly running', tone: 'warn' })
  expect(s('stopped')).toEqual({ text: 'Stopped', tone: 'fail' })
  expect(s('absent')).toEqual({ text: 'Missing', tone: 'fail' })
})

test('uptime in its largest unit, and nothing without a figure', () => {
  expect([20, 1800, 3600, 7200, 86_400 * 12].map(uptime)).toEqual(['up 1 min', 'up 30 min', 'up 1 hour', 'up 2 hours', 'up 12 days'])
  expect([null, undefined, -1].map(uptime)).toEqual([null, null, null])
  expect(plural(2, 'entry', 'entries')).toBe('2 entries')
})

test('a coming moment reads in the local day', () => {
  const now = new Date(2026, 0, 7, 14, 0) // a Wednesday
  const at = (...d: [number, number, number, number, number]) => moment(new Date(...d).toISOString(), now)
  expect(at(2026, 0, 7, 13, 0)).toBe('Now')
  expect(at(2026, 0, 7, 15, 5)).toBe('Today, 15:05')
  expect(at(2026, 0, 7, 22, 0)).toBe('Tonight, 22:00')
  expect(at(2026, 0, 8, 3, 0)).toBe('Tonight, 03:00')
  expect(at(2026, 0, 8, 9, 0)).toBe('Tomorrow, 09:00')
  expect(at(2026, 0, 10, 4, 30)).toBe('Saturday, 04:30')
  expect(at(2026, 1, 3, 4, 30)).toBe('3 February, 04:30')
  expect(moment('soon', now)).toBe('soon')
})

test('the newest backup is found by its start, not by the list order', () => {
  const s = (id: string, started_at: string) => ({ id, started_at }) as Schemas['BackupOut']
  expect(newestBackup([s('a', '2026-01-01T00:00:00Z'), s('b', '2026-01-02T00:00:00Z')])?.id).toBe('b')
  expect(newestBackup(undefined)).toBeUndefined()
})

test('coming up: soonest first, the update window only when an app may use it', () => {
  const rows = [
    { name: 'certs.check', next_run: '2026-01-03T00:00:00Z' }, { name: 'backups.run', next_run: '2026-01-02T03:00:00Z' },
    { name: 'updates.auto_apply', next_run: '2026-01-02T04:00:00Z' }, { name: 'updates.check', next_run: '2026-01-02T02:00:00Z' },
    { name: 'docker.watch', next_run: '2026-01-02T00:00:00Z' },
  ] as Schemas['ScheduleOut'][]
  expect(upcoming(rows, 2).map((u) => u.title)).toEqual(['Backup of all apps', 'Automatic updates of 2 apps', 'Certificate check'])
  expect(upcoming(rows, 2).map((u) => u.to)).toEqual(['/settings/backups', '/settings/updates', '/settings/certificates'])
  expect(upcoming(rows, 0).map((u) => u.title)).toEqual(['Look for app updates', 'Backup of all apps', 'Certificate check'])
  expect(upcoming([{ name: 'backups.run', next_run: null }] as Schemas['ScheduleOut'][], 0)).toEqual([])
})
