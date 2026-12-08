import { expect, test } from 'vitest'
import { gateText, healthGate, jobSteps } from './jobSteps'

const lines = (...texts: string[]) => texts.map((text) => ({ text }))

test('jobSteps keeps the `-- name` lines in order and marks the last one current', () => {
  const s = jobSteps(lines('pulling sonarr', '-- pull', 'Pulled docker.io/x', '-- up', '-- health gate'))
  expect(s.names).toEqual(['pull', 'up', 'health gate'])
  expect(s.current).toBe('health gate')
})

test('jobSteps on a log with no named steps is empty, not an error', () => {
  expect(jobSteps(lines('hello', '--', '-- '))).toEqual({ names: [], current: null })
})

test('healthGate is null until the gate step starts', () => {
  expect(healthGate(lines('-- pull', 'waiting for sonarr: HTTP 502'))).toBeNull()
})

test('healthGate waits, then passes with the probe line\'s own seconds', () => {
  const during = healthGate(lines('-- health gate', 'waiting for sonarr: HTTP 502'))
  expect(during).toEqual({ status: 'waiting', detail: 'HTTP 502' })
  expect(gateText(during!)).toBe('Health gate: HTTP 502')
  const after = healthGate(lines('-- health gate', 'waiting for sonarr: HTTP 502', 'health probe HTTP 200 on / after 12s', 'health gate passed'))
  expect(after).toEqual({ status: 'passed', seconds: 12 })
  expect(gateText(after!)).toBe('Health gate passed after 12s.')
})

test('healthGate reports a failure with the server\'s words', () => {
  const g = healthGate(lines('-- health gate', 'waiting for sonarr: HTTP 502', 'health gate failed: sonarr did not come up'))
  expect(g).toEqual({ status: 'failed', detail: 'sonarr did not come up' })
  expect(gateText(g!)).toBe('Health gate failed: sonarr did not come up')
})
