import { useMemo, useState } from 'react'
import { api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { useApi } from '../../api/useApi'
import { ChosenAppsDialog } from '../../components/backups/ChosenAppsDialog'
import { RecoveryKeyButton } from '../../components/backups/RecoveryKeyButton'
import { RecoveryKeyDialog } from '../../components/backups/RecoveryKeyDialog'
import { RestoreDialog } from '../../components/backups/RestoreDialog'
import { keyProblem } from '../../components/backups/keyProblem'
import { VerifyKeyDialog } from '../../components/backups/VerifyKeyDialog'
import { JobView } from '../../components/JobView'
import { TextSetting } from '../../components/settings/TextSetting'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { KeyValue } from '../../components/ui/KeyValue'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { RelativeTime } from '../../components/ui/RelativeTime'
import { SettingsForm } from '../../components/ui/SaveBar'
import { SettingRow } from '../../components/ui/SettingRow'
import { Table, type Column } from '../../components/ui/Table'
import { Toggle } from '../../components/ui/Field'
import { useSettingsForm } from '../../hooks/useSettingsForm'
import { bytes } from '../system/format'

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
  const [choosing, setChoosing] = useState(false)
  const [verifying, setVerifying] = useState<string | null>(null)
  const { error, run } = useAction()
  const start = (id: number) => { setJobId(id); setRunning(true) }
  const err = policy.error ?? error
  const runNow = () =>
    void run(async () => start((await post<Schemas['JobAccepted']>('/api/backups/run', {})).job_id))
  const verifyNow = (id: string) =>
    void run(async () => {
      try {
        start((await post<Schemas['JobAccepted']>(`/api/backups/${id}/verify`, {})).job_id)
      } catch (e) {
        if (!keyProblem(e)) throw e
        setVerifying(id) // made with another host's key: ask for its recovery key
      }
    })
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
        summary="When backups run, how long they are kept, and the sets on the backup target."
        actions={(
          <>
            <Button disabled={running} onClick={() => setChoosing(true)}>Choose apps…</Button>
            <Button variant="primary" disabled={running} onClick={runNow}>Run now</Button>
          </>
        )}
      />
      {err && <p role="alert">{err}</p>}
      {policy.data ? <PolicyForm p={policy.data} onChanged={policy.reload} /> : !policy.error && <Panel title="Schedule and retention" loading>{null}</Panel>}
      <EncryptionPanel enc={enc} />
      <Panel id="backup-sets" title="Backup sets" description="Verify reads every archive back and changes nothing. Export downloads the whole set as one file, for a copy elsewhere.">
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
        StackHull itself is restored from the command line, as root:{' '}
        <code>hull backup restore &lt;set&gt; --manager</code>
      </p>
      {restoring && (
        <RestoreDialog set={restoring} onClose={() => setRestoring(null)} onStarted={(id) => { setRestoring(null); start(id) }} />
      )}
      {choosing && <ChosenAppsDialog onStarted={(id) => { setChoosing(false); start(id) }} onCancel={() => setChoosing(false)} />}
      {verifying !== null && (
        <VerifyKeyDialog setId={verifying} onStarted={(id) => { setVerifying(null); start(id) }} onCancel={() => setVerifying(null)} />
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
    { key: 'size', label: 'Size', num: true, render: (s) => bytes(s.size) },
    { key: 'started_at', label: 'Started', render: (s) => <RelativeTime at={s.started_at} /> },
    { key: 'finished_at', label: 'Finished', render: (s) => <RelativeTime at={s.finished_at} /> },
    { key: 'retention_class', label: 'Retention', render: (s) => (s.pinned ? `${s.retention_class}, pinned` : s.retention_class) },
    { key: 'path', label: 'Stored at' },
    {
      key: 'actions',
      label: <span className="sr-only">Actions</span>,
      render: (s) => (
        <div className="actions">
          <Button size="sm" aria-label={`Restore ${s.id}`} disabled={running || !s.apps?.length} onClick={() => onRestore(s)}>Restore</Button>
          <Button size="sm" aria-label={`Verify ${s.id}`} disabled={running} onClick={() => onVerify(s.id)}>Verify</Button>
          <Button size="sm" aria-label={`Export ${s.id}`} disabled={running} onClick={() => onExport(s.id)}>Export</Button>
        </div>
      ),
    },
  ]
}

type Values = { schedule: string; daily: string; weekly: string; monthly: string; manager: boolean }

// core/settings.py: BackupsSettings and Retention
const DEFAULTS: Values = { schedule: '03:30', daily: '7', weekly: '4', monthly: '6', manager: true }
const KEEP = [
  ['daily', 'Keep daily', 'sets, one per day'], ['weekly', 'Keep weekly', 'sets, one per week'], ['monthly', 'Keep monthly', 'sets, one per month'],
] as const

/** The schedule and retention. The encryption switch has its own route and its own panel below. */
function PolicyForm({ p, onChanged }: { p: Policy; onChanged: () => void }) {
  const saved = useMemo<Values>(() => ({
    schedule: p.values.schedule ?? '', manager: p.values.include_manager_db,
    daily: String(p.values.retention.daily), weekly: String(p.values.retention.weekly), monthly: String(p.values.retention.monthly),
  }), [p])
  const why = p.read_only_reasons
  const form = useSettingsForm<Values>({
    saved,
    defaults: DEFAULTS,
    onSaved: onChanged,
    validate: (v) => ({
      ...(v.schedule.trim() && !/^([01]\d|2[0-3]):[0-5]\d$/.test(v.schedule.trim()) && { schedule: 'Enter a time such as 03:30, or leave it empty.' }),
      ...Object.fromEntries(KEEP.filter(([k]) => !/^\d+$/.test(v[k].trim())).map(([k]) => [k, 'Enter a number, 0 or higher.'])),
    }),
    sections: [{
      id: 'policy', label: 'Schedule and retention', keys: ['schedule', 'daily', 'weekly', 'monthly', 'manager'],
      save: async (v) => {
        const all = {
          schedule: v.schedule.trim() || null, include_manager_db: v.manager,
          retention: { daily: Number(v.daily), weekly: Number(v.weekly), monthly: Number(v.monthly) },
        }
        await api('/api/settings/backups', {
          method: 'PUT', body: Object.fromEntries(Object.entries(all).filter(([k]) => !p.read_only.includes(k))),
        })
        return { schedule: v.schedule.trim(), daily: v.daily.trim(), weekly: v.weekly.trim(), monthly: v.monthly.trim() }
      },
    }],
  })
  return (
    <SettingsForm form={form} label="Backup policy">
      <Panel title="Schedule and retention" {...form.section('policy')}>
        <TextSetting id="schedule" label="Daily time" help="HH:MM in this host's time zone. Empty turns the daily backup off." empty="off"
          {...form.row('schedule')} value={form.values.schedule} reason={why.schedule} placeholder="off" onChange={(x) => form.set('schedule', x)} />
        {KEEP.map(([k, label, unit], i) => (
          <TextSetting key={k} id={`keep-${k}`} label={label} help={i === 0 ? 'Older sets are deleted. Pinned sets stay.' : undefined}
            {...form.row(k)} value={form.values[k]} reason={why.retention} inputMode="numeric" unit={unit} onChange={(x) => form.set(k, x)} />
        ))}
        <SettingRow id="manager-db" label="Include StackHull's own database" locked={why.include_manager_db !== undefined}
          help={why.include_manager_db ?? "Without it, new full backups can't restore StackHull itself."} {...form.row('manager')}>
          <Toggle checked={form.values.manager} disabled={why.include_manager_db !== undefined} onChange={(e) => form.set('manager', e.target.checked)} />
        </SettingRow>
      </Panel>
    </SettingsForm>
  )
}

/** The live encryption state and the one way to see the key again (re-auth, then the dialog). */
function EncryptionPanel({ enc }: { enc: Query<Encryption> }) {
  const [confirmOff, setConfirmOff] = useState(false)
  const [recovery, setRecovery] = useState<string | null>(null) // only the off-to-on switch hands out a key
  const { error, pending, run } = useAction()
  const s = enc.data
  const switchTo = async (encrypt: boolean) => {
    const r = await api<Schemas['EncryptionOut']>('/api/backups/encryption', { method: 'PUT', body: { encrypt } })
    setConfirmOff(false)
    setRecovery(r.recovery_key)
    enc.reload()
  }
  return (
    <Panel
      id="encryption"
      title="Encryption"
      description="Its own switch, because turning it on hands out a recovery key. Changing it asks for your password."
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
              : <Button busy={pending} onClick={() => void run(() => switchTo(true))}>Turn encryption on</Button>}
          </div>
          {error && <p role="alert">{error}</p>}
        </div>
      )}
      {confirmOff && (
        <ConfirmDialog title="Turn encryption off?" confirmLabel="Confirm turn off" cancelLabel="Keep encryption"
          onConfirm={() => switchTo(false)} onCancel={() => setConfirmOff(false)}>
          New backups will be stored unencrypted. Sets already made stay encrypted and still need the recovery key.
        </ConfirmDialog>
      )}
      {recovery && <RecoveryKeyDialog recoveryKey={recovery} onClose={() => { setRecovery(null); enc.reload() }} />}
    </Panel>
  )
}
