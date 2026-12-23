import { expect, test } from 'vitest'
import { auditWords, jobWords } from './jobWords'

const job = (over: Partial<Parameters<typeof jobWords>[0]> = {}) =>
  jobWords({ id: 1, kind: 'app.install', app_id: 'sonarr', status: 'succeeded', actor: 'operator', created_at: '2026-12-04T10:00:00Z', ...over })

test('a job reads by its state: running, done, failed', () => {
  expect(job({ status: 'running' })).toBe('Installing sonarr')
  expect(job({ status: 'queued' })).toBe('Installing sonarr')
  expect(job()).toBe('Sonarr installed')
  expect(job({ status: 'failed' })).toBe('Installing sonarr failed')
})

test('an unknown kind stays readable, with or without an app', () => {
  expect(job({ kind: 'edge.new_thing', status: 'failed' })).toBe('Edge new thing failed')
  expect(job({ kind: 'constructor', app_id: null })).toBe('Constructor finished')
})

test('a routine check StackHull started itself has its sentence too, though the dashboard feed leaves it out', () => {
  expect(job({ kind: 'mounts.reconcile', app_id: null, actor: 'system' })).toBe('Mounted folders checked')
  const row = { id: 1, ts: '2026-12-04T10:00:00Z', actor: 'system', target: null, detail: { status: 'succeeded' } }
  expect(auditWords({ ...row, action: 'job.mounts.reconcile.end' })).toBe('Mounted folders checked')
  expect(auditWords({ ...row, action: 'forward.checked' })).toBe('Forward checked')
})
