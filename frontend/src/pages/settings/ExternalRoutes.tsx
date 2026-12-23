import { useId, useRef, useState, type DragEvent } from 'react'
import { api, apiText, ApiError, describeError, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { Alert } from '../../components/ui/Alert'
import { Badge, type Tone } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { Field, Input, Select, Toggle } from '../../components/ui/Field'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { Table } from '../../components/ui/Table'
import { fieldErrors } from '../../components/updates/digest'
import { modalProps, useModal } from '../../components/useModal'
import { downloadText } from '../../lib/download'

type Route = Schemas['ExternalRouteOut']
type Auth = Route['auth']
type ImportRow = Schemas['ImportRowOut']
type ImportOut = Schemas['ExternalRoutesImportOut']

const path = (host: string) => `/api/edge/external-routes/${encodeURIComponent(host)}`
const IMPORT = '/api/edge/external-routes/import'
const MAX_FILE_BYTES = 256 * 1024
const STATUS_TONE: Record<string, Tone | undefined> = {
  create: 'ok', update: 'info', unchanged: undefined, skip: 'warn', conflict: 'fail',
}
const isImportable = (r: ImportRow) => r.status === 'create' || r.status === 'update'

function readFileText(file: File): Promise<string> {
  if (typeof file.text === 'function') return file.text()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(file)
  })
}

export function ExternalRoutes() {
  const list = useApi<Route[]>('/api/edge/external-routes')
  const [editing, setEditing] = useState<Route | 'new' | null>(null)
  const [importing, setImporting] = useState(false)
  const [confirm, setConfirm] = useState<Route | null>(null)
  const { error, run } = useAction()
  const exporter = useAction()
  const exportRoutes = () =>
    exporter.run(async () => {
      const text = await apiText('/api/edge/external-routes/export')
      downloadText('external-routes.yml', text, 'application/yaml;charset=utf-8')
    })
  const remove = async (host: string) => {
    await api(path(host), { method: 'DELETE' })
    setConfirm(null)
    list.reload()
  }
  // The re-auth dialog is the client's: an auth-none change answers reauth_required and the call is retried once.
  const toggle = (r: Route) =>
    run(async () => {
      await api(path(r.host), { method: 'PUT', body: { enabled: !r.enabled } })
      list.reload()
    })
  const pageError = list.error ?? error ?? exporter.error
  return (
    <div className="stack nu-page">
      <PageHeader title="External routes"
        summary="Serve a host under your domain from a backend that is not a StackHull app. A route without the StackHull login is open to the internet."
        actions={(
          <>
            <Button onClick={() => setImporting(true)} disabled={importing}>Import</Button>
            <Button onClick={() => void exportRoutes()} busy={exporter.pending}>Export</Button>
            <Button variant="primary" onClick={() => setEditing('new')} disabled={importing}>Add route</Button>
          </>
        )} />
      {pageError && <p role="alert">{pageError}</p>}
      <Panel title="Routes" loading={!list.data && !list.error}>
        {list.data?.length === 0 && (
          <EmptyState title="No external routes yet.">Add one to serve a NAS, a camera or another server under your domain.</EmptyState>
        )}
        {!!list.data?.length && (
          <Table label="External routes" rows={list.data} rowKey={(r) => r.host} columns={[
            { key: 'host', label: 'Host', render: (r) => (
              <>
                <strong>{r.fqdn ?? 'pending: set a domain'}</strong>{' '}
                {r.conflict && <Badge tone="fail" dot>{`conflict: ${r.conflict}`}</Badge>}
              </>
            ) },
            { key: 'backend', label: 'Backend', render: (r) => r.backend_url },
            { key: 'verify', label: 'TLS verify', render: (r) => (r.backend_url.startsWith('https://') ? (r.tls_verify ? 'yes' : 'no') : 'n/a') },
            { key: 'login', label: 'Login', render: (r) => (r.auth === 'sso' ? <Badge tone="ok" dot>SSO</Badge> : <Badge tone="warn" dot>no StackHull login</Badge>) },
            { key: 'enabled', label: 'Enabled', render: (r) => <input type="checkbox" aria-label={`Enabled ${r.host}`} checked={r.enabled} onChange={() => void toggle(r)} /> },
            { key: 'source', label: 'Source', render: (r) => (r.source === 'migrate' ? 'imported from v1' : 'operator') },
            { key: 'actions', label: 'Actions', render: (r) => (
              <div className="actions row">
                <Button size="sm" onClick={() => setEditing(r)}>{`Edit ${r.host}`}</Button>
                <Button size="sm" variant="danger" onClick={() => setConfirm(r)}>{`Delete ${r.host}`}</Button>
              </div>
            ) },
          ]} />
        )}
      </Panel>
      {importing && (
        <ImportPanel onClose={() => setImporting(false)} onImported={() => list.reload()} />
      )}
      {editing !== null && (
        <RouteForm key={editing === 'new' ? 'new' : editing.host} route={editing === 'new' ? null : editing}
          onSaved={() => { setEditing(null); list.reload() }} onCancel={() => setEditing(null)} />
      )}
      {confirm && (
        <ConfirmDialog title={`Delete ${confirm.host}?`} confirmLabel="Confirm delete" cancelLabel="Keep"
          onConfirm={() => remove(confirm.host)} onCancel={() => setConfirm(null)}>
          {`Delete the route ${confirm.fqdn ?? confirm.host}? The host stops being served.`}
        </ConfirmDialog>
      )}
    </div>
  )
}

