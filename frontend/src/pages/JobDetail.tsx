import { useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError, post } from '../api/client'
import { useJob, type Job } from '../api/useJobList'
import { JobView } from '../components/JobView'
import { Alert } from '../components/ui/Alert'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { ConfirmDialog } from '../components/ui/ConfirmDialog'
import { CopyButton } from '../components/ui/CopyButton'
import { EmptyState } from '../components/ui/EmptyState'
import { KeyValue } from '../components/ui/KeyValue'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { RelativeTime } from '../components/ui/RelativeTime'
import { JOB_TONES, canRetry, isActive, jobFilters } from '../lib/jobStatus'
import { jobWords } from './jobWords'

const stamp = (iso: string | null | undefined): ReactNode => <RelativeTime at={iso} empty="—" />

function facts(job: Job): { term: string; value: ReactNode }[] {
  return [
    { term: 'Kind', value: <code>{job.kind}</code> },
    { term: 'Status', value: <Badge tone={JOB_TONES[job.status] ?? 'info'} dot>{job.status}</Badge> },
    { term: 'Actor', value: job.actor },
    { term: 'App', value: job.app_id ? <Link to={`/apps/${encodeURIComponent(job.app_id)}`}>{job.app_id}</Link> : '—' },
    { term: 'Created', value: stamp(job.created_at) },
    { term: 'Started', value: stamp(job.started_at) },
    { term: 'Finished', value: stamp(job.finished_at) },
    ...(job.error ? [{ term: 'Error', value: <><span className="job-error-full">{job.error}</span> <CopyButton text={job.error} label="Copy the error" /></> }] : []),
  ]
}

type Back = { to: string; label: string }

function Loaded({ id, back, search }: { id: number; back: Back; search: string }) {
  const { job, error, notFound, loading, reload } = useJob(id)
  const navigate = useNavigate()
  const [asking, setAsking] = useState(false)
  const [askingRetry, setAskingRetry] = useState(false)
  const [pending, setPending] = useState(false)
  // The status of a job that could no longer be cancelled (the API's 409 `not_cancellable`).
  const [late, setLate] = useState<string | null>(null)
  // Why the API refused a retry (the 409 `not_retriable`): a state to show, not a failure to throw.
  const [denied, setDenied] = useState<string | null>(null)

  if (notFound) {
    return (
      <div className="jobs-page">
        <PageHeader back={back} title={`Job ${String(id)}`} />
        <EmptyState title="Job not found">{`No job has the id ${String(id)}.`}</EmptyState>
      </div>
    )
  }

  // Both dialogs stay open while the request runs and show why it failed; a 409 closes them, because the job's own
  // state is the answer and belongs on the page.
  const cancel = async () => {
    setPending(true)
    try {
      await post<Job>(`/api/jobs/${String(id)}/cancel`)
      setLate(null)
    } catch (e) {
      // A job that ended first is a state to show, not a failure to throw.
      if (!(e instanceof ApiError && e.code === 'not_cancellable')) throw e
      const status = e.detail?.status
      setLate(typeof status === 'string' ? status : job?.status ?? 'unknown')
    } finally {
      setPending(false)
      reload()
    }
    setAsking(false)
  }

  const retry = async () => {
    setPending(true)
    try {
      const next = await post<Job>(`/api/jobs/${String(id)}/retry`)
      setDenied(null)
      setAskingRetry(false)
      void navigate({ pathname: `/jobs/${String(next.id)}`, search })
    } catch (e) {
      if (!(e instanceof ApiError && e.code === 'not_retriable')) throw e
      setDenied(e.message)
      setAskingRetry(false)
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="jobs-page">
      <PageHeader
        back={back}
        title={`Job ${String(id)}`}
        summary={job ? jobWords(job) : undefined}
        actions={job
          ? isActive(job.status)
            ? <Button variant="danger" disabled={pending} onClick={() => setAsking(true)}>Cancel job</Button>
            : canRetry(job.status)
              ? <Button disabled={pending} onClick={() => setAskingRetry(true)}>Retry job</Button>
              : undefined
          : undefined}
      />
      {late !== null && <Alert tone="warn">{`This job can no longer be cancelled (status: ${late}).`}</Alert>}
      {denied !== null && <Alert tone="warn">{`This job cannot be retried: ${denied}`}</Alert>}
      {error && <Alert tone="fail">{error}</Alert>}
      <Panel title="Details" loading={loading}>
        {job && <KeyValue label="Job details" items={facts(job)} />}
      </Panel>
      {/* Not before the job is read: an id that is not found never opens a stream. */}
      {!loading && <JobView jobId={id} head={false} onEnd={reload} />}
      {asking && (
        <ConfirmDialog title={`Cancel job ${String(id)}?`} confirmLabel="Confirm cancel" cancelLabel="Keep job"
          onConfirm={cancel} onCancel={() => setAsking(false)}>
          A queued job never starts. A running job stops at its next step, so it can take a moment to end.
        </ConfirmDialog>
      )}
      {askingRetry && job && (
        <ConfirmDialog title={`Retry ${job.kind}?`} confirmLabel="Confirm retry" cancelLabel="Keep it as it is" tone="primary"
          onConfirm={retry} onCancel={() => setAskingRetry(false)}>
          Queues a new job of the same kind with the inputs this one had, and reads the current state first, so it is a
          fresh attempt rather than a replay. The original stays in the history.
        </ConfirmDialog>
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
  const back = { to: `/jobs${search ? `?${search}` : ''}`, label: 'Back to jobs' }
  if (n === null) {
    return (
      <div className="jobs-page">
        <PageHeader back={back} title="Job" />
        <EmptyState title="Job not found">A job id is a whole number.</EmptyState>
      </div>
    )
  }
  return <Loaded key={n} id={n} back={back} search={search ? `?${search}` : ''} />
}
