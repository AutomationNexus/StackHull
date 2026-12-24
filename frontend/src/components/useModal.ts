import { useEffect, useRef, useState, type SyntheticEvent } from 'react'
import { flushSync } from 'react-dom'

function openModal(d: HTMLDialogElement) {
  if (d.open) return
  if (typeof d.showModal === 'function') d.showModal()
  else d.setAttribute('open', '')
}

let stopWatching = () => {}

/**
 * Focuses `opener` and keeps the focus on the page until the user moves it. The button that opened a dialog is often
 * disabled by the job it started, or goes away with the row it belongs to, and a browser then drops the focus. The
 * part of the page it stood in (`home`) takes over, or the page's content when that is gone too.
 */
function returnFocus(opener: HTMLElement | null, home: HTMLElement | null) {
  stopWatching()
  const settle = () => {
    const now = document.activeElement
    if (now && now !== document.body && now !== opener) return stopWatching()
    if (now === opener && opener?.isConnected && !opener.matches(':disabled')) return
    stopWatching()
    // an outer dialog that closed as well hands the focus on itself
    if (home instanceof HTMLDialogElement && !home.isConnected) return
    const to = home?.isConnected ? home : document.getElementById('content')
    if (to && !to.hasAttribute('tabindex')) to.tabIndex = -1
    to?.focus({ preventScroll: true })
  }
  const watch = new MutationObserver(settle)
  stopWatching = () => watch.disconnect()
  watch.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['disabled'] })
  if (opener?.isConnected) opener.focus({ preventScroll: true })
  settle()
}

/**
 * Ref for a `<dialog>` that opens modally on mount (plain `open` where `showModal` is missing). React takes the dialog
 * out of the page without closing it, and the browser then drops the focus. So when the dialog goes and nothing else
 * has the focus, it goes back to what opened the dialog, or to the page when that is gone too.
 */
export function useModal() {
  const ref = useRef<HTMLDialogElement>(null)
  const [[opener, home]] = useState(() => {
    const el = document.activeElement
    const known = el instanceof HTMLElement && el !== document.body ? el : null
    return [known, known?.closest<HTMLElement>('dialog, section') ?? null] as const
  })
  useEffect(() => {
    if (ref.current) openModal(ref.current)
    return () => {
      if (document.activeElement && document.activeElement !== document.body) return
      returnFocus(opener, home)
    }
  }, [opener, home])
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
