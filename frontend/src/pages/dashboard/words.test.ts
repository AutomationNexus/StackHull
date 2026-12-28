/* Machine names as plain words, and the feed that folds the records of one event into one line. */
import { expect, test } from 'vitest'
import type { Schemas } from '../../api/client'
import { backupEvent, eventOf, feedOf, plainName, taskName } from './words'

type Item = Schemas['ActivityItem']
const NOW = Date.parse('2026-01-02T12:00:00Z')
const names = new Map([['sonarr', 'Sonarr']])
let next = 1
const row = (action: string, over: Partial<Item> = {}): Item =>
  ({ id: next++, action, actor: 'operator', target: null, ts: '2026-01-02T11:00:00Z', detail: {}, ...over })
const say = (action: string, over: Partial<Item> = {}) => {
  const e = eventOf(row(action, over), names)
  return e && [e.text, e.tone]
}
const feed = (items: Item[], backup = null as Parameters<typeof feedOf>[2]) => feedOf(items, names, backup, NOW).map((e) => e.text)

test('a known task has its words; an unknown one is still readable, whatever its name', () => {
  expect(taskName('backups.run')).toBe('Back up all apps')
  expect(taskName('edge.new_thing')).toBe('Edge new thing')
  expect(taskName('constructor')).toBe('Constructor') // never an object's own member
  expect(plainName('a:b_c')).toBe('A b c')
})

test('a job row reads by its phase and its result, with the app by name', () => {
  const end = (status: string) => ({ target: 'sonarr', detail: { job_id: 1, status } })
  expect(say('job.app.install.start', { target: 'sonarr' })).toEqual(['Installing Sonarr', 'info'])
  expect(say('job.app.install.end', end('succeeded'))).toEqual(['Sonarr installed', 'ok'])
  expect(say('job.app.install.end', end('failed'))).toEqual(['Installing Sonarr failed', 'fail'])
  expect(say('job.app.install.end', end('cancelled'))).toEqual(['Installing Sonarr was cancelled', 'info'])
  expect(say('job.app.install.end', end('interrupted'))).toEqual(['Installing Sonarr was interrupted', 'warn'])
  expect(say('job.app.stop.end', end('succeeded'))).toEqual(['Sonarr stopped', 'info'])
  expect(say('job.new.kind.start')).toEqual(['New kind started', 'info'])
  expect(say('job.new.kind.end', { detail: { status: 'succeeded' } })).toEqual(['New kind finished', 'ok'])
})

test('a routine check StackHull starts itself is news only when it fails; the operator\'s own run always is', () => {
  const end = (actor: string, status: string) => ({ actor, detail: { job_id: 1, status } })
  expect(say('job.mounts.reconcile.start', { actor: 'system' })).toBeNull()
  expect(say('job.mounts.reconcile.end', end('system', 'succeeded'))).toBeNull()
  expect(say('job.cert.safety_net.end', end('system', 'succeeded'))).toBeNull()
  expect(say('job.mounts.reconcile.end', end('system', 'failed'))).toEqual(['Checking the mounted folders failed', 'fail'])
  expect(say('job.mounts.reconcile.end', end('operator', 'succeeded'))).toEqual(['Mounted folders checked', 'ok'])
  expect(say('job.app.install.end', { ...end('system', 'succeeded'), target: 'sonarr' })).toEqual(['Sonarr installed', 'ok'])
  expect(say('forward.checked')).toBeNull() // its job has its own row
})

test('a domain row reads as a sentence; an app without a known name keeps its id, a missing one is "an app"', () => {
  expect(say('auth.login_failed')).toEqual(['Sign-in failed', 'warn'])
  expect(say('app.options', { target: 'radarr' })).toEqual(['Options of radarr changed', 'info'])
  expect(say('storage.copy_prepare', { target: 'virtual-ready' })).toEqual(['Preparing streamed copies has news', 'info'])
  expect(say('app.options')).toEqual(['Options of an app changed', 'info'])
  expect(say('thing.done', { target: 'sonarr' })).toEqual(['Thing done: Sonarr', 'info'])
  expect(say('thing.done')).toEqual(['Thing done', 'info'])
  expect(say('schedule.run')).toBeNull() // the job it queues has its own row
})

