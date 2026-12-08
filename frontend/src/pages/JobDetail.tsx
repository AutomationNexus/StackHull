import { useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError, post } from '../api/client'
import { useAction } from '../api/useAction'
import { useJob, type Job } from '../api/useJobList'
import { JobView } from '../components/JobView'
import { Alert } from '../components/ui/Alert'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { ArrowLeft } from '../components/ui/icons'
import { KeyValue } from '../components/ui/KeyValue'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { useModal } from '../components/useModal'
import { JOB_TONES, canRetry, isActive, jobFilters } from '../lib/jobStatus'
import { when } from './dashboard/format'

const stamp = (iso: string | null): ReactNode => (iso ? <time dateTime={iso} title={iso}>{when(iso)}</time> : '—')

/** The confirm step of Cancel: one dialog, one confirm button that is disabled while the request runs. */
function CancelDialog({ id, pending, onKeep, onConfirm }: { id: number; pending: boolean; onKeep: () => void; onConfirm: () => void }) {
  const ref = useModal()
  return (
    <dialog ref={ref} className="app-dialog" aria-label={`Cancel job ${String(id)}`} onCancel={onKeep}>
      <h2>{`Cancel job ${String(id)}?`}</h2>
      <p>A queued job never starts. A running job stops at its next step, so it can take a moment to end.</p>
      <div className="actions">
        <Button onClick={onKeep}>Keep job</Button>
        <Button variant="danger" busy={pending} onClick={onConfirm}>Confirm cancel</Button>
      </div>
    </dialog>
  )
}

/** The confirm step of Retry: a retry is a fresh attempt of the same kind with the same stored inputs. */
function RetryDialog({ id, kind, pending, onKeep, onConfirm }: {
  id: number; kind: string; pending: boolean; onKeep: () => void; onConfirm: () => void
}) {
  const ref = useModal()
  return (
    <dialog ref={ref} className="app-dialog" aria-label={`Retry job ${String(id)}`} onCancel={onKeep}>
      <h2>{`Retry ${kind}?`}</h2>
      <p>Queues a new job of the same kind with the inputs this one had, and reads the current state first, so it
        is a fresh attempt rather than a replay. The original stays in the history.</p>
      <div className="actions">
        <Button onClick={onKeep}>Keep it as it is</Button>
        <Button variant="primary" busy={pending} onClick={onConfirm}>Confirm retry</Button>
      </div>
    </dialog>
  )
}

function facts(job: Job): { term: string; value: ReactNode }[] {
  return [
    { term: 'Kind', value: <code>{job.kind}</code> },
    { term: 'Status', value: <Badge tone={JOB_TONES[job.status] ?? 'info'} dot>{job.status}</Badge> },
    { term: 'Actor', value: job.actor },
    { term: 'App', value: job.app_id ? <Link to={`/apps/${encodeURIComponent(job.app_id)}`}>{job.app_id}</Link> : '—' },
    { term: 'Created', value: stamp(job.created_at) },
    { term: 'Started', value: stamp(job.started_at) },
    { term: 'Finished', value: stamp(job.finished_at) },
    ...(job.error ? [{ term: 'Error', value: <span className="job-error-full">{job.error}</span> }] : []),
  ]
}

function Loaded({ id, back, search }: { id: number; back: ReactNode; search: string }) {
  const { job, error, notFound, loading, reload } = useJob(id)
  const act = useAction()
  const navigate = useNavigate()
  const [asking, setAsking] = useState(false)
  const [askingRetry, setAskingRetry] = useState(false)
  // The status of a job that could no longer be cancelled (the API's 409 `not_cancellable`).
  const [late, setLate] = useState<string | null>(null)
  // Why the API refused a retry (the 409 `not_retriable`): a state to show, not a failure to throw.
  const [denied, setDenied] = useState<string | null>(null)

  if (notFound) {
    return (
      <div className="jobs-page">
        {back}
        <PageHeader title={`Job ${String(id)}`} />
        <EmptyState title="Job not found">{`No job has the id ${String(id)}.`}</EmptyState>
      </div>
    )
  }

  const cancel = () => {
    if (act.pending) return
    void act.run(async () => {
      try {
        await post<Job>(`/api/jobs/${String(id)}/cancel`)
        setLate(null)
      } catch (e) {
        // A job that ended first is a state to show, not a failure to throw.
        if (!(e instanceof ApiError && e.code === 'not_cancellable')) throw e
        const status = e.detail?.status
        setLate(typeof status === 'string' ? status : job?.status ?? 'unknown')
      } finally {
        setAsking(false)
        reload()
      }
    })
  }

  const retry = () => {
    if (act.pending) return
    void act.run(async () => {
      try {
        const next = await post<Job>(`/api/jobs/${String(id)}/retry`)
        setDenied(null)
        navigate({ pathname: `/jobs/${String(next.id)}`, search })
      } catch (e) {
        if (!(e instanceof ApiError && e.code === 'not_retriable')) throw e
        setDenied(e.message)
      } finally {
        setAskingRetry(false)
      }
    })
  }

  return (
    <div className="jobs-page">
      {back}
      <PageHeader
        title={`Job ${String(id)}`}
        summary={job ? <code>{job.kind}</code> : undefined}
        actions={job
          ? isActive(job.status)
            ? <Button variant="danger" disabled={act.pending} onClick={() => setAsking(true)}>Cancel job</Button>
            : canRetry(job.status)
              ? <Button disabled={act.pending} onClick={() => setAskingRetry(true)}>Retry job</Button>
              : undefined
          : undefined}
      />
      {late !== null && <Alert tone="warn">{`This job can no longer be cancelled (status: ${late}).`}</Alert>}
      {denied !== null && <Alert tone="warn">{`This job cannot be retried: ${denied}`}</Alert>}
      {act.error && <Alert tone="fail">{act.error}</Alert>}
      {error && <Alert tone="fail">{error}</Alert>}
      <Panel title="Details" loading={loading}>
        {job && <KeyValue label="Job details" items={facts(job)} />}
      </Panel>
      {/* Not before the job is read: an id that is not found never opens a stream. */}
      {!loading && <JobView jobId={id} head={false} onEnd={reload} />}
      {asking && <CancelDialog id={id} pending={act.pending} onKeep={() => setAsking(false)} onConfirm={cancel} />}
      {askingRetry && job && (
        <RetryDialog id={id} kind={job.kind} pending={act.pending}
          onKeep={() => setAskingRetry(false)} onConfirm={retry} />
      )}
    </div>
  )
}

/** One job: its facts, the replayed log, and Cancel while it can still be cancelled. */
export function JobDetail() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const whole = /^[1-9]\d*$/.test(id ?? '') ? Number(id) : NaN
  const n = Number.isSafeInteger(whole) ? whole : null
  const search = jobFilters(params).toString()
  const back = (
    <p className="jobs-back">
      <Link to={{ pathname: '/jobs', search: search ? `?${search}` : '' }}><ArrowLeft /> Back to jobs</Link>
    </p>
  )
  if (n === null) {
    return (
      <div className="jobs-page">
        {back}
        <PageHeader title="Job" />
        <EmptyState title="Job not found">A job id is a whole number.</EmptyState>
      </div>
    )
  }
  return <Loaded key={n} id={n} back={back} search={search ? `?${search}` : ''} />
}
