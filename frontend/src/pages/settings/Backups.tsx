import { useState } from 'react'
import { api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { RecoveryKeyButton } from '../../components/backups/RecoveryKeyButton'
import { RecoveryKeyDialog } from '../../components/backups/RecoveryKeyDialog'
import { RestoreDialog } from '../../components/backups/RestoreDialog'
import { JobView } from '../../components/JobView'
import { Setting } from '../../components/settings/Setting'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { KeyValue } from '../../components/ui/KeyValue'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { Table, type Column } from '../../components/ui/Table'
import { Toggle } from '../../components/ui/Field'

type Policy = Schemas['BackupsSettingsResponse']
type BackupSet = Schemas['BackupOut']
type Encryption = Schemas['EncryptionState']
/** What `useApi` hands a child: the last answer, its error, and a way to ask again. */
type Query<T> = { data?: T; error?: string; reload: () => void }

const TONE = { ok: 'ok', partial: 'warn', failed: 'fail', interrupted: 'fail' } as const

export function Backups() {
  const policy = useApi<Policy>('/api/settings/backups')
  const enc = useApi<Encryption>('/api/backups/encryption')
  const sets = useApi<BackupSet[]>('/api/backups')
  const [jobId, setJobId] = useState<number | null>(null)
  const [running, setRunning] = useState(false)
  const [restoring, setRestoring] = useState<BackupSet | null>(null)
  const [exporting, setExporting] = useState(false)
  const { error, run } = useAction()
  const start = (id: number) => { setJobId(id); setRunning(true) }
  const err = policy.error ?? error
  const runNow = () =>
    void run(async () => start((await post<Schemas['JobAccepted']>('/api/backups/run', {})).job_id))
  const verifyNow = (id: string) =>
    void run(async () => start((await post<Schemas['JobAccepted']>(`/api/backups/${id}/verify`, {})).job_id))
  // A browser download cannot re-auth, so the export link is minted here (re-auth included) and used once.
  const exportNow = (id: string) =>
    void run(async () => {
      setExporting(true)
      try {
        const t = await post<Schemas['ExportTicket']>(`/api/backups/${id}/export/ticket`)
        const a = document.createElement('a')
        a.href = `/api/backups/${id}/export?ticket=${encodeURIComponent(t.ticket)}`
        a.download = `${id}.tar`
        a.rel = 'noopener'
        document.body.append(a)
        a.click()
        a.remove()
      } finally {
        setExporting(false)
      }
    })

  return (
    <div className="stack backups">
      <PageHeader
        title="Backups"
        summary="The policy, the encryption key and the sets on the backup target."
        actions={<Button variant="primary" disabled={running} onClick={runNow}>Run now</Button>}
      />
      {err && <p role="alert">{err}</p>}
      {policy.data ? <PolicyForm p={policy.data} onChanged={policy.reload} /> : !policy.error && <Panel title="Policy" loading>{null}</Panel>}
      <EncryptionPanel enc={enc} />
      <Panel title="Backup sets">
        {sets.error && <p role="alert">{sets.error}</p>}
        <Table
          columns={columns(running || exporting, setRestoring, verifyNow, exportNow)}
          rows={sets.data ?? []}
          rowKey={(s) => s.id}
          empty="No backups yet"
          caption="Backup sets"
        />
      </Panel>
      <p className="muted">
        Verify reads every archive back without extracting anything; Export downloads the whole set as one tar
        for an off-site copy. Restoring the manager itself is CLI-only:{' '}
        <code>hull backup restore &lt;set&gt; --manager</code> (as root).
      </p>
      {restoring && (
        <RestoreDialog set={restoring} onClose={() => setRestoring(null)} onStarted={(id) => { setRestoring(null); start(id) }} />
      )}
      {jobId !== null && <JobView key={jobId} jobId={jobId} onEnd={() => { setRunning(false); sets.reload() }} />}
    </div>
  )
}

/** The set list: the "unencrypted" badge is the API's `encrypted: false`, never a guess from the policy. */
function columns(running: boolean, onRestore: (s: BackupSet) => void, onVerify: (id: string) => void,
  onExport: (id: string) => void): Column<BackupSet>[] {
  return [
    {
      key: 'id',
      label: 'Set',
      render: (s) => (
        <>
          <span className="backups-id">{s.id}</span>
          {!s.encrypted && <Badge tone="warn" dot>unencrypted</Badge>}
        </>
      ),
    },
    { key: 'status', label: 'Status', render: (s) => <Badge tone={TONE[s.status as keyof typeof TONE] ?? 'info'}>{s.status}</Badge> },
    { key: 'apps', label: 'Apps', render: (s) => s.apps?.join(', ') ?? 'unfinished' },
    { key: 'size', label: 'Size', num: true, render: (s) => `${s.size} B` },
    { key: 'started_at', label: 'Started' },
    { key: 'finished_at', label: 'Finished', render: (s) => s.finished_at ?? 'never' },
    { key: 'retention_class', label: 'Retention', render: (s) => (s.pinned ? `${s.retention_class}, pinned` : s.retention_class) },
    { key: 'path', label: 'Stored at' },
    {
      key: 'actions',
      label: <span className="sr-only">Actions</span>,
      render: (s) => (
        <div className="actions">
          <Button size="sm" disabled={running || !s.apps?.length} onClick={() => onRestore(s)}>{`Restore ${s.id}`}</Button>
          <Button size="sm" disabled={running} onClick={() => onVerify(s.id)}>{`Verify ${s.id}`}</Button>
          <Button size="sm" disabled={running} onClick={() => onExport(s.id)}>{`Export ${s.id}`}</Button>
        </div>
      ),
    },
  ]
}

/** The policy form and the read-only encryption switch: the switch lives in the Encryption panel. */
function PolicyForm({ p, onChanged }: { p: Policy; onChanged: () => void }) {
  const v = p.values
  const [d, setD] = useState({
    schedule: v.schedule ?? '', daily: String(v.retention.daily), weekly: String(v.retention.weekly), monthly: String(v.retention.monthly),
    manager: v.include_manager_db,
  })
  const [saved, setSaved] = useState(false)
  const { error, pending, run } = useAction()
  const set = (k: keyof typeof d, x: string | boolean) => { setSaved(false); setD({ ...d, [k]: x }) }
  const save = () =>
    run(async () => {
      await api('/api/settings/backups', {
        method: 'PUT',
        body: {
          schedule: d.schedule.trim() || null, include_manager_db: d.manager,
          retention: { daily: Number(d.daily), weekly: Number(d.weekly), monthly: Number(d.monthly) },
        },
      })
      setSaved(true)
      onChanged()
    })
  const why = p.read_only_reasons
  // The switch has its own route (and its own panel), so the server says where to go, not that the field is locked.
  const encryptHelp = p.own_route.encrypt ?? why.encrypt
  return (
    <Panel title="Policy">
      <form onSubmit={(e) => { e.preventDefault(); void save() }}>
        <Setting label="Daily time (HH:MM host-local; empty is off)" value={d.schedule} reason={why.schedule} onChange={(x) => set('schedule', x)} />
        {(['daily', 'weekly', 'monthly'] as const).map((k) => (
          <Setting key={k} label={`Keep ${k}`} type="number" min="0" value={d[k]} onChange={(x) => set(k, x)} />
        ))}
        <div className="field">
          <Toggle label="Encrypt backups" checked={v.encrypt} disabled readOnly />
          {encryptHelp && <p className="field-help">{encryptHelp}</p>}
        </div>
        {error && <p role="alert">{error}</p>}
        <div className="actions row">
          <Button type="submit" busy={pending}>Save</Button>
          {saved && <p role="status">Saved.</p>}
        </div>
      </form>
    </Panel>
  )
}

/** The live encryption state and the one way to see the key again (re-auth, then the dialog). */
function EncryptionPanel({ enc }: { enc: Query<Encryption> }) {
  const [confirmOff, setConfirmOff] = useState(false)
  const [recovery, setRecovery] = useState<string | null>(null) // only the off-to-on switch hands out a key
  const { error, run } = useAction()
  const s = enc.data
  const switchTo = (encrypt: boolean) =>
    run(async () => {
      const r = await api<Schemas['EncryptionOut']>('/api/backups/encryption', { method: 'PUT', body: { encrypt } })
      setConfirmOff(false)
      setRecovery(r.recovery_key)
      enc.reload()
    })
  return (
    <Panel
      title="Encryption"
      loading={!s && !enc.error}
      actions={s && <Badge tone={s.encrypt ? 'ok' : 'warn'} dot>{s.encrypt ? 'encrypted' : 'unencrypted'}</Badge>}
    >
      {enc.error && <p role="alert">{enc.error}</p>}
      {s && (
        <div className="backups-enc">
          <KeyValue
            label="Encryption state"
            items={[
              { term: 'Sets', value: s.encrypt ? 'new sets are encrypted' : 'new sets are stored unencrypted' },
              { term: 'Key id', value: s.key_id ?? 'none' },
              { term: 'Recovery key', value: s.recovery_key_saved ? 'saved' : 'not saved yet' },
            ]}
          />
          <div className="actions row">
            <RecoveryKeyButton disabled={s.key_id === null} onSaved={enc.reload} />
            {s.encrypt
              ? <Button onClick={() => setConfirmOff(true)}>Turn encryption off</Button>
              : <Button onClick={() => void switchTo(true)}>Turn encryption on</Button>}
          </div>
          {confirmOff && (
            <div className="backups-confirm" role="alertdialog" aria-label="Turn encryption off?">
              <p>{'New backups will be stored unencrypted. Sets already made stay encrypted and still need the recovery key.'}</p>
              <div className="actions row">
                <Button onClick={() => void switchTo(false)}>Confirm turn off</Button>
                <Button variant="ghost" onClick={() => setConfirmOff(false)}>Keep encryption</Button>
              </div>
            </div>
          )}
          {error && <p role="alert">{error}</p>}
        </div>
      )}
      {recovery && <RecoveryKeyDialog recoveryKey={recovery} onClose={() => { setRecovery(null); enc.reload() }} />}
    </Panel>
  )
}
