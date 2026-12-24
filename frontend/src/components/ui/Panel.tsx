// Panel: a card with a heading; a region named by that heading, busy while loading.
import { useId, type ReactNode } from 'react'
import { Alert } from './Alert'
import { Skeleton } from './Skeleton'

export function Panel({ title, actions, loading = false, id: anchor, description, error, children }: {
  title: ReactNode
  actions?: ReactNode
  loading?: boolean
  /** Target of a `#link` and of a failed save; also the section id of `useSettingsForm`. */
  id?: string
  /** One or two lines under the heading. */
  description?: ReactNode
  /** Why this section was not saved. */
  error?: string
  children: ReactNode
}) {
  const id = useId()
  return (
    <section className="panel" id={anchor} aria-labelledby={id} aria-busy={loading || undefined}>
      <div className="panel-head"><h2 id={id}>{title}</h2>{actions}</div>
      {description != null && <p className="panel-text">{description}</p>}
      <div className="panel-body">
        {error && <Alert tone="fail">{error}</Alert>}
        {loading ? <Skeleton lines={3} /> : children}
      </div>
    </section>
  )
}
