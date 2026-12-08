/* The status word a link shows (WP-120). The reconciler keeps a link it deferred (WP-116: the consumer still runs
   its adopted v1 image) as `pending` with LINK_DEFERRED as its last error (`reconcile.is_deferred`); the panel
   names it "deferred" instead, since it waits for the app's first update and is not a failure. */
import type { Schemas } from '../../api/client'
import type { Tone } from '../ui/Badge'

type Link = Pick<Schemas['LinkOut'], 'status' | 'last_error'>

/** The prefix of `lifecycle.hooks.LINK_DEFERRED`; no other last error starts with it. */
export const DEFERRED_PREFIX = 'deferred:'
export const DEFERRED_NOTE = "until the app's first update"

const TONE: Record<string, Tone> = {
  ok: 'ok', error: 'fail', conflict: 'fail', pending: 'warn', checklist: 'warn', 'exists-unmanaged': 'warn', inactive: 'info',
  deferred: 'info',
}

export const isDeferred = (l: Link) => l.status === 'pending' && !!l.last_error?.startsWith(DEFERRED_PREFIX)

/** The word and tone to render for a link's status. */
export function linkStatus(l: Link): { label: string; tone: Tone; deferred: boolean } {
  const deferred = isDeferred(l)
  const label = deferred ? 'deferred' : l.status
  return { label, tone: TONE[label] ?? 'info', deferred }
}
