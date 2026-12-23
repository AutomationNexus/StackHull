import { useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router'
import { useJobList, type Job } from '../api/useJobList'
import { Alert } from '../components/ui/Alert'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { Select } from '../components/ui/Field'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel } from '../components/ui/Panel'
import { Table, type Column } from '../components/ui/Table'
import { Toolbar } from '../components/ui/Toolbar'
import { JOB_ACTORS, JOB_FILTERS, JOB_STATUSES, JOB_TONES, jobFilters } from '../lib/jobStatus'
import { when } from './dashboard/format'
import { ScheduledTasks } from './dashboard/ScheduledTasks'
import { seconds } from './system/format'

const options = (values: readonly string[]) => [{ value: '', label: 'Any' }, ...values.map((v) => ({ value: v, label: v }))]
const STATUS_OPTIONS = options(JOB_STATUSES)
const ACTOR_OPTIONS = options(JOB_ACTORS)

const took = (j: Job): string => {
  const s = Math.round((Date.parse(j.finished_at ?? '') - Date.parse(j.started_at ?? '')) / 1000)
  return Number.isNaN(s) ? '—' : seconds(Math.max(0, s))
}

/** The columns; the id links to the detail page, which keeps the list's filters in its own address. */
const columns = (search: string): Column<Job>[] => [
  { key: 'id', label: 'Id', num: true, render: (j) => <Link to={{ pathname: `/jobs/${String(j.id)}`, search }} aria-label={`Job ${String(j.id)}`}>{j.id}</Link> },
  { key: 'kind', label: 'Kind', render: (j) => <code>{j.kind}</code> },
  { key: 'app_id', label: 'App', render: (j) => j.app_id ?? '' },
  { key: 'status', label: 'Status', render: (j) => <Badge tone={JOB_TONES[j.status] ?? 'info'} dot>{j.status}</Badge> },
  { key: 'actor', label: 'Actor' },
  { key: 'started_at', label: 'Started', render: (j) => (j.started_at ? <time dateTime={j.started_at} title={j.started_at}>{when(j.started_at)}</time> : '—') },
  { key: 'duration', label: 'Duration', num: true, render: took },
  { key: 'error', label: 'Error', render: (j) => (j.error ? <span className="job-error" title={j.error}>{j.error}</span> : '') },
]

const fromAddress = (applied: URLSearchParams): Record<string, string> =>
  Object.fromEntries(JOB_FILTERS.map((f) => [f, applied.get(f) ?? '']))

/** Every job, newest first, with its filters in the address so a view can be shared. */
export function Jobs() {
  const [params, setParams] = useSearchParams()
  const applied = jobFilters(params)
  const key = applied.toString()
  const [draft, setDraft] = useState(() => fromAddress(applied))
  const [shown, setShown] = useState(key)
  // The address changed (a link, back, forward, or Apply itself): the form shows what the address says. The form
  // is not rebuilt, so a keyboard user keeps the focus.
  if (shown !== key) {
    setShown(key)
    setDraft(fromAddress(applied))
  }
  const list = useJobList(key)

  const apply = (e: FormEvent) => {
    e.preventDefault()
    setParams(jobFilters(new URLSearchParams(draft)))
  }
  const field = (name: string) => ({
    value: draft[name],
    onChange: (e: { target: { value: string } }) => setDraft({ ...draft, [name]: e.target.value }),
  })

  const count = `${String(list.rows.length)}${list.more ? '+' : ''} ${list.rows.length === 1 && !list.more ? 'job' : 'jobs'}`
  return (
    <div className="jobs-page">
      <PageHeader title="Jobs" summary="Every job, newest first. Filters live in the address, so a view can be shared." />
      <Toolbar label="Job filters">
        <form className="filters" onSubmit={apply} aria-label="Filters">
          <label>Status<Select options={STATUS_OPTIONS} {...field('status')} /></label>
          <label>Kind<input placeholder="exact, e.g. app.install" title="An exact job kind" {...field('kind')} /></label>
          <label>Actor<Select options={ACTOR_OPTIONS} {...field('actor')} /></label>
          <label>App<input placeholder="app id" title="An app id" {...field('app_id')} /></label>
          <Button type="submit" variant="primary">Apply</Button>
        </form>
      </Toolbar>
      {list.error && <Alert tone="fail">{list.error}</Alert>}
      <Panel title="Job list" actions={<span className="jobs-count">{list.loaded ? count : 'Loading'}</span>} loading={!list.loaded}>
        {list.rows.length > 0 && <Table columns={columns(key ? `?${key}` : '')} rows={list.rows} rowKey={(j) => String(j.id)} />}
        {list.rows.length === 0 && !list.error && <EmptyState title="No jobs match">Change the filters, or start an install, backup or update.</EmptyState>}
        {list.more && (
          <div className="actions">
            <Button disabled={list.paging} busy={list.paging} onClick={list.loadMore}>Load more</Button>
          </div>
        )}
      </Panel>
      <ScheduledTasks />
    </div>
  )
}
