/* Where the containers stand: none outside the deck, none on top of another, and a stopped one hangs only from a top. */
import { expect, test } from 'vitest'
import type { Tile } from './appLink'
import { BOX, DECK_MAX, shipLayout } from './shipLayout'

const app = (i: number, state = 'running', unhealthy = false) => ({ id: `a${i}`, name: `App ${i}`, state, unhealthy }) as unknown as Tile
const fleet = (n: number) => Array.from({ length: n }, (_, i) => app(i))

test('up to twelve apps keep the full size', () => {
  expect(shipLayout([])).toEqual([])
  expect(new Set(shipLayout(fleet(12)).map((b) => b.scale))).toEqual(new Set([1]))
  expect(shipLayout(fleet(13))[0].scale).toBeLessThan(1)
})

test.each([1, 5, 12, 13, 25, 40, DECK_MAX, DECK_MAX + 30])('%i apps stay on the deck, each on its own place', (n) => {
  const boxes = shipLayout(fleet(n))
  expect(boxes).toHaveLength(Math.min(n, DECK_MAX))
  expect(new Set(boxes.map((b) => `${b.x.toFixed(1)}/${b.y.toFixed(1)}`)).size).toBe(boxes.length)
  for (const b of boxes) {
    expect(b.x).toBeGreaterThanOrEqual(126)
    expect(b.x + BOX.w * b.scale).toBeLessThanOrEqual(126 + 4 * BOX.col)
    expect(b.y).toBeGreaterThanOrEqual(40)
    expect(b.y + BOX.h * b.scale).toBeLessThanOrEqual(240)
  }
})

test('past the deck the last box counts every app it stands for', () => {
  const boxes = shipLayout(fleet(DECK_MAX + 10))
  const last = boxes[boxes.length - 1]
  expect(last.app).toBeNull()
  expect(last.more).toBe(11) // the ten over, and the one whose place it took
  expect(boxes.filter((b) => b.app).length + last.more).toBe(DECK_MAX + 10)
})

test('stopped apps go on top and hang only where nothing stands above them', () => {
  const boxes = shipLayout([app(0, 'stopped'), ...fleet(5).map((a, i) => ({ ...a, id: `r${i}` })), app(9, 'running', true), app(10, 'partial')])
  expect(boxes.map((b) => b.state)).toEqual(['ok', 'ok', 'ok', 'ok', 'ok', 'warn', 'warn', 'stopped'])
  expect(boxes.filter((b) => b.hangs).map((b) => b.app?.id)).toEqual(['a0'])
  const down = shipLayout(Array.from({ length: 6 }, (_, i) => app(i, 'absent')))
  expect(down.map((b) => b.hangs)).toEqual([false, false, true, true, true, true]) // the first two carry another box
})
