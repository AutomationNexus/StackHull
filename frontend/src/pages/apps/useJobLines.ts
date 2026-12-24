/* One line per job, for a page that starts several: each line is read again until its job ended. JobLines shows them. */
import { useEffect, useRef } from 'react'
import { api, type Schemas } from '../../api/client'
import { isActive } from '../../lib/jobStatus'

export interface JobLine {
  /** Unique in its list. */
  id: string
  /** What the job is about: the app's name. */
  name: string
  jobId: number | null
  /** A job status, or the page's own word for a line without a job. */
  status: string
  text?: string | null
  /** Failed reads in a row. */
  misses: number
}

const POLL_MS = 2000
/** After this many failed reads in a row the line stops asking and points at the job page. */
export const MAX_MISSES = 5

/** A line whose job was started here and has not been read yet. */
export const CHECKING = 'checking'

/** The job can still change, and it is still being asked about. */
export const waiting = (l: JobLine) => l.jobId !== null && (l.status === CHECKING || isActive(l.status)) && l.misses < MAX_MISSES

/** Only jobs that have not ended are read again; the timer stops by itself with the last of them. */
export function useJobLines(lines: readonly JobLine[] | undefined, onChange: (next: ReadonlyMap<string, Partial<JobLine>>) => void, onEnd: () => void) {
  const change = useRef(onChange)
  const end = useRef(onEnd)
  useEffect(() => { change.current = onChange; end.current = onEnd })
  useEffect(() => {
    const open = lines?.filter(waiting) ?? []
    if (open.length === 0) return
    const ctrl = new AbortController()
    const timer = setTimeout(async () => {
      // one state change for the whole round: a change re-runs this effect, which would drop the slower answers
      const next = new Map(await Promise.all(open.map(async (l): Promise<[string, Partial<JobLine>]> => {
        try {
          const job = await api<Schemas['JobOut']>(`/api/jobs/${String(l.jobId)}`, { signal: ctrl.signal })
          return [l.id, { status: job.status, text: job.error ?? l.text, misses: 0 }]
        } catch {
          return [l.id, { misses: l.misses + 1 }]
        }
      })))
      if (ctrl.signal.aborted) return
      change.current(next)
      if ([...next.values()].some((c) => c.status && !isActive(c.status))) end.current()
    }, POLL_MS)
    return () => { clearTimeout(timer); ctrl.abort() }
  }, [lines])
}
