/* A job or an audit row as one plain line ("Installing sonarr", "Sonarr installed"). The wording is the activity feed's,
   so an event reads the same in the lists, on a job's own page and on the dashboard; the raw code is shown beside it. */
import type { Schemas } from '../api/client'
import type { Job } from '../api/useJobList'
import { isActive } from '../lib/jobStatus'
import { eventOf, plainName } from './dashboard/words'

const NO_NAMES: ReadonlyMap<string, string> = new Map()

/** The feed leaves out the routine checks StackHull starts itself; a full list names them too, so the actor stays out of it. */
export const auditWords = (item: Schemas['ActivityItem']): string =>
  eventOf({ ...item, actor: '' }, NO_NAMES)?.text ?? plainName(item.action)

export const jobWords = (job: Pick<Job, 'id' | 'kind' | 'app_id' | 'status' | 'actor' | 'created_at'>): string =>
  auditWords({
    id: job.id, ts: job.created_at, actor: job.actor, target: job.app_id ?? null,
    action: `job.${job.kind}.${isActive(job.status) ? 'start' : 'end'}`,
    detail: { status: job.status, job_id: job.id },
  })
