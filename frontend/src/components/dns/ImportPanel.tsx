import { useState } from 'react'
import { api } from '../../api/client'
import { useAction } from '../../api/useAction'
import { Button } from '../ui/Button'
import { Panel } from '../ui/Panel'
import type { ImportOut, Manual } from './types'

/** Read the zone (no write): adopt proposals go to the review queue, manual-row suggestions can be accepted here. */
export function ImportPanel({ onChanged, off = false }: { onChanged: () => void; off?: boolean }) {
  const [out, setOut] = useState<ImportOut | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [made, setMade] = useState<number | null>(null)
  const { error, run } = useAction()
  const start = () => run(async () => {
    setMade(null)
    setPicked([])
    setOut(await api<ImportOut>('/api/dns/import', { method: 'POST' }))
    onChanged()
  })
  const accept = () => run(async () => {
    const rows = await api<Manual[]>('/api/dns/import/accept', { method: 'POST', body: { ids: picked } })
    setMade(rows.length)
    setPicked([])
    onChanged()
  })
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))
  return (
    <Panel title="Import existing zone" actions={<Button disabled={off} onClick={() => void start()}>Import existing zone</Button>}>
      <p className="muted">Reads the zone; nothing is written. Accepted rows and adopted records still pass through review before Cloudflare changes.</p>
      {error && <p role="alert">{error}</p>}
      {out && (
        <div className="stack">
          <p role="status">{`${out.records.length} live records read; ${out.queued} adopt proposals went to the review queue.`}</p>
          {out.notes.map((n) => <p key={n} className="muted">{n}</p>)}
          {out.suggestions.length === 0 && <p className="muted">No manual-row suggestions.</p>}
          {out.suggestions.length > 0 && (
            <>
              <ul className="plain-list">
                {out.suggestions.map((s) => (
                  <li key={s.id}>
                    <label className="row">
                      <input type="checkbox" checked={picked.includes(s.id)} onChange={() => toggle(s.id)} aria-label={`Suggest ${s.name}`} />
                      <strong>{`${s.kind} ${s.name}`}</strong>
                      <span>{s.value ?? s.v6_suffix ?? ''}</span>
                    </label>
                    {s.note && <small className="muted">{s.note}</small>}
                  </li>
                ))}
              </ul>
              <Button variant="primary" disabled={!picked.length} onClick={() => void accept()}>Accept selected</Button>
            </>
          )}
          {made !== null && <p role="status">{`${made} manual rows created; they go through review before any change.`}</p>}
        </div>
      )}
    </Panel>
  )
}
