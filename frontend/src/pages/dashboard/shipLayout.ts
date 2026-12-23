/* Where each app's container stands on the ship. Four columns at full size carry twelve apps; a larger fleet gets more
   columns of smaller boxes, so the stack never outgrows the bridge. Past the largest layout the last box counts the
   rest. A stopped app hangs from the crane, but only from the top of its column: never through another box. */
import type { Tile } from './appLink'

export interface Box {
  app: Tile | null
  /** "+7" on the last box when more apps exist than the deck can carry. */
  more: number
  x: number
  y: number
  scale: number
  paint: 0 | 1 | 2 | 3
  state: 'ok' | 'warn' | 'stopped'
  hangs: boolean
}

/** One container at full size, the pitch of the grid, and the deck it stands on, in the drawing's own units. */
export const BOX = { w: 92, h: 53, col: 96, row: 56 } as const
const DECK = { left: 126, width: 4 * BOX.col, floor: 240, height: 200 } as const
const COLUMNS = [4, 5, 6, 7, 8] as const

const rowsFor = (cols: number) => Math.floor(DECK.height / (BOX.row * (4 / cols)))
export const DECK_MAX = 8 * rowsFor(8)

const boxState = (a: Tile): Box['state'] =>
  a.state === 'stopped' || a.state === 'absent' ? 'stopped' : a.state === 'partial' || a.unhealthy ? 'warn' : 'ok'
const ORDER = { ok: 0, warn: 1, stopped: 2 } as const

export function shipLayout(apps: readonly Tile[]): Box[] {
  const sorted = [...apps].sort((a, b) => ORDER[boxState(a)] - ORDER[boxState(b)])
  const cols = COLUMNS.find((c) => c * rowsFor(c) >= sorted.length) ?? 8
  const over = sorted.length > DECK_MAX
  const shown: (Tile | null)[] = over ? [...sorted.slice(0, DECK_MAX - 1), null] : sorted
  const scale = 4 / cols
  return shown.map((app, i) => {
    const col = i % cols
    const row = Math.floor(i / cols)
    const state = app ? boxState(app) : 'ok'
    return {
      app, more: app ? 0 : sorted.length - DECK_MAX + 1,
      x: DECK.left + col * (DECK.width / cols), y: DECK.floor - (row + 1) * BOX.row * scale, scale,
      paint: ((col + row * 3) % 4) as Box['paint'],
      state, hangs: state === 'stopped' && i + cols >= shown.length,
    }
  })
}
