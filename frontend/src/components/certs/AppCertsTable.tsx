import { useState } from 'react'
import { api, ApiError, type Schemas } from '../../api/client'
import { ApplySelect } from '../ui/ApplySelect'
import { Table, type Column } from '../ui/Table'

type Row = Schemas['AssignmentOut']

/**
 * `App certificates`: each installed domain app, its URL and the certificate that serves it. The
 * select is controlled by the server's answer, so a refused change (overlap, unknown name, a
 * consumer on a named certificate) snaps back and the refusal is shown verbatim. A choice counts
 * only with Apply.
 */
export function AppCertsTable({ rows, certs, onChanged }: {
  rows: Row[]
  /** Every certificate name; `default` is always offered. */
  certs: string[]
  onChanged: () => void
}) {
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const options = [...new Set(['default', ...certs])].map((n) => ({ value: n, label: n }))

  async function assign(app: string, name: string) {
    setError(null)
    setBusy(true)
    try {
      await api(`/api/certs/assignments/${encodeURIComponent(app)}`, { method: 'PUT', body: { name } })
      onChanged()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Request failed')
    } finally {
      setBusy(false)
    }
  }

  const columns: Column<Row>[] = [
    { key: 'app', label: 'App' },
    { key: 'url', label: 'URL', render: (r) => <span className="cert-url">{r.url}</span> },
    {
      key: 'cert',
      label: 'Certificate',
      render: (r) => (
        <ApplySelect label={`Certificate for ${r.app}`} options={options} value={r.cert} busy={busy}
          onApply={(name) => void assign(r.app, name)} />
      ),
    },
  ]

  return (
    <>
      {error && <p role="alert">{error}</p>}
      <Table columns={columns} rows={rows} rowKey={(r) => r.app} caption="App certificates"
        empty="No installed app is exposed on a domain" />
    </>
  )
}
