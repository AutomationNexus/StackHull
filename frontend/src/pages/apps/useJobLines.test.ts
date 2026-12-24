import { act, renderHook } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { res, sentCount, stubFetch } from '../../test/helpers'
import { CHECKING, MAX_MISSES, useJobLines, waiting, type JobLine } from './useJobLines'

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })
const line = (over: Partial<JobLine> = {}): JobLine => ({ id: 'a', name: 'Plex', jobId: 1, status: CHECKING, misses: 0, ...over })

test('a line waits while its job can still change and still answers', () => {
  expect([line(), line({ status: 'queued' }), line({ status: 'running' })].every(waiting)).toBe(true)
  expect([line({ status: 'failed' }), line({ jobId: null }), line({ misses: MAX_MISSES })].some(waiting)).toBe(false)
})

test('only open lines are read; an end is reported, a failed read is counted', async () => {
  vi.useFakeTimers()
  const f = stubFetch({ 'GET /api/jobs/1': res({ id: 1, status: 'failed', error: 'no space' }) })
  const [change, end] = [vi.fn(), vi.fn()]
  const lines = [line(), line({ id: 'b', jobId: 2, status: 'running' }), line({ id: 'c', jobId: 3, status: 'succeeded' })]
  renderHook(() => useJobLines(lines, change, end))
  await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
  expect(change).toHaveBeenCalledExactlyOnceWith(new Map([
    ['a', { status: 'failed', text: 'no space', misses: 0 }], ['b', { misses: 1 }],
  ]))
  expect(end).toHaveBeenCalledOnce()
  expect(sentCount(f, 'GET /api/jobs/3')).toBe(0)
})
