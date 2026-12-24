/* PageNav: where the page sits, between the top bar and the page. An area with more than one page (Apps, Activity,
   Health) shows them as tabs on each of them; deeper pages and the settings pages show the way back as a breadcrumb. */
import { Link, useLocation } from 'react-router'
import { areaOf, pageOf } from '../../nav'
import { crumbsFor } from './crumbs'

export function PageNav() {
  const { pathname } = useLocation()
  const crumbs = crumbsFor(pathname)
  if (crumbs.length > 0) {
    return (
      <nav aria-label="Breadcrumb">
        <ol className="crumbs">
          {crumbs.map((c, i) => (
            <li key={`${c.label}-${i}`} aria-current={i === crumbs.length - 1 ? 'page' : undefined}>
              {c.to ? <Link to={c.to}>{c.label}</Link> : c.label}
            </li>
          ))}
        </ol>
      </nav>
    )
  }
  const area = areaOf(pathname)
  if (!area || area.pages.length < 2) return null
  const here = pageOf(pathname)?.path
  return (
    <nav aria-label={`${area.label} pages`} className="area-tabs">
      {area.pages.map(({ path, label, icon: Icon }) => (
        <Link key={path} to={path} aria-current={path === here ? 'page' : undefined}><Icon />{label}</Link>
      ))}
    </nav>
  )
}
