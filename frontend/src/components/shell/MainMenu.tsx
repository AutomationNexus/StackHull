/* MainMenu: the main entries from nav.ts, across the top bar on a wide window and down the drawer on a phone. An entry
   stays marked on every page of its area: `aria-current="page"` on the area's own first page, `"true"` below it. */
import { Link, useLocation } from 'react-router'
import { useAttentionCount } from '../../hooks/useAttentionCount'
import { areaOf, FLEET_PATH, MAIN_NAV, NAV_ICONS, pageOf, type NavIcon } from '../../nav'

/** "Needs attention" is the one entry that carries a count: critical plus warning, capped at 99+. Nothing is
    drawn at zero, while the first answer is loading, or after a first-load failure (the count is 0 in all three). */
const ATTENTION_PATH = '/attention'

interface Entry { path: string; label: string; icon: NavIcon }

export function MainMenu({ fleet, onNavigate }: {
  /** Fleet has something to show only on a hub, so only a hub has it in the menu; it is always under Settings. */
  fleet: boolean
  onNavigate?: () => void
}) {
  const { pathname } = useLocation()
  const count = useAttentionCount()
  const onFleet = fleet && pageOf(pathname)?.path === FLEET_PATH
  const current = onFleet ? FLEET_PATH : areaOf(pathname)?.path
  const entries: Entry[] = [...MAIN_NAV]
  if (fleet) entries.splice(-1, 0, { path: FLEET_PATH, label: 'Fleet', icon: NAV_ICONS[FLEET_PATH] })

  return (
    <nav aria-label="StackHull main" className="mainmenu">
      <ul>
        {entries.map(({ path, label, icon: Icon }) => {
          const shown = path === ATTENTION_PATH ? count : ''
          // The name carries the number the badge shows, so the visible text is inside it (WCAG 2.5.3).
          const name = shown ? `${label}, ${shown} need attention` : label
          return (
            <li key={path}>
              <Link to={path} aria-label={name} onClick={onNavigate}
                aria-current={path !== current ? undefined : pathname.replace(/(.)\/+$/, '$1') === path ? 'page' : 'true'}>
                <Icon />
                <span className="label">{label}</span>
                {/* A space between the spans: the visible text reads "Needs attention 2", not "attention2". */}
                {shown && <>{' '}<span className="nav-badge" aria-hidden="true">{shown}</span></>}
              </Link>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
