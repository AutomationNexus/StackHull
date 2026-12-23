/* A job as one plain line ("Installing sonarr", "sonarr installed"). The wording is the activity feed's, so a job
   reads the same in the list, on its own page and on the dashboard; the raw kind is shown beside it. */
import type { Job } from '../api/useJobList'
import { isActive } from '../lib/jobStatus'
import { eventOf, plainName } from './dashboard/words'

const NO_NAMES: ReadonlyMap<string, string> = new Map()

export function jobWords(job: Pick<Job, 'id' | 'kind' | 'app_id' | 'status' | 'actor' | 'created_at'>): string {
  const said = eventOf({
    id: job.id, ts: job.created_at, actor: job.actor, target: job.app_id ?? null,
    action: `job.${job.kind}.${isActive(job.status) ? 'start' : 'end'}`,
    detail: { status: job.status, job_id: job.id },
  }, NO_NAMES)
  return said?.text ?? plainName(job.kind)
}
