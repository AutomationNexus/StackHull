// StatusHero: a page that answers "is it all right?" opens with the answer. It holds the page's one h1.
import type { ReactNode } from 'react'
import { StatusDot, type Tone } from './Badge'

export function StatusHero({ tone, label, title, lead, facts = [], actions, art }: {
  tone: Tone
  /** The state in one or two words, beside the dot: "Running". */
  label: string
  title: ReactNode
  lead?: ReactNode
  facts?: readonly { term: string; value: ReactNode }[]
  actions?: ReactNode
  /** Decoration on the right; hidden from assistive tech. */
  art?: ReactNode
}) {
  return (
    <header className="status-hero on-deck">
      <div className="status-hero-text">
        <span className="pill"><StatusDot tone={tone} />{label}</span>
        <h1>{title}</h1>
        {lead != null && <p>{lead}</p>}
        {facts.length > 0 && (
          <dl className="status-hero-facts">
            {facts.map((f) => <div key={f.term}><dt>{f.term}</dt><dd>{f.value}</dd></div>)}
          </dl>
        )}
        {actions != null && <div className="actions">{actions}</div>}
      </div>
      {art != null && <div aria-hidden="true">{art}</div>}
    </header>
  )
}
