import { Link } from 'react-router'
import { AlertTriangle } from '../../components/ui/icons'
import { appPath } from './model'

const COLLAPSE_OVER = 5

/** App ids as in-app links; more than five fold into a native `<details>` ("12 apps"). The ids are data: they are
    React text and an encoded path, never markup or a raw href. */
export function AppLinks({ ids }: { ids: readonly string[] }) {
  if (ids.length === 0) return <span className="muted">none</span>
  const list = (
    <ul className="netmap-inline" aria-label="Apps">
      {ids.map((id) => <li key={id}><Link to={appPath(id)}>{id}</Link></li>)}
    </ul>
  )
  if (ids.length <= COLLAPSE_OVER) return list
  return <details className="netmap-fold"><summary>{`${ids.length} apps`}</summary>{list}</details>
}

/** The wildcard flag: glyph, the words and a screen-reader "Warning", so it never rests on colour or the glyph alone. */
export function Wildcard() {
  return (
    <span className="netmap-wild">
      <AlertTriangle size={14} aria-hidden="true" />
      <span className="sr-only">Warning</span>
      all interfaces
    </span>
  )
}
