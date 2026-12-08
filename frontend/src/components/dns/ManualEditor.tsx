import { useState } from 'react'
import { api, ApiError } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { fieldErrors } from '../updates/digest'
import { Button } from '../ui/Button'
import { Field, Input, Select } from '../ui/Field'
import { Panel } from '../ui/Panel'
import type { Manual } from './types'
import { fromSuffix } from './v6'

const KINDS = ['host', 'cname', 'txt', 'mx', 'srv', 'caa'].map((k) => ({ value: k, label: k }))
const V4 = [{ value: 'none', label: 'none' }, { value: 'nat', label: 'NAT (public IPv4)' }, { value: 'fixed', label: 'fixed address' }]

/** Manual rows: list, add, edit, remove. A row is a desired record set; the next run plans it (still in review). */
export function ManualEditor({ hostV6, onChanged }: { hostV6: string | null; onChanged: () => void }) {
  const list = useApi<Manual[]>('/api/dns/manual')
  const [editing, setEditing] = useState<Manual | 'new' | null>(null)
  const { error, run } = useAction()
  const reload = () => { list.reload(); onChanged() }
  const remove = (r: Manual) => run(async () => { await api(`/api/dns/manual/${r.id}`, { method: 'DELETE' }); reload() })
  return (
    <Panel title="Manual records" loading={!list.data && !list.error}
      actions={editing === null && <Button size="sm" onClick={() => setEditing('new')}>Add manual record</Button>}>
      {(list.error ?? error) && <p role="alert">{list.error ?? error}</p>}
      {list.data?.length === 0 && <p className="muted">No manual records.</p>}
      {!!list.data?.length && (
        <div className="table-wrap" tabIndex={0} role="region" aria-label="DNS manual records">
          <table className="table" aria-label="Manual records">
            <thead><tr><th>Name</th><th>Kind</th><th>Value</th><th>Enabled</th><th>Actions</th></tr></thead>
            <tbody>
              {list.data.map((r) => (
                <tr key={r.id}>
                  <td>{r.name}</td>
                  <td>{r.kind}</td>
                  <td>{r.kind === 'host' ? [r.v6_suffix, r.v4_mode !== 'none' ? `v4 ${r.v4_fixed ?? r.v4_mode}` : null, r.lan_addr ? `lan ${r.lan_addr}` : null].filter(Boolean).join(', ') : r.value}</td>
                  <td>{r.enabled ? 'yes' : 'no'}</td>
                  <td>
                    <div className="actions row">
                      <Button size="sm" onClick={() => setEditing(r)}>{`Edit ${r.name}`}</Button>
                      <Button size="sm" variant="danger" onClick={() => void remove(r)}>{`Remove ${r.name}`}</Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing !== null && (
        <ManualForm key={editing === 'new' ? 'new' : editing.id} row={editing === 'new' ? null : editing} hostV6={hostV6}
          onSaved={() => { setEditing(null); reload() }} onCancel={() => setEditing(null)} />
      )}
    </Panel>
  )
}

function ManualForm({ row, hostV6, onSaved, onCancel }: { row: Manual | null; hostV6: string | null; onSaved: () => void; onCancel: () => void }) {
  const [name, setName] = useState(row?.name ?? '')
  const [kind, setKind] = useState(row?.kind ?? 'host')
  const [suffix, setSuffix] = useState(row?.v6_suffix ?? '')
  const [v4, setV4] = useState(row?.v4_mode ?? 'none')
  const [fixed, setFixed] = useState(row?.v4_fixed ?? '')
  const [lan, setLan] = useState(row?.lan_addr ?? '')
  const [value, setValue] = useState(row?.value ?? '')
  const [prio, setPrio] = useState(row?.priority?.toString() ?? '')
  const [enabled, setEnabled] = useState(row?.enabled ?? true)
  const [fields, setFields] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  const host = kind === 'host'
  const preview = host && suffix ? fromSuffix(hostV6, suffix) : null
  async function save() {
    setFields({})
    setError(null)
    const body = host
      ? { name: name.trim(), kind, v6_suffix: suffix.trim() || null, v4_mode: v4, v4_fixed: v4 === 'fixed' ? fixed.trim() || null : null,
          lan_addr: lan.trim() || null, value: null, priority: null, enabled }
      : { name: name.trim(), kind, v6_suffix: null, v4_mode: 'none', v4_fixed: null, lan_addr: null, value: value.trim() || null,
          priority: prio.trim() === '' ? null : Number(prio), enabled }
    try {
      if (row) await api(`/api/dns/manual/${row.id}`, { method: 'PUT', body })
      else await api('/api/dns/manual', { method: 'POST', body })
      onSaved()
    } catch (e) {
      const f = fieldErrors(e)
      setFields(f)
      if (!Object.keys(f).length) setError(e instanceof ApiError ? e.message : 'Request failed')
    }
  }
  return (
    <form className="nu-form" aria-label={row ? `Edit ${row.name}` : 'Add manual record'} onSubmit={(e) => { e.preventDefault(); void save() }}>
      <Field label="Name" id="dns-name" help="@ is the apex" error={fields.name}>
        <Input value={name} required onChange={(e) => setName(e.target.value)} />
      </Field>
      <Field label="Kind" id="dns-kind">
        <Select value={kind} options={KINDS} onChange={(e) => setKind(e.target.value)} />
      </Field>
      {host ? (
        <>
          <Field label="IPv6 suffix" id="dns-suffix" help="An interface id such as ::10, added to the host's /64" error={fields.v6_suffix}>
            <Input value={suffix} placeholder="::10" onChange={(e) => setSuffix(e.target.value)} />
          </Field>
          {suffix && <p role="status" className="muted" data-tone={preview ? 'neutral' : 'warn'}>{preview ? `AAAA ${preview}` : 'No preview: needs a valid suffix and a host IPv6.'}</p>}
          <Field label="IPv4" id="dns-v4" error={fields.v4_mode}>
            <Select value={v4} options={V4} onChange={(e) => setV4(e.target.value as typeof v4)} />
          </Field>
          {v4 === 'fixed' && (
            <Field label="Fixed IPv4 address" id="dns-fixed" error={fields.v4_fixed}>
              <Input value={fixed} placeholder="198.51.100.7" onChange={(e) => setFixed(e.target.value)} />
            </Field>
          )}
          <Field label="LAN address" id="dns-lan" help="Optional, for local rewrites" error={fields.lan_addr}>
            <Input value={lan} placeholder="192.168.1.20" onChange={(e) => setLan(e.target.value)} />
          </Field>
        </>
      ) : (
        <>
          <Field label="Value" id="dns-value" error={fields.value}>
            <Input value={value} onChange={(e) => setValue(e.target.value)} />
          </Field>
          <Field label="Priority" id="dns-prio" error={fields.priority}>
            <Input type="number" value={prio} onChange={(e) => setPrio(e.target.value)} />
          </Field>
        </>
      )}
      <label className="row">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Enabled
      </label>
      <div className="save-bar">
        {error && <p role="alert">{error}</p>}
        <Button onClick={onCancel}>Cancel</Button>
        <Button type="submit" variant="primary">Save</Button>
      </div>
    </form>
  )
}
