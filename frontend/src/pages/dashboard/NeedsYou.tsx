/* What needs the operator, as cards under the hero: critical and warning items in the server's order, each with the one
   step that helps. The rest, and the notes, are on `/attention` (the hero links there). A failed refresh keeps the last
   answer and warns beside it. An address from the server becomes a link only through `safeAction`. */
import { useId, useState } from 'react'
import { Link } from 'react-router'
import { Alert } from '../../components/ui/Alert'
import { Button } from '../../components/ui/Button'
import { RelativeTime } from '../../components/ui/RelativeTime'
import type { AttentionState } from '../../hooks/useAttention'
import { SEVERITY_ICON, SEVERITY_LABEL, safeAction, severityOf, type AttentionItem } from '../attention/model'
import { SafeApplyDialog } from '../attention/SafeApplyDialog'
import { ago } from './format'

/** The rest are one click away on the page. */
export const NEEDS_CARDS = 4

function Card({ item, names, onChanged }: {
  item: AttentionItem
  names: ReadonlyMap<string, string>
  onChanged: () => void
}) {
  const id = useId()
  const severity = severityOf(item)
  const Icon = SEVERITY_ICON[severity]
  const [applying, setApplying] = useState(false)
  const app = item.app_id ? { to: `/apps/${encodeURIComponent(item.app_id)}`, name: names.get(item.app_id) ?? item.app_id } : null
  const age = item.since ? ago(item.since) : ''
  const step = safeAction(item.action) ?? (app ? { to: app.to, label: `Open ${app.name}` } : { to: '/attention', label: 'See details' })
  return (
    <li className="dash-need" data-severity={severity} data-kind={item.kind}>
      <span className="dash-sev"><Icon size={18} /></span>
      <h3 id={id}><span className="sr-only">{SEVERITY_LABEL[severity]}: </span>{item.title}</h3>
      <p>{item.detail}</p>
      {(app || age) && (
        <p className="dash-need-meta">
          {app && <Link to={app.to}>{app.name}</Link>}
          {age && <RelativeTime at={item.since} />}
        </p>
      )}
      {item.kind === 'update.available'
        ? <Button size="sm" aria-describedby={id} onClick={() => setApplying(true)}>Safe updates…</Button>
        : <Link className="btn btn-sm" aria-describedby={id} to={step.to}>{step.label}</Link>}
      {applying && <SafeApplyDialog onClose={() => setApplying(false)} onQueued={onChanged} />}
    </li>
  )
}

export function NeedsYou({ attention, names }: { attention: AttentionState; names: ReadonlyMap<string, string> }) {
  const { urgent, error, generatedAt, reload } = attention
  return (
    <>
      {urgent.length > 0 && (
        <ul className="dash-needs" aria-label="Needs you">
          {urgent.slice(0, NEEDS_CARDS).map((item) => <Card key={item.id} item={item} names={names} onChanged={reload} />)}
        </ul>
      )}
      {/* With no answer ever received the hero itself says so and offers Retry. */}
      {error && generatedAt !== null && <Alert tone="warn">Could not refresh: {error}</Alert>}
    </>
  )
}
