import { expect, test } from 'vitest'
import { edgeShown, edgeStuck, type Edge } from './edge'

const edge = (over: Partial<Edge> = {}): Edge => ({ needed: true, state: 'running', action: 'none', reason: null, ...over })

test('the line is shown only for an install that goes behind an edge on a host that has one', () => {
  expect(edgeShown(edge())).toBe(true)
  expect(edgeShown(edge({ state: 'absent', action: 'install' }))).toBe(true)
  expect(edgeShown(edge({ needed: false, state: 'not_needed' }))).toBe(false)
  // needed but no domain: the "Needs a domain" flow says so, the edge has nothing to say
  expect(edgeShown(edge({ state: 'not_needed', reason: 'edge.domain is not set' }))).toBe(false)
  expect(edgeShown(undefined)).toBe(false)
  expect(edgeShown(null)).toBe(false)
})

test('the edge is stuck when it does not answer or something else holds its ports, and only then', () => {
  expect(edgeStuck(edge({ state: 'unhealthy', action: 'repair', reason: 'does not answer' }))).toBe(true)
  expect(edgeStuck(edge({ state: 'absent', action: 'repair', reason: 'the edge ports are taken' }))).toBe(true)
  expect(edgeStuck(edge({ state: 'stopped', action: 'repair' }))).toBe(true)
  expect(edgeStuck(edge({ state: 'unhealthy' }))).toBe(true)
  expect(edgeStuck(edge())).toBe(false)
  expect(edgeStuck(edge({ state: 'absent', action: 'install' }))).toBe(false)
  expect(edgeStuck(edge({ state: 'stopped', action: 'start' }))).toBe(false)
  expect(edgeStuck(edge({ needed: false, state: 'not_needed' }))).toBe(false)
  expect(edgeStuck(undefined)).toBe(false)
})
