import { useState } from 'react'

/** What this needs of a `useApi` result. */
interface Source<T> { data?: T; error?: string; fetching: boolean }

/**
 * Two answers that feed one form, taken over together. A save reloads both, and each new `saved` object ends the time
 * in which the form shows what it saved itself (see `useSettingsForm`): taking over the first answer alone would put
 * the other one's old values back on screen beside "Saved.". So the last pair stays until both reloads are through, and
 * also when one of them fails. A source that never answered holds nothing back.
 */
export function useSettledPair<A, B>(a: Source<A>, b: Source<B>): readonly [A | undefined, B | undefined] {
  const [pair, setPair] = useState<readonly [A | undefined, B | undefined]>([a.data, b.data])
  const wait = (s: Source<unknown>) => s.fetching || (s.error !== undefined && s.data !== undefined)
  if (wait(a) || wait(b) || (pair[0] === a.data && pair[1] === b.data)) return pair
  const next = [a.data, b.data] as const
  setPair(next)
  return next
}
