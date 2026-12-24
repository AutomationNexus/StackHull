import { useState } from 'react'
import { post, type Schemas } from '../../api/client'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import type { Pending } from './types'

const many = (n: number) => `${n} ${n === 1 ? 'record' : 'records'}`

/**
 * The waiting rows that only replace the note of a previous owner, done together. They go out by item key and not by
 * queue id: the key covers the live record too, so a row that changed since is refused by the server.
 */
export function RestampNotes({ rows, onDone }: { rows: readonly Pending[]; onDone: () => void }) {
  const [asking, setAsking] = useState(false)
  const [result, setResult] = useState<{ text: string; left: string[] } | null>(null)
  const mine = rows.flatMap((p) => (p.restamp && p.item ? [{ key: p.item, rec: p.record ?? p.live }] : []))
  const nameOf = (key: string) => {
    const rec = mine.find((m) => m.key === key)?.rec
    return rec ? `${rec.type} ${rec.name}` : 'A record'
  }
  const restamp = async () => {
    const r = await post<Schemas['DnsRestampOut']>('/api/dns/pending/restamp', { items: mine.map((m) => m.key) })
    setAsking(false)
    setResult({
      text: `Owner notes: ${r.applied} rewritten, ${r.failed} failed, ${r.skipped} skipped.${r.status !== 'ok' && r.reason ? ` ${r.reason}` : ''}`,
      left: r.rows.filter((x) => x.status !== 'applied').map((x) => `${nameOf(x.item)}: ${x.reason || x.status}`),
    })
    onDone()
  }
  if (mine.length === 0 && !result) return null
  return (
    <section aria-label="Owner notes" id="dns-owner-notes">
      {mine.length > 0 && (
        <>
          <p>{`${many(mine.length)} below ${mine.length === 1 ? 'has' : 'have'} the note of a tool that managed the zone before. Nothing else about ${mine.length === 1 ? 'it' : 'them'} differs.`}</p>
          <div className="actions row"><Button size="sm" onClick={() => setAsking(true)}>Rewrite owner notes</Button></div>
        </>
      )}
      {result && <p role="status">{result.text}</p>}
      {result && result.left.length > 0 && (
        <ul aria-label="Notes that were not rewritten">{result.left.map((l) => <li key={l}>{l}</li>)}</ul>
      )}
      {asking && (
        <ConfirmDialog title="Rewrite the owner notes?" confirmLabel={`Rewrite ${many(mine.length)}`} tone="primary"
          onConfirm={restamp} onCancel={() => setAsking(false)}>
          <p>Only the note changes; the records keep their content. A backup is made first, and the limit on changes in one run does not count here.</p>
          <p><strong>Do not restore a DNS backup made before this.</strong> Restoring one deletes these records.</p>
          <ul aria-label="Records">{mine.map((m) => <li key={m.key}>{nameOf(m.key)}</li>)}</ul>
        </ConfirmDialog>
      )}
    </section>
  )
}
