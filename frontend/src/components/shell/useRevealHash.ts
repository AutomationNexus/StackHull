/* A link to one setting (`/settings/general#timezone`) opens the page and brings that row into view. Pages load late
   (their code, then their data), so this waits for the row to appear. It gives up after ten seconds, and at once when
   the operator starts doing something: pulling the focus away then would be worse than not finding the row. */
import { useEffect } from 'react'
import { useLocation } from 'react-router'
import { reveal } from '../../lib/reveal'

const GIVE_UP_MS = 10_000

function idOf(hash: string): string {
  try {
    return decodeURIComponent(hash.slice(1))
  } catch {
    return '' // a malformed address names nothing
  }
}

export function useRevealHash(): void {
  const { pathname, hash, key } = useLocation()
  useEffect(() => {
    const id = idOf(hash)
    if (!id || reveal(id)) return
    const seen = new MutationObserver(() => { if (reveal(id)) stop() })
    const timer = setTimeout(stop, GIVE_UP_MS)
    function stop() {
      seen.disconnect()
      clearTimeout(timer)
      document.removeEventListener('pointerdown', stop)
      document.removeEventListener('keydown', stop)
    }
    seen.observe(document.body, { childList: true, subtree: true })
    document.addEventListener('pointerdown', stop)
    document.addEventListener('keydown', stop)
    return stop
  }, [pathname, hash, key])
}
