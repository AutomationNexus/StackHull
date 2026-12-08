import type { Schemas } from '../../api/client'
import { Badge, type Tone } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Toggle } from '../ui/Field'

type Channel = Schemas['ChannelOut']

/** The last send's verdict in words, with the tone its badge takes. */
function lastResult(c: Channel): [string, Tone | undefined] {
  const r = c.last_result
  if (!r) return ['never sent', undefined]
  return r.ok
    ? [`ok ${r.ts}`, 'ok']
    : [`failed: ${r.error_class ?? 'error'}${r.status ? ` (${r.status})` : ''}`, 'fail']
}

/**
 * One channel in the `Channels` list: its id, kind, last result and events, the enabled switch,
 * Edit / Test / Delete, the Test verdict and Delete's inline confirmation. Every change comes back
 * through the parent's reload; nothing here is optimistic.
 */
export function ChannelRow({ channel: c, result, confirming, onFlip, onEdit, onTest, onAsk, onDelete, onKeep }: {
  channel: Channel
  /** The last Test verdict for this channel, if any: its text and whether the send failed. */
  result?: { text: string, failed: boolean }
  confirming: boolean
  onFlip: () => void
  onEdit: () => void
  onTest: () => void
  onAsk: () => void
  onDelete: () => void
  onKeep: () => void
}) {
  const [text, tone] = lastResult(c)
  return (
    <li className="nu-row" data-enabled={c.enabled}>
      <div className="nu-head">
        <strong className="nu-name">{c.id}</strong>{' '}
        <Badge>{c.kind}</Badge>{' '}
        <span className="muted">-</span>{' '}
        <Badge tone={tone} dot={tone !== undefined}>{text}</Badge>
      </div>
      <p className="nu-meta muted">{c.events.length ? `Events: ${c.events.join(', ')}` : 'No events chosen'}</p>
      <div className="actions row">
        <Toggle label={`Enabled ${c.id}`} checked={c.enabled} onChange={onFlip} />
        <Button size="sm" onClick={onEdit}>{`Edit ${c.id}`}</Button>
        <Button size="sm" onClick={onTest}>{`Test ${c.id}`}</Button>
        <Button size="sm" variant="danger" onClick={onAsk}>{`Delete ${c.id}`}</Button>
      </div>
      {result && <p className="nu-meta" role="status" data-tone={result.failed ? 'fail' : undefined}>{result.text}</p>}
      {confirming && (
        <div className="nu-confirm" role="alertdialog" aria-label={`Delete ${c.id}?`}>
          <p>{`Delete ${c.id} and its stored secrets?`}</p>
          <div className="actions row">
            <Button size="sm" variant="danger" onClick={onDelete}>Confirm delete</Button>
            <Button size="sm" variant="ghost" onClick={onKeep}>Keep</Button>
          </div>
        </div>
      )}
    </li>
  )
}
