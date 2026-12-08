import { useState } from 'react'
import { api, type Schemas } from '../../../api/client'
import { useApi } from '../../../api/useApi'
import { Button } from '../../../components/ui/Button'
import { Input } from '../../../components/ui/Field'
import { Panel } from '../../../components/ui/Panel'
import { Table, type Column } from '../../../components/ui/Table'
import { Errs, Field } from './Field'
import { fieldErrors, message, strings, words, type Errors, type Row } from './model'

interface Draft { v4: string; v6: string; binds: Row[]; attach: string }

const draftOf = (g: Row): Draft => ({
  v4: typeof g.static_v4 === 'string' ? g.static_v4 : '',
  v6: typeof g.static_v6 === 'string' ? g.static_v6 : '',
  binds: Array.isArray(g.binds) ? (g.binds as Row[]) : [],
  attach: strings(g.attach).join(', '),
})

/** Keys the form does not edit (a per-container address mapping, host_ip_*) are carried through unchanged. */
function groupOf(stored: Row, d: Draft): Row {
  const g: Row = { ...stored, binds: d.binds, attach: words(d.attach) }
  for (const [k, v] of [['static_v4', d.v4], ['static_v6', d.v6]] as const) {
    if (typeof stored[k] === 'object' && stored[k] !== null) continue
    g[k] = v.trim() === '' ? null : v.trim()
  }
  return g
}

const BIND_COLS = [['container', 'Container'], ['container_port', 'Container port'], ['proto', 'Protocol'], ['host_port', 'Host port'], ['family', 'Family']] as const

/** Static addresses, host binds and extra networks; Preview shows the diff, Apply stores it and redeploys. */
export function NetworkFields({ app, stored, busy, onJob }: {
  app: string
  stored: Row
  busy: boolean
  onJob: (jobId: number) => void
}) {
  const [d, setD] = useState<Draft>(() => draftOf(stored))
  const [errors, setErrors] = useState<Errors>({})
  const [lines, setLines] = useState<string[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const url = `/api/apps/${app}/options/network`
  const grants = useApi<Schemas['GrantList']>('/api/network/grants')
  const temporary = (grants.data?.grants ?? []).filter((g) => g.tool === app || g.app === app)

  async function go(apply: boolean) {
    setError(null)
    setErrors({})
    try {
      const body = groupOf(stored, d)
      if (apply) {
        const r = await api<{ job_id: number | null }>(url, { method: 'PUT', body })
        if (r.job_id !== null) onJob(r.job_id)
        setLines(null)
      } else {
        setLines((await api<Schemas['NetworkPreview']>(`${url}/preview`, { method: 'POST', body })).lines)
      }
    } catch (e) {
      setErrors(fieldErrors(e))
      setError(message(e))
    }
  }
  const setBind = (i: number, k: string, v: string) =>
    setD({ ...d, binds: d.binds.map((b, j) => (j === i ? { ...b, [k]: k.endsWith('port') ? (v === '' ? '' : Number(v)) : v } : b)) })
  const index = (b: Row) => d.binds.indexOf(b)
  const columns: Column<Row>[] = [
    ...BIND_COLS.map(([k, label]): Column<Row> => ({
      key: k, label,
      render: (b) => <Input aria-label={label} value={String(b[k] ?? '')} onChange={(e) => setBind(index(b), k, e.target.value)} />,
    })),
    {
      key: 'remove', label: '',
      render: (b) => (
        <Button size="sm" variant="ghost" aria-label={`Remove port ${index(b) + 1}`}
          onClick={() => setD({ ...d, binds: d.binds.filter((x) => x !== b) })}>Remove</Button>
      ),
    },
  ]
  const bindErrors = Object.entries(errors).filter(([p]) => p.startsWith('network.binds.'))

  return (
    <Panel title="Network">
      <Errs errors={errors} at="vpn.mode" />
      <div className="field-grid">
        {(['v4', 'v6'] as const).map((f) => (
          <Field key={f} label={`Static IP${f}`} errors={errors} at={`network.static_${f}`}>
            <Input value={d[f]} placeholder="auto" disabled={typeof stored[`static_${f}`] === 'object' && stored[`static_${f}`] !== null}
              onChange={(e) => setD({ ...d, [f]: e.target.value })} />
          </Field>
        ))}
      </div>
      <h3 className="sub-head">Host ports</h3>
      <div className="binds">
        <Table columns={columns} rows={d.binds} rowKey={(_, i) => String(i)} empty="No host ports" />
      </div>
      {bindErrors.map(([p, ms]) => ms.map((m) => <p key={p + m} role="alert">{m}</p>))}
      <Errs errors={errors} at="network.binds" />
      <Button size="sm" onClick={() => setD({ ...d, binds: [...d.binds, { container: 'main', proto: 'tcp', family: 'both' }] })}>Add port</Button>
      <Field label="Extra networks" errors={errors} at="network.attach" help="Comma-separated network names">
        <Input value={d.attach} onChange={(e) => setD({ ...d, attach: e.target.value })} />
      </Field>
      {error && <p role="alert">{error}</p>}
      {temporary.map((g) => (
        <p key={g.id} className="muted" role="status">
          {`${g.tool} has temporary access to every app on ${g.network} until ${new Date(g.expires_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`}
        </p>
      ))}
      {lines && (lines.length === 0 ? <p className="muted">No change.</p> : <pre className="diff" aria-label="Network changes">{lines.join('\n')}</pre>)}
      <div className="actions">
        <Button disabled={busy} onClick={() => void go(false)}>Preview network changes</Button>
        <Button variant="primary" disabled={busy} onClick={() => void go(true)}>Apply network changes</Button>
      </div>
    </Panel>
  )
}