test('a target with "$&" in it is text, never a replacement pattern', () => {
  expect(say('app.options', { target: '$&x' })).toEqual(['Options of $&x changed', 'info'])
})

test('an update names its version only when exactly one container moved', () => {
  const tags = (t: unknown) => ({ target: 'sonarr', detail: { tags: t } })
  expect(say('update.applied', tags({ a: { old: 'v1', new: 'v2' } }))).toEqual(['Sonarr updated to v2', 'ok'])
  expect(say('update.applied', tags({ a: { new: 'v2' }, b: { new: 'v3' } }))).toEqual(['Sonarr updated', 'ok'])
  expect(say('update.applied', tags({ a: { new: 5 } }))).toEqual(['Sonarr updated', 'ok'])
  expect(say('update.applied', tags(null))).toEqual(['Sonarr updated', 'ok'])
})

test('a backup reads by its status', () => {
  const run = (status?: string) => say('backup.run', { detail: { status } })
  expect(run()).toEqual(['Backup completed', 'ok'])
  expect(run('failed')).toEqual(['Backup failed', 'fail'])
  expect(run('interrupted')).toEqual(['Backup was interrupted', 'warn'])
  expect(run('partial')).toEqual(['Backup finished with problems', 'warn'])
})

const set = (over: Partial<Schemas['BackupOut']> = {}) =>
  ({ id: 's1', status: 'ok', size: 5, finished_at: '2026-01-02T03:00:00Z', ...over }) as Schemas['BackupOut']

test('the newest backup set is an event with its size once it finished', () => {
  const size = (n: number) => `${n} B`
  expect(backupEvent(set(), size)?.text).toBe('Backup completed, 5 B')
  expect(backupEvent(set({ status: 'failed' }), size)?.text).toBe('Backup failed')
  expect(backupEvent(set({ finished_at: null }), size)).toBeNull()
  expect(backupEvent(undefined, size)).toBeNull()
})

test('the start, the end and the domain row of one job are one line, the most telling one', () => {
  expect(feed([
    row('update.applied', { target: 'sonarr', ts: '2026-01-02T11:02:01Z', detail: { job_id: 7, tags: { a: { new: 'v2' } } } }),
    row('job.update.apply.end', { target: 'sonarr', ts: '2026-01-02T11:02:02Z', detail: { job_id: 7, status: 'succeeded' } }),
    row('job.update.apply.start', { target: 'sonarr', ts: '2026-01-02T11:00:00Z', detail: { job_id: 7 } }),
  ])).toEqual(['Sonarr updated to v2'])
})

test('two runs of the same job stay two lines', () => {
  const end = (id: number, ts: string) => row('job.app.restart.end', { target: 'sonarr', ts, detail: { job_id: id, status: 'succeeded' } })
  expect(feed([end(2, '2026-01-02T11:01:00Z'), end(1, '2026-01-02T11:00:30Z')])).toEqual(['Sonarr restarted', 'Sonarr restarted'])
})

test('without job ids, records of one event meet by time and result only', () => {
  const at = (action: string, ts: string) => row(action, { ts })
  expect(feed([at('edge.applied', '2026-01-02T11:01:00Z'), at('edge.applied', '2026-01-02T11:00:00Z')])).toHaveLength(1)
  expect(feed([at('edge.applied', '2026-01-02T11:10:00Z'), at('edge.applied', '2026-01-02T11:00:00Z')])).toHaveLength(2)
})

test('a start alone is shown while it is recent, and never as running hours later', () => {
  const start = (ts: string) => row('job.app.install.start', { target: 'sonarr', ts, detail: { job_id: 3 } })
  expect(feed([start('2026-01-02T11:30:00Z')])).toEqual(['Installing Sonarr'])
  expect(feed([start('2026-01-02T08:00:00Z')])).toEqual([])
})

test('the backup set takes its place by time and replaces the job row of the same run', () => {
  const backup = backupEvent(set({ finished_at: '2026-01-02T10:00:30Z' }), (n) => `${n} B`)
  expect(feed([
    row('auth.login', { ts: '2026-01-02T11:00:00Z' }),
    row('job.backup.run.end', { ts: '2026-01-02T10:00:31Z', detail: { job_id: 4, status: 'succeeded' } }),
  ], backup)).toEqual(['Signed in', 'Backup completed, 5 B'])
})
