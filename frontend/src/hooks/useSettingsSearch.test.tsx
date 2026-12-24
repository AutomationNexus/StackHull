import { renderHook, waitFor } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { useSettingsSearch } from './useSettingsSearch'

test('finds single settings once something is typed, and nothing before', async () => {
  const { result, rerender } = renderHook(({ q }) => useSettingsSearch(q), { initialProps: { q: ' ' } })
  expect(result.current).toEqual({ hits: [], ready: false, failed: false })
  rerender({ q: 'time zone' })
  await waitFor(() => expect(result.current.hits.map((h) => h.label)).toContain('Time zone'))
  expect(result.current.failed).toBe(false)
  rerender({ q: '' })
  expect(result.current.hits).toEqual([])
})

test('says so when the list cannot be loaded', async () => {
  vi.resetModules()
  vi.doMock('../settings-index', () => { throw new Error('offline') })
  const fresh = await import('./useSettingsSearch')
  const { result } = renderHook(() => fresh.useSettingsSearch('token'))
  await waitFor(() => expect(result.current.failed).toBe(true))
  expect(result.current.hits).toEqual([])
  vi.doUnmock('../settings-index')
})
