/* Drawer: the main menu on a narrow window, a modal `<dialog>` along the left edge. The browser keeps the focus inside
   it and the page behind it out of reach. Escape, a click beside it, its close button and any of its links close it;
   the shell also closes it when the page changes in another way. */
import type { MouseEvent } from 'react'
import { Brand } from '../Brand'
import { Button } from '../ui/Button'
import { X } from '../ui/icons'
import { useModal } from '../useModal'
import { MainMenu } from './MainMenu'

export function Drawer({ fleet, onClose, onNavigate }: {
  fleet: boolean
  /** Closed without going anywhere: the menu button gets the focus back. */
  onClose: () => void
  onNavigate: () => void
}) {
  const ref = useModal()

  // A click that lands on the dialog itself is the backdrop; clicks inside its box hit a child or its padding.
  function onBackdrop(e: MouseEvent<HTMLDialogElement>) {
    if (e.target !== ref.current) return
    if (e.clientX > e.currentTarget.getBoundingClientRect().right) onClose()
  }

  return (
    <dialog ref={ref} className="drawer" id="menu-drawer" aria-label="Menu" onClick={onBackdrop}
      onCancel={(e) => { e.preventDefault(); onClose() }}
      onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); onClose() } }}>
      <div className="drawer-head">
        <Brand />
        <Button variant="ghost" className="btn-icon" aria-label="Close menu" onClick={onClose} icon={<X />} />
      </div>
      <MainMenu fleet={fleet} onNavigate={onNavigate} />
    </dialog>
  )
}
