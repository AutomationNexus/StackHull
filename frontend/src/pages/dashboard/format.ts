/* Dashboard formatting: timestamps, percentages and the per-app sums. Every string is
   timezone-independent, so a table reads the same in tests as on the operator's host. */
import type { Schemas } from '../../api/client'
import { bytes } from '../system/format'

export { bytes }
export { ago, when } from '../../lib/time'

/** One decimal, or an em dash when the sampler has no figure. */
export function pct(n: number | null | undefined): string {
  return n == null ? '—' : `${n.toFixed(1)}%`
}

/** The figures of one app, summed from the sampler's container rows (one row per container). */
export interface AppUse {
  cpu: number | null
  memory: number
}

/** Group `containers` by `app`, summing CPU and memory; a row with no app is not an app's figure. */
export function useByApp(containers: Schemas['ContainerStats'][] | undefined): Record<string, AppUse> {
  const out: Record<string, AppUse> = {}
  for (const c of containers ?? []) {
    if (!c.app) continue
    const cur = out[c.app] ?? { cpu: null, memory: 0 }
    if (c.cpu_percent !== null) cur.cpu = (cur.cpu ?? 0) + c.cpu_percent
    cur.memory += c.memory_used
    out[c.app] = cur
  }
  return out
}

/** A schedule's trigger as one short phrase; a null trigger only runs when asked (run-now/CLI). */
export function trigger(t: Schemas['ScheduleOut']['trigger']): string {
  if (!t) return 'manual only'
  if (t.kind === 'daily') return `daily at ${t.at}`
  const s = t.seconds
  if (s % 3600 === 0) return `every ${s / 3600} h`
  if (s % 60 === 0) return `every ${s / 60} min`
  return `every ${s} s`
}
