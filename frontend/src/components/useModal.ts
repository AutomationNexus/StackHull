import { useEffect, useRef, useState, type SyntheticEvent } from 'react'
import { flushSync } from 'react-dom'

function openModal(d: HTMLDialogElement) {
  if (d.open) return
  if (typeof d.showModal === 'function') d.showModal()
  else d.setAttribute('open', '')
}

/**
 * Ref for a `<dialog>` that opens modally on mount (plain `open` where `showModal` is missing). React takes the dialog
 * out of the page without closing it, and the browser then drops the focus. So when the dialog goes and nothing else
 * has the focus, it goes back to what opened the dialog, or to the page when that is gone too.
 */
export function useModal() {
  const ref = useRef<HTMLDialogElement>(null)
  const [opener] = useState(() => document.activeElement)
  useEffect(() => {
    if (ref.current) openModal(ref.current)
    return () => {
      if (document.activeElement && document.activeElement !== document.body) return
      const known = opener instanceof HTMLElement && opener !== document.body && opener.isConnected
      const back = known ? opener : document.getElementById('content')
      back?.focus({ preventScroll: true })
    }
  }, [opener])
  return ref
}

/**
 * Props for a `<dialog>` whose action can run for a while. Until it is through, the dialog can't be closed: its outcome
 * would have nowhere to go. A browser closes on a second Escape whatever the page says, so that one opens it again.
 */
export function modalProps(busy: boolean, onCancel: () => void) {
  return {
    onCancel: (e: SyntheticEvent) => { if (busy) e.preventDefault(); else onCancel() },
    onClose: (e: SyntheticEvent<HTMLDialogElement>) => { if (busy) openModal(e.currentTarget) },
  }
}

/** Close a modal and put the focus on the button that opened it. The modal has to be out of the page first: a browser
 *  ignores `focus()` on anything behind an open one. */
export function closeModalTo(buttonId: string, close: () => void) {
  flushSync(close)
  document.getElementById(buttonId)?.focus()
}
