/* A button that opens a short list of actions. The entries are plain buttons in a popover, in tab order, so nothing
   depends on arrow keys. Escape gives the focus back to the button; a click or a focus elsewhere just closes it. */
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Button } from '../../components/ui/Button'

export interface MenuItem {
  label: string
  /** The accessible name when the visible label alone is unclear ("Stop Plex"). */
  name?: string
  onSelect: () => void
  danger?: boolean
  disabled?: boolean
}

export function ActionMenu({ label, items, children, size }: {
  /** The accessible name of the button: "Actions for Plex". */
  label: string
  items: MenuItem[]
  /** What the button shows. */
  children: ReactNode
  size?: 'sm'
}) {
  const [open, setOpen] = useState(false)
  const wrap = useRef<HTMLSpanElement>(null)
  const id = useId()

  useEffect(() => {
    if (!open) return
    const outside = (e: Event) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      setOpen(false)
      wrap.current?.querySelector('button')?.focus()
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  return (
    <span className="popover-wrap" ref={wrap}>
      <Button size={size} aria-label={label} aria-expanded={open} aria-controls={open ? id : undefined}
        onClick={() => setOpen((v) => !v)}>{children}</Button>
      {open && (
        <span className="popover action-menu" id={id} role="group" aria-label={label}>
          {items.map((i) => (
            <Button key={i.label} variant={i.danger ? 'danger' : 'ghost'} aria-label={i.name} disabled={i.disabled}
              onClick={() => {
                wrap.current?.querySelector('button')?.focus() // the entry is about to go away
                setOpen(false)
                i.onSelect()
              }}>{i.label}</Button>
          ))}
        </span>
      )}
    </span>
  )
}
