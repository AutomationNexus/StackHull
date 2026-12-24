import type { Schemas } from '../../api/client'
import { Badge, type Tone } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Toggle } from '../ui/Field'
import { RelativeTime } from '../ui/RelativeTime'

type Channel = Schemas['ChannelOut']

/** The last send's verdict in words, with the tone its badge takes. */
function lastResult(c: Channel): [string, Tone | undefined] {
  const r = c.last_result
  if (!r) return ['never sent', undefined]
  return r.ok
    ? ['ok', 'ok']
    : [`failed: ${r.error_class ?? 'error'}${r.status ? ` (${r.status})` : ''}`, 'fail']
}

/**
 * One channel in the `Channels` list: its id, kind, last result and events, the enabled switch,
 * Edit / Test / Delete and the Test verdict. Every change comes back through the parent's reload; nothing here is optimistic.
 */
export function ChannelRow({ channel: c, result, onFlip, onEdit, onTest, onDelete }: {
  channel: Channel
  /** The last Test verdict for this channel, if any: its text and whether the send failed. */
  result?: { text: string, failed: boolean }
  onFlip: () => void
  onEdit: () => void
  onTest: () => void
  onDelete: () => void
}) {
  const [text, tone] = lastResult(c)
  return (
    <li className="nu-row" data-enabled={c.enabled}>
      <div className="nu-head">
        <strong className="nu-name">{c.id}</strong>{' '}
        <Badge>{c.kind}</Badge>{' '}
        <Badge tone={tone} dot={tone !== undefined}>{text}</Badge>
        {c.last_result && <span className="nu-meta muted">{' '}last sent <RelativeTime at={c.last_result.ts} /></span>}
      </div>
      <p className="nu-meta muted">{c.events.length ? `Events: ${c.events.join(', ')}` : 'No events chosen'}</p>
      <div className="actions row">
        <Toggle label="Enabled" aria-label={`Enabled ${c.id}`} checked={c.enabled} onChange={onFlip} />
        <Button size="sm" aria-label={`Edit ${c.id}`} onClick={onEdit}>Edit</Button>
        <Button size="sm" aria-label={`Test ${c.id}`} onClick={onTest}>Test</Button>
        <Button size="sm" variant="danger" aria-label={`Delete ${c.id}`} onClick={onDelete}>Delete</Button>
      </div>
      {result && <p className="nu-meta" role="status" data-tone={result.failed ? 'fail' : undefined}>{result.text}</p>}
    </li>
  )
}
