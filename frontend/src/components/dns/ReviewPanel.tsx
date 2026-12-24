import { useState } from 'react'
import { api } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { EmptyState } from '../ui/EmptyState'
import { Panel } from '../ui/Panel'
import { RestampNotes } from './RestampNotes'
import type { Pending, RunOut } from './types'

/** The review queue. Approving writes the zone and needs a recent re-auth: the client opens the dialog and retries. */
export function ReviewPanel({ onChanged }: { onChanged: () => void }) {
  const list = useApi<Pending[]>('/api/dns/pending')
  const [picked, setPicked] = useState<number[]>([])
  const [result, setResult] = useState<string | null>(null)
  const { error, run } = useAction()
  const toggle = (id: number) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))
  const done = () => { setPicked([]); list.reload(); onChanged() }
  const approve = () => run(async () => {
    const r = await api<RunOut>('/api/dns/pending/apply', { method: 'POST', body: { ids: picked } })
    setResult(`Approved: ${r.applied} applied, ${r.failed} failed, ${r.skipped} skipped.`)
    done()
  })
  const reject = () => run(async () => {
    const r = await api<{ rejected: number }>('/api/dns/pending/reject', { method: 'POST', body: { ids: picked } })
    setResult(`Rejected ${r.rejected}.`)
    done()
  })
  return (
    <Panel title="Review queue" loading={!list.data && !list.error} actions={
      <div className="actions row">
        <Button variant="primary" size="sm" disabled={!picked.length} onClick={() => void approve()}>Approve selected</Button>
        <Button size="sm" disabled={!picked.length} onClick={() => void reject()}>Reject selected</Button>
      </div>}>
      {(list.error ?? error) && <p role="alert">{list.error ?? error}</p>}
      {result && <p role="status">{result}</p>}
      <RestampNotes rows={list.data ?? []} onDone={done} />
      {list.data?.length === 0 && <EmptyState title="Nothing waits for review.">Changes to records that StackHull does not own show up here.</EmptyState>}
      {!!list.data?.length && (
        <ul className="plain-list">
          {list.data.map((p) => {
            const rec = p.record ?? p.live
            return (
              <li key={p.id}>
                <label className="row">
                  <input type="checkbox" checked={picked.includes(p.id)} onChange={() => toggle(p.id)}
                    aria-label={`Select ${p.action} ${rec?.name ?? p.id}`} />
                  <Badge tone={p.action === 'delete' ? 'fail' : 'warn'}>{p.action}</Badge>
                  <strong>{rec ? `${rec.type} ${rec.name}` : `item ${p.id}`}</strong>
                  {rec && <span>{rec.content}</span>}
                  {p.live?.proxied && <Badge tone="warn">proxied</Badge>}
                </label>
                <small className="muted">{p.reason}</small>
              </li>
            )
          })}
        </ul>
      )}
    </Panel>
  )
}
