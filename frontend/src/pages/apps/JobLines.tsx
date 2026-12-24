/* A compact line per job: whose it is, how it stands, a link to its log, and why it failed. */
import { Link } from 'react-router'
import { Badge } from '../../components/ui/Badge'
import { JOB_TONES } from '../../lib/jobStatus'
import { MAX_MISSES, type JobLine } from './useJobLines'

const TONE = { sending: 'info', skipped: 'info', refused: 'fail', done: 'ok' } as const

export function JobLines({ label, lines }: { label: string; lines: readonly JobLine[] }) {
  return (
    <ul aria-label={label} className="job-lines">
      {lines.map((l) => (
        <li key={l.id}>
          <strong>{l.name}</strong>
          <Badge dot tone={TONE[l.status as keyof typeof TONE] ?? JOB_TONES[l.status] ?? 'info'}>{l.status}</Badge>
          {l.jobId !== null && <Link to={`/jobs/${l.jobId}`}>{`Job ${l.jobId}`}</Link>}
          {l.text && <span className="muted">{l.text}</span>}
          {l.misses >= MAX_MISSES && <span role="alert">Could not read how it ended. Open the job to see.</span>}
        </li>
      ))}
    </ul>
  )
}
