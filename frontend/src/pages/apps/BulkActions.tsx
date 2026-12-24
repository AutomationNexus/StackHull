/* The bar for the selected apps: Restart, Stop and Update, one question for all of them, then one job per app. The
   results list keeps a line per app, so one failure never hides what happened to the others. */
import { useEffect, useRef, useState } from 'react'
import { describeError } from '../../api/client'
import { Alert } from '../../components/ui/Alert'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { LeaveGuard } from '../../components/ui/LeaveGuard'
import { Panel } from '../../components/ui/Panel'
import { safeHref } from '../../lib/safeHref'
import type { Tile } from '../dashboard/appLink'
import { planBulk, type BulkItem, type BulkOffer, type BulkVerb } from './bulk'
import { JobLines } from './JobLines'
import { useJobLines, type JobLine } from './useJobLines'

const VERB: Record<BulkVerb, string> = { restart: 'Restart', stop: 'Stop', update: 'Update' }
const apps = (n: number) => `${n} ${n === 1 ? 'app' : 'apps'}`

export function BulkActions({ selected, hidden, onClear, onEnd }: {
  selected: Tile[]
  /** How many of them the filter hides right now. */
  hidden: number
  onClear: () => void
  /** A job of the batch ended: the page's own lists are out of date. */
  onEnd: () => void
}) {
  const [checking, setChecking] = useState<BulkVerb | null>(null)
  const [ask, setAsk] = useState<{ verb: BulkVerb; items: BulkItem[] } | null>(null)
  const [results, setResults] = useState<{ verb: BulkVerb; rows: JobLine[] } | null>(null)
  const [running, setRunning] = useState(false)
  const [runs, setRuns] = useState(0) // counts the runs: the results of each one take the focus
  const box = useRef<HTMLDivElement>(null)

  const patch = (id: string, change: Partial<JobLine>) =>
    setResults((r) => r && { ...r, rows: r.rows.map((x) => (x.id === id ? { ...x, ...change } : x)) })

  useJobLines(results?.rows, (next) => setResults((r) => r && { ...r, rows: r.rows.map((x) => ({ ...x, ...next.get(x.id) })) }), onEnd)

  async function check(verb: BulkVerb) {
    setChecking(verb)
    const items = await planBulk(verb, selected)
    setChecking(null)
    setAsk({ verb, items })
  }

  async function run(verb: BulkVerb, items: BulkItem[]) {
    setAsk(null)
    setRunning(true)
    setRuns((n) => n + 1)
    setResults({ verb, rows: items.map((i) => ({
      id: i.id, name: i.name, jobId: null, misses: 0, status: i.send ? 'sending' : 'skipped', text: i.skip,
    })) })
    onClear()
    for (const i of items) {
      if (!i.send) continue
      try {
        const { jobId, note } = await i.send()
        patch(i.id, jobId === null ? { status: 'done', text: note ?? 'nothing to do' } : { status: 'queued', jobId, text: note })
      } catch (e) {
        patch(i.id, { status: 'refused', text: describeError(e) })
      }
    }
    setRunning(false)
  }
  useEffect(() => { if (runs > 0) box.current?.focus() }, [runs])

  const todo = ask?.items.filter((i) => i.send) ?? []
  return (
    <>
      <LeaveGuard when={running} message="The action is still being sent to the apps. If you leave now, you will not see which apps refused it." />
      {results && (
        <div ref={box} tabIndex={-1} className="bulk-results">
          <Panel title={`${VERB[results.verb]}: ${apps(results.rows.length)}`}
            actions={<Button size="sm" disabled={running} onClick={() => setResults(null)}>Dismiss</Button>}>
            <JobLines label="Result per app" lines={results.rows} />
          </Panel>
        </div>
      )}
      {ask && todo.length > 0 && (
        <ConfirmDialog title={`${VERB[ask.verb]} ${apps(todo.length)}?`} tone={ask.verb === 'stop' ? 'danger' : 'primary'}
          confirmLabel={`${VERB[ask.verb]} ${apps(todo.length)}`} onCancel={() => setAsk(null)} onConfirm={() => void run(ask.verb, ask.items)}>
          <Items items={ask.items} />
          {ask.verb === 'restart' && (
            <p role="note">Restarting can briefly pause webhook sinks other apps feed, such as crossseed-style tools.</p>
          )}
          <p>Each app gets its own job. If one fails, the others still run.</p>
        </ConfirmDialog>
      )}
      {ask && todo.length === 0 && (
        <div role="alert" className="alert bulk-none">
          <p>{`Nothing to ${VERB[ask.verb].toLowerCase()}:`}</p>
          <Items items={ask.items} />
          <Button size="sm" onClick={() => setAsk(null)}>Close</Button>
        </div>
      )}
      {selected.length > 0 && (
        <section className="bulk-bar" aria-label="Selected apps">
          <p aria-live="polite"><strong>{`${selected.length} selected`}</strong>
            {hidden > 0 && <span className="muted">{` (${hidden} hidden by the filter)`}</span>}</p>
          <Button variant="ghost" size="sm" onClick={onClear}>Clear</Button>
          <span className="bulk-verbs">
            {(['stop', 'update', 'restart'] as const).map((v) => (
              <Button key={v} variant={v === 'stop' ? 'danger' : v === 'restart' ? 'primary' : undefined} busy={checking === v}
                disabled={running || (checking !== null && checking !== v)} onClick={() => void check(v)}>{VERB[v]}</Button>
            ))}
          </span>
        </section>
      )}
    </>
  )
}

function Items({ items }: { items: BulkItem[] }) {
  return (
    <ul className="bulk-items">
      {items.map((i) => (
        <li key={i.id}>
          <strong>{i.name}</strong>
          {i.skip && <span>{`Left out: ${i.skip}.`}</span>}
          {i.warnings.map((w) => <span key={w}>{w}</span>)}
          {i.offers?.map((o) => <Offer key={o.container} offer={o} name={i.offers!.length > 1 ? `${i.name} (${o.container})` : i.name} />)}
        </li>
      ))}
    </ul>
  )
}

function Offer({ offer, name }: { offer: BulkOffer; name: string }) {
  const notes = safeHref(offer.notesUrl)
  return (
    <div className="bulk-offer" role="group" aria-label={`Update of ${name}`}>
      <span>{offer.move}</span>
      {offer.risk && <Alert tone="fail" label={offer.risk.label}>{offer.risk.note}</Alert>}
      {offer.notes.map((n) => <span key={n}>{n}</span>)}
      {notes && <a href={notes} target="_blank" rel="noopener noreferrer">{`Release notes of ${name}`}</a>}
    </div>
  )
}