function ImportPanel({ onClose, onImported }: { onClose: () => void; onImported: () => void }) {
  const [content, setContent] = useState('')
  const [fileName, setFileName] = useState<string | null>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const [onExisting, setOnExisting] = useState<'skip' | 'update'>('skip')
  const [preview, setPreview] = useState<ImportOut | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [result, setResult] = useState<ImportOut | null>(null)
  const previewAct = useAction()
  const applyAct = useAction()
  const previewError = fieldErrors(previewAct.failure).content ?? previewAct.error
  const applyError = fieldErrors(applyAct.failure).content ?? applyAct.error
  // Bumped whenever the content, the update mode or a request version changes; a response whose
  // captured version no longer matches is from older input and must not touch the table.
  const version = useRef(0)

  function resetPreview() {
    version.current += 1
    setPreview(null)
    setResult(null)
    setSelected(new Set())
  }

  function changeContent(value: string) {
    setContent(value)
    setFileName(null)
    setFileError(null)
    resetPreview()
  }

  async function acceptFile(file: File) {
    setContent('')
    setFileName(null)
    setFileError(null)
    resetPreview()
    const v = version.current
    const name = file.name.toLowerCase()
    if (!name.endsWith('.yml') && !name.endsWith('.yaml')) {
      setFileError('Only .yml and .yaml files are accepted.')
      return
    }
    if (file.size > MAX_FILE_BYTES) {
      setFileError('The file is larger than 256 KiB.')
      return
    }
    try {
      const text = await readFileText(file)
      if (v !== version.current) return
      setContent(text)
      setFileName(file.name)
    } catch {
      if (v !== version.current) return
      setFileError('The file could not be read.')
    }
  }

  function drop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragOver(false)
    const file = e.dataTransfer.files[0]
    if (file) void acceptFile(file)
  }

  function toggleHost(host: string, on: boolean) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (on) next.add(host)
      else next.delete(host)
      return next
    })
  }

  const chosen = (preview?.rows ?? []).filter((r) => isImportable(r) && selected.has(r.host)).map((r) => r.host)

  const doPreview = () =>
    previewAct.run(async () => {
      resetPreview()
      const v = ++version.current
      try {
        const out = await api<ImportOut>(IMPORT, {
          method: 'POST',
          body: { content, on_existing: onExisting, apply: false },
        })
        if (v !== version.current) return
        setPreview(out)
        setSelected(new Set(out.rows.filter(isImportable).map((r) => r.host)))
      } catch (e) {
        if (v !== version.current) return
        throw e
      }
    })

  const doApply = () =>
    applyAct.run(async () => {
      setResult(null)
      const v = ++version.current
      try {
        const out = await api<ImportOut>(IMPORT, {
          method: 'POST',
          body: { content, on_existing: onExisting, apply: true, hosts: chosen },
        })
        if (v !== version.current) {
          onImported()
          return
        }
        setPreview(null)
        setSelected(new Set())
        setResult(out)
        onImported()
      } catch (e) {
        if (v !== version.current) return
        throw e
      }
    })

  const applied = result?.applied ?? []
  const failed = result?.failed ?? []
  const failedRows = failed.map((host) => ({
    host, reason: result?.rows.find((r) => r.host === host)?.reason ?? null,
  }))

  return (
    <Panel title="Import external routes">
      <p className="muted">
        Import from a StackHull routes file or a Traefik dynamic YAML. Nothing is written until you preview and import.
      </p>
      <div className="import-drop" data-over={dragOver || undefined}
        onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
        onDragLeave={() => setDragOver(false)}
        onDrop={drop}>
        <label htmlFor="import-file">Drop a routes file here, or choose one (.yml or .yaml, up to 256 KiB)</label>
        <input id="import-file" type="file" accept=".yml,.yaml"
          onChange={(e) => { const file = e.target.files?.[0]; if (file) void acceptFile(file); e.target.value = '' }} />
      </div>
      {fileError && <p role="alert">{fileError}</p>}
      <Field label="Or paste routes YAML" id="import-paste">
        <textarea id="import-paste" rows={6} spellCheck={false} value={content}
          placeholder={'version: 1\nroutes:\n  - host: nas\n    backend_url: http://192.168.1.20:8080'}
          onChange={(e) => changeContent(e.target.value)} />
      </Field>
      {fileName && <p className="muted">{`Loaded ${fileName}`}</p>}
      <div className="actions row">
        <Button onClick={() => void doPreview()} busy={previewAct.pending} disabled={!content.trim()}>Preview</Button>
        <Toggle label="Update existing routes" checked={onExisting === 'update'}
          onChange={(e) => { setOnExisting(e.target.checked ? 'update' : 'skip'); resetPreview() }} />
      </div>
      {previewError && <p role="alert">{previewError}</p>}
      {applyError && <p role="alert">{applyError}</p>}
      {preview && (preview.rows.length === 0
        ? <p className="muted">The file has no routes.</p>
        : (
          <div className="table-wrap" tabIndex={0} role="region" aria-label="Import preview">
            <table className="table">
              <thead>
                <tr><th>Import</th><th>Host</th><th>Backend</th><th>Status</th><th>Reason</th></tr>
              </thead>
              <tbody>
                {preview.rows.map((r, i) => {
                  const detail = r.reason ?? (r.owner ? `owner: ${r.owner}` : '')
                  return (
                    <tr key={`${r.host}-${String(i)}`}>
                      <td>
                        {isImportable(r) && (
                          <input type="checkbox" aria-label={`Import ${r.host}`} checked={selected.has(r.host)}
                            onChange={(e) => toggleHost(r.host, e.target.checked)} />
                        )}
                      </td>
                      <td>
                        <strong>{r.host || r.ref || '-'}</strong>{' '}
                        {r.no_login && <Badge tone="warn" dot>no StackHull login</Badge>}
                      </td>
                      <td>{r.backend_url ?? '-'}</td>
                      <td><Badge tone={STATUS_TONE[r.status]} dot>{r.status}</Badge></td>
                      <td className="wrap">{detail || '-'}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ))}
      {result && (
        <div className="import-result">
          <p role="status">
            {`Imported ${applied.length} ${applied.length === 1 ? 'route' : 'routes'}${applied.length ? `: ${applied.join(', ')}` : ''}.`}
          </p>
          {failedRows.length > 0 && (
            <div role="alert">
              <p>{`Failed ${failedRows.length} ${failedRows.length === 1 ? 'route' : 'routes'}:`}</p>
              <ul className="compact-rows">
                {failedRows.map((f) => (
                  <li key={f.host}>{f.reason ? `${f.host}: ${f.reason}` : f.host}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      <div className="save-bar">
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" onClick={() => void doApply()} busy={applyAct.pending} disabled={chosen.length === 0}>
          {`Import ${chosen.length} ${chosen.length === 1 ? 'route' : 'routes'}`}
        </Button>
      </div>
    </Panel>
  )
}

function RouteForm({ route, onSaved, onCancel }: { route: Route | null; onSaved: () => void; onCancel: () => void }) {
  const [host, setHost] = useState(route?.host ?? '')
  const [backend, setBackend] = useState(route?.backend_url ?? '')
  const [verify, setVerify] = useState(route?.tls_verify ?? true)
  const [auth, setAuth] = useState<Auth>(route?.auth ?? 'sso')
  const [fields, setFields] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const ref = useModal()
  const id = useId()
  async function save() {
    setFields({})
    setError(null)
    setBusy(true)
    const common = { backend_url: backend.trim(), tls_verify: verify, auth }
    try {
      if (route) await api(path(route.host), { method: 'PUT', body: common })
      else await api('/api/edge/external-routes', { method: 'POST', body: { host: host.trim(), ...common } })
      onSaved()
    } catch (e) {
      const f = fieldErrors(e)
      if (e instanceof ApiError && e.status === 409) f.host = e.message
      setFields(f)
      if (!Object.keys(f).length) setError(describeError(e))
    } finally {
      setBusy(false)
    }
  }
  const title = route ? `Edit ${route.host}` : 'Add route'
  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={id} {...modalProps(busy, onCancel)}>
      <h2 id={id}>{title}</h2>
      <form aria-label={title} onSubmit={(e) => { e.preventDefault(); void save() }}>
        <Field label="Host label" id="route-host" help="The part before your domain: nas serves nas.example.com" error={fields.host}>
          <Input value={host} disabled={route !== null} required onChange={(e) => setHost(e.target.value)} />
        </Field>
        <Field label="Backend URL" id="route-backend" help="Where this host finds it, such as http://192.168.1.20:8080" error={fields.backend_url}>
          <Input value={backend} placeholder="http://192.168.1.20:8080" required onChange={(e) => setBackend(e.target.value)} />
        </Field>
        {backend.trim().startsWith('https://') && (
          <Toggle label="Verify the backend certificate" checked={verify} onChange={(e) => setVerify(e.target.checked)} />
        )}
        <Field label="Login" id="route-login" error={fields.auth}>
          <Select value={auth} onChange={(e) => setAuth(e.target.value as Auth)}
            options={[{ value: 'sso', label: 'SSO (StackHull login)' }, { value: 'none', label: 'None (open to the internet)' }]} />
        </Field>
        {auth === 'none' && <Alert tone="warn">Anyone on the internet can open this route. A route without the StackHull login needs you to confirm your password.</Alert>}
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <Button onClick={onCancel} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy}>Save</Button>
        </div>
      </form>
    </dialog>
  )
}
