/* Popover: a button in the top bar and the small panel it opens. The panel is mounted while it is open, so what it
   shows is fetched then and not before. It closes on Escape (the focus goes back to the button if it was inside), on a
   click or focus outside it, and when its content asks for it. An open dialog above it owns the keyboard. */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from '../ui/Button'

export function Popover({ id, label, name = label, icon, children }: {
  id: string
  /** The panel's name. */
  label: string
  /** The button's name, when it says more than the panel's. */
  name?: string
  icon: ReactNode
  children: (close: () => void) => ReactNode
}) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const button = `${id}-button`
  const close = useCallback(() => setOpen(false), [])

  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) {
      if (e.key !== 'Escape' || e.defaultPrevented || document.querySelector('dialog[open]')) return
      if (box.current?.contains(document.activeElement)) document.getElementById(button)?.focus()
      close()
    }
    function onOutside(e: Event) {
      if (e.target instanceof Node && !box.current?.contains(e.target)) close()
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onOutside)
    document.addEventListener('focusin', onOutside)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('pointerdown', onOutside)
      document.removeEventListener('focusin', onOutside)
    }
  }, [open, close, button])

  return (
    <div className="popover-wrap" ref={box}>
      <Button variant="ghost" className="btn-icon" id={button} aria-label={name} title={name} aria-expanded={open}
        aria-controls={open ? id : undefined} onClick={() => setOpen(!open)} icon={icon} />
      {open && <div className="popover" id={id} role="group" aria-label={label}>{children(close)}</div>}
    </div>
  )
}
