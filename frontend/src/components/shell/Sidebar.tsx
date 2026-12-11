/* Sidebar: the nav.ts sections with their icons, collapsing to the 56 px rail. In the rail the labels are clipped
   visually only (`components.css` container query), so every link keeps its accessible name — the `aria-label`
   makes that explicit for assistive technology too. The brand keeps its mark in the rail, and the navigation's own
   name carries the product name even where the wordmark is clipped.

   On a narrow viewport the expanded sidebar is an overlay drawer; the shell passes `onCloseDrawer` while it is
   open. Escape, a click outside the sidebar, focus moving out of it and a click on one of its links then close it. */
import { useEffect, useRef } from 'react'
import { NavLink } from 'react-router'
import { useAttention } from '../../hooks/useAttention'
import { NAV, NAV_ICONS } from '../../nav'
import { Brand } from '../Brand'
import { Button } from '../ui/Button'
import { Menu } from '../ui/icons'

/** "Needs attention" is the one entry that carries a count: critical plus warning, capped at 99+. Nothing is
    drawn at zero, while the first answer is loading, or after a first-load failure (the count is 0 in all three). */
const ATTENTION_PATH = '/attention'

export function Sidebar({ rail, onToggleRail, onCloseDrawer }: {
  rail: boolean
  onToggleRail: () => void
  /** Set only while the narrow overlay drawer is open. */
  onCloseDrawer?: () => void
}) {
  const sections = [...new Set(NAV.map((n) => n.section))]
  const toggleLabel = rail ? 'Expand sidebar' : 'Collapse sidebar'
  const { badge } = useAttention()
  const aside = useRef<HTMLElement>(null)

  useEffect(() => {
    if (!onCloseDrawer) return
    const close = onCloseDrawer
    function onKey(e: KeyboardEvent) {
      // An open dialog owns Escape: it closes first, and the drawer behind it stays.
      if (e.key !== 'Escape' || e.defaultPrevented || document.querySelector('dialog[open]')) return
      const box = aside.current
      const focusInside = box !== null && box.contains(document.activeElement)
      close()
      // Focus inside the drawer goes back to the toggle that opened it (it stays visible in the rail);
      // focus in the page stays where it is.
      if (focusInside) box.querySelector<HTMLElement>('.rail-toggle')?.focus()
    }
    function onPointer(e: PointerEvent) {
      if (e.target instanceof Node && aside.current?.contains(e.target)) return
      close() // the click goes on to its target, so focus lands where the operator clicked
    }
    function onFocus(e: FocusEvent) {
      // Tab past the last link lands in the page, under the drawer, where the focused control would be hidden.
      // A dialog taking focus is left alone: it sits above the drawer and owns the keyboard, as for Escape.
      if (!(e.target instanceof Element) || aside.current?.contains(e.target) || e.target.closest('dialog')) return
      close()
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('focusin', onFocus)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('pointerdown', onPointer)
      document.removeEventListener('focusin', onFocus)
    }
  }, [onCloseDrawer])

  return (
    <aside className="sidenav" ref={aside}>
      <div className="sidenav-head">
        <Brand />
        <Button variant="ghost" className="btn-icon rail-toggle" onClick={onToggleRail}
          aria-label={toggleLabel} aria-expanded={!rail} aria-controls="main-nav" title={toggleLabel}
          icon={<Menu />} />
      </div>
      <nav aria-label="StackHull main" id="main-nav">
        {sections.map((s) => (
          <div key={s} className="nav-section">
            <h2>{s}</h2>
            <ul>
              {NAV.filter((n) => n.section === s).map((n) => {
                const Icon = NAV_ICONS[n.path]
                const count = n.path === ATTENTION_PATH ? badge : 0
                const shown = count > 99 ? '99+' : String(count)
                // The name carries the number the badge shows, so the visible text is inside it (WCAG 2.5.3).
                const name = count > 0 ? `${n.label}, ${shown} need attention` : n.label
                return (
                  <li key={n.path}>
                    <NavLink to={n.path} end={n.path === '/'} aria-label={name} title={name} onClick={onCloseDrawer}>
                      <Icon />
                      <span className="label">{n.label}</span>
                      {/* A space between the spans: the visible text reads "Needs attention 2", not "attention2". */}
                      {count > 0 && <>{' '}<span className="nav-badge" aria-hidden="true">{shown}</span></>}
                    </NavLink>
                  </li>
                )
              })}
            </ul>
          </div>
        ))}
      </nav>
    </aside>
  )
}
