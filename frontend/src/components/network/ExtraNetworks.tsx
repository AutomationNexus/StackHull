import { useCallback, useEffect, useId, useState } from 'react'
import { api, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { JobView } from '../JobView'
import { modalProps, useModal } from '../useModal'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { EmptyState } from '../ui/EmptyState'
import { Input, Select, Toggle } from '../ui/Field'
import { Panel } from '../ui/Panel'
import { SettingRow } from '../ui/SettingRow'

type Extra = Schemas['ExtraOut']
type Preview = Schemas['ExtraPreview']
type Draft = Record<(typeof FIELDS)[number][0], string>

const FIELDS = [
  ['parent', 'Parent interface'], ['v4_subnet', 'Subnet (IPv4)'], ['v4_gateway', 'Gateway (IPv4)'], ['v4_ip_range', 'Range (IPv4)'],
  ['v6_subnet', 'Subnet (IPv6)'], ['v6_gateway', 'Gateway (IPv6)'], ['v6_ip_range', 'Range (IPv6)'],
] as const
const DRIVERS = ['bridge', 'macvlan', 'ipvlan'].map((v) => ({ value: v, label: v }))
const MODES = ['l2', 'l3'].map((v) => ({ value: v, label: v }))

const blank = (): Draft => ({ parent: '', v4_subnet: '', v4_gateway: '', v4_ip_range: '', v6_subnet: '', v6_gateway: '', v6_ip_range: '' })

/** A finding's tone follows its own status; an unknown word reads as a plain note, never as a success. */
const findingTone = (status: string) =>
  status === 'blocked' || status === 'fail' ? 'fail' : status === 'warn' ? 'warn' : status === 'ok' ? 'ok' : 'neutral'

/**
 * Extra networks. Every change, also a removal, is a preview in a dialog first, worked out by the server; Apply
 * queues the job, which runs under the list, and the list is read again when it ends.
 */
export function ExtraNetworks() {
  const list = useApi<{ extras: Extra[] }>('/api/network/extra')
  const [open, setOpen] = useState<{ kind: 'edit'; extra: Extra | null } | { kind: 'delete'; name: string } | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const [running, setRunning] = useState(false)
  const applied = (r: Preview) => {
    setOpen(null)
    setJobId(r.job_id ?? null)
    setRunning(r.job_id != null)
    if (r.job_id == null) list.reload()
  }
  const close = () => setOpen(null)

  return (
    <>
      <Panel title="Extra networks" id="extra-networks" loading={!list.data && !list.error}
        description="Networks next to the default one, for apps that need their own range or an address on your LAN."
        actions={<Button disabled={running} onClick={() => setOpen({ kind: 'edit', extra: null })}>New network</Button>}>
        {list.error && <p role="alert">{list.error}</p>}
        {list.data?.extras.length === 0 && <EmptyState title="No extra networks" />}
        {!!list.data?.extras.length && (
          <ul className="compact-rows" aria-label="Extra networks">
            {list.data.extras.map((e) => (
              <li key={e.name}>
                <span className="row-name">{e.name}</span>
                <Badge>{e.driver}</Badge>
                <span className="muted row-detail">
                  {[e.parent, e.v4_subnet, e.v6_subnet].filter(Boolean).join(', ')}
                  {e.attached_apps.length ? ` · used by ${e.attached_apps.join(', ')}` : ''}
                </span>
                {e.warnings.map((w) => <span key={w.code} className="row-warn" role="status" data-tone="warn">{w.message}</span>)}
                <span className="row-actions">
                  <Button size="sm" disabled={running} onClick={() => setOpen({ kind: 'edit', extra: e })}>{`Edit ${e.name}`}</Button>
                  <Button size="sm" variant="danger" disabled={running} onClick={() => setOpen({ kind: 'delete', name: e.name })}>{`Delete ${e.name}`}</Button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Panel>
      {open?.kind === 'edit' && <NetworkDialog extra={open.extra} onApplied={applied} onClose={close} />}
      {open?.kind === 'delete' && <DeleteDialog name={open.name} onApplied={applied} onClose={close} />}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={() => { setRunning(false); list.reload() }} />}
    </>
  )
}

/** What the server says the change does: the lines of the plan, then its findings. */
function ChangePreview({ preview }: { preview: Preview }) {
  return (
    <div className="change-preview" role="group" aria-label="Change preview">
      <pre>{preview.lines.join('\n')}</pre>
      {preview.findings.map((f) => <p key={f.code + f.path} role="status" data-tone={findingTone(f.status)}>{`${f.status}: ${f.message}${f.hint ? ` (${f.hint})` : ''}`}</p>)}
    </div>
  )
}

type DialogProps = { onApplied: (r: Preview) => void; onClose: () => void }

/** The form for a new or changed network. An edit after the preview drops it: Apply only sends what was previewed. */
function NetworkDialog({ extra, onApplied, onClose }: DialogProps & { extra: Extra | null }) {
  const ref = useModal()
  const id = useId()
  const [name, setName] = useState(extra?.name ?? '')
  const [driver, setDriver] = useState<Extra['driver']>(extra?.driver ?? 'bridge')
  const [mode, setMode] = useState<Extra['ipvlan_mode']>(extra?.ipvlan_mode ?? 'l2')
  const [d, setD] = useState<Draft>(extra ? Object.fromEntries(FIELDS.map(([k]) => [k, extra[k] ?? ''])) as Draft : blank())
  const [preview, setPreview] = useState<Preview | null>(null)
  const { error, pending, run } = useAction()
  const applying = pending && preview !== null // a preview can be left, an apply can't
  const send = (apply: boolean) => {
    // a bridge has no parent interface: the server refuses one, so a value typed for another driver is left out
    const values = Object.entries(d).map(([k, v]) => [k, (k === 'parent' && driver === 'bridge') ? null : v.trim() || null])
    const network = { name, driver, ipvlan_mode: driver === 'ipvlan' ? mode : 'l2', ...Object.fromEntries(values) }
    return api<Preview>(extra ? `/api/network/extra/${extra.name}` : '/api/network/extra', { method: extra ? 'PUT' : 'POST', body: { network, apply } })
  }
  const edited = <A,>(apply: (value: A) => void) => (value: A) => { setPreview(null); apply(value) }
  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={id} {...modalProps(applying, onClose)}>
      <h2 id={id}>{extra ? `Change ${extra.name}` : 'New network'}</h2>
      <form onSubmit={(ev) => { ev.preventDefault(); void run(async () => { setPreview(null); setPreview(await send(false)) }) }}>
        <SettingRow label="Extra network name" id="extra-name" locked={extra !== null} help={extra ? 'A network cannot be renamed.' : undefined}>
          <Input value={name} disabled={extra !== null} onChange={(ev) => edited(setName)(ev.target.value)} />
        </SettingRow>
        <SettingRow label="Driver" id="extra-driver" help="Bridge stays inside this host. Macvlan and ipvlan give apps an address on your LAN.">
          <Select value={driver} options={DRIVERS} onChange={(ev) => edited(setDriver)(ev.target.value as Extra['driver'])} />
        </SettingRow>
        {driver === 'ipvlan' && (
          <SettingRow label="IPvlan mode" id="extra-mode">
            <Select value={mode} options={MODES} onChange={(ev) => edited(setMode)(ev.target.value as Extra['ipvlan_mode'])} />
          </SettingRow>
        )}
        {FIELDS.filter(([k]) => k !== 'parent' || driver !== 'bridge').map(([k, label]) => (
          <SettingRow key={k} label={label} id={`extra-${k}`} help={k === 'parent' ? 'The network card of this host, or a VLAN of it.' : undefined}>
            <Input value={d[k]} onChange={(ev) => edited(setD)({ ...d, [k]: ev.target.value })} />
          </SettingRow>
        ))}
        {error && <p role="alert">{error}</p>}
        {preview && <ChangePreview preview={preview} />}
        <div className="actions">
          <Button onClick={onClose} disabled={applying}>Cancel</Button>
          <Button type="submit" variant={preview ? 'secondary' : 'primary'} busy={pending && !preview} disabled={!name.trim()}>Preview</Button>
          {preview && <Button variant="primary" busy={pending} onClick={() => void run(async () => onApplied(await send(true)))}>Apply</Button>}
        </div>
      </form>
    </dialog>
  )
}

/** Removing a network: the preview is there when the dialog opens, and is worked out again when the choice changes. */
function DeleteDialog({ name, onApplied, onClose }: DialogProps & { name: string }) {
  const ref = useModal()
  const id = useId()
  const [detach, setDetach] = useState(false)
  const [preview, setPreview] = useState<Preview | null>(null)
  const { error, pending, run } = useAction()
  const applying = pending && preview !== null
  const send = useCallback((apply: boolean) =>
    api<Preview>(`/api/network/extra/${name}?detach=${detach}&apply=${apply}`, { method: 'DELETE' }), [name, detach])
  useEffect(() => {
    let gone = false
    void run(async () => { const p = await send(false); if (!gone) setPreview(p) })
    return () => { gone = true }
  }, [run, send])
  return (
    <dialog ref={ref} className="app-dialog" aria-labelledby={id} {...modalProps(applying, onClose)}>
      <h2 id={id}>{`Delete ${name}?`}</h2>
      <Toggle label="Detach attached apps when deleting" checked={detach} onChange={(ev) => { setPreview(null); setDetach(ev.target.checked) }} />
      {error && <p role="alert">{error}</p>}
      {preview && <ChangePreview preview={preview} />}
      <div className="actions">
        <Button onClick={onClose} disabled={applying}>Cancel</Button>
        <Button variant="danger" busy={pending} disabled={!preview} onClick={() => void run(async () => onApplied(await send(true)))}>Apply</Button>
      </div>
    </dialog>
  )
}
