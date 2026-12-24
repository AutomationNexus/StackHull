// PageHeader: the band with the one h1 of a route, a summary and the page actions on the right.
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { ChevronLeft } from './icons'

export function PageHeader({ title, summary, actions, back, icon, status, meta }: {
  title: ReactNode
  summary?: ReactNode
  actions?: ReactNode
  /** The page one level up: "Installed apps". */
  back?: { to: string; label: string }
  /** An app's icon, before the title. */
  icon?: ReactNode
  /** A Badge beside the title. */
  status?: ReactNode
  /** Short facts under the summary: version, address. */
  meta?: ReactNode
}) {
  return (
    <header className="page-header on-deck">
      <div>
        {back && <Link className="page-back" to={back.to}><ChevronLeft />{back.label}</Link>}
        {icon != null || status != null
          ? <div className="page-title">{icon != null && <span className="page-icon">{icon}</span>}<h1>{title}</h1>{status}</div>
          : <h1>{title}</h1>}
        {summary != null && <p>{summary}</p>}
        {meta != null && <div className="page-meta">{meta}</div>}
      </div>
      {actions != null && <div className="actions">{actions}</div>}
    </header>
  )
}
