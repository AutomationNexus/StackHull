import { expect, test } from 'vitest'
import { jobWords } from './jobWords'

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
