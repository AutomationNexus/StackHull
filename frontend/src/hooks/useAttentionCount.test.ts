import { renderHook } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'

const badge = vi.hoisted(() => ({ value: 0 }))
vi.mock('./useAttention', () => ({ useAttention: () => ({ badge: badge.value }) }))
import { useAttentionCount } from './useAttentionCount'

beforeEach(() => { badge.value = 0 })

test.each([[0, ''], [1, '1'], [99, '99'], [100, '99+']])('%i is shown as "%s"', (n, shown) => {
  badge.value = n
  expect(renderHook(() => useAttentionCount()).result.current).toBe(shown)
})
