/* Whether a disclosure was opened yet, so what is inside is read only when someone asks for it. Put `ref` on an element
   around the `<details>`: its `toggle` event does not bubble, so the wrapper listens on the way down. */
import { useCallback, useState } from 'react'

export function useOpened(): { ref: (el: HTMLElement | null) => (() => void) | undefined; opened: boolean } {
  const [opened, setOpened] = useState(false)
  const ref = useCallback((el: HTMLElement | null) => {
    if (!el) return undefined
    const open = (e: Event) => { if ((e.target as HTMLDetailsElement).open) setOpened(true) }
    el.addEventListener('toggle', open, true)
    return () => el.removeEventListener('toggle', open, true)
  }, [])
  return { ref, opened }
}
