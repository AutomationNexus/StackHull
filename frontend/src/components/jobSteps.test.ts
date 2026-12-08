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

test('stamped log lines (as the stored job log carries them) give the steps and the gate', () => {
  const l = lines(
    '2026-12-08T18:45:26Z -- check the registry',
    '2026-12-08T18:45:27Z -- pull',
    '2026-12-08T18:45:28Z -- pull main',
    '2026-12-08T18:45:29Z -- snapshot',
    '2026-12-08T18:45:30.123456Z -- render',
    '2026-12-08T18:45:30Z -- up',
    '2026-12-08T18:45:31Z -- health gate',
    '2026-12-08T18:45:33Z health probe http://192.0.2.5:80/v1/health -> 200 after 2s',
    '2026-12-08T18:45:33Z health gate passed',
  )
  expect(jobSteps(l).names).toEqual(['check the registry', 'pull', 'pull main', 'snapshot', 'render', 'up', 'health gate'])
  expect(jobSteps(l).current).toBe('health gate')
  expect(healthGate(l)).toEqual({ status: 'passed', seconds: 2 })
})
