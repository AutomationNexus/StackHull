import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { useReloadEvery } from './useReloadEvery'

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

test('it reloads every interval while idle, and stops on unmount', () => {
  const reload = vi.fn()
  const { unmount } = renderHook(() => useReloadEvery(reload, false, 30_000))
  act(() => { vi.advanceTimersByTime(29_999) })
  expect(reload).not.toHaveBeenCalled()
  act(() => { vi.advanceTimersByTime(1) })
  expect(reload).toHaveBeenCalledTimes(1)
  act(() => { vi.advanceTimersByTime(60_000) })
  expect(reload).toHaveBeenCalledTimes(3)
  unmount()
  act(() => { vi.advanceTimersByTime(120_000) })
  expect(reload).toHaveBeenCalledTimes(3)
})

test('no tick fires while a request is in flight, and a hidden tab skips its tick', () => {
  const reload = vi.fn()
  const { rerender } = renderHook(({ busy }) => useReloadEvery(reload, busy, 30_000), { initialProps: { busy: true } })
  act(() => { vi.advanceTimersByTime(120_000) })
  expect(reload).not.toHaveBeenCalled()
  rerender({ busy: false })
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  act(() => { vi.advanceTimersByTime(30_000) })
  expect(reload).not.toHaveBeenCalled()
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  act(() => { vi.advanceTimersByTime(30_000) })
  expect(reload).toHaveBeenCalledTimes(1)
})
