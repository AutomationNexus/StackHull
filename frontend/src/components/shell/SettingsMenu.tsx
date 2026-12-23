/* SettingsMenu: the grouped list beside every settings page on a wide window. A phone goes back to the hub through the
   breadcrumb instead. The group names are plain text, so the page's own h1 stays the first heading. */
import { useId } from 'react'
import { Link, useLocation } from 'react-router'
import { pageOf, SETTINGS_GROUPS } from '../../nav'

export function SettingsMenu() {
  const here = pageOf(useLocation().pathname)?.path
  const id = useId()
  return (
    <nav aria-label="Settings" className="settings-menu">
      {SETTINGS_GROUPS.map((g) => (
        <div key={g.label}>
          <p id={`${id}-${g.label}`}>{g.label}</p>
          <ul aria-labelledby={`${id}-${g.label}`}>
            {[...g.pages, ...(g.also ?? [])].map((p) => (
              <li key={p.path}><Link to={p.path} aria-current={p.path === here ? 'page' : undefined}>{p.label}</Link></li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  )
}
