import { useId, useState } from 'react'
import { api, describeError } from '../../api/client'
import { useApi } from '../../api/useApi'
import { fieldErrors } from '../updates/digest'
import { Button } from '../ui/Button'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { EmptyState } from '../ui/EmptyState'
import { Field, Input, Select, Toggle } from '../ui/Field'
import { Panel } from '../ui/Panel'
import { modalProps, useModal } from '../useModal'
import type { Manual } from './types'
import { fromSuffix } from './v6'

const KINDS = [
  { value: 'host', label: 'Host (A and AAAA)' }, { value: 'cname', label: 'CNAME (another name)' }, { value: 'txt', label: 'TXT (text)' },
  { value: 'mx', label: 'MX (mail server)' }, { value: 'srv', label: 'SRV (service)' }, { value: 'caa', label: 'CAA (certificate authority)' },
]
/** What goes in Value, per kind, in the form the API reads. */
const VALUE_HELP: Record<string, string> = {
  cname: 'The name it points to, such as nas.example.com',
  txt: 'The text of the record',
  mx: 'The mail server, such as mail.example.com',
  srv: 'Weight, port and target: 5 5223 chat.example.com',
  caa: 'Flags, tag and value: 0 issue "letsencrypt.org"',
}
const hasPriority = (kind: string) => kind === 'mx' || kind === 'srv'
const V4 = [{ value: 'none', label: 'none' }, { value: 'nat', label: 'NAT (public IPv4)' }, { value: 'fixed', label: 'fixed address' }]

/** Manual rows: list, add, edit, remove. A row is a desired record set; the next run plans it (still in review). */
export function ManualEditor({ hostV6, onChanged }: { hostV6: string | null; onChanged: () => void }) {
  const list = useApi<Manual[]>('/api/dns/manual')
  const [editing, setEditing] = useState<Manual | 'new' | null>(null)
  const [removing, setRemoving] = useState<Manual | null>(null)
  const reload = () => { list.reload(); onChanged() }
  const remove = async (r: Manual) => {
    await api(`/api/dns/manual/${r.id}`, { method: 'DELETE' })
    setRemoving(null)
    reload()
  }
  return (
    <Panel title="Manual records" loading={!list.data && !list.error}
      actions={<Button size="sm" onClick={() => setEditing('new')}>Add manual record</Button>}>
      {list.error && <p role="alert">{list.error}</p>}
      {list.data?.length === 0 && <EmptyState title="No manual records.">Add one for a name that no app of StackHull owns.</EmptyState>}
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
                      <Button size="sm" variant="danger" onClick={() => setRemoving(r)}>{`Remove ${r.name}`}</Button>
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
      {removing && (
        <ConfirmDialog title={`Remove ${removing.name}?`} confirmLabel="Remove record" onConfirm={() => remove(removing)} onCancel={() => setRemoving(null)}>
          The next run takes this name out of the DNS plan. Whoever uses it can no longer find it.
        </ConfirmDialog>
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
  const [busy, setBusy] = useState(false)
  const ref = useModal()
  const id = useId()
  const host = kind === 'host'
  const preview = host && suffix ? fromSuffix(hostV6, suffix) : null
  async function save() {
    setFields({})
    setError(null)
    setBusy(true)
    const body = host
      ? { name: name.trim(), kind, v6_suffix: suffix.trim() || null, v4_mode: v4, v4_fixed: v4 === 'fixed' ? fixed.trim() || null : null,
          lan_addr: lan.trim() || null, value: null, priority: null, enabled }
      : { name: name.trim(), kind, v6_suffix: null, v4_mode: 'none', v4_fixed: null, lan_addr: null, value: value.trim() || null,
          priority: !hasPriority(kind) || prio.trim() === '' ? null : Number(prio), enabled }
    try {
      if (row) await api(`/api/dns/manual/${row.id}`, { method: 'PUT', body })
      else await api('/api/dns/manual', { method: 'POST', body })
      onSaved()
    } catch (e) {
      const f = fieldErrors(e)
      setFields(f)
      if (!Object.keys(f).length) setError(describeError(e))
      setBusy(false)
    }
  }
  const title = row ? `Edit ${row.name}` : 'Add manual record'
  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={id} {...modalProps(busy, onCancel)}>
    <h2 id={id}>{title}</h2>
    <form aria-label={title} onSubmit={(e) => { e.preventDefault(); void save() }}>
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
          <Field label="Value" id="dns-value" help={VALUE_HELP[kind]} error={fields.value}>
            <Input value={value} onChange={(e) => setValue(e.target.value)} />
          </Field>
          {hasPriority(kind) && (
            <Field label="Priority" id="dns-prio" help="The lowest number is tried first" error={fields.priority}>
              <Input type="number" value={prio} onChange={(e) => setPrio(e.target.value)} />
            </Field>
          )}
        </>
      )}
      <Toggle label="Enabled" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
      {error && <p role="alert">{error}</p>}
      <div className="actions">
        <Button onClick={onCancel} disabled={busy}>Cancel</Button>
        <Button type="submit" variant="primary" busy={busy}>Save</Button>
      </div>
    </form>
    </dialog>
  )
}
