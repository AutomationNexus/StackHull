// Disclosure: a native <details> for settings few people need. The closed line says what is inside.
import type { ReactNode } from 'react'
import { ChevronRight } from './icons'

export function Disclosure({ title, summary, id, open, children }: {
  title: ReactNode
  /** One line about what is inside, shown while it is closed and open. */
  summary?: ReactNode
  id?: string
  /** Open at first; the reader's own click wins after that. */
  open?: boolean
  children: ReactNode
}) {
  return (
    <details className="disclosure" id={id} open={open}>
      <summary>
        <ChevronRight />
        <span>
          <span className="disclosure-title">{title}</span>
          {summary && <span className="disclosure-summary">{summary}</span>}
        </span>
      </summary>
      <div className="disclosure-body">{children}</div>
    </details>
  )
}
