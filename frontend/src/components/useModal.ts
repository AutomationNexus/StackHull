import { useEffect, useRef } from 'react'
import { flushSync } from 'react-dom'

/** Ref for a `<dialog>` that opens modally on mount (plain `open` where `showModal` is missing). */
export function useModal() {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current
    if (!d || d.open) return
    if (typeof d.showModal === 'function') d.showModal()
    else d.setAttribute('open', '')
  }, [])
  return ref
}

/** Close a modal and put the focus on the button that opened it. The modal has to be out of the page first: a browser
 *  ignores `focus()` on anything behind an open one. */
export function closeModalTo(buttonId: string, close: () => void) {
  flushSync(close)
  document.getElementById(buttonId)?.focus()
}
