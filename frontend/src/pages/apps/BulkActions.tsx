/* The bar for the selected apps: Restart, Stop and Update, one question for all of them, then one job per app. The
   results list keeps a line per app, so one failure never hides what happened to the others. */
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, describeError, type Schemas } from '../../api/client'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Panel } from '../../components/ui/Panel'
import { isActive, JOB_TONES } from '../../lib/jobStatus'
import { safeHref } from '../../lib/safeHref'
import type { Tile } from '../dashboard/appLink'
import { planBulk, type BulkItem, type BulkVerb } from './bulk'

type Job = Schemas['JobOut']

const VERB: Record<BulkVerb, string> = { restart: 'Restart', stop: 'Stop', update: 'Update' }
const apps = (n: number) => `${n} ${n === 1 ? 'app' : 'apps'}`
const POLL_MS = 2000
/** After this many failed reads in a row the line stops asking and points at the job page. */
const MAX_MISSES = 5

interface Result { id: string; name: string; jobId: number | null; status: string; text?: string | null; misses: number }
const waiting = (r: Result) => r.jobId !== null && isActive(r.status) && r.misses < MAX_MISSES
const TONE = { sending: 'info', skipped: 'info', refused: 'fail', done: 'ok' } as const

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
  const [results, setResults] = useState<{ verb: BulkVerb; rows: Result[] } | null>(null)
  const [running, setRunning] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const endRef = useRef(onEnd)
  useEffect(() => { endRef.current = onEnd })

  const patch = (id: string, change: Partial<Result>) =>
    setResults((r) => r && { ...r, rows: r.rows.map((x) => (x.id === id ? { ...x, ...change } : x)) })

  // Only jobs that have not ended are read again; the timer stops by itself with the last of them.
  const rows = results?.rows
  useEffect(() => {
    const open = rows?.filter(waiting) ?? []
    if (open.length === 0) return
    const ctrl = new AbortController()
    const timer = setTimeout(async () => {
      // one state change for the whole round: a change re-runs this effect, which would drop the slower answers
      const next = new Map(await Promise.all(open.map(async (r): Promise<[string, Partial<Result>]> => {
        try {
          const job = await api<Job>(`/api/jobs/${String(r.jobId)}`, { signal: ctrl.signal })
          return [r.id, { status: job.status, text: job.error ?? r.text, misses: 0 }]
        } catch {
          return [r.id, { misses: r.misses + 1 }]
        }
      })))
      if (ctrl.signal.aborted) return
      setResults((r) => r && { ...r, rows: r.rows.map((x) => ({ ...x, ...next.get(x.id) })) })
      if ([...next.values()].some((c) => c.status && !isActive(c.status))) endRef.current()
    }, POLL_MS)
    return () => { clearTimeout(timer); ctrl.abort() }
  }, [rows])

  async function check(verb: BulkVerb) {
    setChecking(verb)
    const items = await planBulk(verb, selected)
    setChecking(null)
    setAsk({ verb, items })
  }

  async function run(verb: BulkVerb, items: BulkItem[]) {
    setAsk(null)
    setRunning(true)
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
  const has = results !== null
  useEffect(() => { if (has) box.current?.focus() }, [has])

  const todo = ask?.items.filter((i) => i.send) ?? []
  return (
    <>
      {results && (
        <div ref={box} tabIndex={-1} className="bulk-results">
          <Panel title={`${VERB[results.verb]}: ${apps(results.rows.length)}`}
            actions={<Button size="sm" disabled={running} onClick={() => setResults(null)}>Dismiss</Button>}>
            <ul aria-label="Result per app">
              {results.rows.map((r) => (
                <li key={r.id}>
                  <strong>{r.name}</strong>
                  <Badge dot tone={TONE[r.status as keyof typeof TONE] ?? JOB_TONES[r.status] ?? 'info'}>{r.status}</Badge>
                  {r.jobId !== null && <Link to={`/jobs/${r.jobId}`}>{`Job ${r.jobId}`}</Link>}
                  {r.text && <span className="muted">{r.text}</span>}
                  {r.misses >= MAX_MISSES && <span role="alert">Could not read how it ended. Open the job to see.</span>}
                </li>
              ))}
            </ul>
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
      {items.map((i) => {
        const notes = safeHref(i.notesUrl)
        return (
          <li key={i.id}>
            <strong>{i.name}</strong>
            {i.skip && <span>{`Left out: ${i.skip}.`}</span>}
            {i.warnings.map((w) => <span key={w}>{w}</span>)}
            {notes && <a href={notes} target="_blank" rel="noopener noreferrer">{`Release notes of ${i.name}`}</a>}
          </li>
        )
      })}
    </ul>
  )
}
