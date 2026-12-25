import { useEffect, useRef, useState } from 'react'
import { ApiError, api, post, type Schemas } from '../../api/client'
import { useAction } from '../../api/useAction'
import { JobView } from '../../components/JobView'
import { RISK_LABEL, bumpTone } from '../../components/updates/versions'
import { Alert } from '../../components/ui/Alert'
import { Badge, type Tone } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Toggle } from '../../components/ui/Field'
import { KeyValue } from '../../components/ui/KeyValue'
import { PageHeader } from '../../components/ui/PageHeader'
import { Panel } from '../../components/ui/Panel'
import { ChosenVersion } from '../../components/updates/ChosenVersion'
import { NoteText } from '../../components/updates/NoteText'

type Info = Schemas['SelfUpdateOut']
type Rollback = Schemas['RollbackOut']

const POLL_MS = 3000
const FINAL = ['ok', 'rolled_back', 'failed']
/** A job that ended like this installs nothing any more. A lost connection is not among them: the panel may be restarting. */
const GAVE_UP = ['failed', 'cancelled', 'interrupted']
const WORDS: Record<string, string> = { ok: 'Updated', rolled_back: 'Rolled back', failed: 'Failed', pending: 'Starting', running: 'Running' }
const TONES: Record<string, Tone> = { ok: 'ok', rolled_back: 'warn', failed: 'fail', pending: 'info', running: 'accent' }
const RESTART_NOTE = 'The panel restarts and reconnects by itself; this page may be unavailable for a short while.'
const ROLLBACK_PHRASE = 'roll back'

/** The API's message, with a 409's own refusals (`detail.refusals`) in place of the generic text. */
function problem(e: unknown): string {
  if (!(e instanceof ApiError)) return 'Request failed'
  const r = e.status === 409 ? e.detail?.refusals : null
  if (Array.isArray(r) && r.length > 0) {
    const text = r.map((x) => (typeof x === 'string' ? x : (x as { message?: string } | null)?.message ?? '')).filter(Boolean).join(' ')
    if (text) return text
  }
  return e.message
}

/** A refusal is thrown as an ApiError, so the dialog shows its own words and stays open. */
async function orProblem(action: () => Promise<void>): Promise<void> {
  try {
    await action()
  } catch (e) {
    throw new ApiError(0, 'refused', problem(e))
  }
}

/** The rollback confirm: from and to, what the database restore costs, the warning; typed phrase when it restores. */
function RollbackDialog({ r, onSubmit, onCancel }: { r: Rollback; onSubmit: () => Promise<void>; onCancel: () => void }) {
  return (
    <ConfirmDialog title="Roll back StackHull?" confirmLabel="Roll back" phrase={r.db_restore ? ROLLBACK_PHRASE : undefined}
      onConfirm={() => orProblem(onSubmit)} onCancel={onCancel}>
      <p>{`Roll back from ${r.from_version ?? '?'} to ${r.to_version ?? '?'}.`}</p>
      <p>{r.db_restore ? 'The database will be restored to its state before the update.' : 'The database will not be restored.'}</p>
      {r.db_restore && r.changed_since && (
        <p>{`A restore loses ${r.changed_since.jobs} jobs and ${r.changed_since.activity} activity rows made since the update.`}</p>
      )}
      {r.warning && <p role="note" className="warn-text">{r.warning}</p>}
      <p>{RESTART_NOTE}</p>
    </ConfirmDialog>
  )
}

