/* Sidebar (WP-52): the nav.ts sections with their icons, collapsing to the 56 px rail. In the rail the
   labels are clipped visually only (`components.css` container query), so every link keeps its accessible
   name — the `aria-label` makes that explicit for assistive technology too. The brand keeps its mark in the
   rail, and the navigation's own name carries the product name even where the wordmark is clipped. */
import { NavLink } from 'react-router'
import { useAttention } from '../../hooks/useAttention'
import { NAV, NAV_ICONS } from '../../nav'
import { Brand } from '../Brand'
import { Button } from '../ui/Button'
import { Menu } from '../ui/icons'

/** "Needs attention" is the one entry that carries a count (WP-333): critical plus warning, capped at 99+. Nothing is
    drawn at zero, while the first answer is loading, or after a first-load failure (the count is 0 in all three). */
const ATTENTION_PATH = '/attention'

export function Sidebar({ rail, onToggleRail }: { rail: boolean; onToggleRail: () => void }) {
  const sections = [...new Set(NAV.map((n) => n.section))]
  const toggleLabel = rail ? 'Expand sidebar' : 'Collapse sidebar'
  const { badge } = useAttention()
  return (
    <aside className="sidenav">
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
                    <NavLink to={n.path} end={n.path === '/'} aria-label={name} title={name}>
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
