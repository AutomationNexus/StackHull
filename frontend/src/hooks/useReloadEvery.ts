/* Reload on a timer, for a page that must not show an old answer as current. The timer is armed only while idle (a
   request in flight clears it, and its end arms a fresh one), so ticks never stack behind a slow request, and a
   hidden tab skips its tick; coming back is `useApi`'s `focusRefresh`. Cleared on unmount. */
import { useEffect } from 'react'

export function useReloadEvery(reload: () => void, busy: boolean, ms: number): void {
  useEffect(() => {
    if (busy) return
    const timer = setInterval(() => {
      if (typeof document === 'undefined' || document.visibilityState !== 'hidden') reload()
    }, ms)
    return () => clearInterval(timer)
  }, [busy, reload, ms])
}
