import { renderHook } from '@testing-library/react'
import { expect, test } from 'vitest'
import { useSettledPair } from './useSettledPair'

type S = { data?: string; error?: string; fetching: boolean }
const done = (data?: string, error?: string): S => ({ data, error, fetching: false })
const busy = (data?: string): S => ({ data, fetching: true })
const start = (a: S, b: S) => renderHook((p: { a: S; b: S }) => useSettledPair(p.a, p.b), { initialProps: { a, b } })

test('new answers are taken over only when both reloads are through, and then as one new pair', () => {
  const { result, rerender } = start(done('a1'), done('b1'))
  const first = result.current
  expect(first).toEqual(['a1', 'b1'])
  rerender({ a: done('a2'), b: busy('b1') })
  expect(result.current).toBe(first)
  rerender({ a: done('a2'), b: done('b2') })
  expect(result.current).toEqual(['a2', 'b2'])
  const second = result.current
  rerender({ a: done('a2'), b: done('b2') })
  expect(result.current).toBe(second)
})

test('a reload that fails keeps the last pair until a later one gets through', () => {
  const { result, rerender } = start(done('a1'), done('b1'))
  rerender({ a: done('a2'), b: done('b1', 'no answer') })
  expect(result.current).toEqual(['a1', 'b1'])
  rerender({ a: done('a3'), b: done('b3') })
  expect(result.current).toEqual(['a3', 'b3'])
})

test('a source that never answered holds nothing back', () => {
  const { result, rerender } = start(busy(), busy())
  expect(result.current).toEqual([undefined, undefined])
  rerender({ a: done('a1'), b: done(undefined, 'no answer') })
  expect(result.current).toEqual(['a1', undefined])
})
