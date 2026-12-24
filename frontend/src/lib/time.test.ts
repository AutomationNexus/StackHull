import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ago, when } from './time'

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date('2026-01-10T12:00:00Z')) })
afterEach(() => vi.useRealTimers())

test('when is the exact moment in UTC', () => {
  expect(when('2026-01-01T13:05:59+01:00')).toBe('2026-01-01 12:05 UTC')
  expect(when(null)).toBe('never')
  expect(when('soon')).toBe('soon')
})

test.each([
  ['2026-01-10T11:59:01Z', 'just now'], ['2026-01-10T12:05:00Z', 'just now'], // a clock that runs ahead
  ['2026-01-10T11:59:00Z', '1 min ago'], ['2026-01-10T09:00:00Z', '3 h ago'], ['2026-01-07T12:00:00Z', '3 d ago'], ['soon', ''],
])('%s reads %s', (ts, text) => expect(ago(ts)).toBe(text))
