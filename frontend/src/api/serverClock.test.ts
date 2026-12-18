import { afterEach, expect, test, vi } from 'vitest'
import { noteServerDate, resetServerClock, serverNow } from './serverClock'

afterEach(() => { resetServerClock(); vi.useRealTimers() })

test('serverNow follows the server date, however far the browser clock is off', () => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-17T12:00:00Z')) // the browser thinks it is noon
  noteServerDate(() => 'Thu, 17 Dec 2026 12:10:00 GMT') // the server says ten minutes later
  expect(serverNow()).toBe(Date.parse('2026-12-17T12:10:00Z'))
  vi.advanceTimersByTime(30_000)
  expect(serverNow()).toBe(Date.parse('2026-12-17T12:10:30Z')) // it keeps ticking with the local clock
})

test('a missing, empty or unreadable header leaves the clock alone', () => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-17T12:00:00Z'))
  noteServerDate(() => 'Thu, 17 Dec 2026 12:01:00 GMT')
  noteServerDate(() => null)
  noteServerDate(() => 'not a date')
  noteServerDate(() => { throw new Error('no headers') })
  expect(serverNow()).toBe(Date.parse('2026-12-17T12:01:00Z'))
})