/** The running and latest version, an Update button, the job while it runs, and the last result. */
export function SelfUpdate() {
  const { error, run } = useAction()
  const [info, setInfo] = useState<Info | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [ask, setAsk] = useState(false)
  const [asRollback, setAsRollback] = useState(false)
  const [checking, setChecking] = useState(false)
  const [autoSaving, setAutoSaving] = useState(false)
  const [job, setJob] = useState<{ id: number; ts: string } | null>(null)
  const [gaveUp, setGaveUp] = useState<number | null>(null)
  // The job that ended without a result. The page is given back only with an answer asked for after that end: until
  // then nobody knows whether the server still finishes the update, so the polling goes on.
  const ended = useRef<number | null>(null)
  const load = (refresh = false) => {
    const over = ended.current
    return api<Info>(`/api/system/self-update${refresh ? '?refresh=true' : ''}`).then((i) => {
      setInfo(i)
      if (over !== null) setGaveUp(over)
    }, (e: unknown) => {
      // Only the first load reports: the daemon restarts mid-update, so a failed poll is expected.
      if (refresh) setLoadError(e instanceof ApiError ? e.message : 'Request failed')
    })
  }

  useEffect(() => {
    void load(true)
  }, [])
  const settled = !!job && info?.last?.ts === job.ts && FINAL.includes(info.last.state)
  // A job that fails before the swap leaves no result behind, so its own end counts too.
  const following = job !== null && gaveUp !== job.id
  const busy = (following && !settled) || !!info?.in_progress
  useEffect(() => {
    if (!busy) return
    const t = setInterval(() => void load(), POLL_MS)
    return () => clearInterval(t)
  }, [busy])

  // The check also asks the server to read the target's release notes out of its wheel (`preview=true`).
  const check = async () => {
    setChecking(true)
    await run(async () => { setInfo(await api<Info>('/api/system/self-update?refresh=true&preview=true')) })
    setChecking(false)
  }
  // Turning it on is sensitive: the client asks for the re-auth and retries.
  const setAuto = async (on: boolean) => {
    setAutoSaving(true)
    await run(async () => {
      await api('/api/settings/updates', { method: 'PUT', body: { self_update_auto: on } })
      await load()
    })
    setAutoSaving(false)
  }
  const seen = () => run(async () => {
    await post<Schemas['SeenOut']>('/api/system/self-update/whats-new/seen')
    setInfo((i) => (i?.whats_new ? { ...i, whats_new: { ...i.whats_new, seen: true } } : i))
  })
  const rollback = async () => {
    const out = await post<Schemas['RollbackAccepted']>('/api/system/self-update/rollback', { confirm: true })
    setAsRollback(false)
    setJob({ id: out.job_id, ts: out.ts })
  }
  // Send the confirmed version, so a release published after the page loaded is never installed unseen.
  const start = async (version: string) => {
    const out = await post<Schemas['SelfUpdateAccepted']>('/api/system/self-update', { version })
    setAsk(false)
    setJob({ id: out.job_id, ts: out.ts })
  }
  const last = info?.last
  const target = info?.target ?? info?.latest ?? null
  const canUpdate = !!info?.update_available && !busy && !!target
  const rb = info?.rollback
  const showRollback = !!rb && (rb.available || (!!rb.refused_reason && !!rb.to_version))
  const auto = info?.auto_update
  const notes = info?.preview
  const wn = info?.whats_new
  const state = !info ? null
    : busy ? <p role="status" data-tone="neutral">An update is in progress. The panel restarts when it swaps.</p>
      : info.update_available ? <Badge tone="accent" dot>Update available</Badge>
        : info.latest ? <span>Up to date.</span> : <Badge tone="warn" dot>Unknown</Badge>
  return (
    <div className="self-update">
      <PageHeader title="StackHull updates" summary="The StackHull program itself, from PyPI."
        actions={canUpdate ? <Button variant="primary" onClick={() => setAsk(true)}>{`Update to ${target}`}</Button> : undefined} />
      {error && <Alert tone="fail">{error}</Alert>}
      {loadError && !info && <Alert tone="fail">{loadError}</Alert>}
      {(busy || following) && <p className="muted">{RESTART_NOTE}</p>}
      <Panel title="Version" loading={!info && !loadError}>
        {info && (
          <KeyValue label="Versions" items={[
            { term: 'This panel', value: <span className="mono">{`Running ${info.current}`}</span> },
            { term: 'PyPI', value: info.latest
              ? <span className="mono">{`Latest ${info.latest}`}</span>
              : <span className="warn-text">The latest release could not be checked (PyPI is unreachable).</span> },
            ...(info.target ? [{ term: 'Target', value: (
              <span>
                <span className="mono">{info.target}</span>{' '}
                {info.bump && <Badge tone={bumpTone(info.bump)}>{`${info.bump} update`}</Badge>}
              </span>
            ) }] : []),
            { term: 'State', value: state },
          ]} />
        )}
        {info?.bump === 'major' && (
          <p role="alert" data-tone="warn">A major update is never installed automatically. Read the release notes, then update manually with the button.</p>
        )}
        {info?.preview?.risk && (
          <Alert tone="fail" label={RISK_LABEL[info.preview.risk.kind]}>
            {info.preview.risk.kind === 'migration'
              ? `${info.preview.risk.note.replace(/\.$/, '')}. Back up before you update.`
              : info.preview.risk.note}
          </Alert>
        )}
        <div className="actions row">
          <Button size="sm" busy={checking} disabled={checking || !info} onClick={() => void check()}>Check for updates</Button>
        </div>
        {info && <ChosenVersion current={info.current} disabled={busy} onInstall={(v) => orProblem(() => start(v))} />}
      </Panel>
      {info && (
        <Panel title="Automatic updates">
          <Toggle label="Automatic updates (patch and minor, after 24 h, in the update window)" checked={!!auto?.enabled}
            disabled={autoSaving} onChange={(e) => void setAuto(e.target.checked)} />
          {auto?.enabled && !auto.blocked && info.update_available && info.bump !== 'major' && (
            <p role="status" data-tone="neutral">The next automatic update installs the target once the 24 h hold has passed, inside the update window.</p>
          )}
          {auto?.blocked && <p role="status" data-tone="warn">{`Held: ${auto.reason ?? auto.blocked}`}</p>}
          {!auto?.enabled && (
            <p className="muted">{`Automatic updates are off. The Update button installs exactly the shown target version${target ? ` (${target})` : ''}.`}</p>
          )}
        </Panel>
      )}
      {notes && notes.state !== 'none' && (
        <Panel title="Release notes">
          {notes.state === 'ready' && notes.notes.map((n) => <NoteText key={n.version} note={n} />)}
          {notes.state === 'not_checked' && <p className="muted">{notes.reason ?? 'Check for updates to read the release notes.'}</p>}
          {notes.state === 'unavailable' && <p role="alert">{`The release notes are unavailable: ${notes.reason ?? 'unknown reason'}`}</p>}
        </Panel>
      )}
      {wn && !wn.seen && (
        <Panel title="What's new" actions={<Button size="sm" onClick={() => void seen()}>Dismiss</Button>}>
          <p>{`Updated ${wn.from_version ?? '?'} to ${wn.to_version}.`}</p>
          {wn.risk && <Alert tone="fail" label={RISK_LABEL[wn.risk.kind]}>{wn.risk.note}</Alert>}
          {wn.notes.map((n) => <NoteText key={n.version} note={n} />)}
        </Panel>
      )}
      {showRollback && rb && (
        <Panel title="Roll back">
          <p>{`Return to ${rb.to_version ?? '?'} from ${rb.from_version ?? '?'}.`}</p>
          {rb.refused_reason && <p role="alert">{`Rollback refused: ${rb.refused_reason}`}</p>}
          <Button disabled={!rb.available || busy} onClick={() => setAsRollback(true)}>{`Roll back to ${rb.to_version ?? 'the previous version'}`}</Button>
        </Panel>
      )}
      {asRollback && rb && <RollbackDialog r={rb} onSubmit={rollback} onCancel={() => setAsRollback(false)} />}
      {ask && target && info && (
        <ConfirmDialog title="Update StackHull?" confirmLabel="Update" tone="primary"
          onConfirm={() => orProblem(() => start(target))} onCancel={() => setAsk(false)}>
          <p>{`${info.current} to ${target}. The service restarts and the panel is unavailable for a short while. If the new version does not start, the old one and its database are restored.`}</p>
          <p>{RESTART_NOTE}</p>
        </ConfirmDialog>
      )}
      {job && <JobView key={job.id} jobId={job.id}
        onEnd={(status) => { if (GAVE_UP.includes(status)) { ended.current = job.id; void load() } }} />}
      {last && (
        <Panel title="Last result" actions={<Badge tone={TONES[last.state] ?? 'info'} dot>{WORDS[last.state] ?? last.state}</Badge>}>
          <p className="su-result" role={FINAL.includes(last.state) && last.state !== 'ok' ? 'alert' : undefined}>
            {`${WORDS[last.state] ?? last.state}: ${last.version_from ?? '?'} to ${last.version_to ?? '?'}`}
            {last.reason && ` (${last.reason})`}
          </p>
          {last.state === 'rolled_back' && <p className="su-result">The previous version and its database were restored.</p>}
        </Panel>
      )}
    </div>
  )
}
